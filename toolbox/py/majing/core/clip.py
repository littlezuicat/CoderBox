# -*- coding: utf-8 -*-
"""本机剪贴板（纯文本）：远程桌面时和被控端双向同步用（2026-12-14 用户需求）。

· Windows：ctypes 直接调 user32/kernel32；用 GetClipboardSequenceNumber 判断有没有变（很便宜，前端每 0.7 秒问一次）。
  **用自己的 WinDLL 句柄**，不和别处共用 user32 函数对象（argtypes 会互相覆盖，见 CLAUDE.md）。
· macOS：pbpaste / pbcopy，按内容哈希判断变化。
· Linux：wl-paste / xclip（装了哪个用哪个），同样按哈希。
只处理文本，图片和文件不同步（远程桌面核心目前只转发文本剪贴板）。
"""
import hashlib
import shutil
import subprocess
import sys
import threading
import time

MAX_CHARS = 2 * 1024 * 1024          # 超过约 2MB 的文本不同步（太大会卡住远控通道）
_LOCK = threading.Lock()
_NOWIN = 0x08000000 if sys.platform == "win32" else 0

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _u32.OpenClipboard.argtypes = [wintypes.HWND]
    _u32.OpenClipboard.restype = wintypes.BOOL
    _u32.CloseClipboard.restype = wintypes.BOOL
    _u32.EmptyClipboard.restype = wintypes.BOOL
    _u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _u32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _u32.GetClipboardData.argtypes = [wintypes.UINT]
    _u32.GetClipboardData.restype = wintypes.HANDLE
    _u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u32.SetClipboardData.restype = wintypes.HANDLE
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalLock.restype = wintypes.LPVOID
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalUnlock.restype = wintypes.BOOL
    _k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalFree.restype = wintypes.HGLOBAL
    _CF_UNICODETEXT = 13
    _GMEM_MOVEABLE = 0x0002

    def _open():
        for _ in range(20):                       # 别的程序正占着剪贴板时稍等再试
            if _u32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def _seq():
        return int(_u32.GetClipboardSequenceNumber())

    def _get():
        if not _u32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return ""
        if not _open():
            return None
        try:
            h = _u32.GetClipboardData(_CF_UNICODETEXT)
            if not h:
                return ""
            p = _k32.GlobalLock(h)
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                _k32.GlobalUnlock(h)
        finally:
            _u32.CloseClipboard()

    def _set(text):
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        h = _k32.GlobalAlloc(_GMEM_MOVEABLE, size)
        if not h:
            return False
        p = _k32.GlobalLock(h)
        if not p:
            _k32.GlobalFree(h)
            return False
        ctypes.memmove(p, data, size)
        _k32.GlobalUnlock(h)
        if not _open():
            _k32.GlobalFree(h)
            return False
        try:
            _u32.EmptyClipboard()
            if not _u32.SetClipboardData(_CF_UNICODETEXT, h):
                _k32.GlobalFree(h)
                return False
            return True                           # 成功后内存归系统，不能再释放
        finally:
            _u32.CloseClipboard()
else:
    def _cmds():
        if sys.platform == "darwin":
            return ["pbpaste"], ["pbcopy"]
        if shutil.which("wl-paste") and shutil.which("wl-copy"):
            return ["wl-paste", "--no-newline"], ["wl-copy"]
        if shutil.which("xclip"):
            return ["xclip", "-selection", "clipboard", "-o"], ["xclip", "-selection", "clipboard"]
        return None, None

    def _get():
        rd, _w = _cmds()
        if not rd:
            return None
        try:
            r = subprocess.run(rd, capture_output=True, timeout=3, stdin=subprocess.DEVNULL)
            return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
        except Exception:                         # noqa: BLE001
            return None

    def _seq():
        t = _get()
        return int(hashlib.sha1((t or "").encode("utf-8", "replace")).hexdigest()[:12], 16) if t is not None else 0

    def _set(text):
        _r, wr = _cmds()
        if not wr:
            return False
        try:
            r = subprocess.run(wr, input=text.encode("utf-8"), capture_output=True, timeout=3)
            return r.returncode == 0
        except Exception:                         # noqa: BLE001
            return False


def seq():
    """剪贴板的变化计数（只用来判断“变没变”）。"""
    with _LOCK:
        try:
            return _seq()
        except Exception:                         # noqa: BLE001
            return 0


def poll(since=None):
    """{seq, text?}：since 和现在的计数不同才带上文本（没文本 / 太大 / 读不到就不带）。"""
    with _LOCK:
        try:
            s = _seq()
        except Exception:                         # noqa: BLE001
            return {"seq": 0}
        if since is not None and int(since) == s:
            return {"seq": s}
        try:
            t = _get()
        except Exception:                         # noqa: BLE001
            t = None
    out = {"seq": s}
    if t and len(t) <= MAX_CHARS:
        out["text"] = t
    return out


def set_text(text):
    """写本机剪贴板，返回 {ok, seq}。"""
    text = str(text or "")
    if not text or len(text) > MAX_CHARS:
        return {"ok": False, "seq": seq()}
    with _LOCK:
        try:
            ok = bool(_set(text))
        except Exception:                         # noqa: BLE001
            ok = False
        try:
            s = _seq()
        except Exception:                         # noqa: BLE001
            s = 0
    return {"ok": ok, "seq": s}
