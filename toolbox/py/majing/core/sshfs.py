# -*- coding: utf-8 -*-
"""远程文件：列目录、增删改移、安全保存、搜索、压缩解压、上传下载。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import contextlib
import hashlib
import logging
import os
import posixpath
import re
import shlex
import stat as statmod
import sys
import tarfile
import tempfile
import threading
import time

import paramiko
from majing.core import localhost, sshagent
from majing.core.sshconf import _LOCK, _data_dir, _put_status
from majing.core.sshconn import _login_stop, _params, _run, _run_long, connect, detect_os
from majing.core.sshpool import NoSftp, _drop, _lease, _link_lost, _session, err_text, exec_client

CMD_CLOSE, CMD_NAME, CMD_OPENDIR, CMD_READDIR, CMD_STATUS = (getattr(paramiko.sftp, "CMD_" + n) for n in ("CLOSE", "NAME", "OPENDIR", "READDIR", "STATUS"))      # 不写成 import：运行时编号会变，所有人要重下整包

log = logging.getLogger("majing.ssh")


_WIN_CWD = re.compile(r"^/[A-Za-z]:")


def _link_targets(sftp, cwd, items):
    """符号链接：列目录给的是链接本身（lstat），只能知道“它是个链接”，要 stat 一下才知道指向文件夹还是文件。
    不处理的话，指向文件夹的链接会被当成文件：图标不对、点开还提示“这是文件夹”。最多解析 300 个（Windows 那边是本机直接看，多给些），解析不了的是 None。"""
    out, n, cap = {}, 0, 5000 if _WIN_CWD.match(cwd) else 300
    for a in items:
        if statmod.S_ISLNK(a.st_mode or 0):
            n += 1
            if n > cap:
                break
            try:
                out[a.filename] = sftp.stat(posixpath.join(cwd, a.filename))
            except Exception:                            # noqa: BLE001
                out[a.filename] = None
    return out


def _listdir(sftp, path):
    """和 listdir_attr 一样，但“继续读”连着发几个、关闭不等回应：四趟来回变成两趟。"""
    _, msg = sftp._request(CMD_OPENDIR, sftp._adjust_cwd(path))
    handle = msg.get_binary()
    out, st = [], {"flying": 0, "end": False, "err": None}

    class Sink:
        @staticmethod
        def _async_response(t, m, num):
            st["flying"] -= 1
            if t == CMD_NAME:
                for _ in range(m.get_int()):
                    name, longname = m.get_text(), m.get_text()
                    a = paramiko.SFTPAttributes._from_msg(m, name, longname)
                    if name not in (".", ".."):
                        out.append(a)
                return
            st["end"] = True
            if t == CMD_STATUS:
                try:
                    sftp._convert_status(m)
                except EOFError:
                    pass
                except OSError as e:
                    st["err"] = e
    while not st["end"] or st["flying"]:
        while not st["end"] and st["flying"] < 3:
            st["flying"] += 1
            sftp._async_request(Sink, CMD_READDIR, handle)
        sftp._read_response()
    sftp._async_request(type(None), CMD_CLOSE, handle)
    if st["err"] and not out:
        raise st["err"]
    return out


def _agent(alias):
    """(连接, 能用的小助手或 None)。还没有就在后台起一个，这一次先走 SFTP。"""
    c = _session(alias)[0]
    a = sshagent.of(c)
    if a is None:
        sshagent.start(alias, c, lambda x: detect_os(x) == "Windows")
    return c, a


_AGENT_ERR = {"perm": PermissionError, "none": FileNotFoundError}


def fs_list(alias, path="", deep=False):
    """列目录。deep：有小助手时顺带把下一层也读好，稍后经 sshagent.on_sub 送来（返回里 deep=True 表示会送）。"""
    links, cli = {}, None
    if path.startswith("/"):
        path = "/" + posixpath.normpath(path).lstrip("/")
    try:
        try:
            if path.startswith("/"):
                cli, ag = _agent(alias)
                r = ag.call("ls", p=path, deep=bool(deep)) if ag else None
                if r and "e" in r[0]:
                    ents = sshagent.entries(r[0]["e"])
                    return {"ok": True, "path": path, "entries": ents, "deep": bool(deep), **_via(cli)}
                if r and r[0].get("err") in _AGENT_ERR:
                    raise _AGENT_ERR[r[0]["err"]]
            with _lease(alias) as (cli, sftp):
                cwd = path if path.startswith("/") else sftp.normalize(path or ".")
                items = _listdir(sftp, cwd)
                links = _link_targets(sftp, cwd, items)
        except (OSError, EOFError, paramiko.SSHException) as e:
            if not _link_lost(e):                                # 没权限、不存在：连接是好的；刚去连就没连上：再连一遍只会多一次失败登录
                raise
            _drop(alias, cli, soft=True)
            with _lease(alias) as (cli, sftp):
                cwd = path if path.startswith("/") else sftp.normalize(path or ".")
                items = _listdir(sftp, cwd)
                links = _link_targets(sftp, cwd, items)
    except NoSftp as e:
        return {"ok": False, "error": str(e), "nosftp": True}
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})       # 连不上就把这台主机的状态点同步成失败
        return {"ok": False, "error": str(e), "conn": True, "stop": _login_stop(e)}      # stop：再试也没用，界面别自动重试
    except PermissionError:
        return {"ok": False, "error": "没有权限打开这个目录。"}
    except FileNotFoundError:
        return {"ok": False, "error": "目录不存在。"}
    except Exception as e:
        return {"ok": False, "error": err_text(e) if _link_lost(e) else "读取目录失败：%s" % e}
    ents = []
    for a in items:
        if _SAVE_TMP.match(a.filename):                  # 保存时的临时文件，一闪而过，不显示
            continue
        if a.filename in links and links[a.filename] is None and _WIN_CWD.match(cwd):
            continue                                     # Windows 为老程序留的“Application Data”之类，谁都打不开，资源管理器里也不显示
        t = links.get(a.filename) or a                   # 符号链接用目标的信息（是不是文件夹、大小、时间）
        e = {"name": a.filename, "dir": statmod.S_ISDIR(t.st_mode or 0), "size": t.st_size or 0, "mtime": t.st_mtime or 0}
        if statmod.S_ISLNK(a.st_mode or 0):
            e["link"] = True
        ents.append(e)
    ents.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return {"ok": True, "path": cwd, "entries": ents, **_via(cli)}


def _via(cli):
    """实际连上的地址（内网超时会自动换公网）、是不是内网、用什么登录的。"""
    ta = getattr(cli, "tb_addr", None)
    return {"addr": {"host": ta["host"], "port": ta["port"]} if ta else None, "internal": bool(getattr(cli, "tb_internal", False)), "via": getattr(cli, "tb_via", None)}


def fs_find_module(alias, roots, parts):
    """编辑器代码跳转用：在这些目录里依次找 Python 模块 a/b/c 的源文件，一趟来回。没有小助手返回 ok=False，前端自己一层层找。"""
    try:
        _, ag = _agent(alias)
        r = ag.call("find", roots=[str(x) for x in roots][:60], parts=[str(x) for x in parts][:12]) if ag else None
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e), "conn": isinstance(e, ConnectionError)}
    return {"ok": True, "path": r[0].get("path")} if r and "path" in r[0] else {"ok": False, "error": ""}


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
            if _remote_exists(sftp, path):
                raise CantShow("exists", "已经有同名的文件或文件夹了。") from None
            raise
    return _fs_op(alias, go)


# ------------------------------------------------------------------ 远程文件操作（重命名 / 删除 / 复制 / 移动）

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
        if new != old and _remote_exists(sftp, dst):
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
            dst = _unique_remote(sftp, posixpath.join(files, n))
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
            dst = _unique_remote(sftp, orig)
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
        ag = _agent(alias)[1]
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
                dst = _unique_remote(sftp, posixpath.join(dest, posixpath.basename(src)))
                if localhost.is_local(alias):
                    localhost.move(src, dst)
                else:
                    sftp.rename(src, dst)
                pairs.append([src, dst])
    out = _fs_op(alias, go)
    dirs = {}
    if not out.get("conn"):
        for d in dict.fromkeys([dest] + [posixpath.dirname(p) for p in ps]):
            x = fs_list(alias, d)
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
            dst = _unique_remote(sftp, posixpath.join(d, n))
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
                if _remote_exists(sftp, dst):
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
            dst = _unique_remote(sftp, posixpath.join(d, name))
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
            dst = _unique_remote(sftp, b)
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


# ------------------------------------------------------------------ 压缩 / 解压（在对方机器上做，不经过本机）
_PY_UNZIP = r'''
import os, shutil, sys, time, zipfile
arc, dest, skip = sys.argv[1], sys.argv[2], sys.argv[3] == "1"

def fix(info):
    n = info.filename
    if info.flag_bits & 0x800:
        return n
    try:
        raw = n.encode("cp437")
    except UnicodeEncodeError:
        return n
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return n

root = os.path.realpath(dest)
with zipfile.ZipFile(arc) as z:
    for info in z.infolist():
        name = fix(info).replace("\\", "/").lstrip("/")
        target = os.path.realpath(os.path.join(dest, name))
        if target != root and not target.startswith(root + os.sep):
            continue
        if name.endswith("/"):
            os.makedirs(target, exist_ok=True)
            continue
        if skip and os.path.lexists(target):
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with z.open(info) as s, open(target, "wb") as o:
            shutil.copyfileobj(s, o)
        mode = (info.external_attr >> 16) & 0o777
        if mode:
            os.chmod(target, mode)
        try:
            t = time.mktime(info.date_time + (0, 0, -1))
            os.utime(target, (t, t))
        except Exception:
            pass
'''
_PY_ZIP = r'''
import os, sys, zipfile
out, names = sys.argv[1], sys.argv[2:]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
    for n in names:
        if os.path.isdir(n) and not os.path.islink(n):
            z.write(n, n.rstrip("/") + "/")
            for d, ds, fs in os.walk(n):
                for x in ds:
                    p = os.path.join(d, x)
                    if not os.path.islink(p):
                        z.write(p, p + "/")
                for x in fs:
                    z.write(os.path.join(d, x))
        else:
            z.write(n)
'''
_ARC_EXT = [(".tar.gz", "tar"), (".tgz", "tar"), (".tar.bz2", "tar"), (".tbz2", "tar"), (".tar.xz", "tar"), (".txz", "tar"), (".tar.zst", "tar"), (".tar.lz", "tar"),
            (".tar", "tar"), (".zip", "zip"), (".jar", "zip"), (".7z", "7z"), (".rar", "rar"), (".gz", "gz"), (".bz2", "bz2"), (".xz", "xz")]


def _arc_kind(name):
    low = name.lower()
    for ext, kind in _ARC_EXT:
        if low.endswith(ext):
            return kind, name[:-len(ext)] or name
    return None, name


def _extract_script(kind, arc, dest, here):
    import shlex
    q = shlex.quote
    A, D = q(arc), q(dest)
    stem = q(posixpath.join(dest, _arc_kind(posixpath.basename(arc))[1]))
    if kind == "zip":
        return ("if command -v python3 >/dev/null 2>&1; then python3 -c %s %s %s %s; "
                "elif command -v unzip >/dev/null 2>&1; then unzip -q -n %s -d %s; "
                "elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; "
                "elif command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; "
                "else echo '服务器上没有可用的解压工具（python3 / unzip / 7z）' >&2; exit 127; fi"
                % (q(_PY_UNZIP), A, D, "1" if here else "0", A, D, A, D, D, A))
    if kind == "tar":
        if here:
            return "tar --skip-old-files -xf %s -C %s 2>/dev/null || tar -xkf %s -C %s" % (A, D, A, D)
        return "tar -xf %s -C %s" % (A, D)
    if kind == "7z":
        return ("if command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; elif command -v 7za >/dev/null 2>&1; then 7za x -y -aos -o%s %s >/dev/null; "
                "elif command -v 7zr >/dev/null 2>&1; then 7zr x -y -aos -o%s %s >/dev/null; elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; "
                "else echo '服务器上没有 7z（可以先 apt install p7zip-full）' >&2; exit 127; fi" % (D, A, D, A, D, A, A, D))
    if kind == "rar":
        return ("if command -v unrar >/dev/null 2>&1; then unrar x -y -o- %s %s/; elif command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; "
                "elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; else echo '服务器上没有 unrar 或 7z' >&2; exit 127; fi" % (A, D, D, A, A, D))
    tool = {"gz": "gzip", "bz2": "bzip2", "xz": "xz"}[kind]
    return "%s -dc %s > %s" % (tool, A, stem) if not here else "[ -e %s ] && echo '同名文件已存在，没有覆盖' >&2 && exit 1; %s -dc %s > %s" % (stem, tool, A, stem)


def fs_extract(alias, parent, names, here=False):
    """解压 parent 里的 names。默认解到和压缩包同名的新文件夹里（重名自动加序号，不会覆盖任何东西）；here=True 解到当前文件夹，已有同名文件跳过不覆盖。
    zip 优先用对方的 python3 解（国内常见的 GBK 文件名压缩包也能解对），没有 python3 再用 unzip/bsdtar/7z。返回 created（新生成的文件夹，撤销就是删掉它们）。"""
    def go(sftp, c):
        created = []
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            kind, stem = _arc_kind(n)
            if not kind:
                raise ValueError("不支持解压这种文件：%s（支持 zip / tar / tar.gz / tar.bz2 / tar.xz / 7z / rar / gz / bz2 / xz）" % n)
            arc = posixpath.join(parent, n)
            dest = parent if here else _unique_remote(sftp, posixpath.join(parent, stem), True)
            if not here:
                sftp.mkdir(dest)
            if detect_os(c) == "Windows":
                cmd = _win_tar(parent, "-xkf" if here else "-xf", n, "-C", "./" + posixpath.relpath(dest, parent))
            else:
                cmd = "sh -c " + _q(_extract_script(kind, arc, dest, here))
            code, out, err = _run_long(c, cmd)
            if code != 0:
                if not here:
                    try:
                        sftp.rmdir(dest)                      # 没解出东西就别留一个空文件夹
                    except Exception:                         # noqa: BLE001
                        pass
                raise ValueError("解压“%s”失败：%s" % (n, (err or out).strip()[-300:] or "退出码 %s" % code))
            if not here:
                created.append(dest)
        return {"count": len(names), "created": created}
    return _fs_op(alias, go)


def _q(s):
    import shlex
    return shlex.quote(s)


def _win_tar(cwd, *args):
    """Windows 主机没有 sh，用系统自带的 tar.exe（Win10 起都有，zip / tar / 7z 都认）。默认 shell 可能是 cmd 也可能是 PowerShell，编码后两边都能跑。"""
    q = lambda s: "'" + s.replace("'", "''") + "'"               # noqa: E731
    ps = "$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;Set-Location -LiteralPath %s;& \"$env:SystemRoot\\System32\\tar.exe\" %s;exit $LASTEXITCODE" % (
        q(re.sub(r"^/([A-Za-z]:)$", r"\1/", cwd).lstrip("/") if re.match(r"^/[A-Za-z]:", cwd) else cwd), " ".join(q(a) for a in args))
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps.encode("utf-16-le")).decode()


# ---- 压缩包里有什么（只列目录，不解压）
ARC_ITEMS = 3000


def _zip_name(i):
    """没打 UTF-8 标志的中文名：先按 UTF-8 认，不行按 GBK（和解压时一样）。"""
    if i.flag_bits & 0x800:
        return i.filename.removeprefix("./")
    try:
        raw = i.filename.encode("cp437")
    except UnicodeEncodeError:
        return i.filename
    for e in ("utf-8", "gb18030"):
        try:
            return raw.decode(e).removeprefix("./")
        except UnicodeDecodeError:
            pass
    return i.filename


def _tar_rows(out):
    """tar -tv 的输出 -> [[名字, 大小, 是不是文件夹]]。GNU 和 bsdtar 的列不一样，都从「日期 时间」后面取名字。"""
    rows = []
    for ln in out.splitlines():
        m = re.match(r"^([-dlhcbps])\S*\s+.*?(\d+)\s+(?:\d{4}-\d\d-\d\d \d\d:\d\d(?::\d\d)?|[A-Z][a-z]{2}\s+\d+\s+[\d:]+) (.+)$", ln)
        if m:
            name = m.group(3).split(" -> ")[0] if m.group(1) == "l" else m.group(3)
            rows.append([name[2:] if name.startswith("./") else name, int(m.group(2)), m.group(1) == "d"])
    return [r for r in rows if r[0]]


def fs_arc_list(alias, path):
    """列出压缩包里的文件：zip 只读文件尾部的目录，多大都快；tar 要从头扫，最多扫 12 秒，扫到哪算哪。"""
    kind = _arc_kind(posixpath.basename(path))[0]

    def go(sftp, c):
        size = sftp.stat(path).st_size or 0
        if kind == "zip":
            import zipfile
            with sftp.open(path, "rb", 65536) as f:
                try:
                    with zipfile.ZipFile(f) as z:
                        infos = z.infolist()
                        rows = [[_zip_name(i), i.file_size, i.is_dir()] for i in infos[:ARC_ITEMS]]
                        return {"items": rows, "count": sum(not i.is_dir() for i in infos), "total": sum(i.file_size for i in infos), "more": len(infos) > ARC_ITEMS, "size": size}
                except zipfile.BadZipFile:
                    raise CantShow("view", "压缩包不完整或已损坏") from None
        if kind == "tar" and detect_os(c) != "Windows":
            _, out, err = _run_long(c, "sh -c " + _q("export LC_ALL=C.UTF-8; T=$(command -v timeout >/dev/null 2>&1 && echo timeout 12); Q=$(tar --version 2>/dev/null | grep -q GNU && echo --quoting-style=literal); "
                                                      "$T tar -tvf %s $Q 2>/dev/null | head -n %d; echo MJEND" % (_q(path), ARC_ITEMS + 1)), 20, cap=4 << 20)       # Mac 自带的 tar 不认 --quoting-style
            rows = _tar_rows(out)
            if rows:
                more = len(rows) > ARC_ITEMS
                return {"items": rows[:ARC_ITEMS], "count": sum(not r[2] for r in rows), "total": sum(r[1] for r in rows), "more": more, "size": size}
        raise CantShow("view", "看不了这种压缩包里的内容")
    return _fs_op(alias, go)


def fs_archive(alias, parent, names, kind="zip"):
    """把 parent 里的 names 压缩成一个包放在同一个文件夹里（重名自动加序号）。kind: zip | tgz。返回 created=[包路径]。"""
    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
        if len(names) == 1:
            stem = names[0]
            base, ext = posixpath.splitext(stem)
            if base and not statmod.S_ISDIR(sftp.stat(posixpath.join(parent, stem)).st_mode or 0) and not stem.startswith(".") and 1 < len(ext) <= 6:
                stem = base
        else:
            stem = posixpath.basename(parent.rstrip("/")) or "压缩包"
        ext = ".zip" if kind == "zip" else ".tar.gz"
        out = _unique_remote(sftp, posixpath.join(parent, stem + ext))
        rel = posixpath.basename(out)
        args = " ".join(_q(n) for n in names)
        win = detect_os(c) == "Windows"
        if win:
            cmd = _win_tar(parent, "-a", *(("--options", "hdrcharset=UTF-8") if kind == "zip" else ()), "-cf", rel, *("./" + n if n[0] in "-@" else n for n in names))      # 按后缀决定压成 zip 还是 tar.gz
        elif kind == "zip":
            # 优先 python3：它给非 ASCII 文件名打 UTF-8 标志，Windows/macOS 打开中文名才不乱码；Info-ZIP 的 zip 在 POSIX 语言环境下不打标志（要加 -UN=UTF8）
            cmd = ("cd %s && if command -v python3 >/dev/null 2>&1; then python3 -c %s %s %s; "
                   "elif command -v zip >/dev/null 2>&1; then zip -UN=UTF8 -rq %s -- %s 2>/dev/null || zip -rq %s -- %s; "
                   "else echo '服务器上没有 python3 或 zip，没法压缩' >&2; exit 127; fi") % (_q(parent), _q(_PY_ZIP), _q(rel), args, _q(rel), args, _q(rel), args)
        else:
            cmd = "cd %s && tar -czf %s -- %s" % (_q(parent), _q(rel), args)
        code, o, e = _run_long(c, cmd if win else "sh -c " + _q(cmd))
        if code != 0:
            try:
                sftp.remove(out)                              # 清掉压到一半的半成品
            except Exception:                                 # noqa: BLE001
                pass
            raise ValueError("压缩失败：%s" % ((e or o).strip()[-300:] or "退出码 %s" % code))
        return {"count": len(names), "created": [out]}
    return _fs_op(alias, go)


# ------------------------------------------------------------------ 在编辑器里打开/保存远程文本文件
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


class CantShow(ValueError):
    """不能当文本打开，但能下载。why：big 太大 / bin 不是文本。"""
    def __init__(self, why, text):
        super().__init__(text)
        self.why = why


def fs_read_text(alias, path, progress=None):
    """读远程文本文件。progress(已读字节, 总字节)：分块读取，每块回调一次，给编辑器画进度条。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        if size > EDIT_LIMIT:
            raise CantShow("big", "文件有 %.1f MB，太大了，没法在编辑器里打开" % (size / 1048576))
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
            raise CantShow("bin", "这种文件没法预览")
        text, enc = _decode_text(data)
        return {"text": text, "encoding": enc, "size": len(data), "mtime": st.st_mtime or 0, "rev": _rev(st, data)}
    try:
        ag = _agent(alias)[1]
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
    r = _fs_op(alias, go)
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
    r = _fs_op(alias, go)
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
    """编辑器保存。编码沿用打开时识别的那个；base_rev 是打开（或上次保存）时的版本号，对不上就返回 conflict 而不是覆盖。
    新内容用原来的编码存不下时返回 unencodable，绝不拿问号顶替。"""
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
        return _save_result(_fs_op(alias, go))


BYTES_LIMIT = 200 * 1024 * 1024         # 工作台（VS Code）按字节读文件的上限；更大的请下载或用命令行


def fs_stat(alias, path):
    """给 VS Code 工作台的文件系统用：是文件还是文件夹、大小、修改时间。"""
    def go(sftp, c):
        st = sftp.stat(path)
        return {"dir": statmod.S_ISDIR(st.st_mode or 0), "size": st.st_size or 0, "mtime": st.st_mtime or 0, "mode": st.st_mode or 0}
    return _fs_op(alias, go)


def fs_read_bytes(alias, path, limit=None, png=None):
    """按原始字节读整个文件（base64），不做任何解码，编码交给编辑器去猜。并发预取，千兆内网能跑满。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        cap = min(int(limit), BYTES_LIMIT) if limit else BYTES_LIMIT           # 预览按类型给更小的上限（图片/PDF/表格），免得在界面里 base64 一个几百 MB 的文件
        if size > cap:
            raise CantShow("view", "文件有 %.1f MB，太大了，没法在这里预览" % (size / 1048576))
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
    return _fs_op(alias, go)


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
        raise CantShow("view", "图片打不开，可能不完整或格式特殊") from None
    o = io.BytesIO()
    im.save(o, "PNG", compress_level=1)
    return o.getvalue()


def fs_read_image(alias, path, limit=None):
    return fs_read_bytes(alias, path, limit, _to_png)


def fs_write_bytes(alias, path, b64, create=True, overwrite=True):
    """按原始字节写文件（覆盖时保留原来的权限和所有者）。"""
    def go(sftp, c):
        data = base64.b64decode(b64 or "")
        exists = _remote_exists(sftp, path)
        if exists and not overwrite:
            raise FileExistsError("已经有同名文件了。")
        if not exists and not create:
            raise FileNotFoundError(path)
        st = _safe_write(sftp, path, data)
        return {"size": len(data), "mtime": st.st_mtime or 0}
    with _save_lock(alias, path):
        return _save_result(_fs_op(alias, go))


def fs_rename_path(alias, src, dst, overwrite=False):
    """按完整路径重命名/移动（同一台主机内）。overwrite 为假且目标已存在就报错。"""
    def go(sftp, c):
        if _remote_exists(sftp, dst):
            if not overwrite:
                raise FileExistsError("目标已存在。")
            try:
                sftp.posix_rename(src, dst)
                return {}
            except (IOError, OSError):
                _rm_rf(sftp, dst)
        sftp.rename(src, dst)
    r = _fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


def fs_remove_path(alias, path):
    """删一个文件/文件夹：100MB 以内悄悄移进服务器的回收目录，超过的才永久删除（VS Code 删除前已经问过用户了）。"""
    parent, name = posixpath.split(path.rstrip("/"))
    parent = parent or "/"
    r = fs_trash(alias, parent, [name])
    if r.get("conn") or r.get("nosftp"):
        return r
    if not r.get("ok") or r.get("big"):          # 太大，或者这台主机没法进回收目录（Windows 没有 mv）：直接删
        r = fs_delete(alias, parent, [name])
    return r


_SKIP_DIRS = (".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", ".idea", ".mypy_cache", ".pytest_cache", ".tox", "site-packages")


def _search_prep(alias, root):
    """搜索用：返回 (连接, 去掉前导 / 的根目录)；Windows 主机没有 find/grep，直接报错。"""
    c = exec_client(alias)
    if detect_os(c) == "Windows":
        raise ValueError("这台是 Windows 主机，暂不支持在编辑器里搜索（Linux/macOS 主机可以）。")
    return c


_SEARCH_SECS = 20          # 大盘、网络盘上翻一遍要几分钟：到点就把已经找到的交出去
# 优先用 ripgrep（多线程）：PATH 里的 rg，或者装过 VS Code Remote 的服务器上自带的那份。T：本机不等了，服务器上也别一直翻下去
_PICK_RG = ('RG=$(command -v rg 2>/dev/null || ls -d "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/rg "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/linux-*/rg 2>/dev/null | head -n 1); '
            'T=$(command -v timeout >/dev/null 2>&1 && echo timeout %d)' % (_SEARCH_SECS + 5))


def _search_run(c, cmd, **k):
    """搜索命令固定用 sh 跑：登录 shell 是 zsh 的（Mac 默认就是），通配符没匹配到会放弃整条命令，$T 也不会拆成几个词，结果总是空的。"""
    import shlex
    r = _run_long(c, "sh -c " + shlex.quote(cmd), _SEARCH_SECS, cap=24 * 1024 * 1024, partial=True, **k)
    if r[0] not in (0, -1, 9) and not r[1]:
        raise ValueError("搜索失败：%s" % (r[2].strip()[:200] or r[0]))
    return r


_SEARCH_NOW = {}           # 主机 -> 最近一次内容搜索的编号


def fs_search_files(alias, root, limit=30000):
    """列出 root 下的文件（相对路径），给 Ctrl+P 找文件用；跳过 .git、node_modules 等。partial = 时间到了没翻完。"""
    import shlex
    try:
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.search_files(root, _SKIP_DIRS, int(limit))
        c = _search_prep(alias, root)
        prune = " -o ".join("-name %s" % shlex.quote(d) for d in _SKIP_DIRS)
        skip = " ".join("-g %s" % shlex.quote("!" + d) for d in _SKIP_DIRS)
        cmd = ("cd %s || exit 9; %s; if [ -n \"$RG\" ]; then $T \"$RG\" --files --hidden --no-ignore --no-messages %s; else $T find . \\( %s \\) -prune -o -type f -print; fi 2>/dev/null | head -n %d"
               % (shlex.quote(root), _PICK_RG, skip, prune, int(limit) + 1))
        code, out, err = _search_run(c, cmd)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        files = [l[2:] if l.startswith("./") else l for l in out.split("\n") if l.strip()]
        if code == -1 and out and not out.endswith("\n"):
            files.pop()                                          # 最后一行可能只收到一半
        return {"ok": True, "files": files[:limit], "limitHit": len(files) > limit, "partial": code == -1}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}


def fs_search_text(alias, root, pattern, regex=False, case=False, word=False, includes=None, excludes=None, limit=3000):
    """在 root 下按内容搜索（grep -rIn）；同一台又搜了新的，旧的马上停。返回 [{path(相对), line(从 1 起), text}]；每个文件最多 200 处，总共 limit 处。"""
    import shlex
    q = shlex.quote
    me = _SEARCH_NOW[alias] = object()
    try:
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.search_text(root, pattern, regex, case, word, includes, excludes, _SKIP_DIRS, int(limit))
        c = _search_prep(alias, root)
        # 先用 find 挑出要搜的文件（跳过 .git/node_modules 等目录和超过 2MB 的文件，按 include/exclude 通配符过滤），再 4 路并行 grep
        prune = " -o ".join("-name %s" % q(x) for x in _SKIP_DIRS)
        flt = ""
        if includes:
            flt += " \( " + " -o ".join("-name %s" % q(g) for g in includes) + " \)"
        for g in (excludes or []):
            flt += " ! -name %s" % q(g)
        gp = ["grep", "-InH", "--color=never", "-m", "200", "--binary-files=without-match", "-E" if regex else "-F"]
        rg = ["\"$RG\"", "--hidden", "-n", "--no-heading", "--with-filename", "--color", "never", "--max-filesize", "2M", "--max-count", "200", "--no-messages"]
        if regex:
            pass
        else:
            rg.append("-F")
        rg.append("-i" if not case else "-s")
        if not case:
            gp.append("-i")
        if word:
            gp.append("-w"); rg.append("-w")
        for dname in _SKIP_DIRS:
            rg += ["-g", q("!" + dname)]
        for g in (includes or []):
            rg += ["-g", q(g)]
        for g in (excludes or []):
            rg += ["-g", q("!" + g)]
        gp += ["-e", q(pattern)]
        rg += ["-e", q(pattern), "."]
        grep_cmd = "$T find . \( %s \) -prune -o -type f -size -2M%s -print0 2>/dev/null | LC_ALL=C $T xargs -0 -r -P 4 %s" % (prune, flt, " ".join(gp))
        cmd = "cd %s || exit 9; %s; if [ -n \"$RG\" ]; then $T %s; else %s; fi 2>/dev/null | head -n %d" % (q(root), _PICK_RG, " ".join(rg), grep_cmd, int(limit) + 1)
        code, out, err = _search_run(c, cmd, stop=lambda: _SEARCH_NOW.get(alias) is not me)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        res = []
        for ln in out.split("\n"):
            if not ln:
                continue
            a = ln.split(":", 2)
            if len(a) < 3 or not a[1].isdigit():
                continue
            res.append({"path": a[0][2:] if a[0].startswith("./") else a[0], "line": int(a[1]), "text": a[2][:2000]})
        return {"ok": True, "matches": res[:limit], "limitHit": len(res) > limit, "partial": code == -1}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}


def fs_rmdir(alias, path):
    """只删空文件夹。撤销“新建文件夹”用：里面已经放了东西就不删。"""
    def go(sftp, c):
        sftp.rmdir(path)
    r = _fs_op(alias, go)
    if not r["ok"] and not r.get("conn"):
        r["error"] = "这个文件夹里已经有东西了，没有删除。"
    return r


class Cancelled(Exception):
    pass


def _remote_exists(sftp, p):
    try:
        sftp.stat(p)
        return True
    except IOError:
        return False


def _unique_remote(sftp, p, isdir=None):
    """重名就在名字后面加序号。文件夹的点不是扩展名（“数据 v1.5” → “数据 v1.5 (2)”），.tar.gz 这种双扩展名不拆开。"""
    if not _remote_exists(sftp, p):
        return p
    if isdir is None:
        try:
            isdir = statmod.S_ISDIR(sftp.stat(p).st_mode or 0)
        except (IOError, AttributeError):
            isdir = False
    base, ext = (p, "") if isdir else posixpath.splitext(p)
    if posixpath.splitext(base)[1].lower() == ".tar":
        base, ext = base[:-4], base[-4:] + ext
    k = 2
    while _remote_exists(sftp, "%s (%d)%s" % (base, k, ext)):
        k += 1
    return "%s (%d)%s" % (base, k, ext)


def _unique_local(p, reserved=()):
    if not os.path.lexists(p) and os.path.normcase(p) not in reserved:
        return p
    base, ext = os.path.splitext(p)
    k = 2
    while os.path.exists("%s (%d)%s" % (base, k, ext)):
        k += 1
    return "%s (%d)%s" % (base, k, ext)


class _Meter:
    def __init__(self, total, emit, cancelled):
        self.total, self.done, self.emit, self.cancelled = total, 0, emit, cancelled
        self.t0 = self.last = time.time()
        self.file = ""

    def step(self, n):
        self.done += n
        if self.cancelled():
            raise Cancelled()
        now = time.time()
        if now - self.last >= 0.25:
            self.last = now
            self.emit({"sent": self.done, "total": self.total, "speed": self.done / max(now - self.t0, 0.001), "file": self.file})


def _upload_tar(c, ag, locals_, dest, total, emit, stop):
    """先解到目标文件夹里的一个临时目录（磁盘满、断线都只坏它），tar 说全写好了，再改名放到位。"""
    names = [os.path.basename(os.path.normpath(p)) for p in locals_]
    if len(set(names)) != len(names) or any(_bad_name(n) for n in names):
        raise ValueError("有重名的文件，分开传。")
    m = _Meter(total, emit, stop.is_set)
    ch = c.get_transport().open_session(timeout=15)
    tmp, count, err = "", 0, b""
    try:
        ch.settimeout(60)
        ch.exec_command('d=$(mktemp -d %s/.mj-up.XXXXXXXX) || exit 1; echo "$d"; exec tar -xmf - --no-same-owner -C "$d"' % shlex.quote(dest))

        class Out:
            def write(self, b):
                if ch.exit_status_ready():
                    raise EOFError
                ch.sendall(b)
                return len(b)

        def norm(t):
            nonlocal count
            t.uid = t.gid = 0
            t.uname = t.gname = ""
            t.mode = 0o755 if t.isdir() else 0o644
            if stop.is_set():
                raise Cancelled()
            if t.isfile():
                count += 1
                m.file = posixpath.basename(t.name)
                m.step(t.size)
            return t if t.isdir() or t.isfile() else None
        try:
            with tarfile.open(fileobj=Out(), mode="w|", format=tarfile.GNU_FORMAT, encoding="utf-8", errors="surrogateescape", dereference=True) as t:
                for p, n in zip(locals_, names):
                    t.add(os.path.normpath(p), n, filter=norm)
        except EOFError:
            pass                                                 # 对方先退了（没权限、磁盘满）：下面读它说了什么
        ch.shutdown_write()
        out = b""
        while True:
            b = ch.recv(4096)
            if not b:
                break
            out += b
        while ch.recv_stderr_ready():
            err += ch.recv_stderr(4096)
        tmp = out.decode("utf-8", "replace").strip()
        if ch.recv_exit_status() != 0:
            raise IOError(err.decode("utf-8", "replace").strip()[-300:] or "对方没有写完")
        r = ag.call("mv", ps=[posixpath.join(tmp, n) for n in names], d=dest)
        if not r or r[0].get("err1") or len(r[0].get("pairs", ())) != len(names):
            raise IOError(r[0]["err1"][2] if r and r[0].get("err1") else "没能放到目标文件夹")
        emit({"sent": total, "total": total, "speed": 0, "file": ""})
        return {"ok": True, "count": count}
    finally:
        ch.close()
        if re.search(r"/\.mj-up\.\w{8}$", tmp):
            threading.Thread(target=lambda: _run(c, "rm -rf -- " + shlex.quote(tmp), 20), daemon=True).start()


def upload(alias, locals_, remote_dir, emit, cancelled):
    """把本地文件/文件夹传到对方的 remote_dir。已有同名就自动改名，不覆盖。返回 {ok, count, error}。
    小文件打成一条流传过去再解开（一个个传，每个要来回五六趟）；大文件自己开一条连接多通道传，别把打开文件挤慢。"""
    from majing.core import xfer
    n = size = 0
    for p in locals_:
        for root, _d, files in (os.walk(p) if os.path.isdir(p) else [(os.path.dirname(p), [], [os.path.basename(p)])]):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(root, f))
                    n += 1
                except OSError:
                    pass
    small = size <= 4 << 20 or (n > 1 and size / n < 1 << 20)
    stop, done = threading.Event(), threading.Event()

    def watch():
        while not done.wait(0.2):
            if cancelled():
                stop.set()
                return
    threading.Thread(target=watch, daemon=True).start()
    try:
        c, ag = _agent(alias) if small else (None, None)
        if ag:
            return _upload_tar(c, ag, locals_, posixpath.normpath(remote_dir), size, emit, stop)
        r = xfer.upload(alias, locals_, remote_dir, parallel=8, emit=emit, stop=stop)
    except (ConnectionError, NoSftp) as e:
        return {"ok": False, "error": str(e)}
    except Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": "上传失败：%s" % e}
    finally:
        done.set()
    if stop.is_set():
        return {"ok": False, "error": "已取消。", "cancelled": True}
    if not r["ok"]:
        bad = r["failed"]
        return {"ok": False, "count": r["uploaded"], "error": r.get("error") or "%d 个文件没传上去：%s：%s" % (len(bad), os.path.basename(bad[0]["file"]), bad[0]["error"])}
    return {"ok": True, "count": r["uploaded"]}


class ClipSource:
    """“复制服务器上的文件”的数据来源（给 vclip 用）：复制时什么都不读；粘贴时系统才来要文件清单和内容，这时才连服务器读。
    用一条独立的连接（不占文件页那条长连接），断了会在下次读的时候自动重连；剪贴板被顶掉时 close()。"""

    def __init__(self, alias, items):
        self.alias, self.items = alias, items
        self._c = self._sftp = None
        self._ents = []
        self._listed = False
        self._list_lock = threading.RLock()

    def _conn(self):
        t = self._c.get_transport() if self._c else None
        if self._sftp is None or t is None or not t.is_active():
            self.close()
            self._c, _ = connect(_params(self.alias))
            self._sftp = self._c.open_sftp()
        return self._sftp

    def prefetch(self):
        """后台先把文件清单列好（拖出去时用：用户一松手系统就要清单，现列大目录会让界面等很久）。"""
        threading.Thread(target=lambda: self._safe_list(), daemon=True).start()

    def _safe_list(self):
        try:
            self.list_entries()
        except Exception:                                            # noqa: BLE001
            pass

    def list_entries(self):
        with self._list_lock:
            if self._listed:
                return self._ents
            self._ents = self._do_list()
            self._listed = True
            return self._ents

    def _find_dir(self, it):
        """一条 find 命令列完整棵目录（Linux/macOS）：比逐层 SFTP listdir 快几十倍；出错返回 None 让调用方退回逐层列。"""
        import shlex
        cmd = "find %s -printf '%%y\\t%%Y\\t%%s\\t%%T@\\t%%P\\0' 2>/dev/null" % shlex.quote(it["path"])
        try:
            _i, so, _e = self._c.exec_command(cmd, timeout=600)
            raw = so.read()
            if so.channel.recv_exit_status() not in (0, 1) or not raw:
                return None
        except Exception:                                            # noqa: BLE001
            return None
        out = []
        for rec in raw.split(b"\x00"):
            if not rec:
                continue
            try:
                y, yy, size, mt, rel = rec.decode("utf-8", "replace").split("\t", 4)
            except ValueError:
                continue
            if not rel:                                              # 起点本身
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": float(mt or 0), "path": it["path"]})
                continue
            full = posixpath.join(it["path"], rel)
            if y == "d" or (y == "l" and yy == "d"):
                if y == "l":
                    continue                                         # 指向文件夹的符号链接不展开（避免绕圈）
                out.append({"rel": it["name"] + "/" + rel, "isdir": True, "size": 0, "mtime": float(mt or 0), "path": full})
            else:
                sz = int(size or 0)
                if y == "l":                                         # 符号链接：读的是它指向的文件，大小要取目标的
                    try:
                        sz = self._sftp.stat(full).st_size or 0
                    except Exception:                                # noqa: BLE001
                        continue
                out.append({"rel": it["name"] + "/" + rel, "isdir": False, "size": sz, "mtime": float(mt or 0), "path": full})
        return out

    def _do_list(self):
        sftp = self._conn()
        out = []

        def walk(rpath, rel):
            for a in sorted(sftp.listdir_attr(rpath), key=lambda x: x.filename):
                p, r = posixpath.join(rpath, a.filename), rel + "/" + a.filename
                if statmod.S_ISDIR(a.st_mode or 0):
                    out.append({"rel": r, "isdir": True, "size": 0, "mtime": a.st_mtime or 0, "path": p})
                    walk(p, r)
                else:
                    out.append({"rel": r, "isdir": False, "size": a.st_size or 0, "mtime": a.st_mtime or 0, "path": p})
        for it in self.items:
            if it["dir"]:
                got = self._find_dir(it)
                if got is not None:
                    out.extend(got)
                    continue
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": 0, "path": it["path"]})
                walk(it["path"], it["name"])
            else:
                st = sftp.stat(it["path"])
                out.append({"rel": it["name"], "isdir": False, "size": st.st_size or 0, "mtime": st.st_mtime or 0, "path": it["path"]})
        return out

    def open(self, i):
        e = self._ents[i]
        f = self._conn().open(e["path"], "rb")
        try:
            # 顺序读：并发预取。在途请求数要给够：paramiko 满了就 sleep(0.01) 轮询，48 个时实测只有 ~12 MB/s，
            # 200 以上 ~95 MB/s（1Gbps 内网跑满）；每个请求 32KB，400 个 ≈ 12.8MB，内存有界
            f.prefetch(e["size"], max_concurrent_requests=400)
        except Exception:                                            # noqa: BLE001
            pass
        return f

    def close(self):
        c, self._c, self._sftp = self._c, None, None
        if c is not None:
            try:
                c.close()
            except Exception:                                        # noqa: BLE001
                pass


def download(alias, items, local_dir, emit, cancelled):
    """items: [{path, name, dir}]。保存到 local_dir，同名自动改名。"""
    try:
        c, _ = connect(_params(alias))
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    count = 0
    try:
        sftp = c.open_sftp()
        plan = []
        stack = []
        chosen = set()

        def child(parent, name):
            if not name or name in (".", "..") or os.path.basename(name) != name or "\\x00" in name:
                raise ValueError("无效的远端文件名。")
            target = os.path.join(parent, name)
            if os.path.dirname(os.path.abspath(target)) != os.path.abspath(parent):
                raise ValueError("无效的远端文件路径。")
            return target

        for it in items:
            target = child(local_dir, it["name"])
            dest = _unique_local(target, chosen)
            chosen.add(os.path.normcase(dest))
            if it["dir"]:
                stack.append((it["path"], dest))
            else:
                plan.append((it["path"], dest, sftp.stat(it["path"]).st_size or 0))
        while stack:
            rdir, ldir = stack.pop()
            os.makedirs(ldir, exist_ok=True)
            for a in sftp.listdir_attr(rdir):
                rp = posixpath.join(rdir, a.filename)
                lp = child(ldir, a.filename)
                if statmod.S_ISDIR(a.st_mode or 0):
                    stack.append((rp, lp))
                else:
                    plan.append((rp, lp, a.st_size or 0))
        total = sum(x[2] for x in plan)
        m = _Meter(total, emit, cancelled)
        for rp, lp, _sz in plan:
            m.file = posixpath.basename(rp)
            last = [0]

            def cb(done, _t, last=last):
                m.step(done - last[0]); last[0] = done
            os.makedirs(os.path.dirname(lp), exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".coderbox-", suffix=".part", dir=os.path.dirname(lp))
            os.close(fd)
            try:
                sftp.get(rp, tmp, callback=cb)
                os.replace(tmp, lp)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            count += 1
        emit({"sent": total, "total": total, "speed": 0, "file": ""})
        return {"ok": True, "count": count}
    except Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True}
    except Exception as e:
        return {"ok": False, "error": "下载失败：%s" % e}
    finally:
        c.close()
