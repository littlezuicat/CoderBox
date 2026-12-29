# -*- coding: utf-8 -*-
"""“划词自动修复”组件（只有 Windows）：一个没有窗口和托盘的后台进程，工具箱关着也在盯文件夹（活在 pdfwatch.py）。

- 安装 = 记进设置、登记开机启动、起进程；卸载 = 反过来，原件备份留着。
- 进程之间只靠三样：一个命名事件（在不在运行、叫它退出）、设置文件（盯哪里）、状态文件（修了什么，界面来读）。
- 它占着程序文件，换 exe、重装、卸载工具箱之前要先 stop()；界面启动时 ensure() 让它换成当前版本。
"""
import ctypes
import hashlib
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import time

from majing import APP_VERSION, installer
from majing.core import pdfrecycle, pdfwatch
from majing.settings import _path as _settings_path, settings

log = logging.getLogger("majing.pdfagent")

FLAG = "--pdffix-agent"
RUN_NAME = installer.APP_ID + "PdfFix"      # 开机启动项的名字，和工具箱自己的开机自启分开


def supported():
    return sys.platform == "win32"


# ------------------------------------------------------------------ 位置
def _file(name):
    return os.path.join(os.path.dirname(_settings_path()), name)


def download_dir():
    return settings.get("download_dir", "") or installer.downloads_dir()


def recycle():
    """原件收在工具箱自己的数据目录里，卸载组件也留着。"""
    return pdfrecycle.Recycle(_file("pdf-recycle"))


def watch_dir():
    """修哪个文件夹（只能选一个），里面的全部修。没选过就是下载文件夹。"""
    return settings.get("pdf_watch_dir", "") or download_dir()


def status():
    try:
        with open(_file("pdfwatch-status.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_status(watcher):
    queue = watcher.queued()
    data = {"version": APP_VERSION, "fixed": watcher.fixed, "skipped": watcher.skipped, "current": watcher.current, "queue": queue[:5],
            "waiting": len(queue), "open": watcher.opened()[:20], "recent": watcher.recent, "problem": watcher.problem}
    tmp = _file("pdfwatch-status.json.tmp")
    for _ in range(5):                                        # 界面正读着的那一下换不上，等一下再换
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, _file("pdfwatch-status.json"))
            return
        except OSError:
            time.sleep(0.05)


class _Changes:
    """文件夹里一有动静就叫醒：新文件要赶在别人打开之前占住，光靠隔几秒扫一遍来不及。"""

    def __init__(self):
        from ctypes import wintypes as W
        self.k = k = _kernel()
        k.FindFirstChangeNotificationW.restype = W.HANDLE
        k.FindFirstChangeNotificationW.argtypes = [W.LPCWSTR, W.BOOL, W.DWORD]
        k.FindNextChangeNotification.argtypes = k.FindCloseChangeNotification.argtypes = [W.HANDLE]
        k.WaitForMultipleObjects.argtypes = [W.DWORD, ctypes.POINTER(W.HANDLE), W.BOOL, W.DWORD]
        self.handle_type = W.HANDLE
        self.dirs, self.handles = None, []

    def watch(self, dirs):
        if dirs == self.dirs and len(self.handles) == len(dirs):
            return
        self.close()
        self.dirs = list(dirs)
        for d in dirs[:60]:
            h = self.k.FindFirstChangeNotificationW(d, True, 0x1 | 0x8 | 0x10)     # 文件名、大小、写入时间
            if h and h != ctypes.c_void_p(-1).value:
                self.handles.append(h)

    def wait(self, event, ms):
        """等到要退出（返回 True）、文件夹有动静或超时。"""
        all_ = [event] + self.handles
        r = self.k.WaitForMultipleObjects(len(all_), (self.handle_type * len(all_))(*all_), False, ms)
        if 0 < r < len(all_):
            self.k.FindNextChangeNotification(all_[r])
            return self.k.WaitForSingleObject(event, 150) == 0                    # 一连串动静攒一下再看
        return r == 0

    def close(self):
        for h in self.handles:
            self.k.FindCloseChangeNotification(h)
        self.handles = []


# ------------------------------------------------------------------ 进程
def _event_name():
    """一个数据目录一个组件（测试时 APPDATA 指到临时目录，就和装着的互不相干）。"""
    raw = os.path.abspath(os.environ.get("APPDATA", "")).lower()
    return "Local\\MajingPdfFix_" + hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:12]


def _kernel():
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = k.OpenEventW.restype = W.HANDLE
    k.CreateEventW.argtypes = [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
    k.OpenEventW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
    k.SetEvent.argtypes = k.CloseHandle.argtypes = [W.HANDLE]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.GetCurrentProcess.restype = W.HANDLE
    k.SetPriorityClass.argtypes = [W.HANDLE, W.DWORD]
    return k


def running():
    if not supported():
        return False
    k = _kernel()
    h = k.OpenEventW(0x100000, False, _event_name())            # SYNCHRONIZE
    if h:
        k.CloseHandle(h)
    return bool(h)


def stop(wait=10):
    """叫后台组件退出，等它真的走了。没在运行也返回 True。"""
    if not supported():
        return True
    k = _kernel()
    h = k.OpenEventW(0x0002 | 0x100000, False, _event_name())   # 置位 | 等待
    if not h:
        return True
    k.SetEvent(h)
    k.CloseHandle(h)
    end = time.time() + wait
    while running():
        if time.time() > end:
            return False
        time.sleep(0.2)
    return True


def command():
    """(怎么起后台组件, 开机启动项写什么)。源码版只起进程，不登记开机启动。"""
    if getattr(sys, "frozen", False):
        exe = installer._autostart_target()
        return [exe, FLAG], '"%s" %s' % (exe, FLAG)
    main = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "main.py")
    return [sys.executable, main, FLAG], ""


def start(wait=30):
    if running():
        return True
    from majing.core import updater
    cmd = command()[0]
    dn = subprocess.DEVNULL
    kw = dict(close_fds=True, stdin=dn, stdout=dn, stderr=dn, env=updater.fresh_env(), cwd=os.path.dirname(cmd[0]))
    try:
        subprocess.Popen(cmd, creationflags=installer.NOWIN | 0x01000000, **kw)      # 尽量脱离启动者的作业，别跟着一起被收掉
    except OSError:
        subprocess.Popen(cmd, creationflags=installer.NOWIN, **kw)
    end = time.time() + wait
    while not running():
        if time.time() > end:
            return False
        time.sleep(0.2)
    return True


def _set_boot(on):
    if not getattr(sys, "frozen", False):                        # 源码版从不登记，也就绝不能删掉装着的版本登记的那项
        return
    value = command()[1] if on else ""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, installer.RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, value)
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ------------------------------------------------------------------ 安装 / 卸载
def _forget():
    for name in ("pdfwatch.json", "pdfwatch-status.json"):
        try:
            os.remove(_file(name))
        except OSError:
            pass


def install():
    """返回出错原因，成功返回空串。"""
    if not supported():
        return "只支持 Windows。"
    try:
        if not settings.get("pdf_watch", False):
            stop()
            _forget()
            settings.set("pdf_watch_dir", watch_dir())            # 记下来：以后改下载位置不会悄悄换了修的地方
            settings.set("pdf_watch", True)
        _set_boot(True)
        if not start():
            uninstall()
            return "后台组件没能启动（可能被安全软件拦截）。"
    except OSError as e:
        uninstall()
        return "没装成：%s" % e
    return ""


def uninstall():
    """返回出错原因，成功返回空串。回收站不动。"""
    settings.set("pdf_watch", False)
    if not supported():
        return ""
    error = ""
    try:
        _set_boot(False)
    except OSError as e:
        error = "开机启动项没删掉：%s" % e
    if not stop():
        error = "后台组件还没退出，重启电脑后就没有了。"
    _forget()
    return error


def ensure():
    """工具箱启动时：装着的话让它在运行、而且是当前版本（更新之后旧进程还跑着旧代码）。"""
    if not supported() or not settings.get("pdf_watch", False):
        return
    try:
        if running() and status().get("version") != APP_VERSION:
            stop()
        _set_boot(True)
        start()
    except OSError as e:
        log.warning("划词自动修复组件没起来：%s", e)


# ------------------------------------------------------------------ 后台进程本身
def _unmark_launching():
    """引导程序以为每次启动都是开界面：留下 .launching 而没有 .verified，下次会当这版启动失败、退回旧版。后台组件把它撤掉。"""
    d = os.environ.get("MAJING_PAYLOAD")
    if d and not os.path.exists(os.path.join(d, ".verified")):
        try:
            os.remove(os.path.join(d, ".launching"))
        except OSError:
            pass


def _setup_log():
    root = logging.getLogger("majing")
    try:
        h = logging.handlers.RotatingFileHandler(_file("pdffix.log"), maxBytes=500_000, backupCount=1, encoding="utf-8")
    except OSError:
        return
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(message)s", "%m-%d %H:%M:%S"))
    root.addHandler(h)
    root.setLevel(logging.INFO)


def run():
    if not supported():
        return 1
    k = _kernel()
    event = k.CreateEventW(None, True, False, _event_name())
    if not event or ctypes.get_last_error() == 183:              # 已经有一个在跑
        return 0
    _unmark_launching()
    _setup_log()
    k.SetPriorityClass(k.GetCurrentProcess(), 0x4000)            # 低于正常：别和前台抢

    def quitting(ms=0):
        return k.WaitForSingleObject(event, ms) == 0

    watcher = pdfwatch.Watcher(recycle, _file("pdfwatch.json"), cancelled=quitting)
    old = status()                                                # 重启、更新之后记录接着留着
    watcher.fixed, watcher.skipped, watcher.recent = old.get("fixed", 0), old.get("skipped", 0), list(old.get("recent") or [])
    watcher.notify = lambda: _write_status(watcher)
    changes = _Changes()
    log.info("开始运行 %s", APP_VERSION)
    _write_status(watcher)
    try:
        busy = False
        while not (quitting() if busy else changes.wait(event, pdfwatch.EVERY * 1000)) and settings.get("pdf_watch", False):
            busy = False
            try:
                dirs = [watch_dir()]
                if dirs != watcher.dirs:
                    watcher.set_dirs(dirs)
                changes.watch(watcher.dirs)
                watcher.scan()
                busy = watcher.work()                             # 一次修一个，修完马上接着看
            except Exception:                                    # noqa: BLE001
                log.exception("看文件夹出错")
    finally:
        watcher.close()
        changes.close()
        k.CloseHandle(event)
    log.info("退出")
    return 0
