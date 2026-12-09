# -*- coding: utf-8 -*-
"""PDF 划词修复（原地覆盖源文件）：封装 wpsfix.py。

- 保持 wpsfix.py 独立完整，后续替换新版脚本时直接覆盖 core/wpsfix.py 即可。
- 先写到同目录临时文件，校验页数合法后再 os.replace 替换源文件，不生成新文件。
- 自动检测字体资源里是否已有 WOV*（已修复过则跳过，避免重复处理）。
- 原文件被 WPS 等程序占用时提前检测并给出明确提示，不破坏原文件、不残留临时文件。
"""
import contextlib
import errno
import gc
import io
import logging
import os
import stat
import sys
import time
import uuid

import pymupdf

from majing.core import wpsfix

log = logging.getLogger("majing.pdffix")

PDF_EXTS = {".pdf"}


class Cancelled(Exception):
    pass


class LockedError(PermissionError):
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
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                return {"ok": True, "pages": 0, "fixed": False, "encrypted": True}
            return {"ok": True, "pages": doc.page_count, "fixed": is_fixed_doc(doc), "encrypted": False}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "error": "无法读取 PDF：%s" % (str(e) or e.__class__.__name__)}


def _is_readonly(path):
    try:
        st = os.stat(path)
        if sys.platform == "win32":
            return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY)
        return not os.access(path, os.W_OK)
    except OSError:
        return False


def _check_unlocked(path):
    """提前检查原文件是否被 WPS 等程序占用（Windows 上 os.replace 需要目标文件的 DELETE 权限）。
    用独立的 WinDLL 句柄，不碰全局 ctypes.windll.kernel32 的 argtypes。"""
    if _is_readonly(path):
        raise PermissionError("文件是只读的，无法覆盖源文件。")
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    DELETE = 0x00010000
    FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x00000080
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    # 请求 DELETE 权限但不独占（仍允许合法共享，仅在对方未开放 FILE_SHARE_DELETE——如 WPS 打开 PDF 时失败）
    h = k32.CreateFileW(path, DELETE, FILE_SHARE_ALL, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if h == INVALID_HANDLE_VALUE:
        err = ctypes.get_last_error()
        if err in (32, 33):                                  # ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION
            raise LockedError("文件正被 WPS 或其他程序占用，请先关闭该 PDF 再试。")
        if err == 5:                                         # ERROR_ACCESS_DENIED
            raise PermissionError("没有权限覆盖该文件（可能被占用或受系统保护）。")
    else:
        k32.CloseHandle(h)


def _is_locked(path):
    """检测原文件是否只读或正被 WPS 等程序占用。"""
    try:
        _check_unlocked(path)
        return False
    except (LockedError, PermissionError):
        return True


def friendly_error(e):
    """把系统异常翻译成人话。"""
    if isinstance(e, LockedError):
        return str(e)
    n = getattr(e, "errno", None)
    w = getattr(e, "winerror", None)
    if n == errno.ENOSPC or w == 112:
        return "磁盘空间不够，无法保存。"
    if w in (32, 33):
        return "文件正被 WPS 或其他程序占用，请先关闭该 PDF 再试。"
    if isinstance(e, PermissionError) or n == errno.EACCES or w == 5:
        if "只读" in str(e) or "占用" in str(e):
            return str(e)
        return "无法覆盖源文件（可能正被 WPS 打开，或没有写入权限），请先关闭再试。"
    if isinstance(e, FileNotFoundError) or w in (2, 3, 206):
        return "找不到文件或路径太长。"
    if n == errno.EROFS:
        return "文件所在位置只读，无法覆盖。"
    return str(e) or e.__class__.__name__


def _replace_atomic(tmp, dst):
    """把同目录临时文件替换到源文件。杀毒软件或网盘同步可能短暂扫描新文件，短重试几次；仍被占用则提示先关闭 WPS。"""
    last = None
    for k in range(5):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError as e:
            last = e
            w = getattr(e, "winerror", None)
            if w in (32, 33) and k >= 2:                     # 明确是共享冲突，不必久等
                raise LockedError("文件正被 WPS 或其他程序占用，请先关闭该 PDF 再试。") from e
            time.sleep(0.15 * (k + 1))
    w = getattr(last, "winerror", None)
    if w in (32, 33):
        raise LockedError("文件正被 WPS 或其他程序占用，请先关闭该 PDF 再试。") from last
    raise last


def _verify_pdf(path, expected_pages):
    if not os.path.isfile(path) or os.path.getsize(path) < 128:
        raise OSError("生成的临时 PDF 异常为空，已取消覆盖。")
    with pymupdf.open(path) as chk:
        if chk.page_count != expected_pages:
            raise OSError("生成的临时 PDF 页数不一致（%d ≠ %d），已取消覆盖。" % (chk.page_count, expected_pages))


def _rm_quiet(path):
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _unique_pdf(folder, src):
    """在目标目录里生成不重名的新 PDF 路径（原名_划词修复.pdf）。"""
    stem = os.path.splitext(os.path.basename(src))[0]
    base = stem + "_划词修复"
    p = os.path.join(folder, base + ".pdf")
    k = 2
    while os.path.exists(p) or os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(src)):
        p = os.path.join(folder, "%s (%d).pdf" % (base, k))
        k += 1
    return p


def fix_in_place(src, on_progress=None, is_cancelled=None):
    """兼容入口：直接在原文件上修复。"""
    return fix_pdf(src, overwrite=True, out_dir="", on_progress=on_progress, is_cancelled=is_cancelled)


def fix_pdf(src, overwrite=True, out_dir="", on_progress=None, is_cancelled=None):
    """修复 PDF 划词跳行问题。

    overwrite=True：先写同目录临时文件并校验，再原地 os.replace 覆盖源文件。
    overwrite=False：输出到 out_dir（未指定则源文件同目录）下的 `<原名>_划词修复.pdf`，不改源文件。

    返回值：
      {"status": "fixed", "path", "output", "in_place", "pages", "conv", "passthru", "coverage", "errors", "seconds", "size", "old_size"}
      {"status": "skipped", "reason": "already_fixed"|"no_text"|"unsupported_fonts", "path", "pages", "size", ...}
    """
    src = os.path.abspath(src)
    if not os.path.isfile(src):
        raise FileNotFoundError("找不到文件：%s" % os.path.basename(src))
    old_size = os.path.getsize(src)

    # 1) 快速预检：加密 / 空文件 / 是否已经修复过（确保 doc 关闭后再测占用锁）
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

    # 2) 原地覆盖模式：若原文件正被 WPS 等程序占用/只读，不报错，自动改为在同目录生成副本
    fallback_copy = False
    if overwrite:
        folder = os.path.dirname(src)
        if _is_locked(src):
            fallback_copy = True
            dst = _unique_pdf(folder, src)
        else:
            dst = src
    else:
        folder = os.path.abspath(out_dir) if out_dir else os.path.dirname(src)
        os.makedirs(folder, exist_ok=True)
        dst = _unique_pdf(folder, src)

    if is_cancelled and is_cancelled():
        raise Cancelled()

    # 3) 在目标同目录生成短名临时文件，保证同卷原子 os.replace 且不触碰 MAX_PATH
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

        # 4) 校验临时文件完整无损，再原子落盘到目标路径（若处理期间原文件又被 WPS 占住，自动退回到同目录生成副本）
        _verify_pdf(tmp, total)
        try:
            _replace_atomic(tmp, dst)
        except (LockedError, PermissionError):
            if overwrite and not fallback_copy:
                fallback_copy = True
                dst = _unique_pdf(folder, src)
                _replace_atomic(tmp, dst)
            else:
                raise
        in_place = bool(overwrite and not fallback_copy)
        warning = ("WPS 或其他程序正在使用原文件，无法直接覆盖，已生成到：%s" % dst) if fallback_copy else ""
        new_size = os.path.getsize(dst)
        log.info("PDF 修复完成（%s）：%s → %s（%d 页，覆盖 %s%%，%.1fs，%d -> %d 字节）",
                 "原地" if in_place else ("占用降级副本" if fallback_copy else "新文件"),
                 os.path.basename(src), os.path.basename(dst),
                 total, coverage, elapsed, old_size, new_size)
        return {
            "status": "fixed",
            "path": src,
            "output": dst,
            "in_place": in_place,
            "fallback_copy": fallback_copy,
            "warning": warning,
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
        if isinstance(e, (LockedError, ValueError, RuntimeError)):
            raise
        if isinstance(e, OSError):
            raise OSError(friendly_error(e)) from e
        raise
