# -*- coding: utf-8 -*-
"""命令行专用的批量上传 / 下载：多文件并发 + 断点续传（coderland fs upload / fs download 的 --parallel --resume ...）。

和界面用的 sshhosts.upload / download 分开：那两个是“一个文件接一个文件、同名自动改名”，适合界面；这里为大批量传输（几百 GB、上万个小文件）：
  · 并发：一条 SSH 连接上开多条 SFTP 通道（--connections 可以再开多条连接），多个文件同时传；
  · 断点续传：每个文件先写成 “原名.cl-part”，传完校验大小再改成正式名字；中断后用 --resume 重跑同一条命令，传完的跳过，没传完的从断点接着传；
  · 一次命令里复用连接，连接断了自动重连、失败的文件自动重试（最多 4 次），最后统一汇报失败的有哪些；
  · 上传的写请求加大到 128KB（paramiko 默认 32KB），对方不接受时自动退回 32KB；下载用预取（并发读请求）。
同名策略（mode）：rename（默认，同名自动加序号，不覆盖）/ overwrite（覆盖）/ skip（已有就跳过，不比大小）/ resume（传完的跳过，没传完的续传）。
"""
import logging
import os
import posixpath
import queue
import re
import socket
import threading
import time
import unicodedata

import paramiko

from majing.core import sshhosts

log = logging.getLogger("majing.xfer")

PART = ".cl-part"                 # 传输中的临时后缀
WRITE_SZ = 128 * 1024
SAFE_SZ = 32 * 1024
READ_SZ = 256 * 1024
RETRIES = 4
TAIL_CHECK = 1 << 20              # 续传前比对断点前最后这么多字节，对不上就从头来（防止断点处的数据不完整）


class Cancelled(Exception):
    pass


class _LocalError(Exception):
    """本地文件读/写不了（没权限、磁盘满……）：重试没用。"""


class _Fatal(Exception):
    """远端明确拒绝（没权限、文件不存在……）：重试没用。"""


class _Meter:
    """全局进度（线程安全）。done 含“已经在目的地的”字节（跳过的、续传的前半截），speed 只按本次真正传的字节算。"""

    def __init__(self, total, files_total, emit):
        self.total, self.files_total, self.emit = total, files_total, emit
        self.done = 0
        self.sent = 0
        self.files_done = 0
        self.t0 = self.last = time.time()
        self.names = {}
        self.lock = threading.Lock()

    def credit(self, n):
        with self.lock:
            self.done += n

    def add(self, n, name):
        with self.lock:
            self.done += n
            self.sent += n
            self.names[threading.get_ident()] = name
            now = time.time()
            if now - self.last >= 0.5:
                self.last = now
                self._emit(now)

    def file_finished(self):
        with self.lock:
            self.files_done += 1

    def _emit(self, now):
        cur = sorted(set(self.names.values()))
        self.emit({"sent": self.done, "total": self.total, "speed": self.sent / max(now - self.t0, 0.001),
                   "file": cur[0] + (" 等 %d 个" % len(cur) if len(cur) > 1 else "") if cur else "",
                   "files": "%d/%d" % (self.files_done, self.files_total)})

    def final(self):
        with self.lock:
            self._emit(time.time())


def _connect_best(alias):
    """建连接：sshhosts.connect 本身已是内网优先（内网快速断开自动重试 4 次，超时/不通才改走公网），不再另做 TCP 探测（Clash TUN 会假成功）。"""
    c, _ = sshhosts.connect(sshhosts._params(alias))
    return c


class _Conns:
    """一次传输用的 SSH 连接（可多条），断了自动重连。建连接串行（别一下子打一堆未认证连接到对方 sshd）。"""

    def __init__(self, alias, n):
        self.alias, self.n = alias, max(1, n)
        self.clients = [None] * self.n
        self.lock = threading.Lock()

    def client(self, i):
        with self.lock:
            c = self.clients[i]
            t = c.get_transport() if c is not None else None
            if c is None or t is None or not t.is_active():
                if c is not None:
                    sshhosts._close_quiet(c)
                c = _connect_best(self.alias)
                self.clients[i] = c
            return c

    def close(self):
        for c in self.clients:
            if c is not None:
                sshhosts._close_quiet(c)


class _Chan:
    """一个 worker 独占的 SFTP 通道；坏了就换。"""

    def __init__(self, conns, idx, parallel):
        self.conns, self.idx, self.sftp = conns, idx, None
        self.wsz = WRITE_SZ
        self.prefetch = max(64, 512 // max(1, parallel))     # 下载时的在途读请求数（每个 32KB）

    def get(self):
        if self.sftp is not None:
            ch = getattr(self.sftp, "sock", None)
            if ch is not None and not getattr(ch, "closed", True):
                return self.sftp
            self.reset()
        c = self.conns.client(self.idx)
        self.sftp = c.open_sftp()
        return self.sftp

    def reset(self):
        if self.sftp is not None:
            sshhosts._close_quiet(self.sftp)
            self.sftp = None


class Job:
    """src → dst；上传时 src 是本地、dst 是远端，下载时相反。skip：不用传。resume：允许从 .cl-part 接着传。"""
    __slots__ = ("src", "dst", "size", "mtime", "resume", "skip")

    def __init__(self, src, dst, size, mtime, resume=False, skip=False):
        self.src, self.dst, self.size, self.mtime, self.resume, self.skip = src, dst, size, mtime, resume, skip


# ---------------------------------------------------------------- 共用驱动
def _retryable(e):
    return isinstance(e, (EOFError, socket.error, paramiko.SSHException, IOError, OSError)) and not isinstance(e, (_LocalError, _Fatal, Cancelled))


def _run(alias, prepare, put, kind, parallel, connections, emit, stop):
    """prepare(client, sftp0) → jobs（里面做完规划和建目录）；put(chan, job, meter, stop) → 'done' / 'resumed'。
    返回 {ok, done, resumed, skipped, failed, sent_bytes, total_bytes, files, seconds, error?, conn?}。"""
    emit = emit or (lambda d: None)
    stop = stop or threading.Event()
    t0 = time.time()
    parallel = max(1, min(int(parallel or 1), 8))                 # sshd 默认 MaxSessions=10，留几个给别的会话
    connections = max(1, min(int(connections or 1), 4))
    conns = _Conns(alias, connections)
    res = {"ok": False, "done": 0, "resumed": 0, "skipped": 0, "failed": [], "sent_bytes": 0, "total_bytes": 0, "seconds": 0, "files": 0}
    try:
        try:
            c0 = conns.client(0)
            sftp0 = c0.open_sftp()
        except (ConnectionError, paramiko.SSHException, OSError) as e:
            res["error"] = str(e)
            res["conn"] = True
            return res
        try:
            jobs = prepare(c0, sftp0)
        except _Fatal as e:
            res["error"] = str(e)
            return res
        except IOError as e:
            res["error"] = "准备失败：%s" % e
            return res
        finally:
            sshhosts._close_quiet(sftp0)
        todo = [j for j in jobs if not j.skip]
        res["files"] = len(jobs)
        res["skipped"] = len(jobs) - len(todo)
        res["total_bytes"] = sum(j.size for j in jobs)
        meter = _Meter(res["total_bytes"], len(jobs), emit)
        meter.credit(sum(j.size for j in jobs if j.skip))
        meter.files_done = res["skipped"]
        q = queue.Queue()
        for j in todo:
            q.put(j)
        lock = threading.Lock()

        def record(job, status, err=None):
            with lock:
                if status == "failed":
                    res["failed"].append({"file": job.src if kind == "upload" else job.dst, "remote": job.dst if kind == "upload" else job.src, "error": str(err)})
                else:
                    res[status] += 1
            meter.file_finished()

        def worker(i):
            chan = _Chan(conns, i % connections, parallel)
            try:
                while not stop.is_set():
                    try:
                        job = q.get_nowait()
                    except queue.Empty:
                        return
                    last = None
                    for attempt in range(1, RETRIES + 1):
                        try:
                            record(job, put(chan, job, meter, stop))
                            last = None
                            break
                        except Cancelled:
                            return
                        except (_LocalError, _Fatal) as e:
                            last = e
                            break
                        except Exception as e:                           # noqa: BLE001
                            last = e
                            if not _retryable(e) or attempt == RETRIES:
                                break
                            log.info("%s %s 第 %d 次失败，重试：%s: %s", kind, job.src, attempt, type(e).__name__, e)
                            if kind == "upload" and isinstance(e, OSError) and getattr(e, "errno", None) is None and chan.wsz > SAFE_SZ and meter.sent < (8 << 20):
                                chan.wsz = SAFE_SZ                       # 刚开始就失败：多半是对方不收大写请求，退回 32KB
                            chan.reset()
                            time.sleep(min(2 * attempt, 8))
                    if last is not None:
                        record(job, "failed", last)
            finally:
                chan.reset()

        n = min(parallel, max(1, len(todo)))
        ths = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
        for t in ths:
            t.start()
        try:
            while any(t.is_alive() for t in ths):
                for t in ths:
                    t.join(0.3)
        except KeyboardInterrupt:
            stop.set()
            raise
        meter.final()
        res["sent_bytes"] = meter.sent
        res["ok"] = not res["failed"] and not stop.is_set()
        if stop.is_set():
            res["error"] = "已取消。"
        return res
    finally:
        conns.close()
        res["seconds"] = round(time.time() - t0, 1)


# ---------------------------------------------------------------- 上传
def _plan_up(sftp, locals_, remote_dir, mode):
    """返回 (jobs, dirs)。dirs：要先建好的远端目录（有序）。"""
    sshhosts._mkdirs(sftp, remote_dir)
    cache = {}                                               # 远端目录 → {名字: 属性}；None = 目录不存在（里面全是新的）
    taken = {}                                               # 远端目录 → 本次已经分配出去的名字

    def listing(d):
        if d not in cache:
            try:
                cache[d] = {a.filename: a for a in sftp.listdir_attr(d)}
            except IOError:
                cache[d] = None
        return cache[d]

    def unique(rdir, name, isdir=False):
        ent = listing(rdir) or {}
        used = taken.setdefault(rdir, set())
        base, ext = (name, "") if isdir else posixpath.splitext(name)      # 文件夹的点不是扩展名
        if posixpath.splitext(base)[1].lower() == ".tar":
            base, ext = base[:-4], base[-4:] + ext
        cand, k = name, 2
        while cand in ent or cand in used:
            cand = "%s (%d)%s" % (base, k, ext)
            k += 1
        used.add(cand)
        return cand

    jobs, dirs, seen = [], [], set()

    def add_dir(d):
        if d not in seen:
            seen.add(d)
            dirs.append(d)

    def add_file(src, rdir, name, rename):
        st = os.stat(src)
        if rename:
            jobs.append(Job(src, posixpath.join(rdir, unique(rdir, name)), st.st_size, st.st_mtime))
            return
        a = (listing(rdir) or {}).get(name)
        dst = posixpath.join(rdir, name)
        if mode == "skip" and a is not None:
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, skip=True))
        elif mode == "resume" and a is not None and a.st_size == st.st_size and (a.st_mtime or 0) >= st.st_mtime - 2:
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, skip=True))          # 大小一样且远端不比本地旧：当作传完了
        else:
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, resume=(mode == "resume")))

    for p in locals_:
        p = os.path.normpath(p)
        name = os.path.basename(p)
        if os.path.isdir(p):
            top = posixpath.join(remote_dir, unique(remote_dir, name, True) if mode == "rename" else name)
            add_dir(top)
            for root, dnames, fnames in os.walk(p):
                dnames.sort()
                rel = os.path.relpath(root, p).replace(os.sep, "/")
                rdir = top if rel == "." else posixpath.join(top, rel)
                add_dir(rdir)
                for fn in sorted(fnames):
                    full = os.path.join(root, fn)
                    if os.path.isfile(full):
                        add_file(full, rdir, fn, rename=False)
        elif os.path.isfile(p):
            add_file(p, remote_dir, name, rename=(mode == "rename"))
    return jobs, dirs


def _tail_matches_remote(sftp, tmp, fi, offset):
    """上传续传：断点前最后一段数据，本地和远端是不是一样（不一样就不能从这里续）。"""
    n = min(offset, TAIL_CHECK)
    try:
        with sftp.open(tmp, "rb") as fr:
            fr.seek(offset - n)
            remote = fr.read(n)
    except IOError:
        return False
    fi.seek(offset - n)
    return fi.read(n) == remote


def _put(chan, job, meter, stop):
    """上传一个文件：写成 .cl-part → 校验大小 → 改名。返回 'done' / 'resumed'。"""
    sftp = chan.get()
    tmp = job.dst + PART
    try:
        fi = open(job.src, "rb")
    except OSError as e:
        raise _LocalError("读不了本地文件 %s：%s" % (job.src, e))
    name = os.path.basename(job.src)
    with fi:
        offset = 0
        if job.resume:
            try:
                rs = sftp.stat(tmp).st_size or 0
            except IOError:
                rs = 0
            if 0 < rs < job.size and _tail_matches_remote(sftp, tmp, fi, rs):
                offset = rs
        fi.seek(offset)
        meter.credit(offset)
        try:
            fo = sftp.open(tmp, "r+" if offset else "wb", bufsize=0)
        except IOError as e:
            if getattr(e, "errno", None) in (13, 21, 30):                    # 没权限 / 是目录 / 只读文件系统
                raise _Fatal("远端不让写 %s：%s" % (tmp, e))
            raise
        if offset:
            fo.seek(offset)
        try:
            fo.set_pipelined(True)
            paramiko.sftp_file.SFTPFile.MAX_REQUEST_SIZE = chan.wsz
            buf = fi.read(chan.wsz)
            while buf:
                if stop.is_set():
                    raise Cancelled()
                fo.write(buf)
                meter.add(len(buf), name)
                buf = fi.read(chan.wsz)
        finally:
            try:
                fo.close()
            except Exception:                                                # noqa: BLE001
                pass
    got = sftp.stat(tmp).st_size
    if got != job.size:
        raise IOError("传完后远端大小不对：%s 是 %s 字节，应为 %s" % (tmp, got, job.size))
    try:
        sftp.posix_rename(tmp, job.dst)
    except IOError:
        try:
            sftp.remove(job.dst)
        except IOError:
            pass
        sftp.rename(tmp, job.dst)
    return "resumed" if offset else "done"


def upload(alias, locals_, remote_dir, mode="rename", parallel=4, connections=1, emit=None, stop=None):
    """返回 {ok, uploaded, resumed, skipped, failed:[{file,remote,error}], sent_bytes, total_bytes, seconds, files, error?}。"""
    def prepare(_c, sftp):
        jobs, dirs = _plan_up(sftp, locals_, remote_dir, mode)
        for d in dirs:
            sshhosts._mkdirs(sftp, d)
        return jobs
    r = _run(alias, prepare, _put, "upload", parallel, connections, emit, stop)
    r["uploaded"] = r.pop("done")
    return r


# ---------------------------------------------------------------- 下载
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.I)


_MAX_NAME = 255 - len(PART)       # 文件名最长 255 字节（ext4 的限制，NTFS 的限制是 255 个字符，字节数不超就都不超）；临时文件要加 .cl-part，所以再留出余量


def _fix_trailing(s):
    """结尾的点和空格 Windows 会悄悄吃掉：换成一个 _（不是直接删，免得 'a.' 和 'a' 撞名）。"""
    t = s.rstrip(" .")
    return s if t == s else t + "_"


def _safe_name(n):
    """远端文件名 → 本地（Windows）能用的文件名。规则借自 LocalSend 的 util/filename.rs（Apache-2.0，自己重写）：
    先做 Unicode NFC 归一（macOS 远端的文件名是分解形式，在 Windows 上会和别处的同名文件对不上）；非法字符和所有控制字符换成 _；
    结尾的点/空格换成 _；Windows 保留名（CON、NUL、COM1…）前面加 _；超过 255 字节按字符边界截断；空名、. 和 .. 用 untitled。"""
    out = unicodedata.normalize("NFC", n)
    out = "".join("_" if (ch in '<>:"/\\|?*' or unicodedata.category(ch) == "Cc") else ch for ch in out)
    out = _fix_trailing(out)
    if _RESERVED.match(out):
        out = "_" + out
    b = out.encode("utf-8")
    if len(b) > _MAX_NAME:
        out = _fix_trailing(b[:_MAX_NAME].decode("utf-8", "ignore"))
    return out if out not in ("", ".", "..") else "untitled"


def _remote_tree(c, sftp, path, denied=None):
    """列出 path 下的所有东西：[(相对路径, 是目录, 大小, mtime)]（不含起点自己）。先用一条 find（快几十倍，Linux/macOS），失败退回逐层 listdir。
    符号链接会跟随（和 scp -r 一样）。denied：给个列表就把没权限进去的地方记进去（不给就悄悄跳过）。"""
    import shlex
    cmd = "LC_ALL=C find -L %s -printf '%%y\\t%%s\\t%%T@\\t%%P\\0'%s" % (shlex.quote(path), " 2>/dev/null" if denied is None else "")
    try:
        _i, so, se = c.exec_command(cmd, timeout=900)
        said = []
        t = threading.Thread(target=lambda: said.append(se.read()), daemon=True)     # 和标准输出同时读：报错多了不读走，对方会卡住
        t.start()
        raw = so.read()
        code = so.channel.recv_exit_status()
        if code in (0, 1) and raw:
            if denied is not None:
                t.join(10)
                denied += [x for x in b"".join(said).decode("utf-8", "replace").split("\n") if x.endswith("Permission denied")]
            out = []
            for rec in raw.split(b"\x00"):
                if not rec:
                    continue
                try:
                    y, size, mt, rel = rec.decode("utf-8", "replace").split("\t", 3)
                except ValueError:
                    continue
                if not rel:
                    continue
                if y == "d":
                    out.append((rel, True, 0, float(mt or 0)))
                elif y == "f":
                    out.append((rel, False, int(size or 0), float(mt or 0)))
            return out
    except Exception:                                                        # noqa: BLE001
        pass
    import stat as statmod
    out = []

    def walk(rp, rel):
        for a in sorted(sftp.listdir_attr(rp), key=lambda x: x.filename):
            p = posixpath.join(rp, a.filename)
            r = posixpath.join(rel, a.filename) if rel else a.filename
            mode = a.st_mode or 0
            if statmod.S_ISLNK(mode):
                try:
                    a = sftp.stat(p)
                    mode = a.st_mode or 0
                    if statmod.S_ISDIR(mode) and (sftp.normalize(rp).rstrip("/") + "/").startswith(sftp.normalize(p).rstrip("/") + "/"):
                        continue                                             # 链接指回自己的上层：跟进去就绕圈了（find -L 也会跳过）
                except IOError:
                    continue
            if statmod.S_ISDIR(mode):
                out.append((r, True, 0, a.st_mtime or 0))
                walk(p, r)
            elif statmod.S_ISREG(mode):
                out.append((r, False, a.st_size or 0, a.st_mtime or 0))
    walk(path, "")
    return out


def _plan_down(c, sftp, remotes, local_dir, mode):
    """返回 jobs（本地目录已建好）。"""
    import stat as statmod
    try:
        os.makedirs(local_dir, exist_ok=True)
    except OSError as e:
        raise _Fatal("不能创建本地目录 %s：%s" % (local_dir, e))
    taken = {}

    def local_name(ldir, name, rename):
        name = _safe_name(name)
        used = taken.setdefault(ldir, set())
        base, ext = os.path.splitext(name)
        cand, k = name, 2
        while cand in used or (rename and os.path.exists(os.path.join(ldir, cand))):
            cand = "%s (%d)%s" % (base, k, ext)
            k += 1
        used.add(cand)
        return cand

    jobs = []

    def add_file(rpath, ldir, name, size, mtime, rename):
        dst = os.path.join(ldir, local_name(ldir, name, rename))
        exists = os.path.isfile(dst)
        if not rename and exists and mode == "skip":
            jobs.append(Job(rpath, dst, size, mtime, skip=True))
        elif not rename and exists and mode == "resume" and os.path.getsize(dst) == size and os.path.getmtime(dst) >= mtime - 2:
            jobs.append(Job(rpath, dst, size, mtime, skip=True))              # 大小一样且本地不比远端旧：当作下完了
        else:
            jobs.append(Job(rpath, dst, size, mtime, resume=(mode == "resume")))

    for rp in remotes:
        rp = rp.rstrip("/") or "/"
        try:
            a = sftp.stat(rp)
        except IOError:
            raise _Fatal("远端路径不存在：%s" % rp)
        name = posixpath.basename(rp) or "root"
        if statmod.S_ISDIR(a.st_mode or 0):
            top = os.path.join(local_dir, local_name(local_dir, name, mode == "rename"))
            os.makedirs(top, exist_ok=True)
            for rel, is_dir, size, mtime in _remote_tree(c, sftp, rp):
                parts = [_safe_name(x) for x in rel.split("/")]
                target = os.path.join(top, *parts)
                if is_dir:
                    os.makedirs(target, exist_ok=True)
                else:
                    ldir = os.path.dirname(target)
                    os.makedirs(ldir, exist_ok=True)
                    taken.setdefault(ldir, set())
                    # 目录内的文件名已经 _safe_name 过；这里只防撞名
                    add_file(posixpath.join(rp, rel), ldir, posixpath.basename(rel), size, mtime, rename=False)
        else:
            add_file(rp, local_dir, name, a.st_size or 0, a.st_mtime or 0, rename=(mode == "rename"))
    return jobs


def _tail_matches_local(fr, tmp, offset):
    """下载续传：本地 .cl-part 断点前最后一段数据和远端同一段是不是一样。"""
    n = min(offset, TAIL_CHECK)
    try:
        with open(tmp, "rb") as f:
            f.seek(offset - n)
            local = f.read(n)
    except OSError:
        return False
    try:
        fr.seek(offset - n)
        remote = fr.read(n)
    except IOError:
        return False
    return remote == local


def _get(chan, job, meter, stop):
    """下载一个文件：写成 .cl-part → 校验大小 → 改名。返回 'done' / 'resumed'。"""
    sftp = chan.get()
    tmp = job.dst + PART
    name = os.path.basename(job.dst)
    try:
        os.makedirs(os.path.dirname(job.dst), exist_ok=True)
    except OSError as e:
        raise _LocalError("不能创建本地目录 %s：%s" % (os.path.dirname(job.dst), e))
    try:
        fr = sftp.open(job.src, "rb")
    except IOError as e:
        if getattr(e, "errno", None) in (2, 13):
            raise _Fatal("远端读不了 %s：%s" % (job.src, e))
        raise
    with fr:
        offset = 0
        if job.resume:
            try:
                ls = os.path.getsize(tmp)
            except OSError:
                ls = 0
            if 0 < ls < job.size and _tail_matches_local(fr, tmp, ls):
                offset = ls
        try:
            fo = open(tmp, "r+b" if offset else "wb")
            if offset:
                fo.seek(offset)
        except OSError as e:
            raise _LocalError("写不了本地文件 %s：%s" % (tmp, e))
        meter.credit(offset)
        try:
            if offset < job.size:
                fr.seek(offset)
                fr.prefetch(job.size, max_concurrent_requests=chan.prefetch)
                while True:
                    if stop.is_set():
                        raise Cancelled()
                    data = fr.read(READ_SZ)
                    if not data:
                        break
                    try:
                        fo.write(data)
                    except OSError as e:
                        raise _LocalError("写本地文件失败 %s：%s" % (tmp, e))
                    meter.add(len(data), name)
        finally:
            fo.close()
    got = os.path.getsize(tmp)
    if got != job.size:
        raise IOError("下载后本地大小不对：%s 是 %s 字节，应为 %s（远端文件可能在变）" % (tmp, got, job.size))
    try:
        os.replace(tmp, job.dst)
    except OSError as e:
        raise _LocalError("改名失败 %s → %s：%s（目标可能正被别的程序占用）" % (tmp, job.dst, e))
    return "resumed" if offset else "done"


def download(alias, remotes, local_dir, mode="rename", parallel=4, connections=1, emit=None, stop=None):
    """返回 {ok, downloaded, resumed, skipped, failed:[{file,remote,error}], sent_bytes, total_bytes, seconds, files, error?}。"""
    def prepare(c, sftp):
        return _plan_down(c, sftp, remotes, local_dir, mode)
    r = _run(alias, prepare, _get, "download", parallel, connections, emit, stop)
    r["downloaded"] = r.pop("done")
    return r
