# -*- coding: utf-8 -*-
"""远程桌面的独立窗口。"""
import json
import logging
import os
import sys
import threading
import time

from majing.apis.common import _monitorinfo_cls
from majing.core import rdesk
from majing.settings import settings


class DesktopWindowApi:
    def _rdesk_win_hwnds(self):
        with self._rdesk_win_lock:
            return {int(r.get("hwnd") or 0) for r in self._rdesk_wins.values() if r.get("hwnd")}

    def _find_rdesk_win_by_hwnd(self, hwnd):
        if not hwnd:
            return None
        with self._rdesk_win_lock:
            for r in self._rdesk_wins.values():
                if int(r.get("hwnd") or 0) == int(hwnd):
                    return r.get("win")
        return None

    def _rdesk_app_icon_path(self):
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))         # py 目录
        base = getattr(sys, "_MEIPASS", here)
        for p in (os.path.join(here, "res", "app.ico"), os.path.join(base, "res", "app.ico")):
            if os.path.isfile(p):
                return os.path.abspath(p)
        return ""

    def _apply_rdesk_win_chrome(self, w, dark):
        """给独立远控窗口设置码境图标（标题栏 + 任务栏）、深浅色标题栏与 WebView2 剪贴板权限。"""
        hwnd = 0
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                from System import Action
                from System.Drawing import Color
                Icon = getattr(__import__("System.Drawing", fromlist=["Icon"]), "Icon", None)
                form = getattr(w, "native", None)
                if form is None:
                    return 0
                hwnd = int(form.Handle.ToInt64())
                ico_path = self._rdesk_app_icon_path()
                bg_col = Color.FromArgb(0x28, 0x2A, 0x36) if dark else Color.FromArgb(0xF5, 0xF5, 0xF5)

                def _ui():
                    try:
                        if ico_path and Icon is not None:
                            form.Icon = Icon(ico_path)
                    except Exception:                        # noqa: BLE001
                        pass
                    try:
                        if getattr(form, "webview", None) is not None:
                            form.webview.DefaultBackgroundColor = bg_col
                    except Exception:                        # noqa: BLE001
                        pass
                    try:
                        wv = getattr(form, "webview", None)
                        core = getattr(wv, "CoreWebView2", None) if wv is not None else None
                        if core is not None and not getattr(form, "_mj_perm_hooked", False):
                            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState
                            core.PermissionRequested += lambda _s, args: setattr(args, "State", CoreWebView2PermissionState.Allow)
                            form._mj_perm_hooked = True
                    except Exception:                        # noqa: BLE001
                        pass

                form.Invoke(Action(_ui))
                if ico_path and hwnd:
                    u = ctypes.windll.user32
                    u.LoadImageW.restype = wintypes.HANDLE
                    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                    h_big = u.LoadImageW(None, ico_path, 1, 32, 32, 0x0010)    # IMAGE_ICON | LR_LOADFROMFILE
                    h_sm = u.LoadImageW(None, ico_path, 1, 16, 16, 0x0010)
                    if h_big:
                        u.SendMessageW(hwnd, 0x0080, 1, h_big)                 # WM_SETICON ICON_BIG
                    if h_sm:
                        u.SendMessageW(hwnd, 0x0080, 0, h_sm)                  # WM_SETICON ICON_SMALL
                if hwnd:
                    dwm = ctypes.windll.dwmapi
                    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1 if dark else 0)), 4)
                    bg_rgb = (0x28 | (0x2A << 8) | (0x36 << 16)) if dark else (0xF5 | (0xF5 << 8) | (0xF5 << 16))
                    dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(bg_rgb)), 4)
                    fg_rgb = (255 | (255 << 8) | (255 << 16)) if dark else 0
                    dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(ctypes.c_int(fg_rgb)), 4)
            except Exception:                                # noqa: BLE001
                pass
        elif sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                n = getattr(w, "native", None)
                if n is not None:
                    name = appkit.NSAppearanceNameDarkAqua if dark else appkit.NSAppearanceNameAqua
                    n.setAppearance_(appkit.NSAppearance.appearanceNamed_(name))
            except Exception:                                # noqa: BLE001
                pass
        return hwnd

    def _focus_rdesk_win(self, rec):
        w = rec.get("win")
        hwnd = int(rec.get("hwnd") or 0)
        if sys.platform == "win32":
            try:
                from System import Action
                form = getattr(w, "native", None) if w is not None else None
                if form is not None and form.IsHandleCreated:
                    if not hwnd:
                        hwnd = int(form.Handle.ToInt64())
                        rec["hwnd"] = hwnd

                    def _bring():
                        try:
                            form.Show()
                            form.BringToFront()
                            form.Activate()
                        except Exception:                    # noqa: BLE001
                            pass
                    form.Invoke(Action(_bring))
            except Exception:                                # noqa: BLE001
                pass
            if hwnd:
                try:
                    import ctypes
                    u = ctypes.windll.user32
                    if u.IsIconic(hwnd):
                        u.ShowWindow(hwnd, 9)                # SW_RESTORE
                    else:
                        u.ShowWindow(hwnd, 5)                # SW_SHOW
                    # 临时置顶再取消置顶，可靠穿透最大化主窗口与关闭弹窗后的焦点回抢
                    SWP = 0x0001 | 0x0002 | 0x0040           # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
                    u.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP)
                    u.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, SWP)
                    u.SetForegroundWindow(hwnd)
                    return
                except Exception:                            # noqa: BLE001
                    pass
        try:
            if w is not None:
                w.restore()
        except Exception:                                    # noqa: BLE001
            pass

    def _rdesk_base_url(self):
        # 优先读 pywebview 主窗口已启动的内置 HTTP 地址（零跨线程开销，且绝不把 ?query 拼到 file:// 本地路径上）
        for cand in (
            getattr(self._window, "real_url", None) if self._window is not None else None,
            getattr(getattr(self._window, "_server", None), "address", None) if self._window is not None else None,
        ):
            s = str(cand or "").strip()
            if s.startswith("http://") or s.startswith("https://"):
                if s.endswith("/"):
                    return s + "index.html"
                return s.split("#", 1)[0].split("?", 1)[0]
        try:
            if self._window is not None:
                cur = str(self._window.get_current_url() or "").strip()
                if cur.startswith("http://") or cur.startswith("https://"):
                    return cur.split("#", 1)[0].split("?", 1)[0]
        except Exception:                                    # noqa: BLE001
            pass
        return ""

    def rdesk_open_window(self, alias, session_info=None):
        """在独立原生窗口中弹出远程桌面（带码境图标），若已存在则聚焦并刷新会话。"""
        import webview
        alias = str(alias or "").strip()
        if not alias:
            return {"ok": False, "error": "缺少主机名"}
        info = dict(session_info or {})
        info["alias"] = alias
        display_name = str(info.get("display_name") or alias).strip() or alias
        info["display_name"] = display_name
        dark = bool(getattr(self, "_cap_dark", False))
        if not dark:
            t_pref = str(settings.get("theme", "light") or "light")
            dark = (t_pref == "dark")

        with self._rdesk_win_lock:
            existing = self._rdesk_wins.get(alias)
        if existing is not None and existing.get("win") is not None:
            existing["session"].update(info)
            try:
                existing["win"].evaluate_js(
                    "window.__emit && window.__emit(%s, %s)" % (json.dumps("rdesk:win-update"), json.dumps(existing["session"]))
                )
            except Exception:                                # noqa: BLE001
                pass
            self._focus_rdesk_win(existing)
            return {"ok": True, "reused": True}

        base_url = self._rdesk_base_url()
        enc_alias = "".join(
            ch if (ch.isascii() and (ch.isalnum() or ch in "-_.~")) else "".join("%%%02X" % b for b in ch.encode("utf-8"))
            for ch in alias
        )
        qs = "rdesk_win=1&alias=%s&t=%s&nosplash=1" % (enc_alias, "dark" if dark else "light")
        if base_url:
            sep = "&" if "?" in base_url else "?"
            url = "%s%s%s" % (base_url, sep, qs)
        elif callable(self._web_index):
            # 兜底：若主窗口还没拿到 http 地址，走本地入口并用 hash/resolve 避免 file:// 把 ? 转义成 %3F
            url = self._web_index()
        else:
            return {"ok": False, "error": "无法定位界面入口"}
        win_w, win_h = 1280, 800
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                wr = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wr), 0):  # SPI_GETWORKAREA
                    work_w = max(800, wr.right - wr.left)
                    work_h = max(600, wr.bottom - wr.top)
                    win_w = min(1360, max(900, work_w - 80))
                    win_h = min(860, max(600, work_h - 80))
            except Exception:                                # noqa: BLE001
                pass

        title = "%s · 码境远程桌面" % display_name
        bg_hex = "#1E2028" if dark else "#F5F5F5"
        rec = {"win": None, "session": info, "hwnd": 0, "fs": False, "fs_saved": None}
        with self._rdesk_win_lock:
            self._rdesk_wins[alias] = rec
        try:
            # 预先写入码境图标到 pywebview 全局状态：不仅创建瞬间即带码境图标，还能绕过 pywebview
            # 在 64 位 Windows 上对 ExtractIconW 返回句柄做 Int32(...) 强转可能抛 OverflowError 的坑
            ico_path = self._rdesk_app_icon_path()
            if ico_path and isinstance(getattr(webview, "_state", None), dict):
                webview._state["icon"] = ico_path
            w = webview.create_window(
                title, url, js_api=self, width=int(win_w), height=int(win_h),
                min_size=(680, 440), resizable=True, background_color=bg_hex, text_select=True,
                focus=True,
            )
        except Exception as e:                               # noqa: BLE001
            logging.getLogger("majing.rdesk").exception("rdesk_open_window 创建窗口异常: alias=%s url=%s", alias, url)
            with self._rdesk_win_lock:
                if self._rdesk_wins.get(alias) is rec:
                    self._rdesk_wins.pop(alias, None)
            return {"ok": False, "error": "创建远程桌面窗口失败：%s: %s" % (type(e).__name__, e)}
        if w is None:
            with self._rdesk_win_lock:
                if self._rdesk_wins.get(alias) is rec:
                    self._rdesk_wins.pop(alias, None)
            return {"ok": False, "error": "未能创建远程桌面窗口"}
        rec["win"] = w

        def _setup_chrome():
            t0 = time.time()
            while time.time() - t0 < 8.0:
                if sys.platform != "win32":
                    break
                try:
                    f = getattr(w, "native", None)
                    if f is not None and f.IsHandleCreated:
                        break
                except Exception:                            # noqa: BLE001
                    pass
                time.sleep(0.03)
            hwnd = self._apply_rdesk_win_chrome(w, dark)
            if hwnd:
                rec["hwnd"] = hwnd
            self._focus_rdesk_win(rec)
            # WebView2 CoreWebView2 异步初始化完成后补挂一次剪贴板权限放行并确保在主窗口最前
            time.sleep(0.5)
            hwnd2 = self._apply_rdesk_win_chrome(w, dark)
            if hwnd2:
                rec["hwnd"] = hwnd2
            self._focus_rdesk_win(rec)

        def _on_loaded():
            hwnd = self._apply_rdesk_win_chrome(w, dark)
            if hwnd:
                rec["hwnd"] = hwnd
            if not base_url:
                try:
                    w.evaluate_js("location.hash = %s" % json.dumps("#" + qs))
                except Exception:                            # noqa: BLE001
                    pass
            self._focus_rdesk_win(rec)

        def _on_closed():
            with self._rdesk_win_lock:
                cur = self._rdesk_wins.get(alias)
                if cur is rec:
                    self._rdesk_wins.pop(alias, None)
                remaining = len(self._rdesk_wins)
            try:
                rdesk.close_embedded_client(alias)
            except Exception:                                # noqa: BLE001
                pass
            if remaining == 0:
                try:
                    self.rdesk_kbd_grab(False)
                except Exception:                            # noqa: BLE001
                    pass
            self._emit("rdesk:win-closed", {"alias": alias})

        w.events.loaded += _on_loaded
        w.events.closed += _on_closed
        threading.Thread(target=_setup_chrome, daemon=True, name="rdesk-win-chrome").start()
        return {"ok": True}

    def rdesk_get_win_session(self, alias):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
            sess = dict(rec["session"]) if rec else None
        return {"ok": bool(sess), "session": sess}

    def rdesk_update_win_session(self, alias, patch=None):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
            if rec and isinstance(patch, dict):
                rec["session"].update(patch)
        return {"ok": True}

    def rdesk_close_window(self, alias):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
        if rec is not None:
            try:
                rec["win"].destroy()
            except Exception:                                # noqa: BLE001
                pass
        try:
            rdesk.close_embedded_client(alias)
        except Exception:                                    # noqa: BLE001
            pass
        return {"ok": True}

    def rdesk_win_fullscreen(self, alias, on):
        """切换独立远程桌面窗口的全屏状态。"""
        alias = str(alias or "").strip()
        want = bool(on)
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
        if rec is None:
            return False
        w = rec["win"]
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            try:
                if want != bool(rec.get("fs")):
                    w.toggle_fullscreen()
                    rec["fs"] = want
                return bool(rec.get("fs"))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            from System import Action
            form = getattr(w, "native", None)
            if form is None:
                return False
            box = {"res": bool(rec.get("fs"))}

            def _apply():
                u = ctypes.windll.user32
                hwnd = int(form.Handle.ToInt64())
                if not hwnd:
                    return
                cur = bool(rec.get("fs"))
                if want == cur:
                    box["res"] = cur
                    return
                GWL_STYLE = -16
                CHROME = 0x00CF0000
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                MONITORINFO = _monitorinfo_cls()
                u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                u.MonitorFromWindow.restype = wintypes.HANDLE
                u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
                u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
                if want:
                    was_zoomed = self._win_zoomed(hwnd)
                    cur_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
                    wr = wintypes.RECT()
                    u.GetWindowRect(hwnd, ctypes.byref(wr))
                    rec["fs_saved"] = (was_zoomed, cur_style, (wr.left, wr.top, wr.right, wr.bottom))
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
                    rec["fs"] = True
                    if was_zoomed:
                        u.ShowWindow(hwnd, 9)
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, cur_style & ~CHROME)
                    m = mi.rcMonitor
                    u.SetWindowPos(hwnd, None, m.left, m.top, m.right - m.left, m.bottom - m.top, 0x0020 | 0x0040)
                    box["res"] = True
                    return
                saved = rec.get("fs_saved")
                rec["fs"] = False
                rec["fs_saved"] = None
                if saved:
                    was_zoomed, old_style, rect = saved
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
                    if was_zoomed:
                        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
                        u.ShowWindow(hwnd, 3)
                    else:
                        u.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], 0x0004 | 0x0020)
                box["res"] = False

            form.Invoke(Action(_apply))
            return bool(box["res"])
        except Exception:                                    # noqa: BLE001
            rec["fs"] = False
            return False
