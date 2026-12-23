"""主控画面用原版 RustDesk 客户端的窗口（Windows）。

一台主机一个窗口。原版客户端所有窗口共用一个进程，没法靠进程判断哪台断开了，
所以按窗口跟踪：只认内置那份 rustdesk.exe 的窗口，用标题里的主机名对上号。
ViewerSession 的 poll / terminate / wait / kill 和 Popen 一样，rdesk 里可以当进程用。
"""
import base64
import os
import re
import subprocess
import sys
import threading
import time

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


def write_prefs(cfg_dir, target, label, lan):
    """打开前写好设置：不问要不要关、不提示新版本、每台一个窗口、标题显示主机名。"""
    _edit(os.path.join(cfg_dir, "RustDesk_local.toml"), [
        ("options", "enable-confirm-closing-tabs", "'N'"),
        ("options", "enable-open-new-connections-in-tabs", "'N'"),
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


def _scan(exe, fresh=False):
    """内置 rustdesk.exe 当前看得见的远控窗口：[(hwnd, pid, 标题)]"""
    now = time.time()
    if not fresh and _SCAN["exe"] == exe and now - _SCAN["ts"] < 0.4:
        return _SCAN["val"]
    import ctypes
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
        if cls.value == "RustdeskMultiWindow" and u.IsWindowVisible(W.HWND(hwnd)):
            pid = W.DWORD()
            u.GetWindowThreadProcessId(W.HWND(hwnd), ctypes.byref(pid))
            if mine(pid.value):
                t = ctypes.create_unicode_buffer(300)
                u.GetWindowTextW(W.HWND(hwnd), t, 300)
                out.append((int(hwnd), pid.value, t.value))
        return True

    u.EnumWindows(CB(each), 0)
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
        import ctypes
        from ctypes import wintypes as W
        u, h = ctypes.WinDLL("user32"), W.HWND(self.hwnd)
        if u.IsIconic(h):
            u.ShowWindow(h, 9)                               # SW_RESTORE
        u.SetForegroundWindow(h)
        return True

    def terminate(self):
        """按正常关窗口的方式断开，对方的分辨率之类才会还原。"""
        if self.poll() is None and self.hwnd:
            import ctypes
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
