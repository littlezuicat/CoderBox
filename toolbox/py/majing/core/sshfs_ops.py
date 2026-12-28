# -*- coding: utf-8 -*-
"""建、删、改名、移动、复制、软链接和回收站。"""
import base64
import logging
import posixpath
import re
import shlex
import stat as statmod
import time
import paramiko

from . import sshfs_edit, sshfs_list, sshfs_xfer
from majing.core import localhost, sshagent
from majing.core.sshconf import _put_status
from majing.core.sshconn import _run, detect_os
from majing.core.sshpool import NoSftp, _drop, _lease, _link_lost


log = logging.getLogger("majing.ssh")


def fs_mkdir(alias, parent, name):
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return {"ok": False, "error": "文件夹名不合法。"}

    def go(sftp, _c):
        path = posixpath.join(parent, name)
        try:
            sftp.mkdir(path)
        except (FileNotFoundError, PermissionError):
            raise
        except IOError:                                  # 重名时服务器只回一句 Failure
            if sshfs_xfer._remote_exists(sftp, path):
                raise sshfs_edit.CantShow("exists", "已经有同名的文件或文件夹了。") from None
            raise
    return _fs_op(alias, go)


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
    except sshfs_edit.CantShow as e:
        return {"ok": False, "error": str(e), "why": e.why}
    except Exception as e:
        return {"ok": False, "error": "操作失败：%s" % e}


def _bad_name(n):
    return not n or "/" in n or "\\" in n or n in (".", "..")


def _rm_rf(sftp, p):
    st = sftp.lstat(p)
    if statmod.S_ISDIR(st.st_mode or 0):
        for a in sftp.listdir_attr(p):
            _rm_rf(sftp, posixpath.join(p, a.filename))
        sftp.rmdir(p)
    else:
        sftp.remove(p)


def _cp_sftp(sftp, src, dst):
    """经过本机中转的复制（对方是 Windows 等没有 cp 命令时用）。"""
    st = sftp.stat(src)
    if statmod.S_ISDIR(st.st_mode or 0):
        sftp.mkdir(dst)
        for a in sftp.listdir_attr(src):
            _cp_sftp(sftp, posixpath.join(src, a.filename), posixpath.join(dst, a.filename))
    else:
        with sftp.open(src, "rb") as fi, sftp.open(dst, "wb") as fo:
            fo.set_pipelined(True)
            n = 0
            while True:
                b = fi.read(262144)
                if not b:
                    break
                fo.write(b)
                n += len(b)
        if (sftp.stat(dst).st_size or 0) != n:               # 磁盘满之类的写入错误在管道模式下不会抛出来
            raise OSError("复制 %s 没写完整，对方磁盘可能满了。" % posixpath.basename(src))


def fs_rename(alias, parent, old, new):
    new = (new or "").strip()
    if _bad_name(new) or _bad_name(old):
        return {"ok": False, "error": "名字不合法。"}

    def go(sftp, c):
        dst = posixpath.join(parent, new)
        if new != old and sshfs_xfer._remote_exists(sftp, dst):
            raise ValueError("已经有同名的文件或文件夹了。")
        sftp.rename(posixpath.join(parent, old), dst)
    r = _fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败：已经有同名"):
        r["error"] = "已经有同名的文件或文件夹了。"
    return r


def fs_delete(alias, parent, names):
    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            _rm_rf(sftp, posixpath.join(parent, n))
        return {"count": len(names)}
    return _fs_op(alias, go)


TRASH_LIMIT = 100 * 1024 * 1024          # 100MB 以内进垃圾目录（可撤销），超过的要用户确认后永久删除
_TRASH_WALK_MAX = 20000                  # 量大小时最多看这么多个条目，再多就当“大”处理


def _tree_size(sftp, p, acc):
    """递归量 p 的总大小，累计到 acc[0]（条目数 acc[1]）；超过上限就提前返回。不跟随符号链接。"""
    st = sftp.lstat(p)
    acc[1] += 1
    if statmod.S_ISDIR(st.st_mode or 0):
        for a in sftp.listdir_attr(p):
            if acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX:
                return
            _tree_size(sftp, posixpath.join(p, a.filename), acc)
    elif not statmod.S_ISLNK(st.st_mode or 0):
        acc[0] += st.st_size or 0


def _mkdirs(sftp, p):
    """mkdir -p（sftp 没有自带的）。"""
    if p in ("", "/"):
        return
    try:
        sftp.stat(p)
        return
    except IOError:
        pass
    _mkdirs(sftp, posixpath.dirname(p.rstrip("/")))
    try:
        sftp.mkdir(p)
    except IOError:
        sftp.stat(p)                    # 并发创建了也算成功；真失败这里会抛


def _trash_dirs(sftp):
    """对方机器上的垃圾目录（~/.local/share/Trash 的 files / info，和桌面系统的回收站同一套格式）。没有就建出来。Mac 用废纸篓，info 是 None。"""
    home = sftp.normalize(".")
    if home.startswith("/Users/"):                                # Mac：放进访达里看得到的废纸篓。SSH 里列不出它的内容，但放进去、拿出来都行
        mac = posixpath.join(home, ".Trash")
        try:
            sftp.stat(mac)
            return mac, None
        except IOError:
            pass
    base = posixpath.join(home, ".local", "share", "Trash")
    files, info = posixpath.join(base, "files"), posixpath.join(base, "info")
    _mkdirs(sftp, files)
    _mkdirs(sftp, info)
    return files, info


def _quote_path(p):
    from urllib.parse import quote
    return quote(p, safe="/")


def fs_trash(alias, parent, names):
    """删除：100MB 以内的移进对方机器的垃圾目录（可用 fs_restore 恢复），超过的什么都不做、返回 big=True 让前端确认后走 fs_delete。"""
    import shlex

    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.trash(parent, names, TRASH_LIMIT, _TRASH_WALK_MAX)
        acc = [0, 0]
        for n in names:
            _tree_size(sftp, posixpath.join(parent, n), acc)
            if acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX:
                log.info("删除 %s：超过 100MB（或条目太多），需要确认后永久删除", names)
                return {"big": True, "count": 0}
        files, info = _trash_dirs(sftp)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        pairs = []
        for n in names:
            src = posixpath.join(parent, n)
            dst = sshfs_xfer._unique_remote(sftp, posixpath.join(files, n))
            try:
                sftp.rename(src, dst)
            except IOError:                                 # 跨磁盘/分区 rename 不了：用对方的 mv
                code, _, err = _run(c, "mv -- %s %s" % (shlex.quote(src), shlex.quote(dst)), 600)
                if code != 0:
                    raise IOError("无法移到垃圾目录：%s" % (err or "").strip()[:120])
            try:
                if info:
                    with sftp.open(posixpath.join(info, posixpath.basename(dst) + ".trashinfo"), "w") as f:
                        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (_quote_path(src), stamp))
            except Exception as e:                          # noqa: BLE001  信息文件写不了不影响恢复
                log.info("写 trashinfo 失败：%s", e)
            pairs.append([src, dst])
        return {"count": len(pairs), "pairs": pairs, "big": False}
    return _fs_op(alias, go)


def fs_restore(alias, pairs):
    """把 fs_trash 移走的东西放回原处（原位置被占了就自动加序号）。pairs 是 fs_trash 返回的 [原路径, 垃圾目录里的路径]。"""
    def go(sftp, c):
        out = []
        for orig, trashed in pairs:
            dst = sshfs_xfer._unique_remote(sftp, orig)
            sftp.rename(trashed, dst)
            if localhost.is_local(alias) and localhost.in_bin(trashed):
                localhost.forget(trashed)
                out.append(dst)
                continue
            if posixpath.basename(posixpath.dirname(trashed)) != "files":      # Mac 废纸篓里没有信息文件
                out.append(dst)
                continue
            try:
                sftp.remove(posixpath.join(posixpath.dirname(posixpath.dirname(trashed)), "info", posixpath.basename(trashed) + ".trashinfo"))
            except Exception:                               # noqa: BLE001
                pass
            out.append(dst)
        return {"count": len(out)}
    return _fs_op(alias, go)


def _tops(paths):
    """选中了文件夹又选中了它里面的东西：只动外面那个，里面的会跟着走。"""
    ps = list(dict.fromkeys(p.rstrip("/") for p in paths))
    s = set(ps)

    def inside(p):
        while posixpath.dirname(p) != p:
            p = posixpath.dirname(p)
            if p in s:
                return True
        return False
    return [p for p in ps if p and not inside(p)]


_MV_ERR = {"perm": "没有权限移动“%s”。", "none": "“%s”已经不在了。", "dev": "“%s”和目标文件夹不在同一块盘上，移不过去，可以用复制。"}


def fs_move_to(alias, paths, dest):
    """把 paths 移到 dest 目录里（同名自动加序号，不覆盖）。有小助手时一趟来回做完。
    返回 pairs（实际的 原路径→新路径，撤销用）和 dirs（涉及的文件夹现在的内容，界面直接换上，不用再读一遍）；移了一半出错也带着。"""
    dest = posixpath.normpath(dest)
    ps = _tops(paths)
    if any(_bad_name(posixpath.basename(p)) or not p.startswith("/") for p in ps) or not dest.startswith("/"):
        return {"ok": False, "error": "路径不对。"}
    if any(p == dest or dest.startswith(p + "/") for p in ps):
        return {"ok": False, "error": "不能把文件夹移到它自己里面。"}
    r = None
    try:
        ag = sshfs_list._agent(alias)[1]
        r = ag.call("mv", ps=ps, d=dest) if ag else None
    except (OSError, EOFError, paramiko.SSHException, NoSftp):
        pass                                                     # 走下面，由 _fs_op 统一报错
    if r and "pairs" in r[0]:
        h = r[0]
        out = {"ok": not h["err1"], "count": len(h["pairs"]), "pairs": h["pairs"], "dirs": {k: sshagent.entries(v) for k, v in h["dirs"].items()}}
        if h["err1"]:
            code, name, msg = h["err1"]
            out["error"] = _MV_ERR[code] % name if code in _MV_ERR else "移动“%s”失败：%s" % (name, msg)
        return out
    pairs = []

    def go(sftp, c):
        for src in ps:
            if posixpath.dirname(src) != dest and not any(src == a for a, _ in pairs):
                dst = sshfs_xfer._unique_remote(sftp, posixpath.join(dest, posixpath.basename(src)))
                if localhost.is_local(alias):
                    localhost.move(src, dst)
                else:
                    sftp.rename(src, dst)
                pairs.append([src, dst])
    out = _fs_op(alias, go)
    dirs = {}
    if not out.get("conn"):
        for d in dict.fromkeys([dest] + [posixpath.dirname(p) for p in ps]):
            x = sshfs_list.fs_list(alias, d)
            if x.get("ok"):
                dirs[d] = x["entries"]
    return {**out, "count": len(pairs), "pairs": pairs, "dirs": dirs}


def fs_copy(alias, src_dir, names, dest):
    """把 src_dir 里的 names 复制到 dest 目录里（同名自动加序号）。优先用对方的 cp（不占本机网速），不行再经本机中转。"""
    import shlex

    def go(sftp, c):
        d = sftp.normalize(dest)
        created = []
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            src = posixpath.join(src_dir, n)
            if d == src.rstrip("/") or d.startswith(src.rstrip("/") + "/"):
                raise ValueError("不能把文件夹复制到它自己里面。")
            dst = sshfs_xfer._unique_remote(sftp, posixpath.join(d, n))
            if localhost.is_local(alias) and localhost.WIN:
                localhost.copy(src, dst)
                created.append(dst)
                continue
            ok = False
            try:
                code, _, _ = _run(c, "cp -a -- %s %s" % (shlex.quote(src), shlex.quote(dst)), 600)
                ok = code == 0
            except Exception:
                ok = False
            if not ok:
                if sshfs_xfer._remote_exists(sftp, dst):
                    try:
                        _rm_rf(sftp, dst)           # 清掉 cp 失败时留下的半成品
                    except Exception:
                        pass
                _cp_sftp(sftp, src, dst)
            created.append(dst)
        return {"count": len(names), "created": created}        # created：新生成的副本路径，撤销就是删掉它们
    return _fs_op(alias, go)


def fs_symlink(alias, paths, dest):
    """在 dest 目录里为 paths 创建符号链接（同名自动加序号，不覆盖）。返回 created（新生成的链接路径，撤销即删除）。"""
    dest = posixpath.normpath(dest)
    ps = _tops(paths)
    if any(_bad_name(posixpath.basename(p)) or not p.startswith("/") for p in ps) or not dest.startswith("/"):
        return {"ok": False, "error": "路径不对。"}

    def go(sftp, c):
        d = sftp.normalize(dest)
        is_win = detect_os(c) == "Windows"
        created = []
        for src in ps:
            name = posixpath.basename(src)
            dst = sshfs_xfer._unique_remote(sftp, posixpath.join(d, name))
            if is_win:
                wsrc = re.sub(r"^/([A-Za-z]:)", r"\1", src).replace("/", "\\")
                wdst = re.sub(r"^/([A-Za-z]:)", r"\1", dst).replace("/", "\\")
                q = lambda s: "'" + s.replace("'", "''") + "'"       # noqa: E731
                ps_cmd = "New-Item -ItemType SymbolicLink -Path %s -Target %s -Force | Out-Null" % (q(wdst), q(wsrc))
                enc = base64.b64encode(("$ErrorActionPreference='Stop'; " + ps_cmd).encode("utf-16-le")).decode()
                code, _, err = _run(c, "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + enc, 30)
                if code != 0:
                    raise ValueError("创建链接失败（Windows 需开启开发者模式或管理员权限）：%s" % ((err or "").strip()[:120] or code))
            else:
                code, _, err = _run(c, "ln -s -- %s %s" % (shlex.quote(src), shlex.quote(dst)), 30)
                if code != 0:
                    try:
                        sftp.symlink(src, dst)
                    except Exception:                                # noqa: BLE001
                        raise ValueError("创建链接失败：%s" % ((err or "").strip()[:120] or code))
            created.append(dst)
        return {"count": len(created), "created": created}
    return _fs_op(alias, go)


def fs_move_paths(alias, pairs):
    """按完整路径移动：[[from, to], ...]。目标已存在就自动加序号，不覆盖。撤销移动/重命名用。返回实际落点 pairs。"""
    def go(sftp, c):
        out = []
        for a, b in pairs:
            dst = sshfs_xfer._unique_remote(sftp, b)
            sftp.rename(a, dst)
            out.append([a, dst])
        return {"count": len(out), "pairs": out}
    return _fs_op(alias, go)


def fs_rm_paths(alias, paths):
    """按完整路径递归删除。撤销“复制”用（删掉当时生成的副本）。"""
    def go(sftp, c):
        for p in paths:
            _rm_rf(sftp, p)
        return {"count": len(paths)}
    return _fs_op(alias, go)
