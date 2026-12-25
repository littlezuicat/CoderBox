"""GTK 3 主窗口：顶栏由网页绘制，系统继续管理窗口边缘、阴影和拖放。"""
import logging


def resize_edge(x, y, width, height):
    # 在内容边缘补足 4px 命中区，角落容易抓，又不占用窗口布局。
    vertical = "NORTH" if y < 4 else "SOUTH" if y >= height - 4 else ""
    horizontal = "WEST" if x < 4 else "EAST" if x >= width - 4 else ""
    return "_".join(p for p in (vertical, horizontal) if p)


class LinuxFrame:
    def __init__(self, window):
        self.window = window
        self.ready = False
        self.zoomed = False
        self._press = None

    def install(self):
        # pywebview 的 before_show 在 GTK 主线程同步触发，此时原生窗口已创建、尚未显示。
        try:
            gi = __import__("gi.repository", fromlist=["Gtk", "Gdk", "GLib"])
            self._glib = gi.GLib
            self._gdk = gi.Gdk
            win = self.window.native
            self.zoomed = win.is_maximized()
            win.connect("window-state-event", self._state)
            # 在 WebKit 消费事件之前保留原始按下的位置和时间，不能用网页的 CSS 坐标。
            view = win.get_child().get_child()
            if isinstance(view, gi.Gtk.Viewport):
                view = view.get_child()
            view.connect("button-press-event", self._remember)
            view.connect("button-release-event", self._release)
            # 无合成器时 GTK 把阴影退化为 5px 的实色边。只给主窗口画一条细线。
            style = gi.Gtk.CssProvider()
            style.load_from_data(b"""
                window.mj-main decoration {
                    border: 1px solid alpha(@theme_fg_color, 0.22);
                    border-radius: 0; padding: 0; margin: 0;
                    box-shadow: 0 3px 12px rgba(0,0,0,0.16);
                }
                window.mj-main.solid-csd decoration { box-shadow: none; }
                window.mj-main.maximized decoration, window.mj-main.fullscreen decoration {
                    border: none; box-shadow: none;
                }
            """)
            win.get_style_context().add_class("mj-main")
            gi.Gtk.StyleContext.add_provider_for_screen(win.get_screen(), style, gi.Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            title = gi.Gtk.Box()
            title.set_no_show_all(True)
            # 让 GTK 使用客户端装饰。直接 set_decorated(False) 会一起丢失拖边缩放。
            win.set_titlebar(title)
            title.hide()
            self.ready = True
        except Exception:
            logging.getLogger("majing.linux").exception("未能合并 Linux 标题栏，保留系统标题栏")

    def _state(self, win, event):
        self.zoomed = bool(event.new_window_state & self._gdk.WindowState.MAXIMIZED)
        return False

    def _remember(self, view, event):
        if event.button == 1:
            win = self.window.native
            edge = resize_edge(event.x, event.y, view.get_allocated_width(), view.get_allocated_height())
            if edge and not self.zoomed and not (win.get_window().get_state() & self._gdk.WindowState.FULLSCREEN):
                self._press = None
                win.begin_resize_drag(getattr(self._gdk.WindowEdge, edge), 1, int(event.x_root), int(event.y_root), event.time)
                return True
            self._press = (int(event.x_root), int(event.y_root), event.time)
        return False

    def _release(self, view, event):
        if event.button == 1:
            self._press = None
        return False

    def command(self, cmd):
        if not self.ready or cmd not in ("min", "max", "restore", "toggle", "close", "drag"):
            return False

        def run():
            win = self.window.native
            if cmd == "close":
                win.close()  # 触发 delete-event，继续使用原来的托盘和退出逻辑。
            elif cmd == "min":
                win.iconify()
            elif cmd == "drag":
                if self._press:
                    x, y, stamp = self._press
                    self._press = None
                    win.begin_move_drag(1, x, y, stamp)
            elif cmd == "restore" or (cmd == "toggle" and win.is_maximized()):
                win.unmaximize()
            else:
                win.maximize()
            return False

        self._glib.idle_add(run)
        return True
