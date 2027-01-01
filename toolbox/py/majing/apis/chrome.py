# -*- coding: utf-8 -*-
"""Windows 无标题栏窗口的外观：命中测试、标题栏配色、开屏、遮罩。"""
import logging
import os
import sys

from majing.apis.common import _monitorinfo_cls


class ChromeApi:
    def _hwnd(self):
        """本进程自己的主窗口句柄。不能按标题全局找（FindWindow）：电脑上同时开着别的实例（比如用户正在用的那个）时会操作到别人的窗口。"""
        import ctypes
        from ctypes import wintypes
        from majing import APP_NAME
        u = ctypes.windll.user32
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        me, found = os.getpid(), []
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, _):
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == me and u.IsWindowVisible(h):
                buf = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(h, buf, 256)
                if buf.value == APP_NAME:
                    found.append(h)
            return True
        u.EnumWindows(CB(cb), 0)
        if found:
            return found[0]
        try:                                                 # 窗口还藏着（启动时先藏着、页面画好再显示）：EnumWindows 只认可见窗口，直接用窗体自己的句柄
            return int(self._window.native.Handle.ToInt64())
        except Exception:                                    # noqa: BLE001
            return None

    @staticmethod
    def _is_win11():
        try:
            return sys.platform == "win32" and sys.getwindowsversion().build >= 22000
        except Exception:                                    # noqa: BLE001
            return False

    @staticmethod
    def _dpi_for_window(hwnd):
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetDpiForWindow.argtypes = [wintypes.HWND]
            u.GetDpiForWindow.restype = wintypes.UINT
            return int(u.GetDpiForWindow(hwnd) or 96)
        except Exception:                                    # noqa: BLE001
            return 96

    @staticmethod
    def _extend_frame_win10(hwnd, top_px):
        """Win10 无标题栏模式：向客户区扩展 1px 顶部边框，保留原生阴影与细边而不触发系统标题栏绘制。"""
        try:
            import ctypes
            from ctypes import wintypes

            class _MARGINS(ctypes.Structure):
                _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                            ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]
            fn = ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea
            fn.argtypes = [wintypes.HWND, ctypes.POINTER(_MARGINS)]
            m = _MARGINS(0, 0, int(top_px), 0)
            fn(hwnd, ctypes.byref(m))
        except Exception:                                    # noqa: BLE001
            pass

    def _run_on_ui(self, fn):
        """在 WinForms 主界面线程同步执行（跨线程调 SetWindowLongPtr/SetWindowPos/RedrawWindow 易与窗体初始化竞态）。"""
        form = getattr(self._window, "native", None) if self._window is not None else None
        if form is None:
            return fn()
        need_invoke = False
        try:
            need_invoke = bool(getattr(form, "InvokeRequired", False))
        except Exception:                                    # noqa: BLE001
            need_invoke = False
        if not need_invoke:
            return fn()
        box, err = {}, []
        try:
            from System import Action

            def _wrap():
                try:
                    box["v"] = fn()
                except Exception as e:                       # noqa: BLE001
                    err.append(e)
            form.Invoke(Action(_wrap))
        except Exception:                                    # noqa: BLE001
            return fn()
        if err:
            raise err[0]
        return box.get("v")

    def _install_nc_hook(self, hwnd):
        """子类化窗口过程，做“客户区铺满整个窗口、顶栏当标题栏”的自绘标题栏：
        - Win11：保留 WS_CAPTION（留 4px 顶边缩放把手），命中测试返回系统 HTMINBUTTON/HTMAXBUTTON/HTCLOSE，悬停最大化弹原生贴靠布局。
        - Win10：去掉 WS_CAPTION（保留 WS_THICKFRAME/WS_SYSMENU/WS_MINBOX/WS_MAXBOX 以保留拖边贴靠/阴影/动画），
          WM_NCCALCSIZE 顶部归零（top+0）并返回 0，彻底杜绝 Win10 DWM 回退画出双层白色标题栏与系统三键；顶边 4px 交给 WM_NCHITTEST 负责上边缘缩放。
        - 网页的 WebView2 子窗口盖住整个客户区，所以给它设“挖掉右上角三个按钮（及顶栏空白拖动区）”的窗口区域（SetWindowRgn），按钮自己用 GDI 画。"""
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        is_win11 = self._is_win11()

        class NCSP(ctypes.Structure):
            _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.CallWindowProcW.restype = ctypes.c_ssize_t
        u.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.IsZoomed.argtypes = [wintypes.HWND]
        class TME(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD)]
        u.TrackMouseEvent.argtypes = [ctypes.POINTER(TME)]
        u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        old = u.GetWindowLongPtrW(hwnd, -4)

        class MMI(ctypes.Structure):
            _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT), ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT), ("ptMaxTrackSize", wintypes.POINT)]

        MONITORINFO = _monitorinfo_cls()
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        self._frame_px = 10

        def proc(h, msg, wp, lp):
            if not getattr(self, "_nc_on", False):
                return u.CallWindowProcW(old, h, msg, wp, lp)
            # 标题栏三个按钮（最小化/最大化/关闭）是我们自己画的，但命中测试按系统标题栏按钮返回（HTMINBUTTON/HTMAXBUTTON/HTCLOSE）：
            # Win11 据此在鼠标悬停最大化按钮时弹出“贴靠布局”浮层；点击/悬停/按下的状态自己管
            if msg == 0x0084:                                                              # WM_NCHITTEST
                if getattr(self, "_fs_on", False):
                    return 1                                                               # 全屏态不挖系统标题栏/按钮区
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                hole = getattr(self, "_hole", None)
                if r == 1 and hole:
                    pt = wintypes.POINT(ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value)
                    u.ScreenToClient(h, ctypes.byref(pt))
                    if not is_win11 and not u.IsZoomed(h):
                        grip = self._top_grip(h)
                        if 0 <= pt.y < grip:
                            cr = wintypes.RECT()
                            u.GetClientRect(h, ctypes.byref(cr))
                            edge = max(8, grip * 2)
                            if pt.x < edge:
                                return 13                                                  # HTTOPLEFT
                            if pt.x >= cr.right - edge:
                                return 14                                                  # HTTOPRIGHT
                            return 12                                                      # HTTOP
                    if hole[0] <= pt.x < hole[2] and hole[1] <= pt.y < hole[3]:
                        return (8, 9, 20)[min(2, (pt.x - hole[0]) * 3 // max(1, hole[2] - hole[0]))]
                    bl = getattr(self, "_blank_hole", None)
                    if bl and bl[0] <= pt.x < bl[2] and bl[1] <= pt.y < bl[3]:
                        return 2                                                           # HTCAPTION：真正的系统标题栏拖动（贴边、顶端布局条、双击最大化、右键系统菜单）
                return r
            if msg == 0x00A0:                                                              # WM_NCMOUSEMOVE
                code = wp if wp in (8, 9, 20) else 0
                if code != getattr(self, "_cap_hover", 0):
                    self._cap_hover = code
                    self._paint_caption(h)
                    if code:
                        tme = TME(ctypes.sizeof(TME), 0x2 | 0x10, h, 0)                    # TME_LEAVE | TME_NONCLIENT：鼠标移出才会收到 WM_NCMOUSELEAVE
                        u.TrackMouseEvent(ctypes.byref(tme))
                if not is_win11 and wp in (8, 9, 20):
                    return 0                                                               # Win10 吞掉按钮区非客户区移动，避免 DefWindowProc 重绘经典按钮
            elif msg == 0x02A2:                                                            # WM_NCMOUSELEAVE
                if getattr(self, "_cap_hover", 0) or getattr(self, "_cap_press", 0):
                    self._cap_hover = self._cap_press = 0
                    self._paint_caption(h)
            elif msg == 0x00A1 and wp in (8, 9, 20):                                       # WM_NCLBUTTONDOWN：吞掉（系统没有真的按钮），松开时才执行
                self._cap_press = wp
                self._paint_caption(h)
                return 0
            elif msg == 0x00A2 and wp in (8, 9, 20):                                       # WM_NCLBUTTONUP
                pressed, self._cap_press = getattr(self, "_cap_press", 0), 0
                self._paint_caption(h)
                if pressed == wp:
                    self._thread(lambda: self.win_cmd({8: "min", 9: "toggle", 20: "close"}[wp]))
                return 0
            elif msg == 0x0086 and not is_win11:                                           # WM_NCACTIVATE：Win10 传 lParam=-1 抑制焦点切换时的系统非客户区重绘
                r = u.CallWindowProcW(old, h, msg, wp, -1)
                self._paint_caption(h)
                return r
            elif msg == 0x000F:                                                            # WM_PAINT：系统画完后在挖开的区域上画按钮
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                self._paint_caption(h)
                return r
            if msg == 0x0083 and wp:                                                        # WM_NCCALCSIZE（wParam=TRUE）
                if getattr(self, "_fs_on", False):
                    return 0                                                               # 全屏态零边框，客户区铺满整块屏幕
                prm = ctypes.cast(lp, ctypes.POINTER(NCSP)).contents
                top, left = prm.rgrc[0].top, prm.rgrc[0].left
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                if u.IsZoomed(h):
                    # 最大化：窗口比屏幕大一圈边框，客户区从屏幕顶开始（不留标题栏）。Win11 再往上多 1px：系统会在客户区第一行盖一条标题栏色，
                    # 有的电脑不理会我们设的颜色（DwmSetWindowAttribute 35），弹窗压暗时就是一条白线，让它落在屏幕外面
                    prm.rgrc[0].top = top + (prm.rgrc[0].left - left) - (1 if is_win11 else 0)
                elif is_win11:
                    prm.rgrc[0].top = top + self._top_grip(h)                               # Win11：盖住标题栏，留几像素当上边缘缩放把手
                else:
                    prm.rgrc[0].top = top                                                   # Win10：顶部彻底归零，杜绝 DWM 回退画系统标题栏
                    return 0
                return r
            if msg == 0x0018 and not wp or msg == 0x0005 and wp == 1:                       # 窗口藏起来 / 最小化：按钮的悬停、按下底色清掉，不然叫回来时还亮着
                self._cap_hover = self._cap_press = 0
            # 唤醒、切回来、从托盘叫回来：WM_ACTIVATE（激活）/ WM_SHOWWINDOW / WM_DISPLAYCHANGE / WM_POWERBROADCAST（睡眠恢复）
            if msg == 0x0006 and wp & 0xFFFF or msg == 0x0018 and wp or msg == 0x007E or msg == 0x0218 and wp in (0x07, 0x12):
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                self._chrome_resync(h)
                return r
            if msg == 0x0024:                                                              # WM_GETMINMAXINFO：系统最大化时占满“工作区”，不盖任务栏
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                try:
                    mm = ctypes.cast(lp, ctypes.POINTER(MMI)).contents
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
                    if not u.IsZoomed(h):                                                  # 最大化前量一下系统给这扇窗留的边框宽度（随缩放变）
                        wr, pt = wintypes.RECT(), wintypes.POINT(0, 0)
                        u.GetWindowRect(h, ctypes.byref(wr))
                        u.ClientToScreen(h, ctypes.byref(pt))
                        if 0 < pt.x - wr.left < 40:
                            self._frame_px = pt.x - wr.left
                    f, w = self._frame_px, mi.rcWork
                    if getattr(self, "_fs_on", False):
                        m = mi.rcMonitor
                        mm.ptMaxPosition.x, mm.ptMaxPosition.y = 0, 0
                        mm.ptMaxSize.x, mm.ptMaxSize.y = m.right - m.left, m.bottom - m.top
                        mm.ptMaxTrackSize.x, mm.ptMaxTrackSize.y = mm.ptMaxSize.x, mm.ptMaxSize.y
                    else:
                        mm.ptMaxPosition.x, mm.ptMaxPosition.y = w.left - mi.rcMonitor.left - f, w.top - mi.rcMonitor.top - f
                        mm.ptMaxSize.x, mm.ptMaxSize.y = w.right - w.left + 2 * f, w.bottom - w.top + 2 * f
                        mm.ptMaxTrackSize.x, mm.ptMaxTrackSize.y = mm.ptMaxSize.x, mm.ptMaxSize.y
                except Exception:                                                          # noqa: BLE001
                    pass
                return r
            if msg in (0x0047, 0x0005, 0x02E0):                                            # WM_WINDOWPOSCHANGED / WM_SIZE / WM_DPICHANGED：窗口变了，重新挖按钮区
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                self._apply_caption_hole(h)
                return r
            return u.CallWindowProcW(old, h, msg, wp, lp)
        cb = WNDPROC(proc)
        self._nc_hook = cb                              # 留着引用，别被回收
        self._nc_hwnd = hwnd
        u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(cb, ctypes.c_void_p).value)

    def _apply_caption_hole(self, hwnd):
        """给网页控件设窗口区域：整个控件减去右上角三个按钮的矩形（46×46 DIP 一个），露出下面的窗体，按钮由 _paint_caption 画。返回按钮区宽度（物理像素）。"""
        import ctypes
        from ctypes import wintypes
        if not getattr(self, "_nc_on", False):
            return 0
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        try:
            wv = int(self._window.native.webview.Handle.ToInt64())
        except Exception:                                  # noqa: BLE001
            return 0
        u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
        if getattr(self, "_fs_on", False):
            u.SetWindowRgn(wv, None, True)
            self._hole = None
            self._blank_hole = None
            return 0
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.IsZoomed.argtypes = [wintypes.HWND]
        g.CreateRectRgn.restype = wintypes.HANDLE
        g.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        g.CombineRgn.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE, ctypes.c_int]
        g.DeleteObject.argtypes = [wintypes.HANDLE]
        cr = wintypes.RECT()
        if not u.GetClientRect(wv, ctypes.byref(cr)) or cr.right < 300:
            return 0
        bw = int(round(46 * self._dpi_for_window(hwnd) / 96.0))
        hole = (cr.right - 3 * bw, 0, cr.right, bw)
        top_cut = 0 if (self._is_win11() or u.IsZoomed(hwnd)) else self._top_grip(hwnd)     # Win10 顶边留出 4px 给窗体接管 HTTOP 缩放
        full = g.CreateRectRgn(0, top_cut, cr.right, cr.bottom)
        cut = g.CreateRectRgn(*hole)
        g.CombineRgn(full, full, cut, 4)                                                    # RGN_DIFF
        g.DeleteObject(cut)
        self._blank_hole = None
        bk = getattr(self, "_blank", None)                                                  # 网页报来的顶栏空白区（导航和版本号之间）：也挖掉，让系统把它当真正的标题栏
        if bk and bk[2] - bk[0] > 8 and bk[3] > bk[1]:
            bl = (max(0, bk[0]), max(top_cut, bk[1]), min(hole[0], bk[2]), min(cr.bottom, bk[3]))
            if bl[2] - bl[0] > 8 and bl[3] > bl[1]:
                cut = g.CreateRectRgn(*bl)
                g.CombineRgn(full, full, cut, 4)
                g.DeleteObject(cut)
                self._blank_hole = bl
        u.SetWindowRgn(wv, full, True)                                                      # 系统接管 full，不要再 DeleteObject
        self._hole = hole
        self._repaint_webview()
        return 3 * bw

    def _repaint_webview(self):
        """改了窗口区域或顶栏底色之后，强制网页控件整块重画。不然顶上那一截可能还是旧画面（比如弹窗的遮罩没盖上去）。"""
        try:
            import ctypes
            from ctypes import wintypes
            form = self._window.native
            wv = int(form.webview.Handle.ToInt64())
            u = ctypes.windll.user32
            u.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT]
            u.RedrawWindow.restype = wintypes.BOOL
            # RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW；在界面线程里做（跨线程直接发消息容易卡住）
            self._run_on_ui(lambda: u.RedrawWindow(wv, None, None, 0x0001 | 0x0080 | 0x0100))
        except Exception:                                  # noqa: BLE001
            pass

    def _paint_caption(self, hwnd):
        """在挖开的区域里画 最小化/最大化(还原)/关闭 三个按钮（Segoe Fluent Icons 字形，和系统按钮一样的图标），悬停/按下有底色，关闭悬停红底。"""
        hole = getattr(self, "_hole", None)
        if not hole or not getattr(self, "_nc_on", False):
            return
        import ctypes
        from ctypes import wintypes
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        try:
            u.GetDC.argtypes = [wintypes.HWND]
            u.GetDC.restype = wintypes.HDC
            u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            u.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
            u.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
            u.IsZoomed.argtypes = [wintypes.HWND]
            g.CreateSolidBrush.restype = wintypes.HBRUSH
            g.CreateSolidBrush.argtypes = [wintypes.DWORD]
            g.CreateFontW.restype = wintypes.HFONT
            g.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
            g.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
            g.SelectObject.restype = wintypes.HANDLE
            g.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
            g.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
            g.DeleteObject.argtypes = [wintypes.HANDLE]

            def rgb(r, gg, b):
                return r | (gg << 8) | (b << 16)
            dark = getattr(self, "_cap_dark", False)
            bg = rgb(*self._cap_bg())
            hov = rgb(63, 65, 77) if dark else rgb(230, 230, 230)
            prs = rgb(80, 82, 94) if dark else rgb(217, 217, 217)
            fg = rgb(255, 255, 255) if dark else rgb(0x1F, 0x1F, 0x1F)
            keep = self._cap_keep()

            def half(c):                                     # 弹窗压暗时：悬停/按下底色和图标按网页遮罩同样的比例压暗
                return int((c & 0xFF) * keep) | int(((c >> 8) & 0xFF) * keep) << 8 | int(((c >> 16) & 0xFF) * keep) << 16
            if keep < 1:
                hov, prs, fg = half(hov), half(prs), half(fg)
            hover, press = getattr(self, "_cap_hover", 0), getattr(self, "_cap_press", 0)
            zoomed = bool(u.IsZoomed(hwnd))
            scale = self._dpi_for_window(hwnd) / 96.0
            hdc = u.GetDC(hwnd)
            if not hdc:
                return
            font = g.CreateFontW(-int(round(10 * scale)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe Fluent Icons" if self._is_win11() else "Segoe MDL2 Assets")     # CLEARTYPE_QUALITY
            old_font = g.SelectObject(hdc, font)
            g.SetBkMode(hdc, 1)
            bw = (hole[2] - hole[0]) // 3
            for i, (code, glyph) in enumerate(((8, "\uE921"), (9, "\uE923" if zoomed else "\uE922"), (20, "\uE8BB"))):
                rc = wintypes.RECT(hole[0] + i * bw, hole[1], hole[0] + (i + 1) * bw, hole[3])
                col, color_fg = bg, fg
                if press == code and hover == code:
                    col, color_fg = (rgb(0xC4, 0x2B, 0x1C), rgb(255, 255, 255)) if code == 20 else (prs, fg)
                elif hover == code and not press:
                    col, color_fg = (rgb(0xE8, 0x11, 0x23), rgb(255, 255, 255)) if code == 20 else (hov, fg)
                if code == 20 and col != bg and getattr(self, "_cap_dim", False):
                    col, color_fg = half(col), half(rgb(255, 255, 255))
                br = g.CreateSolidBrush(col)
                u.FillRect(hdc, ctypes.byref(rc), br)
                g.DeleteObject(br)
                g.SetTextColor(hdc, color_fg)
                u.DrawTextW(hdc, glyph, 1, ctypes.byref(rc), 0x1 | 0x4 | 0x20)                                          # DT_CENTER | DT_VCENTER | DT_SINGLELINE
            g.SelectObject(hdc, old_font)
            g.DeleteObject(font)
            if sys.getwindowsversion().build >= 22000:
                # Win11：DWM 会把“标题栏颜色”那 1px 以相加方式叠在客户区第一行上（实测 = 窗体底色 + 标题栏色，逐通道相加），
                # 只在没有网页盖着的原生挖洞区（空白拖动区 + 三个按钮）看得见：暗色下是一条细亮线，弹窗压暗时更扎眼。
                # 先把这一行涂黑，相加之后正好等于标题栏色（标题栏色跟着压暗，见 _apply_caption_color）。
                blk = g.CreateSolidBrush(0)
                rows = [(hole[0], hole[1], hole[2], hole[1] + 1)]
                bh = getattr(self, "_blank_hole", None)
                if bh:
                    rows.append((bh[0], bh[1], bh[2], bh[1] + 1))
                for rr in rows:
                    rc = wintypes.RECT(*rr)
                    u.FillRect(hdc, ctypes.byref(rc), blk)
                g.DeleteObject(blk)
            u.ReleaseDC(hwnd, hdc)
        except Exception:                                  # noqa: BLE001
            pass

    def _apply_caption_color(self, hwnd):
        """DWM 的标题栏色（DWMWA_CAPTION_COLOR=35）= 顶栏底色，弹窗压暗时一起压暗，不然上边缘那几像素的把手和顶栏对不上。Win11 才有。"""
        try:
            import ctypes
            if sys.getwindowsversion().build < 22000:
                return
            r, g, b = self._cap_bg()
            rc = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(r | (g << 8) | (b << 16))), 4)
            if rc and not getattr(self, "_cap_rc", 0):
                self._cap_rc = rc
                logging.getLogger("majing.api").warning("系统没接受标题栏颜色：0x%08X", rc & 0xFFFFFFFF)
        except Exception:                                  # noqa: BLE001
            pass

    def _border_rgb(self):
        """窗口边框色（DWMWA_BORDER_COLOR）：暗色用黑；浅色用灰边，但弹窗压暗时也用黑——浅色灰边相加到被压暗的页面上会变成一条亮线，而且外圈也该跟着压暗。"""
        if getattr(self, "_cap_dark", False) or getattr(self, "_cap_dim", False):
            return 0
        return 0xB8 | (0xBC << 8) | (0xC4 << 16)

    def _apply_border_color(self, hwnd):
        try:
            import ctypes
            if sys.getwindowsversion().build >= 22000:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_int(self._border_rgb())), 4)
        except Exception:                                  # noqa: BLE001
            pass

    def allow_clipboard_read(self):      # 名字沿用，实际放行所有权限
        """VS Code 的右键菜单要读剪贴板（判断“粘贴”能不能点），WebView2 会为此弹“想要查看复制到剪贴板的文本和图像”。
        页面只加载本机自己的界面，所有权限请求（剪贴板、通知、麦克风…）一律直接放行，不弹窗。"""
        if sys.platform != "win32" or getattr(self, "_perm_hooked", False):
            return False
        try:
            from System import Action
            form = self._window.native
            wv = form.webview

            def hook():
                from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState

                def on_perm(_sender, args):
                    args.State = CoreWebView2PermissionState.Allow          # 全放行：页面只加载本机自己的界面，不需要任何权限提示
                wv.CoreWebView2.PermissionRequested += on_perm
                self._perm_hooked = True
            form.Invoke(Action(hook))
            return bool(getattr(self, "_perm_hooked", False))
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("allow_clipboard_read 失败: %r", e)
            return False

    def win_blank(self, rect):
        """网页告诉我们顶栏空白处（导航和版本号之间）在客户区里的位置（物理像素 [左,上,右,下]）。这一块从网页控件上挖掉，命中测试返回 HTCAPTION。"""
        try:
            self._blank = tuple(int(v) for v in rect) if rect else None
        except (TypeError, ValueError):
            self._blank = None
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._apply_caption_hole(hwnd)
            self._paint_caption(hwnd)
        return True

    def _cap_bg(self):
        """顶栏底色（RGB）：跟随深浅主题；网页弹出对话框时压暗一半，和网页的遮罩（黑色 50%）一致。"""
        base = (0x28, 0x2A, 0x36) if getattr(self, "_cap_dark", False) else (0xF5, 0xF5, 0xF5)      # = 主题里 background.paper（顶栏的网页底色）
        a = float(getattr(self, "_cap_splash", 0) or 0)
        if a > 0 and getattr(self, "_cap_dark", False):
            # 开屏动画盖着页面时底色是 #2E303D（比顶栏浅）：原生那几块也得用它；动画淡出的 0.28 秒里，网页顶栏是“开屏色 × 透明度 + 顶栏色”的混合色，原生块跟着同比例混合
            sp = (0x2E, 0x30, 0x3D)
            base = tuple(int(round(b + (c - b) * min(1.0, a))) for b, c in zip(base, sp))
        keep = self._cap_keep()
        return tuple(int(v * keep) for v in base) if keep < 1 else base

    def _cap_keep(self):
        """网页被遮罩压暗后剩下的亮度（1 = 没压暗；一层 MUI 遮罩 0.5，弹窗里再弹确认框两层叠加 0.25）。"""
        if not getattr(self, "_cap_dim", False):
            return 1.0
        return getattr(self, "_cap_level", 0.5)

    def _set_form_back(self):
        """窗体底色 = 顶栏底色：按钮区下面露出的就是它（网页的 WebView 被挖掉了这一块）。"""
        try:
            from System.Drawing import Color
            form = self._window.native
            r, g, b = self._cap_bg()
            c = Color.FromArgb(r, g, b)
            self._run_on_ui(lambda: setattr(form, "BackColor", c))
        except Exception:                                  # noqa: BLE001
            pass

    def _chrome_resync(self, hwnd):
        """原生顶栏那几块的颜色、挖洞位置是记在后台的状态，久置唤醒后可能和网页对不上：整套重新涂一遍，再让网页把它现在的状态报一次（win_resync）。"""
        try:
            self._apply_dwm(hwnd)
            self._set_form_back()
            self._apply_caption_hole(hwnd)
            self._paint_caption(hwnd)
            self._thread(lambda: self._emit("chrome:resync", {}))      # 不能在界面线程里直接调网页，会卡死
        except Exception:                                  # noqa: BLE001
            logging.getLogger("majing.api").warning("顶栏重新上色失败", exc_info=True)

    def win_resync(self, keep, blank, splash):
        """网页现在的状态：keep = 被遮罩压暗后剩下的亮度（1 = 没压暗），blank = 顶栏空白处 [左,上,右,下]，splash = 开屏动画还在不在。和后台记的不一样就以网页为准。"""
        if sys.platform != "win32":
            return False
        level = min(1.0, max(0.0, float(keep)))
        rect = tuple(int(v) for v in blank) if blank else None
        stale = []
        if abs(self._cap_keep() - (level if level < 0.995 else 1.0)) > 0.01:
            stale.append("压暗 %.2f → %.2f" % (self._cap_keep(), level))
        if rect != getattr(self, "_blank", None):
            stale.append("空白区 %s → %s" % (getattr(self, "_blank", None), rect))
        if not splash and getattr(self, "_cap_splash", 0):
            stale.append("开屏色没撤")
            self._cap_splash = 0.0
        if not stale:
            return True
        logging.getLogger("majing.api").info("顶栏状态和网页对不上，已校正：%s", "；".join(stale))
        self._cap_dim, self._cap_level, self._blank = level < 0.995, level, rect
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._set_form_back()
            self._apply_caption_color(hwnd)
            self._apply_border_color(hwnd)
            self._apply_caption_hole(hwnd)
            self._paint_caption(hwnd)
        return True

    def _watch_system_theme(self):
        """界面库（pywebview）在系统偏好变化时（唤醒、解锁也会触发）按**系统**深浅色重设窗口属性，工具箱是深色、系统是浅色时就被盖掉。
        在它之后订阅同一个事件，把工具箱自己的设置放回去。"""
        if getattr(self, "_theme_watch", None):
            return
        try:
            # 故意不写成 from 导入：那样会进负载包的模块清单，运行时 id 一变，所有人要重下 95 MB 整包
            SystemEvents = __import__("Microsoft.Win32", fromlist=["SystemEvents"]).SystemEvents

            def on_changed(_sender, _e):
                hwnd = self._hwnd()
                if hwnd and getattr(self, "_nc_on", False):
                    self._run_on_ui(lambda: self._chrome_resync(hwnd))
            SystemEvents.UserPreferenceChanged += on_changed
            self._theme_watch = on_changed
        except Exception:                                  # noqa: BLE001
            logging.getLogger("majing.api").warning("监听系统偏好变化失败", exc_info=True)

    def win_splash(self, on):
        """开屏动画盖着页面的程度：True / 1 = 完全盖着，False / 0 = 已撤掉，中间的数 = 淡出过程中的不透明度。原生顶栏那几块（空白拖动区、右上角三个按钮）按它在开屏底色和顶栏底色之间取色。"""
        if sys.platform != "win32":
            return False
        self._cap_splash = 1.0 if on is True else 0.0 if on in (False, None) else max(0.0, min(1.0, float(on)))      # 数字 = 开屏当前的不透明度（淡出时前端每帧报一次）
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._set_form_back()
            self._apply_caption_color(hwnd)
            self._paint_caption(hwnd)
        return True

    def win_dim(self, on):
        """网页弹出对话框（遮罩打开）时，顶栏里不是网页画的那一块（原生区域）和右上角按钮也压暗，不然会是一块亮的、对不上的颜色。
        on：False = 不压暗；True = 压暗一半（旧前端）；0~1 的数 = 网页被压暗后剩下的亮度（几层遮罩叠加时更暗）。"""
        if sys.platform != "win32":
            return False
        level = 0.5 if on is True else (on if isinstance(on, (int, float)) and not isinstance(on, bool) else (0.5 if on else 1.0))
        try:
            level = min(1.0, max(0.0, float(level)))
        except (TypeError, ValueError):
            level = 0.5
        self._cap_dim = level < 0.995
        self._cap_level = level
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._set_form_back()
            self._apply_caption_color(hwnd)
            self._apply_border_color(hwnd)
            self._paint_caption(hwnd)
            self._repaint_webview()
        return True

    def _top_grip(self, hwnd):
        """窗口上边缘可拖着缩放的那条（物理像素，随缩放）。客户区一直铺到窗口最顶的话，网页子窗口盖住了整条边，上边缘就抓不到了。"""
        try:
            return max(3, int(round(4 * self._dpi_for_window(hwnd) / 96.0)))
        except Exception:                                    # noqa: BLE001
            return 4

    def win_borderless(self, on):
        """新布局：客户区铺满窗口、顶部功能栏当标题栏。Win11 保留系统标题栏样式以支持贴靠布局浮层；
        Win10 去掉 WS_CAPTION 并将 WM_NCCALCSIZE 顶部归零，彻底杜绝双层标题栏与系统按钮重影；
        macOS 启用 Full-Size Content View + 透明统一标题栏 + 底层原生玻璃材质（Liquid Glass）。
        返回 {w, h}（Windows 按钮区）或 {ok, native_glass}（macOS）；关闭返回 False。"""
        if sys.platform == "darwin":
            try:
                return self._mac_apply_glass(bool(on))
            except Exception as e:                           # noqa: BLE001
                import logging
                logging.getLogger("majing.api").warning("macOS Liquid Glass 窗口设置失败: %r", e)
                return {"ok": False, "native_glass": False}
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
                is_win11 = self._is_win11()
                GWL_STYLE = -16
                WS_CAPTION, WS_THICKFRAME, WS_SYSMENU, WS_MINBOX, WS_MAXBOX = 0x00C00000, 0x00040000, 0x00080000, 0x00020000, 0x00010000
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
                self._nc_on = bool(on)
                cur_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
                if on and not is_win11:
                    style = (cur_style & ~WS_CAPTION) | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                else:
                    style = cur_style | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                u.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
                if on and (not getattr(self, "_nc_hook", None) or getattr(self, "_nc_hwnd", None) != hwnd):
                    self._install_nc_hook(hwnd)
                if not is_win11:
                    self._extend_frame_win10(hwnd, 1 if on else 0)
                if not on:
                    try:
                        u.SetWindowRgn(int(self._window.native.webview.Handle.ToInt64()), None, True)       # 还原网页控件的完整区域
                    except Exception:                                                                       # noqa: BLE001
                        pass
                u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)         # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
                if not on:
                    return False
                self._set_form_back()
                self._watch_system_theme()
                w = self._apply_caption_hole(hwnd)
                self._paint_caption(hwnd)
                return {"w": 138, "h": 46} if w else False

            return self._run_on_ui(_apply)
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("win_borderless 失败: %r", e)
            return False

    def _apply_dwm(self, hwnd):
        """按工具箱自己的深浅色设置窗口属性（不看系统主题）。"""
        import ctypes
        if sys.platform != "win32":
            return
        dark = getattr(self, "_cap_dark", False)

        def put(attr, val):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_int(val)), 4)

        def rgb(r, g, b):
            return r | (g << 8) | (b << 16)
        bg = rgb(0x28, 0x2A, 0x36) if dark else rgb(0xF5, 0xF5, 0xF5)
        put(20, 1 if dark else 0)                     # 深色标题栏按钮
        put(35, rgb(*self._cap_bg()) if getattr(self, "_nc_on", False) else bg)       # 标题栏底色（弹窗压暗时一起压暗）
        put(36, rgb(255, 255, 255) if dark else rgb(0, 0, 0))   # 标题文字
        # 窗口边框色：DWM 会把它以“相加”的方式再叠到客户区最外一列像素上（暗色下 #5A5E72 + 页面底色 = 一条亮白线），
        # 所以暗色用黑：外圈是一条深色细边（和桌面区分开），里面那一列相加后正好等于页面底色，看不出线。浅色相加会饱和成白，和 #F5F5F5 差别很小，保持灰边。
        put(34, self._border_rgb())

    def set_titlebar(self, mode):
        """Win11：把系统标题栏染成和页面同色；macOS：切换原生 NSWindow 深浅色外观（'system' 清除显式锁定以真正跟随系统）。"""
        if sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                self._mac_ensure_theme_observer()
                n = getattr(self._window, "native", None)
                if n is not None:
                    def _apply():
                        if mode == "system":
                            app = None
                        else:
                            name = "NSAppearanceNameDarkAqua" if mode == "dark" else "NSAppearanceNameAqua"
                            app = appkit.NSAppearance.appearanceNamed_(name)
                        n.setAppearance_(app)
                        vfx = getattr(self, "_mac_vfx", None)
                        if vfx is not None:
                            vfx.setAppearance_(app)
                        for gv in getattr(self, "_mac_glass_views", None) or []:
                            gv.setAppearance_(app)
                        return True

                    ok = bool(self._mac_run_on_ui(_apply))
                    if mode == "system":
                        self._emit("theme:system", {"dark": self._mac_system_dark()})
                    return ok
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            hwnd = self._hwnd()
            if not hwnd:
                return False
            dark = mode == "dark"
            self._cap_dark = dark
            if getattr(self, "_nc_on", False):
                self._set_form_back()
                self._paint_caption(hwnd)

            self._apply_dwm(hwnd)
            return True
        except Exception:
            return False
