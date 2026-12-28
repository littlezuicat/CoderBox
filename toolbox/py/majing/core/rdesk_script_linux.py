# -*- coding: utf-8 -*-
"""Linux 悬浮栏的 GTK/Cairo 脚本，发到对方电脑上跑。"""


LINUX_HUD_VER = "3"
# 自包含 Linux X11 被控端悬浮控制栏（GTK3 + Cairo + PangoCairo + libX11）：
# 1) 零额外安装包依赖（直接复用 Ubuntu/Debian/Fedora 桌面自带 python3-gi / cairo / libX11.so.6）；
# 2) 自动识别图形会话的 DISPLAY / XAUTHORITY，隐藏 RustDesk 原生 --cm 弹窗（XWithdrawWindow）；
# 3) 在右下角绘制与 Windows 端 1:1 一致的码境控制悬浮栏（官网品牌 LOGO+工具箱+zuicat.cn + 主控圆形头像 + 用户名 + 实时计时 + 断开 + 贴边收回小耳朵 + 上下拖动）。
LINUX_HUD_SCRIPT = r'''# -*- coding: utf-8 -*-
# MAJING_LINUX_HUD_VER=3
import base64
import ctypes
import glob
import io
import json
import math
import os
import signal
import sys
import time

CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache")
PID_FILE = os.path.join(CACHE_DIR, "majing_rdesk_hud.pid")
INFO_FILE = os.path.join(CACHE_DIR, "majing_rdesk_hud.json")


def _detect_x11_env():
    if os.environ.get("DISPLAY") and os.environ.get("XAUTHORITY"):
        return
    cands = []
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cmd = open(p + "/cmdline", "rb").read().decode("utf-8", "ignore")
            prio = -1
            if "rustdesk" in cmd and ("--cm" in cmd or "--server" in cmd):
                prio = 0
            elif any(k in cmd for k in ("gnome-shell", "plasmashell", "xfce4-session", "cinnamon", "mate-session", "lxqt-session")):
                prio = 1
            elif "Xorg" in cmd:
                prio = 2
            if prio < 0:
                continue
            env_raw = open(p + "/environ", "rb").read().decode("utf-8", "ignore").split("\0")
            kv = {}
            for item in env_raw:
                if "=" in item:
                    k, v = item.split("=", 1)
                    if k in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
                        kv[k] = v
            if kv.get("DISPLAY"):
                cands.append((prio, kv))
        except Exception:
            pass
    cands.sort(key=lambda x: x[0])
    if cands:
        for k, v in cands[0][1].items():
            if not os.environ.get(k):
                os.environ[k] = v
    if not os.environ.get("DISPLAY"):
        os.environ["DISPLAY"] = ":0"
    if not os.environ.get("XAUTHORITY"):
        for xa in (
            os.path.join(os.environ.get("XDG_RUNTIME_DIR") or ("/run/user/%d" % os.getuid()), "gdm", "Xauthority"),
            os.path.expanduser("~/.Xauthority"),
        ):
            if os.path.isfile(xa):
                os.environ["XAUTHORITY"] = xa
                break


def _find_rustdesk_pids(mode="--cm"):
    out = set()
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cl = open(p + "/cmdline", "rb").read().decode("utf-8", "ignore")
            if "rustdesk" in cl and mode in cl:
                if mode == "--cm" and "--tray" in cl:
                    continue
                out.add(int(os.path.basename(p)))
        except Exception:
            pass
    return out


class _X11Suppressor:
    def __init__(self):
        self.x11 = None
        self.dpy = None
        self.root = 0
        self.screen = 0
        self.atom_pid = 0
        self.atom_list = 0
        try:
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
            x11.XDefaultScreen.restype = ctypes.c_int
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
            x11.XInternAtom.restype = ctypes.c_ulong
            x11.XGetWindowProperty.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            x11.XGetWindowProperty.restype = ctypes.c_int
            x11.XQueryTree.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint),
            ]
            x11.XQueryTree.restype = ctypes.c_int
            x11.XWithdrawWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
            x11.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XFree.argtypes = [ctypes.c_void_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            disp = (os.environ.get("DISPLAY") or ":0").encode("utf-8")
            dpy = x11.XOpenDisplay(disp)
            if dpy:
                self.x11 = x11
                self.dpy = dpy
                self.screen = x11.XDefaultScreen(dpy)
                self.root = x11.XDefaultRootWindow(dpy)
                self.atom_pid = x11.XInternAtom(dpy, b"_NET_WM_PID", 0)
                self.atom_list = x11.XInternAtom(dpy, b"_NET_CLIENT_LIST", 0)
        except Exception:
            self.x11 = None

    def _prop_u32s(self, win, atom):
        atype = ctypes.c_ulong()
        afmt = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bafter = ctypes.c_ulong()
        prop = ctypes.c_void_p()
        rc = self.x11.XGetWindowProperty(
            self.dpy, win, atom, 0, 1024, 0, 0,
            ctypes.byref(atype), ctypes.byref(afmt),
            ctypes.byref(nitems), ctypes.byref(bafter), ctypes.byref(prop),
        )
        if rc != 0 or not prop.value:
            return []
        try:
            if afmt.value == 32:
                arr = (ctypes.c_ulong * nitems.value).from_address(prop.value)
                return list(arr)
            return []
        finally:
            self.x11.XFree(prop)

    def hide_pids(self, pids):
        if not self.x11 or not self.dpy or not pids:
            return False
        hid = False
        try:
            seen = set()
            wins = self._prop_u32s(self.root, self.atom_list)
            r, p = ctypes.c_ulong(), ctypes.c_ulong()
            ch = ctypes.POINTER(ctypes.c_ulong)()
            n = ctypes.c_uint()
            if self.x11.XQueryTree(self.dpy, self.root, ctypes.byref(r), ctypes.byref(p), ctypes.byref(ch), ctypes.byref(n)):
                for i in range(n.value):
                    wins.append(ch[i])
                if ch:
                    self.x11.XFree(ch)
            for w in wins:
                if w in seen:
                    continue
                seen.add(w)
                wpids = self._prop_u32s(w, self.atom_pid)
                if wpids and wpids[0] in pids:
                    self.x11.XWithdrawWindow(self.dpy, w, self.screen)
                    self.x11.XUnmapWindow(self.dpy, w)
                    hid = True
            if hid:
                self.x11.XFlush(self.dpy)
        except Exception:
            pass
        return hid

    def close(self):
        if self.x11 and self.dpy:
            try:
                self.x11.XCloseDisplay(self.dpy)
            except Exception:
                pass
            self.dpy = None


def _round_rect(cr, x, y, w, h, r_tl, r_tr, r_br, r_bl):
    cr.new_sub_path()
    cr.arc(x + w - r_tr, y + r_tr, r_tr, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r_br, y + h - r_br, r_br, 0.0, math.pi / 2.0)
    cr.arc(x + r_bl, y + h - r_bl, r_bl, math.pi / 2.0, math.pi)
    cr.arc(x + r_tl, y + r_tl, r_tl, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _main():
    _detect_x11_env()
    os.makedirs(CACHE_DIR, exist_ok=True)
    # 停掉旧实例，确保单实例运行
    if os.path.isfile(PID_FILE):
        try:
            old_pid = int(open(PID_FILE).read().strip())
            if old_pid and old_pid != os.getpid():
                os.kill(old_pid, signal.SIGTERM)
                time.sleep(0.15)
        except Exception:
            pass
    try:
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo
    import cairo

    sup = _X11Suppressor()

    class HudApp:
        W_EXP = 396
        H_EXP = 106
        HDR_H = 34
        W_COL = 64
        H_COL = 62

        def __init__(self):
            self.username = "码境用户"
            self.av_surf = None
            self.av_buf = None
            self.av_size = 0
            self.brand_surf = None
            self.info_mtime = 0.0
            self.collapsed = False
            self.hover = ""
            self.shown = False
            self.start_ts = time.monotonic()
            self.last_active_ts = time.monotonic()
            self.cm_first_seen = 0.0
            self.cm_ended_since = 0.0
            self.last_killed_sig = None
            self.drag_y_off = None
            self.drag_moved = False
            self.y_pos = None

            self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self.win.set_title("MajingRdeskHud")
            self.win.set_decorated(False)
            self.win.set_resizable(False)
            self.win.set_keep_above(True)
            self.win.set_skip_taskbar_hint(True)
            self.win.set_skip_pager_hint(True)
            self.win.set_accept_focus(False)
            self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
            self.win.stick()
            self.win.set_app_paintable(True)
            vis = self.win.get_screen().get_rgba_visual()
            if vis is not None:
                self.win.set_visual(vis)

            self.da = Gtk.DrawingArea()
            self.da.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
                | Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
            )
            self.da.connect("draw", self._on_draw)
            self.da.connect("motion-notify-event", self._on_motion)
            self.da.connect("leave-notify-event", self._on_leave)
            self.da.connect("button-press-event", self._on_press)
            self.da.connect("button-release-event", self._on_release)
            self.win.add(self.da)
            self.da.show()

            self._reload_info()
            self._apply_size_pos()

            GLib.timeout_add(80, self._poll_cm)
            GLib.timeout_add(1000, self._tick_timer)

        def _workarea(self):
            try:
                disp = Gdk.Display.get_default()
                mon = disp.get_primary_monitor() or disp.get_monitor(0)
                if mon:
                    wa = mon.get_workarea()
                    return wa.x, wa.y, wa.width, wa.height
            except Exception:
                pass
            scr = self.win.get_screen()
            return 0, 0, scr.get_width(), scr.get_height()

        def _cur_size(self):
            return (self.W_COL, self.H_COL) if self.collapsed else (self.W_EXP, self.H_EXP)

        def _apply_size_pos(self):
            w, h = self._cur_size()
            wx, wy, ww, wh = self._workarea()
            if self.y_pos is None:
                self.y_pos = wy + wh - h - 24
            self.y_pos = max(wy + 12, min(wy + wh - h - 12, self.y_pos))
            x = (wx + ww - w) if self.collapsed else (wx + ww - w - 20)
            self.da.set_size_request(w, h)
            self.win.resize(w, h)
            self.win.move(int(x), int(self.y_pos))

        def _reload_info(self):
            try:
                st = os.stat(INFO_FILE)
                if st.st_mtime == self.info_mtime:
                    return
                self.info_mtime = st.st_mtime
                d = json.loads(open(INFO_FILE, encoding="utf-8", errors="replace").read())
                name = str(d.get("name") or "").strip()
                if name:
                    self.username = name
                b_logo = str(d.get("brand_logo_png") or "").strip()
                if b_logo and self.brand_surf is None:
                    try:
                        self.brand_surf = cairo.ImageSurface.create_from_png(io.BytesIO(base64.b64decode(b_logo)))
                    except Exception:
                        self.brand_surf = None
                b64 = str(d.get("avatar_rgb") or "").strip()
                sz = int(d.get("avatar_size") or 0)
                if b64 and sz > 0:
                    rgb = base64.b64decode(b64)
                    if len(rgb) >= sz * sz * 3:
                        n = sz * sz
                        bgra = bytearray(n * 4)
                        for i in range(n):
                            bgra[i * 4] = rgb[i * 3 + 2]
                            bgra[i * 4 + 1] = rgb[i * 3 + 1]
                            bgra[i * 4 + 2] = rgb[i * 3]
                            bgra[i * 4 + 3] = 255
                        self.av_buf = bgra
                        self.av_size = sz
                        self.av_surf = cairo.ImageSurface.create_for_data(
                            self.av_buf, cairo.FORMAT_ARGB32, sz, sz, sz * 4
                        )
                self.da.queue_draw()
            except Exception:
                pass

        def _btn_rects(self, w, h):
            body_y = self.HDR_H + 1
            body_h = h - body_y
            bh = 38
            by = body_y + (body_h - bh) / 2.0
            fold_w = 34
            fold_x = w - 14 - fold_w
            disc_w = 68
            disc_x = fold_x - 8 - disc_w
            return (disc_x, by, disc_w, bh), (fold_x, by, fold_w, bh)

        def _hit(self, x, y):
            w, h = self._cur_size()
            if self.collapsed:
                return "ear"
            dr, fr = self._btn_rects(w, h)
            if dr[0] <= x <= dr[0] + dr[2] and dr[1] <= y <= dr[1] + dr[3]:
                return "disc"
            if fr[0] <= x <= fr[0] + fr[2] and fr[1] <= y <= fr[1] + fr[3]:
                return "fold"
            return ""

        def _draw_pango(self, cr, text, x, y, max_w, size_pt, bold, rgb, align_center=False, h_box=0):
            layout = PangoCairo.create_layout(cr)
            fd = Pango.FontDescription()
            fd.set_family("Sans")
            fd.set_absolute_size(size_pt * Pango.SCALE)
            fd.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
            layout.set_font_description(fd)
            layout.set_text(text, -1)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            if max_w > 0:
                layout.set_width(int(max_w * Pango.SCALE))
            if align_center:
                layout.set_alignment(Pango.Alignment.CENTER)
            _, ext = layout.get_pixel_extents()
            dy = (h_box - ext.height) / 2.0 - ext.y if h_box > 0 else 0.0
            cr.set_source_rgb(*rgb)
            cr.move_to(x, y + dy)
            PangoCairo.show_layout(cr, layout)

        def _draw_avatar(self, cr, ax, ay, sz):
            cx, cy, r = ax + sz / 2.0, ay + sz / 2.0, sz / 2.0
            cr.save()
            cr.arc(cx, cy, r, 0, 2.0 * math.pi)
            cr.clip()
            if self.av_surf is not None and self.av_size > 0:
                cr.translate(ax, ay)
                sc = sz / float(self.av_size)
                cr.scale(sc, sc)
                cr.set_source_surface(self.av_surf, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint()
            else:
                cr.set_source_rgb(0.0, 0.478, 1.0)
                cr.paint()
                ch = (self.username[:1] or "M").upper()
                self._draw_pango(cr, ch, ax, ay, sz, sz * 0.48, True, (1.0, 1.0, 1.0), align_center=True, h_box=sz)
            cr.restore()
            # 在线绿点
            ds = 12.0
            dx, dy = ax + sz - ds / 2.0 - 1.0, ay + sz - ds / 2.0 - 1.0
            cr.arc(dx, dy, ds / 2.0 + 1.8, 0, 2.0 * math.pi)
            cr.set_source_rgb(0x1E / 255.0, 0x22 / 255.0, 0x30 / 255.0)
            cr.fill()
            cr.arc(dx, dy, ds / 2.0, 0, 2.0 * math.pi)
            cr.set_source_rgb(0x22 / 255.0, 0xC5 / 255.0, 0x5E / 255.0)
            cr.fill()

        def _on_draw(self, _widget, cr):
            w, h = self._cur_size()
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            if self.collapsed:
                _round_rect(cr, 0.5, 0.5, w - 0.5, h - 1.0, 31.0, 0.0, 0.0, 31.0)
            else:
                _round_rect(cr, 0.5, 0.5, w - 1.0, h - 1.0, 18.0, 18.0, 18.0, 18.0)
            cr.set_source_rgba(0x1E / 255.0, 0x22 / 255.0, 0x30 / 255.0, 0.96)
            cr.fill_preserve()
            cr.set_source_rgb(0x34 / 255.0, 0x3A / 255.0, 0x4F / 255.0)
            cr.set_line_width(1.0)
            cr.stroke()

            if self.collapsed:
                if self.hover == "ear":
                    _round_rect(cr, 2.0, 2.0, w - 2.0, h - 4.0, 29.0, 0.0, 0.0, 29.0)
                    cr.set_source_rgb(0x33 / 255.0, 0x41 / 255.0, 0x55 / 255.0)
                    cr.fill()
                col = (1.0, 1.0, 1.0) if self.hover == "ear" else (0x94 / 255.0, 0xA3 / 255.0, 0xB8 / 255.0)
                self._draw_pango(cr, "‹", 6, 0, 18, 20, True, col, align_center=True, h_box=h)
                self._draw_avatar(cr, 24, (h - 32) / 2.0, 32)
                return False

            # 顶部 34px 品牌栏
            cr.save()
            _round_rect(cr, 1.0, 1.0, w - 2.0, h - 2.0, 17.5, 17.5, 17.5, 17.5)
            cr.clip()
            cr.set_source_rgb(0x25 / 255.0, 0x2B / 255.0, 0x3D / 255.0)
            cr.rectangle(0, 0, w, self.HDR_H)
            cr.fill()
            cr.set_source_rgb(0x34 / 255.0, 0x3A / 255.0, 0x4F / 255.0)
            cr.rectangle(0, self.HDR_H, w, 1.0)
            cr.fill()
            cr.restore()

            if self.brand_surf is not None and self.brand_surf.get_width() > 0:
                cr.save()
                cr.translate(14.0, (self.HDR_H - 20.0) / 2.0)
                cr.scale(90.0 / float(self.brand_surf.get_width()), 20.0 / float(self.brand_surf.get_height()))
                cr.set_source_surface(self.brand_surf, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint()
                cr.restore()
                self._draw_pango(cr, "工具箱", 110, 0, 100, 13.0, True, (0xCB / 255.0, 0xD5 / 255.0, 0xE1 / 255.0), h_box=self.HDR_H)
            else:
                self._draw_pango(cr, "码境工具箱", 14, 0, 150, 13.5, True, (1.0, 1.0, 1.0), h_box=self.HDR_H)
            self._draw_pango(cr, "zuicat.cn", w - 92, 0, 78, 11.5, False, (0x64 / 255.0, 0x74 / 255.0, 0x8B / 255.0), h_box=self.HDR_H)

            body_y = self.HDR_H + 1.0
            body_h = h - body_y
            self._draw_avatar(cr, 14, body_y + (body_h - 44.0) / 2.0, 44)
            dr, fr = self._btn_rects(w, h)
            tx = 71.0
            tw = max(40.0, dr[0] - tx - 10.0)
            self._draw_pango(cr, self.username, tx, body_y + 12, tw, 17.0, True, (1.0, 1.0, 1.0))

            el = max(0, int(time.monotonic() - self.start_ts))
            mm, ss = divmod(el, 60)
            hh, mm = divmod(mm, 60)
            ts = ("%d:%02d:%02d" % (hh, mm, ss)) if hh else ("%02d:%02d" % (mm, ss))
            self._draw_pango(cr, "正在远控 · %s" % ts, tx, body_y + 38, tw, 13.5, False, (0x94 / 255.0, 0xA3 / 255.0, 0xB8 / 255.0))

            # 断开按钮
            _round_rect(cr, dr[0], dr[1], dr[2], dr[3], 10.0, 10.0, 10.0, 10.0)
            if self.hover == "disc":
                cr.set_source_rgb(0xDC / 255.0, 0x26 / 255.0, 0x26 / 255.0)
            else:
                cr.set_source_rgb(0xEF / 255.0, 0x44 / 255.0, 0x44 / 255.0)
            cr.fill()
            self._draw_pango(cr, "断开", dr[0], dr[1], dr[2], 15.0, True, (1.0, 1.0, 1.0), align_center=True, h_box=dr[3])

            # 收回按钮
            _round_rect(cr, fr[0], fr[1], fr[2], fr[3], 10.0, 10.0, 10.0, 10.0)
            if self.hover == "fold":
                cr.set_source_rgb(0x47 / 255.0, 0x55 / 255.0, 0x69 / 255.0)
            else:
                cr.set_source_rgb(0x33 / 255.0, 0x41 / 255.0, 0x55 / 255.0)
            cr.fill()
            self._draw_pango(cr, "›", fr[0], fr[1] - 1, fr[2], 21.0, True, (1.0, 1.0, 1.0), align_center=True, h_box=fr[3])
            return False

        def _on_motion(self, _w, ev):
            if self.drag_y_off is not None:
                ny = int(ev.y_root - self.drag_y_off)
                if abs(ny - (self.y_pos or 0)) > 2:
                    self.drag_moved = True
                self.y_pos = ny
                self._apply_size_pos()
                return True
            h = self._hit(ev.x, ev.y)
            if h != self.hover:
                self.hover = h
                gdk_win = self.da.get_window()
                if gdk_win:
                    cur = Gdk.Cursor.new_from_name(gdk_win.get_display(), "pointer" if h else "default")
                    gdk_win.set_cursor(cur)
                self.da.queue_draw()
            return False

        def _on_leave(self, _w, _ev):
            if self.hover:
                self.hover = ""
                self.da.queue_draw()
            return False

        def _on_press(self, _w, ev):
            if ev.button != 1:
                return False
            self.drag_moved = False
            hit = self._hit(ev.x, ev.y)
            if hit in ("disc", "fold"):
                return True
            _, wy = self.win.get_position()
            self.drag_y_off = ev.y_root - wy
            return True

        def _disconnect_remote(self):
            # 终止当前远程会话：停掉 --cm 并重启用户态 --server（rustdesk --service 会自动拉起全新空闲 --server）
            for flag in ("--cm", "--server"):
                for pid in _find_rustdesk_pids(flag):
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except Exception:
                        pass
            self.shown = False
            self.win.hide()

        def _on_release(self, _w, ev):
            if ev.button != 1:
                return False
            moved = self.drag_moved
            self.drag_y_off = None
            self.drag_moved = False
            if moved:
                return True
            hit = self._hit(ev.x, ev.y)
            if hit == "disc":
                self._disconnect_remote()
            elif hit == "fold":
                self.collapsed = True
                self.hover = ""
                self._apply_size_pos()
                self.da.queue_draw()
            elif hit == "ear":
                self.collapsed = False
                self.hover = ""
                self._apply_size_pos()
                self.da.queue_draw()
            return True

        def _cm_log_ended(self):
            for p in (
                os.path.expanduser("~/.local/share/logs/RustDesk/cm/rustdesk_rCURRENT.log"),
                os.path.expanduser("~/.local/share/MajingToolbox/rustdesk_home/.local/share/logs/RustDesk/cm/rustdesk_rCURRENT.log"),
            ):
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                sig = (p, int(st.st_mtime_ns), int(st.st_size))
                if sig == self.last_killed_sig:
                    continue
                if self.cm_first_seen > 0 and st.st_mtime < (self.cm_first_seen - 1.5):
                    continue
                try:
                    txt = open(p, encoding="utf-8", errors="ignore").read()
                except OSError:
                    continue
                b = txt.count("ipc task begin")
                e = txt.count("ipc task end")
                if b > 0 and e >= b:
                    return sig
            return None

        def _poll_cm(self):
            self._reload_info()
            cm_pids = _find_rustdesk_pids("--cm")
            if cm_pids:
                sup.hide_pids(cm_pids)
                if not self.cm_first_seen:
                    self.cm_first_seen = time.time()
                end_sig = self._cm_log_ended()
                if end_sig is not None:
                    now_m = time.monotonic()
                    if not self.cm_ended_since:
                        self.cm_ended_since = now_m
                    elif (now_m - self.cm_ended_since) >= 0.4:
                        self.last_killed_sig = end_sig
                        self.cm_ended_since = 0.0
                        self.cm_first_seen = 0.0
                        for pid in cm_pids:
                            try:
                                os.kill(pid, signal.SIGTERM)
                            except Exception:
                                pass
                        if self.shown:
                            self.shown = False
                            self.win.hide()
                        return True
                else:
                    self.cm_ended_since = 0.0
                self.last_active_ts = time.monotonic()
                if not self.shown:
                    self.shown = True
                    self.collapsed = False
                    self.start_ts = time.monotonic()
                    self._apply_size_pos()
                    self.win.show_all()
                    self.win.set_keep_above(True)
                    self.da.queue_draw()
            else:
                self.cm_first_seen = 0.0
                self.cm_ended_since = 0.0
                if self.shown:
                    self.shown = False
                    self.win.hide()
                if time.monotonic() - self.last_active_ts > 120.0:
                    Gtk.main_quit()
                    return False
            return True

        def _tick_timer(self):
            if self.shown and not self.collapsed:
                self.da.queue_draw()
            return True

    def _on_sig(*_a):
        Gtk.main_quit()

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

    HudApp()
    try:
        Gtk.main()
    finally:
        sup.close()
        try:
            if os.path.isfile(PID_FILE) and open(PID_FILE).read().strip() == str(os.getpid()):
                os.remove(PID_FILE)
        except Exception:
            pass


if __name__ == "__main__":
    _main()
'''
