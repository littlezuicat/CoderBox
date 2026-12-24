# -*- coding: utf-8 -*-
"""生成打包需要的几样东西（输出到 stage/）：
  payload-<版本>.zip   负载包：py 源码 + 界面（web/dist），约 1 MB；exe 里内置一份，日常更新只下载它
  runtime.txt          运行时 id：由“第三方依赖 + 打包配置 + 引导程序 + 被用到的模块清单”算出的哈希。
                       id 没变 = 现有的 exe 还能跑新负载包 = 这次发布只需要传负载包；变了 = 要重新打整个 exe
  hiddenimports.json   负载包里用到的所有模块名（含标准库）：我们自己的代码不再被冻进 exe，PyInstaller 看不到它们的 import，要在 spec 里补上
用法：python tools/build_payload.py            （在 toolbox 目录下跑）"""
import ast
import hashlib
import json
import os
import re
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PY = os.path.join(ROOT, "py")
WEB = os.path.join(ROOT, "web", "dist")
OUT = os.path.join(ROOT, "stage")
OWN = {"majing", "api", "main", "boot"}
SKIP_DIRS = {"__pycache__", "tests"}
SKIP_FILES = {"boot.py", "majing-remote.exe"}        # 引导程序在 exe 里；远程组件已不随程序启动，不打包


def app_version():
    with open(os.path.join(PY, "majing", "__init__.py"), encoding="utf-8") as f:
        return re.search(r'APP_VERSION = "(\d+\.\d+\.\d+)"', f.read()).group(1)


def payload_files():
    for base, rel_root in ((PY, "py"), (WEB, os.path.join("web", "dist"))):
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d not in SKIP_DIRS]
            for fn in fns:
                if fn in SKIP_FILES or fn.endswith((".pyc", ".log")):
                    continue
                full = os.path.join(dp, fn)
                yield full, os.path.join(rel_root, os.path.relpath(full, base)).replace("\\", "/")


def scan_imports():
    names = set()
    for full, arc in payload_files():
        if not arc.startswith("py/") or not full.endswith(".py"):
            continue
        try:
            tree = ast.parse(open(full, encoding="utf-8").read(), full)
        except SyntaxError as e:
            sys.exit("语法错误 %s: %s" % (full, e))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    names.add(a.name)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module)
                for a in node.names:
                    names.add(node.module + "." + a.name)
    return sorted(n for n in names if n.split(".")[0] not in OWN)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def runtime_id(mods):
    """第三方依赖 + 打包配置 + 引导程序 + 用到的模块清单 + Python 版本 的哈希。"""
    h = hashlib.sha256()
    for name in ("requirements.lock", "requirements.txt", "MajingToolbox.spec"):
        p = os.path.join(ROOT, name)
        if os.path.exists(p):
            h.update(open(p, "rb").read().replace(b"\r\n", b"\n"))
    h.update(open(os.path.join(PY, "boot.py"), "rb").read().replace(b"\r\n", b"\n"))
    h.update("\n".join(mods).encode("utf-8"))
    # Linux 用系统自带的 Python（要配系统的 GTK 绑定，常常不是 3.11）。负载包是纯源码，哪个版本都能跑，
    # 编号就按 3.11 算：和 Windows、Mac 一样，才能装同一个更新包。
    h.update(("py%d.%d" % ((3, 11) if sys.platform.startswith("linux") else sys.version_info[:2])).encode())
    return h.hexdigest()[:16]


def ensure_rdesk_key():
    """桌面中控的公钥不在仓库里：本机从 ~/.majing-release/rdesk.key 取，GitHub 上打包从密文 RDESK_KEY 来。"""
    p = os.path.join(PY, "majing", "rdesk.key")
    k = os.environ.get("RDESK_KEY", "").strip()
    home = os.path.join(os.path.expanduser("~"), ".majing-release", "rdesk.key")
    if not k and os.path.exists(home):
        with open(home, encoding="ascii") as f:
            k = f.read().strip()
    if k and not os.path.exists(p):
        with open(p, "w", encoding="ascii", newline="\n") as f:
            f.write(k + "\n")
    if not os.path.exists(p):
        if os.environ.get("RDESK_KEY_REQUIRED"):
            sys.exit("没有桌面中控的公钥：先在 GitHub 仓库的 Actions secrets 里加 RDESK_KEY，否则发出去的包用不了公网远程桌面")
        print("没有 rdesk.key：打出来的包用不了公网远程桌面（内网直连不受影响）", file=sys.stderr)


def main():
    ensure_rdesk_key()
    if not os.path.isdir(WEB):
        sys.exit("先构建界面：cd web; npm run build")
    os.makedirs(OUT, exist_ok=True)
    ver = app_version()
    mods = scan_imports()
    runtime = runtime_id(mods)
    with open(os.path.join(OUT, "runtime.txt"), "w", encoding="ascii") as f:
        f.write(runtime)
    with open(os.path.join(OUT, "hiddenimports.json"), "w", encoding="utf-8") as f:
        json.dump(mods, f, ensure_ascii=False, indent=0)
    zpath = os.path.join(OUT, "payload-%s.zip" % ver)
    n = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("payload.json", json.dumps({"version": ver, "runtime": runtime}))
        for full, arc in sorted(payload_files(), key=lambda x: x[1]):
            z.write(full, arc)
            n += 1
    # 固定名字的副本：PyInstaller 打包时内置这一份
    with open(zpath, "rb") as f, open(os.path.join(OUT, "payload.zip"), "wb") as g:
        data = f.read()
        g.write(data)
    print(json.dumps({"version": ver, "runtime": runtime, "zip": zpath, "size": len(data), "sha256": sha(data), "files": n, "modules": len(mods)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
