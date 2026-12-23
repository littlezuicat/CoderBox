# -*- coding: utf-8 -*-
"""打包后的更新实测（GitHub 的 Mac / Linux 机器上跑，见 .github/workflows/update-test.yml）：
  python3 tools/e2e_update.py prepare         把源码改成一个很旧的版本，界面加载完就自己点「更新」，然后去打包
  python3 tools/e2e_update.py run <程序文件>   启动打好的旧版，等它从线上装好新版、重启、新版界面加载成功
线上的更新包、签名都是真的，不用假服务器。只在临时的 HOME 里写东西。"""
import glob
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OLD = "2.1.0"
FEED = "https://www.zuicat.cn/toolbox/version.json"


def edit(rel, a, b):
    p = os.path.join(ROOT, *rel.split("/"))
    s = open(p, encoding="utf-8").read()
    n = re.subn(a, b, s, count=1)
    if n[1] != 1:
        sys.exit("%s 里找不到要改的地方：%s" % (rel, a))
    open(p, "w", encoding="utf-8").write(n[0])


def prepare():
    edit("py/majing/__init__.py", r'APP_VERSION = "[\d.]+"', 'APP_VERSION = "%s"' % OLD)
    edit("py/main.py", r"( +)api\._start_background\(\)\n", r"\1api._start_background()\n\1threading.Timer(3, api.update_install).start()\n")


def procs(home):
    """用这个 HOME 起的工具箱进程：[(pid, 命令行)]。"""
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [(int(p), c) for p, c in (x.split(None, 1) for x in out.splitlines() if len(x.split(None, 1)) == 2) if "MajingToolbox" in c and "e2e_update" not in c and "xvfb" not in c.lower()]


def run(exe):
    live = json.load(urllib.request.urlopen(urllib.request.Request(FEED, headers={"User-Agent": "MajingToolbox-e2e"}), timeout=20))
    want = live["version"]
    home = tempfile.mkdtemp(prefix="mj-e2e-")
    store = os.path.join(home, ".local", "share", "MajingToolbox", "payload")
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env["HOME"] = home
    env.pop("LOCALAPPDATA", None)
    print("旧版 %s → 线上 %s（编号 %s）" % (OLD, want, live["payload"]["runtime"]), flush=True)
    out = open(os.path.join(home, "out.txt"), "wb")
    first = subprocess.Popen([os.path.abspath(exe)], env=env, stdout=out, stderr=out, start_new_session=True)
    t0, ok, seen = time.time(), False, set()
    while time.time() - t0 < 150:
        for v in (OLD, want):
            for m in (".ok", ".launching", ".verified"):
                if (v, m) not in seen and os.path.exists(os.path.join(store, v, m)):
                    seen.add((v, m))
                    print("%5.1f 秒  %s %s" % (time.time() - t0, v, {".ok": "已解压", ".launching": "开始启动", ".verified": "界面加载成功"}[m]), flush=True)
        if (want, ".verified") in seen:
            time.sleep(8)                                    # 新版起来后再看几秒，别是刚加载完就退了
            now = procs(home)
            ok = any("--after-update=" in c for _, c in now) and first.poll() is not None
            print("旧进程已退出：%s；新进程：%s" % (first.poll() is not None, [c[-90:] for _, c in now]))
            break
        time.sleep(0.5)
    for p, _ in procs(home):
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    if not ok:
        for p in [out.name] + glob.glob(home + "/**/*.log", recursive=True):
            print("---- " + p)
            print(open(p, encoding="utf-8", errors="replace").read()[-6000:])
    print("自动更新实测：" + ("通过" if ok else "没通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif len(sys.argv) == 3 and sys.argv[1] == "run":
        sys.exit(run(sys.argv[2]))
    else:
        sys.exit(__doc__)
