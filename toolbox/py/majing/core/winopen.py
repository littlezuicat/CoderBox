# -*- coding: utf-8 -*-
"""Windows 下打开文件 / 在资源管理器中定位文件的鲁棒实现。

为什么不只用 `explorer.exe /select, path`：
  · 某些设备上 explorer 命令行对含逗号/空格/长路径/虚拟目录的参数解析异常，会静默失效或打开“文档”；
  · 无控制台 PyInstaller exe 里调用 subprocess 未传 DEVNULL 在部分系统上会抛句柄无效错误；
  · 第三方默认打开方式或注册表缺少 "open" 动词时，os.startfile 也可能失败。

分级降级策略（均使用独立 WinDLL 句柄，不污染全局 ctypes.windll 的 argtypes）：
  · reveal(path)：
      1) Win32 Shell API `SHOpenFolderAndSelectItems`（在独立 STA 线程里调用，支持逗号/中文/长路径，并直接复用且前置窗口）
      2) `explorer.exe /select,"<path>"`（逗号后无空格，显式 DEVNULL）
      3) 直接打开父目录 `open_path(dirname)`
  · open_path(path)：
      1) `os.startfile(path)`
      2) `ShellExecuteW(None, None, path, None, cwd, SW_SHOWNORMAL)`（动词传 None 走系统默认关联，兼容无 open 动词的情况）
      3) 若仍是文件且打开失败，降级为 `reveal(path)` 让用户至少能直接看到文件
"""
import contextlib
import logging
import os
import subprocess
import sys
import threading
import time

log = logging.getLogger("majing.open")


def _shell_select_win(path):
    """在独立 STA 线程中调用 SHOpenFolderAndSelectItems 选中目标文件/文件夹。成功返回 True。"""
    import ctypes
    from ctypes import wintypes

    res = {"ok": False, "err": None}

    def run():
        ole32 = ctypes.WinDLL("ole32")
        shell32 = ctypes.WinDLL("shell32")

        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None

        shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
        shell32.ILCreateFromPathW.restype = ctypes.c_void_p
        shell32.ILFree.argtypes = [ctypes.c_void_p]
        shell32.ILFree.restype = None
        shell32.SHOpenFolderAndSelectItems.argtypes = [
            ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD,
        ]
        shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long

        hr_init = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        need_uninit = hr_init in (0, 1)            # S_OK / S_FALSE
        pidl = None
        try:
            pidl = shell32.ILCreateFromPathW(path)
            if not pidl:
                res["err"] = "ILCreateFromPathW returned NULL"
                return
            hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
            if hr == 0:
                res["ok"] = True
            else:
                res["err"] = "SHOpenFolderAndSelectItems hr=0x%08X" % (hr & 0xFFFFFFFF)
        except Exception as e:                     # noqa: BLE001
            res["err"] = str(e)
        finally:
            if pidl:
                try:
                    shell32.ILFree(pidl)
                except Exception:                  # noqa: BLE001
                    pass
            if need_uninit:
                try:
                    ole32.CoUninitialize()
                except Exception:                  # noqa: BLE001
                    pass

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(4.0)
    if not res["ok"]:
        log.warning("SHOpenFolderAndSelectItems 失败（%s）：%s", path, res["err"] or "timeout")
    return res["ok"]


def _shell_exec_win(path):
    """ShellExecuteW 兜底：lpOperation=None 走系统默认关联动词。返回值 >32 表示成功。"""
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32")
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    cwd = path if os.path.isdir(path) else (os.path.dirname(path) or None)
    r = shell32.ShellExecuteW(None, None, path, None, cwd, 1)  # SW_SHOWNORMAL
    ok = bool(r and int(r) > 32)
    if not ok:
        log.warning("ShellExecuteW 失败（%s）：code=%s", path, r)
    return ok


def open_path(path, fallback_reveal=True):
    """用系统默认程序打开文件，或直接打开文件夹。"""
    if not path:
        return False
    p = os.path.abspath(os.path.normpath(str(path)))
    if not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent and os.path.isdir(parent):
            p = parent
        else:
            log.warning("open_path 目标不存在：%s", path)
            return False

    if sys.platform == "win32":
        try:
            os.startfile(p)
            return True
        except OSError as e:
            log.warning("os.startfile 失败（%s）：%s", p, e)
        try:
            if _shell_exec_win(p):
                return True
        except Exception as e:                     # noqa: BLE001
            log.warning("ShellExecuteW 异常（%s）：%s", p, e)
        if fallback_reveal and os.path.isfile(p):
            return reveal(p)
        return False

    try:
        cmd = ["open", p] if sys.platform == "darwin" else ["xdg-open", p]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError as e:
        log.warning("open_path 失败（%s）：%s", p, e)
        return False


def reveal(path):
    """在系统文件管理器中定位并高亮选中文件（若路径是文件夹则直接打开该文件夹）。"""
    if not path:
        return False
    p = os.path.abspath(os.path.normpath(str(path)))
    if not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent and os.path.isdir(parent):
            return open_path(parent, fallback_reveal=False)
        log.warning("reveal 目标不存在：%s", path)
        return False

    if os.path.isdir(p):
        return open_path(p, fallback_reveal=False)

    if sys.platform == "win32":
        # 1) 首选原生 Shell API：不受逗号/空格/长路径影响，且会前置窗口
        if _shell_select_win(p):
            return True
        # 2) 回退 explorer.exe /select,"<path>"（注意逗号后不加空格 + 显式 DEVNULL）
        try:
            subprocess.Popen(
                'explorer.exe /select,"%s"' % p.replace('"', ""),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return True
        except OSError as e:
            log.warning("explorer /select 失败（%s）：%s", p, e)
        # 3) 最终兜底：至少把所在文件夹打开
        parent = os.path.dirname(p)
        return open_path(parent, fallback_reveal=False) if parent else False

    try:
        cmd = ["open", "-R", p] if sys.platform == "darwin" else ["xdg-open", os.path.dirname(p)]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError as e:
        log.warning("reveal 失败（%s）：%s", p, e)
        return False


# ---------------------------------------------------------------------------------------------
# 启动 VS Code 用的干净环境 + 把 VS Code 窗口切到前台
def _reg_path(user):
    """注册表里登记的 PATH（系统的或当前用户的），变量已展开；读不到返回空串。"""
    try:
        import winreg
        root, sub = ((winreg.HKEY_CURRENT_USER, "Environment") if user else
                     (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
        with winreg.OpenKey(root, sub) as k:
            return os.path.expandvars(str(winreg.QueryValueEx(k, "Path")[0]))
    except (ImportError, OSError):
        return ""


def repair_path(env=None):
    """本进程的 PATH 里没有 System32 就补全：系统的 + 用户的 + 原来有的。正常的 PATH 一个字不动。返回有没有改。
    遇到过工具箱从资源管理器启动、更新重启后 PATH 是空的：别人连过来（共享）的终端和命令都继承它，nvidia-smi、powershell 全找不到。"""
    env = os.environ if env is None else env
    root = env.get("SystemRoot") or r"C:\Windows"
    sys32 = root + r"\System32"

    def key(p):
        return p.strip().strip('"').rstrip("\\/").lower()
    cur = [p for p in env.get("PATH", "").split(";") if p.strip()]
    if key(sys32) in map(key, cur):
        return False
    out, seen = [], set()
    must = [sys32, root, sys32 + r"\Wbem", sys32 + r"\WindowsPowerShell\v1.0", sys32 + r"\OpenSSH"]
    for p in _reg_path(False).split(";") + must + _reg_path(True).split(";") + cur:
        if p.strip() and key(p) not in seen:
            seen.add(key(p))
            out.append(p.strip())
    env["PATH"] = ";".join(out)
    return True


_DLL_LOCK = threading.Lock()


@contextlib.contextmanager
def own_dlls():
    """在这里面启动的外部程序只用它自己的 DLL。打包后的程序把自己的解压目录设成了 DLL 搜索目录，子进程会继承，而且排在系统目录和 PATH 前面：
    终端里 conda 的 Python 会加载到工具箱自带的 libssl、sqlite3，版本对不上就报错。只包住“启动”那一下。"""
    if sys.platform != "win32":
        yield
        return
    import ctypes
    k = ctypes.WinDLL("kernel32")
    with _DLL_LOCK:
        old = ctypes.create_unicode_buffer(1024)
        n = k.GetDllDirectoryW(1024, old)
        if n:
            k.SetDllDirectoryW(None)
        try:
            yield
        finally:
            if n:
                k.SetDllDirectoryW(old)


def clean_env():
    """给外部程序（VS Code 等）用的环境变量：去掉 PyInstaller 的痕迹，临时目录换成当前用户自己的。
    工具箱有时是在 TEMP=C:\\Windows\\TEMP 的环境里运行的（比如自动更新重启后）；VS Code 继承它以后，Remote-SSH 把连接脚本写到
    C:\\Windows\\TEMP，本机再去读就是“拒绝访问”，表现为“VS Code 打开了但是 SSH 连不上”。PATH 里还有已经不存在的 _MEIxxxx 目录。"""
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("_PYI") or k in ("PYINSTALLER_RESET_ENVIRONMENT", "_MEIPASS2"):
            env.pop(k, None)
    env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if p and "_MEI" not in p)
    if sys.platform == "win32":
        lad = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        good = os.path.join(lad, "Temp")
        sysroot = (env.get("SystemRoot") or r"C:\Windows").lower()

        def usable(d):
            if not d or d.lower().startswith(sysroot):
                return False
            try:
                os.makedirs(d, exist_ok=True)
                return os.access(d, os.W_OK)
            except OSError:
                return False
        for k in ("TEMP", "TMP"):
            if not usable(env.get(k, "")):
                try:
                    os.makedirs(good, exist_ok=True)
                except OSError:
                    pass
                env[k] = good
    return env


def vscode_windows():
    """当前所有可见的 VS Code 窗口：{句柄: 标题}。"""
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes as wt
    u = ctypes.WinDLL("user32", use_last_error=True)
    out = {}
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        try:
            if u.IsWindowVisible(h):
                n = u.GetWindowTextLengthW(h)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(h, buf, n + 1)
                    if buf.value.endswith("Visual Studio Code"):
                        out[int(h)] = buf.value
        except Exception:                                    # noqa: BLE001
            pass
        return True
    u.EnumWindows(proc(cb), 0)
    return out


def _bring_front(hwnd):
    import ctypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    h = ctypes.c_void_p(hwnd)
    if u.IsIconic(h):
        u.ShowWindow(h, 9)                                   # SW_RESTORE
    u.keybd_event(0x12, 0, 0, 0)                             # 按一下 Alt：Windows 才肯让后台进程抢前台
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(h)
    u.BringWindowToTop(h)


def focus_vscode(alias, before, timeout=30.0):
    """点“在 VS Code 打开”之后，把那个 VS Code 窗口切到前台：标题带 [SSH: 别名] 的，或者新出现的 VS Code 窗口。
    VS Code 启动要几秒，所以轮询到出现为止；找到就切一次（窗口标题随后会变，不再重复抢焦点，免得打断用户）。"""
    if sys.platform != "win32":
        return False
    deadline = time.time() + timeout
    tag = "[SSH: %s]" % alias
    while time.time() < deadline:
        wins = vscode_windows()
        hit = next((h for h, t in wins.items() if tag in t), None) or next((h for h in wins if h not in before), None)
        if hit:
            try:
                _bring_front(hit)
                log.info("已把 VS Code 窗口切到前台：%s", wins.get(hit))
                return True
            except Exception:                                # noqa: BLE001
                log.exception("切换 VS Code 窗口失败")
                return False
        time.sleep(0.4)
    return False
