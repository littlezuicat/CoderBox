# -*- coding: utf-8 -*-
"""更新服务器上的 Mac 版本清单（/toolbox/macos.json）。Mac 版工具箱先看它知不知道有新安装包，GitHub 连不上时只能靠它。
从 GitHub 上最新的、两种架构都齐的发布里取大小和 SHA-256，比线上的新才上传（旧的那份备份到 _prev）。
用法（在 toolbox 目录下）：python tools/mac_manifest.py [--dry]        tools/release_packages.py 出完安装包会自动跑"""
import json
import os
import re
import subprocess
import sys

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REPO = "https://api.github.com/repos/littlezuicat/CoderBox/releases"
LIVE = "https://www.zuicat.cn/toolbox/macos.json"
ARCHS = ("arm64", "x86_64")


def ver_key(v):
    return tuple(int(x) for x in v.split("."))


def newest(releases):
    """两种架构的 DMG 都传完、都有 SHA-256 的最新一版；没有返回 None。"""
    best = None
    for r in releases:
        m = re.fullmatch(r"v(\d+\.\d+\.\d+)", r.get("tag_name", ""))
        if not m or r.get("draft") or r.get("prerelease"):
            continue
        have = {a["name"]: a for a in r.get("assets", []) if a.get("state") == "uploaded"}
        out = {}
        for arch in ARCHS:
            a = have.get("CoderBox-%s-macos-%s.dmg" % (m[1], arch))
            sha = str((a or {}).get("digest") or "").removeprefix("sha256:")
            if a and re.fullmatch(r"[0-9a-f]{64}", sha):
                out[arch] = {"size": int(a["size"]), "sha256": sha}
        if len(out) == len(ARCHS) and (best is None or ver_key(m[1]) > ver_key(best["version"])):
            best = {"version": m[1], "assets": out}
    return best


def main():
    r = requests.get(REPO, params={"per_page": 30}, timeout=20, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    new = newest(r.json())
    if not new:
        sys.exit("GitHub 上没有两种架构都齐的 Mac 发布")
    live = requests.get(LIVE, timeout=10, headers={"Cache-Control": "no-cache"})
    old = live.json()["version"] if live.ok else "0.0.0"
    print("线上清单 %s，GitHub 最新 %s" % (old, new["version"]))
    if ver_key(new["version"]) <= ver_key(old):
        return
    body = json.dumps(new)
    if "--dry" in sys.argv:
        print(body)
        return
    cfg = json.load(open(os.path.join(ROOT, "release.config.json"), encoding="utf-8-sig"))
    ssh = ["ssh", "-p", str(cfg["ssh_port"])] + (["-i", os.path.expanduser(cfg["ssh_key"])] if cfg.get("ssh_key") else []) + [cfg["ssh_target"]]
    cmd = ('set -e; W=/var/www/toolbox; T=$(mktemp); cat > "$T"; python3 -m json.tool "$T" >/dev/null; sudo install -d -m 755 "$W/_prev"; '
           '[ ! -f "$W/macos.json" ] || sudo cp "$W/macos.json" "$W/_prev/macos-%s.json"; sudo install -m 644 "$T" "$W/macos.json"; rm -f "$T"' % old)
    subprocess.run(ssh + [cmd], input=body.encode(), check=True)
    now = requests.get(LIVE, timeout=10, headers={"Cache-Control": "no-cache"}).json()
    if now != new:
        sys.exit("传上去了，但线上读到的不一样：%s" % now)
    print("Mac 清单已更新到 " + new["version"])


if __name__ == "__main__":
    main()
