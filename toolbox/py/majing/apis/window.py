# -*- coding: utf-8 -*-
"""窗口的移动、缩放、最大化、全屏、叫到最前。"""
import logging
import sys
import time

from majing.apis.common import _monitorinfo_cls


class WindowApi:
    def win_native_drag(self):
        """打开 WebView2 的“非客户区区域”支持：网页里 CSS 标成 app-region: drag 的地方交给系统当标题栏。"""
        if sys.platform != "win32":
            return False
        try:
            form = self._window.native
            wv = form.webview
            from System import Action
            res = {}

            def f():
                s = wv.CoreWebView2.Settings
                s.IsNonClientRegionSupportEnabled = True
                res["ok"] = bool(s.IsNonClientRegionSupportEnabled)
            form.Invoke(Action(f))
            self._native_drag = bool(res.get("ok"))
            return self._native_drag
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("win_native_drag 失败: %r", e)
            return False

    def _win_geom(self, hwnd):
        """返回 (窗口矩形, 所在显示器的工作区（不含任务栏）, (左,上,右,下 各自的非客户区宽度))，都是物理像素。"""
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32

        MONITORINFO = _monitorinfo_cls()
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        wr, cr, mi, pt = wintypes.RECT(), wintypes.RECT(), MONITORINFO(), wintypes.POINT(0, 0)
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetWindowRect(hwnd, ctypes.byref(wr))
        u.GetClientRect(hwnd, ctypes.byref(cr))
        u.ClientToScreen(hwnd, ctypes.byref(pt))
        u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
        nc = (pt.x - wr.left, pt.y - wr.top, wr.right - (pt.x + cr.right), wr.bottom - (pt.y + cr.bottom))
        return (wr.left, wr.top, wr.right, wr.bottom), (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom), nc

    def _win_zoomed(self, hwnd):
        import ctypes
        from ctypes import wintypes
        ctypes.windll.user32.IsZoomed.argtypes = [wintypes.HWND]
        return bool(ctypes.windll.user32.IsZoomed(hwnd))

    def win_cmd(self, cmd):
        """min / max / restore / toggle / close。用系统自带的最大化/还原（有 Windows 的放大动画），范围由钩子里的 WM_GETMINMAXINFO 限制在工作区。
        close 走正常的关闭流程。返回是否处于最大化。"""
        if sys.platform.startswith("linux") and self._linux_frame is not None:
            self._linux_frame.command(cmd)
            return self._linux_frame.zoomed
        if sys.platform == "darwin":
            try:
                nswin = getattr(self._window, "native", None)
                if nswin is None:
                    return False

                def _do():
                    if cmd == "min":
                        nswin.miniaturize_(None)
                    elif cmd == "close":
                        nswin.performClose_(None)
                    elif cmd in ("toggle", "max", "restore"):
                        nswin.performZoom_(None)
                    return bool(nswin.isZoomed())

                return bool(self._mac_run_on_ui(_do))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        if cmd == "close":
            u.PostMessageW(hwnd, 0x0010, 0, 0)
            return False
        zoomed = self._win_zoomed(hwnd)
        self._snap_rect = None
        if cmd == "toggle":
            cmd = "restore" if zoomed else "max"
        if cmd == "min":
            u.ShowWindow(hwnd, 6)
        elif cmd == "max" and not zoomed:
            self._normal_rect = self._win_geom(hwnd)[0]          # 最大化前的位置和大小
            u.ShowWindow(hwnd, 3)
        elif cmd == "restore" and zoomed:
            u.ShowWindow(hwnd, 9)
            self._fix_restored(hwnd)
        return self._win_zoomed(hwnd)

    def _fix_restored(self, hwnd, rect=None):
        """系统还原后，WinForms 会按“窗口还带着标题栏”的算法重算尺寸（每最大化/还原一轮宽 +2、高 +46），所以还原完立刻把大小设回最大化前记下的。"""
        import ctypes
        from ctypes import wintypes
        n = rect or getattr(self, "_normal_rect", None)
        if not n:
            return
        u = ctypes.windll.user32
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos(hwnd, None, n[0], n[1], n[2] - n[0], n[3] - n[1], 0x0004 | 0x0010)

    def win_fs(self):
        """现在是不是全屏（F11 / 远程桌面全屏共用同一个状态）。"""
        return bool(getattr(self, "_fs_on", False))

    def win_fullscreen(self, on):
        """远程桌面全屏切换：盖住整块显示器（含任务栏与标题栏），退出时精准还原窗口位置/最大化状态与自定义标题栏挖孔。"""
        want = bool(on)
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            try:
                cur = bool(getattr(self, "_fs_on", False))
                if want != cur and self._window is not None:
                    if sys.platform == "darwin":
                        self._mac_toggle_fullscreen(want)
                    else:
                        self._window.toggle_fullscreen()
                    self._fs_on = want
                return bool(getattr(self, "_fs_on", False))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            def _apply():
                u = ctypes.windll.user32
                hwnd = self._hwnd()
                if not hwnd:
                    return False
                cur = bool(getattr(self, "_fs_on", False))
                if want == cur:
                    return cur
                GWL_STYLE = -16
                CHROME = 0x00CF0000                          # WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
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
                    self._fs_saved = (was_zoomed, cur_style, (wr.left, wr.top, wr.right, wr.bottom))
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
                    self._fs_on = True
                    # 不再先 SW_RESTORE：那样会先缩回普通大小（界面按小窗口重排一次）、再放大到全屏，肉眼可见闪两下。
                    # _fs_on 已置位，WM_GETMINMAXINFO 钩子会放行整块显示器的大小，所以最大化状态下直接铺满即可，一步到位。
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, cur_style & ~CHROME)
                    try:
                        u.SetWindowRgn(int(self._window.native.webview.Handle.ToInt64()), None, True)
                    except Exception:                        # noqa: BLE001
                        pass
                    self._hole = None
                    self._blank_hole = None
                    m = mi.rcMonitor
                    u.SetWindowPos(hwnd, None, m.left, m.top, m.right - m.left, m.bottom - m.top, 0x0020 | 0x0040)
                    return True

                saved = getattr(self, "_fs_saved", None)
                self._fs_on = False
                self._fs_saved = None
                if saved:
                    was_zoomed, old_style, rect = saved
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
                    if was_zoomed:
                        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
                        u.ShowWindow(hwnd, 3)                # SW_MAXIMIZE
                    else:
                        u.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], 0x0004 | 0x0020)
                if getattr(self, "_nc_on", False):
                    self._apply_caption_hole(hwnd)
                    self._paint_caption(hwnd)
                return False

            return bool(self._run_on_ui(_apply))
        except Exception:                                    # noqa: BLE001
            self._fs_on = False
            return False

    def win_front(self):
        """把窗口叫到最前面（从托盘叫回来、收到授权弹窗、或第二次启动时用）：最小化着就还原。"""
        if sys.platform == "darwin":
            try:
                def front():
                    n = getattr(self._window, "native", None)
                    if n is not None:
                        if n.isMiniaturized():
                            n.deminiaturize_(None)
                        __import__("AppKit").NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                        n.makeKeyAndOrderFront_(None)

                __import__("PyObjCTools.AppHelper", fromlist=["callAfter"]).callAfter(front)
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform.startswith("linux"):
            try:
                GLib = __import__("gi.repository", fromlist=["GLib"]).GLib

                def _front_gtk():
                    n = getattr(self._window, "native", None)
                    if n is not None:
                        try:
                            n.deiconify()
                        except Exception:                    # noqa: BLE001
                            pass
                        try:
                            n.present()
                        except Exception:                    # noqa: BLE001
                            pass
                    return False

                GLib.idle_add(_front_gtk)
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False
        for fn, at in (("IsIconic", [wintypes.HWND]), ("ShowWindow", [wintypes.HWND, ctypes.c_int]), ("SetForegroundWindow", [wintypes.HWND]), ("BringWindowToTop", [wintypes.HWND])):
            getattr(u, fn).argtypes = at
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        return True

    def win_zoomed(self):
        if sys.platform.startswith("linux") and self._linux_frame is not None:
            return self._linux_frame.zoomed
        if sys.platform == "darwin":
            try:
                nswin = getattr(self._window, "native", None)
                return bool(nswin and self._mac_run_on_ui(lambda: bool(nswin.isZoomed())))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        hwnd = self._hwnd()
        return bool(hwnd and self._win_zoomed(hwnd))

    def win_drag(self):
        """按住顶部栏空白处拖动窗口：后端直接读鼠标的物理坐标，不受 150% 这类缩放影响，也不用网页一直发消息。松开左键就结束。
        还原：最大化或贴边状态下，鼠标动了几个像素就还原成原来的大小，并让鼠标留在窗口里按比例对应的位置，接着往下拖（和系统标题栏一样）。
        贴边（Win11 Snap）：鼠标顶到屏幕左/右边缘停一会儿出半透明预览，松开就贴成半屏；顶到上边缘预览全屏，松开就最大化。"""
        if sys.platform.startswith("linux") and self._linux_frame is not None:
            return self._linux_frame.command("drag")
        if sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                nswin = getattr(self._window, "native", None)
                if nswin is None:
                    return False

                def _drag():
                    ev = appkit.NSApp().currentEvent()
                    if ev is not None:
                        nswin.performWindowDragWithEvent_(ev)
                        return True
                    return False

                return bool(self._mac_run_on_ui(_drag))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        from majing.core.snap import Overlay
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False

        class WP(ctypes.Structure):
            _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("ptMinPosition", wintypes.POINT),
                        ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", wintypes.RECT), ("rcDevice", wintypes.RECT)]
        MONITORINFO = _monitorinfo_cls()
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WP)]
        u.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WP)]
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromPoint.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        zoomed = self._win_zoomed(hwnd)
        r = self._win_geom(hwnd)[0]
        snapped = (not zoomed) and getattr(self, "_snap_rect", None) == r          # 还停在上次贴的位置上
        if not zoomed and not snapped:
            self._normal_rect = r                                                   # 普通状态：记下大小，贴边/最大化后拖开要还原成它
        p0 = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(p0))
        scale = self._dpi_for_window(hwnd) / 96.0

        def snap_target(p):
            """鼠标当前顶着哪条边：返回 (动作, 预览矩形, 贴边后的窗口矩形)，没顶着返回 None。"""
            mon = u.MonitorFromPoint(p, 2)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            u.GetMonitorInfoW(mon, ctypes.byref(mi))
            m, w = mi.rcMonitor, mi.rcWork
            th, gap = max(2, int(3 * scale)), int(8 * scale)
            mid = (w.left + w.right) // 2
            if p.y <= m.top + th:
                return "max", (w.left + gap, w.top + gap, w.right - gap, w.bottom - gap), None
            if p.x <= m.left + th or p.x >= m.right - 1 - th:
                left = p.x <= m.left + th
                prev = (w.left + gap, w.top + gap, mid - gap // 2, w.bottom - gap) if left else (mid + gap // 2, w.top + gap, w.right - gap, w.bottom - gap)
                nc = self._win_geom(hwnd)[2]                                        # 窗口矩形比“看得见的窗口”四边各大一圈（不可见的缩放边）
                win = (w.left - nc[0], w.top, mid + nc[2], w.bottom + nc[3]) if left else (mid - nc[0], w.top, w.right + nc[2], w.bottom + nc[3])
                return "left" if left else "right", prev, win
            return None

        def loop():
            nonlocal p0, r
            p = wintypes.POINT()
            if zoomed or snapped:
                while u.GetAsyncKeyState(0x01) & 0x8000:
                    u.GetCursorPos(ctypes.byref(p))
                    if abs(p.x - p0.x) + abs(p.y - p0.y) > 6 * scale:
                        break
                    time.sleep(0.01)
                else:
                    return                                    # 没拖就松手了（单击/双击），不还原
                wr, work, _nc = self._win_geom(hwnd)
                nr = getattr(self, "_normal_rect", None)
                if nr is None:
                    return
                nw, nh = nr[2] - nr[0], nr[3] - nr[1]                 # 用记下的大小（系统记的那份会被 WinForms 放大）
                ratio = min(1.0, max(0.0, (p.x - wr[0]) / float(max(1, wr[2] - wr[0]))))
                left = int(p.x - nw * ratio)
                top = int(p.y - 22 * scale)                   # 鼠标留在顶栏中间的高度
                if zoomed:
                    pl = WP()
                    pl.length = ctypes.sizeof(WP)
                    u.GetWindowPlacement(hwnd, ctypes.byref(pl))
                    pl.showCmd = 1                            # SW_SHOWNORMAL：直接还原到我们指定的位置，不先跳回旧位置
                    pl.rcNormalPosition = wintypes.RECT(left, top, left + nw, top + nh)
                    u.SetWindowPlacement(hwnd, ctypes.byref(pl))
                self._fix_restored(hwnd, (left, top, left + nw, top + nh))
                self._snap_rect = None
                time.sleep(0.03)
                r = self._win_geom(hwnd)[0]
                p0 = wintypes.POINT(p.x, p.y)
            ov = Overlay()
            target, since = None, 0.0
            try:
                while u.GetAsyncKeyState(0x01) & 0x8000:
                    u.GetCursorPos(ctypes.byref(p))
                    u.SetWindowPos(hwnd, None, r[0] + p.x - p0.x, r[1] + p.y - p0.y, 0, 0, 0x0001 | 0x0004 | 0x0010)     # NOSIZE|NOZORDER|NOACTIVATE
                    t = snap_target(p)
                    key = (t[0], t[1]) if t else None
                    if key != (target[0], target[1]) if target else key is not None:
                        target, since = t, time.time()
                        ov.hide()
                    elif t and time.time() - since > 0.2:
                        ov.show(t[1])                                   # 停满 0.2 秒才出预览（路过屏幕边缘/跨显示器不触发）
                    ov.pump()
                    time.sleep(0.008)
                if target and ov.shown:                                 # 松手时预览还在 = 贴边
                    ov.hide()
                    if target[0] == "max":
                        self._normal_rect = getattr(self, "_normal_rect", None) or r
                        u.ShowWindow(hwnd, 3)
                    else:
                        w = target[2]
                        u.SetWindowPos(hwnd, None, w[0], w[1], w[2] - w[0], w[3] - w[1], 0x0004 | 0x0010)
                        self._snap_rect = self._win_geom(hwnd)[0]
            finally:
                ov.close()
        self._thread(loop)
        return True
