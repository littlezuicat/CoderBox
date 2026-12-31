# -*- coding: utf-8 -*-
"""码境工具箱 2.x：React 界面（Clash Verge Rev 风格）+ Python 后端，用 pywebview（Windows 上是系统自带的 WebView2）显示。"""
import logging
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 必须赶在 pywebview 之前：它启动时会调 SetProcessDPIAware()（“系统级”DPI 感知，只认主屏缩放）。
# 一旦窗口挪到缩放不同的显示器（比如主屏 150%、外接 1080P 是 100%），系统会把整个窗口位图拉伸，文字就发糊。
# 先声明“每显示器 V2”感知，WebView2 就会按窗口所在显示器的真实缩放渲染；进程的 DPI 感知只能设一次，pywebview 之后那次调用会被忽略。
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))      # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except Exception:                                                                 # noqa: BLE001  老系统没有这个接口就保持原样
        pass
elif sys.platform.startswith("linux"):
    # WebKit2GTK 2.42+ 在 NVIDIA 专有驱动或部分 Wayland 会话下启用 DMA-BUF 渲染容易白屏/EGL_BAD_ALLOC 崩溃
    if os.path.exists("/dev/nvidia0") or os.environ.get("XDG_SESSION_TYPE") == "wayland":
        os.environ.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")

from majing import lowmem

lowmem.setup()                                                                        # Linux 省内存，要在下面这些导入之前

from majing import APP_NAME, APP_VERSION, installer, log
from majing.core import updater
from majing.settings import settings
from api import Api


def web_index():
    base = getattr(sys, "_MEIPASS", HERE)
    for p in (os.path.join(base, "web", "index.html"), os.path.join(HERE, "..", "web", "dist", "index.html")):
        if os.path.exists(p):
            return os.path.abspath(p)
    raise SystemExit("找不到界面文件 web/index.html")


def skip_local_name_lookup():
    """界面的本地服务启动时会按 127.0.0.1 反查本机名（http.server 里的 getfqdn），Mac 上网络不好时要卡几十秒，期间窗口一直是白的。
    这个名字没人用，直接给 localhost。"""
    if sys.platform == "win32":
        return
    orig = socket.getfqdn
    socket.getfqdn = lambda name="": "localhost" if name in ("127.0.0.1", "localhost") else orig(name)


def mark_verified():
    """界面加载成功：给当前负载包打上“启动成功”的标记（引导程序下次就敢继续用它；没有这个标记又留着 .launching 就会退回上一版）。"""
    d = os.environ.get("MAJING_PAYLOAD")
    if not d:
        return
    try:
        with open(os.path.join(d, ".verified"), "w") as f:
            f.write(str(time.time()))
        os.remove(os.path.join(d, ".launching"))
    except OSError:
        pass


def unmark_launching():
    """只是来叫醒已经开着的工具箱：去掉引导程序打的“正在启动”。新版常常已经在后台放好，不去掉的话会被当成启动失败，下次就退回旧版。"""
    d = os.environ.get("MAJING_PAYLOAD")
    try:
        if d:
            os.remove(os.path.join(d, ".launching"))
    except OSError:
        pass


def apply_staged_exe(args):
    """上次在后台下好的整包，趁刚启动换上再重开。换成了返回 True；换不成照常用旧版，同一个版本不再自动试。"""
    m = updater.staged() if sys.platform == "win32" and updater.exe_path() else None
    if not m:
        return False
    log.setup()
    lg = logging.getLogger("majing.update")
    settings.set("upd_tried", m["version"])
    try:
        updater.apply_staged()
        updater.relaunch(args, autostart="--autostart" in args)
    except Exception:                                        # noqa: BLE001
        lg.exception("启动时换整包失败，继续用现在的版本")
        return False
    lg.info("整包已换成 %s，重新打开", m["version"])
    return True


def run_mode(args):
    """怎么启动的：--uninstall = 卸载面板；Windows 打包版旁边没有 install.json = 安装面板；macOS/Linux 直接正常运行。
    --portable / --after-update / MAJING_PORTABLE 可以跳过安装面板（绿色运行、更新后重启、开发测试）。"""
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        return "app"
    if "--uninstall" in args:
        return "uninstaller"
    if getattr(sys, "frozen", False) and not installer.is_installed_run() and not os.environ.get("MAJING_PORTABLE") \
            and not any(a == "--portable" or a.startswith("--after-update=") for a in args):
        return "installer"
    return "app"


def _dark_theme():
    """窗口刚出来、页面还没画出来时的底色要和启动动画一致：设置里是深色，或“跟随系统”且系统是深色。"""
    t = settings.get("theme", "light")
    if t == "dark":
        return True
    if t == "system" and sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    if t == "system" and sys.platform == "darwin":
        try:
            import subprocess
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True, timeout=2)
            return r.returncode == 0 and "dark" in (r.stdout or "").lower()
        except Exception:                                    # noqa: BLE001
            pass
    if t == "system" and sys.platform.startswith("linux"):
        try:
            import subprocess
            r = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], capture_output=True, text=True, timeout=2)
            if r.returncode == 0 and "dark" in (r.stdout or "").lower():
                return True
            r2 = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"], capture_output=True, text=True, timeout=2)
            if r2.returncode == 0 and "dark" in (r2.stdout or "").lower():
                return True
        except Exception:                                    # noqa: BLE001
            pass
    return False


def _patch_linux_gtk_eval():
    """修复 pywebview 6.2.1 在 Linux WebKit2GTK 下 evaluate_javascript(length=len(script)) 把字符数当 UTF-8 字节数，导致含中文 JS 被截断的 Bug。"""
    try:
        gtk_mod = __import__("webview.platforms.gtk", fromlist=["BrowserView", "glib", "logger"])
        BV = gtk_mod.BrowserView
        if getattr(BV, "_majing_utf8_patched", False):
            return

        def _fixed_evaluate_js(self, script, parse_json=True):
            result_semaphore = threading.Semaphore(0)
            result = None

            def _callback(wv, task):
                nonlocal result
                try:
                    value = wv.evaluate_javascript_finish(task)
                    res = self._convert_js_value(value)
                    if parse_json and res:
                        try:
                            result = __import__("json").loads(res)
                        except Exception:                    # noqa: BLE001
                            pass
                    else:
                        result = res
                except Exception as e:                       # noqa: BLE001
                    gtk_mod.logger.exception(e)
                result_semaphore.release()

            def _run():
                try:
                    self.webview.evaluate_javascript(
                        script=script,
                        length=len(script.encode("utf-8")) if isinstance(script, str) else len(script),
                        world_name=None,
                        source_uri=None,
                        cancellable=None,
                        callback=_callback,
                    )
                except Exception:                            # noqa: BLE001
                    gtk_mod.logger.exception("Error evaluating JavaScript")
                    result_semaphore.release()

            gtk_mod.glib.idle_add(_run)
            result_semaphore.acquire()
            return result

        BV.evaluate_js = _fixed_evaluate_js
        BV._majing_utf8_patched = True
    except Exception:                                        # noqa: BLE001
        pass


def main():
    import webview
    from webview.dom import DOMEventHandler
    if sys.platform.startswith("linux"):
        _patch_linux_gtk_eval()
    path_fixed = False
    if sys.platform == "win32":
        from majing.core import winopen
        path_fixed = winopen.repair_path()               # 要赶在共享服务、终端等子进程之前
    args = sys.argv[1:]
    mode = run_mode(args)
    after_update = any(a.startswith("--after-update=") for a in args)
    show_after_update = mode == "app" and sys.platform == "win32" and after_update and "--autostart" not in args
    autostart_bg = mode == "app" and "--autostart" in args and not show_after_update
    tray_key = None
    if mode == "app" and (sys.platform in ("win32", "darwin") or sys.platform.startswith("linux")):
        # 单实例：已经有一个在跑（可能正藏在托盘里）就把它叫出来，自己退出。更新后重启时旧进程马上就退，等它最多 15 秒。
        from majing import tray as tray_mod
        tray_key = tray_mod.instance_key(HERE)
        if not tray_mod.acquire(tray_key, wait=15 if after_update else 0):
            # 已经有一个实例：能叫出来（它在托盘里或已经开着）就叫出来，自己退出。
            # 叫不出来说明那个实例正在退出（托盘窗口已销毁、互斥量还没放）——等它放开再自己启动，别一声不响地退出（用户会看到“点不开”）
            deadline = time.time() + 20
            while True:
                if tray_mod.signal_existing(tray_key):
                    unmark_launching()
                    return
                if tray_mod.acquire(tray_key, wait=0.3):
                    break
                if time.time() > deadline:
                    unmark_launching()
                    return
    if mode == "app" and not after_update and apply_staged_exe(args):
        unmark_launching()
        tray_mod.release()
        return
    if mode == "app":
        updater.after_start(args)
    log.setup()
    if path_fixed:
        logging.getLogger("majing").warning("启动时 PATH 不完整，已按系统设置补全")
    if mode == "app" and sys.platform == "win32" and installer.is_installed_run():
        def _cli_cleanup():                                  # 静默清理旧版留下的 coderland 命令行文件与 PATH
            from majing.cli import setup as cli_setup
            cli_setup.cleanup_legacy()
            from majing.core import sshconf
            sshconf.setup_link()                                 # 外面的 ssh、VS Code 连共享设备也先走局域网
            installer.ensure_uninstaller()                       # 早先装的没有卸载程序，补上
        threading.Thread(target=_cli_cleanup, daemon=True).start()
    api = Api()
    api.mode = mode
    api._web_index = web_index
    log.wrap_api(api)
    if mode == "app":
        w, h = settings.get("win_size", [1180, 780])
        start_hidden = sys.platform == "win32" or autostart_bg
        window = webview.create_window(APP_NAME, web_index(), js_api=api, width=int(w), height=int(h), min_size=(840, 600),
                                       background_color="#2E303D" if _dark_theme() else "#F5F5F5", text_select=True, hidden=start_hidden)
    else:       # 安装 / 卸载面板：小窗口，不能缩放
        window = webview.create_window("安装 " + APP_NAME if mode == "installer" else "卸载 " + APP_NAME, web_index(), js_api=api, width=760, height=520,
                                       resizable=False, background_color="#FFFFFF", text_select=False)
    api._set_window(window)
    if mode == "app" and sys.platform.startswith("linux"):
        from majing.linuxframe import LinuxFrame
        api._linux_frame = LinuxFrame(window)
        window.events.before_show += api._linux_frame.install
    if mode == "app":
        api._cap_dark = _dark_theme()
        # 把深浅色带给页面：开屏动画不用再按系统深浅色猜（设置是深色而系统是浅色时，开屏会先亮一下再变暗）
        try:
            _orig_resolve = window._resolve_url
            _tq = "t=dark" if _dark_theme() else "t=light"

            def _resolve_with_theme(url, _o=_orig_resolve):
                r = _o(url)
                return r + ("&" if "?" in r else "?") + _tq if isinstance(r, str) and r.startswith("http") else r
            window._resolve_url = _resolve_with_theme
        except Exception:                                    # noqa: BLE001
            pass

    def on_drop(e):
        files = [f.get("pywebviewFullPath") for f in (e.get("dataTransfer", {}).get("files") or []) if f.get("pywebviewFullPath")]
        if files and not api.drag_active():          # 自己拖出去的输出文件又落回窗口：不当成新输入
            api._emit("drop:files", files)

    shown = {"v": False}

    def reveal():
        """Windows：窗口先藏着创建；窗体一建好就去掉系统标题栏再显示。macOS：直接显示并同步原生深浅色外观。"""
        if shown["v"]:
            return
        shown["v"] = True
        try:
            if sys.platform == "win32":
                if mode == "app":
                    api._cap_splash = 1.0                       # 开屏动画盖着页面时，原生顶栏几块先用开屏底色（界面撤掉动画后前端调 win_splash(False)）
                    threading.Timer(12.0, lambda: api.win_splash(False)).start()      # 兜底：前端没通知也别一直停在这个颜色
                    api.win_borderless(True)                     # 显示之前就去掉系统标题栏，不然会闪一下
                    api.set_titlebar("dark" if _dark_theme() else "light")   # 标题栏色/边框色也先设好：否则界面就绪前，顶部那几行是系统默认的白
                try:                                             # 网页控件的底色也设成和开屏动画一样，不闪白
                    from System import Action
                    from System.Drawing import Color
                    form = window.native
                    c = Color.FromArgb(0x2E, 0x30, 0x3D) if _dark_theme() else Color.FromArgb(0xF5, 0xF5, 0xF5)
                    form.Invoke(Action(lambda: setattr(form.webview, "DefaultBackgroundColor", c)))
                except Exception:                                # noqa: BLE001
                    pass
                window.show()
                if mode == "app":
                    api.win_cmd("max")                           # 默认最大化打开（保留还原尺寸）
            else:
                if mode == "app":
                    if sys.platform == "darwin":
                        api.win_borderless(True)
                        t = settings.get("theme", "light")
                        api.set_titlebar("system" if t == "system" else ("dark" if _dark_theme() else "light"))
                    else:
                        api.set_titlebar("dark" if _dark_theme() else "light")
                window.show()
                if mode == "app":
                    try:
                        window.maximize()
                    except Exception:                            # noqa: BLE001
                        pass
        except Exception:                                    # noqa: BLE001
            try:
                window.show()
            except Exception:                                # noqa: BLE001
                return
        if show_after_update:
            api.win_front()
        if mode == "app" and sys.platform == "win32" and installer.is_installed_run():
            threading.Thread(target=confirm_firewall, daemon=True).start()

    def confirm_firewall():
        """防火墙还没放行过：窗口一出来就弹系统的管理员确认，点了“否”就退出。开机自启收在托盘里时，等打开窗口才弹。"""
        from majing import firewall
        if firewall.ask(os.path.abspath(sys.executable)) == "refused":
            really_quit()

    def reveal_when_ready():
        if autostart_bg or sys.platform != "win32":          # 开机自启静默；macOS 窗口创建即可见无需轮询 WinForms 句柄
            return
        t0 = time.time()
        while time.time() - t0 < 15:
            try:
                f = window.native
                if f is not None and f.IsHandleCreated and f.webview is not None:
                    break
            except Exception:                                # noqa: BLE001
                pass
            time.sleep(0.02)
        reveal()

    def on_loaded():
        mark_verified()
        if mode == "app" and not autostart_bg:
            reveal()                                         # 兜底：窗体早就绪了这里什么也不做
        if sys.platform == "win32":
            window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        else:
            try:
                window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
            except Exception:                                # noqa: BLE001
                pass
        # 不要再登记 dragover：pywebview 每次 dragover 都把整个事件发给 Python，拖放时会卡死页面主线程；放行拖放改在前端 App.tsx 里做。
        api._start_background()
        if mode == "app":
            api.allow_clipboard_read()                       # VS Code 右键菜单读剪贴板：直接放行，不弹权限框
        files = [a for a in args if not a.startswith("--") and os.path.exists(a)]
        if files:
            api._emit("drop:files", files)

    # ---- 托盘：关闭窗口只是缩到托盘继续跑，托盘右键“退出”才真退出
    state = {"quit": False}
    tray_icon = None

    def show_window():
        reveal()
        try:
            window.show()
        except Exception:                                    # noqa: BLE001
            pass
        api.win_front()

    api._reveal_cb = reveal

    def really_quit():
        # 不再弹“有任务在跑，退出会中断”的确认：直接退出
        state["quit"] = True
        tray_mod.release()                                   # 先放开单实例锁和托盘：收尾要几秒，这期间重新点开也要能起来
        try:
            window.destroy()
        except Exception:                                    # noqa: BLE001
            os._exit(0)

    def on_closing():
        if state["quit"]:
            return True
        if tray_icon is None or not tray_icon._added:        # 托盘没起来就别藏了（藏了就叫不回来），直接退出
            return True
        try:
            window.hide()
        except Exception:                                    # noqa: BLE001
            return True
        return False

    def on_closed():
        if tray_key:
            tray_mod.release()
        api._shutdown()

    if mode == "app":
        if tray_key:
            if sys.platform == "darwin":
                tray_icon = tray_mod.MacTray(tray_key, APP_NAME, os.path.join(HERE, "res", "app-256.png"), show_window, really_quit)
            elif sys.platform.startswith("linux"):
                tray_icon = tray_mod.LinuxTray(tray_key, APP_NAME, os.path.join(HERE, "res", "app-256.png"), show_window, really_quit)
            else:
                tray_icon = tray_mod.Tray(tray_key, APP_NAME, os.path.join(HERE, "res", "app.ico"), show_window, really_quit)
            tray_icon.start()
            if (sys.platform == "darwin" or sys.platform.startswith("linux")) and not tray_icon._added and autostart_bg:
                window.events.loaded += show_window
        threading.Thread(target=reveal_when_ready, daemon=True).start()
        window.events.loaded += on_loaded      # 去标题栏由前端按“新布局”开关决定（调 api.win_borderless）
        window.events.closing += on_closing
        window.events.closed += on_closed
    skip_local_name_lookup()
    gui_backend = "edgechromium" if sys.platform == "win32" else ("gtk" if sys.platform.startswith("linux") else None)
    webview.start(gui=gui_backend, debug=bool(os.environ.get("MAJING_DEBUG")))
    if mode == "app":
        # 窗口已关、清理已做完：立刻结束进程。不然后台线程（SSH 连接等）会拖住进程十来秒，期间托盘窗口还在，再点开会叫不回来
        if tray_key:
            tray_mod.release()
        os._exit(0)


if __name__ == "__main__":
    main()
