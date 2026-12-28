# -*- coding: utf-8 -*-
"""几块接口都要用的小函数。"""
import os

from majing import installer


def _reveal(path):
    from majing.core import winopen
    return winopen.reveal(path)


def _system_downloads():
    """系统的“下载”文件夹，没有就建一个；建不了用主目录。"""
    d = installer.downloads_dir()
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return os.path.expanduser("~")


def _unique_out(src, ext, used, out_dir=""):
    base = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0]) if out_dir else os.path.splitext(src)[0]
    p = "%s.%s" % (base, ext)
    k = 2
    while os.path.exists(p) or p in used or os.path.normcase(p) == os.path.normcase(src):
        p = "%s (%d).%s" % (base, k, ext)
        k += 1
    used.add(p)
    return p


_MI = None


def _monitorinfo_cls():
    """MONITORINFO 结构体只定义一次：user32 的函数对象是全局共用的，各处各定义一个同名类再给 argtypes 赋值会互相覆盖，调用就报参数类型错。"""
    global _MI
    if _MI is None:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        _MI = MONITORINFO
    return _MI
