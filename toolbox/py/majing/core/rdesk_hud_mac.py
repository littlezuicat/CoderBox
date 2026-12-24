# -*- coding: utf-8 -*-
"""macOS 被控悬浮窗：工具箱自己用 AppKit 画的 3B 白卡，尺寸和颜色照 rdesk_core/src/hud.rs。
以前是 osascript 跑的一段 JXA，macOS 27 上一启动就被系统结束，被控的人看不到有人连着。
有没有人连着看 RustDesk 的 --cm 进程：连上才有，断开就退出。AppKit 一律动态导入，别影响 Windows 的运行时编号。"""
import logging
import subprocess
import threading
import time

from . import brand_vec

log = logging.getLogger("majing.rdesk")

CARD_W, CARD_H, EAR_W, EAR_H = 292.0, 92.0, 56.0, 52.0
DISC, FOLD = (220.0, 47.0, 58.0, 30.0), (252.0, 9.0, 28.0, 24.0)
EDGE = 16.0
_CLS = None


def fmt_elapsed(sec):
    mm, ss = divmod(max(0, int(sec)), 60)
    hh, mm = divmod(mm, 60)
    return "%d:%02d:%02d" % (hh, mm, ss) if hh else "%02d:%02d" % (mm, ss)


def hit(x, y, collapsed):
    """点在哪：disc 断开 / fold 收起 / ear 小耳朵 / 空。坐标从左上角算。"""
    if collapsed:
        return "ear"
    for name, (bx, by, bw, bh) in (("disc", DISC), ("fold", FOLD)):
        if bx <= x < bx + bw and by <= y < by + bh:
            return name
    return ""


def our_pids(ps_text, flag="--cm"):
    """ps 的输出里，工具箱自带 RustDesk 带某个参数的进程号。用户自己装的那份不算。"""
    out = []
    for ln in ps_text.splitlines():
        pid, _, cmd = ln.strip().partition(" ")
        if pid.isdigit() and "MajingToolbox/rustdesk_home/" in cmd and cmd.split()[-1] == flag:
            out.append(int(pid))
    return out


def ps_text():
    return subprocess.run(["/bin/ps", "-axo", "pid=,command="], stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=5).stdout.decode("utf-8", "replace")


def _view_class():
    """NSView 子类只能注册一次。"""
    global _CLS
    if _CLS is not None:
        return _CLS
    AK, F = __import__("AppKit"), __import__("Foundation")

    def color(h, a=1.0):
        return AK.NSColor.colorWithSRGBRed_green_blue_alpha_((h >> 16 & 255) / 255.0, (h >> 8 & 255) / 255.0, (h & 255) / 255.0, a)

    def rrect(x, y, w, h, r, c):
        color(c).setFill()
        AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(F.NSMakeRect(x, y, w, h), r, r).fill()

    def circle(cx, cy, r, c):
        rrect(cx - r, cy - r, r * 2, r * 2, r, c)

    def text(s, x, y, w, h, size, weight, c, center=False):
        para = AK.NSMutableParagraphStyle.alloc().init()
        para.setAlignment_(AK.NSTextAlignmentCenter if center else AK.NSTextAlignmentLeft)
        para.setLineBreakMode_(AK.NSLineBreakByTruncatingTail)
        font = AK.NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight)
        at = F.NSAttributedString.alloc().initWithString_attributes_(s, {
            AK.NSFontAttributeName: font, AK.NSForegroundColorAttributeName: color(c), AK.NSParagraphStyleAttributeName: para})
        th = at.size().height
        at.drawInRect_(F.NSMakeRect(x, y + (h - th) / 2, w, th))

    def logo(x, y, h):
        k = h / brand_vec.H
        for ci, polys in brand_vec.SHAPES:
            p = AK.NSBezierPath.bezierPath()
            for pts in polys:
                p.moveToPoint_((x + pts[0] * k, y + pts[1] * k))
                for i in range(2, len(pts), 2):
                    p.lineToPoint_((x + pts[i] * k, y + pts[i + 1] * k))
                p.closePath()
            r, g, b = brand_vec.COLORS[ci]
            color(r << 16 | g << 8 | b).setFill()
            p.fill()
        return brand_vec.W * k

    def at(view, ev):
        p = view.convertPoint_fromView_(ev.locationInWindow(), None)
        return hit(p.x, p.y, view.hud.collapsed)

    class MajingHudView(AK.NSView):
        def isFlipped(self):
            return True

        def acceptsFirstMouse_(self, ev):
            return True

        def drawRect_(self, _r):
            hud = self.hud
            b = self.bounds().size
            col, rad = hud.collapsed, 26.0 if hud.collapsed else 14.0
            card = 0xF3F4F6 if col and hud.hover else 0xFFFFFF
            path = AK.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(F.NSMakeRect(0.5, 0.5, b.width - 1, b.height - 1), rad, rad)
            color(card).setFill()
            path.fill()
            color(0xE2E5EA).setStroke()
            path.stroke()

            def avatar(x, y, sz):
                if hud.image is not None:
                    AK.NSGraphicsContext.saveGraphicsState()
                    AK.NSBezierPath.bezierPathWithOvalInRect_(F.NSMakeRect(x, y, sz, sz)).addClip()
                    hud.image.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                        F.NSMakeRect(x, y, sz, sz), F.NSZeroRect, AK.NSCompositingOperationSourceOver, 1.0, True, None)
                    AK.NSGraphicsContext.restoreGraphicsState()
                else:
                    circle(x + sz / 2, y + sz / 2, sz / 2, 0x007AFF)
                    text(hud.name[:1].upper(), x, y, sz, sz, sz * 0.46, AK.NSFontWeightBold, 0xFFFFFF, True)
                circle(x + sz - 4, y + sz - 4, 7, card)
                circle(x + sz - 4, y + sz - 4, 5, 0x22C55E)

            if col:
                avatar(18, (EAR_H - 32) / 2, 32)
                text("‹", 3, 0, 15, EAR_H - 3, 18, AK.NSFontWeightBold, 0x111827 if hud.hover else 0x6B7280, True)
                return
            lw = logo(13, 13.5, 15)
            text("远控", 13 + lw + 4, 12, 80, 18, 12.5, AK.NSFontWeightSemibold, 0x1F2937)
            avatar(14, 42, 40)
            rrect(*FOLD, 7, 0xE5E7EB if hud.hover == "fold" else 0xF1F3F5)
            text("›", FOLD[0], FOLD[1] - 2, FOLD[2], FOLD[3], 18, AK.NSFontWeightBold, 0x111827 if hud.hover == "fold" else 0x4B5563, True)
            rrect(*DISC, 8, 0xDC2626 if hud.hover == "disc" else 0xEF4444)
            text("断开", *DISC, 12.5, AK.NSFontWeightSemibold, 0xFFFFFF, True)
            text(hud.name, 66, 41, 144, 21, 15, AK.NSFontWeightBold, 0x111827)
            text("正在远控 · " + fmt_elapsed(time.time() - hud.since), 66, 62, 144, 18, 12, AK.NSFontWeightRegular, 0x6B7280)

        def updateTrackingAreas(self):
            for a in list(self.trackingAreas()):
                self.removeTrackingArea_(a)
            opt = AK.NSTrackingMouseEnteredAndExited | AK.NSTrackingMouseMoved | AK.NSTrackingActiveAlways | AK.NSTrackingInVisibleRect
            self.addTrackingArea_(AK.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(self.bounds(), opt, self, None))

        def mouseMoved_(self, ev):
            self.hud.set_hover(at(self, ev))

        def mouseExited_(self, _ev):
            self.hud.set_hover("")

        def mouseDown_(self, ev):
            self.down = (at(self, ev), AK.NSEvent.mouseLocation().y, self.window().frame().origin.y, False)

        def mouseDragged_(self, _ev):                        # 只能上下拖，一直贴着右边
            what, my, wy, moved = getattr(self, "down", ("", 0, 0, False))
            dy = AK.NSEvent.mouseLocation().y - my
            if moved or abs(dy) > 3:
                self.down = (what, my, wy, True)
                self.hud.y = wy + dy
                self.hud.place()

        def mouseUp_(self, ev):
            what, _my, _wy, moved = getattr(self, "down", ("", 0, 0, True))
            if not moved and what and what == at(self, ev):
                self.hud.click(what)

    _CLS = MajingHudView
    return _CLS


class MacHud:
    def __init__(self):
        self.name, self.image, self.on_disconnect = "码境用户", None, None
        self.collapsed, self.hover, self.since, self.y = False, "", 0.0, None
        self.panel = self.view = None
        self._stop = None
        self._lock = threading.Lock()

    # ---------- 任何线程都能调
    def show(self, name, bmp=b"", on_disconnect=None):
        """记下是谁，开始看着；真有人连上才出现。"""
        self.name, self.on_disconnect = str(name or "").strip() or "码境用户", on_disconnect
        self._ui(lambda: self._set_image(bmp))
        with self._lock:
            if self._stop is None or self._stop.is_set():
                self._stop = threading.Event()
                threading.Thread(target=self._watch, args=(self._stop,), daemon=True).start()

    def hide(self):
        with self._lock:
            if self._stop is not None:
                self._stop.set()
        self._ui(self._close)

    @staticmethod
    def _ui(fn):
        def run():
            try:
                fn()
            except Exception:                                # noqa: BLE001
                log.exception("Mac 被控悬浮窗出错")
        __import__("PyObjCTools.AppHelper", fromlist=["callAfter"]).callAfter(run)

    def _watch(self, stop):
        on, tick = False, 0
        while not stop.wait(0.5):
            try:
                pids = our_pids(ps_text())
            except Exception as e:                           # noqa: BLE001
                log.info("查远程桌面连接失败：%s", e)
                continue
            if stop.is_set():
                break
            if pids:
                if not on:
                    self.since, self.collapsed, tick = time.time(), False, 0
                    log.info("有人连上了这台 Mac 的桌面，显示悬浮窗")
                tick += 1
                self._ui(lambda p=pids, first=not on, t=tick: self._refresh(p, first, t))
            elif on:
                self._ui(self._close)
            on = bool(pids)

    # ---------- 只在界面线程
    def _set_image(self, bmp):
        AK, F = __import__("AppKit"), __import__("Foundation")
        self.image = AK.NSImage.alloc().initWithData_(F.NSData.dataWithBytes_length_(bmp, len(bmp))) if bmp else None
        if self.view is not None:
            self.view.setNeedsDisplay_(True)

    def _refresh(self, pids, first, tick):
        if self._stop is None or self._stop.is_set():
            return
        AK = __import__("AppKit")
        for pid in pids if tick < 12 else ():                # RustDesk 自己的小窗收起来，和悬浮窗重复
            app = AK.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None and not app.isHidden():
                app.hide()
        if first or self.panel is None:
            self._open()
        self.view.setNeedsDisplay_(True)

    def _open(self):
        AK, F = __import__("AppKit"), __import__("Foundation")
        if self.panel is None:
            p = AK.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                F.NSMakeRect(0, 0, CARD_W, CARD_H), AK.NSWindowStyleMaskBorderless | AK.NSWindowStyleMaskNonactivatingPanel,
                AK.NSBackingStoreBuffered, False)
            p.setReleasedWhenClosed_(False)
            p.setLevel_(AK.NSStatusWindowLevel)
            p.setCollectionBehavior_(AK.NSWindowCollectionBehaviorCanJoinAllSpaces | AK.NSWindowCollectionBehaviorStationary
                                     | AK.NSWindowCollectionBehaviorFullScreenAuxiliary)
            p.setOpaque_(False)
            p.setBackgroundColor_(AK.NSColor.clearColor())
            p.setHasShadow_(True)
            p.setHidesOnDeactivate_(False)
            v = _view_class().alloc().initWithFrame_(F.NSMakeRect(0, 0, CARD_W, CARD_H))
            v.hud = self
            p.setContentView_(v)
            self.panel, self.view = p, v
        self.place()
        self.panel.orderFrontRegardless()

    def place(self):
        AK, F = __import__("AppKit"), __import__("Foundation")
        screens = AK.NSScreen.screens()                      # 第一块是主屏；mainScreen 是键盘焦点在的那块，会跟着跳
        if self.panel is None or not screens:
            return
        vf = screens[0].visibleFrame()
        w, h = (EAR_W, EAR_H) if self.collapsed else (CARD_W, CARD_H)
        lo, hi = vf.origin.y, vf.origin.y + vf.size.height - h
        self.y = min(max(vf.origin.y + EDGE if self.y is None else self.y, lo), hi)
        x = vf.origin.x + vf.size.width - w - (0 if self.collapsed else EDGE)
        self.panel.setFrame_display_(F.NSMakeRect(x, self.y, w, h), True)
        self.panel.invalidateShadow()

    def set_hover(self, h):
        if h != self.hover:
            self.hover = h
            self.view.setNeedsDisplay_(True)

    def click(self, what):
        if what == "disc":
            self._close()
            if self.on_disconnect:
                threading.Thread(target=self.on_disconnect, daemon=True).start()
            return
        self.collapsed, self.hover = what == "fold", ""
        self.place()
        self.view.setNeedsDisplay_(True)

    def _close(self):
        if self.panel is not None:
            self.panel.orderOut_(None)
