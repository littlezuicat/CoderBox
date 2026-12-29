# -*- coding: utf-8 -*-
"""安装 / 卸载。下载下来的就是安装包：直接运行会出现安装面板，把程序装到用户自己的目录（默认 %LOCALAPPDATA%\\Programs\\ClaudeToolbox；
要管理员确认一次，用来放行防火墙，见 firewall.py），建桌面和开始菜单快捷方式，在“设置 → 应用”里登记卸载项。装好之后从安装目录运行的就是正式的程序。

怎么区分“安装包”和“装好的程序”：安装目录里有一个 install.json（安装时写入）。exe 旁边有它 = 已安装的程序；没有 = 安装包。
用户的数据（设置、主机列表、加密的密码）在 %APPDATA%\\MajingToolbox，不在安装目录里：覆盖安装、更新、卸载（默认）都不动它。
卸载永远不会碰 ~/.ssh（私钥、config 是用户自己的）。"""
import json
import os
import shutil
import subprocess
import sys
import time

from majing import APP_NAME, APP_VERSION

APP_ID = "ClaudeToolbox"
EXE_NAME = "ClaudeToolbox.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeToolbox"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = APP_ID
LNK_NAME = APP_NAME + ".lnk"
UNINSTALL_LNK = "卸载" + APP_NAME + ".lnk"      # 放在安装目录里，双击就是卸载面板
NOWIN = 0x08000000 if sys.platform == "win32" else 0


# ------------------------------------------------------------------ 位置
def default_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share"), "Programs", APP_ID)


def _known_folder(guid_parts, fallback):
    if sys.platform != "win32":
        return fallback
    try:
        import ctypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]
        a, b, c, d = guid_parts
        g = GUID(a, b, c, (ctypes.c_ubyte * 8)(*d))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
            p = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            if p:
                return p
    except Exception:
        pass
    return fallback


def desktop_dir():
    return _known_folder((0xB4BFCC3A, 0xDB2C, 0x424C, (0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41)), os.path.join(os.path.expanduser("~"), "Desktop"))


def downloads_dir():
    """系统的“下载”文件夹。Windows 上可能被挪到别的盘；Linux 中文系统里叫“下载”，名字写在 user-dirs.dirs 里。"""
    home = os.path.expanduser("~")
    d = os.path.join(home, "Downloads")
    if sys.platform.startswith("linux"):
        try:
            with open(os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "user-dirs.dirs"), encoding="utf-8") as f:
                for line in f:
                    k, _, v = line.strip().partition("=")
                    v = v.strip('"').replace("$HOME", home).rstrip("/")
                    if k == "XDG_DOWNLOAD_DIR" and os.path.isabs(v) and v != home:          # 等于主目录 = 用户没设这一项
                        d = v
        except (OSError, UnicodeDecodeError):
            pass
    return _known_folder((0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7D)), d)


def start_menu_dir():
    return _known_folder((0xA77F5D77, 0x2E2B, 0x44C3, (0xA6, 0xA2, 0xAB, 0xA6, 0x01, 0x05, 0x4A, 0x51)),
                         os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Microsoft", "Windows", "Start Menu", "Programs"))


def _meta(d):
    return os.path.join(d, "install.json")


def is_installed_run():
    """当前进程是不是从装好的目录里运行的（Windows：exe 旁边有 install.json；macOS/Linux：打包运行）。"""
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        return bool(getattr(sys, "frozen", False))
    return bool(getattr(sys, "frozen", False)) and os.path.exists(_meta(os.path.dirname(os.path.abspath(sys.executable))))


def _mac_agent_plist():
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", "cn.zuicat.coderbox.plist")


def _linux_autostart_desktop():
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(cfg, "autostart", "cn.zuicat.coderbox.desktop")


def _autostart_target():
    """开机自启对应的程序路径：优先安装版路径，其次当前打包运行路径；开发模式返回空。"""
    if sys.platform == "darwin":
        if getattr(sys, "frozen", False) and os.path.isfile(sys.executable):
            return os.path.abspath(sys.executable)
        app_bin = "/Applications/MajingToolbox.app/Contents/MacOS/MajingToolbox"
        return app_bin if os.path.isfile(app_bin) else ""
    if sys.platform.startswith("linux"):
        appimg = os.environ.get("APPIMAGE")
        if appimg and os.path.isfile(appimg):
            return os.path.abspath(appimg)
        if getattr(sys, "frozen", False) and os.path.isfile(sys.executable):
            return os.path.abspath(sys.executable)
        for cand in ("/usr/bin/coderbox", "/opt/coderbox/MajingToolbox"):
            if os.path.isfile(cand):
                return cand
        return ""
    if is_installed_run():
        return os.path.abspath(sys.executable)
    ex = existing_install()
    if ex:
        p = os.path.join(ex["dir"], EXE_NAME)
        if os.path.isfile(p):
            return p
    if getattr(sys, "frozen", False) and os.path.isfile(sys.executable):
        return os.path.abspath(sys.executable)
    return ""


def autostart_get():
    """读取当前开机自启状态（Windows: HKCU\\...\\Run；macOS: LaunchAgents；Linux: ~/.config/autostart/*.desktop，均免管理员）。"""
    target = _autostart_target()
    if sys.platform == "darwin":
        p = _mac_agent_plist()
        return {"enabled": os.path.isfile(p), "supported": bool(target), "exe": target}
    if sys.platform.startswith("linux"):
        p = _linux_autostart_desktop()
        return {"enabled": os.path.isfile(p), "supported": bool(target), "exe": target}
    if sys.platform != "win32":
        return {"enabled": False, "supported": False, "exe": ""}
    enabled = False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, RUN_NAME)
            if isinstance(val, str) and val.strip():
                exe = val.strip()
                if exe.startswith('"'):
                    exe = exe[1:].split('"', 1)[0]
                else:
                    exe = exe.split()[0]
                enabled = os.path.isfile(exe)
    except OSError:
        enabled = False
    return {"enabled": enabled, "supported": bool(target), "exe": target}


def autostart_set(enable):
    """开启或关闭开机自启（Windows 写注册表 Run，macOS 写 LaunchAgent plist，启动带 --autostart）。"""
    if sys.platform == "darwin":
        p = _mac_agent_plist()
        if enable:
            target = _autostart_target()
            if not target:
                return {"ok": False, "error": "开发模式下无法设置开机自启，请将 MajingToolbox.app 拖入「应用程序」后再开启。"}
            try:
                plistlib = __import__("plistlib")
                os.makedirs(os.path.dirname(p), exist_ok=True)
                data = {
                    "Label": "cn.zuicat.coderbox",
                    "ProgramArguments": [target, "--autostart"],
                    "RunAtLoad": True,
                    "KeepAlive": False,
                }
                with open(p, "wb") as f:
                    plistlib.dump(data, f)
            except OSError as e:
                return {"ok": False, "error": "写入 macOS 开机自启配置失败：%s" % e}
        else:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            except OSError as e:
                return {"ok": False, "error": "移除 macOS 开机自启配置失败：%s" % e}
        return {"ok": True, **autostart_get()}
    if sys.platform.startswith("linux"):
        p = _linux_autostart_desktop()
        if enable:
            target = _autostart_target()
            if not target:
                return {"ok": False, "error": "开发模式下无法设置开机自启，请使用 .deb 或 .AppImage 安装版。"}
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=%s\n"
                    "Comment=CoderBox 科研与开发效率工具箱\n"
                    "Exec=\"%s\" --autostart\n"
                    "Icon=coderbox\n"
                    "Terminal=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                ) % (APP_NAME, target.replace('"', '\\"'))
                with open(p, "w", encoding="utf-8") as f:
                    f.write(content)
            except OSError as e:
                return {"ok": False, "error": "写入 Linux 开机自启配置失败：%s" % e}
        else:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            except OSError as e:
                return {"ok": False, "error": "移除 Linux 开机自启配置失败：%s" % e}
        return {"ok": True, **autostart_get()}
    if sys.platform != "win32":
        return {"ok": False, "error": "当前系统不支持开机自启"}
    import winreg
    if enable:
        target = _autostart_target()
        if not target:
            return {"ok": False, "error": "开发模式下无法设置开机自启，请使用安装版工具箱。"}
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, '"%s" --autostart' % target)
        except OSError as e:
            return {"ok": False, "error": "写入开机自启失败：%s" % e}
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        except OSError:
            pass
    return {"ok": True, **autostart_get()}


def existing_install():
    """已装的版本：{dir, version}，没有返回 None。先看注册表里登记的位置，再看默认位置。"""
    cands = []
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
                cands.append(winreg.QueryValueEx(k, "InstallLocation")[0])
        except OSError:
            pass
    cands.append(default_dir())
    for d in cands:
        try:
            with open(_meta(d), encoding="utf-8") as f:
                m = json.load(f)
            if os.path.exists(os.path.join(d, EXE_NAME)):
                return {"dir": d, "version": m.get("version", "")}
        except Exception:
            continue
    return None


# ------------------------------------------------------------------ 快捷方式 / 注册表
def _make_shortcut(lnk, target, workdir, args=""):
    os.makedirs(os.path.dirname(lnk), exist_ok=True)
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        try:
            sc = win32com.client.Dispatch("WScript.Shell").CreateShortCut(lnk)
            sc.TargetPath = target
            sc.Arguments = args
            sc.WorkingDirectory = workdir
            sc.IconLocation = target + ",0"
            sc.Description = APP_NAME
            sc.Save()
        finally:
            sc = None                                # 要赶在 CoUninitialize 之前放掉
            pythoncom.CoUninitialize()
        return
    except Exception:
        pass
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');$s.TargetPath='%s';$s.Arguments='%s';$s.WorkingDirectory='%s';$s.IconLocation='%s,0';$s.Save()"
          % (lnk.replace("'", "''"), target.replace("'", "''"), args.replace("'", "''"), workdir.replace("'", "''"), target.replace("'", "''")))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, creationflags=NOWIN, timeout=30)


def put_uninstaller(d):
    """在安装目录里放“卸载码境工具箱”。起始位置不能是安装目录：卸载时它占着，文件夹删不掉。"""
    _make_shortcut(os.path.join(d, UNINSTALL_LNK), os.path.join(d, EXE_NAME), os.path.dirname(d), "--uninstall")


def ensure_uninstaller():
    d = os.path.dirname(os.path.abspath(sys.executable))
    if sys.platform == "win32" and is_installed_run() and not os.path.exists(os.path.join(d, UNINSTALL_LNK)):
        try:
            put_uninstaller(d)
        except Exception:                            # noqa: BLE001
            pass


def _register(d, exe, size_kb):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, val in [("DisplayName", APP_NAME), ("DisplayVersion", APP_VERSION), ("Publisher", "zuicat"), ("InstallLocation", d),
                          ("DisplayIcon", exe + ",0"), ("UninstallString", '"%s" --uninstall' % exe), ("URLInfoAbout", "https://www.zuicat.cn/")]:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))


def _check_dir(d):
    d = (d or "").strip().strip('"')
    if not d or not os.path.isabs(d):
        raise ValueError("请填写完整的安装路径，比如 C:\\Users\\你\\AppData\\Local\\Programs\\ClaudeToolbox。")
    d = os.path.normpath(d)
    if os.path.dirname(d) == d:
        raise ValueError("不能直接装在磁盘根目录，请选一个文件夹。")
    if os.path.isfile(d):
        raise ValueError("这个路径是一个文件，请选文件夹。")
    return d


# ------------------------------------------------------------------ 安装
def install(opts, emit):
    """把正在运行的这个 exe 装到 opts['dir']。emit(百分比, 文字) 报告进度。返回 {ok, exe, error}。"""
    if not getattr(sys, "frozen", False):
        return {"ok": False, "error": "开发模式下不能安装，请使用打包好的安装包。"}
    try:
        d = _check_dir(opts.get("dir"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    src = os.path.abspath(sys.executable)
    target = os.path.join(d, EXE_NAME)
    if sys.platform == "win32":
        from majing import firewall
        emit(1, "等待管理员确认…")
        if firewall.ask(target) in ("refused", "timeout"):
            return {"ok": False, "error": "没有管理员确认，没有安装。"}
    try:
        emit(3, "准备安装目录…")
        if sys.platform == "win32":
            from majing.core import pdfagent
            pdfagent.stop()                          # 旧的后台组件占着程序文件
        os.makedirs(d, exist_ok=True)
        if os.path.exists(target):
            try:
                os.remove(target)
            except OSError:                        # 正在运行的 exe 不能删，但可以改名
                old = target + ".old"
                try:
                    if os.path.exists(old):
                        os.remove(old)
                except OSError:
                    pass
                os.replace(target, old)
        total = os.path.getsize(src)
        done = 0
        tmp = target + ".part"
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                buf = fi.read(1024 * 1024)
                if not buf:
                    break
                fo.write(buf)
                done += len(buf)
                emit(5 + int(done * 80 / max(total, 1)), "正在复制程序文件…")
        os.replace(tmp, target)
        with open(_meta(d), "w", encoding="utf-8") as f:
            json.dump({"version": APP_VERSION, "installed_at": time.time(), "dir": d, "from": src}, f, ensure_ascii=False)
        if sys.platform == "win32":
            if opts.get("desktop", True):
                emit(88, "创建桌面快捷方式…")
                _make_shortcut(os.path.join(desktop_dir(), LNK_NAME), target, d)
            if opts.get("startmenu", True):
                emit(92, "添加到开始菜单…")
                _make_shortcut(os.path.join(start_menu_dir(), LNK_NAME), target, d)
            put_uninstaller(d)
            emit(96, "登记到“设置 → 应用”…")
            _register(d, target, total // 1024)
        emit(100, "安装完成")
        return {"ok": True, "exe": target, "dir": d}
    except PermissionError:
        return {"ok": False, "error": "没有权限写入这个位置，请换一个文件夹（比如默认位置）。"}
    except OSError as e:
        return {"ok": False, "error": "安装失败：%s" % e}


def launch(exe):
    from majing.core import updater
    subprocess.Popen([exe, "--installed"], cwd=os.path.dirname(exe), close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=NOWIN if sys.platform == "win32" else 0, env=updater.fresh_env())


def _spawn_detached(cmd):
    """起一个在本进程退出后还能继续跑的命令。无控制台的 exe 没有可继承的标准句柄，必须显式给 DEVNULL。
    优先脱离当前进程的作业对象（BREAKAWAY）；有些启动器（计划任务等）的作业不允许脱离，子进程会随作业一起被杀，
    这时改走 WMI 创建（由系统服务出面起进程，不在这个作业里）；都不行才退回普通启动。"""
    dn = subprocess.DEVNULL
    kw = dict(close_fds=True, stdin=dn, stdout=dn, stderr=dn)
    try:
        subprocess.Popen(cmd, creationflags=NOWIN | 0x01000000 | 0x00000200, **kw)   # BREAKAWAY_FROM_JOB | NEW_PROCESS_GROUP
        return
    except OSError:
        pass
    try:
        import base64
        ps = "([wmiclass]'Win32_Process').Create('%s') | Out-Null" % cmd.replace("'", "''")
        enc = base64.b64encode(ps.encode("utf-16-le")).decode()
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], creationflags=NOWIN, timeout=30,
                           stdin=dn, stdout=dn, stderr=dn)
        if r.returncode == 0:
            return
    except Exception:
        pass
    subprocess.Popen(cmd, creationflags=NOWIN, **kw)



# ------------------------------------------------------------------ 卸载
def _procs(match):
    """程序路径符合 match(小写路径) 的进程：[(进程号, 句柄)]，不含自己和启动自己的那个外壳进程。句柄用完要关。"""
    import ctypes
    from ctypes import wintypes as W
    k, ps = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
    k.CloseHandle.argtypes = [W.HANDLE]
    ids, n = (W.DWORD * 8192)(), W.DWORD()
    ps.EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(n))
    out, skip = [], (0, os.getpid(), os.getppid())                         # getppid 每次要 10 毫秒，别放进循环
    for pid in ids[:n.value // 4]:
        if pid in skip:
            continue
        h = k.OpenProcess(0x1000, False, pid)                              # 只查路径，对上了再要“结束”权限
        if not h:
            continue
        buf, size = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
        hit = k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and match(buf.value.lower())
        k.CloseHandle(h)
        h = hit and k.OpenProcess(0x0001 | 0x100000, False, pid)           # 结束 | 等待
        if h:
            out.append((pid, h))
    return out


def quit_running(exe, wait=8):
    """卸载前让还在托盘里跑的工具箱退出，不然程序文件删不掉。先好好说，不退（或者旧版听不懂）再结束；自带的远程桌面一起收掉。"""
    import ctypes
    from ctypes import wintypes as W
    from majing import tray
    k = ctypes.WinDLL("kernel32")
    k.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k.CloseHandle.argtypes = [W.HANDLE]
    exe = os.path.abspath(exe).lower()
    asked = tray.quit_existing(tray.instance_key(os.path.dirname(exe)))
    end = time.time() + (wait if asked else 0)
    local = os.environ.get("LOCALAPPDATA")
    desk = os.path.join(local, "MajingToolbox", "rustdesk_home").lower() + os.sep if local else ""
    for match in (lambda p: p == exe, lambda p: bool(desk) and p.startswith(desk)):
        for _, h in _procs(match):
            if k.WaitForSingleObject(h, int(max(0, end - time.time()) * 1000)):
                k.TerminateProcess(h, 0)
                k.WaitForSingleObject(h, 3000)
            k.CloseHandle(h)


def _remove_cmd(d):
    """等本进程退出后删程序的命令。文件夹里只有我们的东西就整个删；装在用户自己的文件夹里时只删我们的文件。"""
    ours = (EXE_NAME, EXE_NAME + ".old", EXE_NAME + ".part", "install.json", UNINSTALL_LNK)
    try:
        only = all(n in ours for n in os.listdir(d))
    except OSError:
        only = False
    if only:
        act, left = 'rmdir /s /q "%s" 2>nul' % d, d
    else:
        act, left = "del /f /q %s 2>nul" % " ".join('"%s"' % os.path.join(d, n) for n in ours), os.path.join(d, EXE_NAME)
    # 注意 cmd 里 if 后面的 & 属于 if 的分支：if 条件不成立时 & 后面的 ping 会被一起跳过（循环就没有等待了），所以 if 要用括号圈住
    inner = 'for /l %%i in (1,1,60) do (%s & (if not exist "%s" exit) & ping -n 2 127.0.0.1 >nul)' % (act, left)
    # 整条命令作为一个字符串交给 cmd（/s 去掉最外层引号），别用列表：列表会把里面的引号拼坏；命令行里 for 变量只写一个 %；最多重试约 1 分钟，等本进程退出
    return 'cmd.exe /d /s /c "%s"' % inner


def uninstall(opts, emit):
    """卸载当前运行的这份（必须是装好的）。opts['remove_data']：同时删除设置、主机列表等本程序的数据（~/.ssh 永远不动）。"""
    exe = os.path.abspath(sys.executable)
    d = os.path.dirname(exe)
    if not os.path.exists(_meta(d)):
        return {"ok": False, "error": "这不是安装版程序，无法卸载。"}
    try:
        if sys.platform == "win32":
            emit(3, "关闭正在运行的码境工具箱…")
            try:
                from majing.core import pdfagent
                pdfagent.uninstall()                 # 划词自动修复组件一起卸掉
            except Exception:                        # noqa: BLE001
                pass
            try:
                quit_running(exe)
            except Exception:                        # noqa: BLE001
                pass
        emit(10, "删除快捷方式…")
        for lnk in (os.path.join(desktop_dir(), LNK_NAME), os.path.join(start_menu_dir(), LNK_NAME)):
            try:
                os.remove(lnk)
            except OSError:
                pass
        try:
            from majing.cli import setup as cli_setup
            cli_setup.uninstall(d)                   # 删 coderland.exe 并从用户 PATH 摘掉安装目录
        except Exception:                            # noqa: BLE001
            pass
        try:
            from majing.core import sshconf
            sshconf.drop_link()                      # ssh 配置里共享主机那行换回只用系统 ssh 的写法
        except Exception:                            # noqa: BLE001
            pass
        emit(40, "清理卸载项…")
        if sys.platform == "win32":
            try:
                autostart_set(False)                 # 卸载时一并清理开机自启项
            except Exception:                        # noqa: BLE001
                pass
            try:
                import winreg
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
            except OSError:
                pass
        if opts.get("remove_data"):
            emit(60, "删除设置和主机列表…")
            for base in (os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")):
                if base:
                    shutil.rmtree(os.path.join(base, "MajingToolbox"), ignore_errors=True)
        local = os.environ.get("LOCALAPPDATA")
        if local:                                         # 负载包（程序本体的一部分）总是删；ffmpeg 等下载的组件跟着“删除数据”走
            shutil.rmtree(os.path.join(local, "MajingToolbox", "payload"), ignore_errors=True)
            shutil.rmtree(os.path.join(local, "MajingToolbox", "ssh"), ignore_errors=True)
        emit(85, "删除程序文件…")
        if sys.platform == "win32":      # 自己正在运行，删不了自己：交给一个延迟几秒的独立命令，等本进程退出后再删
            os.chdir(os.path.dirname(d))                  # 删除命令会沿用当前目录，占着安装目录就删不掉
            _spawn_detached(_remove_cmd(d))
        emit(100, "已卸载")
        return {"ok": True}
    except OSError as e:
        return {"ok": False, "error": "卸载失败：%s" % e}
