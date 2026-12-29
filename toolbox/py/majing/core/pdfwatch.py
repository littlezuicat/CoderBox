# -*- coding: utf-8 -*-
"""盯着指定的文件夹，新来的 PDF 自动做划词修复：原件先复制到备份文件夹，再原地换成修好的。

- 开始盯的时候就在那儿的文件一律不动，只处理之后新出现的；工具箱没开时到的，下次开起来补上。
- 不改的：加密、带数字签名（电子发票、合同，一改签名就失效）、打开时要修补（多半还没下完）、太大、有页面没修成的。
- 不装监听库，隔几秒看一遍文件夹。
"""
import ctypes
import json
import logging
import os
import shutil
import sys
import threading
import time

from majing.core import pdffix

log = logging.getLogger("majing.pdfwatch")

EVERY = 2                              # 几秒看一遍
SETTLE = 3                             # 大小和修改时间这么久没变，才算写完了
RETRY = 4                              # 文件开着或换不上，过多久再看
DEPTH = 3                              # 往下看几层子文件夹
MAX_BYTES = 300 * 1024 * 1024
BACKUP_NAME = "PDF原件备份"
TMP_PREFIX = ".~clpdf_w"


class Changed(Exception):
    """处理到一半，原文件又变了。"""


class InUse(PermissionError):
    """别的程序正开着它。"""


def in_use(path):
    """有没有程序开着这个文件：WPS 开着时换不掉，还在下载的也开着。只有 Windows 能这么问，别的系统一律当没有。"""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)          # 只读、不许别人同时开
    if h == wintypes.HANDLE(-1).value:
        return ctypes.get_last_error() == 32                              # ERROR_SHARING_VIOLATION
    k.CloseHandle(h)
    return False


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _under(key, folder_key):
    return key.startswith(os.path.join(folder_key, ""))


def _sig(path):
    st = os.stat(path)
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
                    found[_key(e.path)] = (e.path, _sig(e.path))
            except OSError:
                failed.append(_key(folder))
    return found, failed


def _free_name(folder, name):
    stem, ext = os.path.splitext(name)
    stem = stem[:120].rstrip(" .") or "output"
    path, k = os.path.join(folder, stem + ext), 2
    while os.path.exists(path):
        path, k = os.path.join(folder, "%s (%d)%s" % (stem, k, ext)), k + 1
    return path


def swap(path, sig, backup_dir, cancelled=lambda: False):
    """修好就原地换掉原件，返回 True；不该改或改不了的返回 False。换不上抛 OSError。"""
    if in_use(path):                                           # 开着就先别修：修了也换不上
        raise InUse()
    if sig[0] > MAX_BYTES or pdffix.leave_alone(path):
        return False
    work = os.path.join(backup_dir, ".work")
    os.makedirs(work, exist_ok=True)
    r = pdffix.fix_pdf(path, out_dir=work, is_cancelled=cancelled)
    if r["status"] != "fixed":
        return False
    staged, backup = r["output"], ""
    tmp = os.path.join(os.path.dirname(path), "%s%d.tmp" % (TMP_PREFIX, os.getpid()))
    try:
        if r["errors"]:
            return False
        if _sig(path) != sig:
            raise Changed()
        backup = _free_name(backup_dir, os.path.basename(path))
        shutil.copy2(path, backup)
        if os.path.getsize(backup) != sig[0]:
            raise OSError("备份没写完整")
        shutil.copyfile(staged, tmp)
        if os.path.getsize(tmp) != os.path.getsize(staged):
            raise OSError("新文件没写完整")
        os.utime(tmp, ns=(time.time_ns(), sig[1]))             # 保留修改时间：按时间排序时它还在原来的位置
        if _sig(path) != sig:
            raise Changed()
        os.replace(tmp, path)
        backup = ""                                            # 换上了，备份留着
        return True
    finally:
        _rm_quiet(tmp)
        _rm_quiet(staged)
        _rm_quiet(backup)                                      # 没换成就不留备份，免得每试一次多一份


class Watcher:
    """state["files"]：键 -> None（开始盯时就在，永远不动）或处理过后的 [大小, 修改时间]。"""

    def __init__(self, backup_dir, state_path, notify=lambda: None):
        self.backup_dir = backup_dir           # 函数：备份放哪
        self.state_path = state_path
        self.notify = notify
        self.dirs = []
        self.fixed = 0
        self.last = ""
        self.problem = ""
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._pending = {}                     # 键 -> (大小和时间, 第一次看到的时刻)
        self._hold = {}                        # 键 -> 什么时候再试
        self._state = self._load()

    def _load(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                s = json.load(f)
            return {"dirs": list(s["dirs"]), "files": dict(s["files"])}
        except (OSError, ValueError, KeyError, TypeError):
            return {"dirs": [], "files": {}}

    def _save(self):
        try:
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._state, f, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except OSError as e:
            log.warning("记录没写进去：%s", e)

    def _baseline(self, folder):
        """把现在就在的文件记成“不动”。文件夹读不了就下次再记。"""
        found, failed = _walk(folder, _key(self.backup_dir()))
        if _key(folder) in failed:
            return
        for k in found:
            self._state["files"].setdefault(k, None)
        self._state["dirs"].append(_key(folder))

    def set_dirs(self, dirs):
        with self._lock:
            self.dirs = list(dirs)
            keys = [_key(d) for d in self.dirs]
            self._state["dirs"] = [d for d in self._state["dirs"] if d in keys]
            self._state["files"] = {k: v for k, v in self._state["files"].items() if any(_under(k, d) for d in keys)}
            for d in self.dirs:
                if _key(d) not in self._state["dirs"]:
                    self._baseline(d)
            self._save()

    def scan(self, now=None):
        """看一遍，返回写完了、该处理的 [(键, 路径, 大小和时间)]。"""
        now = time.time() if now is None else now
        ready, dirty = [], False
        with self._lock:
            files = self._state["files"]
            for folder in self.dirs:
                root = _key(folder)
                if root not in self._state["dirs"]:
                    self._baseline(folder)
                    dirty = True
                    continue
                found, failed = _walk(folder, _key(self.backup_dir()))
                if root in failed:
                    continue                               # 盘没插、网盘掉线：记录留着，回来了不当新文件
                gone = [k for k in files if _under(k, root) and k not in found and not any(_under(k, d) for d in failed)]
                for k in gone:
                    del files[k]
                    self._pending.pop(k, None)
                    self._hold.pop(k, None)
                    dirty = True
                for k, (path, sig) in found.items():
                    if (k in files and (files[k] is None or files[k] == sig)) or self._hold.get(k, 0) > now:
                        continue
                    seen = self._pending.get(k)
                    if not seen or seen[0] != sig:
                        self._pending[k] = (sig, now)
                    elif now - seen[1] >= SETTLE and all(k != r[0] for r in ready):
                        ready.append((k, path, sig))
            if dirty:
                self._save()
        return ready

    def handle(self, key, path, sig):
        name = os.path.basename(path)
        try:
            changed = swap(path, sig, self.backup_dir(), self._stop.is_set)
        except (pdffix.Cancelled, Changed):
            self._pending.pop(key, None)
            return
        except OSError as e:
            self._hold[key] = time.time() + RETRY
            if isinstance(e, InUse):
                why = "正开着，关掉后自动换上"
            else:
                why = "文件正被占用或没有写入权限，稍后再试" if isinstance(e, PermissionError) else pdffix.friendly_error(e)
            problem = "%s：%s" % (name, why)
            if problem != self.problem:
                log.warning("自动修复暂时没换上 %s", problem)
                self.problem = problem
                self.notify()
            return
        except Exception as e:                             # noqa: BLE001
            changed = False
            self.problem = "%s：%s" % (name, e)
            log.warning("自动修复失败 %s", self.problem)
        else:
            if changed:
                self.fixed += 1
                self.last, self.problem = name, ""
        try:
            new = _sig(path)
        except OSError:
            return
        with self._lock:
            self._pending.pop(key, None)
            if any(_under(key, _key(d)) for d in self.dirs):
                self._state["files"][key] = new
                self._save()
        self.notify()

    def start(self):
        if self._thread and self._thread.is_alive() and not self._stop.is_set():
            return
        self._stop = stop = threading.Event()

        def loop():
            while not stop.wait(EVERY):
                try:
                    for item in self.scan():
                        if stop.is_set():
                            return
                        self.handle(*item)
                except Exception:                          # noqa: BLE001
                    log.exception("看文件夹出错")
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self, forget=False):
        """forget：用户关掉了开关，记录一起丢掉，下次开启时在的文件仍然不动。"""
        self._stop.set()
        if forget:
            with self._lock:
                self.dirs = []
                self._state = {"dirs": [], "files": {}}
                _rm_quiet(self.state_path)
