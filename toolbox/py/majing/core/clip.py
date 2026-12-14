# -*- coding: utf-8 -*-
"""本机剪贴板（文本 + 图片）：远程桌面时和被控端双向同步用。

· Windows：ctypes 直接调 user32/kernel32（用独立 WinDLL 句柄，避免与其他模块共享 argtypes 冲突）；
  用 GetClipboardSequenceNumber 判断变化（几乎零开销）。
  支持文本（CF_UNICODETEXT）与图片（读取注册格式 "PNG" / CF_DIBV5 / CF_DIB，写入同时提供 "PNG" 与 CF_DIB 兼容所有软件）。
· macOS：文本用 pbpaste / pbcopy，图片用 osascript JXA 调用 AppKit NSPasteboard 读写 PNG/TIFF。
· Linux：支持 wl-paste/wl-copy 与 xclip 读写文本及 image/png。
"""
import base64
import hashlib
import io
import shutil
import struct
import subprocess
import sys
import threading
import time

MAX_CHARS = 2 * 1024 * 1024           # 文本上限 2 MB
MAX_IMG_BYTES = 12 * 1024 * 1024      # 图片 PNG 上限 12 MB
_LOCK = threading.Lock()
_NOWIN = 0x08000000 if sys.platform == "win32" else 0
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _sig_text(text):
    return "t:" + hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:24]


def _sig_bytes(raw):
    return "i:" + hashlib.sha1(raw).hexdigest()[:24]


def _png_dims(png_bytes):
    if len(png_bytes) >= 24 and png_bytes[:8] == _PNG_MAGIC and png_bytes[12:16] == b"IHDR":
        w, h = struct.unpack_from(">II", png_bytes, 16)
        return int(w), int(h)
    return 0, 0


def _dib_to_png(dib):
    """将 Windows CF_DIB / CF_DIBV5 原始字节转为标准 PNG，返回 (png_bytes, w, h) 或 None。"""
    if not dib or len(dib) < 40:
        return None
    bi_size = struct.unpack_from("<I", dib, 0)[0]
    if bi_size < 40 or bi_size > len(dib):
        return None
    bi_bitcount = struct.unpack_from("<H", dib, 14)[0]
    bi_comp = struct.unpack_from("<I", dib, 16)[0]
    bi_clr_used = struct.unpack_from("<I", dib, 32)[0]
    if bi_clr_used > 0:
        pal = bi_clr_used * 4
    elif bi_bitcount <= 8:
        pal = (1 << bi_bitcount) * 4
    elif bi_size == 40 and bi_comp == 3:
        pal = 12
    else:
        pal = 0
    off = 14 + bi_size + pal
    bmp = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, off) + dib
    from PIL import Image
    im = Image.open(io.BytesIO(bmp))
    im.load()
    w, h = im.size
    if w <= 0 or h <= 0:
        return None
    out = io.BytesIO()
    im.save(out, format="PNG", compress_level=1)
    return out.getvalue(), int(w), int(h)


def _png_to_dib_and_norm(png_bytes):
    """验证 PNG 并生成 24-bit CF_DIB（白底合成透明通道，兼容画图/Word/WPS/QQ 等经典程序）。"""
    from PIL import Image
    im = Image.open(io.BytesIO(png_bytes))
    im.load()
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        rgb = bg
    else:
        rgb = im.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, format="BMP")
    bmp = buf.getvalue()
    if len(bmp) <= 14:
        return None
    return bmp[14:]


def _rgba_to_png(raw, width, height):
    if width <= 0 or height <= 0 or len(raw) < width * height * 4:
        return None
    from PIL import Image
    im = Image.frombytes("RGBA", (int(width), int(height)), raw[: width * height * 4])
    out = io.BytesIO()
    im.save(out, format="PNG", compress_level=1)
    return out.getvalue()


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _u32.OpenClipboard.argtypes = [wintypes.HWND]
    _u32.OpenClipboard.restype = wintypes.BOOL
    _u32.CloseClipboard.restype = wintypes.BOOL
    _u32.EmptyClipboard.restype = wintypes.BOOL
    _u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _u32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _u32.GetClipboardData.argtypes = [wintypes.UINT]
    _u32.GetClipboardData.restype = wintypes.HANDLE
    _u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _u32.SetClipboardData.restype = wintypes.HANDLE
    _u32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    _u32.RegisterClipboardFormatW.restype = wintypes.UINT
    _k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _k32.GlobalAlloc.restype = wintypes.HGLOBAL
    _k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalLock.restype = wintypes.LPVOID
    _k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalUnlock.restype = wintypes.BOOL
    _k32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalFree.restype = wintypes.HGLOBAL
    _k32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    _k32.GlobalSize.restype = ctypes.c_size_t

    _CF_DIB = 8
    _CF_UNICODETEXT = 13
    _CF_HDROP = 15
    _CF_DIBV5 = 17
    _CF_PNG = int(_u32.RegisterClipboardFormatW("PNG") or 0)
    _GMEM_MOVEABLE = 0x0002

    def _open():
        for _ in range(25):                       # 别的程序正占着剪贴板时稍等再试
            if _u32.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def _seq():
        return int(_u32.GetClipboardSequenceNumber())

    def _read_handle_bytes(fmt, max_bytes):
        h = _u32.GetClipboardData(fmt)
        if not h:
            return None
        sz = int(_k32.GlobalSize(h) or 0)
        if sz <= 0 or sz > max_bytes:
            return None
        p = _k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.string_at(p, sz)
        finally:
            _k32.GlobalUnlock(h)

    def _alloc_hglobal(raw):
        h = _k32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
        if not h:
            return None
        p = _k32.GlobalLock(h)
        if not p:
            _k32.GlobalFree(h)
            return None
        ctypes.memmove(p, raw, len(raw))
        _k32.GlobalUnlock(h)
        return h

    def _get_item():
        has_hdrop = bool(_u32.IsClipboardFormatAvailable(_CF_HDROP))
        has_text = bool(_u32.IsClipboardFormatAvailable(_CF_UNICODETEXT))
        has_png = bool(_CF_PNG and _u32.IsClipboardFormatAvailable(_CF_PNG))
        has_dibv5 = bool(_u32.IsClipboardFormatAvailable(_CF_DIBV5))
        has_dib = bool(_u32.IsClipboardFormatAvailable(_CF_DIB))
        if has_hdrop and not has_png and not has_dibv5 and not has_dib:
            return None
        if not (has_text or has_png or has_dibv5 or has_dib):
            return None
        if not _open():
            return None
        try:
            has_img = has_png or has_dibv5 or has_dib
            if has_text and not (has_hdrop and has_img):
                h = _u32.GetClipboardData(_CF_UNICODETEXT)
                if h:
                    p = _k32.GlobalLock(h)
                    if p:
                        try:
                            t = ctypes.wstring_at(p)
                        finally:
                            _k32.GlobalUnlock(h)
                        if t:
                            return ("text", t, 0, 0) if len(t) <= MAX_CHARS else None
            if has_png:
                raw = _read_handle_bytes(_CF_PNG, MAX_IMG_BYTES)
                if raw and raw.startswith(_PNG_MAGIC):
                    w, h_px = _png_dims(raw)
                    return ("image_png", raw, w, h_px)
            for fmt in ((_CF_DIBV5, _CF_DIB) if has_dibv5 else (_CF_DIB,)):
                if not _u32.IsClipboardFormatAvailable(fmt):
                    continue
                dib = _read_handle_bytes(fmt, 48 * 1024 * 1024)
                if dib:
                    try:
                        conv = _dib_to_png(dib)
                    except Exception:             # noqa: BLE001
                        conv = None
                    if conv and len(conv[0]) <= MAX_IMG_BYTES:
                        return ("image_png", conv[0], conv[1], conv[2])
            return None
        finally:
            _u32.CloseClipboard()

    def _set_text(text):
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        h = _k32.GlobalAlloc(_GMEM_MOVEABLE, size)
        if not h:
            return False
        p = _k32.GlobalLock(h)
        if not p:
            _k32.GlobalFree(h)
            return False
        ctypes.memmove(p, data, size)
        _k32.GlobalUnlock(h)
        if not _open():
            _k32.GlobalFree(h)
            return False
        try:
            _u32.EmptyClipboard()
            if not _u32.SetClipboardData(_CF_UNICODETEXT, h):
                _k32.GlobalFree(h)
                return False
            return True                           # 成功后内存归系统，不能再释放
        finally:
            _u32.CloseClipboard()

    def _set_png(png_bytes):
        dib = None
        try:
            dib = _png_to_dib_and_norm(png_bytes)
        except Exception:                         # noqa: BLE001
            dib = None
        if not _open():
            return False
        try:
            _u32.EmptyClipboard()
            ok_any = False
            if _CF_PNG:
                h_png = _alloc_hglobal(png_bytes)
                if h_png:
                    if _u32.SetClipboardData(_CF_PNG, h_png):
                        ok_any = True
                    else:
                        _k32.GlobalFree(h_png)
            if dib:
                h_dib = _alloc_hglobal(dib)
                if h_dib:
                    if _u32.SetClipboardData(_CF_DIB, h_dib):
                        ok_any = True
                    else:
                        _k32.GlobalFree(h_dib)
            return ok_any
        finally:
            _u32.CloseClipboard()
elif sys.platform == "darwin":
    _MAC_READ_IMG_JXA = r"""
ObjC.import('AppKit');
var pb = $.NSPasteboard.generalPasteboard;
var d = pb.dataForType($.NSPasteboardTypePNG);
if (!d || d.isNil()) {
  var t = pb.dataForType($.NSPasteboardTypeTIFF);
  if (t && !t.isNil()) {
    var rep = $.NSBitmapImageRep.imageRepWithData(t);
    if (rep && !rep.isNil()) d = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $({}));
  }
}
if (d && !d.isNil()) { ObjC.unwrap(d.base64EncodedStringWithOptions(0)); } else { ''; }
"""
    _MAC_WRITE_IMG_JXA = r"""
ObjC.import('AppKit');
ObjC.import('Foundation');
var b64 = $.NSProcessInfo.processInfo.environment.objectForKey('MJ_CLIP_PNG');
var d = $.NSData.alloc.initWithBase64EncodedStringOptions(b64, 0);
if (d && !d.isNil()) {
  var pb = $.NSPasteboard.generalPasteboard;
  pb.clearContents;
  pb.setDataForType(d, $.NSPasteboardTypePNG);
  'ok';
} else { 'err'; }
"""

    def _mac_change_count():
        try:
            r = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", "ObjC.import('AppKit'); String($.NSPasteboard.generalPasteboard.changeCount);"],
                capture_output=True, timeout=2, stdin=subprocess.DEVNULL,
            )
            return int((r.stdout or b"0").decode().strip() or 0)
        except Exception:                         # noqa: BLE001
            return 0

    def _seq():
        return _mac_change_count()

    def _get_item():
        try:
            r = subprocess.run(["pbpaste"], capture_output=True, timeout=2, stdin=subprocess.DEVNULL)
            if r.returncode == 0:
                t = r.stdout.decode("utf-8", "replace")
                if t and len(t) <= MAX_CHARS:
                    return ("text", t, 0, 0)
        except Exception:                         # noqa: BLE001
            pass
        try:
            r = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", _MAC_READ_IMG_JXA],
                capture_output=True, timeout=4, stdin=subprocess.DEVNULL,
            )
            b64 = (r.stdout or b"").decode("ascii", "ignore").strip()
            if b64:
                raw = base64.b64decode(b64)
                if raw.startswith(_PNG_MAGIC) and len(raw) <= MAX_IMG_BYTES:
                    w, h = _png_dims(raw)
                    return ("image_png", raw, w, h)
        except Exception:                         # noqa: BLE001
            pass
        return None

    def _set_text(text):
        try:
            r = subprocess.run(["pbcopy"], input=text.encode("utf-8"), capture_output=True, timeout=3)
            return r.returncode == 0
        except Exception:                         # noqa: BLE001
            return False

    def _set_png(png_bytes):
        import os
        try:
            env = dict(os.environ)
            env["MJ_CLIP_PNG"] = base64.b64encode(png_bytes).decode("ascii")
            r = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", _MAC_WRITE_IMG_JXA],
                capture_output=True, timeout=4, stdin=subprocess.DEVNULL, env=env,
            )
            return r.returncode == 0 and b"ok" in (r.stdout or b"")
        except Exception:                         # noqa: BLE001
            return False
else:
    def _has_wl():
        return bool(shutil.which("wl-paste") and shutil.which("wl-copy"))

    def _has_xclip():
        return bool(shutil.which("xclip"))

    def _get_item():
        try:
            if _has_wl():
                rt = subprocess.run(["wl-paste", "--list-types"], capture_output=True, timeout=2, stdin=subprocess.DEVNULL)
                types = (rt.stdout or b"").decode("utf-8", "replace").splitlines()
                if any(t.startswith("text/plain") or t in ("UTF8_STRING", "STRING") for t in types):
                    r = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, timeout=3, stdin=subprocess.DEVNULL)
                    t = r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
                    if t and len(t) <= MAX_CHARS:
                        return ("text", t, 0, 0)
                if "image/png" in types:
                    r = subprocess.run(["wl-paste", "-t", "image/png"], capture_output=True, timeout=4, stdin=subprocess.DEVNULL)
                    if r.returncode == 0 and r.stdout.startswith(_PNG_MAGIC) and len(r.stdout) <= MAX_IMG_BYTES:
                        w, h = _png_dims(r.stdout)
                        return ("image_png", r.stdout, w, h)
                return None
            if _has_xclip():
                rt = subprocess.run(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"], capture_output=True, timeout=2, stdin=subprocess.DEVNULL)
                types = (rt.stdout or b"").decode("utf-8", "replace").splitlines()
                if any(t.startswith("text/plain") or t in ("UTF8_STRING", "STRING") for t in types):
                    r = subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, timeout=3, stdin=subprocess.DEVNULL)
                    t = r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
                    if t and len(t) <= MAX_CHARS:
                        return ("text", t, 0, 0)
                if "image/png" in types:
                    r = subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-o"], capture_output=True, timeout=4, stdin=subprocess.DEVNULL)
                    if r.returncode == 0 and r.stdout.startswith(_PNG_MAGIC) and len(r.stdout) <= MAX_IMG_BYTES:
                        w, h = _png_dims(r.stdout)
                        return ("image_png", r.stdout, w, h)
        except Exception:                         # noqa: BLE001
            pass
        return None

    def _seq():
        it = _get_item()
        if not it:
            return 0
        raw = it[1].encode("utf-8", "replace") if it[0] == "text" else it[1]
        return int(hashlib.sha1(raw).hexdigest()[:12], 16)

    def _set_text(text):
        try:
            cmd = ["wl-copy"] if _has_wl() else (["xclip", "-selection", "clipboard"] if _has_xclip() else None)
            if not cmd:
                return False
            r = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=3)
            return r.returncode == 0
        except Exception:                         # noqa: BLE001
            return False

    def _set_png(png_bytes):
        try:
            cmd = ["wl-copy", "-t", "image/png"] if _has_wl() else (["xclip", "-selection", "clipboard", "-t", "image/png"] if _has_xclip() else None)
            if not cmd:
                return False
            r = subprocess.run(cmd, input=png_bytes, capture_output=True, timeout=4)
            return r.returncode == 0
        except Exception:                         # noqa: BLE001
            return False


def seq():
    """剪贴板的变化计数（只用来判断“变没变”）。"""
    with _LOCK:
        try:
            return _seq()
        except Exception:                         # noqa: BLE001
            return 0


def poll(since=None):
    """{seq, kind?, text?, data_b64?, width?, height?, sig?}：仅在剪贴板有变化时返回内容（支持文本与图片）。"""
    with _LOCK:
        if sys.platform in ("win32", "darwin"):
            try:
                s = _seq()
            except Exception:                     # noqa: BLE001
                return {"seq": 0}
            if since is not None and int(since) == s:
                return {"seq": s}
            try:
                it = _get_item()
            except Exception:                     # noqa: BLE001
                it = None
        else:
            try:
                it = _get_item()
            except Exception:                     # noqa: BLE001
                it = None
            raw = (it[1].encode("utf-8", "replace") if it[0] == "text" else it[1]) if it else b""
            s = int(hashlib.sha1(raw).hexdigest()[:12], 16) if raw else 0
            if since is not None and int(since) == s:
                return {"seq": s}
    out = {"seq": s}
    if not it:
        return out
    kind, val, w, h = it
    if kind == "text" and val:
        out["kind"] = "text"
        out["text"] = val
        out["sig"] = _sig_text(val)
    elif kind == "image_png" and val:
        out["kind"] = "image_png"
        out["data_b64"] = base64.b64encode(val).decode("ascii")
        out["width"] = int(w)
        out["height"] = int(h)
        out["sig"] = _sig_bytes(val)
    return out


def set_text(text):
    """写本机剪贴板（纯文本），返回 {ok, seq, sig}。"""
    text = str(text or "")
    if not text or len(text) > MAX_CHARS:
        return {"ok": False, "seq": seq(), "sig": ""}
    with _LOCK:
        try:
            ok = bool(_set_text(text))
        except Exception:                         # noqa: BLE001
            ok = False
        try:
            s = _seq()
        except Exception:                         # noqa: BLE001
            s = 0
    return {"ok": ok, "seq": s, "sig": _sig_text(text) if ok else ""}


def set_image(kind, data_b64, width=0, height=0):
    """写本机剪贴板（图片：支持 image_png 与 image_rgba），返回 {ok, seq, sig}。"""
    if not data_b64:
        return {"ok": False, "seq": seq(), "sig": ""}
    try:
        raw = base64.b64decode(str(data_b64).strip())
    except Exception:                             # noqa: BLE001
        return {"ok": False, "seq": seq(), "sig": ""}
    png = None
    if kind == "image_png":
        if raw.startswith(_PNG_MAGIC) and len(raw) <= MAX_IMG_BYTES:
            png = raw
    elif kind == "image_rgba":
        try:
            png = _rgba_to_png(raw, int(width or 0), int(height or 0))
        except Exception:                         # noqa: BLE001
            png = None
    if not png or len(png) > MAX_IMG_BYTES:
        return {"ok": False, "seq": seq(), "sig": ""}
    with _LOCK:
        try:
            ok = bool(_set_png(png))
        except Exception:                         # noqa: BLE001
            ok = False
        try:
            s = _seq()
        except Exception:                         # noqa: BLE001
            s = 0
    return {"ok": ok, "seq": s, "sig": _sig_bytes(png) if ok else ""}
