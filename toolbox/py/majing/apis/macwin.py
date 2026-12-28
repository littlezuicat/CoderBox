# -*- coding: utf-8 -*-
"""macOS 窗口：玻璃材质、全屏通知、系统深浅色。"""
import sys
import threading


class MacWindowApi:
    def _mac_run_on_ui(self, fn):
        """macOS：把 AppKit / NSWindow 操作安全切到主线程执行（所有 macOS 框架动态导入以保护 Windows runtime.txt）。"""
        if sys.platform != "darwin":
            return fn()
        if __import__("Foundation").NSThread.isMainThread():
            return fn()
        try:
            app_helper = __import__("PyObjCTools.AppHelper", fromlist=["callAfter"])
            done = threading.Event()
            box = {"res": None, "err": None}

            def _run():
                try:
                    box["res"] = fn()
                except Exception as exc:                     # noqa: BLE001
                    box["err"] = exc
                finally:
                    done.set()

            app_helper.callAfter(_run)
            done.wait(2.5)
        except Exception:                                    # noqa: BLE001
            return None                                      # 别退回当前线程直接跑：在后台线程动 AppKit 会让整个程序崩掉
        if box["err"] is not None:
            raise box["err"]
        return box["res"]

    def _mac_apply_glass(self, on):
        """macOS 26/27 Liquid Glass 窗口壳层：Full-Size Content View + 透明统一标题栏 + 底层 NSVisualEffectView 实时透底材质。
        所有 AppKit / WebKit 操作动态导入，失败时优雅降级为纯 CSS 液态玻璃。"""
        appkit = __import__("AppKit")
        nswin = getattr(self._window, "native", None)
        if nswin is None:
            return False

        def _apply():
            NSFullSize = getattr(appkit, "NSWindowStyleMaskFullSizeContentView", 1 << 15)
            mask = int(nswin.styleMask())
            # 查找 pywebview 管理的 WKWebView 实例
            wv = getattr(self, "_mac_wk", None)
            if wv is None:
                try:
                    cocoa = __import__("webview.platforms.cocoa", fromlist=["BrowserView"])
                    inst = cocoa.BrowserView.instances.get(self._window.uid)
                    if inst is not None:
                        wv = inst.webview
                        self._mac_wk = wv
                except Exception:                            # noqa: BLE001
                    wv = None
            if wv is None:
                cv = nswin.contentView()
                if cv is not None and cv.__class__.__name__ in ("WebKitHost", "WKWebView"):
                    wv = cv
                    self._mac_wk = wv

            native_glass = False
            if on:
                nswin.setStyleMask_(mask | NSFullSize)
                nswin.setTitlebarAppearsTransparent_(True)
                nswin.setTitleVisibility_(getattr(appkit, "NSWindowTitleHidden", 1))
                # 挂透明统一 NSToolbar，使原生红绿灯垂直居中于顶部 52px 工具栏安全区
                try:
                    if getattr(self, "_mac_tb", None) is None:
                        tb = appkit.NSToolbar.alloc().initWithIdentifier_("MajingLiquidGlassToolbar")
                        tb.setShowsBaselineSeparator_(False)
                        self._mac_tb = tb
                    self._mac_watch_fullscreen(nswin)
                    if not self._mac_is_fullscreen(nswin) and nswin.toolbar() is None:
                        nswin.setToolbar_(self._mac_tb)
                    if hasattr(nswin, "setToolbarStyle_"):
                        nswin.setToolbarStyle_(getattr(appkit, "NSWindowToolbarStyleUnified", 3))
                except Exception:                            # noqa: BLE001
                    pass
                # 清除 pywebview 默认给标题栏父视图染上的不透明底色（防止顶部出现不透明灰/黑条）
                try:
                    cv = nswin.contentView()
                    sv = cv.superview() if cv is not None else None
                    if sv is not None:
                        for sub in list(sv.subviews()):
                            if sub is not cv and hasattr(sub, "setBackgroundColor_"):
                                try:
                                    sub.setBackgroundColor_(appkit.NSColor.clearColor())
                                except Exception:            # noqa: BLE001
                                    pass
                except Exception:                            # noqa: BLE001
                    pass
                # 底层原生实时透底材质（NSVisualEffectMaterialSidebar）+ WKWebView 透明绘制
                if wv is not None:
                    try:
                        host = getattr(self, "_mac_vfx", None)
                        if host is None:
                            bounds = nswin.contentView().bounds()
                            host = appkit.NSVisualEffectView.alloc().initWithFrame_(bounds)
                            host.setAutoresizingMask_(appkit.NSViewWidthSizable | appkit.NSViewHeightSizable)
                            host.setBlendingMode_(getattr(appkit, "NSVisualEffectBlendingModeBehindWindow", 0))
                            mat = getattr(appkit, "NSVisualEffectMaterialSidebar", 7)
                            host.setMaterial_(mat)
                            host.setState_(getattr(appkit, "NSVisualEffectStateFollowsWindowActiveState", 0))
                            wv.removeFromSuperview()
                            wv.setFrame_(host.bounds())
                            wv.setAutoresizingMask_(appkit.NSViewWidthSizable | appkit.NSViewHeightSizable)
                            host.addSubview_(wv)
                            nswin.setContentView_(host)
                            self._mac_vfx = host
                        else:
                            host.setHidden_(False)
                        wv.setValue_forKey_(False, "drawsBackground")
                        nswin.setOpaque_(False)
                        nswin.setBackgroundColor_(appkit.NSColor.clearColor())
                        nswin.setHasShadow_(True)
                        native_glass = True
                    except Exception:                        # noqa: BLE001
                        native_glass = False
                has_glass_view = bool(native_glass and hasattr(appkit, "NSGlassEffectView"))
                return {"ok": True, "native_glass": native_glass, "native_pills": has_glass_view}
            else:
                self._mac_clear_glass_views()
                self._mac_tb = None
                nswin.setStyleMask_(mask & ~NSFullSize)
                nswin.setTitlebarAppearsTransparent_(False)
                nswin.setTitleVisibility_(getattr(appkit, "NSWindowTitleVisible", 0))
                try:
                    nswin.setToolbar_(None)
                except Exception:                            # noqa: BLE001
                    pass
                if wv is not None:
                    try:
                        wv.setValue_forKey_(True, "drawsBackground")
                    except Exception:                        # noqa: BLE001
                        pass
                nswin.setOpaque_(True)
                nswin.setBackgroundColor_(appkit.NSColor.windowBackgroundColor())
                nswin.setHasShadow_(True)
                return {"ok": True, "native_glass": False, "native_pills": False}

        return self._mac_run_on_ui(_apply)

    @staticmethod
    def _mac_is_fullscreen(nswin):
        return bool(int(nswin.styleMask()) & (1 << 14))      # NSWindowStyleMaskFullScreen

    def _mac_watch_fullscreen(self, nswin):
        """macOS：跟着系统的全屏通知走。点绿色按钮、菜单、快捷键进全屏时不经过 win_fullscreen，只有系统通知知道。
        全屏时必须摘掉那条透明 NSToolbar：系统会把它单独放进一个不透明的窗口盖在屏幕顶上，整条顶栏都看不见；退出时再挂回去。"""
        if getattr(self, "_mac_fs_obs", None):
            return
        center = __import__("Foundation").NSNotificationCenter.defaultCenter()

        def _enter(_note):
            self._fs_on = True
            if nswin.toolbar() is not None:
                nswin.setToolbar_(None)

        def _exit(_note):
            self._fs_on = False
            tb = getattr(self, "_mac_tb", None)
            if tb is not None and nswin.toolbar() is None:
                nswin.setToolbar_(tb)

        # 进：动画开始前就摘；出：动画开始时就改状态（网页随窗口变小会来问），工具栏等退完再挂
        self._mac_fs_obs = [center.addObserverForName_object_queue_usingBlock_(n, nswin, None, f) for n, f in (
            ("NSWindowWillEnterFullScreenNotification", _enter),
            ("NSWindowDidEnterFullScreenNotification", _enter),
            ("NSWindowWillExitFullScreenNotification", lambda _n: setattr(self, "_fs_on", False)),
            ("NSWindowDidExitFullScreenNotification", _exit),
        )]

    def _mac_toggle_fullscreen(self, want):
        """不用 pywebview 的 toggle_fullscreen：它自己记状态，和绿色按钮混着用会记反，退出后还会让绿色按钮不能再进全屏。"""
        nswin = self._window.native

        def _go():
            if self._mac_is_fullscreen(nswin) != want:
                nswin.setCollectionBehavior_(1 << 7)         # NSWindowCollectionBehaviorFullScreenPrimary
                nswin.toggleFullScreen_(None)
        self._mac_run_on_ui(_go)

    def _mac_system_dark(self):
        """macOS：直接从 NSGlobalDomain 读取系统真实深浅色外观，不受 NSWindow 显式 setAppearance 锁定影响。"""
        if sys.platform != "darwin":
            return False
        try:
            foundation = __import__("Foundation")
            dom = foundation.NSUserDefaults.standardUserDefaults().persistentDomainForName_("NSGlobalDomain")
            style = dom.get("AppleInterfaceStyle") if dom else None
            return bool(style and "dark" in str(style).lower())
        except Exception:                                    # noqa: BLE001
            return False

    def _mac_ensure_theme_observer(self):
        """macOS：监听系统深浅色切换通知，实时推送 theme:system 给前端（解决选择“系统”时同步响应系统外观切换）。"""
        if sys.platform != "darwin" or getattr(self, "_mac_theme_obs", None) is not None:
            return
        try:
            foundation = __import__("Foundation")
            dnc = foundation.NSDistributedNotificationCenter.defaultCenter()

            def _on_change(_note):
                # 通知在主线程来，evaluate_js 要等主线程，直接推会互相等死
                self._thread(self._emit, "theme:system", {"dark": self._mac_system_dark()})

            self._mac_theme_obs = dnc.addObserverForName_object_queue_usingBlock_(
                "AppleInterfaceThemeChangedNotification", None, None, _on_change
            )
        except Exception:                                    # noqa: BLE001
            pass

    def _mac_clear_theme_observer(self):
        obs = getattr(self, "_mac_theme_obs", None)
        if obs is None:
            return
        self._mac_theme_obs = None
        try:
            foundation = __import__("Foundation")
            foundation.NSDistributedNotificationCenter.defaultCenter().removeObserver_(obs)
        except Exception:                                    # noqa: BLE001
            pass

    def _mac_clear_glass_views(self):
        """移除已创建的原生 NSGlassEffectView 胶囊视图。"""
        views = getattr(self, "_mac_glass_views", None) or []
        for gv in views:
            try:
                gv.removeFromSuperview()
            except Exception:                                # noqa: BLE001
                pass
        self._mac_glass_views = []

    def win_glass_rects(self, rects):
        """macOS 26+：在 WKWebView 正下方、NSVisualEffectView 正上方精准定位原生 AppKit.NSGlassEffectView 液态玻璃胶囊。
        rects：[{x, y, w, h, r?}, ...]（窗口 CSS 逻辑像素坐标，原点在左上角）。非 macOS 26+ 返回 False 并由前端优雅降级。"""
        if sys.platform != "darwin":
            return False
        try:
            appkit = __import__("AppKit")
            glass_cls = getattr(appkit, "NSGlassEffectView", None)
            host = getattr(self, "_mac_vfx", None)
            wv = getattr(self, "_mac_wk", None)
            nswin = getattr(self._window, "native", None)
            if glass_cls is None or host is None or wv is None or nswin is None:
                return False
            items = []
            if isinstance(rects, (list, tuple)):
                for it in rects[:16]:
                    if not isinstance(it, dict):
                        continue
                    w = float(it.get("w", 0) or 0)
                    h = float(it.get("h", 0) or 0)
                    if w < 10 or h < 10:
                        continue
                    items.append((
                        float(it.get("x", 0) or 0),
                        float(it.get("y", 0) or 0),
                        w,
                        h,
                        float(it.get("r", 0) or (h / 2.0)),
                    ))

            def _sync():
                pool = getattr(self, "_mac_glass_views", None)
                if pool is None:
                    pool = []
                    self._mac_glass_views = pool
                host_h = float(host.bounds().size.height)
                app = nswin.appearance()
                while len(pool) < len(items):
                    gv = glass_cls.alloc().initWithFrame_(appkit.NSMakeRect(0, 0, 0, 0))
                    if hasattr(gv, "setStyle_"):
                        gv.setStyle_(0)                      # NSGlassEffectViewStyleRegular
                    gv.setAppearance_(app)
                    gv.setAutoresizingMask_(appkit.NSViewMinYMargin)          # 贴着顶边走：窗口变高（进全屏）而网页里位置没变时，前端不会重发
                    host.addSubview_positioned_relativeTo_(gv, appkit.NSWindowBelow, wv)
                    pool.append(gv)
                for idx, (x, y, w, h, r) in enumerate(items):
                    gv = pool[idx]
                    gv.setFrame_(appkit.NSMakeRect(x, host_h - y - h, w, h))
                    if hasattr(gv, "setCornerRadius_"):
                        gv.setCornerRadius_(min(r, h / 2.0))
                    gv.setAppearance_(app)
                    gv.setHidden_(False)
                for idx in range(len(items), len(pool)):
                    pool[idx].setHidden_(True)
                return True

            return bool(self._mac_run_on_ui(_sync))
        except Exception:                                    # noqa: BLE001
            return False
