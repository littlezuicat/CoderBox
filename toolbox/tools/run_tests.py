# -*- coding: utf-8 -*-
"""跑全部离线测试（不连任何真实服务器），几组同时跑；有一组不过就返回 1。release.ps1 和 CI 都调它。"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PY = [sys.executable, "-W", "ignore"]
JOBS = [("tests/" + n[:-3], PY + ["-m", "unittest", "-q", n[:-3]], "tests") for n in sorted(os.listdir(os.path.join(ROOT, "tests"))) if n.startswith("test_") and n.endswith(".py")]
JOBS += [("日志进度解析", PY + ["tools/test_logprog.py"], "."), ("W&B 进度", PY + ["tools/test_wandbprogress.py"], ".")]
if shutil.which("node") and os.path.isdir(os.path.join(ROOT, "web", "node_modules")):         # 前端依赖没装就跳过（CI 里由前端那个任务跑）
    JOBS.append(("Python 代码语义", ["node", "../tools/test_pysem.mjs"], "web"))
    JOBS.append(("悬浮提示排版", ["node", "../tools/test_pydoc.mjs"], "web"))
    JOBS.append(("前端小工具", ["node", "../tests/web.test.mjs"], "web"))


def run(job):
    name, cmd, cwd = job
    t = time.time()
    home = tempfile.mkdtemp(prefix="mjtest_")          # 每组一个临时目录：绝不能碰到用户真实的 ssh 配置和工具箱设置
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "CLAUDE_SSH_DIR": os.path.join(home, "ssh"), "APPDATA": os.path.join(home, "ad"), "LOCALAPPDATA": os.path.join(home, "lad")}
    for k in ("CLAUDE_SSH_DIR", "APPDATA", "LOCALAPPDATA"):
        os.makedirs(env[k])
    try:
        r = subprocess.run(cmd, cwd=os.path.join(ROOT, cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env)
        return name, r.returncode, r.stdout + r.stderr, time.time() - t
    except subprocess.TimeoutExpired:
        return name, 1, "超过 120 秒没跑完", 120
    finally:
        shutil.rmtree(home, True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for name, code, out, dt in ex.map(run, JOBS):
            print("%s  %s（%.1f 秒）" % ("通过" if not code else "失败", name, dt))
            if code:
                bad += 1
                print(out[-4000:])
    print("全部通过" if not bad else "%d 组没通过" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
