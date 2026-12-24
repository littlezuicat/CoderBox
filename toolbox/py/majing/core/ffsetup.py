# -*- coding: utf-8 -*-
"""ffmpeg 放在 %LOCALAPPDATA%\\MajingToolbox\\ffmpeg-8.1；进入工具箱时自动从 www.zuicat.cn 下载并校验 sha256。
下载的是 .tar.xz（x86 BCJ + LZMA2 极限压缩，tools/pack_ffmpeg.py 生成），比原来的 zip 小四成，用标准库 tarfile/lzma 解压。"""
import gzip
import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile

import requests

from .. import APP_VERSION

UNIX_BASE = "https://www.zuicat.cn/toolbox/ffmpeg-%s-6.1.1/"          # github.com/eugeneware/ffmpeg-static 的 b6.1.1，原样放在我们服务器上，Mac 和 Linux 各一个目录（国内的 Mac 从 GitHub 下不动）
UNIX_BUILDS = {
    ("darwin", "arm64"): ("darwin-arm64", (19246198, "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa"),
              (19207077, "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be")),
    ("darwin", "x86_64"): ("darwin-x64", (25296431, "929b375c1182d956c51f7ac25e0b2b0411fb01f6f407aa15c9758efeb4242106"),
               (25239438, "d4da574d6e2e197bd259b47d69cf262df9e312af24ad960444f6d806d3d4c186")),
    ("linux", "x86_64"): ("linux-x64", (29354986, "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa"),
                          (29276839, "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067")),
}

URL = os.environ.get("MAJING_FFMPEG_URL") or "https://www.zuicat.cn/toolbox/ffmpeg-8.1-win64.tar.xz"      # 测试时可用环境变量指到本地服务器
SHA256 = "d2e5906655a89ea3b57a8ca2d64ed13f82e11e6e5b12e7caaea59065abba487a"
SIZE = 47004496


def install_dir():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/MajingToolbox/ffmpeg-6.1.1-" + platform.machine())
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "MajingToolbox", "ffmpeg-8.1" if sys.platform == "win32" else "ffmpeg-6.1.1-" + platform.machine())


def find():
    """返回 ffmpeg 所在目录；找不到返回 None。顺序：程序旁边 > 已下载的 > 系统 PATH（开发用）。"""
    exe = ".exe" if sys.platform == "win32" else ""
    here = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(sys.argv[0]))
    for d in (here, os.path.join(here, "ffmpeg"), install_dir()):
        if os.path.exists(os.path.join(d, "ffmpeg" + exe)) and os.path.exists(os.path.join(d, "ffprobe" + exe)):
            return d
    if sys.platform == "darwin":
        for d in ("/opt/homebrew/bin", "/usr/local/bin"):
            if os.path.exists(os.path.join(d, "ffmpeg")) and os.path.exists(os.path.join(d, "ffprobe")):
                return d
    f, p = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if f and p:
        return os.path.dirname(f)
    return None


def download(progress=lambda got, total: None, cancelled=lambda: False):
    if sys.platform != "win32":
        return _download_unix(progress, cancelled)
    d = install_dir()
    os.makedirs(os.path.dirname(d), exist_ok=True)
    part = d + ".tar.xz.part"
    sha = hashlib.sha256()
    got = 0
    with requests.get(URL, stream=True, timeout=30, headers={"User-Agent": "MajingToolbox/" + APP_VERSION}) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or SIZE)
        with open(part, "wb") as f:
            for blk in r.iter_content(1 << 16):
                if cancelled():
                    raise InterruptedError("已取消")
                f.write(blk)
                sha.update(blk)
                got += len(blk)
                progress(got, total)
    if sha.hexdigest() != SHA256:
        os.remove(part)
        raise IOError("下载的文件校验不通过（可能被网络篡改或没下完整），请重试")
    tmp = d + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    with tarfile.open(part, "r:xz") as t:
        for m in t.getmembers():
            if not m.isfile() or m.name != os.path.basename(m.name):          # 只收平铺的普通文件，路径里有目录的一律拒绝
                raise IOError("下载的压缩包里有不认识的内容，已放弃")
            with t.extractfile(m) as fi, open(os.path.join(tmp, m.name), "wb") as fo:
                shutil.copyfileobj(fi, fo, 1 << 20)
    shutil.rmtree(d, ignore_errors=True)
    os.replace(tmp, d)
    os.remove(part)



def _download_unix(progress, cancelled):
    system = "darwin" if sys.platform == "darwin" else "linux"
    build = UNIX_BUILDS.get((system, platform.machine()))
    if not build:
        raise OSError("这种处理器没有现成的转换组件，请先用系统的软件包管理器装 ffmpeg")
    arch, ffmpeg, ffprobe = build
    dest = install_dir()
    parent = os.path.dirname(dest)
    os.makedirs(parent, exist_ok=True)
    total = ffmpeg[0] + ffprobe[0]
    got = 0
    with tempfile.TemporaryDirectory(prefix=".ffmpeg-", dir=parent) as temp:
        stage = os.path.join(temp, "bin")
        os.mkdir(stage)
        for name, (size, digest) in zip(("ffmpeg", "ffprobe"), (ffmpeg, ffprobe)):
            asset = "%s-%s.gz" % (name, arch)
            archive = os.path.join(temp, asset)
            sha = hashlib.sha256()
            count = 0
            with requests.get(UNIX_BASE % ("mac" if system == "darwin" else "linux") + asset, stream=True, timeout=30) as response:
                response.raise_for_status()
                with open(archive, "wb") as output:
                    for block in response.iter_content(1 << 16):
                        if cancelled():
                            raise InterruptedError("已取消")
                        count += len(block)
                        if count > size:
                            raise OSError("FFmpeg 安装包大小不符")
                        output.write(block)
                        sha.update(block)
                        progress(got + count, total)
            if count != size or sha.hexdigest() != digest:
                raise OSError("FFmpeg 安装包校验失败，请重试")
            got += count
            binary = os.path.join(stage, name)
            with gzip.open(archive, "rb") as source, open(binary, "wb") as output:
                shutil.copyfileobj(source, output)
            os.chmod(binary, 0o755)
        if cancelled():
            raise InterruptedError("已取消")
        if os.path.isdir(dest):
            for name in ("ffmpeg", "ffprobe"):
                os.replace(os.path.join(stage, name), os.path.join(dest, name))
        else:
            os.replace(stage, dest)
