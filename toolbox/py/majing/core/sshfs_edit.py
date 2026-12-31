# -*- coding: utf-8 -*-
"""读写文件内容：预览、跟着日志末尾、不会写坏原文件的安全保存。"""
import base64
import contextlib
import hashlib
import logging
import os
import posixpath
import re
import stat as statmod
import threading
import time
import paramiko

from . import sshfs_base, sshfs_ops
from majing.core import sshagent
from majing.core.sshconf import _LOCK, _data_dir, _put_status
from majing.core.sshpool import NoSftp


log = logging.getLogger("majing.ssh")
EDIT_LIMIT = 5 * 1024 * 1024            # 超过这个大小不在编辑器里打开（大日志请下载或用命令行 less/tail）


def _decode_text(data):
    """返回 (文本, 编码名)。UTF-8（含 BOM）优先；不是 UTF-8 就按 GB18030（国内常见的 GBK 文件）；再不行用 latin-1 保证能显示。"""
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8"), "utf-8-sig"
        except UnicodeDecodeError:                           # 有 BOM 但后面不是合法 UTF-8：不能用替换字符凑合，一保存原内容就没了
            return data.decode("latin-1"), "latin-1"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gb18030"), "gb18030"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


READ_CHUNK = 64 * 1024


def fs_read_text(alias, path, progress=None):
    """读远程文本文件。progress(已读字节, 总字节)：分块读取，每块回调一次，给编辑器画进度条。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        if size > EDIT_LIMIT:
            raise sshfs_base.CantShow("big", "文件有 %.1f MB，太大了，没法在编辑器里打开" % (size / 1048576))
        parts, got = [], 0
        if progress:
            progress(0, size)
        with sftp.open(path, "rb") as f:
            f.prefetch(size)                                 # 让 SFTP 请求在后台并发拉取，分块读也不慢
            while True:
                chunk = f.read(READ_CHUNK)
                if not chunk:
                    break
                parts.append(chunk)
                got += len(chunk)
                if progress:
                    progress(got, size)
        return done(st, b"".join(parts))

    def done(st, data):
        if b"\x00" in data[:8192]:
            raise sshfs_base.CantShow("bin", "这种文件没法预览")
        text, enc = _decode_text(data)
        return {"text": text, "encoding": enc, "size": len(data), "mtime": st.st_mtime or 0, "rev": _rev(st, data)}
    try:
        ag = sshfs_base._agent(alias)[1]
        r = ag.call("read", p=path, max=sshagent.READ_LIMIT) if ag else None
    except NoSftp as e:
        return {"ok": False, "error": str(e), "nosftp": True}
    except ConnectionError as e:                                 # 没连上就直接报：再走一遍 SFTP 只会多一次失败登录
        _put_status(alias, {"ok": False, "error": str(e)})
        return {"ok": False, "error": str(e), "conn": True}
    except Exception:                                            # noqa: BLE001
        r = None
    if r and "size" in r[0]:
        st = paramiko.SFTPAttributes()
        st.st_size, st.st_mtime = r[0]["size"], r[0]["mtime"]
        try:
            return {"ok": True, **done(st, r[1])}
        except ValueError as e:
            return {"ok": False, "error": str(e), "why": getattr(e, "why", "")}
    r = sshfs_base._fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


def fs_tail(alias, path, offset=None, limit=262144):
    """看日志：offset 不给就读末尾 limit 字节，给了就从那里接着读新增的（文件变小了 = 重新写过，从末尾重来）。只读，不限文件大小。
    返回 text、offset（下次从这里接着读）、fresh（这次是从头给的，界面要整个换掉）、cut（前面还有更早的没显示）。"""
    def go(sftp, c):
        size = sftp.stat(path).st_size or 0
        fresh = offset is None or offset > size or size - offset > limit
        start = max(0, size - limit) if fresh else offset
        data = b""
        if size > start:
            with sftp.open(path, "rb") as f:
                data = b"".join(f.readv([(o, min(32768, size - o)) for o in range(start, size, 32768)]))
        end = start + len(data)
        if fresh and start:
            data = data[data.find(b"\n") + 1:]                # 从中间开始读的，第一行多半是半截
        half = _half_char(data)
        if half:                                             # 正写到一个字中间：留到下次一起读
            data, end = data[:-half], end - half
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("gb18030", "replace")
        return {"text": text, "offset": end, "size": size, "fresh": fresh, "cut": bool(fresh and start)}
    r = sshfs_base._fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


def _half_char(data):
    """末尾有几个字节属于一个还没写完的 UTF-8 字；没有就是 0。"""
    for n in range(1, min(3, len(data)) + 1):
        b = data[-n]
        if b & 0xC0 != 0x80:
            need = 4 if b >= 0xF0 else 3 if b >= 0xE0 else 2 if b >= 0xC0 else 1
            return n if need > n else 0
    return 0


class SaveConflict(Exception):
    """要保存的文件在服务器上已经不是打开时的那一份了。"""


class NeedInplace(Exception):
    """这个文件不能用“临时文件替换”的办法保存（目录不可写、权限/所有者还原不了、改名被拒绝）。"""


_SAVE_TAG = os.urandom(4).hex()          # 临时文件名里的标记：同一次运行里重复保存同一个文件，会覆盖上次可能残留的那份
_SAVE_TMP = sshagent.SAVE_TMP
_SAVE_LOCKS = {}


def _save_lock(alias, path):
    with _LOCK:
        return _SAVE_LOCKS.setdefault((alias, path), threading.Lock())


def _rev(st, data):
    """文件版本号：修改时间 + 大小 + 内容摘要。保存时用它判断服务器上的文件有没有被别人改过。"""
    return "%d:%d:%s" % (st.st_mtime or 0, st.st_size or 0, hashlib.sha1(data).hexdigest())


def _read_all(sftp, path, size):
    with sftp.open(path, "rb") as f:
        if size:
            f.prefetch(size)
        return f.read()


class SaveGone(SaveConflict):
    """要保存的文件在服务器上已经没了。"""


def _check_rev(sftp, path, st, base_rev, data=b""):
    """base_rev："" / None 不检查；"new" 要求文件还不存在；其它是打开时拿到的版本号。
    只是时间变了、内容没变，或者服务器上已经是要保存的内容（上一次存成功了但回应断在路上），都不算冲突。"""
    if not base_rev:
        return
    if base_rev == "new":
        if st is not None:
            raise SaveConflict("已经有同名文件了。")
        return
    if st is None:
        raise SaveGone("这个文件在服务器上已经被删除或改名了。")
    try:
        mtime, size, digest = base_rev.split(":")
    except ValueError:
        return
    if int(mtime) == (st.st_mtime or 0) and int(size) == (st.st_size or 0):
        return
    known = {(int(size), digest), (len(data), hashlib.sha1(data).hexdigest())}
    now = st.st_size or 0
    if now not in {n for n, _ in known} or (now, hashlib.sha1(_read_all(sftp, path, now)).hexdigest()) not in known:
        raise SaveConflict("这个文件在服务器上被改过了，和你打开时的不一样。")


def _put_verified(sftp, path, data):
    """写完必须核对大小：管道写入时服务器报的错（比如磁盘满）paramiko 不会抛出来，只看返回值会把写坏的文件当成功。"""
    with sftp.open(path, "wb") as f:
        f.set_pipelined(True)
        f.write(data)
    st = sftp.stat(path)
    if (st.st_size or 0) != len(data):
        raise OSError("只写进去 %d / %d 字节，服务器磁盘可能满了或超出配额。" % (st.st_size or 0, len(data)))
    return st


def _replace_via_tmp(sftp, real, st, data):
    """先完整写到同目录的临时文件，核对无误再换上去：中途断线、磁盘满都不会碰到原文件。"""
    tmp = posixpath.join(posixpath.dirname(real), ".%s.mj-%s.tmp" % (posixpath.basename(real)[:200], _SAVE_TAG))
    try:
        try:
            sftp.open(tmp, "wb").close()
        except (EOFError, paramiko.SSHException):
            raise
        except OSError as e:
            raise NeedInplace("目录不可写：%s" % e)
        new = _put_verified(sftp, tmp, data)
        if st is not None:
            if (new.st_uid, new.st_gid) != (st.st_uid, st.st_gid):
                try:
                    sftp.chown(tmp, st.st_uid, st.st_gid)
                except OSError as e:
                    raise NeedInplace("还原不了所有者：%s" % e)
            mode = statmod.S_IMODE(st.st_mode or 0)
            if mode and statmod.S_IMODE(new.st_mode or 0) != mode:      # chown 可能清掉特殊权限位，所以放在它后面
                try:
                    sftp.chmod(tmp, mode)
                except OSError as e:
                    raise NeedInplace("还原不了权限：%s" % e)
        try:
            sftp.posix_rename(tmp, real)
        except (EOFError, paramiko.SSHException):
            raise
        except OSError:                                      # 服务器没有 posix-rename 扩展：普通改名在有些服务器上也能覆盖
            try:
                sftp.rename(tmp, real)
            except OSError as e:
                raise NeedInplace("替换不了：%s" % e)
    except BaseException:
        with contextlib.suppress(Exception):
            sftp.remove(tmp)
        raise


def _write_inplace(sftp, real, st, data):
    """只能原地覆盖时（别人的文件、挂载进容器的单个文件…）：先把旧内容留在本机，写坏了立刻写回去。"""
    old = _read_all(sftp, real, st.st_size) if st is not None else None
    try:
        _put_verified(sftp, real, data)
    except (PermissionError, FileNotFoundError):
        raise
    except Exception as e:
        if old is None:
            raise
        try:
            _put_verified(sftp, real, old)
        except Exception:                                    # noqa: BLE001
            keep = _keep_local(real, old)
            raise OSError("%s 而且原内容也没能写回去，原文件已备份在本机：%s" % (e, keep)) from e
        raise


def _keep_local(real, old):
    d = os.path.join(_data_dir(), "save-backup")
    os.makedirs(d, exist_ok=True)
    keep = os.path.join(d, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", posixpath.basename(real))[:120]))
    with open(keep, "wb") as f:
        f.write(old)
    return keep


def _safe_write(sftp, path, data, base_rev=None):
    """安全地写一个远程文件，返回写完后的 stat。符号链接写到它指向的文件，链接本身保留。"""
    try:
        real = sftp.normalize(path)
    except OSError:
        real = path
    try:
        st = sftp.stat(real)
    except FileNotFoundError:
        st = None
    if st is not None and statmod.S_ISDIR(st.st_mode or 0):
        raise ValueError("这是文件夹。")
    _check_rev(sftp, real, st, base_rev, data)
    # 设备、管道之类不是普通文件的不能替换；st_mode 为 0 = 服务器没给类型，按普通文件算
    special = st is not None and statmod.S_IFMT(st.st_mode or 0) not in (0, statmod.S_IFREG)
    try:
        if special:
            raise NeedInplace("不是普通文件")
        _replace_via_tmp(sftp, real, st, data)
    except NeedInplace as e:
        log.info("保存 %s 改用原地覆盖：%s", real, e)
        _write_inplace(sftp, real, st, data)
    return sftp.stat(real)


def _save_result(r):
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = "保存失败：" + r["error"][len("操作失败："):]
    return r


def fs_write_text(alias, path, text, encoding="utf-8", base_rev=None):
    """编辑器保存、新建文件。编码沿用打开时识别的那个；base_rev 是打开（或上次保存）时的版本号，对不上就返回 conflict 而不是覆盖。
    新内容用原来的编码存不下时返回 unencodable，绝不拿问号顶替。"""
    why = sshfs_base._new_name(*posixpath.split(path)) if base_rev == "new" else ""
    if why:
        return {"ok": False, "error": why}
    enc = encoding if encoding in ("utf-8", "utf-8-sig", "gb18030", "latin-1") else "utf-8"
    try:
        data = text.encode(enc)
    except UnicodeEncodeError as e:
        return {"ok": False, "unencodable": True, "encoding": enc,
                "error": "这个文件是 %s 编码，存不下“%s”这样的字符，还没有保存。" % (enc, text[e.start:e.start + 1].encode("utf-8", "replace").decode("utf-8"))}

    def go(sftp, c):
        try:
            st = _safe_write(sftp, path, data, base_rev)
        except SaveConflict as e:
            return {"ok": False, "conflict": True, "error": str(e), "why": "gone" if isinstance(e, SaveGone) else ""}
        return {"size": len(data), "mtime": st.st_mtime or 0, "rev": _rev(st, data)}
    with _save_lock(alias, path):
        return _save_result(sshfs_base._fs_op(alias, go))


BYTES_LIMIT = 200 * 1024 * 1024         # 工作台（VS Code）按字节读文件的上限；更大的请下载或用命令行


def fs_stat(alias, path):
    """给 VS Code 工作台的文件系统用：是文件还是文件夹、大小、修改时间。"""
    def go(sftp, c):
        st = sftp.stat(path)
        return {"dir": statmod.S_ISDIR(st.st_mode or 0), "size": st.st_size or 0, "mtime": st.st_mtime or 0, "mode": st.st_mode or 0}
    return sshfs_base._fs_op(alias, go)


def fs_read_bytes(alias, path, limit=None, png=None):
    """按原始字节读整个文件（base64），不做任何解码，编码交给编辑器去猜。并发预取，千兆内网能跑满。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        cap = min(int(limit), BYTES_LIMIT) if limit else BYTES_LIMIT           # 预览按类型给更小的上限（图片/PDF/表格），免得在界面里 base64 一个几百 MB 的文件
        if size > cap:
            raise sshfs_base.CantShow("view", "文件有 %.1f MB，太大了，没法在这里预览" % (size / 1048576))
        parts = []
        with sftp.open(path, "rb") as f:
            if size:
                f.prefetch(size, max_concurrent_requests=400)
            while True:
                chunk = f.read(262144)
                if not chunk:
                    break
                parts.append(chunk)
        data = b"".join(parts)
        return {"b64": base64.b64encode(png(data) if png else data).decode("ascii"), "size": len(data), "mtime": st.st_mtime or 0}
    return sshfs_base._fs_op(alias, go)


def _to_png(data):
    """浏览器不认的图片（tif、tga、ppm…）转成 PNG。16 位和浮点图按最小最大值拉到 0～255，不然一片黑或一片白。"""
    import io
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 200_000_000
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.mode[:1] in "IF":
            lo, hi = im.getextrema()
            im = im.convert("F").point(lambda v, k=255 / ((hi - lo) or 1), lo=lo: v * k - lo * k).convert("L")
        elif im.mode not in ("1", "L", "LA", "P", "RGB", "RGBA"):
            im = im.convert("RGB")
    except Exception:                                            # noqa: BLE001
        raise sshfs_base.CantShow("view", "图片打不开，可能不完整或格式特殊") from None
    o = io.BytesIO()
    im.save(o, "PNG", compress_level=1)
    return o.getvalue()


def fs_read_image(alias, path, limit=None):
    return fs_read_bytes(alias, path, limit, _to_png)


def fs_write_bytes(alias, path, b64, create=True, overwrite=True):
    """按原始字节写文件（覆盖时保留原来的权限和所有者）。"""
    def go(sftp, c):
        data = base64.b64decode(b64 or "")
        exists = sshfs_base._remote_exists(sftp, path)
        if exists and not overwrite:
            raise FileExistsError("已经有同名文件了。")
        if not exists and not create:
            raise FileNotFoundError(path)
        st = _safe_write(sftp, path, data)
        return {"size": len(data), "mtime": st.st_mtime or 0}
    with _save_lock(alias, path):
        return _save_result(sshfs_base._fs_op(alias, go))


def fs_rename_path(alias, src, dst, overwrite=False):
    """按完整路径重命名/移动（同一台主机内）。overwrite 为假且目标已存在就报错。"""
    def go(sftp, c):
        if sshfs_base._remote_exists(sftp, dst):
            if not overwrite:
                raise FileExistsError("目标已存在。")
            try:
                sftp.posix_rename(src, dst)
                return {}
            except (IOError, OSError):
                sshfs_base._rm_rf(sftp, dst)
        sftp.rename(src, dst)
    r = sshfs_base._fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


def fs_remove_path(alias, path):
    """删一个文件/文件夹：100MB 以内悄悄移进服务器的回收目录，超过的才永久删除（VS Code 删除前已经问过用户了）。"""
    parent, name = posixpath.split(path.rstrip("/"))
    parent = parent or "/"
    r = sshfs_ops.fs_trash(alias, parent, [name])
    if r.get("conn") or r.get("nosftp"):
        return r
    if not r.get("ok") or r.get("big"):          # 太大，或者这台主机没法进回收目录（Windows 没有 mv）：直接删
        r = sshfs_ops.fs_delete(alias, parent, [name])
    return r
