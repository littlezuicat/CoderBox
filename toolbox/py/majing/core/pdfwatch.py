# -*- coding: utf-8 -*-
"""盯着指定的文件夹，里面的 PDF 全部做划词修复（选中时就在的、以后新来的都算）：原件先收进回收站（pdfrecycle.py），再在原文件上换成修好的内容，文件名不变。

- 处理过的（修好的、判定不改的）记下大小和时间，不再看第二遍；内容变了才重新看。
- 只改认得出是英文论文的；加密、打开时要修补（多半还没下完）、太大、有页面没修成的也不改。
- 没修完就被打开：文件一写完就用 Hold 占住，对方的程序停在“正在打开”，修完放开后它读到的就是修好的，不弹任何错。
- 不装监听库，看文件夹靠扫描。由后台组件（pdfagent.py）驱动，工具箱界面关着也在跑。
"""
import ctypes
import json
import logging
import os
import stat
import sys
import time

from majing.core import pdffix
from majing.core.pdfrecycle import writable

log = logging.getLogger("majing.pdfwatch")

EVERY = 2                              # 没有动静时几秒看一遍
SETTLE = 3                             # 结尾不像完整 PDF 的，大小和时间这么久没变才算写完
RETRY = 4                              # 文件开着或写不进，过多久再看
TRIES = 5                              # 写不进的试几次就算了（开着的一直等）
DEPTH = 3                              # 往下看几层子文件夹
KEEP = 300                             # 记录里留几条
MAX_HELD = 600                         # 一次最多占住几个，多出来的下一轮再说
CLOUD_ONLY = 0x1000 | 0x400000         # 网盘里还没下到本机的占位文件：一读就会触发下载，不碰
MAX_BYTES = 300 * 1024 * 1024
SKIPPED = {"already_fixed": "已经修过", "no_text": "没有可修的文字（多半是扫描件）", "unsupported_fonts": "字体暂不支持"}


class InUse(PermissionError):
    """别的程序正开着它。"""


def _kernel():
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = k.CreateEventW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k.CreateEventW.argtypes = [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
    k.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    k.ReadFile.argtypes = k.WriteFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    k.GetOverlappedResult.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, W.BOOL]
    k.GetFileSizeEx.argtypes = [W.HANDLE, ctypes.c_void_p]
    k.SetFilePointerEx.argtypes = [W.HANDLE, ctypes.c_longlong, ctypes.c_void_p, W.DWORD]
    k.SetFileTime.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k.SetEndOfFile.argtypes = k.FlushFileBuffers.argtypes = k.CloseHandle.argtypes = [W.HANDLE]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    return k


def in_use(path):
    """有没有程序开着这个文件。只有 Windows 能这么问，别的系统一律当没有。"""
    if sys.platform != "win32":
        return False
    k = _kernel()
    h = k.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)          # 只读、不许别人同时开
    if h == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 32                              # ERROR_SHARING_VIOLATION
    k.CloseHandle(h)
    return False


class Hold:
    """占住一个文件：别的程序这时来打开，会停在“打开”那一步等着（拿不到错误），放开后读到的是改过的内容。

    靠 Windows 的机会锁（oplock：读 + 句柄 + 写）。只有没别人开着时才给；给了之后别人的打开要等我们放手。
    占着的时候自己也不能再按路径打开它（那是在等自己），读写一律走这个句柄。程序被杀掉句柄自动关，不会卡住谁。
    不支持机会锁的盘上退化成只读写、不占住（locked 是 False）。
    """

    def __init__(self, path):
        from ctypes import wintypes as W

        class Overlapped(ctypes.Structure):
            _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t), ("Offset", W.DWORD), ("OffsetHigh", W.DWORD), ("hEvent", W.HANDLE)]

        class OplockIn(ctypes.Structure):
            _fields_ = [("version", W.USHORT), ("length", W.USHORT), ("level", W.DWORD), ("flags", W.DWORD)]

        class OplockOut(ctypes.Structure):
            _fields_ = [("version", W.USHORT), ("length", W.USHORT), ("original", W.DWORD), ("new", W.DWORD), ("flags", W.DWORD),
                        ("access", W.DWORD), ("share", W.USHORT)]

        self._Overlapped = Overlapped
        self._k = k = _kernel()
        self._h, self._ov, self.locked = self._open(path), None, False
        self._ov = Overlapped(hEvent=k.CreateEventW(None, True, False, None))   # 占着的整段时间里这几块内存都得活着
        self._in = OplockIn(1, ctypes.sizeof(OplockIn), 0x7, 0x1)
        self._out = OplockOut()
        ok = k.DeviceIoControl(self._h, 0x00090240, ctypes.byref(self._in), ctypes.sizeof(self._in),
                               ctypes.byref(self._out), ctypes.sizeof(self._out), None, ctypes.byref(self._ov))
        self.locked = not ok and ctypes.get_last_error() == 997                 # ERROR_IO_PENDING = 占住了
        if not self.locked:
            self.close()
            if in_use(path):
                raise InUse()
            self._h = self._open(path)

    def _open(self, path):
        with writable(path):
            h = self._k.CreateFileW(path, 0xC0000000, 0x7, None, 3, 0x40000000, None)   # 读写；不挡别人；overlapped
            code = ctypes.get_last_error()
        if h == ctypes.c_void_p(-1).value:
            if code == 32:
                raise InUse()
            raise ctypes.WinError(code)
        return h

    def wanted(self):
        """有别的程序在等着打开它。"""
        return bool(self.locked and self._h and self._k.WaitForSingleObject(self._ov.hEvent, 0) == 0)

    def size(self):
        n = ctypes.c_longlong()
        if not self._k.GetFileSizeEx(self._h, ctypes.byref(n)):
            raise ctypes.WinError(ctypes.get_last_error())
        return n.value

    def _io(self, fn, buf, count, offset):
        ov = self._Overlapped(Offset=offset & 0xFFFFFFFF, OffsetHigh=offset >> 32, hEvent=self._k.CreateEventW(None, True, False, None))
        done = ctypes.c_ulong()
        try:
            if not fn(self._h, buf, count, None, ctypes.byref(ov)) and ctypes.get_last_error() != 997:
                raise ctypes.WinError(ctypes.get_last_error())
            if not self._k.GetOverlappedResult(self._h, ctypes.byref(ov), ctypes.byref(done), True):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            self._k.CloseHandle(ov.hEvent)
        return done.value

    def read(self, offset=0, count=None):
        count = self.size() - offset if count is None else count
        buf = ctypes.create_string_buffer(max(count, 1))
        got = 0
        while got < count:
            n = self._io(self._k.ReadFile, ctypes.byref(buf, got), count - got, offset + got)
            if not n:
                break
            got += n
        return buf.raw[:got]

    def complete(self):
        """结尾像是一个写完了的 PDF。"""
        size = self.size()
        return size > 0 and b"%%EOF" in self.read(max(0, size - 1024))

    def write(self, data, mtime_ns):
        """原地换成 data，修改时间保持原来的：按时间排序时它还在原来的位置。"""
        buf = ctypes.create_string_buffer(data, len(data))
        done = 0
        while done < len(data):
            done += self._io(self._k.WriteFile, ctypes.byref(buf, done), len(data) - done, done)
        if not self._k.SetFilePointerEx(self._h, len(data), None, 0) or not self._k.SetEndOfFile(self._h):
            raise ctypes.WinError(ctypes.get_last_error())
        stamp = ctypes.c_ulonglong(mtime_ns // 100 + 116444736000000000)       # FILETIME 从 1601 年起，单位 100 纳秒
        self._k.SetFileTime(self._h, None, None, ctypes.byref(stamp))
        if not self._k.FlushFileBuffers(self._h) or self.size() != len(data):
            raise OSError("新文件没写完整")

    def close(self):
        """放开。等着的程序这一刻接着打开。"""
        if self._h:
            self._k.CloseHandle(self._h)
            self._h = None
            if self.locked:
                self._k.WaitForSingleObject(self._ov.hEvent, 1000)             # 挂着的请求收尾了才能释放它的内存
        if self._ov is not None and self._ov.hEvent:
            self._k.CloseHandle(self._ov.hEvent)
            self._ov.hEvent = None


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _under(key, folder_key):
    return key.startswith(os.path.join(folder_key, ""))


def _sig(path):
    st = os.stat(path)                 # 只看属性，不会惊动机会锁
    return [st.st_size, st.st_mtime_ns]


def _rm_quiet(path):
    if path:
        try:
            os.remove(path)
        except OSError:
            pass


def _walk(root, skip_key):
    """返回 ({键: (路径, 大小和时间)}, 没读成的文件夹键)。"""
    found, failed = {}, []
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            failed.append(_key(folder))
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < DEPTH and not e.name.startswith(".") and _key(e.path) != skip_key:
                        stack.append((e.path, depth + 1))
                elif e.name.lower().endswith(".pdf") and not e.name.startswith(("~$", ".")):
                    if not getattr(e.stat(), "st_file_attributes", 0) & CLOUD_ONLY:
                        found[_key(e.path)] = (e.path, _sig(e.path))
            except OSError:
                failed.append(_key(folder))
    return found, failed


def _put(path, data):
    with open(path, "wb") as f:
        f.write(data)
    if os.path.getsize(path) != len(data):
        raise OSError("磁盘空间不够")


def swap(hold, path, mtime_ns, recycle, progress=None, cancelled=lambda: False):
    """修好就换掉占住的这个文件，返回 ("fixed", "")；不该改或改不了的返回 ("skipped" | "failed", 原因)。写不进抛 OSError。"""
    work = os.path.join(recycle.folder, ".work")
    os.makedirs(work, exist_ok=True)
    copy = os.path.join(work, "%d.pdf" % os.getpid())          # 占着原件时只能动它的副本
    out = ""
    try:
        data = hold.read()
        if recycle.kept(path, data):
            return "skipped", "从回收站找回的，不再改"
        _put(copy, data)
        try:
            why = pdffix.leave_alone(copy)
        except Exception:                                      # noqa: BLE001
            why = "打不开，可能已损坏"
        if why:
            return "skipped", why
        r = pdffix.fix_pdf(copy, out_dir=work, on_progress=progress, is_cancelled=cancelled)
        if r["status"] != "fixed":
            return "skipped", SKIPPED.get(r.get("reason"), "")
        out = r["output"]
        if r["errors"]:
            return "failed", "有 %d 页没修成，原件没动" % len(r["errors"])
        with open(out, "rb") as f:
            new = f.read()
        item = recycle.add(path, data, mtime_ns, new)          # 原件收好了才动它
        try:
            hold.write(new, mtime_ns)
        except OSError:
            try:
                hold.write(data, mtime_ns)                     # 写到一半失败：把原样写回去
            except OSError:
                log.error("原件没能写回，在回收站里：%s", os.path.basename(path))
                raise
            recycle.delete(item)                               # 原样写回去了，不用留
            raise
        return "fixed", ""
    finally:
        _rm_quiet(copy)
        _rm_quiet(out)


class Watcher:
    """state["files"]：键 -> 处理过后的 [大小, 修改时间]。"""

    def __init__(self, recycle, state_path, notify=lambda: None, cancelled=lambda: False):
        self.recycle = recycle                 # 函数：回收站（pdfrecycle.Recycle）
        self.state_path = state_path
        self.notify = notify
        self.cancelled = cancelled             # 要退出了：修到一半的放弃
        self.dirs = []
        self.fixed = 0
        self.skipped = 0
        self.recent = []                       # 处理过的，新的在前
        self.current = None                    # 正在修的 {name, path, page, pages}
        self.problem = ""                      # 出错的那一条（开着的不算出错，在 opened() 里）
        self._open = {}                        # 键 -> 文件名：别的程序开着，关掉后再修
        self._queue = {}                       # 键 -> (路径, 大小和时间, 占着它的 Hold)
        self._pending = {}                     # 键 -> (大小和时间, 第一次看到的时刻)
        self._later = {}                       # 键 -> 什么时候再试
        self._asked = {}                       # 键 -> 什么时候发现有人在等它
        self._tries = {}                       # 键 -> 没做成几次了
        self._looked = 0.0
        self._state = self._load()

    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                files = json.load(f)["files"]
            return {"files": {k: v for k, v in files.items() if v}}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"files": {}}

    def _save(self):
        try:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._state, f, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except OSError as e:
            log.warning("记录没写进去：%s", e)

    def set_dirs(self, dirs):
        self.dirs = list(dirs)
        keys = [_key(d) for d in self.dirs]
        self._state["files"] = {k: v for k, v in self._state["files"].items() if any(_under(k, d) for d in keys)}
        for k in [k for k in self._queue if not any(_under(k, d) for d in keys)]:
            self._queue.pop(k)[2].close()
        self._open = {k: v for k, v in self._open.items() if any(_under(k, d) for d in keys)}
        self._save()

    def opened(self):
        return list(self._open.values())

    def queued(self):
        return [os.path.basename(p) for p, _s, _h in self._queue.values()]

    def close(self):
        """退出前放开所有占着的文件。"""
        while self._queue:
            self._queue.popitem()[1][2].close()

    def scan(self, now=None):
        """看一遍，写完了、还没处理过的马上占住、排进队里。"""
        now = time.time() if now is None else now
        self._looked = time.time()
        dirty, added = False, False
        files = self._state["files"]
        for folder in self.dirs:
            root = _key(folder)
            found, failed = _walk(folder, _key(self.recycle().folder))
            if root in failed:
                continue                               # 盘没插、网盘掉线：记录留着，回来了不用重看
            gone = [k for k in files if _under(k, root) and k not in found and not any(_under(k, d) for d in failed)]
            for k in gone:
                del files[k]
                self._pending.pop(k, None)
                self._later.pop(k, None)
                dirty = True
            for k in [k for k in self._open if _under(k, root) and k not in found]:
                del self._open[k]                      # 开着的时候被挪走、删掉了
                added = True
            for k, (path, sig) in found.items():
                if k in self._queue or (self.current and self.current["path"] == path):
                    continue
                if files.get(k) == sig or self._later.get(k, 0) > now or len(self._queue) >= MAX_HELD:
                    continue
                seen = self._pending.get(k)
                if not seen or seen[0] != sig:
                    seen = self._pending[k] = (sig, now)
                settled = now - seen[1] >= SETTLE
                if sig[0] > MAX_BYTES:
                    if settled:
                        self._done(k, path, "skipped", "超过 300 MB")
                    continue
                hold = None
                try:
                    hold = Hold(path)                  # 这一下就占住
                    if not settled and not hold.complete():
                        continue                       # 可能还没写完
                    self._queue[k], hold, added = (path, sig, hold), None, True
                    self._pending.pop(k, None)
                    self._open.pop(k, None)
                except OSError as e:
                    if settled:                        # 还在写的先不吭声
                        self._postpone(k, path, e, now)
                finally:
                    if hold:
                        hold.close()
        if dirty:
            self._save()
        if added:
            self.notify()

    def _postpone(self, key, path, e, now):
        self._later[key] = now + RETRY
        if isinstance(e, InUse):                             # 开着是正常情况，不当出错报
            if key not in self._open:
                self._open[key] = os.path.basename(path)
                log.info("开着，关掉后再修：%s", os.path.basename(path))
                self.notify()
            return
        self._open.pop(key, None)
        why = "没有写入权限" if isinstance(e, PermissionError) else pdffix.friendly_error(e)
        self._tries[key] = self._tries.get(key, 0) + 1
        if self._tries[key] >= TRIES:
            self._done(key, path, "failed", why)             # 文件变了会重新看
            return
        problem = "%s：%s" % (os.path.basename(path), why)
        if problem != self.problem:
            log.warning("自动修复暂时没做成 %s", problem)
            self.problem = problem
            self.notify()

    def _done(self, key, path, result, note="", seconds=0):
        name = os.path.basename(path)
        self._pending.pop(key, None)
        self._later.pop(key, None)
        self._tries.pop(key, None)
        self._open.pop(key, None)
        try:
            self._state["files"][key] = _sig(path)
            self._save()
        except OSError:
            pass                                       # 修的时候被移走或删掉了
        if note == SKIPPED["already_fixed"]:           # 修好的文件又动过（批注后保存之类）：不用再报一遍
            self.notify()
            return
        if result == "fixed":
            self.fixed += 1
        else:
            self.skipped += 1
        if self.problem.startswith(name + "："):
            self.problem = ""
        item = {"name": name, "path": path, "time": int(time.time()), "result": result, "note": note, "seconds": seconds}
        self.recent = [item] + [r for r in self.recent if r.get("path") != path][:KEEP - 1]
        self.notify()

    def _note_waiting(self):
        for k, v in self._queue.items():
            if k not in self._asked and v[2].wanted():
                self._asked[k] = time.time()

    def _progress(self, page, pages):
        self.current.update(page=page, pages=pages)
        if time.time() - self._looked >= 0.5:
            self.scan()                                # 修着一个的时候又来了新的，也要马上占住
        self._note_waiting()
        self.notify()

    def work(self):
        """修队里的一个。有人在等的先修，最近一个来等的最优先（多半就是用户刚点开的那篇）。队是空的返回 False。"""
        if not self._queue:
            return False
        self._note_waiting()
        waiting = [k for k in self._queue if k in self._asked]
        key = max(waiting, key=self._asked.get) if waiting else next(iter(self._queue))
        self._asked.pop(key, None)
        path, sig, hold = self._queue.pop(key)
        name, started = os.path.basename(path), time.time()
        self.current = {"name": name, "path": path, "page": 0, "pages": 0}
        self.notify()
        result, note, error = None, "", None
        try:
            result, note = swap(hold, path, sig[1], self.recycle(), self._progress, self.cancelled)
        except pdffix.Cancelled:
            pass
        except OSError as e:
            error = e
        except Exception as e:                                     # noqa: BLE001
            result, note = "failed", str(e) or e.__class__.__name__
            log.warning("自动修复失败 %s：%s", name, note)
        finally:
            hold.close()                                           # 先放开，等着的程序这就能读到结果
            self.current = None
        if result == "fixed":
            try:
                if not os.stat(path).st_mode & stat.S_IWRITE:
                    os.chmod(path, stat.S_IWRITE)                  # 原来是只读的：修过就让它可写（用户定的）
            except OSError:
                pass
        if error:
            self._postpone(key, path, error, time.time())
        elif result:
            self._done(key, path, result, note, round(time.time() - started, 1))
        self.notify()
        return True
