# -*- coding: utf-8 -*-
"""管理员提权（给 Windows 防火墙放行用）与旧版 coderland 命令行残留清理。
码境工具箱已取消内置 coderland 命令行工具：不再生成 coderland.exe 或写入用户 PATH，
仅保留升级/卸载时的静默残留清理与 firewall.ask 所需的 UAC 提权执行。"""
import logging
import os
import subprocess
import sys

log = logging.getLogger("majing.cli.setup")
EXE = "coderland.exe"
STAMP = "coderland.stamp"
BEGIN = "# >>> coderland (added by Majing Toolbox) >>>"
END = "# <<< coderland <<<"


def install_dir():
    from majing import installer
    if installer.is_installed_run():
        return os.path.dirname(os.path.abspath(sys.executable))
    return None


def _norm(p):
    return os.path.normcase(os.path.normpath(os.path.expandvars(p.strip().strip('"')))) if p.strip() else ""


def _same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def shim_path():
    base = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not base:
        return None
    d = os.path.join(base, "Microsoft", "WindowsApps")
    return os.path.join(d, EXE) if os.path.isdir(d) else None


def unlink_shim(real):
    lnk = shim_path()
    if not lnk:
        return False
    ok = False
    for p in (lnk, lnk + ".old"):
        try:
            if os.path.exists(p) and (not os.path.exists(real) or _same(p, real)):
                os.remove(p)
                ok = True
        except OSError:
            pass
    return ok


def _read_path():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v, t = winreg.QueryValueEx(k, "Path")
            return str(v), t
    except OSError:
        return "", winreg.REG_EXPAND_SZ


def _broadcast():
    try:
        import ctypes
        r = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, ctypes.byref(r))
    except Exception:                                        # noqa: BLE001
        pass


def remove_path(d):
    if sys.platform != "win32":
        return False
    import winreg
    v, t = _read_path()
    parts = [x for x in v.split(";") if x.strip()]
    keep = [x for x in parts if _norm(x) != _norm(d)]
    if len(keep) == len(parts):
        return False
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "Path", 0, t, ";".join(keep))
    _broadcast()
    log.info("已把 %s 从用户 PATH 去掉", d)
    return True


def _documents():
    from majing import installer
    return installer._known_folder((0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7)), os.path.join(os.path.expanduser("~"), "Documents"))


def _split(text):
    i = text.find(BEGIN)
    if i < 0:
        return text, None
    j = text.find(END, i)
    if j < 0:
        return text, None
    k = j + len(END)
    while text[k:k + 1] in ("\r", "\n"):
        k += 1
    return text[:i] + text[k:], text[i:k]


def remove_profile():
    done = []
    if sys.platform != "win32":
        return done
    doc = _documents()
    for f in (os.path.join(doc, "WindowsPowerShell", "profile.ps1"), os.path.join(doc, "PowerShell", "profile.ps1")):
        try:
            if not os.path.exists(f):
                continue
            raw = open(f, "rb").read()
            bom = raw.startswith(b"\xef\xbb\xbf")
            text = (raw[3:] if bom else raw).decode("utf-8")
            rest, old = _split(text)
            if old is None:
                continue
            rest = rest.rstrip("\r\n")
            data = (rest + "\r\n") if rest else ""
            with open(f + ".part", "wb") as fo:
                fo.write((b"\xef\xbb\xbf" if bom and data else b"") + data.encode("utf-8"))
            os.replace(f + ".part", f)
            done.append(f)
        except Exception as e:                               # noqa: BLE001
            log.warning("清理 PowerShell 配置文件失败 %s：%s", f, e)
    return done


def shim_cmd_remove():
    p = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "coderland.cmd")
    try:
        if os.path.exists(p):
            os.remove(p)
            return True
    except OSError:
        pass
    return False


def uninstall(d=None):
    """静默清理旧版本留下的 coderland.exe、硬链接、PowerShell 补全块和用户 PATH。"""
    d = d or install_dir()
    out = {"ok": True, "removed": []}
    if d:
        out["shim_removed"] = unlink_shim(os.path.join(d, EXE))
        out["profile_removed"] = remove_profile()
        out["cmd_shim_removed"] = shim_cmd_remove()
        for n in (EXE, EXE + ".old", EXE + ".part", STAMP):
            p = os.path.join(d, n)
            try:
                if os.path.exists(p):
                    os.remove(p)
                    out["removed"].append(n)
            except OSError:
                pass
        out["path_removed"] = remove_path(d)
    return out


def cleanup_legacy():
    """安装版启动时检查并静默清理旧版留下的 coderland 命令行文件（没有就不动）。"""
    try:
        if sys.platform != "win32":
            return
        d = install_dir()
        if not d:
            return
        has_leftover = any(os.path.exists(os.path.join(d, n)) for n in (EXE, EXE + ".old", STAMP))
        if has_leftover:
            uninstall(d)
    except Exception:                                        # noqa: BLE001
        pass


def run_admin(argv):
    """拉起 UAC，以管理员身份跑内部维护指令（如 ["self", "firewall", ...]），等它结束。"""
    import ctypes
    from ctypes import wintypes as wt
    if sys.platform != "win32":
        return {"ok": False, "error": "只支持 Windows"}
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ["--cli"] + argv
    else:
        boot = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "boot.py")
        exe, params = sys.executable, [boot, "--cli"] + argv
    params = subprocess.list2cmdline(params)

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
                    ("lpDirectory", wt.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR),
                    ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]
    sh, k = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    sh.ShellExecuteExW.argtypes = [ctypes.POINTER(SEI)]
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    e = SEI()
    e.cbSize = ctypes.sizeof(SEI)
    e.fMask = 0x00000040                                     # SEE_MASK_NOCLOSEPROCESS
    e.lpVerb, e.lpFile, e.lpParameters, e.nShow = "runas", exe, params, 0
    e.lpDirectory = os.path.dirname(exe)
    if not sh.ShellExecuteExW(ctypes.byref(e)):
        err = ctypes.get_last_error()
        return {"ok": False, "cancelled": True} if err == 1223 else {"ok": False, "error": "没能拉起管理员权限（错误码 %s）" % err}
    k.WaitForSingleObject(e.hProcess, 90_000)
    code = wt.DWORD(1)
    k.GetExitCodeProcess(e.hProcess, ctypes.byref(code))
    k.CloseHandle(e.hProcess)
    return {"ok": code.value == 0, "code": code.value}
