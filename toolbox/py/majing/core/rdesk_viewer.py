"""主控画面用原版 RustDesk 客户端的窗口（Windows）。

所有主机合在一个窗口里，一台一个标签。窗口还在不等于那台还连着，也没有接口能问“哪个标签关了”，所以：
打开看标题（切到谁，标题就是谁的名字，只认内置那份 rustdesk.exe 的窗口）；
关掉看连接（走桥的由 RevBridge 说一声 leave，用设备 ID 直接连的看客户端日志）；窗口没了就是全关了。
ViewerSession 的 poll / terminate / wait / kill 和 Popen 一样，rdesk 里可以当进程用。
"""
import base64
import ctypes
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
_OPEN = []              # 还开着的会话
LEFT = 2.5              # 客户端主动挂断后这么久没连回来，就是标签被关了（手动点“重连”会马上连回来）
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


def write_prefs(cfg_dir, target, label, lan):
    """打开前写好设置：不问要不要关、不提示新版本、合在一个窗口里、标题显示主机名。"""
    _edit(os.path.join(cfg_dir, "RustDesk_local.toml"), [
        ("options", "enable-confirm-closing-tabs", "'N'"),
        ("options", "enable-open-new-connections-in-tabs", "'Y'"),
        ("options", "enable-check-update", "'N'"),
        ("options", "lang", "'zh-cn'"),
    ])
    peers = os.path.join(cfg_dir, "peers")
    os.makedirs(peers, exist_ok=True)
    for name in peer_files(target):
        _write_peer(os.path.join(peers, name), label, lan)


def _write_peer(path, label, lan):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            seen = re.search(r"^platform = ['\"]\w", f.read(), re.M)
    except OSError:
        seen = None
    _edit(path, [
        ("", "view_style", "'adaptive'"),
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


def put_logo(exe, png):
    """客户端标签栏左上角的图标：有 icon.png 就用它，没有才用自带的 icon.svg，所以放一张进去就行。"""
    dst = os.path.join(os.path.dirname(exe), "data", "flutter_assets", "assets", "icon.png")
    try:
        if os.path.isdir(os.path.dirname(dst)) and not (os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(png)):
            shutil.copyfile(png, dst)
    except OSError as e:
        log.info("换远控窗口里的图标失败：%s", e)


_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="%s" d="%s"/></svg>'
_LAN = _SVG % ("#22A55A", "M13 22h8v-7h-3v-4h-5V9h3V2H8v7h3v2H6v4H3v7h8v-7H8v-2h8v2h-3z")
_WAN = _SVG % ("#F07C00", "M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-1 17.93c-3.95-.49-7-3.85-7-7.93 0-.62.08-1.21.21-1.79"
               "L9 15v1c0 1.1.9 2 2 2v1.93zm6.9-2.54c-.26-.81-1-1.39-1.9-1.39h-1v-3c0-.55-.45-1-1-1H8v-2h2c.55 0 1-.45 1-1V7h2c1.1 0 2-.9 2-2v-.41"
               "c2.93 1.19 5 4.06 5 7.41 0 2.08-.8 3.97-2.1 5.39z")
# 客户端按“加没加密 + 直连还是中转”挑图标。按 IP 连（不加密）的只有内网，按设备 ID 连（加密）的走公网打洞或中转，正好对得上
MARKS = {"insecure": _LAN, "secure": _WAN, "secure_relay": _WAN, "insecure_relay": _WAN}


def put_marks(exe):
    """标签上的盾牌换成走的哪条路：绿色网络是内网，橙色地球是公网。不用盾牌的样子：内网那条没加密，绿盾牌会让人以为加密了。"""
    d = os.path.join(os.path.dirname(exe), "data", "flutter_assets", "assets")
    if not os.path.isdir(d):
        return
    for name, svg in MARKS.items():
        p = os.path.join(d, name + ".svg")
        try:
            with open(p, encoding="utf-8") as f:
                if f.read() == svg:
                    continue
        except OSError:
            pass
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(svg)
        except OSError as e:
            log.info("换标签上的图标失败：%s", e)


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


def dress(sess, ico):
    """窗口一建好（还没显示）就换上码境的图标，免得任务栏先闪一下 RustDesk；开着期间一直把标题里的 RustDesk 换掉。"""

    def run():
        done, t0 = set(), time.time()
        while sess.poll() is None:
            for hwnd in _scan(sess.exe, fresh=True, hidden=True):
                if hwnd[0] not in done:
                    done.add(hwnd[0])
                    try:
                        _brand_window(hwnd[0], ico)
                    except OSError as e:
                        log.info("换远控窗口的图标失败：%s", e)
            if sess.hwnd:
                sess.rename()
            time.sleep(0.05 if not sess.hwnd else 0.3 if time.time() - t0 < 10 else 0.8)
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


def _log_time(line):
    try:
        return time.mktime(time.strptime(line[1:20], "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return 0.0


def left_in_log(txt, rid, since, now=None):
    """用设备 ID 连的那台是不是被人关了标签。断线时客户端多半先记一行报错再退出；超时那种不记，但一两秒后会自己重连。"""
    lines = txt.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].endswith("Exit io_loop of id=%s" % rid):
            t = _log_time(lines[i])
            if t < int(since) or (now or time.time()) - t < 4:
                return False
            if any(re.search(r"Connection closed|Reset by the peer|stopped answering|CloseReason|Restart remote", x) for x in lines[max(0, i - 6):i]):
                return False
            again = (x for x in lines[i + 1:] if re.search(r"rendezvous server: |Connection closed|server_monitor_ready", x))
            return not any(_log_time(x) <= t + 4 for x in again)
    return False


class ViewerSession:
    def __init__(self, exe, target, label, select=None):
        self.exe, self.names, self.target = exe, (label, target), str(target)
        self.t0, self.hwnd, self.code, self.gone = time.time(), 0, None, False
        self.by_peer = False                                 # 对方点的断开
        self.kicked = 0.0                                    # 只断这一台、窗口留给别的主机：桥据此不再让它连回来
        self.on_kick = None
        self.select = select                                 # 切到这台的标签
        self.shared = False                                  # 窗口里有过别的主机
        self.linked = False                                  # 走桥：开关都由桥告诉我们
        self._left = self._log_ts = 0.0
        with _LOCK:
            _OPEN[:] = [s for s in _OPEN if s.code is None] + [self]

    def link(self):
        """客户端连上桥了。"""
        self.linked, self._left = True, 0.0

    def leave(self):
        """客户端自己挂断了：关标签和手动重连都会这样，等一下看它回不回来。"""
        self._left = time.time()

    def poll(self):
        """还开着返回 None；关了或一直没打开返回 0 / 1。"""
        if self.code is not None:
            return self.code
        wins = _scan(self.exe)
        mine = next((w[0] for w in wins if _title_is(w[2], self.names)), 0)
        if self.hwnd and (not wins or (self._left and time.time() - self._left > LEFT) or self._closed_by_log()):
            self.code = 0                                    # 窗口没了（原版会把关掉的窗口藏起来留着下次用），或者只是这个标签关了
        elif not any(w[0] == self.hwnd for w in wins):       # 还没认到，或者标签被拖出去成了单独的窗口
            self.hwnd = mine or (wins[0][0] if wins and (self.linked or self.hwnd) else 0)
        if self.code is None and not self.hwnd and time.time() - self.t0 > START_GRACE:
            self.code = 1
        return self.code

    def _closed_by_log(self):
        self.shared = self.shared or bool(self.others())
        if self.linked or not self.shared or time.time() - self._log_ts < 2:
            return False                                     # 一直只有它一台时，窗口关了就知道，不用翻日志
        self._log_ts = time.time()
        d = os.path.join(os.path.dirname(self.exe), "..", "..", "Roaming", "RustDesk", "log", "flutter_ffi")
        txt = ""
        try:                                                 # 每开一台客户端都会给日志换个名字，正在写的不一定是 rCURRENT
            for p in sorted((e.path for e in os.scandir(d) if e.stat().st_mtime >= self.t0), key=os.path.getmtime)[-4:]:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    txt += fh.read() + "\n"
        except OSError:
            return False
        return left_in_log(txt, self.target.split("/")[0], self.t0)

    def others(self):
        """同一个窗口里还开着的别的主机。"""
        with _LOCK:
            rest = [s for s in _OPEN if s is not self and s.code is None and s.exe == self.exe and s.target != self.target]
        return [s for s in rest if s.hwnd]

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
        if self.select and self.others() and not any(w[0] == self.hwnd and _title_is(w[2], self.names) for w in _scan(self.exe, fresh=True)):
            self.select()
            self._set_title("%s - %s" % (self.names[0], BRAND))                  # 从外面切标签，客户端不改标题，会停在上一台的名字上
        from ctypes import wintypes as W
        u, h = ctypes.WinDLL("user32"), W.HWND(self.hwnd)
        if u.IsIconic(h):
            u.ShowWindow(h, 9)                               # SW_RESTORE
        u.SetForegroundWindow(h)
        return True

    def rename(self):
        """“worker - Remote Desktop - RustDesk” 改成 “worker - 码境远控”。每切一次标签客户端都会改回去。"""
        t = next((w[2] for w in _scan(self.exe, fresh=True) if w[0] == self.hwnd), "")
        new = re.sub(r" - [^-]+ - RustDesk$", " - " + BRAND, t)
        if new != t:
            self._set_title(new)

    def _set_title(self, text):
        from ctypes import wintypes as W
        u = ctypes.WinDLL("user32")
        u.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, ctypes.c_size_t, ctypes.c_wchar_p, W.UINT, W.UINT, ctypes.c_void_p]
        u.SendMessageTimeoutW(self.hwnd, 0x0C, 0, text, 2, 500, None)            # WM_SETTEXT

    def terminate(self):
        """按正常关窗口的方式断开，对方的分辨率之类才会还原。窗口里还有别的主机时只断这一台，标签留在那里显示“被对方手动关闭”。
        不走桥的那台没法单独断（原版没有关一个标签的接口），不能连累别的主机，只好留着，等人关。"""
        if self.poll() is None and self.others():
            if self.on_kick:
                self.kicked, self.code = time.time(), 0
                self.on_kick()
            else:
                log.info("窗口里还有别的主机，%s 的标签留着", self.names[0])
        elif self.poll() is None and self.hwnd:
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
