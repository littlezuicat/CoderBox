# -*- coding: utf-8 -*-
"""把 Mac 安装包放到官网（/toolbox/CoderBox-<版本>-macos-<架构>.dmg），再更新清单 /toolbox/macos.json。
Mac 只从官网下，不走 GitHub（2026-12-24 用户定的，国内常常下不动）；GitHub 只是打包的地方。
取 GitHub 上最新的、两种架构都齐的发布，下到本机核对 SHA-256，传上去再核对一遍，都对了才换清单（旧清单备份到 _prev）。
用法（在 toolbox 目录下）：python tools/mac_manifest.py [--dry]        tools/release_packages.py 出完安装包会自动跑"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REPO = "https://api.github.com/repos/littlezuicat/CoderBox/releases"
SITE = "https://www.zuicat.cn/toolbox/"
LIVE = SITE + "macos.json"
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
            a = have.get(dmg(m[1], arch))
            sha = str((a or {}).get("digest") or "").removeprefix("sha256:")
            if a and re.fullmatch(r"[0-9a-f]{64}", sha):
                out[arch] = {"size": int(a["size"]), "sha256": sha}
        if len(out) == len(ARCHS) and (best is None or ver_key(m[1]) > ver_key(best["version"])):
            best = {"version": m[1], "assets": out}
    return best


def dmg(version, arch):
    return "CoderBox-%s-macos-%s.dmg" % (version, arch)


def on_site(name, size):
    r = requests.head(SITE + name, timeout=15, headers={"Cache-Control": "no-cache"})
    return r.status_code == 200 and int(r.headers.get("Content-Length") or 0) == size


def main():
    r = requests.get(REPO, params={"per_page": 30}, timeout=20, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    new = newest(r.json())
    if not new:
        sys.exit("GitHub 上没有两种架构都齐的 Mac 发布")
    live = requests.get(LIVE, timeout=10, headers={"Cache-Control": "no-cache"})
    old = live.json()["version"] if live.ok else "0.0.0"
    print("线上清单 %s，GitHub 最新 %s" % (old, new["version"]))
    if ver_key(new["version"]) < ver_key(old):
        return
    names = {dmg(new["version"], a): x for a, x in new["assets"].items()}
    missing = [n for n, x in names.items() if not on_site(n, x["size"])]
    if new["version"] == old and not missing:
        return
    body = json.dumps(new)
    if "--dry" in sys.argv:
        print(body, "要传：", missing)
        return
    cfg = json.load(open(os.path.join(ROOT, "release.config.json"), encoding="utf-8-sig"))
    key = ["-i", os.path.expanduser(cfg["ssh_key"])] if cfg.get("ssh_key") else []
    ssh = ["ssh", "-p", str(cfg["ssh_port"])] + key + [cfg["ssh_target"]]
    with tempfile.TemporaryDirectory() as tmp:
        for n in missing:
            path = os.path.join(tmp, n)
            print("下载 " + n, flush=True)
            subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", path, "https://github.com/littlezuicat/CoderBox/releases/download/v%s/%s" % (new["version"], n)], check=True)
            with open(path, "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != names[n]["sha256"]:
                    sys.exit(n + " 下载下来的 SHA-256 不对")
            print("上传 " + n, flush=True)
            subprocess.run(["scp", "-q", "-P", str(cfg["ssh_port"])] + key + [path, "%s:/tmp/%s" % (cfg["ssh_target"], n)], check=True)
            subprocess.run(ssh + ['set -e; echo "%s  /tmp/%s" | sha256sum -c --quiet; sudo install -m 644 "/tmp/%s" "/var/www/toolbox/.%s.new"; '
                                  'sudo mv "/var/www/toolbox/.%s.new" "/var/www/toolbox/%s"; rm -f "/tmp/%s"' % ((names[n]["sha256"],) + (n,) * 6)], check=True)
            if not on_site(n, names[n]["size"]):
                sys.exit(n + " 传上去了，但官网上读到的大小不对")
    cmd = ('set -e; W=/var/www/toolbox; T=$(mktemp); cat > "$T"; python3 -m json.tool "$T" >/dev/null; sudo install -d -m 755 "$W/_prev"; '
           '[ ! -f "$W/macos.json" ] || sudo cp "$W/macos.json" "$W/_prev/macos-%s.json"; sudo install -m 644 "$T" "$W/macos.json"; rm -f "$T"' % old)
    subprocess.run(ssh + [cmd], input=body.encode(), check=True)
    now = requests.get(LIVE, timeout=10, headers={"Cache-Control": "no-cache"}).json()
    if now != new:
        sys.exit("传上去了，但线上读到的不一样：%s" % now)
    print("官网上的 Mac 安装包和清单已是 " + new["version"])


if __name__ == "__main__":
    main()
