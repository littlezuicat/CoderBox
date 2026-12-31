# -*- coding: utf-8 -*-
"""上传、下载，和剪贴板里的文件。"""
import os
import posixpath
import re
import shlex
import stat as statmod
import tarfile
import tempfile
import threading
import time

from . import sshfs_base
from majing.core.sshconn import _params, _run, connect
from majing.core.sshpool import NoSftp


GONE = "目标文件夹已经不在了。"


class Cancelled(Exception):
    pass


def _unique_local(p, reserved=()):
    if not os.path.lexists(p) and os.path.normcase(p) not in reserved:
        return p
    base, ext = os.path.splitext(p)
    k = 2
    while os.path.exists("%s (%d)%s" % (base, k, ext)):
        k += 1
    return "%s (%d)%s" % (base, k, ext)


class _Meter:
    def __init__(self, total, emit, cancelled):
        self.total, self.done, self.emit, self.cancelled = total, 0, emit, cancelled
        self.t0 = self.last = time.time()
        self.file = ""

    def step(self, n):
        self.done += n
        if self.cancelled():
            raise Cancelled()
        now = time.time()
        if now - self.last >= 0.25:
            self.last = now
            self.emit({"sent": self.done, "total": self.total, "speed": self.done / max(now - self.t0, 0.001), "file": self.file})


def _upload_tar(c, ag, locals_, dest, total, emit, stop):
    """先解到目标文件夹里的一个临时目录（磁盘满、断线都只坏它），tar 说全写好了，再改名放到位。"""
    names = [os.path.basename(os.path.normpath(p)) for p in locals_]
    if len(set(names)) != len(names) or any(sshfs_base._bad_name(n) for n in names):
        raise ValueError("有重名的文件，分开传。")
    m = _Meter(total, emit, stop.is_set)
    ch = c.get_transport().open_session(timeout=15)
    tmp, count, err = "", 0, b""
    try:
        ch.settimeout(60)
        ch.exec_command('[ -d %s ] || exit 97; [ -w %s ] || exit 98; d=$(mktemp -d %s/.mj-up.XXXXXXXX) || exit 1; echo "$d"; exec tar -xmf - --no-same-owner -C "$d"' % ((shlex.quote(dest),) * 3))

        class Out:
            def write(self, b):
                if ch.exit_status_ready():
                    raise EOFError
                ch.sendall(b)
                return len(b)

        def norm(t):
            nonlocal count
            t.uid = t.gid = 0
            t.uname = t.gname = ""
            t.mode = 0o755 if t.isdir() else 0o644
            if stop.is_set():
                raise Cancelled()
            if t.isfile():
                count += 1
                m.file = posixpath.basename(t.name)
                m.step(t.size)
            return t if t.isdir() or t.isfile() else None
        try:
            with tarfile.open(fileobj=Out(), mode="w|", format=tarfile.GNU_FORMAT, encoding="utf-8", errors="surrogateescape", dereference=True) as t:
                for p, n in zip(locals_, names):
                    t.add(os.path.normpath(p), n, filter=norm)
        except EOFError:
            pass                                                 # 对方先退了（没权限、磁盘满）：下面读它说了什么
        ch.shutdown_write()
        out = b""
        while True:
            b = ch.recv(4096)
            if not b:
                break
            out += b
        while ch.recv_stderr_ready():
            err += ch.recv_stderr(4096)
        tmp = out.decode("utf-8", "replace").strip()
        code = ch.recv_exit_status()
        if code != 0:
            if code in (97, 98):
                raise IOError(GONE if code == 97 else "目标文件夹没有写入权限。")
            if re.search(rb"No space left|Disk quota", err) or "没有空间" in err.decode("utf-8", "replace"):
                raise IOError("对方磁盘满了。")
            raise IOError(err.decode("utf-8", "replace").strip()[-300:] or "对方没有写完")
        r = ag.call("mv", ps=[posixpath.join(tmp, n) for n in names], d=dest)
        if not r or r[0].get("err1") or len(r[0].get("pairs", ())) != len(names):
            raise IOError(r[0]["err1"][2] if r and r[0].get("err1") else "没能放到目标文件夹")
        emit({"sent": total, "total": total, "speed": 0, "file": ""})
        return {"ok": True, "count": count}
    finally:
        ch.close()
        if re.search(r"/\.mj-up\.\w{8}$", tmp):
            threading.Thread(target=lambda: _run(c, "rm -rf -- " + shlex.quote(tmp), 20), daemon=True).start()


def upload(alias, locals_, remote_dir, emit, cancelled):
    """把本地文件/文件夹传到对方的 remote_dir。已有同名就自动改名，不覆盖。返回 {ok, count, error}。
    小文件打成一条流传过去再解开（一个个传，每个要来回五六趟）；大文件自己开一条连接多通道传，别把打开文件挤慢。"""
    from majing.core import xfer
    n = size = 0
    for p in locals_:
        for root, _d, files in (os.walk(p) if os.path.isdir(p) else [(os.path.dirname(p), [], [os.path.basename(p)])]):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(root, f))
                    n += 1
                except OSError:
                    pass
    small = size <= 4 << 20 or (n > 1 and size / n < 1 << 20)
    stop, done = _cancel_event(cancelled)
    try:
        c, ag = sshfs_base._agent(alias) if small else (None, None)
        if ag:
            return _upload_tar(c, ag, locals_, posixpath.normpath(remote_dir), size, emit, stop)
        r = sshfs_base._fs_op(alias, lambda sftp, _c: {} if sshfs_base._remote_exists(sftp, remote_dir) else {"gone": True})
        if not r["ok"] or r.get("gone"):                             # 不查的话会顺手把整条路径建出来，文件传到一个没人看得见的地方
            return {"ok": False, "error": r.get("error") or "上传失败：" + GONE}
        r = xfer.upload(alias, locals_, remote_dir, parallel=8, emit=emit, stop=stop)
    except (ConnectionError, NoSftp) as e:
        return {"ok": False, "error": str(e)}
    except Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": "上传失败：%s" % e}
    finally:
        done.set()
    if stop.is_set():
        return {"ok": False, "error": "已取消。", "cancelled": True}
    if not r["ok"]:
        bad = r["failed"]
        return {"ok": False, "count": r["uploaded"], "error": r.get("error") or "%d 个文件没传上去：%s：%s" % (len(bad), os.path.basename(bad[0]["file"]), bad[0]["error"])}
    return {"ok": True, "count": r["uploaded"]}


class ClipSource:
    """“复制服务器上的文件”的数据来源（给 vclip 用）：复制时什么都不读；粘贴时系统才来要文件清单和内容，这时才连服务器读。
    用一条独立的连接（不占文件页那条长连接），断了会在下次读的时候自动重连；剪贴板被顶掉时 close()。"""

    def __init__(self, alias, items):
        self.alias, self.items = alias, items
        self._c = self._sftp = None
        self._ents = []
        self._listed = False
        self._list_lock = threading.RLock()

    def _conn(self):
        t = self._c.get_transport() if self._c else None
        if self._sftp is None or t is None or not t.is_active():
            self.close()
            self._c, _ = connect(_params(self.alias))
            self._sftp = self._c.open_sftp()
        return self._sftp

    def prefetch(self):
        """后台先把文件清单列好（拖出去时用：用户一松手系统就要清单，现列大目录会让界面等很久）。"""
        threading.Thread(target=lambda: self._safe_list(), daemon=True).start()

    def _safe_list(self):
        try:
            self.list_entries()
        except Exception:                                            # noqa: BLE001
            pass

    def list_entries(self):
        with self._list_lock:
            if self._listed:
                return self._ents
            self._ents = self._do_list()
            self._listed = True
            return self._ents

    def _find_dir(self, it):
        """一条 find 命令列完整棵目录（Linux/macOS）：比逐层 SFTP listdir 快几十倍；出错返回 None 让调用方退回逐层列。"""
        import shlex
        cmd = "find %s -printf '%%y\\t%%Y\\t%%s\\t%%T@\\t%%P\\0' 2>/dev/null" % shlex.quote(it["path"])
        try:
            _i, so, _e = self._c.exec_command(cmd, timeout=600)
            raw = so.read()
            if so.channel.recv_exit_status() not in (0, 1) or not raw:
                return None
        except Exception:                                            # noqa: BLE001
            return None
        out = []
        for rec in raw.split(b"\x00"):
            if not rec:
                continue
            try:
                y, yy, size, mt, rel = rec.decode("utf-8", "replace").split("\t", 4)
            except ValueError:
                continue
            if not rel:                                              # 起点本身
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": float(mt or 0), "path": it["path"]})
                continue
            full = posixpath.join(it["path"], rel)
            if y == "d" or (y == "l" and yy == "d"):
                if y == "l":
                    continue                                         # 指向文件夹的符号链接不展开（避免绕圈）
                out.append({"rel": it["name"] + "/" + rel, "isdir": True, "size": 0, "mtime": float(mt or 0), "path": full})
            elif y == "f" or (y == "l" and yy == "f"):                 # 管道、设备不要：读它会一直等下去
                sz = int(size or 0)
                if y == "l":                                         # 符号链接：读的是它指向的文件，大小要取目标的
                    try:
                        sz = self._sftp.stat(full).st_size or 0
                    except Exception:                                # noqa: BLE001
                        continue
                out.append({"rel": it["name"] + "/" + rel, "isdir": False, "size": sz, "mtime": float(mt or 0), "path": full})
        return out

    def _do_list(self):
        sftp = self._conn()
        out = []

        def walk(rpath, rel):
            for a in sorted(sftp.listdir_attr(rpath), key=lambda x: x.filename):
                p, r = posixpath.join(rpath, a.filename), rel + "/" + a.filename
                if statmod.S_ISDIR(a.st_mode or 0):
                    out.append({"rel": r, "isdir": True, "size": 0, "mtime": a.st_mtime or 0, "path": p})
                    walk(p, r)
                elif statmod.S_IFMT(a.st_mode or 0) in (0, statmod.S_IFREG, statmod.S_IFLNK):
                    out.append({"rel": r, "isdir": False, "size": a.st_size or 0, "mtime": a.st_mtime or 0, "path": p})
        for it in self.items:
            if it["dir"]:
                got = self._find_dir(it)
                if got is not None:
                    out.extend(got)
                    continue
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": 0, "path": it["path"]})
                walk(it["path"], it["name"])
            else:
                st = sftp.stat(it["path"])
                out.append({"rel": it["name"], "isdir": False, "size": st.st_size or 0, "mtime": st.st_mtime or 0, "path": it["path"]})
        return out

    def open(self, i):
        e = self._ents[i]
        f = self._conn().open(e["path"], "rb")
        try:
            # 顺序读：并发预取。在途请求数要给够：paramiko 满了就 sleep(0.01) 轮询，48 个时实测只有 ~12 MB/s，
            # 200 以上 ~95 MB/s（1Gbps 内网跑满）；每个请求 32KB，400 个 ≈ 12.8MB，内存有界
            f.prefetch(e["size"], max_concurrent_requests=400)
        except Exception:                                            # noqa: BLE001
            pass
        return f

    def close(self):
        c, self._c, self._sftp = self._c, None, None
        if c is not None:
            try:
                c.close()
            except Exception:                                        # noqa: BLE001
                pass


def _cancel_event(cancelled):
    """把“取消了没有”的函数变成传输用的停止标记。返回 (stop, done)，done 用完要 set。"""
    stop, done = threading.Event(), threading.Event()

    def watch():
        while not done.wait(0.2):
            if cancelled():
                stop.set()
                return
    threading.Thread(target=watch, daemon=True).start()
    return stop, done


def download(alias, items, local_dir, emit, cancelled):
    """items: [{path, name, dir}]。保存到 local_dir，同名自动改名，Windows 不认的字符换成 _；个别下不了的不耽误其余的。"""
    from majing.core import xfer
    stop, done = _cancel_event(cancelled)
    try:
        r = xfer.download(alias, [it["path"] for it in items], local_dir, parallel=8, emit=emit, stop=stop)
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": "下载失败：%s" % e}
    finally:
        done.set()
    if stop.is_set():
        return {"ok": False, "error": "已取消。", "cancelled": True}
    r["downloaded"] += r["resumed"]
    bad = [(posixpath.basename(x["remote"]), x["error"]) for x in r["failed"]] + [(x, "没有权限") for x in r.get("denied") or []]
    if r.get("error") or bad:
        return {"ok": False, "count": r["downloaded"], "error": r.get("error") or "下载了 %d 个，还有 %d 个没下载下来：%s：%s" % (r["downloaded"], len(bad), *bad[0])}
    return {"ok": True, "count": r["downloaded"], "links": len(r["links"])}
