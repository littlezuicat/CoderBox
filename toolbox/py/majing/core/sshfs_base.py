# -*- coding: utf-8 -*-
"""远程文件各部分共用的底子：借通道跑一个操作、小助手、重名和名字检查。
只能被 sshfs_* 引用，不能反过来引用它们（tests/test_import_cycles.py 会查）。"""
import base64
import posixpath
import re
import stat as statmod

import paramiko

from majing.core import sshagent
from majing.core.sshconf import _put_status
from majing.core.sshconn import detect_os
from majing.core.sshpool import NoSftp, _drop, _lease, _link_lost, _session


class CantShow(ValueError):
    """不能当文本打开，但能下载。why：big 太大 / bin 不是文本。"""
    def __init__(self, why, text):
        super().__init__(text)
        self.why = why


def _agent(alias):
    """(连接, 能用的小助手或 None)。还没有就在后台起一个，这一次先走 SFTP。"""
    c = _session(alias)[0]
    a = sshagent.of(c)
    if a is None:
        sshagent.start(alias, c, lambda x: detect_os(x) == "Windows")
    return c, a


def _fs_op(alias, fn):
    """跑一个文件操作；连不上就把主机状态点同步成失败。fn(sftp, client) 返回要带回前端的字段。每次借用独立的 SFTP 通道（可并发）。"""
    try:
        c = None
        for attempt in (0, 1):
            try:
                with _lease(alias) as (c, sftp):
                    extra = fn(sftp, c)
                break
            except (EOFError, paramiko.SSHException, OSError) as e:            # 长连接断了：重连再试一次
                if attempt or isinstance(e, TimeoutError) or not _link_lost(e):
                    raise
                _drop(alias, c, soft=True)
        return {"ok": True, **(extra or {})}
    except NoSftp as e:
        return {"ok": False, "error": str(e), "nosftp": True}
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})
        return {"ok": False, "error": str(e), "conn": True}
    except PermissionError:
        return {"ok": False, "error": "没有权限。"}
    except FileNotFoundError:
        return {"ok": False, "error": "文件不存在", "why": "gone"}
    except CantShow as e:
        return {"ok": False, "error": str(e), "why": e.why}
    except Exception as e:
        return {"ok": False, "error": "操作失败：%s" % e}


def _bad_name(n):
    return not n or "/" in n or "\\" in n or n in (".", "..")


_WIN_KEEP = re.compile(r"(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$")


def _new_name(parent, n):
    """要新起的名字能不能用：能用返回空，不能用返回说给人听的原因。Windows 自己不会说清楚：冒号是附加数据流，末尾的点和空格悄悄去掉，CON 报“已存在”。"""
    if _bad_name(n):
        return "名字不合法。"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in n):
        return "名字里不能有换行这类特殊字符。"
    if not re.match(r"/?[A-Za-z]:", parent or ""):
        return "名字太长了。" if len(n.encode("utf-8", "replace")) > 255 else ""
    if re.search(r'[<>:"|?*]', n):
        return "Windows 的文件名里不能有 < > : \" | ? * 这些字符。"
    if n[-1] in ". ":
        return "Windows 的文件名不能以点或空格结尾。"
    if _WIN_KEEP.match(n):
        return "“%s”是 Windows 的保留名，不能用。" % n
    return "名字太长了。" if len(n) > 255 else ""


def _bad_old(parent, n):
    """已经在那里的文件，要删、要改名、要打包。Linux 上解开 Windows 打的压缩包，常留下“a\\b.txt”这种名字，得让人处理得掉；Windows 上反斜杠是分隔符，不放行。"""
    return _bad_name(n.replace("\\", "") or "x" if n and not re.match(r"/?[A-Za-z]:", parent or "") else n)


def _rm_rf(sftp, p):
    st = sftp.lstat(p)
    if statmod.S_ISDIR(st.st_mode or 0):
        for a in sftp.listdir_attr(p):
            _rm_rf(sftp, posixpath.join(p, a.filename))
        sftp.rmdir(p)
    else:
        sftp.remove(p)


def _win_path(p):
    return re.sub(r"^/([A-Za-z]:)$", r"\1/", p).lstrip("/") if re.match(r"^/[A-Za-z]:", p) else p


def _in_drive(c, paths):
    """要删、要移的东西得在某个盘里面：整个盘、盘符外面的路径都不碰。旧版工具箱当被控端时，对不认识的路径会答“是文件夹，里面是各个盘符”，不能信它。"""
    if detect_os(c) == "Windows" and not all(re.match(r"^/[A-Za-z]:/+[^/]", posixpath.normpath(p)) for p in paths):
        raise ValueError("路径不对。")


def _win_ps(ps):
    ps = "$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + ps
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps.encode("utf-16-le")).decode()


def _quiet_rm(sftp, p):
    try:
        sftp.remove(p)
    except Exception:                                             # noqa: BLE001
        pass


def _remote_exists(sftp, p):
    try:
        sftp.stat(p)
        return True
    except IOError:
        return False


def _lexists(sftp, p):
    try:
        sftp.lstat(p)
        return True
    except IOError:
        return False


def _unique_remote(sftp, p, isdir=None, taken=()):
    """重名就在名字后面加序号；taken 是这一批里已经定下、还没建出来的。文件夹的点不是扩展名（“数据 v1.5” → “数据 v1.5 (2)”），.tar.gz 这种双扩展名不拆开。"""
    def busy(x):
        return x in taken or _remote_exists(sftp, x)
    if not busy(p):
        return p
    if isdir is None:
        try:
            isdir = statmod.S_ISDIR(sftp.stat(p).st_mode or 0)
        except (IOError, AttributeError):
            isdir = False
    return _next_name(p, isdir, busy)


def _spread(sftp, d, names, quick):
    """names 放进文件夹 d 时各自该叫什么（不和已有的、也不互相重名），返回完整路径。
    quick（对方是 Linux）时先把 d 列一遍：几十个名字挨个去问，每个都是好几趟来回。"""
    out, taken = [], set()
    have = {a.filename: statmod.S_ISDIR(a.st_mode or 0) for a in sftp.listdir_attr(d)} if quick and len(names) > 3 else None
    for n in names:
        p = posixpath.join(d, n)
        if have is None:
            p = _unique_remote(sftp, p, taken=taken)
        elif n in have or p in taken:
            p = _next_name(p, have.get(n, False), lambda x: x in taken or posixpath.basename(x) in have)
        taken.add(p)
        out.append(p)
    return out


def _next_name(p, isdir, busy):
    base, ext = (p, "") if isdir else posixpath.splitext(p)
    if posixpath.splitext(base)[1].lower() == ".tar":
        base, ext = base[:-4], base[-4:] + ext
    k = 2
    while busy("%s (%d)%s" % (base, k, ext)):
        k += 1
        if k > 9999:
            raise ValueError("重名的太多了。")
    return "%s (%d)%s" % (base, k, ext)
