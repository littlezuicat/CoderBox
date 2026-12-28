# -*- coding: utf-8 -*-
"""macOS 的录屏、辅助功能权限：检测和打开系统设置。"""
import ctypes
import logging
import platform
import subprocess
import sys
import time


log = logging.getLogger("majing.rdesk")
_MAC_FRESH = (0.0, False, False)
_MAC_JS = """ObjC.bindFunction("CGPreflightScreenCaptureAccess",["bool",[]]);ObjC.bindFunction("AXIsProcessTrusted",["bool",[]]);
[$.CGPreflightScreenCaptureAccess(),$.AXIsProcessTrusted()].map(Number).join(" ")"""


def _mac_fresh_permissions():
    """新起一个小进程问一遍：刚授权时本进程读到的还是旧结果，要重启才变，而新起的进程（远程桌面被控端也是）马上就有权限。"""
    global _MAC_FRESH
    if time.time() - _MAC_FRESH[0] < 1:
        return _MAC_FRESH[1:]
    screen = ax = False
    try:
        out = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_JS], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=5).stdout.split()
        screen, ax = out[0] == "1", out[1] == "1"
    except Exception as e:                                   # noqa: BLE001
        log.info("新进程查 Mac 权限失败：%s", e)
    _MAC_FRESH = (time.time(), screen, ax)
    return screen, ax


def _mac_version():
    try:
        return tuple(int(x) for x in (platform.mac_ver()[0] or "0").split(".")[:2])
    except ValueError:
        return (0,)


def mac_permissions():
    """macOS 检查屏幕录制和辅助功能权限；其他平台恒返回 True。
    ax_name / screen_name 是这个系统版本里设置页的名字；ax_add：27.3 起系统不再替程序登记，要用户点「+」自己加。"""
    if sys.platform != "darwin":
        return {"supported": False, "screen": True, "accessibility": True}
    screen = True
    accessibility = True
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        screen = bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:
        pass
    try:
        ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        accessibility = bool(ax.AXIsProcessTrusted())
    except Exception:
        pass
    if not (screen and accessibility):
        fresh = _mac_fresh_permissions()
        screen, accessibility = screen or fresh[0], accessibility or fresh[1]
    ver = _mac_version()
    return {"supported": True, "screen": screen, "accessibility": accessibility, "ax_add": ver >= (27, 3),
            "ax_name": "系统与 App 保护覆盖" if ver >= (27, 3) else "辅助功能",
            "screen_name": "录屏与系统录音" if ver >= (15,) else "屏幕录制"}


def open_mac_privacy(kind="screen"):
    """macOS 一键跳转「系统设置 → 隐私与安全性」对应权限页（屏幕录制 / 辅助功能）。"""
    if sys.platform != "darwin":
        return {"ok": False, "error": "仅 macOS 支持"}
    url = (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        if kind == "accessibility"
        else "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    )
    try:
        if kind == "screen":
            try:
                cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
                cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
                cg.CGRequestScreenCaptureAccess()
            except Exception:
                pass
        else:
            try:                                             # 27.3 以前：不申请一次，工具箱不会出现在列表里，用户找不到它
                opts = __import__("Foundation").NSDictionary.dictionaryWithObject_forKey_(True, "AXTrustedCheckOptionPrompt")
                ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
                ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
                ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
                ax.AXIsProcessTrustedWithOptions(__import__("objc").pyobjc_id(opts))
            except Exception as e:                           # noqa: BLE001
                log.warning("申请辅助功能权限失败：%s", e)
        subprocess.Popen(["open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
