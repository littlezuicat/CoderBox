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

from . import sshfs_base, sshfs_list
from majing.core import localhost, sshagent
from majing.core.sshconn import _run, _run_long, detect_os
from majing.core.sshpool import NoSftp


log = logging.getLogger("majing.ssh")


def fs_mkdir(alias, parent, name):
    why = sshfs_base._new_name(parent, name)
    if why:
        return {"ok": False, "error": why}

    def go(sftp, _c):
        path = posixpath.join(parent, name)
        try:
            sftp.mkdir(path)
        except (FileNotFoundError, PermissionError):
            raise
        except IOError:                                  # 重名时服务器只回一句 Failure
            if sshfs_base._remote_exists(sftp, path):
                raise sshfs_base.CantShow("exists", "已经有同名的文件或文件夹了。") from None
            raise
    return sshfs_base._fs_op(alias, go)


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


def _case_only(sftp, src, dst):
    """dst 看着已经有了，其实就是 src 自己，只是大小写不同（Windows、macOS 不分大小写）。"""
    (d, a), (d2, b) = posixpath.split(src), posixpath.split(dst)
    return d == d2 and a != b and a.lower() == b.lower() and b not in sftp.listdir(d)


def fs_rename(alias, parent, old, new):
    new = (new or "").strip()
    why = "名字不合法。" if sshfs_base._bad_old(parent, old) else sshfs_base._new_name(parent, new)
    if why:
        return {"ok": False, "error": why}

    def go(sftp, c):
        dst = posixpath.join(parent, new)
        src = posixpath.join(parent, old)
        if new != old and sshfs_base._lexists(sftp, dst):
            if not _case_only(sftp, src, dst):
                raise ValueError("已经有同名的文件或文件夹了。")
            return sftp.posix_rename(src, dst)
        sftp.rename(src, dst)
    r = sshfs_base._fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败：已经有同名"):
        r["error"] = "已经有同名的文件或文件夹了。"
    return r


def _rm_many(sftp, c, paths):
    """删掉这些路径。走 SFTP 是一个文件一趟来回，几千个文件的文件夹要删好几分钟，所以先让对方自己 rm，剩下的再一个个来、好报出原因。"""
    sshfs_base._in_drive(c, paths)
    if detect_os(c) != "Windows" and all(p.startswith("/") and posixpath.normpath(p).count("/") > 1 for p in paths):
        for part in _chunks([(p,) for p in paths], 60000):
            code, _, err = _run_long(c, "rm -rf -- " + " ".join(shlex.quote(p) for (p,) in part))
            if code != 0:
                log.info("rm 没删干净：%s", err.strip()[:200])
                break
        else:
            return
    elif detect_os(c) == "Windows" and (getattr(c, "tb_addr", None) or {}).get("host") != "127.0.0.1":            # 本机一个个删就很快
        if len(paths) > 1:                                       # 几个里有一个已经不在了，不耽误删别的
            paths = [p for p in paths if sshfs_base._lexists(sftp, p)]
        dirs = [p for p in paths if statmod.S_ISDIR(sftp.lstat(p).st_mode or 0)]             # 链接不算文件夹，走下面
        for part in _chunks([(p,) for p in dirs], 1500):
            q = ",".join("'" + sshfs_base._win_path(p).replace("'", "''") + "'" for (p,) in part)
            _run_long(c, sshfs_base._win_ps("foreach($p in %s){try{[IO.Directory]::Delete($p,$true)}catch{}}" % q))       # 只读、被占用的会剩下，下面接着删并报原因
        paths = [p for p in paths if p not in dirs or sshfs_base._lexists(sftp, p)]
    for p in paths:
        if len(paths) == 1 or sshfs_base._lexists(sftp, p):
            sshfs_base._rm_rf(sftp, p)


def fs_delete(alias, parent, names):
    def go(sftp, c):
        for n in names:
            if sshfs_base._bad_old(parent, n):
                raise ValueError("名字不合法：%s" % n)
        _rm_many(sftp, c, [posixpath.join(parent, n) for n in names])
        return {"count": len(names)}
    return sshfs_base._fs_op(alias, go)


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


def _tree_size_there(c, paths):
    """让对方自己量：[总字节, 条目数]。逐层走 SFTP 的话，几百个子文件夹要问一分多钟。对方的 find 不认 -printf（busybox）时返回 None。"""
    total = [0, 0]
    for part in _chunks([(p,) for p in paths], 60000):
        cmd = "find %s -printf '%%y %%s\\n' 2>/dev/null | head -n %d | awk '{n++; if($1!=\"d\"&&$1!=\"l\")s+=$2} END{printf \"%%.0f %%d\\n\",s,n}'" % (" ".join(shlex.quote(p) for (p,) in part), _TRASH_WALK_MAX + 1)
        code, out, _ = _run(c, "sh -c " + shlex.quote(cmd), 60)
        m = re.match(r"(\d+) (\d+)\s*$", out)
        if code != 0 or not m or not int(m[2]):
            return None
        total = [total[0] + int(m[1]), total[1] + int(m[2])]
    return total


def _trash_there(c, sftp, parent, names, files, info, stamp):
    """一批移进垃圾目录，一趟来回。返回 (移成的 [原路径, 垃圾目录里的路径], 没移成时的原因)。"""
    pairs = list(zip([posixpath.join(parent, n) for n in names], sshfs_base._spread(sftp, files, names, True)))
    done, why, q = [], "", shlex.quote
    for part in _chunks([(a, b, a, b) for a, b in pairs], 60000):
        rows = ["mv -- %s %s && echo MJOK %d && printf '%%s' %s > %s" % (
            q(a), q(b), i, q("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (_quote_path(a), stamp)), q(posixpath.join(info, posixpath.basename(b) + ".trashinfo"))) for i, (a, b, _a, _b) in enumerate(part)]
        _code, out, err = _run_long(c, "sh -c " + q("\n".join(rows)))
        ok = {int(x) for x in re.findall(r"^MJOK (\d+)$", out, re.M)}
        done += [[a, b] for i, (a, b, _a, _b) in enumerate(part) if i in ok]
        if len(ok) < len(part):
            why = "有 %d 个没删掉：%s" % (len(part) - len(ok), (err.strip().splitlines() or ["原因不明"])[0][:160])
    return done, why


def fs_trash(alias, parent, names):
    """删除：100MB 以内的移进对方机器的垃圾目录（可用 fs_restore 恢复），超过的什么都不做、返回 big=True 让前端确认后走 fs_delete。"""
    import shlex

    def go(sftp, c):
        for n in names:
            if sshfs_base._bad_old(parent, n):
                raise ValueError("名字不合法：%s" % n)
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.trash(parent, names, TRASH_LIMIT, _TRASH_WALK_MAX)
        sshfs_base._in_drive(c, [posixpath.join(parent, n) for n in names])
        quick = detect_os(c) == "Linux"
        acc = _tree_size_there(c, [posixpath.join(parent, n) for n in names]) if quick and parent.startswith("/") else None
        for n in names if acc is None else []:
            acc = acc or [0, 0]
            _tree_size(sftp, posixpath.join(parent, n), acc)
            if acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX:
                break
        if acc and (acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX):
            log.info("删除 %s：超过 100MB（或条目太多），需要确认后永久删除", names)
            return {"big": True, "count": 0}
        files, info = _trash_dirs(sftp)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        if quick and info and len(names) > 1:
            pairs, err = _trash_there(c, sftp, parent, names, files, info, stamp)
            return {"count": len(pairs), "pairs": pairs, "big": False, **({"ok": False, "error": err} if err else {})}
        pairs = []
        for n in names:
            src = posixpath.join(parent, n)
            dst = sshfs_base._unique_remote(sftp, posixpath.join(files, n))
            _mv(sftp, c, src, dst)
            try:
                if info:
                    with sftp.open(posixpath.join(info, posixpath.basename(dst) + ".trashinfo"), "w") as f:
                        f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (_quote_path(src), stamp))
            except Exception as e:                          # noqa: BLE001  信息文件写不了不影响恢复
                log.info("写 trashinfo 失败：%s", e)
            pairs.append([src, dst])
        return {"count": len(pairs), "pairs": pairs, "big": False}
    return sshfs_base._fs_op(alias, go)


def _restore_there(c, pairs):
    """一批放回去，一趟来回。返回放好的下标；原位置被占的、出错的留给后面一个个处理。"""
    done, at, q = set(), 0, shlex.quote
    for part in _chunks([(a, b, a, b) for a, b in pairs], 60000):
        rows = []
        for i, (orig, trashed, _a, _b) in enumerate(part):
            info = posixpath.join(posixpath.dirname(posixpath.dirname(trashed)), "info", posixpath.basename(trashed) + ".trashinfo")
            rows.append("[ -e %s ] || [ -L %s ] || { mv -- %s %s && echo MJOK %d && rm -f -- %s; }" % (q(orig), q(orig), q(trashed), q(orig), at + i, q(info)))
        done |= {int(x) for x in re.findall(r"^MJOK (\d+)$", _run_long(c, "sh -c " + q("\n".join(rows)))[1], re.M)}
        at += len(part)
    return done


def fs_restore(alias, pairs):
    """把 fs_trash 移走的东西放回原处（原位置被占了就自动加序号）。pairs 是 fs_trash 返回的 [原路径, 垃圾目录里的路径]。"""
    def go(sftp, c):
        out, left = [], pairs
        if len(pairs) > 3 and detect_os(c) == "Linux":
            done = _restore_there(c, pairs)
            out, left = [pairs[i][0] for i in done], [x for i, x in enumerate(pairs) if i not in done]
        for orig, trashed in left:
            dst = sshfs_base._unique_remote(sftp, orig)
            _mv(sftp, c, trashed, dst)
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
    return sshfs_base._fs_op(alias, go)


# 先整个复制过去，成了才删原来的；没复制完就把半成品清掉、原来的不动。用 .NET 删：碰到目录联接只删它自己，不会把指向的那边删空
_WIN_FAR = r"""$ErrorActionPreference='Stop';$s=%s;$d=%s
function Wipe($p){if((Get-Item -LiteralPath $p -Force).PSIsContainer){[IO.Directory]::Delete($p,$true)}else{Remove-Item -LiteralPath $p -Force}}
try{Copy-Item -LiteralPath $s -Destination $d -Recurse -Force}catch{[Console]::Error.WriteLine($_.Exception.Message);if(Test-Path -LiteralPath $d){Wipe $d};exit 3}
try{Wipe $s}catch{[Console]::Error.WriteLine($_.Exception.Message);exit 4}"""


def _mv(sftp, c, src, dst):
    """改名；换了磁盘改不了名的，让对方自己搬。dst 是已经挑好的、还没人用的名字。"""
    try:
        return sftp.rename(src, dst)
    except (FileNotFoundError, PermissionError):
        raise
    except IOError:
        if not sshfs_base._lexists(sftp, src) or sshfs_base._lexists(sftp, dst):
            raise
        if detect_os(c) == "Windows":
            if src[:3].lower() == dst[:3].lower():               # 同一个盘还改不了名：文件正被占用
                raise ValueError("“%s”正被别的程序占用，或者没有权限。" % posixpath.basename(src)) from None
            q = lambda s: "'" + sshfs_base._win_path(s).replace("'", "''") + "'"          # noqa: E731
            cmd = sshfs_base._win_ps(_WIN_FAR % (q(src), q(dst)))
        else:
            cmd = "mv -- %s %s" % (shlex.quote(src), shlex.quote(dst))
    code, _, err = _run_long(c, cmd)
    if code == 4:
        raise ValueError("“%s”已经复制过去了，但原来的没删干净：%s" % (posixpath.basename(src), err.strip()[-120:]))
    if code != 0:
        raise ValueError("对方磁盘满了。" if _FULL.search(err) else "移动“%s”失败：%s" % (posixpath.basename(src), err.strip()[-120:]))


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
    if any(sshfs_base._bad_name(posixpath.basename(p)) or not p.startswith("/") for p in ps) or not dest.startswith("/"):
        return {"ok": False, "error": "路径不对。"}
    if any(p == dest or dest.startswith(p + "/") for p in ps):
        return {"ok": False, "error": "不能把文件夹移到它自己里面。"}
    r = None
    try:
        ag = sshfs_base._agent(alias)[1]
        r = ag.call("mv", ps=ps, d=dest) if ag else None
    except (OSError, EOFError, paramiko.SSHException, NoSftp):
        pass                                                     # 走下面，由 sshfs_base._fs_op 统一报错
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
                dst = sshfs_base._unique_remote(sftp, posixpath.join(dest, posixpath.basename(src)))
                if localhost.is_local(alias):
                    localhost.move(src, dst)
                else:
                    sshfs_base._in_drive(c, [src])
                    _mv(sftp, c, src, dst)
                pairs.append([src, dst])
    out = sshfs_base._fs_op(alias, go)
    dirs = {}
    if not out.get("conn"):
        for d in dict.fromkeys([dest] + [posixpath.dirname(p) for p in ps]):
            x = sshfs_list.fs_list(alias, d)
            if x.get("ok"):
                dirs[d] = x["entries"]
    return {**out, "count": len(pairs), "pairs": pairs, "dirs": dirs}


def _chunks(pairs, size):
    """按拼出来的长度分批：命令行有上限（Linux 一个参数 128 KB，Windows 整条 8191 字）。"""
    out, n = [], 0
    for x in pairs:
        k = sum(len(p.encode("utf-8")) + 24 for p in x)
        if out and n + k > size:
            yield out
            out, n = [], 0
        out.append(x)
        n += k
    if out:
        yield out


_FULL = re.compile(r"No space left|quota exceeded|空间不足|磁盘空间|not enough space", re.I)


def _cp_there(c, win, pairs):
    """在对方机器上复制一批，一趟来回。返回没成的那几对的下标。不限 10 分钟：几百 GB 的数据集要复制很久。"""
    bad, at = [], 0
    for part in _chunks(pairs, 1500 if win else 60000):
        if win:
            q = lambda s: "'" + sshfs_base._win_path(s).replace("'", "''") + "'"          # noqa: E731
            one = "try{Copy-Item -LiteralPath %s -Destination %s -Recurse -Force -EA Stop}catch{'MJBAD %d';[Console]::Error.WriteLine($_.Exception.Message)}"
            cmd = sshfs_base._win_ps("\n".join(one % (q(a), q(b), at + i) for i, (a, b) in enumerate(part)))
        else:
            q = shlex.quote
            cmd = "sh -c " + q("\n".join("cp -a -- %s %s || echo MJBAD %d" % (q(a), q(b), at + i) for i, (a, b) in enumerate(part)))
        code, out, err = _run_long(c, cmd)
        miss = [int(x) for x in re.findall(r"^MJBAD (\d+)\s*$", out, re.M)]
        if _FULL.search(err):
            raise ValueError("对方磁盘满了，没有复制完。")
        bad += miss if code == 0 or miss else range(at, at + len(part))
        at += len(part)
    return bad


def fs_copy(alias, src_dir, names, dest):
    """把 src_dir 里的 names 复制到 dest 目录里（同名自动加序号）。用对方自己的命令一批做完（不占本机网速），没成的那几个再经本机中转。"""
    def go(sftp, c):
        d = sftp.normalize(dest)
        for n in names:
            if sshfs_base._bad_old(src_dir, n):
                raise ValueError("名字不合法：%s" % n)
            src = posixpath.join(src_dir, n)
            if d == src.rstrip("/") or d.startswith(src.rstrip("/") + "/"):
                raise ValueError("不能把文件夹复制到它自己里面。")
        here = localhost.is_local(alias) and localhost.WIN
        kind = "" if here else detect_os(c)
        if here:
            pairs = []
            for n in names:
                pairs.append((posixpath.join(src_dir, n), sshfs_base._unique_remote(sftp, posixpath.join(d, n))))
                localhost.copy(*pairs[-1])
        else:
            pairs = list(zip([posixpath.join(src_dir, n) for n in names], sshfs_base._spread(sftp, d, names, kind == "Linux")))
        for i in [] if here else _cp_there(c, kind == "Windows", pairs):
            src, dst = pairs[i]
            if sshfs_base._remote_exists(sftp, dst):
                try:
                    sshfs_base._rm_rf(sftp, dst)               # 清掉没复制完的半成品
                except Exception:                              # noqa: BLE001
                    pass
            _cp_sftp(sftp, src, dst)
        return {"count": len(names), "created": [b for _a, b in pairs]}        # created：新生成的副本路径，撤销就是删掉它们
    return sshfs_base._fs_op(alias, go)


def fs_symlink(alias, paths, dest):
    """在 dest 目录里为 paths 创建符号链接（同名自动加序号，不覆盖）。返回 created（新生成的链接路径，撤销即删除）。"""
    dest = posixpath.normpath(dest)
    ps = _tops(paths)
    if any(sshfs_base._bad_name(posixpath.basename(p)) or not p.startswith("/") for p in ps) or not dest.startswith("/"):
        return {"ok": False, "error": "路径不对。"}

    def go(sftp, c):
        d = sftp.normalize(dest)
        is_win = detect_os(c) == "Windows"
        created = []
        for src in ps:
            name = posixpath.basename(src)
            dst = sshfs_base._unique_remote(sftp, posixpath.join(d, name))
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
    return sshfs_base._fs_op(alias, go)


def fs_move_paths(alias, pairs):
    """按完整路径移动：[[from, to], ...]。目标已存在就自动加序号，不覆盖。撤销移动/重命名用。返回实际落点 pairs。"""
    def go(sftp, c):
        out = []
        for a, b in pairs:
            if sshfs_base._lexists(sftp, b) and _case_only(sftp, a, b):
                dst = b
                sftp.posix_rename(a, b)
            else:
                dst = sshfs_base._unique_remote(sftp, b)
                _mv(sftp, c, a, dst)
            out.append([a, dst])
        return {"count": len(out), "pairs": out}
    return sshfs_base._fs_op(alias, go)


def fs_rm_paths(alias, paths):
    """按完整路径递归删除。撤销“复制”用（删掉当时生成的副本）。"""
    def go(sftp, c):
        _rm_many(sftp, c, paths)
        return {"count": len(paths)}
    return sshfs_base._fs_op(alias, go)
