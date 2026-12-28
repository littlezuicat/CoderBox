# -*- coding: utf-8 -*-
"""远程桌面：打开、关闭、换密码后自动重开、剪贴板、键盘接管。"""
import json
import logging
import subprocess
import sys
import threading
import time

from majing.core import localhost, rdesk, sshhosts


class DesktopApi:
    def clip_poll(self, since=None):
        """远程桌面剪贴板同步：本机剪贴板变了（计数和 since 不同）才带回文本或图片。"""
        from majing.core import clip
        return clip.poll(since)

    def clip_set(self, text):
        """远程桌面剪贴板同步：把被控端复制的文本写进本机剪贴板。"""
        from majing.core import clip
        return clip.set_text(text)

    def clip_set_image(self, kind, data_b64, width=0, height=0):
        """远程桌面剪贴板同步：把被控端复制的图片（PNG/RGBA）写进本机剪贴板。"""
        from majing.core import clip
        return clip.set_image(kind, data_b64, width, height)

    def rdesk_kbd_grab(self, on):
        """Windows 远程桌面激活聚焦时挂接低级键盘钩子（WH_KEYBOARD_LL），仅拦截系统保留组合键（Win+E/R/D/Tab/X/I/方向键、Alt+Tab、Alt+Esc、Ctrl+Esc、PrintScreen 等）转发给远端桌面，避免误触发本机资源管理器/开始菜单；普通打字与中文输入法完全不经过钩子。"""
        want = bool(on)
        if sys.platform != "win32":
            return {"ok": True, "active": False}
        lock = getattr(self, "_kbd_lock", None)
        if lock is None:
            lock = self._kbd_lock = threading.Lock()
        with lock:
            cur_tid = getattr(self, "_kbd_tid", 0)
            if not want:
                self._kbd_enabled = False
                if cur_tid:
                    try:
                        import ctypes
                        ctypes.windll.user32.PostThreadMessageW(int(cur_tid), 0x0012, 0, 0)  # WM_QUIT
                    except Exception:                        # noqa: BLE001
                        pass
                    self._kbd_tid = 0
                return {"ok": True, "active": False}

            self._kbd_enabled = True
            if cur_tid:
                return {"ok": True, "active": True}

            import queue
            q = queue.SimpleQueue()
            self._kbd_q = q

            def _emit_loop():
                while True:
                    item = q.get()
                    if item is None:
                        break
                    try:
                        target_hwnd = item.pop("_hwnd", 0) if isinstance(item, dict) else 0
                        target_win = self._find_rdesk_win_by_hwnd(target_hwnd) if target_hwnd else None
                        if target_win is not None:
                            target_win.evaluate_js("window.__emit && window.__emit(%s, %s)" % (json.dumps("rdesk:llkey"), json.dumps(item)))
                        else:
                            self._emit("rdesk:llkey", item)
                    except Exception:                        # noqa: BLE001
                        pass

            threading.Thread(target=_emit_loop, daemon=True, name="rdesk-llkey-emit").start()

            def _hook_loop():
                import ctypes
                from ctypes import wintypes
                u = ctypes.windll.user32
                k32 = ctypes.windll.kernel32
                WH_KEYBOARD_LL = 13
                WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
                LLKHF_INJECTED = 0x10

                class KBDLLHOOKSTRUCT(ctypes.Structure):
                    _fields_ = [
                        ("vkCode", wintypes.DWORD),
                        ("scanCode", wintypes.DWORD),
                        ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t),
                    ]

                HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
                u.SetWindowsHookExW.restype = wintypes.HANDLE
                u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
                u.CallNextHookEx.restype = ctypes.c_ssize_t
                u.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
                u.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
                u.GetForegroundWindow.restype = wintypes.HWND
                u.GetAsyncKeyState.argtypes = [ctypes.c_int]
                u.GetAsyncKeyState.restype = ctypes.c_short
                u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
                k32.GetCurrentThreadId.restype = wintypes.DWORD

                win_held = set()
                swallowed = set()
                hhook = None

                def _cb(nCode, wParam, lParam):
                    if nCode == 0 and getattr(self, "_kbd_enabled", False):
                        try:
                            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                            if not (kb.flags & LLKHF_INJECTED):
                                vk = int(kb.vkCode)
                                down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                                up = wParam in (WM_KEYUP, WM_SYSKEYUP)
                                if down or up:
                                    fg = int(u.GetForegroundWindow() or 0)
                                    my_hwnd = int(self._hwnd() or 0)
                                    rd_hwnds = self._rdesk_win_hwnds()
                                    in_fg = bool(fg and (fg == my_hwnd or fg in rd_hwnds))
                                    # 始终放行松开时已经吞掉的按键，避免远端或本机卡键
                                    if up and vk in swallowed:
                                        swallowed.discard(vk)
                                        win_held.discard(vk)
                                        ctrl = bool(u.GetAsyncKeyState(0x11) & 0x8000)
                                        alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
                                        shift = bool(u.GetAsyncKeyState(0x10) & 0x8000)
                                        q.put({"vk": vk, "down": False, "win": bool(win_held), "ctrl": ctrl, "alt": alt, "shift": shift, "_hwnd": fg})
                                        return 1
                                    if in_fg:
                                        ctrl = bool(u.GetAsyncKeyState(0x11) & 0x8000)
                                        alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
                                        shift = bool(u.GetAsyncKeyState(0x10) & 0x8000)
                                        is_win = vk in (0x5B, 0x5C)
                                        intercept = (
                                            is_win
                                            or bool(win_held)
                                            or (alt and vk in (0x09, 0x1B, 0x20))   # Alt+Tab / Alt+Esc / Alt+Space
                                            or (ctrl and vk == 0x1B)                 # Ctrl+Esc
                                            or vk == 0x2C                            # PrintScreen
                                        )
                                        if intercept:
                                            if down:
                                                swallowed.add(vk)
                                                if is_win:
                                                    win_held.add(vk)
                                            else:
                                                swallowed.discard(vk)
                                                win_held.discard(vk)
                                            q.put({"vk": vk, "down": down, "win": bool(win_held), "ctrl": ctrl, "alt": alt, "shift": shift, "_hwnd": fg})
                                            return 1
                                    elif up:
                                        win_held.discard(vk)
                        except Exception:                    # noqa: BLE001
                            pass
                    return u.CallNextHookEx(hhook, nCode, wParam, lParam)

                cb = HOOKPROC(_cb)
                tid = int(k32.GetCurrentThreadId())
                hhook = u.SetWindowsHookExW(WH_KEYBOARD_LL, cb, None, 0)
                if not hhook:
                    with lock:
                        if getattr(self, "_kbd_tid", 0) == tid:
                            self._kbd_tid = 0
                    q.put(None)
                    return
                with lock:
                    if not getattr(self, "_kbd_enabled", False):
                        u.UnhookWindowsHookEx(hhook)
                        q.put(None)
                        return
                    self._kbd_tid = tid
                msg = wintypes.MSG()
                while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass
                u.UnhookWindowsHookEx(hhook)
                # 退出钩子前把仍处于按下态的拦截键补发松开事件，防远端卡住 Win 键
                for vk in list(swallowed):
                    q.put({"vk": vk, "down": False, "win": False, "ctrl": False, "alt": False, "shift": False})
                q.put(None)
                with lock:
                    if getattr(self, "_kbd_tid", 0) == tid:
                        self._kbd_tid = 0

            threading.Thread(target=_hook_loop, daemon=True, name="rdesk-llkey-hook").start()
            return {"ok": True, "active": True}

    def rdesk_mac_perms(self):
        return rdesk.mac_permissions()

    def rdesk_open_mac_privacy(self, kind="screen"):
        return rdesk.open_mac_privacy(str(kind or "screen"))

    def rdesk_open(self, alias, force_relay=False, reconnect=False):
        """对主机列表里任意一台带有图形桌面环境的已授权主机一键打开内置远程桌面。"""
        quiet = bool(reconnect)
        if localhost.is_local(alias):
            return {"ok": False, "error": "不能远程控制本机自己。"}
        try:
            return self._follow_viewer(alias, sshhosts.open_remote_desktop(
                alias,
                bool(force_relay),
                on_progress=None if quiet else (lambda pct, text: self._emit("rdesk:progress", {"alias": alias, "pct": pct, "text": text, "done": False})),
                reconnect=quiet,
            ))
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "打开远程桌面失败：%s" % e}
        finally:
            if not quiet:
                self._emit("rdesk:progress", {"alias": alias, "pct": 100, "text": "", "done": True})

    def _follow_viewer(self, alias, r):
        """画面开在原版窗口里时，窗口一关就告诉界面。"""
        s = rdesk.viewer_session(alias) if r and r.get("native") else None
        if s is not None:
            def run():
                code = s.wait()
                if alias in self._desk_swap:                 # 对方在换密码，马上会自己重新打开
                    return
                if rdesk.viewer_session(alias) is None:      # 关了又马上重开的，别把新的标成断开
                    rdesk.close_embedded_client(alias)
                    self._thread(sshhosts.desk_bye, alias)
                    self._emit("rdesk:win-closed", {"alias": alias, "failed": bool(code), "by_peer": s.by_peer})
            threading.Thread(target=run, daemon=True).start()
            if r.get("desk_swap"):
                self._thread(sshhosts.desk_watch, alias, r["desk_swap"], lambda: s.poll() is None,
                             lambda: self._desk_leave(alias, s), lambda: self._desk_back(alias, s, r.get("mode") == "relay"))
        return r

    def _desk_leave(self, alias, s):
        """别人用完了，对方要换桌面密码：旧窗口先收掉，不然它会拿旧密码一直重连。"""
        if s.poll() is not None:
            return False
        if s.others() and not s.on_kick:                     # 和别的主机合在一个窗口、又不走桥：没法只关这一个标签
            self._emit("rdesk:swap", {"alias": alias, "stuck": True})
            return False
        self._desk_swap.add(alias)
        self._emit("rdesk:swap", {"alias": alias})
        s.terminate()
        return True

    def _desk_back(self, alias, s, relay):
        """对方换好了：凭自己的授权拿新密码重新打开。到点的那个人没有授权，走到这里也打不开。"""
        r = {}
        try:
            s.wait(3)
        except subprocess.TimeoutExpired:
            s.code = 0                                       # 窗口还没出来就要收：当它关了，别让它回头把新窗口关掉
        for i in range(3):
            if alias not in self._desk_swap:                 # 等的时候用户关掉了
                break
            r = self.rdesk_open(alias, relay, True)
            if r.get("ok"):
                break
            logging.getLogger("majing.rdesk").info("换密码后重新打开 %s 的桌面，第 %d 次没成：%s", alias, i + 1, r.get("error"))
            time.sleep(1.5)
        kept = alias in self._desk_swap
        self._desk_swap.discard(alias)
        if r.get("ok") and kept:
            return
        rdesk.close_embedded_client(alias)
        self._thread(sshhosts.desk_bye, alias)
        self._emit("rdesk:win-closed", {"alias": alias, "error": (r.get("error") or "没能重新打开远程桌面") if kept else ""})

    def rdesk_show(self, alias):
        """把这台主机的原版远控窗口拿到最前面。"""
        if alias in self._desk_swap:
            return {"ok": True}
        s = rdesk.viewer_session(alias)
        return {"ok": bool(s and s.show())}

    def rdesk_close(self, alias, stop_remote=False, disconnect_temp=False):
        """关闭指定主机的远程桌面通道与独立窗口（保留主机在主机列表，不删除配置与密钥）。"""
        try:
            self._desk_swap.discard(alias)
            self.rdesk_close_window(alias)
            return {"ok": True}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def rdesk_setup(self, alias):
        """给对方电脑一键装好（或更新、启动）码境工具箱，再打开远程桌面。"""
        if localhost.is_local(alias):
            return {"ok": False, "error": "不能远程控制本机自己。"}
        try:
            return self._follow_viewer(alias, sshhosts.setup_remote_desktop(
                alias,
                on_progress=lambda pct, text: self._emit("rdesk:setup", {"alias": alias, "pct": pct, "text": text}),
            ))
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "安装失败：%s" % e}
