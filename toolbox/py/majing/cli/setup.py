# -*- coding: utf-8 -*-
"""安装 / 卸载 coderland 命令。

做法：安装版的工具箱（ClaudeToolbox.exe）是“窗口程序”，在终端里不会输出，也等不到它结束。所以在安装目录里放一个 coderland.exe：
就是同一个程序的拷贝，只是把 PE 头里的子系统从“窗口(GUI)”改成“控制台(CUI)”（2 个字节）。boot.py 看到自己叫 coderland*.exe 就走命令行入口。
再把安装目录加进用户 PATH（HKCU\\Environment，不要管理员权限），新开的终端里就能直接敲 coderland。

什么时候装 / 刷新：安装时（installer.install）、每次工具箱启动时（main.py，后台线程；更新后程序换了新版，拷贝跟着重做）。
装好的拷贝旁边有 coderland.stamp 记录“是从哪个版本的 exe 拷出来的”，对得上就不重做。用户在设置里关掉（cli_enabled=false）或运行
`coderland self uninstall` 就会删掉拷贝、摘掉 PATH，之后启动也不再装。
"""
import json
import logging
import os
import struct
import subprocess
import sys
import time

log = logging.getLogger("majing.cli.setup")
EXE = "coderland.exe"
STAMP = "coderland.stamp"


def _main_exe(d):
    from majing import installer
    return os.path.join(d, installer.EXE_NAME)


def install_dir():
    """当前是从装好的目录里运行的就返回那个目录，否则 None（绿色运行 / 源码版没有安装目录）。"""
    from majing import installer
    if installer.is_installed_run():
        return os.path.dirname(os.path.abspath(sys.executable))
    return None


def enabled():
    from majing.settings import settings
    return bool(settings.get("cli_enabled", True))


def patch_subsystem(path, subsystem=3):
    """把 exe 的 PE 子系统改成 3（控制台）。只改可选头里的 Subsystem 两个字节；改完 exe 末尾附着的打包数据不受影响。"""
    with open(path, "r+b") as f:
        head = f.read(4096)
        e = struct.unpack_from("<I", head, 0x3C)[0]
        if head[e:e + 4] != b"PE\0\0":
            raise OSError("不是有效的 exe")
        off = e + 4 + 20 + 68
        f.seek(off)
        f.write(struct.pack("<H", subsystem))


def _stamp_of(src):
    st = os.stat(src)
    from majing import APP_VERSION
    return {"size": st.st_size, "mtime": int(st.st_mtime), "version": APP_VERSION}


def _read_stamp(d):
    try:
        with open(os.path.join(d, STAMP), encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                        # noqa: BLE001
        return None


def status(d=None):
    d = d or install_dir()
    if not d:
        return {"supported": False, "reason": "不是安装版（绿色运行或源码版）：命令行工具只随安装版自动安装。源码里用 python py\\coderland.py。"}
    exe = os.path.join(d, EXE)
    src = _main_exe(d)
    cur = _stamp_of(src) if os.path.exists(src) else None
    st = _read_stamp(d)
    return {"supported": True, "dir": d, "exe": exe, "exe_exists": os.path.exists(exe), "up_to_date": bool(cur and st and st.get("size") == cur["size"] and st.get("mtime") == cur["mtime"] and os.path.exists(exe)),
            "on_path": path_has(d), "enabled": enabled()}


def ensure(d=None, force=False):
    """装好或刷新 coderland.exe 和 PATH。返回 {ok, changed, ...}；任何失败都不抛（启动时后台调用，不能影响主程序）。"""
    try:
        if sys.platform != "win32":
            return {"ok": False, "reason": "只支持 Windows"}
        d = d or install_dir()
        if not d:
            return {"ok": False, "reason": "不是安装版"}
        if not force and not enabled():
            return {"ok": True, "changed": False, "reason": "已在设置里关闭"}
        src, dst = _main_exe(d), os.path.join(d, EXE)
        if not os.path.exists(src):
            return {"ok": False, "reason": "找不到 %s" % src}
        changed = False
        want = _stamp_of(src)
        have = _read_stamp(d)
        if force or not os.path.exists(dst) or not have or have.get("size") != want["size"] or have.get("mtime") != want["mtime"]:
            tmp = dst + ".part"
            import shutil
            shutil.copyfile(src, tmp)
            patch_subsystem(tmp)
            if os.path.exists(dst):
                try:
                    os.remove(dst)
                except OSError:                              # 正在被运行：能改名，改名后新的放上去，旧的下次清掉
                    old = dst + ".old"
                    try:
                        if os.path.exists(old):
                            os.remove(old)
                    except OSError:
                        pass
                    os.replace(dst, old)
            os.replace(tmp, dst)
            with open(os.path.join(d, STAMP), "w", encoding="utf-8") as f:
                json.dump(want, f)
            changed = True
            log.info("已安装 coderland.exe（%s）", dst)
        try:
            os.remove(dst + ".old")
        except OSError:
            pass
        added = add_path(d)
        linked = link_shim(dst)
        prof = add_profile(d)
        return {"ok": True, "changed": changed, "path_added": added, "shim": linked, "profile": prof, "exe": dst}
    except Exception as e:                                   # noqa: BLE001
        log.warning("安装 coderland 命令失败：%s", e)
        return {"ok": False, "reason": str(e)}


def uninstall(d=None):
    d = d or install_dir()
    out = {"ok": True, "removed": []}
    if d:
        out["shim_removed"] = unlink_shim(os.path.join(d, EXE))      # 先摘链接（要和真文件比对是不是同一个）
        out["profile_removed"] = remove_profile()
        out["cmd_shim_removed"] = shim_cmd_remove()
        for n in (EXE, EXE + ".old", EXE + ".part", STAMP):
            p = os.path.join(d, n)
            try:
                if os.path.exists(p):
                    os.remove(p)
                    out["removed"].append(n)
            except OSError as e:
                out["removed"].append("%s（删不掉：%s；正在运行的话，退出后再删）" % (n, e))
        out["path_removed"] = remove_path(d)
    return out


# ---------------------------------------------------------------- WindowsApps 里的硬链接（让“环境变量没刷新”的终端也能直接用）
# 改了用户 PATH 后，已经在运行的程序（资源管理器、VS Code、各种终端宿主）要重新登录/重启才会看到；Win+R、开始菜单新开的终端是资源管理器的子进程，
# 所以也看不到。%LOCALAPPDATA%\Microsoft\WindowsApps 是 Windows 默认就在用户 PATH 里的目录（python.exe 的商店别名也放那里），
# 在那里放一个指向 coderland.exe 的硬链接（同一个文件，不占空间），任何终端、任何 Agent 都立刻能敲 coderland。
def shim_path():
    base = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not base:
        return None
    d = os.path.join(base, "Microsoft", "WindowsApps")
    return os.path.join(d, EXE) if os.path.isdir(d) else None


def _same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def link_shim(real):
    """让 WindowsApps\coderland.exe 指向 real（硬链接）。已经是同一个文件就不动。返回链接路径或 None（失败不影响别的）。"""
    try:
        lnk = shim_path()
        if not lnk or not os.path.exists(real):
            return None
        if os.path.exists(lnk) and _same(lnk, real):
            return lnk
        if os.path.exists(lnk):
            try:
                os.remove(lnk)
            except OSError:                                  # 旧的正在被运行：改名挪开
                old = lnk + ".old"
                try:
                    if os.path.exists(old):
                        os.remove(old)
                except OSError:
                    pass
                os.replace(lnk, old)
        os.link(real, lnk)
        log.info("已在 %s 放了 coderland 的硬链接", os.path.dirname(lnk))
        return lnk
    except Exception as e:                                   # noqa: BLE001
        log.warning("放 coderland 硬链接失败：%s", e)
        return None


def unlink_shim(real):
    """只删“确实是同一个文件（指向 real）”的链接，别人放的同名文件不动；所以要在删 real 之前调用。"""
    lnk = shim_path()
    if not lnk:
        return False
    ok = False
    for p in (lnk, lnk + ".old"):
        try:
            if os.path.exists(p) and _same(p, real):
                os.remove(p)
                ok = True
        except OSError:
            pass
    return ok


# ---------------------------------------------------------------- 用户 PATH
def _norm(p):
    return os.path.normcase(os.path.normpath(os.path.expandvars(p.strip().strip('"')))) if p.strip() else ""


def _read_path():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v, t = winreg.QueryValueEx(k, "Path")
            return str(v), t
    except OSError:
        return "", winreg.REG_EXPAND_SZ


def path_has(d):
    if sys.platform != "win32":
        return False
    v, _t = _read_path()
    return _norm(d) in [_norm(x) for x in v.split(";")]


def _write_path(v, t):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "Path", 0, t, v)
    _broadcast()


def _broadcast():
    """通知系统“环境变量变了”，新开的终端/资源管理器启动的程序就能读到新的 PATH。"""
    try:
        import ctypes
        r = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, ctypes.byref(r))     # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG
    except Exception:                                        # noqa: BLE001
        pass


def add_path(d):
    """把目录加进用户 PATH（已有就不动）。返回是不是这次新加的。"""
    if sys.platform != "win32":
        return False
    v, t = _read_path()
    parts = [x for x in v.split(";") if x.strip()]
    if _norm(d) in [_norm(x) for x in parts]:
        return False
    import winreg
    _write_path(";".join(parts + [d]), t if t in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else winreg.REG_EXPAND_SZ)
    log.info("已把 %s 加进用户 PATH", d)
    return True


def remove_path(d):
    if sys.platform != "win32":
        return False
    v, t = _read_path()
    parts = [x for x in v.split(";") if x.strip()]
    keep = [x for x in parts if _norm(x) != _norm(d)]
    if len(keep) == len(parts):
        return False
    _write_path(";".join(keep), t)
    log.info("已把 %s 从用户 PATH 去掉", d)
    return True


# ---------------------------------------------------------------- PowerShell 配置文件：每次开 PowerShell 自动补上 PATH
# 实测这台机器上资源管理器的环境和注册表对不上（改了 PATH 不刷新，重启资源管理器也没用），Win+R / 开始菜单开的 PowerShell 就找不到 coderland；
# 在 PowerShell 的 profile.ps1 里写一小段“PATH 里没有安装目录就补上”，每次开 PowerShell 都自动生效（Windows PowerShell 5.1 和 PowerShell 7 各一份）。
# 只补一个目录、只追加不改别的；块两头有标记，关掉命令行工具 / 卸载时只删这一块。cmd 不受影响。
BEGIN = "# >>> coderland (added by Majing Toolbox) >>>"
END = "# <<< coderland <<<"


def _documents():
    from majing import installer
    return installer._known_folder((0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7)), os.path.join(os.path.expanduser("~"), "Documents"))


def profile_files():
    """两个 PowerShell 的“所有主机”配置文件：[5.1, 7]。"""
    if sys.platform != "win32":
        return []
    doc = _documents()
    return [os.path.join(doc, "WindowsPowerShell", "profile.ps1"), os.path.join(doc, "PowerShell", "profile.ps1")]


def _block(d):
    q = d.replace("'", "''")
    return "%s\r\n$__cl = '%s'\r\nif ((Test-Path -LiteralPath $__cl) -and (($env:Path -split ';') -notcontains $__cl)) { $env:Path += ';' + $__cl }\r\nRemove-Variable __cl -ErrorAction SilentlyContinue\r\n%s\r\n" % (BEGIN, q, END)


def _split(text):
    """去掉已有的 coderland 块，返回 (别的内容, 旧块或 None)。"""
    i = text.find(BEGIN)
    if i < 0:
        return text, None
    j = text.find(END, i)
    if j < 0:
        return text, None                                    # 标记不完整：不动，免得误删用户的内容
    k = j + len(END)
    while text[k:k + 1] in ("\r", "\n"):
        k += 1
    return text[:i] + text[k:], text[i:k]


def add_profile(d):
    """给存在的（或其目录存在的）配置文件写入/更新那一块。返回写了哪些文件。失败不抛。"""
    done = []
    if not d or not d.isascii():                             # 5.1 读无 BOM 的文件按系统编码，非 ASCII 路径会乱：这种情况不写
        return done
    for f in profile_files():
        try:
            if not os.path.exists(f) and not os.path.isdir(os.path.dirname(f)):
                continue                                     # 没装那个 PowerShell（目录都没有）就不凭空建
            raw = open(f, "rb").read() if os.path.exists(f) else b""
            bom = raw.startswith(b"\xef\xbb\xbf")
            text = raw[3:].decode("utf-8") if bom else raw.decode("utf-8")
            rest, old = _split(text)
            if old is None and BEGIN in text:
                continue
            new = _block(d)
            if old == new:
                continue
            rest = rest.rstrip("\r\n")
            out = (rest + "\r\n\r\n" if rest else "") + new
            tmp = f + ".part"
            with open(tmp, "wb") as fo:
                fo.write((b"\xef\xbb\xbf" if bom else b"") + out.encode("utf-8"))
            os.replace(tmp, f)
            done.append(f)
            log.info("已在 %s 写入 coderland 的 PATH 补全", f)
        except Exception as e:                               # noqa: BLE001
            log.warning("写 PowerShell 配置文件失败 %s：%s", f, e)
    return done


def remove_profile():
    done = []
    for f in profile_files():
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


# ---------------------------------------------------------------- 管理员修复：在 Windows 目录放 coderland.cmd 转发文件
# 这台机器上资源管理器的环境停在旧的，Win+R / 开始菜单开的终端既看不到用户 PATH 里的安装目录，也没有 WindowsApps。
# 但 C:\\Windows 在任何终端的 PATH 里；在那里放一个很小的 coderland.cmd，转调安装目录里的 coderland.exe，PowerShell / cmd / Win+R 立刻能用，
# 不用重启、不用重新登录，也不会因为工具箱更新而过期（它指向的是安装目录，不是某个版本的拷贝）。写 C:\\Windows 需要管理员权限，由设置页的按钮拉起 UAC。
def shim_cmd_path():
    return os.path.join(os.environ.get("SystemRoot") or r"C:\\Windows", "coderland.cmd")


def shim_cmd_text(d):
    from majing import installer
    default = os.path.join(r"%LOCALAPPDATA%", "Programs", os.path.basename(installer.default_dir()))
    target = default + "\\" + EXE if _norm(d) == _norm(installer.default_dir()) else os.path.join(d, EXE)     # 装在默认位置用 %LOCALAPPDATA%（多用户各用各的），否则写死
    return ("@echo off\r\nrem coderland: forwarder created by Majing Toolbox (settings page). Safe to delete.\r\n"
            'if not exist "%s" (\r\n  echo coderland.exe not found: %s 1>&2\r\n  exit /b 9009\r\n)\r\n"%s" %%*\r\nexit /b %%errorlevel%%\r\n' % (target, target, target))


def shim_cmd_status(d=None):
    """{exists, current}：current = 内容和现在应该写的一致。"""
    p = shim_cmd_path()
    d = d or install_dir()
    try:
        have = open(p, "rb").read().decode("ascii", "replace") if os.path.exists(p) else None
    except OSError:
        have = None
    return {"exists": have is not None, "current": bool(d and have == shim_cmd_text(d)), "path": p}


def shim_cmd_install(d=None):
    """写 C:\\Windows\\coderland.cmd。没权限抛 PermissionError。"""
    d = d or install_dir()
    if not d:
        raise OSError("不是安装版")
    with open(shim_cmd_path(), "wb") as f:
        f.write(shim_cmd_text(d).encode("ascii"))
    log.info("已写入 %s", shim_cmd_path())


def shim_cmd_remove():
    p = shim_cmd_path()
    try:
        if os.path.exists(p):
            os.remove(p)
            return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------------- 自动修复：环境确实是旧的、转发文件又没有时，启动后弹一次管理员确认
_NOWIN = 0x08000000


def _explorer_pids():
    try:
        out = subprocess.run(["tasklist", "/fi", "IMAGENAME eq explorer.exe", "/fo", "csv", "/nh"], capture_output=True, text=True, creationflags=_NOWIN, timeout=15,
                             encoding="oem", errors="replace").stdout
    except Exception:                                        # noqa: BLE001
        return []
    pids = []
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) > 1 and parts[0].lower().endswith("explorer.exe") and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def _process_path(pid):
    """读别的进程（同一用户）环境里的 PATH；读不到返回 None。只支持 64 位 Windows 上的 64 位进程（PEB 偏移写死）。"""
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    nt.NtQueryInformationProcess.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]

    class PBI(ctypes.Structure):
        _fields_ = [("a", ctypes.c_void_p), ("Peb", ctypes.c_void_p), ("b", ctypes.c_void_p * 4)]

    h = k.OpenProcess(0x1010, False, pid)                    # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return None
    try:
        def rd(addr, size):
            buf = ctypes.create_string_buffer(size)
            n = ctypes.c_size_t()
            if not k.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n)):
                raise OSError("读进程内存失败")
            return buf.raw[:n.value]
        pbi = PBI()
        if nt.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), None) != 0 or not pbi.Peb:
            return None
        params = struct.unpack("<Q", rd(pbi.Peb + 0x20, 8))[0]
        env = struct.unpack("<Q", rd(params + 0x80, 8))[0]
        size = struct.unpack("<Q", rd(params + 0x3F0, 8))[0]
        if not env or not (0 < size < (8 << 20)):
            return None
        data = rd(env, size).decode("utf-16-le", "ignore")
        for kv in data.split("\0"):
            if kv[:5].upper() == "PATH=":
                return kv[5:]
        return ""
    except Exception:                                        # noqa: BLE001
        return None
    finally:
        k.CloseHandle(h)


def env_stale(d=None):
    """资源管理器（Win+R / 开始菜单开终端的父进程）的 PATH 里没有安装目录，但注册表里的用户 PATH 有 → True；有 → False；判断不了 → None。"""
    try:
        if sys.platform != "win32" or struct.calcsize("P") != 8:
            return None
        d = d or install_dir()
        if not d or not path_has(d):
            return None
        paths = [p for p in (_process_path(x) for x in _explorer_pids()) if p is not None]
        if not paths:
            return None
        want = _norm(d)
        return not any(want in [_norm(x) for x in p.split(";")] for p in paths)
    except Exception as e:                                   # noqa: BLE001
        log.warning("检测资源管理器环境失败：%s", e)
        return None


def run_admin(argv):
    """拉起 UAC，以管理员身份跑一条自己的命令行（如 ["self", "admin-shim"]），等它结束。返回 {ok, code} / {ok: False, cancelled} / {ok: False, error}。"""
    import ctypes
    from ctypes import wintypes as wt
    if sys.platform != "win32":
        return {"ok": False, "error": "只支持 Windows"}
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, ["--cli"] + argv
    else:
        exe, params = sys.executable, [os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "coderland.py")] + argv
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


def run_admin_shim():
    """以管理员身份在 Windows 目录放 coderland.cmd。返回 {ok, cancelled?, error?}。"""
    r = run_admin(["self", "admin-shim"])
    if "code" not in r:
        return r
    return {"ok": True} if shim_cmd_status()["current"] else {"ok": False, "error": "没有写成功（退出码 %s）" % r["code"]}


def auto_fix_shell(delay=8):
    """工具箱启动（含更新后重启）时调用：转发文件没有、且资源管理器环境确实是旧的，才弹一次管理员确认去放。拒绝/失败过一次就不再自动弹
    （设置项 cli_shim_tried）；想重试：管理员终端里 coderland self admin-shim，或把 cli_shim_tried 删掉重启工具箱。"""
    try:
        d = install_dir()
        if not d or not enabled():
            return
        from majing.settings import settings
        if shim_cmd_status(d)["current"] or settings.get("cli_shim_tried"):
            return
        time.sleep(delay)                                    # 等界面出来再弹，别一启动就盖一个系统弹窗
        if env_stale(d) is not True:
            return
        settings.set("cli_shim_tried", True)
        r = run_admin_shim()
        log.info("自动修复终端命令：%s", r)
    except Exception as e:                                   # noqa: BLE001
        log.warning("自动修复终端命令失败：%s", e)
