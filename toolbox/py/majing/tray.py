"""系统托盘图标 + 单实例（纯 ctypes，不加依赖）。
关闭窗口只是把窗口藏起来、缩到托盘；托盘里左键/“打开”把窗口叫回来，右键“退出”才真退出。
单实例：再次启动时发现已经有一个（可能正藏在托盘里），就把它叫出来，自己退出。"""
import ctypes
import hashlib
import os
import sys
import threading

if sys.platform == "win32":
    from ctypes import wintypes
else:
    wintypes = None

WM_USER = 0x0400
WM_TRAY = WM_USER + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_INFO = 0x1
WM_DESTROY, WM_NULL, WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0002, 0x0000, 0x0202, 0x0205, 0x007B
CMD_OPEN, CMD_QUIT = 1, 2
CLASS_NAME = "MajingToolboxTray"
ERROR_ALREADY_EXISTS = 183

_mutex = None                       # 互斥量句柄要一直拿着，进程结束才放
_lock_fd = None                     # macOS/Linux 单实例 flock 句柄
_tray = None


if sys.platform == "win32":
    class _GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT),
                    ("hIcon", wintypes.HICON), ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                    ("szInfo", wintypes.WCHAR * 256), ("uTimeout", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                    ("guidItem", _GUID), ("hBalloonIcon", wintypes.HICON)]

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]
else:
    WNDPROC = None
    WNDCLASSW = None


def _u():
    u = ctypes.windll.user32
    u.DefWindowProcW.restype = ctypes.c_ssize_t
    u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    u.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    u.RegisterWindowMessageW.restype = wintypes.UINT
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    u.FindWindowW.restype = wintypes.HWND
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    u.CreatePopupMenu.restype = wintypes.HMENU
    u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
    u.DestroyMenu.argtypes = [wintypes.HMENU]
    u.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    u.LoadImageW.restype = wintypes.HANDLE
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.LoadIconW.restype = wintypes.HICON
    u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    return u


# ------------------------------------------------------------------ 单实例
def instance_key(app_dir):
    """同一份安装/同一份源码 + 同一个数据目录算同一个实例（测试时把 APPDATA 指到临时目录就互不干扰；安装版和源码版也互不干扰）。"""
    raw = "%s|%s" % (os.path.abspath(os.environ.get("APPDATA", "")), os.path.abspath(sys.executable if getattr(sys, "frozen", False) else app_dir))
    return hashlib.sha1(raw.lower().encode("utf-8", "replace")).hexdigest()[:12]


def acquire(key, wait=0):
    """抢单实例互斥量。wait>0：已有实例时最多等这么多秒（更新后重启，旧进程马上退出）。抢到返回 True。"""
    global _mutex, _lock_fd
    if sys.platform != "win32":
        import fcntl
        import tempfile
        import time
        p = os.path.join(tempfile.gettempdir(), "majing-toolbox-%s.lock" % key)
        deadline = time.time() + wait
        while True:
            fd = os.open(p, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _lock_fd = fd
                return True
            except OSError:
                os.close(fd)
                if time.time() >= deadline:
                    return False
                time.sleep(0.2)
    import time
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    deadline = time.time() + wait
    while True:
        h = k.CreateMutexW(None, False, "Local\\MajingToolbox-" + key)
        err = ctypes.get_last_error()                                       # 紧跟在调用后面读，中间不能再调别的 Win32
        if h and err != ERROR_ALREADY_EXISTS:
            _mutex = h
            return True
        if h:
            k.CloseHandle(h)
        if time.time() >= deadline:
            return False
        time.sleep(0.2)


def release():
    """退出流程一开始就调用：放开单实例互斥量、摘掉托盘图标并销毁托盘窗口。
    之后哪怕这个进程还要花几秒收尾，重新点开的新实例也能直接起来，不会被“旧实例还在”挡住。"""
    global _mutex, _lock_fd
    if sys.platform != "win32":
        remove()
        if _lock_fd is not None:
            try:
                os.close(_lock_fd)
            except OSError:
                pass
            _lock_fd = None
        return
    remove()
    t = _tray
    if t is not None and t.hwnd:
        try:
            u = _u()
            u.PostMessageW(t.hwnd, 0x0010, 0, 0)                          # WM_CLOSE → DefWindowProc 销毁窗口 → WM_DESTROY → 托盘线程退出
        except Exception:                                                  # noqa: BLE001
            pass
    if _mutex:
        try:
            k = ctypes.WinDLL("kernel32")
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle(_mutex)
        except Exception:                                                  # noqa: BLE001
            pass
        _mutex = None


def _linux_sock_path(key):
    import tempfile
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return os.path.join(tempfile.gettempdir(), "majing-toolbox-%d-%s.sock" % (uid, key))


def signal_existing(key):
    """叫已经在跑的那个实例把窗口显示出来（它可能正藏在托盘里）。"""
    if sys.platform == "darwin":
        center = __import__("Foundation").NSDistributedNotificationCenter.defaultCenter()
        center.postNotificationName_object_userInfo_deliverImmediately_("cn.zuicat.coderbox.show." + key, None, None, True)
        return True
    if sys.platform.startswith("linux"):
        sock_path = _linux_sock_path(key)
        if not os.path.exists(sock_path):
            return False
        import socket
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(1.5)
            s.connect(sock_path)
            s.sendall(b"SHOW\n")
            return True
        except OSError:
            return False
        finally:
            try:
                s.close()
            except OSError:
                pass
    if sys.platform != "win32":
        return False
    u = _u()
    hwnd = u.FindWindowW(CLASS_NAME, "%s-%s" % (CLASS_NAME, key))
    if not hwnd:
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)      # ASFW_ANY：让已有的那个实例有权把窗口提到最前
    u.PostMessageW(hwnd, u.RegisterWindowMessageW("MajingToolbox.Show"), 0, 0)
    return True


def quit_existing(key):
    """叫已经在跑的那个实例自己退出（卸载用）。没在跑，或者版本太旧听不懂，返回 False / 不会有反应，由调用方兜底。"""
    if sys.platform != "win32":
        return False
    u = _u()
    hwnd = u.FindWindowW(CLASS_NAME, "%s-%s" % (CLASS_NAME, key))
    if not hwnd:
        return False
    u.PostMessageW(hwnd, u.RegisterWindowMessageW("MajingToolbox.Quit"), 0, 0)
    return True


# ------------------------------------------------------------------ 托盘
class Tray:
    def __init__(self, key, tip, icon_path, on_open, on_quit):
        self.key, self.tip, self.icon_path = key, tip, icon_path
        self.on_open, self.on_quit = on_open, on_quit
        self.hwnd = None
        self._nid = None
        self._proc = WNDPROC(self._wndproc) if (sys.platform == "win32" and WNDPROC) else None
        self._ready = threading.Event()
        self._added = False

    def start(self):
        if sys.platform != "win32":
            return
        global _tray
        _tray = self
        threading.Thread(target=self._run, daemon=True, name="tray").start()
        self._ready.wait(5)

    def _icon(self, u):
        h = None
        if self.icon_path and os.path.exists(self.icon_path):
            cx = ctypes.windll.user32.GetSystemMetrics(49)               # SM_CXSMICON：托盘图标的尺寸（随缩放）
            h = u.LoadImageW(None, self.icon_path, 1, cx, cx, 0x10)       # IMAGE_ICON | LR_LOADFROMFILE
        return h or u.LoadIconW(None, ctypes.c_void_p(32512))             # 没有就用系统默认图标

    def _data(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID = self.hwnd, 1
        return nid

    def _add(self):
        u = _u()
        nid = self._data()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._icon(u)
        nid.szTip = self.tip[:127]
        self._nid = nid
        self._added = bool(ctypes.windll.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def _run(self):
        u = _u()
        self._show_msg = u.RegisterWindowMessageW("MajingToolbox.Show")
        self._quit_msg = u.RegisterWindowMessageW("MajingToolbox.Quit")
        self._created_msg = u.RegisterWindowMessageW("TaskbarCreated")      # 资源管理器重启后图标会丢，收到这个消息要重新加
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.lpszClassName = CLASS_NAME
        u.RegisterClassW(ctypes.byref(wc))
        # 不用 HWND_MESSAGE 窗口：它收不到 TaskbarCreated 这种广播
        self.hwnd = u.CreateWindowExW(0, CLASS_NAME, "%s-%s" % (CLASS_NAME, self.key), 0, 0, 0, 0, 0, None, None, None, None)
        self._add()
        self._ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))

    def _wndproc(self, hwnd, msg, wp, lp):
        u = ctypes.windll.user32
        try:
            if msg == WM_TRAY:
                ev = lp & 0xFFFF
                if ev == WM_LBUTTONUP:
                    threading.Thread(target=self.on_open, daemon=True).start()
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._menu(hwnd)
                return 0
            if msg == getattr(self, "_show_msg", -1):                      # 第二次启动让我们把窗口叫出来
                threading.Thread(target=self.on_open, daemon=True).start()
                return 0
            if msg == getattr(self, "_quit_msg", -1):                      # 卸载程序让我们退出
                threading.Thread(target=self.on_quit, daemon=True).start()
                return 0
            if msg == getattr(self, "_created_msg", -1):
                self._add()
                return 0
            if msg == WM_DESTROY:
                u.PostQuitMessage(0)
                return 0
        except Exception:                                                  # noqa: BLE001  回调里别抛异常
            pass
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    def _menu(self, hwnd):
        u = _u()
        pt = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(pt))
        m = u.CreatePopupMenu()
        u.AppendMenuW(m, 0, CMD_OPEN, "打开码境工具箱")
        u.AppendMenuW(m, 0x800, 0, None)                                   # 分隔线
        u.AppendMenuW(m, 0, CMD_QUIT, "退出")
        u.SetMenuDefaultItem(m, CMD_OPEN, 0)
        u.SetForegroundWindow(hwnd)                                        # 不先置前台的话，点菜单外面菜单不会自己收起来
        cmd = u.TrackPopupMenu(m, 0x0100 | 0x0002 | 0x0020, pt.x, pt.y, 0, hwnd, None)   # RETURNCMD | RIGHTBUTTON | BOTTOMALIGN
        u.PostMessageW(hwnd, WM_NULL, 0, 0)
        u.DestroyMenu(m)
        if cmd == CMD_OPEN:
            threading.Thread(target=self.on_open, daemon=True).start()
        elif cmd == CMD_QUIT:
            threading.Thread(target=self.on_quit, daemon=True).start()     # 退出可能要弹确认框，别堵住托盘的消息循环

    def balloon(self, title, text):
        """托盘气泡提示。"""
        if not self._added or self._nid is None:
            return
        nid = self._data()
        nid.uFlags = NIF_INFO
        nid.szInfoTitle = title[:63]
        nid.szInfo = text[:255]
        nid.dwInfoFlags = NIIF_INFO
        ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def remove(self):
        """摘掉托盘图标（从任何线程调用都行；os._exit 之前也要调，不然图标会残留到鼠标扫过）。"""
        if self._added and self._nid is not None:
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            self._added = False


def remove():
    """没有启动托盘时调用也安全。"""
    if _tray is not None:
        try:
            _tray.remove()
        except Exception:                                                  # noqa: BLE001
            pass


class MacTray:
    def __init__(self, key, tip, icon_path, on_open, on_quit):
        self.name = "cn.zuicat.coderbox.show." + key
        self.tip, self.icon_path = tip, icon_path
        self.on_open, self.on_quit = on_open, on_quit
        self._added = False
        self.item = self.target = self.center = None

    def start(self):
        global _tray
        _tray = self
        import logging
        try:
            appkit = __import__("AppKit")
            foundation = __import__("Foundation")
            objc = __import__("objc")
            from webview.platforms.cocoa import BrowserView
            tray = self

            class CoderBoxAppDelegate(BrowserView.AppDelegate):
                @objc.typedSelector(objc._C_NSBOOL + b"@:@" + objc._C_NSBOOL)
                def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
                    tray.on_open()
                    return False

                def applicationShouldTerminate_(self, app):
                    # Cmd+Q 与菜单栏的“退出”都走同一套关闭流程。
                    tray.on_quit()
                    return foundation.NO

            class CoderBoxStatusTarget(foundation.NSObject):
                def showCoderBox_(self, sender):
                    tray.on_open()

                def quitCoderBox_(self, sender):
                    tray.on_quit()

            BrowserView.AppDelegate = CoderBoxAppDelegate
            self.target = CoderBoxStatusTarget.alloc().init()
            self.center = foundation.NSDistributedNotificationCenter.defaultCenter()
            self.center.addObserver_selector_name_object_(self.target, "showCoderBox:", self.name, None)

            self.item = appkit.NSStatusBar.systemStatusBar().statusItemWithLength_(appkit.NSVariableStatusItemLength)
            button = self.item.button()
            image = appkit.NSImage.alloc().initWithContentsOfFile_(self.icon_path)
            if image:
                image.setSize_((18, 18))
                button.setImage_(image)
            else:
                button.setTitle_("码境")
            button.setToolTip_(self.tip)
            menu = appkit.NSMenu.alloc().init()
            for title, action in (("打开工具箱", "showCoderBox:"), ("退出", "quitCoderBox:")):
                entry = appkit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
                entry.setTarget_(self.target)
                menu.addItem_(entry)
            self.item.setMenu_(menu)
            self._added = True
        except Exception:
            logging.getLogger("majing.tray").exception("初始化 macOS 菜单栏图标失败")
            self.remove()

    def remove(self):
        def remove_on_main():
            if self.item is not None:
                __import__("AppKit").NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
                self.item = None
            if self.center is not None:
                self.center.removeObserver_(self.target)
                self.center = None
            self._added = False

        if threading.current_thread() is threading.main_thread():
            remove_on_main()
        else:
            __import__("PyObjCTools.AppHelper", fromlist=["callAfter"]).callAfter(remove_on_main)


class LinuxTray:
    """Linux 托盘图标 + 单实例 Unix Socket 唤醒（优先 AyatanaAppIndicator3，回退 AppIndicator3；无托盘支持时不隐藏窗口）。"""

    def __init__(self, key, tip, icon_path, on_open, on_quit):
        self.key = key
        self.tip = tip
        self.icon_path = icon_path
        self.on_open = on_open
        self.on_quit = on_quit
        self._added = False
        self._sock_path = _linux_sock_path(key)
        self._sock = None
        self._stop = threading.Event()
        self._indicator = None
        self._menu = None

    def start(self):
        global _tray
        _tray = self
        self._start_ipc()
        self._start_indicator()

    def _start_ipc(self):
        import socket
        try:
            if os.path.exists(self._sock_path):
                os.unlink(self._sock_path)
        except OSError:
            pass
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(self._sock_path)
            os.chmod(self._sock_path, 0o600)
            s.listen(4)
            s.settimeout(1.0)
            self._sock = s
        except OSError:
            return

        def _serve():
            while not self._stop.is_set():
                try:
                    conn, _ = s.accept()
                except OSError:
                    continue
                try:
                    conn.settimeout(1.0)
                    data = conn.recv(64)
                    if b"SHOW" in data:
                        threading.Thread(target=self.on_open, daemon=True).start()
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass

        threading.Thread(target=_serve, daemon=True, name="linux-tray-ipc").start()

    def _start_indicator(self):
        import logging
        try:
            gi = __import__("gi")
            gi.require_version("Gtk", "3.0")
            ind_mod = None
            for ns in ("AyatanaAppIndicator3", "AppIndicator3"):
                try:
                    gi.require_version(ns, "0.1")
                    ind_mod = getattr(__import__("gi.repository", fromlist=[ns]), ns)
                    break
                except (ValueError, ImportError):
                    continue
            if ind_mod is None:
                return
            repo = __import__("gi.repository", fromlist=["Gtk", "GLib"])
            Gtk, GLib = repo.Gtk, repo.GLib

            def _setup():
                try:
                    icon_val = self.icon_path if (self.icon_path and os.path.isfile(self.icon_path)) else "utilities-terminal"
                    ind = ind_mod.Indicator.new(
                        "cn.zuicat.coderbox",
                        icon_val,
                        ind_mod.IndicatorCategory.APPLICATION_STATUS,
                    )
                    if self.icon_path and os.path.isfile(self.icon_path):
                        ind.set_icon_full(self.icon_path, self.tip)
                    if hasattr(ind, "set_title"):
                        ind.set_title(self.tip)
                    menu = Gtk.Menu()
                    item_open = Gtk.MenuItem(label="打开码境工具箱")
                    item_open.connect("activate", lambda *_: threading.Thread(target=self.on_open, daemon=True).start())
                    menu.append(item_open)
                    menu.append(Gtk.SeparatorMenuItem())
                    item_quit = Gtk.MenuItem(label="退出")
                    item_quit.connect("activate", lambda *_: threading.Thread(target=self.on_quit, daemon=True).start())
                    menu.append(item_quit)
                    menu.show_all()
                    ind.set_menu(menu)
                    ind.set_status(ind_mod.IndicatorStatus.ACTIVE)
                    self._indicator = ind
                    self._menu = menu
                    self._added = True
                except Exception:                                  # noqa: BLE001
                    logging.getLogger("majing.tray").exception("初始化 Linux 托盘图标失败")
                return False

            GLib.idle_add(_setup)
        except Exception:                                          # noqa: BLE001
            logging.getLogger("majing.tray").debug("Linux 托盘环境不可用，关闭窗口将直接退出", exc_info=True)

    def remove(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            if os.path.exists(self._sock_path):
                os.unlink(self._sock_path)
        except OSError:
            pass
        ind = self._indicator
        self._indicator = None
        self._added = False
        if ind is not None:
            try:
                gi_repo = __import__("gi.repository", fromlist=["GLib"])
                GLib = gi_repo.GLib

                def _hide():
                    try:
                        # 0 = PASSIVE
                        ind.set_status(0)
                    except Exception:                              # noqa: BLE001
                        pass
                    return False

                GLib.idle_add(_hide)
            except Exception:                                      # noqa: BLE001
                pass
