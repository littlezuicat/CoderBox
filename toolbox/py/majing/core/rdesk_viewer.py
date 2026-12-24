"""主控画面用原版 RustDesk 客户端的窗口（Windows）。

一台主机一个窗口。原版客户端所有窗口共用一个进程，没法靠进程判断哪台断开了，
所以按窗口跟踪：只认内置那份 rustdesk.exe 的窗口，用标题里的主机名对上号。
ViewerSession 的 poll / terminate / wait / kill 和 Popen 一样，rdesk 里可以当进程用。
"""
import base64
import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time

log = logging.getLogger("majing.rdesk")
BRAND = "码境远控"
APP_ID = "Zuicat.MajingToolbox.Remote"      # 任务栏按这个分组：不和 RustDesk 混在一起，也不和工具箱主窗口叠成一个
START_GRACE = 30.0      # 这么久还没见到窗口就算没打开
_LOCK = threading.Lock()
_CLAIMED = {}           # hwnd -> 会话，免得两台主机认到同一个窗口
_SCAN = {"ts": 0.0, "exe": "", "val": []}


def enabled():
    """Windows 用原版窗口；MAJING_RDESK_VIEWER=embed 退回内嵌。macOS 和 Linux 还用内嵌的。"""
    return sys.platform == "win32" and os.environ.get("MAJING_RDESK_VIEWER") != "embed"


def set_toml(txt, section, key, value):
    """改一项设置，别的行原样留着。section 为空是最上面那段；value 要是写好的 TOML 值，None 是删掉。"""
    lines = txt.splitlines()
    beg, end = 0, len(lines)
    if section:
        beg = next((i + 1 for i, l in enumerate(lines) if l.strip() == "[%s]" % section), -1)
        if beg < 0:
            if value is None:
                return txt
            return (txt.rstrip() + "\n\n" if txt.strip() else "") + "[%s]\n%s = %s\n" % (section, key, value)
    end = next((i for i in range(beg, len(lines)) if re.match(r"\s*\[+[\w.\-]+\]+\s*$", lines[i])), len(lines))
    pat = re.compile(r"\s*['\"]?%s['\"]?\s*=" % re.escape(key))
    for i in range(beg, end):
        if pat.match(lines[i]):
            j = i + 1
            if lines[i].split("=", 1)[1].strip() == "[":          # 跨行的数组整段换
                while j < end and lines[j - 1].strip() != "]":
                    j += 1
            lines[i:j] = [] if value is None else ["%s = %s" % (key, value)]
            return "\n".join(lines) + "\n"
    if value is not None:
        lines.insert(beg, "%s = %s" % (key, value))
    return "\n".join(lines) + "\n"


def _edit(path, items):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            old = f.read()
    except OSError:
        old = ""
    txt = old
    for section, key, value in items:
        txt = set_toml(txt, section, key, value)
    if txt != old:
        tmp = path + ".mjtmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt)
        os.replace(tmp, path)


def _q(s):
    return "'%s'" % re.sub(r"['\r\n\t]", "", str(s))


def peer_files(target):
    """客户端给这个目标用的设置文件名：带特殊字符的整个用 base64 编；中转的 <ID>/r，画质按 <ID> 读，标题按整个读，两份都要写。"""
    t = str(target)
    out = [t.split("/")[0]] + ([t] if "/" in t else [])
    return [("base64_" + base64.b64encode(x.encode()).decode() if re.search(r'[<>:/\\|?*]', x) else x) + ".toml" for x in out]


def write_prefs(cfg_dir, target, label, lan, view="original"):
    """打开前写好设置：不问要不要关、不提示新版本、每台一个窗口、标题显示主机名。view 见 pick_view。"""
    _edit(os.path.join(cfg_dir, "RustDesk_local.toml"), [
        ("options", "enable-confirm-closing-tabs", "'N'"),
        ("options", "enable-open-new-connections-in-tabs", "'N'"),
        ("options", "enable-check-update", "'N'"),
        ("options", "lang", "'zh-cn'"),
    ])
    peers = os.path.join(cfg_dir, "peers")
    os.makedirs(peers, exist_ok=True)
    for name in peer_files(target):
        _write_peer(os.path.join(peers, name), label, lan, view)


def _write_peer(path, label, lan, view):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            seen = re.search(r"^platform = ['\"]\w", f.read(), re.M)
    except OSError:
        seen = None
    _edit(path, [
        ("", "view_style", _q(view)),
        # 内网要清楚、要 60 帧：帧率只有“自定义”画质才会带过去；公网交给它自己按网速调
        ("", "image_quality", "'custom'" if lan else "'balanced'"),
        ("", "custom_image_quality", "[150]" if lan else "[50]"),
        ("options", "custom-fps", "'60'" if lan else "'30'"),
        ("options", "collapse_toolbar", "'Y'"),
        ("options", "alias", _q(label)),
        # 内网桥的地址轮着用，里面可能是上一台主机的机器名，会显示到标题上
        ("info", "username", "''"), ("info", "hostname", "''"),
        # 没有系统名的记录会被客户端一启动就删掉（hbb_common config.rs），上面这些全白写；连上后它会改成真的
    ] + ([] if seen else [("info", "platform", "'Linux'")]))


def _size(v):
    try:
        w, h = int(v[0]), int(v[1])
        return (w, h) if w > 0 and h > 0 else None
    except (TypeError, ValueError, IndexError, KeyError):
        return None


def pick_view(remote, room):
    """对方画面放得下就一比一显示，一点不糊；放不下才缩小到窗口里。不知道对方多大时先按一比一。"""
    r, m = _size(remote), _size(room)
    return "adaptive" if r and m and (r[0] > m[0] or r[1] > m[1]) else "original"


def room():
    """主屏最大化窗口里能放画面的地方，按真实像素算（去掉任务栏和客户端 28 高的标签栏）。"""
    try:
        from ctypes import wintypes as W
        u = ctypes.WinDLL("user32")
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        try:
            r = W.RECT()
            u.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)                       # SPI_GETWORKAREA
            bar = int(28 * u.GetDpiForSystem() / 96 + 0.5)
        finally:
            if old:
                u.SetThreadDpiAwarenessContext(old)
        return r.right - r.left, r.bottom - r.top - bar
    except (OSError, AttributeError) as e:
        log.info("读本机屏幕大小失败：%s", e)
        return None


def _sizes_path(home):
    return os.path.join(home, "screens.json")


def known_size(home, key):
    """上次连这台时它的分辨率。"""
    try:
        with open(_sizes_path(home), encoding="utf-8") as f:
            return _size(json.load(f).get(key))
    except (OSError, ValueError, AttributeError):
        return None


def _learn_size(home, key, size):
    with _LOCK:
        try:
            with open(_sizes_path(home), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        if d.get(key) == list(size):
            return
        d[key] = list(size)
        tmp = _sizes_path(home) + ".mjtmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, _sizes_path(home))


def size_in_log(txt, target):
    """客户端日志里这个目标最近一次连上时报的分辨率。日志不写是哪台的，只能认它自己那次开始之后、别台开始之前的。"""
    i = txt.rfind("Session %s start" % target)
    if i < 0:
        return None
    part = re.split(r"Session \S+ start", txt[i + 8 + len(str(target)):], maxsplit=1)[0]
    m = re.search(r"handle_peer_info.*?displays: \[DisplayInfo \{ x: -?\d+, y: -?\d+, width: (\d+), height: (\d+)", part)
    return _size(m.groups()) if m else None


def put_logo(exe, png):
    """客户端标签栏左上角的图标：有 icon.png 就用它，没有才用自带的 icon.svg，所以放一张进去就行。"""
    dst = os.path.join(os.path.dirname(exe), "data", "flutter_assets", "assets", "icon.png")
    try:
        if os.path.isdir(os.path.dirname(dst)) and not (os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(png)):
            shutil.copyfile(png, dst)
    except OSError as e:
        log.info("换远控窗口里的图标失败：%s", e)


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


class _PKEY(ctypes.Structure):
    _fields_ = [("fmt", _GUID), ("pid", ctypes.c_uint32)]


class _PVAR(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_uint16), ("r", ctypes.c_uint16 * 3), ("p", ctypes.c_wchar_p), ("x", ctypes.c_void_p)]


def _set_app_id(hwnd, ico):
    """任务栏上单独一个码境的图标。编号要最后写，任务栏看到它才去读前面几项。"""
    sh, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
    iid = _GUID(0x886D8EEB, 0x8CF2, 0x4446, (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
    fmt = _GUID(0x9F4C2855, 0x9F79, 0x4B39, (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3))
    init = ole.CoInitializeEx(None, 0)
    st = ctypes.c_void_p()
    try:
        sh.SHGetPropertyStoreForWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        hr = sh.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid), ctypes.byref(st))
        if hr or not st:
            raise OSError("SHGetPropertyStoreForWindow 0x%08x" % (hr & 0xFFFFFFFF))
        vt = ctypes.cast(ctypes.cast(st, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        put = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(vt[6])
        try:
            for pid, val in ((2, '"%s"' % sys.executable), (4, BRAND), (3, ico + ",0"), (5, APP_ID)):     # 命令、名字、图标、编号
                k, v = _PKEY(fmt, pid), _PVAR(31, (ctypes.c_uint16 * 3)(), val, None)                     # VT_LPWSTR
                hr = put(st, ctypes.byref(k), ctypes.byref(v))
                if hr:
                    raise OSError("SetValue(%d) 0x%08x" % (pid, hr & 0xFFFFFFFF))
        finally:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(st)
    finally:
        if init >= 0:
            ole.CoUninitialize()


_ICONS = {}             # 大小 -> 图标句柄，一直留着：窗口还在用


def _brand_window(hwnd, ico):
    from ctypes import wintypes as W
    u = ctypes.WinDLL("user32")
    u.LoadImageW.restype = W.HANDLE
    u.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
    u.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, ctypes.c_size_t, ctypes.c_void_p, W.UINT, W.UINT, ctypes.c_void_p]
    for kind, px in ((1, 48), (0, 24)):                      # 大图标给任务栏和 Alt+Tab，小图标给标题栏
        if px not in _ICONS:
            _ICONS[px] = u.LoadImageW(None, ico, 1, px, px, 0x10)
        if _ICONS[px]:
            u.SendMessageTimeoutW(hwnd, 0x80, kind, _ICONS[px], 2, 500, None)                             # WM_SETICON
    _set_app_id(hwnd, ico)


def dress(sess, home, key, target, ico, stop=20.0):
    """窗口一建好（还没显示）就换上码境的图标，免得任务栏先闪一下 RustDesk；再把标题里的 RustDesk 换掉，记下对方分辨率。"""
    log_path = os.path.join(home, "AppData", "Roaming", "RustDesk", "log", "flutter_ffi", "rustdesk_rCURRENT.log")

    def run():
        done, learned, named, end = set(), False, 0.0, time.time() + stop
        while time.time() < end and sess.code is None:
            for hwnd in _scan(sess.exe, fresh=True, hidden=True):
                if hwnd[0] not in done:
                    done.add(hwnd[0])
                    try:
                        _brand_window(hwnd[0], ico)
                    except OSError as e:
                        log.info("换远控窗口的图标失败：%s", e)
            if sess.poll() is None and sess.hwnd:
                named = named or time.time()
                sess.rename()
                if not learned:
                    try:
                        with open(log_path, encoding="utf-8", errors="replace") as f:
                            size = size_in_log(f.read(), target)
                        if size:
                            learned = True
                            _learn_size(home, key, size)
                    except OSError:
                        pass
                if learned and time.time() - named > 5:      # 刚连上那几秒客户端还会改几次标题
                    return
            time.sleep(0.05 if not sess.hwnd else 0.3)
    t = threading.Thread(target=run, daemon=True, name="rdesk-dress")
    t.start()
    return t


def _scan(exe, fresh=False, hidden=False):
    """内置 rustdesk.exe 当前看得见的远控窗口：[(hwnd, pid, 标题)]。hidden 连藏着的也要（不进缓存）。"""
    now = time.time()
    if not fresh and _SCAN["exe"] == exe and now - _SCAN["ts"] < 0.4:
        return _SCAN["val"]
    from ctypes import wintypes as W
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = W.HANDLE
    k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
    k.CloseHandle.argtypes = [W.HANDLE]
    CB = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    u.EnumWindows.argtypes = [CB, W.LPARAM]
    want, ours, out = os.path.normcase(os.path.abspath(exe)), {}, []

    def mine(pid):
        if pid not in ours:
            ours[pid] = False
            h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                buf, n = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
                if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                    ours[pid] = os.path.normcase(buf.value) == want
                k.CloseHandle(h)
        return ours[pid]

    def each(hwnd, _):
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(W.HWND(hwnd), cls, 64)
        if cls.value == "RustdeskMultiWindow" and (hidden or u.IsWindowVisible(W.HWND(hwnd))):
            pid = W.DWORD()
            u.GetWindowThreadProcessId(W.HWND(hwnd), ctypes.byref(pid))
            if mine(pid.value):
                t = ctypes.create_unicode_buffer(300)
                u.GetWindowTextW(W.HWND(hwnd), t, 300)
                out.append((int(hwnd), pid.value, t.value))
        return True

    u.EnumWindows(CB(each), 0)
    if not hidden:
        _SCAN.update(ts=now, exe=exe, val=out)
    return out


def _title_is(title, names):
    return any(n and re.match(re.escape(n) + r"(?![\w.\-])", title) for n in names)


class ViewerSession:
    def __init__(self, exe, target, label):
        self.exe, self.names = exe, (label, target)
        self.t0, self.hwnd, self.code, self.gone = time.time(), 0, None, False
        self.by_peer = False                                 # 对方点的断开

    def poll(self):
        """还开着返回 None；关了或一直没打开返回 0 / 1。"""
        if self.code is not None:
            return self.code
        wins = _scan(self.exe)
        with _LOCK:
            if self.hwnd and any(w[0] == self.hwnd for w in wins):
                return None
            if self.hwnd:                                    # 关了。原版会把关掉的窗口藏起来留着下次用
                _CLAIMED.pop(self.hwnd, None)
                self.code = 0
                return 0
            for h, _pid, title in wins:
                if h not in _CLAIMED and _title_is(title, self.names):
                    self.hwnd = h
                    _CLAIMED[h] = self
                    return None
        if time.time() - self.t0 > START_GRACE:
            self.code = 1
        return self.code

    def wait(self, timeout=None):
        end = None if timeout is None else time.time() + timeout
        while self.poll() is None:
            if end is not None and time.time() > end:
                raise subprocess.TimeoutExpired(self.exe, timeout)
            time.sleep(0.2)
        return self.code

    def show(self):
        """把窗口拿到最前面（最小化了就还原）。"""
        if self.poll() is not None or not self.hwnd:
            return False
        from ctypes import wintypes as W
        u, h = ctypes.WinDLL("user32"), W.HWND(self.hwnd)
        if u.IsIconic(h):
            u.ShowWindow(h, 9)                               # SW_RESTORE
        u.SetForegroundWindow(h)
        return True

    def rename(self):
        """“worker - Remote Desktop - RustDesk” 改成 “worker - 码境远控”。"""
        from ctypes import wintypes as W
        t = next((w[2] for w in _scan(self.exe) if w[0] == self.hwnd), "")
        if t.endswith("RustDesk"):
            u = ctypes.WinDLL("user32")
            u.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, ctypes.c_size_t, ctypes.c_wchar_p, W.UINT, W.UINT, ctypes.c_void_p]
            u.SendMessageTimeoutW(self.hwnd, 0x0C, 0, "%s - %s" % (self.names[0], BRAND), 2, 500, None)   # WM_SETTEXT

    def terminate(self):
        """按正常关窗口的方式断开，对方的分辨率之类才会还原。"""
        if self.poll() is None and self.hwnd:
            from ctypes import wintypes as W
            ctypes.WinDLL("user32").PostMessageW(W.HWND(self.hwnd), 0x10, 0, 0)        # WM_CLOSE
        elif self.code is None and not self.gone:            # 窗口还没出来就取消了：等它一出来就关
            self.gone = True

            def late():
                while self.poll() is None:
                    if self.hwnd:
                        return self.terminate()
                    time.sleep(0.2)
            threading.Thread(target=late, daemon=True).start()

    kill = terminate
