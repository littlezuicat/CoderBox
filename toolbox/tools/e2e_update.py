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
    edit("py/main.py", r"( +)api\._start_background\(\)\n", r"\1api._start_background()\n\1if not os.environ.get('E2E_NO_UPDATE'): threading.Timer(3, api.update_install).start()\n")
    # 每 10 秒把各线程卡在哪写到 stacks.txt（用 __import__，不影响运行时编号）
    edit("py/main.py", r"( +)mode = run_mode\(args\)\n", r"""\1mode = run_mode(args)
\1if mode == "app":
\1    _f = globals()["_stk"] = open(os.path.join(os.path.expanduser("~"), "stacks.txt"), "w")
\1    __import__("faulthandler").dump_traceback_later(10, repeat=True, file=_f)
""")


def cold(exe, home, env):
    """连开三次，看界面多久出来。"""
    import socket
    t0 = time.time()
    socket.getfqdn("127.0.0.1")
    print("系统反查 127.0.0.1 用了 %.1f 秒（慢才测得出问题）" % (time.time() - t0), flush=True)
    d = os.path.join(home, ".local", "share", "MajingToolbox", "payload", OLD)
    for n in range(3):
        for m in (".verified", ".launching"):
            if os.path.exists(os.path.join(d, m)):
                os.remove(os.path.join(d, m))
        t0 = time.time()
        c = subprocess.Popen([os.path.abspath(exe)], env=dict(env, E2E_NO_UPDATE="1"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        while time.time() - t0 < 25 and not os.path.exists(os.path.join(d, ".verified")):
            time.sleep(0.1)
        took = time.time() - t0
        print("第 %d 次打开：%.1f 秒" % (n + 1, took), flush=True)
        if took > 10:
            print(open(home + "/stacks.txt").read()[:9000])
        time.sleep(3)
        c.kill()
        c.wait()


def procs(home):
    """用这个 HOME 起的工具箱进程：[(pid, 命令行)]。"""
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [(int(p), c) for p, c in (x.split(None, 1) for x in out.splitlines() if len(x.split(None, 1)) == 2) if "MajingToolbox" in c and "e2e_update" not in c and "xvfb" not in c.lower()]


def diagnose(home, env, exe):
    """没通过时把现场打出来：还活着的进程卡在哪、有没有崩溃报告；再直接启动一次新版，看是不是重启这一步的问题。"""
    now = procs(home)
    print("还在的进程：%s" % now, flush=True)
    if sys.platform != "darwin":
        return
    if os.path.exists(home + "/stacks.txt"):
        print("旧程序各线程的位置：\n" + open(home + "/stacks.txt").read())
    for p, _ in now:
        r = subprocess.run(["sample", str(p), "2"], capture_output=True, text=True)
        print("\n".join((r.stdout + r.stderr).splitlines()[24:110]))
    for f in glob.glob(os.path.expanduser("~/Library/Logs/DiagnosticReports/*")) + glob.glob(home + "/Library/Logs/DiagnosticReports/*"):
        if os.path.isdir(f):
            continue
        print("---- 崩溃报告 " + f)
        print(open(f, errors="replace").read()[:5000])
    subprocess.run(["screencapture", "-x", os.path.join(ROOT, "stage", "e2e-1.png")])
    r = subprocess.run(["log", "show", "--last", "2m", "--style", "compact", "--predicate", '(process == "MajingToolbox" OR process CONTAINS "WebKit") AND (messageType == error OR messageType == fault)'], capture_output=True, text=True)
    print("---- 系统日志\n" + "\n".join(x[:260] for x in r.stdout.splitlines()[-60:]))
    for p, _ in now:
        os.kill(p, signal.SIGKILL)
    for extra in ([], ["--after-update=999999"]):
        for f in glob.glob(home + "/.local/share/MajingToolbox/payload/*/.verified"):
            os.remove(f)
        for f in glob.glob(home + "/.local/share/MajingToolbox/payload/*/.launching"):
            os.remove(f)
        log = os.path.join(home, "direct.txt")
        with open(log, "wb") as o:
            c = subprocess.Popen([os.path.abspath(exe)] + extra, env=env, stdout=o, stderr=o, start_new_session=True)
        time.sleep(12)
        print("直接启动 %s：退出码 %s，加载成功 %s\n%s" % (extra, c.poll(), glob.glob(home + "/.local/share/MajingToolbox/payload/*/.verified"),
                                                open(log, errors="replace").read()[-3000:]), flush=True)
        subprocess.run(["screencapture", "-x", os.path.join(ROOT, "stage", "e2e-%d.png" % (2 + len(extra)))])
        c.kill()


def run(exe):
    for n in range(5):                                       # GitHub 的机器偶尔连不上我们服务器
        try:
            live = json.load(urllib.request.urlopen(urllib.request.Request(FEED, headers={"User-Agent": "MajingToolbox-e2e"}), timeout=15))
            break
        except OSError as e:
            print("没连上更新服务器：%s" % e, flush=True)
            if n == 4:
                raise
            time.sleep(5)
    want = live["version"]
    mac_ci = sys.platform == "darwin" and os.environ.get("CI")
    home = os.path.expanduser("~") if mac_ci else tempfile.mkdtemp(prefix="mj-e2e-")      # Mac 的网页组件换了 HOME 会不正常；GitHub 的机器用完就销毁，用真的
    store = os.path.join(home, ".local", "share", "MajingToolbox", "payload")
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env["HOME"] = home
    env.pop("LOCALAPPDATA", None)
    print("旧版 %s → 线上 %s（编号 %s）" % (OLD, want, live["payload"]["runtime"]), flush=True)
    cold(exe, home, env)
    out = open(os.path.join(home, "out.txt"), "wb")
    first = subprocess.Popen([os.path.abspath(exe)], env=env, stdout=out, stderr=out, start_new_session=True)
    t0, ok, seen = time.time(), False, set()
    while time.time() - t0 < 80:
        first.poll()                                         # 收掉退出的旧进程，不然新进程以为它还在，白等 20 秒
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
    if not ok:
        diagnose(home, env, exe)
    for p, _ in procs(home):
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    if not ok:
        for p in [out.name] + glob.glob(home + "/.config/MajingToolbox/*.log") + glob.glob(home + "/MajingToolbox/*.log"):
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
