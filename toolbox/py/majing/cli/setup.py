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
import sys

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
        return {"ok": True, "changed": changed, "path_added": added, "shim": linked, "exe": dst}
    except Exception as e:                                   # noqa: BLE001
        log.warning("安装 coderland 命令失败：%s", e)
        return {"ok": False, "reason": str(e)}


def uninstall(d=None):
    d = d or install_dir()
    out = {"ok": True, "removed": []}
    if d:
        out["shim_removed"] = unlink_shim(os.path.join(d, EXE))      # 先摘链接（要和真文件比对是不是同一个）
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
