# -*- coding: utf-8 -*-
"""命令行专用的批量上传：多文件并发 + 断点续传（coderland fs upload --parallel / --resume ...）。

和界面用的 sshhosts.upload 分开：那个是“一个文件接一个文件、同名自动改名”，适合界面；这里为大批量传输（几百 GB、上万个小文件）：
  · 并发：一条 SSH 连接上开多条 SFTP 通道（--connections 可以再开多条连接），多个文件同时传；
  · 断点续传：每个文件先写成 “原名.cl-part”，传完校验大小再改名；中断后用 --resume 重跑同一条命令，传完的跳过，没传完的从断点接着传；
  · 一次命令里复用连接，连接断了自动重连、失败的文件自动重试（最多 4 次），最后统一汇报失败的有哪些；
  · 写请求加大到 128KB（paramiko 默认 32KB），对方不接受时自动退回 32KB。
同名策略（mode）：rename（默认，同名自动加序号，不覆盖）/ overwrite（覆盖）/ skip（已有就跳过，不比大小）/ resume（传完的跳过，没传完的续传）。
"""
import logging
import os
import posixpath
import queue
import socket
import threading
import time

import paramiko

from majing.core import sshhosts

log = logging.getLogger("majing.xfer")

PART = ".cl-part"                 # 传输中的临时后缀
WRITE_SZ = 128 * 1024
SAFE_SZ = 32 * 1024
RETRIES = 4
TAIL_CHECK = 1 << 20              # 续传前比对断点前最后这么多字节，对不上就从头来（防止断点处的数据不完整）


class Cancelled(Exception):
    pass


class _LocalError(Exception):
    """本地文件读不了：重试没用。"""


class _Fatal(Exception):
    """远端明确拒绝（没权限、路径是个文件夹……）：重试没用。"""


class _Meter:
    """全局进度（线程安全）。done_total 含“已经在对方那边”的字节（跳过的、续传的前半截），speed 只按本次真正发出去的字节算。"""

    def __init__(self, total, files_total, emit):
        self.total, self.files_total, self.emit = total, files_total, emit
        self.done = 0
        self.sent = 0
        self.files_done = 0
        self.t0 = self.last = time.time()
        self.names = {}
        self.lock = threading.Lock()

    def credit(self, n):                     # 已经在对方那边的字节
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


class _Conns:
    """一次上传用的 SSH 连接（可多条），断了自动重连。建连接串行（别一下子打一堆未认证连接到对方 sshd）。"""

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
                c, _ = sshhosts.connect(sshhosts._params(self.alias))
                self.clients[i] = c
            return c

    def close(self):
        for c in self.clients:
            if c is not None:
                sshhosts._close_quiet(c)


class _Chan:
    """一个 worker 独占的 SFTP 通道；坏了就换。"""

    def __init__(self, conns, idx):
        self.conns, self.idx, self.sftp = conns, idx, None
        self.wsz = WRITE_SZ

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


# ---------------------------------------------------------------- 计划
class Job:
    __slots__ = ("src", "dst", "size", "mtime", "resume", "skip")

    def __init__(self, src, dst, size, mtime, resume=False, skip=False):
        self.src, self.dst, self.size, self.mtime, self.resume, self.skip = src, dst, size, mtime, resume, skip


def _plan(sftp, locals_, remote_dir, mode):
    """返回 (jobs, dirs)。dirs：要先建好的远端目录（有序）。jobs 里 skip=True 的是不用传的。"""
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

    def unique(rdir, name):
        ent = listing(rdir) or {}
        used = taken.setdefault(rdir, set())
        base, ext = posixpath.splitext(name)
        cand, k = name, 2
        while cand in ent or cand in used:
            cand = "%s (%d)%s" % (base, k, ext)
            k += 1
        used.add(cand)
        return cand

    jobs, dirs, seen_dirs = [], [], set()

    def add_dir(d):
        if d not in seen_dirs:
            seen_dirs.add(d)
            dirs.append(d)

    def add_file(src, rdir, name, rename):
        st = os.stat(src)
        if rename:
            name = unique(rdir, name)
            jobs.append(Job(src, posixpath.join(rdir, name), st.st_size, st.st_mtime))
            return
        ent = listing(rdir) or {}
        a = ent.get(name)
        dst = posixpath.join(rdir, name)
        if mode == "skip" and a is not None:
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, skip=True))
        elif mode == "resume" and a is not None and (a.st_size == st.st_size) and ((a.st_mtime or 0) >= st.st_mtime - 2):
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, skip=True))          # 大小一样且远端不比本地旧：当作传完了
        else:
            jobs.append(Job(src, dst, st.st_size, st.st_mtime, resume=(mode == "resume")))

    for p in locals_:
        p = os.path.normpath(p)
        name = os.path.basename(p)
        if os.path.isdir(p):
            top_name = unique(remote_dir, name) if mode == "rename" else name
            top = posixpath.join(remote_dir, top_name)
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


# ---------------------------------------------------------------- 传一个文件
def _tail_matches(sftp, tmp, fi, offset):
    """断点前最后一段数据，本地和远端是不是一样（不一样就不能从这里续）。"""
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
    """传一个文件：写成 .cl-part → 校验大小 → 改名。返回 'uploaded' / 'resumed'。"""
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
            if 0 < rs < job.size and _tail_matches(sftp, tmp, fi, rs):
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
    return "resumed" if offset else "uploaded"


def _retryable(e):
    return isinstance(e, (EOFError, socket.error, paramiko.SSHException, IOError, OSError)) and not isinstance(e, (_LocalError, _Fatal, Cancelled))


# ---------------------------------------------------------------- 总入口
def upload(alias, locals_, remote_dir, mode="rename", parallel=4, connections=1, emit=None, stop=None):
    """返回 {ok, uploaded, resumed, skipped, failed:[{file,remote,error}], sent_bytes, total_bytes, seconds, error?}。"""
    emit = emit or (lambda d: None)
    stop = stop or threading.Event()
    t0 = time.time()
    parallel = max(1, min(int(parallel or 1), 8))                 # sshd 默认 MaxSessions=10，留几个给别的会话
    connections = max(1, min(int(connections or 1), 4))
    conns = _Conns(alias, connections)
    res = {"ok": False, "uploaded": 0, "resumed": 0, "skipped": 0, "failed": [], "sent_bytes": 0, "total_bytes": 0, "seconds": 0, "files": 0}
    try:
        try:
            c0 = conns.client(0)
            sftp0 = c0.open_sftp()
        except (ConnectionError, paramiko.SSHException, OSError) as e:
            res["error"] = str(e)
            res["conn"] = True
            return res
        try:
            jobs, dirs = _plan(sftp0, locals_, remote_dir, mode)
            for d in dirs:
                sshhosts._mkdirs(sftp0, d)
        except IOError as e:
            res["error"] = "准备远端目录失败：%s" % e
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
                    res["failed"].append({"file": job.src, "remote": job.dst, "error": str(err)})
                else:
                    res[status] += 1
            meter.file_finished()

        def worker(i):
            chan = _Chan(conns, i % connections)
            try:
                while not stop.is_set():
                    try:
                        job = q.get_nowait()
                    except queue.Empty:
                        return
                    last = None
                    for attempt in range(1, RETRIES + 1):
                        try:
                            record(job, _put(chan, job, meter, stop))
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
                            log.info("上传 %s 第 %d 次失败，重试：%s: %s", job.src, attempt, type(e).__name__, e)
                            if isinstance(e, OSError) and getattr(e, "errno", None) is None and chan.wsz > SAFE_SZ and meter.sent < (8 << 20):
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
