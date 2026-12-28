# -*- coding: utf-8 -*-
"""被控端右下角悬浮控制栏（类 ToDesk / 向日葵）。
· Windows：由自编译核心 majing_rdesk_core.exe --hud-serve 画（rdesk_core/src/hud.rs，和远控代理共用同一份），
  本模块只负责启动它、经标准输入发「显示/更新/关闭」、从标准输出收「断开」。
· macOS：osascript JXA 原生悬浮栏；Linux：GTK/Cairo 脚本（在 rdesk_script_mac / rdesk_script_linux）。
· 另提供头像工具：build_circle_rgb（主控把头像做成 128px 圆形 RGB 发给被控端）、rgb_to_bmp_bytes 等。
"""
import base64
import io
import json
import os
import struct
import subprocess
import sys
import threading
import urllib.request
from .rdesk_script_mac import MAC_HUD_SCRIPT, MAC_HUD_VER  # noqa: F401
from .rdesk_script_linux import LINUX_HUD_SCRIPT, LINUX_HUD_VER  # noqa: F401


_LOCK = threading.Lock()
_HUD = None
_BRAND_PNG_CACHE = {}


def load_brand_logo_png(name="brand_logo_dark.png"):
    """读取内置的码境品牌 LOGO PNG 字节（来自 zuicat.cn，360×80 透明底）。
    Mac/Linux 浮窗用；Windows 浮窗由核心程序按矢量路径直接画（rdesk_core/src/brand_vec.rs）。"""
    if name in _BRAND_PNG_CACHE:
        return _BRAND_PNG_CACHE[name]
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, "..", "assets", name)]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "majing", "assets", name))
    data = b""
    for p in cands:
        ap = os.path.abspath(p)
        if os.path.isfile(ap):
            try:
                data = open(ap, "rb").read()
                break
            except OSError:
                pass
    _BRAND_PNG_CACHE[name] = data
    return data


def brand_logo_png_b64():
    raw = load_brand_logo_png()
    return base64.b64encode(raw).decode("ascii") if raw else ""


_SS = 4                    # 抗锯齿形状的超采样倍数（画 4 倍大再 BOX 缩小）


def _pil():
    from PIL import Image, ImageDraw
    return Image, ImageDraw


def _resample(name):
    Image, _ = _pil()
    return getattr(getattr(Image, "Resampling", Image), name)


def _aa_circle_mask(d, inset=0.0):
    """直径 d 像素的抗锯齿圆形蒙版（L 模式）；inset 为向内收的像素数（可为小数）。"""
    Image, ImageDraw = _pil()
    big = Image.new("L", (d * _SS, d * _SS), 0)
    i = inset * _SS
    ImageDraw.Draw(big).ellipse((i, i, d * _SS - 1 - i, d * _SS - 1 - i), fill=255)
    return big.resize((d, d), _resample("BOX"))


def _avatar_square(img_bytes, size=0, bg_rgb=(0x1E, 0x22, 0x30)):
    """头像图片居中裁成正方形、透明部分垫上浮窗底色，返回 PIL RGB 图（size=0 保持原分辨率，最大 256）。"""
    try:
        Image, _ = _pil()
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        w, h = im.size
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        im = im.crop((left, top, left + side, top + side))
        tgt = size or min(side, 256)
        if im.size != (tgt, tgt):
            im = im.resize((tgt, tgt), _resample("LANCZOS"))
        bg = Image.new("RGBA", (tgt, tgt), (bg_rgb[0], bg_rgb[1], bg_rgb[2], 255))
        bg.alpha_composite(im)
        return bg.convert("RGB")
    except Exception:                                        # noqa: BLE001
        return None


AVATAR_SEND_SIZE = 128     # 主控随 /prep 发给被控端的头像边长（足够 44 DIP × 250% 缩放下采样，base64 约 64 KB）


def build_circle_rgb(img_bytes, size=AVATAR_SEND_SIZE, bg_rgb=(0x1E, 0x22, 0x30)):
    """把头像图片居中裁成正方形并用 4 倍超采样的圆形蒙版混合到浮窗底色，返回 top-down RGB24 字节（供本机与远端轻量代理离线绘制）。"""
    sq = _avatar_square(img_bytes, size, bg_rgb)
    if sq is None:
        return None
    try:
        Image, _ = _pil()
        out = Image.new("RGB", (size, size), bg_rgb)
        out.paste(sq, (0, 0), _aa_circle_mask(size))
        return out.tobytes()
    except Exception:                                        # noqa: BLE001
        return None


def fetch_avatar_bytes(url):
    return _fetch_avatar_bytes(url)


def _fetch_avatar_bytes(url):
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(str(url), headers={"User-Agent": "MajingToolbox-HUD/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                data = resp.read(512 * 1024)
                return data if data else None
    except Exception:                                        # noqa: BLE001
        return None
    return None


def rgb_to_bmp_bytes(rgb_bytes, size):
    """将 top-down RGB24 字节打包为标准 24-bit BMP（纯 struct，供 macOS NSImage 零依赖离线加载圆形头像）。"""
    if not rgb_bytes or not size or len(rgb_bytes) < size * size * 3:
        return b""
    row_raw = size * 3
    pad = (4 - (row_raw % 4)) % 4
    stride = row_raw + pad
    img_size = stride * size
    out = bytearray(54 + img_size)
    # BITMAPFILEHEADER (14 bytes) + BITMAPINFOHEADER (40 bytes, negative height = top-down)
    struct.pack_into("<2sIHHI", out, 0, b"BM", 54 + img_size, 0, 0, 54)
    struct.pack_into("<IiiHHIIiiII", out, 14, 40, size, -size, 1, 24, 0, img_size, 2835, 2835, 0, 0)
    pos = 54
    for y in range(size):
        src_off = y * row_raw
        for x in range(size):
            i = src_off + x * 3
            out[pos] = rgb_bytes[i + 2]
            out[pos + 1] = rgb_bytes[i + 1]
            out[pos + 2] = rgb_bytes[i]
            pos += 3
        pos += pad
    return bytes(out)


_MAC_HUD = None


def _show_mac_hud(username, avatar_url="", on_disconnect=None, avatar_rgb=None, avatar_size=0):
    global _MAC_HUD
    if not avatar_rgb and avatar_url:
        raw = _fetch_avatar_bytes(avatar_url)
        avatar_rgb = build_circle_rgb(raw, size=AVATAR_SEND_SIZE) if raw else None
        avatar_size = AVATAR_SEND_SIZE if avatar_rgb else 0
    bmp = rgb_to_bmp_bytes(avatar_rgb, int(avatar_size)) if avatar_rgb and avatar_size > 0 else b""
    with _LOCK:
        if _MAC_HUD is None:
            from .rdesk_hud_mac import MacHud
            _MAC_HUD = MacHud()
    _MAC_HUD.show(username, bmp or b"", on_disconnect)


class _CoreHud:
    """Windows：用 majing_rdesk_core.exe --hud-serve 子进程显示悬浮窗（画法与远控代理同一份 Rust 代码）。"""

    def __init__(self):
        self.proc = None
        self.on_disconnect = None
        self.avatar_url = ""
        self.gen = 0               # 每次显示/关闭 +1，晚到的远程头像不会贴到下一次的浮窗上

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self):
        from majing.core import rdesk
        exe = rdesk.embedded_core_exe()
        if not exe:
            _log("hud: 找不到 majing_rdesk_core，悬浮窗不显示")
            return False
        try:
            self.proc = subprocess.Popen(
                [exe, "--hud-serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=0x08000000)   # CREATE_NO_WINDOW
        except Exception as e:                               # noqa: BLE001
            _log("hud: 启动核心失败 %r" % (e,))
            self.proc = None
            return False
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True, name="rdesk-hud-ev").start()
        return True

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                try:
                    ev = json.loads(line.decode("utf-8", "replace")).get("ev")
                except Exception:                            # noqa: BLE001
                    continue
                if ev == "disconnect":
                    cb = self.on_disconnect
                    if cb is not None and proc is self.proc:
                        threading.Thread(target=cb, daemon=True, name="rdesk-hud-disc").start()
        except Exception:                                    # noqa: BLE001
            pass

    def _send(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
            return True
        except Exception:                                    # noqa: BLE001
            return False

    def show(self, username, avatar_url="", on_disconnect=None, avatar_rgb=None, avatar_size=0):
        if on_disconnect is not None:
            self.on_disconnect = on_disconnect
        if not self._alive():
            self.gen += 1
            self.avatar_url = ""
            if not self._spawn():
                return
        msg = {"op": "show", "name": str(username or "").strip()}
        n = int(avatar_size or 0)
        if avatar_rgb and n > 0 and len(avatar_rgb) == n * n * 3:
            msg.update(rgb=base64.b64encode(bytes(avatar_rgb)).decode("ascii"), size=n)
        if not self._send(msg):
            return
        url = (avatar_url or "").strip()
        if "rgb" not in msg and url and url != self.avatar_url:
            self.avatar_url = url
            threading.Thread(target=self._load_avatar, args=(url, msg["name"], self.gen), daemon=True,
                             name="rdesk-hud-avatar").start()

    def _load_avatar(self, url, name, gen):
        """只有头像地址时：本机下载做成圆形 RGB 再发给核心。"""
        rgb = None
        data = _fetch_avatar_bytes(url)
        if data:
            rgb = build_circle_rgb(data, size=AVATAR_SEND_SIZE)
        with _LOCK:
            if rgb and gen == self.gen and self._alive():
                self._send({"op": "show", "name": name, "rgb": base64.b64encode(rgb).decode("ascii"),
                            "size": AVATAR_SEND_SIZE})

    def hide(self):
        self.gen += 1
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.write(b'{"op":"hide"}\n')
            proc.stdin.flush()
            proc.stdin.close()                  # 核心读到结束就收起浮窗并退出
        except Exception:                                    # noqa: BLE001
            pass

        def _reap():
            try:
                proc.wait(3)
            except Exception:                                # noqa: BLE001
                try:
                    proc.kill()
                except Exception:                            # noqa: BLE001
                    pass
        threading.Thread(target=_reap, daemon=True, name="rdesk-hud-reap").start()


def _log(msg):
    try:
        import logging
        logging.getLogger("majing.rdesk").info(msg)
    except Exception:                                        # noqa: BLE001
        pass


def show_hud(username, avatar_url="", on_disconnect=None, avatar_rgb=None, avatar_size=0):
    """在被控 Windows / macOS 右下角显示/更新码境远控悬浮栏。"""
    global _HUD
    if sys.platform == "darwin":
        _show_mac_hud(username, avatar_url, on_disconnect, avatar_rgb, avatar_size)
        return
    if sys.platform != "win32":
        return
    with _LOCK:
        if _HUD is None:
            _HUD = _CoreHud()
        _HUD.show(username, avatar_url, on_disconnect=on_disconnect, avatar_rgb=avatar_rgb, avatar_size=avatar_size)


def hide_hud():
    """关闭右下角悬浮控制栏。"""
    if sys.platform == "darwin":
        if _MAC_HUD is not None:
            _MAC_HUD.hide()
        return
    with _LOCK:
        if _HUD is not None:
            _HUD.hide()
