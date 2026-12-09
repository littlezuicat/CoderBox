"""WPS 划词修复（通用版）
可见层：把嵌入字体（Type1 / CFF / TrueType / Type0 Identity-H）显示的文字换成字形轮廓（Form XObject），外观不变；
选择层：叠加一层不可见文字（3 Tr），字体为同宽的零面积退化 TrueType 字形，纵向撑满整行，
        词间空白处补不可见 NBSP 字形，使 WPS 的命中测试不再跳行。
无法处理的文字（未嵌入字体、Type3、裁剪模式等）原样保留。
用法: python wpsfix.py 输入.pdf 输出.pdf
"""
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import time

import pymupdf
from fontTools.agl import UV2AGL, toUnicode
from fontTools.cffLib import CFFFontSet
from fontTools.encodings.MacRoman import MacRoman
from fontTools.encodings.StandardEncoding import StandardEncoding
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.basePen import BasePen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.t1Lib import T1Font
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._c_m_a_p import cmap_format_0, cmap_format_4

OV_TOP, OV_BOT = int(os.environ.get("OV_TOP", "1100")), int(os.environ.get("OV_BOT", "-194"))
SP_TOP, SP_BOT = 950, -194
GAP_MIN, GAP_MAX = 0.15, 1.6          # 以 em 计的词间空白范围
SP_FIRST, SP_N, SP_STEP = 33, 94, 12  # 空白字形：代码 33..126，宽度 100,112,...,1216


def fmt(v):
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "", "-") else s


# ---------------- 词法 ----------------
WS = b" \t\r\n\f\x00"
DELIM = b"()<>[]{}/%"
NUM = re.compile(rb"[+-]?(\d+\.?\d*|\.\d+)")


def tokens(s: bytes):
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch in WS:
            i += 1
            continue
        c = s[i:i + 1]
        if c == b"(":
            j, depth = i + 1, 1
            while depth and j < n:
                cj = s[j]
                if cj == 0x5C:
                    j += 2
                    continue
                if cj == 0x28:
                    depth += 1
                elif cj == 0x29:
                    depth -= 1
                j += 1
            yield "str", s[i:j]
            i = j
        elif s[i:i + 2] in (b"<<", b">>"):
            yield "dict", s[i:i + 2]
            i += 2
        elif c == b"<":
            j = s.index(b">", i) + 1
            yield "hex", s[i:j]
            i = j
        elif c in (b"[", b"]", b"{", b"}"):
            yield c.decode(), c
            i += 1
        elif c == b"%":
            while i < n and s[i] not in b"\r\n":
                i += 1
        else:
            j = i + 1 if c == b"/" else i
            while j < n and s[j] not in WS and s[j] not in DELIM:
                j += 1
            t = s[i:j]
            if j == i:  # 落单的 ) 或 > 等
                j = i + 1
                t = s[i:j]
            if c == b"/":
                yield "name", t
            elif NUM.fullmatch(t):
                yield "num", t
            elif t == b"BI":
                m = re.compile(rb"\sID\s").search(s, j)
                k = m.end()
                m2 = re.compile(rb"\sEI(?=[\s/\[<(%]|$)").search(s, k)
                end = m2.end() if m2 else n
                yield "inline", s[i:end]
                i = end
                continue
            else:
                yield "op", t
            i = j


ESC = {b"n": 10, b"r": 13, b"t": 9, b"b": 8, b"f": 12, b"(": 40, b")": 41, b"\\": 92}


def decode_str(raw):
    if raw.startswith(b"<"):
        h = re.sub(rb"\s", b"", raw[1:-1])
        if len(h) % 2:
            h += b"0"
        return bytes.fromhex(h.decode())
    s, out, i = raw[1:-1], bytearray(), 0
    while i < len(s):
        ch = s[i:i + 1]
        if ch == b"\\":
            nx = s[i + 1:i + 2]
            if nx in ESC:
                out.append(ESC[nx]); i += 2
            elif nx.isdigit():
                m = re.match(rb"[0-7]{1,3}", s[i + 1:])
                out.append(int(m.group(0), 8) & 255); i += 1 + len(m.group(0))
            elif nx in (b"\r", b"\n"):
                i += 2
                if nx == b"\r" and s[i:i + 1] == b"\n":
                    i += 1
            else:
                out += nx; i += 2
        else:
            out += ch; i += 1
    return bytes(out)


def enc_str(bs: bytes) -> bytes:
    return b"<" + bs.hex().upper().encode() + b">"


# ---------------- 编码表 ----------------
def _winansi():
    names = [".notdef"] * 256
    for c in range(256):
        try:
            u = bytes([c]).decode("cp1252")
        except UnicodeDecodeError:
            continue
        names[c] = UV2AGL.get(ord(u), ".notdef")
    for c in range(0x20, 0x7F):
        names[c] = UV2AGL.get(c, names[c])
    return names


BASE_ENC = {"StandardEncoding": list(StandardEncoding), "MacRomanEncoding": list(MacRoman),
            "WinAnsiEncoding": _winansi()}


def pdf_obj(doc, t, v):
    if t == "xref":
        return doc.xref_object(int(v.split()[0]), compressed=True)
    return v


def unname(n):
    return re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), n)


def pdf_encoding(doc, fx, builtin):
    t, e = doc.xref_get_key(fx, "Encoding")
    base, diffs = builtin, ""
    if t == "name":
        base = BASE_ENC.get(e[1:], builtin)
    elif t in ("xref", "dict"):
        obj = pdf_obj(doc, t, e)
        m = re.search(r"/BaseEncoding\s*/(\w+)", obj)
        if m:
            base = BASE_ENC.get(m.group(1), base)
        m = re.search(r"/Differences\s*\[(.*?)\]", obj, re.S)
        diffs = m.group(1) if m else ""
    enc = list(base) if base else [".notdef"] * 256
    enc = (enc + [".notdef"] * 256)[:256]
    code = 0
    for tok in re.findall(r"/[^\s/\[\]<>()]*|\d+", diffs):
        if tok[0] == "/":
            if code < 256:
                enc[code] = unname(tok[1:])
            code += 1
        else:
            code = int(tok)
    return enc, bool(diffs) or t == "name" or "BaseEncoding" in (pdf_obj(doc, t, e) if t in ("xref", "dict") else "")


def arr(doc, t, v):
    if t == "xref":
        v = doc.xref_object(int(v.split()[0]), compressed=True)
    return [float(x) for x in re.findall(r"[+-]?(?:\d+\.?\d*|\.\d+)", v)]


# ---------------- 输出路径的 pen ----------------
class PdfPen(BasePen):
    def __init__(self, glyphSet, m):
        super().__init__(glyphSet)
        self.ops, self.m = [], m
        self.xs, self.ys = [], []

    def _p(self, p):
        a, b, c, d, e, f = self.m
        x = (a * p[0] + c * p[1] + e) * 1000
        y = (b * p[0] + d * p[1] + f) * 1000
        self.xs.append(x); self.ys.append(y)
        return f"{fmt(x)} {fmt(y)}"

    def _moveTo(self, p):
        self.ops.append(self._p(p) + " m")

    def _lineTo(self, p):
        self.ops.append(self._p(p) + " l")

    def _curveToOne(self, p1, p2, p3):
        self.ops.append(f"{self._p(p1)} {self._p(p2)} {self._p(p3)} c")

    def _closePath(self):
        self.ops.append("h")

    def _endPath(self):
        pass


def mat_mul(m1, m2):
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return [a1 * a2 + b1 * c2, a1 * b2 + b1 * d2, c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
            e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2]


# ---------------- 字体 ----------------
class FontInfo:
    """kind: simple / cid / type3 / other。
    supported: 能转成轮廓 + 能建叠加字体；width_ok: 至少宽度可知（可原样透传）。"""

    def __init__(self, doc, fx):
        self.doc, self.xref = doc, fx
        self.supported = False
        self.width_ok = False
        self.two_byte = False
        self.reason = ""
        self.used = set()
        self.forms = {}
        self.ov_xref = None
        self.draw = None   # code -> (glyphset, name 或 gid 调用) 由加载器设置
        sub = doc.xref_get_key(fx, "Subtype")[1]
        self.subtype = sub
        try:
            if sub in ("/Type1", "/MMType1", "/TrueType"):
                self._simple_widths()
                self._load_simple()
            elif sub == "/Type3":
                self._simple_widths(type3=True)
                self.reason = "Type3"
            elif sub == "/Type0":
                self._load_cid()
            else:
                self.reason = "subtype " + sub
        except Exception as ex:  # noqa
            self.supported = False
            self.reason = f"加载失败: {type(ex).__name__}: {ex}"[:120]

    # ---- 宽度 ----
    def _simple_widths(self, type3=False):
        d = self.doc
        t, fc = d.xref_get_key(self.xref, "FirstChar")
        t2, w = d.xref_get_key(self.xref, "Widths")
        if t == "null" or t2 == "null":
            self.reason = "无 Widths"
            return
        self.fc = int(float(fc))
        self.widths = arr(d, t2, w)
        self.missing = 0.0
        fdt, fd = d.xref_get_key(self.xref, "FontDescriptor")
        self.fdx = int(fd.split()[0]) if fdt == "xref" else None
        if self.fdx:
            t3, mw = d.xref_get_key(self.fdx, "MissingWidth")
            if t3 in ("int", "float"):
                self.missing = float(mw)
        self.wscale = 1.0
        if type3:
            fm = arr(d, *d.xref_get_key(self.xref, "FontMatrix"))
            self.wscale = fm[0] * 1000
        self.width_ok = True

    def width(self, code):
        if self.two_byte:
            return self.cw.get(code, self.dw)
        k = code - self.fc
        return (self.widths[k] if 0 <= k < len(self.widths) else self.missing) * self.wscale

    def codes(self, bs):
        if self.two_byte:
            return [(bs[i] << 8) | bs[i + 1] for i in range(0, len(bs) - 1, 2)]
        return list(bs)

    # ---- 简单字体 ----
    def _fontfile(self, fdx):
        d = self.doc
        for key in ("FontFile", "FontFile2", "FontFile3"):
            t, v = d.xref_get_key(fdx, key)
            if t == "xref":
                x = int(v.split()[0])
                st = d.xref_get_key(x, "Subtype")[1]
                return key, x, st
        return None, None, None

    def _load_simple(self):
        d = self.doc
        if not self.width_ok or not self.fdx:
            self.reason = self.reason or "无字体描述"
            return
        key, ffx, st = self._fontfile(self.fdx)
        if key is None:
            self.reason = "未嵌入"
            return
        data = d.xref_stream(ffx)
        flags = d.xref_get_key(self.fdx, "Flags")[1]
        symbolic = bool(int(flags) & 4) if flags.isdigit() else False
        if key == "FontFile":
            L1 = int(d.xref_get_key(ffx, "Length1")[1])
            L2 = int(d.xref_get_key(ffx, "Length2")[1])
            if data[:2] == b"\x80\x01":
                pfb = data
            else:
                pfb = (b"\x80\x01" + struct.pack("<I", L1) + data[:L1] + b"\x80\x02" + struct.pack("<I", L2)
                       + data[L1:L1 + L2] + b"\x80\x01" + struct.pack("<I", max(len(data) - L1 - L2, 0))
                       + data[L1 + L2:] + b"\x80\x03")
            fn = os.path.join(tempfile.gettempdir(), f"wpsfix_{os.getpid()}_{self.xref}.pfb")
            with open(fn, "wb") as fh:
                fh.write(pfb)
            f = T1Font(fn)
            f.parse()
            os.remove(fn)
            gs = f.getGlyphSet()
            be = f.font.get("Encoding")
            builtin = BASE_ENC["StandardEncoding"] if isinstance(be, str) or be is None else list(be)
            enc, _ = pdf_encoding(d, self.xref, builtin)
            fm = list(f.font.get("FontMatrix", [0.001, 0, 0, 0.001, 0, 0]))
            self.enc = enc

            def draw(code):
                nm = enc[code]
                if nm == ".notdef" or nm not in gs:
                    return None
                pen = PdfPen(gs, fm)
                gs[nm].draw(pen)
                return pen
            self.draw = draw
        elif key == "FontFile3" and st == "/Type1C":
            cff = CFFFontSet()
            cff.decompile(io.BytesIO(data), None)
            top = cff[cff.fontNames[0]]
            cs = top.CharStrings
            be = getattr(top, "Encoding", "StandardEncoding")
            if isinstance(be, str):
                builtin = BASE_ENC.get(be, BASE_ENC["StandardEncoding"])
            else:
                builtin = list(be)
            enc, _ = pdf_encoding(d, self.xref, builtin)
            fm = list(top.rawDict.get("FontMatrix", [0.001, 0, 0, 0.001, 0, 0]))
            self.enc = enc

            def draw(code):
                nm = enc[code]
                if nm == ".notdef" or nm not in cs:
                    return None
                pen = PdfPen(None, fm)
                cs[nm].draw(pen)
                return pen
            self.draw = draw
        elif key in ("FontFile2", "FontFile3"):
            tt = TTFont(io.BytesIO(data), lazy=False)
            gs = tt.getGlyphSet()
            order = tt.getGlyphOrder()
            upem = tt["head"].unitsPerEm
            if "CFF " in tt:
                top = tt["CFF "].cff[0]
                fm = list(top.rawDict.get("FontMatrix", [1 / upem, 0, 0, 1 / upem, 0, 0]))
            else:
                fm = [1 / upem, 0, 0, 1 / upem, 0, 0]
            cmaps = {}
            if "cmap" in tt:
                for tb in tt["cmap"].tables:
                    cmaps.setdefault((tb.platformID, tb.platEncID), tb.cmap)
            has_enc = d.xref_get_key(self.xref, "Encoding")[0] != "null"
            enc, _ = pdf_encoding(d, self.xref, BASE_ENC["StandardEncoding"])
            self.enc = enc if has_enc or not symbolic else None
            mac_index = {n: i for i, n in enumerate(MacRoman)}

            def gname(code):
                if (not symbolic or has_enc) and self.enc:
                    nm = self.enc[code]
                    u = toUnicode(nm) if nm != ".notdef" else ""
                    if len(u) == 1 and (3, 1) in cmaps and ord(u) in cmaps[(3, 1)]:
                        return cmaps[(3, 1)][ord(u)]
                    if (1, 0) in cmaps and nm in mac_index and mac_index[nm] in cmaps[(1, 0)]:
                        return cmaps[(1, 0)][mac_index[nm]]
                    if nm in gs and nm != ".notdef":
                        return nm
                for k in ((3, 0), (3, 1)):
                    if k in cmaps:
                        for c in (0xF000 + code, code):
                            if c in cmaps[k]:
                                return cmaps[k][c]
                if (1, 0) in cmaps and code in cmaps[(1, 0)]:
                    return cmaps[(1, 0)][code]
                return None

            def draw(code):
                nm = gname(code)
                if nm is None or nm not in gs or nm == ".notdef":
                    return None
                pen = PdfPen(gs, fm)
                gs[nm].draw(pen)
                return pen
            self.draw = draw
        else:
            self.reason = f"字体文件 {key} {st}"
            return
        self.supported = True

    # ---- Type0 ----
    def _load_cid(self):
        d = self.doc
        t, e = d.xref_get_key(self.xref, "Encoding")
        if e not in ("/Identity-H",):
            self.reason = "Type0 编码 " + e
            return
        self.two_byte = True
        dfx = int(re.findall(r"(\d+) 0 R", pdf_obj(d, *d.xref_get_key(self.xref, "DescendantFonts")))[0])
        self.dfx = dfx
        dt, dw = d.xref_get_key(dfx, "DW")
        self.dw = float(dw) if dt in ("int", "float") else 1000.0
        self.cw = {}
        wt, wv = d.xref_get_key(dfx, "W")
        self.w_raw = pdf_obj(d, wt, wv) if wt != "null" else "[]"
        toks = re.findall(r"\[|\]|[+-]?(?:\d+\.?\d*|\.\d+)", self.w_raw)[1:-1] if wt != "null" else []
        i = 0
        while i < len(toks):
            c1 = int(float(toks[i]))
            if toks[i + 1] == "[":
                j = i + 2
                k = c1
                while toks[j] != "]":
                    self.cw[k] = float(toks[j]); k += 1; j += 1
                i = j + 1
            else:
                c2 = int(float(toks[i + 1])); w = float(toks[i + 2])
                for k in range(c1, c2 + 1):
                    self.cw[k] = w
                i += 3
        self.width_ok = True
        fdx = int(d.xref_get_key(dfx, "FontDescriptor")[1].split()[0])
        key, ffx, st = self._fontfile(fdx)
        if key is None:
            self.reason = "CID 未嵌入"
            return
        data = d.xref_stream(ffx)
        dsub = d.xref_get_key(dfx, "Subtype")[1]
        if key == "FontFile2" or (key == "FontFile3" and st == "/OpenType"):
            tt = TTFont(io.BytesIO(data), lazy=False)
            gs = tt.getGlyphSet()
            order = tt.getGlyphOrder()
            upem = tt["head"].unitsPerEm
            c2g = None
            ct, cv = d.xref_get_key(dfx, "CIDToGIDMap")
            if ct == "xref":
                raw = d.xref_stream(int(cv.split()[0]))
                c2g = raw
            if "CFF " in tt:
                top = tt["CFF "].cff[0]
                fm = list(top.rawDict.get("FontMatrix", [1 / upem, 0, 0, 1 / upem, 0, 0]))
            else:
                fm = [1 / upem, 0, 0, 1 / upem, 0, 0]

            def draw(cid):
                gid = cid
                if c2g is not None:
                    if 2 * cid + 1 >= len(c2g):
                        return None
                    gid = (c2g[2 * cid] << 8) | c2g[2 * cid + 1]
                if gid <= 0 or gid >= len(order):
                    return None
                pen = PdfPen(gs, fm)
                gs[order[gid]].draw(pen)
                return pen
            self.draw = draw
        elif key == "FontFile3" and st in ("/CIDFontType0C", "/Type1C"):
            cff = CFFFontSet()
            cff.decompile(io.BytesIO(data), None)
            top = cff[cff.fontNames[0]]
            cs = top.CharStrings
            cidkeyed = hasattr(top, "ROS")
            charset = top.charset
            tm = list(top.rawDict.get("FontMatrix", [0.001, 0, 0, 0.001, 0, 0]))

            def draw(cid):
                nm = f"cid{cid:05d}" if cidkeyed else (charset[cid] if cid < len(charset) else None)
                if nm is None or nm not in cs or cid == 0:
                    return None
                fm = tm
                if cidkeyed and hasattr(top, "FDArray"):
                    fdi = top.FDSelect[charset.index(nm)] if hasattr(top, "FDSelect") else 0
                    fdm = top.FDArray[fdi].rawDict.get("FontMatrix")
                    if fdm:
                        fm = mat_mul(list(fdm), tm if "FontMatrix" in top.rawDict else [1, 0, 0, 1, 0, 0])
                pen = PdfPen(None, fm)
                cs[nm].draw(pen)
                return pen
            self.draw = draw
        else:
            self.reason = f"CID 字体文件 {key} {st} {dsub}"
            return
        self.supported = True

    # ---- 字形 Form ----
    def form(self, code):
        """返回 Form xref；空字形返回 0；出错抛异常。"""
        if code in self.forms:
            return self.forms[code]
        pen = self.draw(code)
        if pen is None or not pen.ops:
            self.forms[code] = 0
            return 0
        body = ("\n".join(pen.ops) + "\nf").encode()
        bbox = f"{min(pen.xs) - 5:.0f} {min(pen.ys) - 5:.0f} {max(pen.xs) + 5:.0f} {max(pen.ys) + 5:.0f}"
        x = self.doc.get_new_xref()
        self.doc.update_object(x, f"<</Type/XObject/Subtype/Form/BBox[{bbox}]/Resources<<>>>>")
        self.doc.update_stream(x, body, new=True)
        self.forms[code] = x
        return x

    # ---- 叠加字体 ----
    def overlay_xref(self):
        if self.ov_xref is None:
            self.ov_xref = self.doc.get_new_xref()
            self.doc.update_object(self.ov_xref, "<<>>")
        return self.ov_xref

    def tounicode_fallback(self):
        """原字体没有 ToUnicode 时，按编码字形名生成。"""
        if self.two_byte or not getattr(self, "enc", None):
            return None
        pairs = []
        for c in range(self.fc, self.fc + len(self.widths)):
            nm = self.enc[c]
            u = toUnicode(nm) if nm != ".notdef" else ""
            if u:
                pairs.append(b"<%02X> <%s>" % (c, u.encode("utf-16-be").hex().upper().encode()))
        if not pairs:
            return None
        blocks = b"".join(b"%d beginbfchar " % len(pairs[k:k + 100]) + b" ".join(pairs[k:k + 100]) + b" endbfchar "
                          for k in range(0, len(pairs), 100))
        cm = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
              b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def "
              b"/CMapName /GenUCS def /CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange "
              + blocks + b"endcmap CMapName currentdict /CMap defineresource pop end end")
        return new_stream(self.doc, cm)

    def build_overlay(self):
        d = self.doc
        if self.ov_xref is None:
            return
        tt, tou = d.xref_get_key(self.xref, "ToUnicode")
        if tt != "xref":
            x = self.tounicode_fallback()
            tou = f"{x} 0 R" if x else None
        if self.two_byte:
            maxcid = max(self.used) if self.used else 0
            ttf = build_ttf({c: self.width(c) for c in self.used}, maxcid + 1, symbolic=False, cid=True)
            ff2 = new_stream(d, ttf)
            d.xref_set_key(ff2, "Length1", str(len(ttf)))
            desc = d.get_new_xref()
            d.update_object(desc, (f"<</Type/FontDescriptor/FontName/OverlayCID{self.xref}/Flags 4"
                                   f"/FontBBox[0 {OV_BOT} 1000 {OV_TOP}]/ItalicAngle 0/Ascent {OV_TOP}/Descent {OV_BOT}"
                                   f"/CapHeight {OV_TOP}/StemV 80/FontFile2 {ff2} 0 R>>"))
            cf = d.get_new_xref()
            d.update_object(cf, (f"<</Type/Font/Subtype/CIDFontType2/BaseFont/OverlayCID{self.xref}"
                                 f"/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>"
                                 f"/FontDescriptor {desc} 0 R/DW {fmt(self.dw)}/W {self.w_raw}/CIDToGIDMap/Identity>>"))
            d.update_object(self.ov_xref, (f"<</Type/Font/Subtype/Type0/BaseFont/OverlayCID{self.xref}"
                                           f"/Encoding/Identity-H/DescendantFonts[{cf} 0 R]"
                                           + (f"/ToUnicode {tou}" if tou else "") + ">>"))
        else:
            n = len(self.widths)
            ttf = build_ttf({self.fc + i: self.width(self.fc + i) for i in range(n)}, None, symbolic=True)
            ff2 = new_stream(d, ttf)
            d.xref_set_key(ff2, "Length1", str(len(ttf)))
            desc = d.get_new_xref()
            d.update_object(desc, (f"<</Type/FontDescriptor/FontName/OverlayTT{self.xref}/Flags 4"
                                   f"/FontBBox[0 {OV_BOT} 1000 {OV_TOP}]/ItalicAngle 0/Ascent {OV_TOP}/Descent {OV_BOT}"
                                   f"/CapHeight {OV_TOP}/StemV 80/FontFile2 {ff2} 0 R>>"))
            ws = " ".join(fmt(self.width(self.fc + i)) for i in range(n))
            d.update_object(self.ov_xref, (f"<</Type/Font/Subtype/TrueType/BaseFont/OverlayTT{self.xref}"
                                           f"/FirstChar {self.fc}/LastChar {self.fc + n - 1}/Widths[{ws}]"
                                           f"/FontDescriptor {desc} 0 R" + (f"/ToUnicode {tou}" if tou else "") + ">>"))


def new_stream(d, data: bytes) -> int:
    x = d.get_new_xref()
    d.update_object(x, "<<>>")
    d.update_stream(x, data, new=True)
    return x


def degenerate(w, top, bot):
    p = TTGlyphPen(None)
    w = max(int(round(w)), 1)
    p.moveTo((0, bot)); p.lineTo((w, top)); p.lineTo((0, bot)); p.closePath()
    p.moveTo((0, top)); p.lineTo((w, bot)); p.lineTo((0, top)); p.closePath()
    return p.glyph()


def build_ttf(code_widths, nglyphs, symbolic=True, cid=False, top=OV_TOP, bot=OV_BOT, family="OverlayTT"):
    fb = FontBuilder(1000, isTTF=True)
    if cid:
        names = [".notdef"] + [f"g{i}" for i in range(1, nglyphs)]
        fb.setupGlyphOrder(names)
        glyphs = {nm: TTGlyphPen(None).glyph() for nm in names}
        hmtx = {nm: (0, 0) for nm in names}
        for c, w in code_widths.items():
            if 0 < c < nglyphs:
                glyphs[names[c]] = degenerate(w, top, bot)
                hmtx[names[c]] = (max(int(round(w)), 1), 0)
        cmap = {}
    else:
        codes = sorted(code_widths)
        names = [".notdef"] + [f"c{c}" for c in codes]
        fb.setupGlyphOrder(names)
        glyphs = {".notdef": TTGlyphPen(None).glyph()}
        hmtx = {".notdef": (0, 0)}
        for c in codes:
            glyphs[f"c{c}"] = degenerate(code_widths[c], top, bot)
            hmtx[f"c{c}"] = (max(int(round(code_widths[c])), 1), 0)
        cmap = {c: f"c{c}" for c in codes}
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(hmtx)
    fb.setupHorizontalHeader(ascent=top, descent=bot)
    fb.setupCharacterMap(cmap)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=top, sTypoDescender=bot, usWinAscent=top, usWinDescent=-bot)
    fb.setupPost()
    if symbolic and cmap:
        cm = fb.font["cmap"]
        t30 = cmap_format_4(4); t30.platformID, t30.platEncID, t30.language = 3, 0, 0
        t30.cmap = {0xF000 + c: g for c, g in cmap.items() if c < 256}
        t10 = cmap_format_0(0); t10.platformID, t10.platEncID, t10.language = 1, 0, 0
        t10.cmap = {c: g for c, g in cmap.items() if c < 256 and fb.font.getGlyphID(g) < 256}
        cm.tables += [t30, t10]
    buf = io.BytesIO()
    fb.save(buf)
    return buf.getvalue()


# ---------------- 资源 ----------------
def res_holder(doc, page, sub):
    t, r = doc.xref_get_key(page.xref, "Resources")
    if t == "null":
        par = page.xref
        while True:
            t2, p = doc.xref_get_key(par, "Parent")
            if t2 != "xref":
                break
            par = int(p.split()[0])
            t, r = doc.xref_get_key(par, "Resources")
            if t != "null":
                break
        doc.xref_set_key(page.xref, "Resources", r if t != "null" else "<<>>")
        t, r = doc.xref_get_key(page.xref, "Resources")
    holder, path = (int(r.split()[0]), sub) if t == "xref" else (page.xref, "Resources/" + sub)
    t2, f = doc.xref_get_key(holder, path)
    if t2 == "xref":
        holder, path = int(f.split()[0]), ""
    elif t2 == "null":
        doc.xref_set_key(holder, path, "<<>>")
    return holder, path


# ---------------- 主处理 ----------------
class Ctx:
    def __init__(self, doc):
        self.doc = doc
        self.fonts = {}
        self.stats = dict(conv=0, passthru=0, raw_blocks=0, fillers=0, reasons={})
        self.sp_xref = None

    def font(self, fx):
        if fx not in self.fonts:
            self.fonts[fx] = FontInfo(self.doc, fx)
        return self.fonts[fx]

    def spacer(self):
        if self.sp_xref is None:
            d = self.doc
            ws = [100 + SP_STEP * k for k in range(SP_N)]
            ttf = build_ttf({SP_FIRST + k: ws[k] for k in range(SP_N)}, None, True, top=SP_TOP, bot=SP_BOT,
                            family="SpaceFillTT")
            ff2 = new_stream(d, ttf)
            d.xref_set_key(ff2, "Length1", str(len(ttf)))
            desc = d.get_new_xref()
            d.update_object(desc, (f"<</Type/FontDescriptor/FontName/SpaceFillTT/Flags 4/FontBBox[0 {SP_BOT} 1000 {SP_TOP}]"
                                   f"/ItalicAngle 0/Ascent {SP_TOP}/Descent {SP_BOT}/CapHeight {SP_TOP}/StemV 80"
                                   f"/FontFile2 {ff2} 0 R>>"))
            chars = [b"<%02X> <00A0>" % (SP_FIRST + k) for k in range(SP_N)]
            blocks = b"".join(b"%d beginbfchar " % len(chars[k:k + 100]) + b" ".join(chars[k:k + 100]) + b" endbfchar "
                              for k in range(0, len(chars), 100))
            tou = new_stream(d, b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
                                b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def "
                                b"/CMapName /SpaceUCS def /CMapType 2 def 1 begincodespacerange <00> <FF> endcodespacerange "
                             + blocks + b"endcmap CMapName currentdict /CMap defineresource pop end end")
            self.sp_xref = d.get_new_xref()
            d.update_object(self.sp_xref, (
                f"<</Type/Font/Subtype/TrueType/BaseFont/SpaceFillTT/FirstChar {SP_FIRST}/LastChar {SP_FIRST + SP_N - 1}"
                f"/Widths[{' '.join(map(str, ws))}]/FontDescriptor {desc} 0 R/ToUnicode {tou} 0 R>>"))
        return self.sp_xref


TEXT_STATE = {b"Tc", b"Tw", b"Tz", b"TL", b"Tf", b"Tr", b"Ts"}
MARKED = {b"BDC", b"BMC", b"EMC"}


class GState:
    __slots__ = ("ctm", "font", "size", "tc", "tw", "th", "tl", "tr", "rise")

    def __init__(self):
        self.ctm = [1, 0, 0, 1, 0, 0]
        self.font = None; self.size = 0.0
        self.tc = self.tw = self.tl = self.rise = 0.0
        self.th = 1.0; self.tr = 0

    def copy(self):
        g = GState()
        for k in self.__slots__:
            v = getattr(self, k)
            setattr(g, k, list(v) if isinstance(v, list) else v)
        return g


def process_page(ctx, page):
    doc = ctx.doc
    xs = page.get_contents()
    if not xs:
        return
    stream = b"\n".join(doc.xref_stream(x) for x in xs)
    toks = list(tokens(stream))
    fonts = {}
    for fx, ext, typ, base, rname, enc, refr, *_ in page.get_fonts(full=True):
        if fx > 0 and refr == 0:
            fonts[rname.encode()] = ctx.font(fx)
    fh, fp = res_holder(doc, page, "Font")
    xh, xp = res_holder(doc, page, "XObject")
    reg_f, reg_x = {}, {}

    def font_res(xref, prefix):
        if xref not in reg_f:
            nm = f"{prefix}{xref}"
            doc.xref_set_key(fh, (fp + "/" if fp else "") + nm, f"{xref} 0 R")
            reg_f[xref] = nm.encode()
        return reg_f[xref]

    def form_res(xref):
        if xref not in reg_x:
            nm = f"Gp{xref}"
            doc.xref_set_key(xh, (xp + "/" if xp else "") + nm, f"{xref} 0 R")
            reg_x[xref] = nm.encode()
        return reg_x[xref]

    vis, ov = bytearray(), bytearray()
    gs = GState()
    gstack = []
    st = ctx.stats
    prev = None   # 上一段叠加文字的结束状态

    def set_text_state(g, op, args):
        if op == b"Tf" and len(args) >= 2:
            g.font = args[-2][1][1:]; g.size = float(args[-1][1])
        elif op == b"Tc" and args:
            g.tc = float(args[-1][1])
        elif op == b"Tw" and args:
            g.tw = float(args[-1][1])
        elif op == b"Tz" and args:
            g.th = float(args[-1][1]) / 100
        elif op == b"TL" and args:
            g.tl = float(args[-1][1])
        elif op == b"Tr" and args:
            g.tr = int(float(args[-1][1]))
        elif op == b"Ts" and args:
            g.rise = float(args[-1][1])

    def join(args, op):
        return b" ".join(r for k, r in args) + (b" " if args else b"") + op + b"\n"

    def marked(args, op):
        """标记内容：叠加层原样保留（带 ActualText），可见层去掉 ActualText 以免重复提取。"""
        line = join(args, op)
        if op == b"BDC" and any(k == "name" and r == b"/ActualText" for k, r in args):
            tag = args[0][1] if args and args[0][0] == "name" else b"/Span"
            return tag + b" BMC\n", line
        return line, line

    n = len(toks)
    i = 0
    operands = []
    while i < n:
        kind, raw = toks[i]
        if kind == "inline":
            vis += raw + b"\n"
            i += 1
            continue
        if kind != "op":
            operands.append((kind, raw))
            i += 1
            continue
        op = raw
        if op == b"BT":
            j = i + 1
            while j < n and toks[j] != ("op", b"ET"):
                j += 1
            block = toks[i + 1:j]
            # 是否整块原样透传
            used_fonts = {r[1:] for k, r in block if k == "name"}
            tr_vals = [gs.tr]
            names_in_tf = []
            for bi in range(len(block)):
                k, r = block[bi]
                if k == "op" and r == b"Tr" and bi > 0 and block[bi - 1][0] == "num":
                    tr_vals.append(int(float(block[bi - 1][1])))
                if k == "op" and r == b"Tf" and bi > 1:
                    names_in_tf.append(block[bi - 2][1][1:])
            has_show = any(k == "op" and r in (b"Tj", b"TJ", b"'", b'"') for k, r in block)
            check_fonts = set(names_in_tf) | ({gs.font} if gs.font else set())
            bad = [nm for nm in check_fonts if nm not in fonts or not fonts[nm].width_ok]
            if has_show and (any(t >= 4 for t in tr_vals) or bad):
                st["raw_blocks"] += 1
                why = "裁剪模式文字" if any(t >= 4 for t in tr_vals) else "宽度未知字体 " + ",".join(x.decode() for x in bad)
                st["reasons"][why] = st["reasons"].get(why, 0) + 1
                vis += b"BT\n" + b" ".join(r for k, r in block) + b"\nET\n"
                ops_args = []
                for k, r in block:
                    if k == "op":
                        if r in TEXT_STATE:
                            set_text_state(gs, r, ops_args)
                        ops_args = []
                    else:
                        ops_args.append((k, r))
                prev = None
                i = j + 1
                operands = []
                continue
            # ---- 逐操作解释 ----
            tm = [1, 0, 0, 1, 0, 0]
            tlm = [1, 0, 0, 1, 0, 0]
            ovs = {"open": False, "font": None, "size": None, "tc": None, "tw": None, "th": None, "rise": None}

            def ov_begin():
                if not ovs["open"]:
                    ov.extend(b"BT 3 Tr\n")
                    ovs.update(open=True, font=None, size=None, tc=None, tw=None, th=None, rise=None)

            def ov_state(fname, size, tc, tw, th, rise):
                if (fname, size) != (ovs["font"], ovs["size"]):
                    ov.extend(b"/%s %s Tf " % (fname, fmt(size).encode())); ovs["font"], ovs["size"] = fname, size
                if tc != ovs["tc"]:
                    ov.extend(b"%s Tc " % fmt(tc).encode()); ovs["tc"] = tc
                if tw != ovs["tw"]:
                    ov.extend(b"%s Tw " % fmt(tw).encode()); ovs["tw"] = tw
                if th != ovs["th"]:
                    ov.extend(b"%s Tz " % fmt(th * 100).encode()); ovs["th"] = th
                if rise != ovs["rise"]:
                    ov.extend(b"%s Ts " % fmt(rise).encode()); ovs["rise"] = rise

            def tm_bytes(m):
                return (" ".join(fmt(v) if k < 4 else "%.4f" % v for k, v in enumerate(m)) + " Tm ").encode()

            def show(raw_s):
                nonlocal tm, prev
                f = fonts.get(gs.font)
                bs = decode_str(raw_s)
                codes = f.codes(bs)
                ok = f.supported and gs.tr in (0, 3)
                forms = []
                if ok:
                    try:
                        if gs.tr == 0:
                            forms = [f.form(c) for c in codes]
                    except Exception as ex:  # noqa
                        ok = False
                        why = f"字形出错 {type(ex).__name__}"
                        st["reasons"][why] = st["reasons"].get(why, 0) + 1
                start = list(tm)
                size, th = gs.size, gs.th

                def adv(c):
                    nonlocal tm
                    w = f.width(c)
                    tx = (w / 1000.0 * size + gs.tc + (gs.tw if (not f.two_byte and c == 32) else 0.0)) * th
                    tm = [tm[0], tm[1], tm[2], tm[3], tm[0] * tx + tm[4], tm[1] * tx + tm[5]]

                if not ok:
                    if not f.supported:
                        why = f"字体不支持 {f.reason}"
                    else:
                        why = f"渲染模式 {gs.tr}"
                    st["reasons"][why] = st["reasons"].get(why, 0) + len(codes)
                    vis.extend(b"BT /%s %s Tf %d Tr %s Tc %s Tw %s Tz %s Ts " % (
                        gs.font, fmt(size).encode(), gs.tr, fmt(gs.tc).encode(), fmt(gs.tw).encode(),
                        fmt(th * 100).encode(), fmt(gs.rise).encode()) + tm_bytes(start) + raw_s + b" Tj ET\n")
                    for c in codes:
                        adv(c)
                    st["passthru"] += len(codes)
                    prev = None
                    return
                # 叠加层
                ov_begin()
                if prev is not None and prev["ctm"] == gs.ctm and start[1] == 0 and start[2] == 0 and start[0] > 0 \
                        and prev["m"] == start[:4] and prev["rise"] == gs.rise:
                    pe = prev["end"]
                    em = prev["size"] * prev["th"]
                    dy = abs(start[5] - pe[5])
                    gap = (start[4] - pe[4]) / start[0]
                    if dy < 0.02 * em * abs(start[3]) and em > 0 and GAP_MIN * em <= gap <= GAP_MAX * em:
                        k = gap * 1000.0 / em
                        pieces = max(1, math.ceil(k / (100 + SP_STEP * (SP_N - 1))))
                        each = k / pieces
                        idx = max(0, min(SP_N - 1, int((each - 100) // SP_STEP)))
                        sp = font_res(ctx.spacer(), "WSP")
                        ov_state(sp, prev["size"], 0.0, 0.0, prev["th"], gs.rise)
                        ov.extend(tm_bytes(pe) + enc_str(bytes([SP_FIRST + idx]) * pieces) + b" Tj\n")
                        st["fillers"] += 1
                f.used.update(codes)
                oname = font_res(f.overlay_xref(), "WOV")
                ov_state(oname, size, gs.tc, gs.tw, th, gs.rise)
                ov.extend(tm_bytes(start) + enc_str(bs) + b" Tj\n")
                # 可见层
                s = size / 1000.0
                for c, fxr in zip(codes, forms or [0] * len(codes)):
                    if fxr:
                        a = s * th * tm[0]; b = s * th * tm[1]; cc = s * tm[2]; dd = s * tm[3]
                        e = tm[4] + gs.rise * tm[2]; ff = tm[5] + gs.rise * tm[3]
                        vis.extend(b"q %s %s %s %s %.4f %.4f cm /%s Do Q\n" % (
                            fmt(a).encode(), fmt(b).encode(), fmt(cc).encode(), fmt(dd).encode(), e, ff, form_res(fxr)))
                    adv(c)
                st["conv"] += len(codes)
                prev = {"ctm": list(gs.ctm), "end": list(tm), "m": tm[:4], "size": size, "th": th, "rise": gs.rise}

            args = []
            for k, r in block:
                if k != "op":
                    args.append((k, r))
                    continue
                o = r
                if o in TEXT_STATE:
                    set_text_state(gs, o, args)
                elif o == b"Td" and len(args) >= 2:
                    tx, ty = float(args[-2][1]), float(args[-1][1])
                    tlm = [tlm[0], tlm[1], tlm[2], tlm[3], tx * tlm[0] + ty * tlm[2] + tlm[4],
                           tx * tlm[1] + ty * tlm[3] + tlm[5]]
                    tm = list(tlm)
                elif o == b"TD" and len(args) >= 2:
                    tx, ty = float(args[-2][1]), float(args[-1][1]); gs.tl = -ty
                    tlm = [tlm[0], tlm[1], tlm[2], tlm[3], tx * tlm[0] + ty * tlm[2] + tlm[4],
                           tx * tlm[1] + ty * tlm[3] + tlm[5]]
                    tm = list(tlm)
                elif o == b"Tm" and len(args) >= 6:
                    tlm = [float(a[1]) for a in args[-6:]]; tm = list(tlm)
                elif o == b"T*":
                    tlm = [tlm[0], tlm[1], tlm[2], tlm[3], -gs.tl * tlm[2] + tlm[4], -gs.tl * tlm[3] + tlm[5]]
                    tm = list(tlm)
                elif o == b"Tj" and args:
                    show(args[-1][1])
                elif o == b"'" and args:
                    tlm = [tlm[0], tlm[1], tlm[2], tlm[3], -gs.tl * tlm[2] + tlm[4], -gs.tl * tlm[3] + tlm[5]]
                    tm = list(tlm)
                    show(args[-1][1])
                elif o == b'"' and len(args) >= 3:
                    gs.tw = float(args[-3][1]); gs.tc = float(args[-2][1])
                    tlm = [tlm[0], tlm[1], tlm[2], tlm[3], -gs.tl * tlm[2] + tlm[4], -gs.tl * tlm[3] + tlm[5]]
                    tm = list(tlm)
                    show(args[-1][1])
                elif o in MARKED:
                    v, o2 = marked(args, o)
                    vis.extend(v)
                    ov_begin()
                    ov.extend(o2)
                elif o == b"TJ":
                    for ka, ra in args:
                        if ka in ("str", "hex"):
                            show(ra)
                        elif ka == "num":
                            tx = -float(ra) / 1000.0 * gs.size * gs.th
                            tm = [tm[0], tm[1], tm[2], tm[3], tm[0] * tx + tm[4], tm[1] * tx + tm[5]]
                else:
                    vis.extend(join(args, o))
                args = []
            if ovs["open"]:
                ov.extend(b"ET\n")
            i = j + 1
            operands = []
            continue
        # BT 之外
        args = operands
        operands = []
        if op == b"q":
            gstack.append(gs.copy())
            vis += b"q\n"; ov += b"q\n"
        elif op == b"Q":
            if gstack:
                gs = gstack.pop()
            vis += b"Q\n"; ov += b"Q\n"
        elif op == b"cm" and len(args) >= 6:
            m = [float(a[1]) for a in args[-6:]]
            gs.ctm = mat_mul(m, gs.ctm)
            line = join(args, op)
            vis += line; ov += line
        elif op in MARKED:
            v, o2 = marked(args, op)
            vis += v; ov += o2
        else:
            if op in TEXT_STATE:
                set_text_state(gs, op, args)
            vis += join(args, op)
        i += 1
    newc = b"q\n" + bytes(vis) + b"\nQ\nq\n" + bytes(ov) + b"\nQ\n"
    nx = new_stream(doc, newc)
    doc.xref_set_key(page.xref, "Contents", f"{nx} 0 R")


def main(src, dst):
    t0 = time.time()
    doc = pymupdf.open(src)
    ctx = Ctx(doc)
    errors = []
    for page in doc:
        try:
            process_page(ctx, page)
        except Exception as ex:  # noqa
            import traceback
            errors.append(f"p{page.number + 1}: {type(ex).__name__}: {ex}")
            traceback.print_exc()
    for f in ctx.fonts.values():
        f.build_overlay()
    doc.save(dst, garbage=3, deflate=True)
    st = ctx.stats
    tot = st["conv"] + st["passthru"]
    res = dict(file=os.path.basename(src), pages=doc.page_count, conv=st["conv"], passthru=st["passthru"],
               coverage=round(st["conv"] / tot * 100, 2) if tot else None, raw_blocks=st["raw_blocks"],
               fillers=st["fillers"], reasons=dict(sorted(st["reasons"].items(), key=lambda kv: -kv[1])[:8]),
               errors=errors, seconds=round(time.time() - t0, 1),
               size_mb=(round(os.path.getsize(src) / 1e6, 2), round(os.path.getsize(dst) / 1e6, 2)))
    print(json.dumps(res, ensure_ascii=False))
    return res


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
