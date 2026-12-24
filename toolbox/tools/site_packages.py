# -*- coding: utf-8 -*-
"""把 Mac 和 Linux 的安装包放到官网 /toolbox/，再更新清单 macos.json / linux.json。
用户只从官网下，不走 GitHub（2026-12-24 用户定的，国内常常一个字节都下不来）；GitHub 只是打包的地方。
取 GitHub 上最新的、包都齐的发布，让服务器自己拉下来核对 SHA-256，都对了才换清单（旧清单备份到 _prev）。
用法（在 toolbox 目录下）：python tools/site_packages.py [--dry]        tools/release_packages.py 出完安装包会自动跑"""
import json
import os
import re
import subprocess
import sys

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RELEASES = "https://api.github.com/repos/littlezuicat/CoderBox/releases"
SITE = "https://www.zuicat.cn/toolbox/"
# 清单文件 → {清单里的键: 安装包文件名}。文件名和 updater.py、官网 download.astro 里的一致，要改一起改
KINDS = {
    "macos.json": {"arm64": "CoderBox-%s-macos-arm64.dmg", "x86_64": "CoderBox-%s-macos-x86_64.dmg"},
    "linux.json": {"deb": "CoderBox-%s-linux-x86_64.deb", "AppImage": "CoderBox-%s-linux-x86_64.AppImage"},
}


def ver_key(v):
    return tuple(int(x) for x in v.split("."))


def newest(releases, files):
    """files 里的包都传完、都有 SHA-256 的最新一版；没有返回 None。"""
    best = None
    for r in releases:
        m = re.fullmatch(r"v(\d+\.\d+\.\d+)", r.get("tag_name", ""))
        if not m or r.get("draft") or r.get("prerelease"):
            continue
        have = {a["name"]: a for a in r.get("assets", []) if a.get("state") == "uploaded"}
        out = {}
        for key, name in files.items():
            a = have.get(name % m[1])
            sha = str((a or {}).get("digest") or "").removeprefix("sha256:")
            if a and re.fullmatch(r"[0-9a-f]{64}", sha):
                out[key] = {"size": int(a["size"]), "sha256": sha}
        if len(out) == len(files) and (best is None or ver_key(m[1]) > ver_key(best["version"])):
            best = {"version": m[1], "assets": out}
    return best


def live(name):
    r = requests.get(SITE + name, timeout=15, headers={"Cache-Control": "no-cache"})
    return r.json() if r.status_code == 200 else {"version": "0.0.0"}


def on_site(name, size):
    r = requests.head(SITE + name, timeout=15, headers={"Cache-Control": "no-cache"})
    return r.status_code == 200 and int(r.headers.get("Content-Length") or 0) == size


def ssh():
    cfg = json.load(open(os.path.join(ROOT, "release.config.json"), encoding="utf-8-sig"))
    key = ["-i", os.path.expanduser(cfg["ssh_key"])] if cfg.get("ssh_key") else []
    return ["ssh", "-T", "-o", "ServerAliveInterval=20", "-p", str(cfg["ssh_port"])] + key + [cfg["ssh_target"]]


def publish(manifest, files, releases, dry):
    new, old = newest(releases, files), live(manifest)["version"]
    if not new:
        sys.exit("GitHub 上没有齐全的发布：" + manifest)
    ver = new["version"]
    print("%s：官网 %s，GitHub 最新 %s" % (manifest, old, ver), flush=True)
    if ver_key(ver) < ver_key(old):
        return
    want = {files[k] % ver: x for k, x in new["assets"].items()}
    missing = [n for n, x in want.items() if not on_site(n, x["size"])]
    if ver == old and not missing:
        return
    if dry:
        print("  要放上去：", missing or "只换清单")
        return
    jobs = []
    for n in missing:                                        # 名字都来自上面的固定格式和 x.y.z 版本号，不会带特殊字符
        cmd = ('set -e; cd /var/www/toolbox; T=$(mktemp); trap \'rm -f "$T"\' EXIT; curl -fsSL --retry 5 --retry-all-errors -o "$T" '
               '"https://github.com/littlezuicat/CoderBox/releases/download/v%s/%s"; echo "%s  $T" | sha256sum -c --quiet; '
               'sudo install -m 644 "$T" ".%s.new"; sudo mv ".%s.new" "%s"' % (ver, n, want[n]["sha256"], n, n, n))
        jobs.append((n, subprocess.Popen(ssh() + [cmd])))
    bad = [n for n, p in jobs if p.wait() or not on_site(n, want[n]["size"])]
    if bad:
        sys.exit("没放好，清单没动：" + "、".join(bad))
    cmd = ('set -e; W=/var/www/toolbox; T=$(mktemp); cat > "$T"; python3 -m json.tool "$T" >/dev/null; sudo install -d -m 755 "$W/_prev"; '
           '[ ! -f "$W/%s" ] || sudo cp "$W/%s" "$W/_prev/%s-%s.json"; sudo install -m 644 "$T" "$W/%s"; rm -f "$T"'
           % (manifest, manifest, manifest[:-5], old, manifest))
    subprocess.run(ssh() + [cmd], input=json.dumps(new).encode(), check=True)
    if live(manifest) != new:
        sys.exit("清单传上去了，但官网上读到的不一样：" + manifest)
    print("  已放到官网：" + "、".join(want), flush=True)


def main():
    r = requests.get(RELEASES, params={"per_page": 30}, timeout=20, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    for manifest, files in KINDS.items():
        publish(manifest, files, r.json(), "--dry" in sys.argv)


if __name__ == "__main__":
    main()
