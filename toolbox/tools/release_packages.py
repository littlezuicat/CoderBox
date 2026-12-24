# -*- coding: utf-8 -*-
"""出 Mac / Linux 安装包：给已经发布的当前版本打 v<版本> 标签 → 等 GitHub 打完两套包 → 把 Mac 安装包和清单放到官网。
平时的更新三个平台都走更新包（release.ps1），不用跑这个；打包配置、引导程序、依赖变了，或者想让新下载的人直接拿到新版时才跑。
用法（在 toolbox 目录下）：python tools/release_packages.py        要先装好并登录 gh"""
import json
import os
import re
import subprocess
import sys
import time

import mac_manifest

ROOT = mac_manifest.ROOT
REPO = "littlezuicat/CoderBox"


def out(*cmd):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def main():
    ver = re.search(r'APP_VERSION = "([\d.]+)"', open(os.path.join(ROOT, "py", "majing", "__init__.py"), encoding="utf-8").read())[1]
    tag = "v" + ver
    out("git", "fetch", "-q", "origin")
    if out("git", "rev-list", "origin/main..HEAD"):
        sys.exit("还有提交没推上去，先推送再出安装包")
    if not out("git", "ls-remote", "--tags", "origin", "refs/tags/" + tag):
        subprocess.run(["git", "tag", "-f", tag], cwd=ROOT, check=True)
        subprocess.run(["git", "push", "-q", "origin", "refs/tags/" + tag], cwd=ROOT, check=True)
        print("已推送标签 " + tag, flush=True)
    t0 = time.time()
    while time.time() - t0 < 3600:
        time.sleep(20)
        runs = json.loads(out("gh", "run", "list", "-R", REPO, "--branch", tag, "-L", "10", "--json", "workflowName,status,conclusion,url"))
        done = [r for r in runs if r["status"] == "completed"]
        bad = [r for r in done if r["conclusion"] != "success"]
        if bad:
            sys.exit("打包失败：" + "、".join(r["workflowName"] + " " + r["url"] for r in bad))
        if len(runs) >= 2 and len(done) == len(runs):
            print("%s 打完，用了 %d 分钟" % ("、".join(r["workflowName"] for r in done), (time.time() - t0) / 60), flush=True)
            return mac_manifest.main()
    sys.exit("等了一小时还没打完，到 GitHub 上看看；打完后跑 tools/mac_manifest.py")


if __name__ == "__main__":
    main()
