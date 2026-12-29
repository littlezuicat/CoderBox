# -*- coding: utf-8 -*-
"""PDF 划词修复（输出新文件）：封装 wpsfix.py。

- 保持 wpsfix.py 独立完整，后续替换新版脚本时直接覆盖 core/wpsfix.py 即可。
- 只读打开源 PDF（即使正被 WPS 打开也能正常读取），先写同目录临时文件并校验页数，再原子落盘为 `<原名>_划词修复.pdf`。
- 自动检测字体资源里是否已有 WOV*（已修复过则跳过，避免重复处理）。
"""
import contextlib
import errno
import gc
import io
import logging
import os
import re
import threading
import time
import uuid

import pymupdf

from majing.core import wpsfix

log = logging.getLogger("majing.pdffix")

PDF_EXTS = {".pdf"}
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
LOCK = threading.RLock()          # pymupdf 不能几个线程同时用：手动修复、后台自动修复、PPT 渲染都拿它


class Cancelled(Exception):
    pass


def is_fixed_doc(doc):
    """检测 PDF 是否已经过划词修复（任意页的字体资源名以 WOV 开头，或基字体为 OverlayTT/OverlayCID）。"""
    for page in doc:
        for f in page.get_fonts(full=True):
            rname = str(f[4] or "").lstrip("/")
            base = str(f[3] or "").lstrip("/")
            if rname.startswith("WOV") or base.startswith(("OverlayTT", "OverlayCID")):
                return True
    return False


def inspect_pdf(path):
    """快速检查单个 PDF：页数、是否已修复过、是否加密。"""
    if not path or not os.path.isfile(path):
        return {"ok": False, "error": "找不到文件"}
    try:
        with LOCK, pymupdf.open(path) as doc:
            if doc.needs_pass:
                return {"ok": True, "pages": 0, "fixed": False, "encrypted": True}
            return {"ok": True, "pages": doc.page_count, "fixed": is_fixed_doc(doc), "encrypted": False}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "error": "无法读取 PDF：%s" % (str(e) or e.__class__.__name__)}


# 只改英文论文（用户定的）。论文的几样特征：标题要在行首才算（正文里提到 abstract 不算）；LaTeX 小型大写抽出来常是 “A BSTRACT”
_ABSTRACT = re.compile(r"^[ \t]*a[ \t]?bstract\b", re.I | re.M)
_REFERENCES = re.compile(r"^[ \t]*(?:(?:\d+|[ivx]+)[ \t.、]+)?(?:r[ \t]?eferences?|b[ \t]?ibliography)[ \t]*[:：]?[ \t]*$", re.I | re.M)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")        # 汉字、假名、谚文
_WORD = re.compile(r"[A-Za-z]{2,}")
_ARXIV = re.compile(r"arxiv[ \t]*:[ \t]*\d{4}\.\d{4,5}", re.I)
_DOI = re.compile(r"\b10\.\d{4,9}/[^\s]+")


def mostly_english(doc):
    """正文以英文为主。抽几页看（开头三页加中段）：中文学位论文前面常有英文摘要，只看开头不准。
    夹几个中文名字、例句的英文论文算英文。"""
    n = doc.page_count
    text = "".join(doc[i].get_text() for i in sorted({0, 1, 2, n // 2, n * 3 // 4} & set(range(n))))
    words, cjk = len(_WORD.findall(text)), len(_CJK.findall(text))
    return words > 0 and cjk < (cjk + words) * 0.2


def looks_like_paper(doc):
    """认得出是论文才返回 True，拿不准的一律算不是：这是“要不要动别人的文件”的把关。
    出版社下载的论文常带数字签名，照改（用户定的；修完那份签名失效，原件有备份）；发票、合同靠这里挡住。

    竖版、至少两页，并且：有参考文献一节，同时开头有摘要、DOI 或 arXiv 号；或者开头同时有摘要和 arXiv 号。
    发票、合同、简历、幻灯片、说明书这些过不了。
    """
    n = doc.page_count
    if n < 2:
        return False
    if sum(doc[i].rect.width > doc[i].rect.height for i in range(min(n, 5))) * 2 > min(n, 5):
        return False                                         # 横版的多半是幻灯片
    head = "\n".join(doc[i].get_text() for i in range(min(n, 3)))
    abstract, arxiv = bool(_ABSTRACT.search(head)), bool(_ARXIV.search(head))
    if abstract and arxiv:
        return True
    if not (abstract or arxiv or _DOI.search(head)):
        return False
    return any(_REFERENCES.search(doc[i].get_text()) for i in range(n - 1, max(-1, n - 80), -1))


def leave_alone(path):
    """后台自动替换原件前的把关。返回不该改的原因，可以改返回空串。打不开就抛异常。"""
    with LOCK, pymupdf.open(path) as doc:
        if doc.needs_pass or (doc.metadata or {}).get("encryption"):
            return "加密"
        if doc.is_repaired:
            return "文件不完整或已损坏"
        if not mostly_english(doc):
            return "不是英文论文"
        if not looks_like_paper(doc):
            return "不像论文"
    return ""


def friendly_error(e):
    """把系统异常翻译成人话。"""
    n = getattr(e, "errno", None)
    w = getattr(e, "winerror", None)
    if n == errno.ENOSPC or w == 112:
        return "磁盘空间不够，无法保存。"
    if w in (32, 33):
        return "目标文件正被其他程序占用，无法写入。"
    if isinstance(e, PermissionError) or n == errno.EACCES or w == 5:
        return "没有写入权限（只读目录或被安全软件拦截）。"
    if isinstance(e, FileNotFoundError) or w in (2, 3, 206):
        return "找不到文件或路径太长。"
    if n == errno.EROFS:
        return "保存位置只读，无法写入。"
    return str(e) or e.__class__.__name__


def _replace_atomic(tmp, dst):
    """把同目录临时文件改成正式文件名；杀毒软件或网盘同步短暂占用时重试几次。"""
    last = None
    for k in range(8):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError as e:
            last = e
            time.sleep(0.2 * (k + 1))
    raise last


def _verify_pdf(path, expected_pages):
    if not os.path.isfile(path) or os.path.getsize(path) < 128:
        raise OSError("生成的 PDF 异常为空。")
    with pymupdf.open(path) as chk:
        if chk.page_count != expected_pages:
            raise OSError("生成的 PDF 页数不一致（%d ≠ %d）。" % (chk.page_count, expected_pages))


def _rm_quiet(path):
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _unique_out(folder, src, used=None):
    """在目标目录生成不重名、不超 Windows 路径上限的新 PDF 路径（<原名>_划词修复.pdf）。"""
    stem = _BAD_CHARS.sub("_", os.path.splitext(os.path.basename(src))[0]).strip() or "output"
    suffix = "_划词修复"
    room = 240 - len(os.path.join(os.path.abspath(folder), "")) - len(suffix) - 10
    if room >= 4 and len(stem) > room:
        stem = stem[:room].rstrip(" .") or "output"
    base = stem + suffix
    p = os.path.join(folder, base + ".pdf")
    k = 2
    used = used or set()
    while (os.path.exists(p) or os.path.normcase(p) in used
           or os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(src))):
        p = os.path.join(folder, "%s (%d).pdf" % (base, k))
        k += 1
    used.add(os.path.normcase(p))
    return p


def fix_pdf(*args, **kwargs):
    """修复 PDF 划词跳行问题并输出到新文件，参数和返回值见 _fix_pdf。"""
    with LOCK:
        return _fix_pdf(*args, **kwargs)


def _fix_pdf(src, out_dir="", used=None, on_progress=None, is_cancelled=None):
    """修复 PDF 划词跳行问题并输出到新文件（不修改源文件）。

    返回值：
      {"status": "fixed", "path", "output", "pages", "conv", "passthru", "coverage", "errors", "seconds", "size", "old_size"}
      {"status": "skipped", "reason": "already_fixed"|"no_text"|"unsupported_fonts", "path", "pages", "size", ...}
    """
    src = os.path.abspath(src)
    if not os.path.isfile(src):
        raise FileNotFoundError("找不到文件：%s" % os.path.basename(src))
    old_size = os.path.getsize(src)

    # 1) 快速预检：加密 / 空文件 / 是否已经修复过
    try:
        with pymupdf.open(src) as doc:
            if doc.needs_pass:
                raise ValueError("PDF 有密码保护，无法修复。")
            total = doc.page_count
            if total <= 0:
                raise ValueError("PDF 没有页面。")
            if is_fixed_doc(doc):
                return {"status": "skipped", "reason": "already_fixed", "path": src, "pages": total, "size": old_size}
    except (ValueError, OSError):
        raise
    except Exception as e:                                   # noqa: BLE001
        raise ValueError("无法打开 PDF：%s" % (str(e) or e.__class__.__name__)) from e

    if is_cancelled and is_cancelled():
        raise Cancelled()

    folder = os.path.abspath(out_dir) if out_dir else os.path.dirname(src)
    os.makedirs(folder, exist_ok=True)
    dst = _unique_out(folder, src, used)
    tmp = os.path.join(folder, ".~clpdf_%d_%s.pdf" % (os.getpid(), uuid.uuid4().hex[:8]))
    t0 = time.time()
    try:
        if hasattr(wpsfix, "Ctx") and hasattr(wpsfix, "process_page"):
            errors = []
            doc = pymupdf.open(src)
            try:
                ctx = wpsfix.Ctx(doc)
                total = doc.page_count
                for i, page in enumerate(doc, 1):
                    if is_cancelled and is_cancelled():
                        raise Cancelled()
                    try:
                        wpsfix.process_page(ctx, page)
                    except Exception as ex:                  # noqa: BLE001
                        log.warning("PDF 修复第 %d 页失败（%s）：%s", i, os.path.basename(src), ex)
                        errors.append("第 %d 页：%s" % (i, ex))
                    if on_progress:
                        on_progress(i, total)
                if is_cancelled and is_cancelled():
                    raise Cancelled()
                st = ctx.stats
                conv = int(st.get("conv", 0))
                passthru = int(st.get("passthru", 0))
                tot = conv + passthru
                if conv == 0:
                    if errors:
                        raise RuntimeError("修复失败：" + errors[0])
                    reason = "no_text" if tot == 0 else "unsupported_fonts"
                    return {"status": "skipped", "reason": reason, "path": src, "pages": total,
                            "size": old_size, "reasons": st.get("reasons") or {}}
                for f in ctx.fonts.values():
                    f.build_overlay()
                doc.save(tmp, garbage=3, deflate=True)
            finally:
                try:
                    doc.close()
                except Exception:                            # noqa: BLE001
                    pass
            coverage = round(conv / tot * 100, 1) if tot else None
            elapsed = round(time.time() - t0, 1)
        else:
            # 兜底：若未来新版 wpsfix.py 重构内部结构但保留 main(src, dst)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                res = wpsfix.main(src, tmp) or {}
            gc.collect()
            if on_progress:
                on_progress(total, total)
            conv = int(res.get("conv", 0) or 0)
            passthru = int(res.get("passthru", 0) or 0)
            errors = list(res.get("errors") or [])
            coverage = res.get("coverage")
            elapsed = round(time.time() - t0, 1)
            if conv == 0:
                _rm_quiet(tmp)
                if errors:
                    raise RuntimeError("修复失败：" + str(errors[0]))
                reason = "no_text" if (conv + passthru) == 0 else "unsupported_fonts"
                return {"status": "skipped", "reason": reason, "path": src, "pages": total, "size": old_size}

        _verify_pdf(tmp, total)
        _replace_atomic(tmp, dst)
        new_size = os.path.getsize(dst)
        log.info("PDF 修复完成：%s → %s（%d 页，覆盖 %s%%，%.1fs，%d -> %d 字节）",
                 os.path.basename(src), os.path.basename(dst), total, coverage, elapsed, old_size, new_size)
        return {
            "status": "fixed",
            "path": src,
            "output": dst,
            "pages": total,
            "conv": conv,
            "passthru": passthru,
            "coverage": coverage,
            "errors": errors,
            "seconds": elapsed,
            "size": new_size,
            "old_size": old_size,
        }
    except Cancelled:
        _rm_quiet(tmp)
        raise
    except BaseException as e:
        _rm_quiet(tmp)
        if isinstance(e, (ValueError, RuntimeError)):
            raise
        if isinstance(e, OSError):
            raise OSError(friendly_error(e)) from e
        raise
