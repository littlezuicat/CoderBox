# -*- coding: utf-8 -*-
"""压缩包：解压、看里面有什么、打包下载。"""
import base64
import os
import posixpath
import re
import stat as statmod

from . import sshfs_base
from majing.core.sshconn import _run_long, detect_os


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
            if sshfs_base._bad_old(parent, n):
                raise ValueError("名字不合法：%s" % n)
            kind, stem = _arc_kind(n)
            if not kind:
                raise ValueError("不支持解压这种文件：%s（支持 zip / tar / tar.gz / tar.bz2 / tar.xz / 7z / rar / gz / bz2 / xz）" % n)
            arc = posixpath.join(parent, n)
            dest = parent if here else sshfs_base._unique_remote(sftp, posixpath.join(parent, stem), True)
            if not here:
                sftp.mkdir(dest)
            if detect_os(c) == "Windows":
                cmd = _win_tar(parent, "-xkf" if here else "-xf", n, "-C", "./" + posixpath.relpath(dest, parent))
            else:
                cmd = "sh -c " + _q(_extract_script(kind, arc, dest, here))
            code, out, err = _run_long(c, cmd)
            if code != 0 and kind == "zip" and detect_os(c) == "Windows":       # tar 认不出包里带表情的名字，会跳过它们
                q = lambda s: "'" + s.replace("'", "''") + "'"   # noqa: E731
                code, out, err = _run_long(c, _win_ps(_NET_UNZIP % (q(_win_path(arc)), q(_win_path(dest)))))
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
    return sshfs_base._fs_op(alias, go)


def _q(s):
    import shlex
    return shlex.quote(s)


def _win_tar(cwd, *args):
    """Windows 主机没有 sh，用系统自带的 tar.exe（Win10 起都有，zip / tar / 7z 都认）。默认 shell 可能是 cmd 也可能是 PowerShell，编码后两边都能跑。"""
    q = lambda s: "'" + s.replace("'", "''") + "'"               # noqa: E731
    return _win_ps("Set-Location -LiteralPath %s;& \"$env:SystemRoot\\System32\\tar.exe\" %s;exit $LASTEXITCODE" % (q(_win_path(cwd)), " ".join(q(a) for a in args)))


def _win_path(p):
    return re.sub(r"^/([A-Za-z]:)$", r"\1/", p).lstrip("/") if re.match(r"^/[A-Za-z]:", p) else p


def _win_ps(ps):
    ps = "$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + ps
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps.encode("utf-16-le")).decode()


# Windows 自带的 tar.exe 碰到系统代码页里没有的字（中文系统上的表情、韩文）会直接崩（0xC0000005），一个文件就连累整个包。
# 崩了就换系统自带的 .NET 来做。名单放在临时文件里：命令行最长 8191 字，一次选几百个文件就超了。
WIN_CRASH, WIN_CMD_MAX = (3221225477, -1073741819), 8000
_NET = "$ErrorActionPreference='Stop';trap{[Console]::Error.WriteLine($_.Exception.Message);exit 1};Add-Type -A System.IO.Compression;[void][Reflection.Assembly]::LoadWithPartialName('System.IO.Compression.FileSystem');"
_NET_ZIP = _NET + r"""
$cwd=%s;$names=[IO.File]::ReadAllLines(%s);$root=[IO.Path]::GetFullPath($cwd).TrimEnd('\')+'\'
$fs=[IO.File]::Open([IO.Path]::Combine($cwd,%s),'CreateNew');$z=New-Object IO.Compression.ZipArchive($fs,[IO.Compression.ZipArchiveMode]::Create,$false,[Text.Encoding]::UTF8)
function Put($p){ $r=$p.Substring($root.Length).Replace('\','/'); $a=[IO.File]::GetAttributes($p)
 if($a -band 16){ [void]$z.CreateEntry($r+'/'); if(-not($a -band 1024)){ foreach($x in [IO.Directory]::GetFileSystemEntries($p)){ Put $x } } }
 else { $e=$z.CreateEntry($r); $t=[IO.File]::GetLastWriteTime($p); if($t.Year -ge 1980 -and $t.Year -lt 2108){$e.LastWriteTime=$t}
  $i=New-Object IO.FileStream($p,'Open','Read','ReadWrite,Delete'); $o=$e.Open(); try{$i.CopyTo($o,1048576)}finally{$o.Close();$i.Close()} } }
try{ foreach($n in $names){ if($n){ Put ($root+$n) } } } finally { $z.Dispose();$fs.Close() }"""
_NET_UNZIP = _NET + r"""
$z=[IO.Compression.ZipFile]::Open(%s,'Read',[Text.Encoding]::Default);$root=[IO.Path]::GetFullPath(%s).TrimEnd('\')+'\'
foreach($e in $z.Entries){ $p=[IO.Path]::GetFullPath($root+$e.FullName.Replace('/','\')); if(-not $p.StartsWith($root,'OrdinalIgnoreCase')){continue}
 if($e.FullName -match '[\/]$'){[void][IO.Directory]::CreateDirectory($p);continue}
 if([IO.File]::Exists($p)){continue}
 [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); [IO.Compression.ZipFileExtensions]::ExtractToFile($e,$p) }"""


def _win_zip(c, sftp, parent, rel, names):
    """用 .NET 压成 zip。返回 (退出码, 输出, 报错)。"""
    q = lambda s: "'" + s.replace("'", "''") + "'"               # noqa: E731
    lst = posixpath.join(sftp.normalize("."), ".mjzip-%s.txt" % os.urandom(6).hex())
    try:
        with sftp.open(lst, "wb") as f:
            f.write("\n".join(names).encode("utf-8"))
        return _run_long(c, _win_ps(_NET_ZIP % (q(_win_path(parent)), q(_win_path(lst)), q(rel))))
    finally:
        try:
            sftp.remove(lst)
        except Exception:                                         # noqa: BLE001
            pass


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
                    raise sshfs_base.CantShow("view", "压缩包不完整或已损坏") from None
        if kind == "tar" and detect_os(c) != "Windows":
            _, out, err = _run_long(c, "sh -c " + _q("export LC_ALL=C.UTF-8; T=$(command -v timeout >/dev/null 2>&1 && echo timeout 12); Q=$(tar --version 2>/dev/null | grep -q GNU && echo --quoting-style=literal); "
                                                      "$T tar -tvf %s $Q 2>/dev/null | head -n %d; echo MJEND" % (_q(path), ARC_ITEMS + 1)), 20, cap=4 << 20)       # Mac 自带的 tar 不认 --quoting-style
            rows = _tar_rows(out)
            if rows:
                more = len(rows) > ARC_ITEMS
                return {"items": rows[:ARC_ITEMS], "count": sum(not r[2] for r in rows), "total": sum(r[1] for r in rows), "more": more, "size": size}
        raise sshfs_base.CantShow("view", "看不了这种压缩包里的内容")
    return sshfs_base._fs_op(alias, go)


def fs_archive(alias, parent, names, kind="zip"):
    """把 parent 里的 names 压缩成一个包放在同一个文件夹里（重名自动加序号）。kind: zip | tgz。返回 created=[包路径]。"""
    def go(sftp, c):
        for n in names:
            if sshfs_base._bad_old(parent, n):
                raise ValueError("名字不合法：%s" % n)
        if len(names) == 1:
            stem = names[0]
            base, ext = posixpath.splitext(stem)
            if base and not statmod.S_ISDIR(sftp.stat(posixpath.join(parent, stem)).st_mode or 0) and not stem.startswith(".") and 1 < len(ext) <= 6:
                stem = base
        else:
            stem = posixpath.basename(parent.rstrip("/")) or "压缩包"
        ext = ".zip" if kind == "zip" else ".tar.gz"
        out = sshfs_base._unique_remote(sftp, posixpath.join(parent, stem + ext))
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
        long = win and len(cmd) > WIN_CMD_MAX
        code, o, e = (1, "", "选的文件太多，请压成 zip。") if long else _run_long(c, cmd if win else "sh -c " + _q(cmd))
        if kind == "zip" and win and (long or code in WIN_CRASH):
            sshfs_base._quiet_rm(sftp, out)
            code, o, e = _win_zip(c, sftp, parent, rel, names)
        elif code in WIN_CRASH:
            e = "有文件名带表情等特殊字符，Windows 压不成 tar.gz，请压成 zip。"
        if code != 0:
            sshfs_base._quiet_rm(sftp, out)                   # 清掉压到一半的半成品
            raise ValueError("压缩失败：%s" % ((e or o).strip()[-300:] or "退出码 %s" % code))
        return {"count": len(names), "created": [out]}
    return sshfs_base._fs_op(alias, go)
