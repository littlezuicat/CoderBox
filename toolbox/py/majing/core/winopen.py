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
import logging
import os
import subprocess
import sys
import threading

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
