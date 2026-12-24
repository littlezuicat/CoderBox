# -*- coding: utf-8 -*-
"""一键给 SSH 主机装 VS Code Server。
VS Code 的 Remote-SSH 默认让服务器自己去微软站点下载服务端，服务器上不了外网（国内机器常见）就会卡在 “Downloading with wget”。
这里换成：本机下载（走本机网络/代理）→ 经已有的 SSH 连接上传 → 在服务器上解压到 ~/.vscode-server/bin/<提交号>/。
提交号取本机正在用的 VS Code（`code --version`），必须和本机 VS Code 一致，Remote-SSH 才认。Linux 主机自动装；Windows 主机只在用户点“在 VSCode 打开”时装（安装包 200MB+）。"""
import contextlib
import glob
import json
import logging
import os
import time
import re
import shlex
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request

from majing.core import sshhosts
from majing.settings import _path

log = logging.getLogger("majing.vsc")

_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ARCH = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "armhf", "armv8l": "armhf"}


def _cache_dir():
    d = os.path.join(os.path.dirname(_path()), "vscode-server")
    os.makedirs(d, exist_ok=True)
    return d


def _install_dirs():
    out = []
    la, pf = os.environ.get("LOCALAPPDATA") or "", os.environ.get("ProgramFiles") or ""
    for base in (os.path.join(la, "Programs", "Microsoft VS Code"), os.path.join(pf, "Microsoft VS Code")):
        if base and os.path.isdir(base):
            out.append(base)
    code = shutil.which("code")
    if code:
        d = os.path.dirname(os.path.dirname(code))
        if os.path.isdir(d) and d not in out:
            out.append(d)
    return out


def local_vscode():
    """本机 VS Code 的 {commit, version, quality}；找不到返回 None。"""
    exe = shutil.which("code")
    for base in _install_dirs():
        for n in ("code.cmd", "code"):
            p = os.path.join(base, "bin", n)
            if os.path.isfile(p):
                exe = exe or p
    info = None
    if exe:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=_NOWIN, encoding="utf-8", errors="replace")
            lines = [x.strip() for x in r.stdout.splitlines() if x.strip()]
            if len(lines) >= 2 and re.fullmatch(r"[0-9a-f]{40}", lines[1]):
                info = {"version": lines[0], "commit": lines[1]}
        except Exception as e:                                   # noqa: BLE001
            log.warning("code --version 失败：%s", e)
    quality = "stable"
    prods = []
    for base in _install_dirs():
        prods += glob.glob(os.path.join(base, "*", "resources", "app", "product.json")) + glob.glob(os.path.join(base, "resources", "app", "product.json"))
    prods.sort(key=os.path.getmtime, reverse=True)
    for p in prods:
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                                        # noqa: BLE001
            continue
        if info is None:
            info = {"version": d.get("version", ""), "commit": d.get("commit", "")}
            quality = d.get("quality") or "stable"
            break
        if d.get("commit") == info["commit"]:
            quality = d.get("quality") or "stable"
            break
    if not info or not re.fullmatch(r"[0-9a-f]{40}", info.get("commit", "")):
        return None
    info["quality"] = quality
    return info


MIRROR = "https://www.zuicat.cn/toolbox/vscode-server"       # 码境服务器预取的镜像（deploy/vsc-mirror）；MAJING_VSC_MIRROR 可改，设成空串就不用


def _quality_tag(quality):
    """VS Code CLI 服务端目录前缀：Stable-<commit> / Insider-<commit> / Exploration-<commit>。"""
    return {"stable": "Stable", "insider": "Insider", "exploration": "Exploration"}.get((quality or "stable").lower(), "Stable")


def _cli_bin_name(quality):
    return "code-insiders" if (quality or "").lower() == "insider" else "code"


def _sources(commit, arch, quality, win=False):
    """服务端下载地址，按优先级：测试用的 MAJING_VSC_URL（只用它）／码境镜像（只有稳定版）／微软官方。同一个提交的安装包各处字节一致，所以断点续传可以跨源接着下。"""
    env = os.environ.get("MAJING_VSC_URL")
    if env:
        return [env.format(commit=commit, arch=arch, quality=quality)]
    if win:                                                      # Windows 服务端（zip）：同样先走码境镜像（只有 x64 的稳定版），没有再回退微软
        w = []
        mirror = os.environ.get("MAJING_VSC_MIRROR", MIRROR)
        if mirror and quality == "stable" and arch == "x64":
            w.append("%s/%s/vscode-server-win32-x64.zip" % (mirror.rstrip("/"), commit))
        w.append("https://update.code.visualstudio.com/commit:%s/server-win32-%s/%s" % (commit, arch, quality))
        return w
    out = []
    mirror = os.environ.get("MAJING_VSC_MIRROR", MIRROR)
    if mirror and quality == "stable":
        out.append("%s/%s/vscode-server-linux-%s.tar.gz" % (mirror.rstrip("/"), commit, arch))
    out.append("https://update.code.visualstudio.com/commit:%s/server-linux-%s/%s" % (commit, arch, quality))
    return out


def _cli_sources(commit, arch, quality, win=False):
    """VS Code CLI（code-<commit>）下载地址。现代 Remote-SSH 默认开启 useExecServer，
    先启动 CLI 再由 CLI 启动 cli/servers/<Quality>-<commit>/server；两者都装好才不会进 VS Code 后重新下载。"""
    env = os.environ.get("MAJING_VSC_CLI_URL")
    if env:
        return [env.format(commit=commit, arch=arch, quality=quality)]
    mirror = os.environ.get("MAJING_VSC_MIRROR", MIRROR)
    if win:
        w = []
        if mirror and quality == "stable" and arch == "x64":
            w.append("%s/%s/vscode-cli-win32-x64.zip" % (mirror.rstrip("/"), commit))
        w.append("https://update.code.visualstudio.com/commit:%s/cli-win32-%s/%s" % (commit, arch, quality))
        return w
    out = []
    if mirror and quality == "stable" and arch in ("x64", "arm64"):
        out.append("%s/%s/vscode-cli-linux-%s.tar.gz" % (mirror.rstrip("/"), commit, arch))
    cli_path = "cli-linux-armhf" if arch == "armhf" else ("cli-alpine-%s" % arch)
    out.append("https://update.code.visualstudio.com/commit:%s/%s/%s" % (commit, cli_path, quality))
    return out


def _update_lru(sftp, home, server_id):
    """确保 ~/.vscode-server/cli/servers/lru.json 把 server_id 记在最前面，VS Code CLI 启动时才会直接认出已装好的服务端。"""
    for d in (home + "/.vscode-server", home + "/.vscode-server/cli", home + "/.vscode-server/cli/servers"):
        try:
            sftp.mkdir(d)
        except OSError:
            pass
    lru_path = home + "/.vscode-server/cli/servers/lru.json"
    items = []
    try:
        with sftp.open(lru_path, "rb") as f:
            raw = json.loads(f.read().decode("utf-8", errors="ignore"))
        if isinstance(raw, list):
            items = [x for x in raw if isinstance(x, str) and x != server_id]
    except Exception:                                            # noqa: BLE001
        items = []
    items.insert(0, server_id)
    with sftp.open(lru_path, "wb") as f:
        f.write(json.dumps(items[:8]).encode("utf-8"))


def _zip_ok(path):
    """zip 完整性：能打开且每个文件的校验和都对（218MB 约几秒）。缓存里的半截包、被别的进程同时往里写过的包，靠它挡掉。"""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return bool(z.namelist()) and z.testzip() is None
    except Exception:                                            # noqa: BLE001
        return False


def _download(urls, dest, prog, magic=b"\x1f\x8b", keep="vscode-server-*-linux-*", min_size=5_000_000):
    """下载到 dest。urls 是按优先级排的几个源（字符串也行）：前面的源没有这个文件（404）或连不上就换下一个，最后一个源重试到底。
    支持断点续传（.part 里已有的接着下）和网络中断自动重试：本机到微软的网络常常只有几百 KB/s，安装包 230MB 上下，一次下不完很正常。"""
    if isinstance(urls, str):
        urls = [urls]
    if os.path.isfile(dest) and os.path.getsize(dest) > min_size:
        prog("download", 0, "正在检查本机已下载的安装包…")
        if magic != b"PK" or _zip_ok(dest):
            prog("download", 100, "本机已有下载好的安装包，直接用")
            return
        log.warning("本机缓存的安装包是坏的，删掉重新下：%s", dest)
        os.remove(dest)
    part = dest + ".part"
    last = None
    done = False
    for si, url in enumerate(urls):
        final = si == len(urls) - 1
        host = url.split("/")[2]
        for attempt in range(40 if final else 3):
            have = os.path.getsize(part) if os.path.isfile(part) else 0
            headers = {"User-Agent": "Mozilla/5.0 (ClaudeToolbox)"}
            if have:
                headers["Range"] = "bytes=%d-" % have
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60 if final else 30) as r:
                    resumed = bool(have) and r.status == 206
                    length = int(r.headers.get("Content-Length") or 0)
                    total = (have + length) if resumed else length
                    got = have if resumed else 0
                    with open(part, "ab" if resumed else "wb") as f:
                        while True:
                            b = r.read(256 * 1024)
                            if not b:
                                break
                            f.write(b)
                            got += len(b)
                            prog("download", int(got * 100 / total) if total else 0, "正在下载 %.1f MB%s（%s）" % (got / 1048576, " / %.1f MB" % (total / 1048576) if total else "", host))
                if total and got < total:
                    raise OSError("连接中断（%d/%d 字节）" % (got, total))
                done = True
                break
            except urllib.error.HTTPError as e:
                if e.code == 416 and have > min_size:            # 已经下完了（.part 就是完整文件）
                    done = True
                    break
                if e.code == 416:
                    os.remove(part)
                last = e
                if e.code in (403, 404) and not final:           # 这个源没有这个版本：直接换下一个源
                    log.info("%s 没有这个版本（HTTP %s），换下一个源", host, e.code)
                    break
            except (OSError, urllib.error.URLError) as e:        # 超时、被掐断：等一会儿接着下
                last = e
            wait = min(5 * (attempt + 1), 30)
            log.info("下载中断（%s 第 %d 次）：%s，%s 秒后接着下", host, attempt + 1, last, wait)
            prog("download", 0, "网络不稳，%d 秒后接着下…" % wait)
            time.sleep(wait)
        if done:
            break
    if not done:
        raise RuntimeError("本机下载一直失败：%s（检查本机网络或代理，已下的部分会保留，下次接着下）" % last)
    with open(part, "rb") as f:
        magic_read = f.read(len(magic))
    if magic_read != magic or os.path.getsize(part) < min_size:
        os.remove(part)
        raise RuntimeError("下载到的不是有效的安装包（可能被网络拦截了）。")
    if magic == b"PK":                                           # zip：打开读一遍目录，坏包（被截断、混进别的内容）当场发现，不要传到主机上才失败
        if not _zip_ok(part):
            os.remove(part)
            raise RuntimeError("下载到的安装包是坏的（校验没通过），已删除，请重试。")
    for k in range(8):                                           # 杀毒软件刚好在扫描新下载的文件时会短暂占用（WinError 32），隔一会儿重试
        try:
            os.replace(part, dest)
            break
        except PermissionError:
            if k == 7:
                raise
            time.sleep(0.5 * (k + 1))
    for old in glob.glob(os.path.join(os.path.dirname(dest), keep)):          # 旧版本的安装包不留，每个 230MB
        if os.path.abspath(old) != os.path.abspath(dest):
            try:
                os.remove(old)
            except OSError:
                pass


# 下载/上传/解压这一段同一类系统一次只做一个（缓存文件同名，同时写会互相破坏）；Windows 的 170MB 安装包很慢，不能把 Linux 主机一起堵住。
# “本来就装好了”的主机不经过这里，所以点“在 VSCode 打开”时不用排队。
_LOCKS = {"linux": threading.Lock(), "win": threading.Lock()}


@contextlib.contextmanager
def _lock_for(kind, prog):
    lk = _LOCKS[kind]
    if not lk.acquire(blocking=False):
        prog("wait", 0, "另一台主机正在安装 VS Code 服务端，排队等待…")
        lk.acquire()
    try:
        yield
    finally:
        lk.release()


def _ps(cli, script, timeout=180):
    """在 Windows 主机上跑一段 PowerShell。用 -EncodedCommand（UTF-16LE 的 base64）传，免得路径、引号、默认 shell 是 cmd 还是 PowerShell 带来的转义问题。"""
    import base64
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    return sshhosts._run(cli, "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + enc, timeout)


def _install_windows(alias, cli, sftp, loc, prog):
    """Windows 主机：安装现代 Remote-SSH 所需的 CLI（code-<commit>.exe）和服务端（cli/servers/<Quality>-<commit>/server），
    写好 lru.json，避免打开 VS Code 后重新下载配置。"""
    commit, quality = loc["commit"], loc["quality"]
    server_id = "%s-%s" % (_quality_tag(quality), commit)
    cli_bin = _cli_bin_name(quality)
    _, out, _ = _ps(cli, "[Console]::Out.Write($env:PROCESSOR_ARCHITECTURE)", 30)
    pa = "".join(ch for ch in (out or "") if ch.isalnum()).upper()          # 只留字母数字：默认 shell 是 cmd 时输出里可能夹着引号
    arch = {"AMD64": "x64", "X64": "x64", "ARM64": "arm64"}.get(pa)
    if not arch:
        raise RuntimeError("这台 Windows 主机的处理器架构（%s）VS Code 服务端不支持。" % (pa or "未知"))
    home = sftp.normalize(".")                                   # 形如 /C:/Users/name
    cli_remote_bin = "%s/.vscode-server/%s-%s.exe" % (home, cli_bin, commit)
    srvdir = "%s/.vscode-server/cli/servers/%s/server" % (home, server_id)
    legacy_dir = "%s/.vscode-server/bin/%s" % (home, commit)
    try:
        sftp.stat(cli_remote_bin)
        have_cli = True
    except OSError:
        have_cli = False
    try:
        sftp.stat(srvdir + "/node.exe")
        sftp.stat(srvdir + "/bin/code-server.cmd")
        have_srv = True
    except OSError:
        have_srv = False
    # 之前装在旧目录 .vscode-server\bin\<commit> 里的：直接挪到 cli\servers\<server_id>\server，免得再传一遍 170MB
    if not have_srv:
        try:
            sftp.stat(legacy_dir + "/node.exe")
            sftp.stat(legacy_dir + "/bin/code-server.cmd")
            mig = r"""
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:USERPROFILE '.vscode-server'
$src = Join-Path $base 'bin\COMMIT'
$dstParent = Join-Path $base 'cli\servers\SERVERID'
$dst = Join-Path $dstParent 'server'
New-Item -ItemType Directory -Force -Path $dstParent | Out-Null
if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
Move-Item -LiteralPath $src -Destination $dst -Force
if (Test-Path (Join-Path $dst 'node.exe')) { Write-Output OK }
""".replace("COMMIT", commit).replace("SERVERID", server_id)
            _, mo, _ = _ps(cli, mig, 120)
            if "OK" in (mo or ""):
                have_srv = True
        except OSError:
            pass
    have = have_cli and have_srv
    if not have:
        with _lock_for("win", prog):
            for d in (home + "/.vscode-server", home + "/.vscode-server/cli", home + "/.vscode-server/cli/servers"):
                try:
                    sftp.mkdir(d)
                except OSError:
                    pass
            if not have_cli:
                cli_zip = "vscode-cli-%s-win32-%s.zip" % (commit[:10], arch)
                local_cli = os.path.join(_cache_dir(), cli_zip)
                prog("download", 0, "正在下载 Windows CLI（%s）…" % arch)
                for attempt in (1, 2):
                    try:
                        _download(_cli_sources(commit, arch, quality, win=True), local_cli, prog, magic=b"PK", keep="vscode-cli-*-win32-*", min_size=2_000_000)
                        break
                    except RuntimeError as e:
                        if attempt == 2 or "是坏的" not in str(e):
                            raise
                        prog("download", 0, "缓存的 CLI 包有问题，重新下载…")
                    except Exception as e:                           # noqa: BLE001
                        raise RuntimeError("本机下载 CLI 失败：%s（检查本机网络或代理）" % e)
                prog("upload", 0, "正在上传 CLI 到 %s…" % alias)
                remote_cli = "%s/.vscode-server/%s" % (home, cli_zip)
                csize = os.path.getsize(local_cli)
                with open(local_cli, "rb") as f:
                    sftp.putfo(f, remote_cli + ".part", callback=lambda a, b: prog("upload", int(a * 100 / (b or csize)), "正在上传 CLI %.1f / %.1f MB" % (a / 1048576, (b or csize) / 1048576)))
                try:
                    sftp.remove(remote_cli)
                except OSError:
                    pass
                if sftp.stat(remote_cli + ".part").st_size != csize:
                    raise RuntimeError("上传到主机的 CLI 文件大小对不上，请重试。")
                sftp.rename(remote_cli + ".part", remote_cli)
                prog("extract", 0, "正在主机上解压 CLI…")
                cscript = r"""
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:USERPROFILE '.vscode-server'
$z = Join-Path $base 'ZIPNAME'
$t = Join-Path $base 'cli-unzip-tmp'
$out = Join-Path $base 'CLIBIN-COMMIT.exe'
if (Test-Path $t) { Remove-Item $t -Recurse -Force }
New-Item -ItemType Directory -Force -Path $t | Out-Null
$ok = $false
if (Get-Command tar -ErrorAction SilentlyContinue) { tar -xf $z -C $t; if ($LASTEXITCODE -eq 0) { $ok = $true } }
if (-not $ok) { Expand-Archive -LiteralPath $z -DestinationPath $t -Force }
$bin = Get-ChildItem $t -Filter 'CLIBIN.exe' -Recurse | Select-Object -First 1
if (-not $bin) { Remove-Item $t -Recurse -Force; throw 'cli exe missing after extract' }
Move-Item -LiteralPath $bin.FullName -Destination $out -Force
Remove-Item $t -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $z -Force -ErrorAction SilentlyContinue
Write-Output OK
""".replace("ZIPNAME", cli_zip).replace("CLIBIN", cli_bin).replace("COMMIT", commit)
                _, o, e = _ps(cli, cscript, 180)
                if "OK" not in o:
                    raise RuntimeError("在主机上解压 CLI 失败：%s" % ((e or o).strip()[:200] or "未知原因"))
            if not have_srv:
                name = "vscode-server-%s-win32-%s.zip" % (commit[:10], arch)
                local = os.path.join(_cache_dir(), name)
                prog("download", 0, "正在下载 Windows 服务端（%s）…" % arch)
                for attempt in (1, 2):                               # 缓存里留着的半截包是坏的（或两处同时在写）时，校验会删掉它；再来一次就是从头下
                    try:
                        _download(_sources(commit, arch, quality, win=True), local, prog, magic=b"PK", keep="vscode-server-*-win32-*")
                        break
                    except RuntimeError as e:
                        if attempt == 2 or "是坏的" not in str(e):
                            raise
                        prog("download", 0, "缓存的安装包有问题，重新下载…")
                    except Exception as e:                           # noqa: BLE001
                        raise RuntimeError("本机下载失败：%s（检查本机网络或代理）" % e)
                prog("upload", 0, "正在上传到 %s…" % alias)
                remote = "%s/.vscode-server/%s" % (home, name)
                size = os.path.getsize(local)
                with open(local, "rb") as f:
                    sftp.putfo(f, remote + ".part", callback=lambda a, b: prog("upload", int(a * 100 / (b or size)), "正在上传 %.1f / %.1f MB" % (a / 1048576, (b or size) / 1048576)))
                try:
                    sftp.remove(remote)
                except OSError:
                    pass
                if sftp.stat(remote + ".part").st_size != size:
                    raise RuntimeError("上传到主机的文件大小对不上（可能网络中断），请重试。")
                sftp.rename(remote + ".part", remote)
                prog("extract", 0, "正在主机上解压…")
                script = r"""
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:USERPROFILE '.vscode-server'
$d = Join-Path $base 'cli\servers\SERVERID\server'
$z = Join-Path $base 'ZIPNAME'
if (Test-Path $d) { Remove-Item $d -Recurse -Force }
New-Item -ItemType Directory -Force -Path $d | Out-Null
$ok = $false
if (Get-Command tar -ErrorAction SilentlyContinue) { tar -xf $z -C $d --strip-components=1; if ($LASTEXITCODE -eq 0) { $ok = $true } }
if (-not $ok) {
  $t = Join-Path $base 'unzip-tmp'
  if (Test-Path $t) { Remove-Item $t -Recurse -Force }
  Expand-Archive -LiteralPath $z -DestinationPath $t -Force
  Get-ChildItem (Join-Path $t 'vscode-server-win32-ARCH') | Move-Item -Destination $d -Force
  Remove-Item $t -Recurse -Force
}
if (-not (Test-Path (Join-Path $d 'node.exe'))) { Remove-Item $d -Recurse -Force; throw 'node.exe missing after extract' }
New-Item -ItemType File -Force -Path (Join-Path $d '0') | Out-Null
Remove-Item $z -Force -ErrorAction SilentlyContinue
Write-Output OK
""".replace("SERVERID", server_id).replace("ZIPNAME", name).replace("ARCH", arch)
                _, o, e = _ps(cli, script, 600)
                if "OK" not in o:
                    raise RuntimeError("在主机上解压失败：%s" % ((e or o).strip()[:200] or "未知原因（磁盘满了？）"))
    _update_lru(sftp, home, server_id)
    # 清掉上次卡住的安装锁；再跑一下 CLI 和 node.exe，确认都能启动
    check = r"""
$base = Join-Path $env:USERPROFILE '.vscode-server'
Get-ChildItem (Join-Path $base 'bin') -Filter 'vscode-remote-lock.*.COMMIT' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
Get-ChildItem (Join-Path $base 'cli\servers\.locks') -Filter '*COMMIT*' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
& (Join-Path $base 'CLIBIN-COMMIT.exe') --version | Out-Null
if ($LASTEXITCODE -ne 0) { exit 2 }
& (Join-Path $base 'cli\servers\SERVERID\server\node.exe') --version
""".replace("COMMIT", commit).replace("CLIBIN", cli_bin).replace("SERVERID", server_id)
    prog("verify", 90, "正在确认服务端能运行…")
    rc, o, e = _ps(cli, check, 60)
    if rc != 0 or not (o or "").strip().startswith("v"):
        raise RuntimeError("服务端装上了但在主机上跑不起来：%s" % ((e or o).strip()[:200] or "node.exe 没有输出"))
    prog("done", 100, "完成")
    return have, "Windows"


def install(alias, prog, allow_windows=True):
    """prog(step, pct, text)。成功返回说明文字，失败抛 RuntimeError（文字直接给用户看）。装完会在主机上跑一下 CLI 和服务端的 node 确认能运行。
    Linux 主机自动装；Windows 主机要 allow_windows（用户点“在 VSCode 打开”时才传），因为安装包 200MB+。"""
    prog("check", 0, "正在检查本机 VS Code…")
    loc = local_vscode()
    if not loc:
        raise RuntimeError("本机没找到 VS Code（需要先装好并能在命令行运行 code）。")
    commit, quality = loc["commit"], loc["quality"]
    server_id = "%s-%s" % (_quality_tag(quality), commit)
    cli_bin = _cli_bin_name(quality)
    log.info("给 %s 装 VS Code Server：本机 %s 提交 %s", alias, loc.get("version"), commit[:10])
    prog("check", 30, "本机 VS Code %s，正在连接 %s…" % (loc.get("version", ""), alias))
    try:
        cli, sftp = sshhosts._session(alias)
        _, out, _ = sshhosts._run(cli, "uname -sm", 10)
    except Exception as e:                                       # noqa: BLE001
        raise RuntimeError("连不上 %s：%s" % (alias, e))
    parts = out.split()
    if len(parts) < 2 or parts[0] != "Linux":
        if len(parts) >= 2 and parts[0] == "Darwin":
            raise RuntimeError("这台主机是 macOS，暂不支持自动准备（让 VS Code 自己装）。")
        if not allow_windows:
            raise RuntimeError("这台主机不是 Linux，跳过。")
        have, _os = _install_windows(alias, cli, sftp, loc, prog)
        if have:
            return "%s 上本来就装好了这个版本的 VS Code Server，已确认能运行。" % alias
        return "已在 %s 上装好 VS Code Server（%s），已确认能运行。" % (alias, loc.get("version") or commit[:10])
    arch = _ARCH.get(parts[1])
    if not arch:
        raise RuntimeError("不认识的处理器架构：%s" % parts[1])
    home = sftp.normalize(".")
    cli_path = "%s/.vscode-server/%s-%s" % (home, cli_bin, commit)
    srvdir = "%s/.vscode-server/cli/servers/%s/server" % (home, server_id)
    legacy_dir = "%s/.vscode-server/bin/%s" % (home, commit)
    code_cli, _, _ = sshhosts._run(cli, "test -x %s" % shlex.quote(cli_path), 10)
    have_cli = code_cli == 0
    code_srv, _, _ = sshhosts._run(cli, "test -x %s" % shlex.quote(srvdir + "/bin/code-server"), 10)
    have_srv = code_srv == 0
    # 之前装在旧目录 ~/.vscode-server/bin/<commit> 的：直接挪到新目录并建回软链，免得重复传 200MB
    if not have_srv:
        mig_sh = ('L=%s; S=%s; if [ ! -L "$L" ] && [ -x "$L/bin/code-server" ]; then '
                  'mkdir -p "$(dirname "$S")" && rm -rf "$S" && mv "$L" "$S" && ln -sfn "$S" "$L" && echo OK; fi') % (shlex.quote(legacy_dir), shlex.quote(srvdir))
        _, mout, _ = sshhosts._run(cli, "sh -c " + shlex.quote(mig_sh), 30)
        if "OK" in (mout or ""):
            have_srv = True
    have = have_cli and have_srv
    if not have:
        with _lock_for("linux", prog):
            for d in (home + "/.vscode-server", home + "/.vscode-server/bin", home + "/.vscode-server/cli", home + "/.vscode-server/cli/servers"):
                try:
                    sftp.mkdir(d)
                except OSError:
                    pass
            if not have_cli:
                cli_tar = "vscode-cli-%s-linux-%s.tar.gz" % (commit[:10], arch)
                local_cli = os.path.join(_cache_dir(), cli_tar)
                prog("download", 0, "正在下载 CLI（%s）…" % arch)
                try:
                    _download(_cli_sources(commit, arch, quality), local_cli, prog, keep="vscode-cli-*-linux-*", min_size=2_000_000)
                except RuntimeError:
                    raise
                except Exception as e:                               # noqa: BLE001
                    raise RuntimeError("本机下载 CLI 失败：%s（检查本机网络或代理）" % e)
                prog("upload", 0, "正在上传 CLI 到 %s…" % alias)
                remote_cli = "%s/.vscode-server/%s" % (home, cli_tar)
                csize = os.path.getsize(local_cli)
                with open(local_cli, "rb") as f:
                    sftp.putfo(f, remote_cli + ".part", callback=lambda a, b: prog("upload", int(a * 100 / (b or csize)), "正在上传 CLI %.1f / %.1f MB" % (a / 1048576, (b or csize) / 1048576)))
                try:
                    sftp.remove(remote_cli)
                except OSError:
                    pass
                sftp.rename(remote_cli + ".part", remote_cli)
                prog("extract", 0, "正在服务器上解压 CLI…")
                cscript = ('T=%s; OUT=%s; BIN=%s; TMP=%s; rm -rf "$TMP"; mkdir -p "$TMP" && tar xzf "$T" -C "$TMP" --no-same-owner && '
                           'mv "$TMP/$BIN" "$OUT" && chmod 755 "$OUT"; rc=$?; rm -rf "$TMP" "$T"; '
                           '[ $rc -eq 0 ] && [ -x "$OUT" ] && echo OK || { rm -f "$OUT"; echo FAIL; }') % (
                               shlex.quote(remote_cli), shlex.quote(cli_path), shlex.quote(cli_bin), shlex.quote(home + "/.vscode-server/.cli-tmp-" + commit[:10]))
                _, cout, cerr = sshhosts._run(cli, "sh -c " + shlex.quote(cscript), 120)
                if "OK" not in cout:
                    raise RuntimeError("在服务器上解压 CLI 失败：%s" % ((cerr or cout).strip()[:200] or "未知原因"))
            if not have_srv:
                name = "vscode-server-%s-linux-%s.tar.gz" % (commit[:10], arch)
                urls = _sources(commit, arch, quality)
                local = os.path.join(_cache_dir(), name)
                prog("download", 0, "正在下载服务端（%s）…" % arch)
                try:
                    _download(urls, local, prog)
                except RuntimeError:
                    raise
                except Exception as e:                               # noqa: BLE001
                    raise RuntimeError("本机下载失败：%s（检查本机网络或代理）" % e)
                prog("upload", 0, "正在上传到 %s…" % alias)
                remote = "%s/.vscode-server/%s" % (home, name)
                size = os.path.getsize(local)
                with open(local, "rb") as f:
                    sftp.putfo(f, remote + ".part", callback=lambda a, b: prog("upload", int(a * 100 / (b or size)), "正在上传 %.1f / %.1f MB" % (a / 1048576, (b or size) / 1048576)))
                try:
                    sftp.remove(remote)
                except OSError:
                    pass
                sftp.rename(remote + ".part", remote)
                prog("extract", 0, "正在服务器上解压…")
                script = ('D=%s; T=%s; rm -rf "$D"; mkdir -p "$D" && tar xzf "$T" -C "$D" --strip-components=1 --no-same-owner && touch "$D/0"; rc=$?; rm -f "$T"; '
                          '[ $rc -eq 0 ] && [ -x "$D/bin/code-server" ] && echo OK || { rm -rf "$D"; echo FAIL; }') % (shlex.quote(srvdir), shlex.quote(remote))
                _, out, err = sshhosts._run(cli, "sh -c " + shlex.quote(script), 180)
                if "OK" not in out:
                    raise RuntimeError("在服务器上解压失败：%s" % ((err or out).strip()[:200] or "未知原因（磁盘满了？）"))
    _update_lru(sftp, home, server_id)
    # 顺便建好旧路径软链（兼容用户把 remote.SSH.useExecServer 关掉的情况）并清掉残留的安装锁
    prep = ('mkdir -p "$HOME/.vscode-server/bin"; [ -e %s ] || ln -sfn %s %s; '
            'rm -f "$HOME"/.vscode-server/bin/vscode-remote-lock.*.%s "$HOME"/.vscode-server/cli/servers/.locks/*%s*') % (
                shlex.quote(legacy_dir), shlex.quote(srvdir), shlex.quote(legacy_dir), commit, commit)
    sshhosts._run(cli, "sh -c " + shlex.quote(prep), 15)
    # 跑一下 CLI 和服务端自带的 node，确认都能正常启动（系统太旧、缺库时会在这里暴露）
    prog("verify", 90, "正在确认服务端能运行…")
    rc, o, e = sshhosts._run(cli, "sh -c " + shlex.quote('%s --version >/dev/null && %s --version' % (shlex.quote(cli_path), shlex.quote(srvdir + "/node"))), 30)
    if rc != 0 or not o.strip().startswith("v"):
        raise RuntimeError("服务端装上了但在这台服务器上跑不起来：%s（系统版本太旧或缺系统库？）" % ((e or o).strip()[:200] or "没有输出"))
    prog("done", 100, "完成")
    if have:
        return "%s 上本来就装好了这个版本的 VS Code Server，已确认能运行。回到 VS Code 重新连接就行。" % alias
    return "已在 %s 上装好 VS Code Server（%s），已确认能运行。回到 VS Code 重新连接就行。" % (alias, loc.get("version") or commit[:10])
