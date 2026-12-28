# -*- coding: utf-8 -*-
"""列目录：小助手优先，不行就走 SFTP。"""
import posixpath
import re
import stat as statmod
import paramiko

from . import sshfs_edit
from majing.core import sshagent
from majing.core.sshconf import _put_status
from majing.core.sshconn import _login_stop, detect_os
from majing.core.sshpool import NoSftp, _drop, _lease, _link_lost, _session, err_text


CMD_CLOSE, CMD_NAME, CMD_OPENDIR, CMD_READDIR, CMD_STATUS = (getattr(paramiko.sftp, "CMD_" + n) for n in ("CLOSE", "NAME", "OPENDIR", "READDIR", "STATUS"))      # 不写成 import：运行时编号会变，所有人要重下整包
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
        if sshfs_edit._SAVE_TMP.match(a.filename):                  # 保存时的临时文件，一闪而过，不显示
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
