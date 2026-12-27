# -*- coding: utf-8 -*-
"""给连上的 Linux / Mac 主机和本机自动装代码分析组件（basedpyright + node），不用 root、不动系统和用户的 Python 环境。
主机装在 ~/.cache/majing/pyls-版本/；本机（含 Windows）直接用 Python 解压到工具箱的数据目录，见 install_local。

服务器自己能上网：让它从国内镜像下。上不了网：工具箱在本机下好（只下一次，留着给别的主机用），经已有的 SSH 连接分块推过去，断了下次接着传。
两条路下来的都是 PyPI 上的原包，核对 SHA-256 后才解压；解压到临时目录，node 跑得起来才改成正式名字，所以不会留下装了一半的。
装不了的（Windows 主机、系统太旧、硬盘不够）静默跳过，界面退回简易跳转。

服务器上的清理：一律先 cd 进固定目录（进不去就退出），再删写死的相对名字。别改成用 shell 变量拼路径——变量空了会删到别处。"""
import hashlib
import logging
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile

from majing.core import localhost, vscserver
from majing.core.pyls import VER, local_dir
from majing.core.sshconn import _run_long, _run_stdin, detect_os
from majing.core.sshpool import exec_client
from majing.settings import _path

log = logging.getLogger("majing.pyls")
MIRRORS = ("https://mirrors.aliyun.com/pypi", "https://pypi.tuna.tsinghua.edu.cn", "https://files.pythonhosted.org")
# 换版本时 pyls.VER 和这里一起改：路径、大小、SHA-256 都从 https://pypi.org/pypi/<包>/<版本>/json 抄
_LS = ("packages/de/53/0031b22e118264a57a3b64dfc0c8f0659b81af5bccd419ac62933013c601/basedpyright-1.40.2-py3-none-any.whl",
       13694487, "3a53aeb93a86675ded0e12bc27bd8476c1742356de07ad8cab67bff18110c690")
_NODE = {
    "x86_64": ("packages/f4/89/6631d0982353da1bb7bc00bb1988f702822c62b42634f57999ee53b5c337/nodejs_wheel_binaries-24.19.0-py2.py3-none-manylinux_2_28_x86_64.whl",
               61123607, "4196a947bcc883f2003ab101762d729f3e99b5e86b75bd09151563403e2eceb8"),
    "aarch64": ("packages/5f/a8/0147149415195c59b8a72a594916bfb80d6be4d586f9fbfda313889e0efc/nodejs_wheel_binaries-24.19.0-py2.py3-none-manylinux_2_28_aarch64.whl",
                60588256, "4e029dadfae1295876063c96b236f673487e8c27379fe146c1e2250283520227"),
    "mac-arm64": ("packages/8c/52/0774b52c7be8151ad9d5aff44edc100c3f13d6d8eb3765f63ffa40e69fe8/nodejs_wheel_binaries-24.19.0-py2.py3-none-macosx_13_0_arm64.whl",
                  56047203, "e12cbfd69089504e42fb14194ce734a9dcf3eb38c820ca63dd511d36fb964e9c"),
    "mac-x86_64": ("packages/67/3a/4fdbbfecf2c23d52c0e3f68de7f7c1b3c97a26d328c69c5f6c49c48e340e/nodejs_wheel_binaries-24.19.0-py2.py3-none-macosx_13_0_x86_64.whl",
                   56219459, "1c890adf4b7e6556ccc1ca66c866bb81884b6c9a581dee4e530dc7f78fb9d514"),
    "win-x86_64": ("packages/88/d1/e3be8fa327a795bcaf7a19cd84299e338a7bce32ff0665fdce9cfa22573c/nodejs_wheel_binaries-24.19.0-py2.py3-none-win_amd64.whl",
                   42448503, "67e3abeb9c3830cae8c8487ae8a2af7cc27dfa75af06145cee5ca7d1857c81bd"),
}
GLIBC = (2, 28)                           # node 24 的要求
MACOS = (13, 5)                           # 同上
NEED_MB = 1024                            # 主目录至少剩这么多才装（装完约 200 MB，过程中再多 75 MB）
CHUNK = 2 * 1024 * 1024
RETRY = 1800

on_ready = None                           # 回调 alias：这台装好了（api 里设置）
_ST = {}                                  # alias -> {run, ok, never, t}
_LOCK = threading.Lock()
_GATE = threading.Semaphore(2)            # 同时最多往两台推，别把本机的网占满；自己下的不占名额
_DL = threading.Lock()                    # 本机只下一份

# 脚本里的 @名字@ 由 _fill 换成写死的值
_PROBE = r'''
if [ -x "$HOME/.cache/majing/pyls-@VER@/node" ] && [ -f "$HOME/.cache/majing/pyls-@VER@/basedpyright/langserver.index.js" ]; then echo MJHAVE; exit 0; fi
# Mac 上没装命令行工具时，一碰 python3 就弹安装窗口：只用系统自带的 unzip
s=$(uname -s); u=; [ "$s" != Darwin ] && command -v python3 >/dev/null 2>&1 && python3 -c 'import zipfile,zlib' 2>/dev/null && u=python3
[ -z "$u" ] && command -v unzip >/dev/null 2>&1 && u=unzip
echo "MJINFO	$(uname -m)	$(getconf GNU_LIBC_VERSION 2>/dev/null | cut -d' ' -f2)	$(df -Pm "$HOME" 2>/dev/null | awk 'END{print $4}')	$u	$s	$(sw_vers -productVersion 2>/dev/null)"
'''
_CD = r'''mkdir -p "$HOME/.cache/majing/dl" && cd "$HOME/.cache/majing/dl" || exit 1
'''
_SUM = r'''sum() { { sha256sum < "$1" || shasum -a 256 < "$1"; } 2>/dev/null | cut -d' ' -f1; }
'''
# 参数是几个下载地址；成功打印 MJGOT
_FETCH = _CD + _SUM + r'''
[ -f @NAME@ ] && [ "$(sum @NAME@)" = @SHA@ ] && { echo MJGOT; exit 0; }
command -v curl >/dev/null 2>&1 || exit 0
for u in "$@"; do
  curl -fsSL --connect-timeout 6 --speed-limit 30000 --speed-time 20 -C - -o @PART@ "$u" 2>/dev/null
  r=$?
  [ -f @PART@ ] && [ "$(sum @PART@)" = @SHA@ ] && mv -f @PART@ @NAME@ && { echo MJGOT; exit 0; }
  case $r in 6|7|28|35) ;; *) : > @PART@;; esac
done
'''
_SIZE = _CD + r'''[ -f @PART@ ] || : > @PART@; echo "MJSIZE	$(wc -c < @PART@ | tr -d ' ')"'''
_EMPTY = _CD + r''': > @PART@'''
_APPEND = _CD + r'''cat >> @PART@; echo "MJSIZE	$(wc -c < @PART@ | tr -d ' ')"'''
_CHECK = _CD + _SUM + r'''if [ "$(sum @PART@)" = @SHA@ ]; then mv -f @PART@ @NAME@ && echo MJGOT; else : > @PART@; fi'''

_UNPACK = r'''
cd "$HOME/.cache/majing" || exit 1
rm -rf ./pyls-@VER@.tmp-@ME@
mkdir ./pyls-@VER@.tmp-@ME@ || exit 1
unpack() {
  if [ @TOOL@ = python3 ]; then
    nice -n 10 python3 - ./dl/@LS@ ./dl/@NODE@ ./pyls-@VER@.tmp-@ME@ <<'PY'
import sys, zipfile
ls, nd, t = sys.argv[1:]
with zipfile.ZipFile(ls) as z:
    z.extractall(t, [n for n in z.namelist() if n.startswith("basedpyright/") and not n.endswith((".map", ".py"))])
with zipfile.ZipFile(nd) as z:
    z.extract("nodejs_wheel/bin/node", t)
PY
  else       # 整包解开：各家 unzip 的通配符跨不跨目录不一样，别用
    nice -n 10 unzip -qo ./dl/@LS@ -d ./pyls-@VER@.tmp-@ME@ && nice -n 10 unzip -qo ./dl/@NODE@ nodejs_wheel/bin/node -d ./pyls-@VER@.tmp-@ME@
  fi
}
work() {
  unpack || return 1
  mv ./pyls-@VER@.tmp-@ME@/nodejs_wheel/bin/node ./pyls-@VER@.tmp-@ME@/node && chmod 755 ./pyls-@VER@.tmp-@ME@/node || return 1
  rmdir ./pyls-@VER@.tmp-@ME@/nodejs_wheel/bin ./pyls-@VER@.tmp-@ME@/nodejs_wheel
  v=$(./pyls-@VER@.tmp-@ME@/node --version 2>&1) || { echo "MJBAD	$v" | head -c 300; return 1; }
  [ -f ./pyls-@VER@.tmp-@ME@/basedpyright/langserver.index.js ] && [ -d ./pyls-@VER@.tmp-@ME@/basedpyright/dist/typeshed-fallback ] || return 1
  if [ -x ./pyls-@VER@/node ] && [ -f ./pyls-@VER@/basedpyright/langserver.index.js ]; then return 0; fi
  rm -rf ./pyls-@VER@
  mv ./pyls-@VER@.tmp-@ME@ ./pyls-@VER@
}
if work; then rm -f ./dl/@LS@ ./dl/@NODE@; rmdir ./dl 2>/dev/null; echo MJDONE; fi
rm -rf ./pyls-@VER@.tmp-@ME@
'''


class Never(Exception):
    """这台装不了，这次运行里不再试"""


def _fill(script, **kw):
    for k, v in kw.items():
        if not re.fullmatch(r"\w[\w.-]*", str(v), re.A):          # 填进去的只能是普通文件名那样的字
            raise ValueError("脚本参数不对：%s" % k)
        script = script.replace("@%s@" % k, str(v))
    if re.search(r"@[A-Z]+@", script):
        raise ValueError("脚本里有没填上的参数")
    return script


def _sh(script, *a):
    return " ".join(["sh -c", shlex.quote(script), "sh"] + [shlex.quote(str(x)) for x in a])


def _field(out, tag):
    for ln in out.splitlines():
        if ln.split("\t")[0].strip() == tag:
            return ln.rstrip("\r").split("\t")[1:]
    return None


def _ver(s):
    try:
        return tuple(int(x) for x in s.split(".")[:2])
    except ValueError:
        return (0, 0)


def plan(info):
    """按探测结果决定装哪个 node；装不了抛 Never。info = [架构, glibc, 剩余 MB, 解压工具, uname -s, macOS 版本]"""
    arch, libc, free, unz, system, mac = (list(info) + [""] * 6)[:6]
    if system == "Darwin":
        arch = "mac-" + arch
    else:
        arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    if arch not in _NODE:
        raise Never("处理器架构 %s 没有对应的组件" % (arch or "未知"))
    if system == "Darwin":
        if _ver(mac) < MACOS:
            raise Never("系统太旧（macOS %s，要 13.5 以上）" % (mac or "未知"))
    elif _ver(libc) < GLIBC:
        raise Never("系统太旧（glibc %s，要 2.28 以上）" % (libc or "未知"))
    if unz not in ("python3", "unzip"):
        raise Never("没有 python3 也没有 unzip，解压不了")
    if not free.isdigit() or int(free) < NEED_MB:
        raise OSError("主目录剩余空间不够（%s MB）" % (free or "?"))
    return _NODE[arch], unz


def _name(item):
    return item[0].rsplit("/", 1)[1]


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _local(item):
    """本机的那一份；没有就下（下过的直接用）。"""
    name = _name(item)
    d = os.path.join(os.path.dirname(_path()), "pyls")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    keep = name.split("-")[0] + "-*" + name.rsplit("-", 1)[1]        # 只清同一个包同一种系统和架构的旧版本
    with _DL:
        for _ in range(2):
            vscserver._download(["%s/%s" % (m, item[0]) for m in MIRRORS], p, lambda *a: None, magic=b"PK", keep=keep)
            if _sha(p) == item[2]:
                return p
            os.remove(p)
    raise OSError("本机下载到的安装包校验不对")


def _push(c, item, fill):
    size, p = item[1], _local(item)

    def go(script, data=b"", timeout=30):
        out = _run_stdin(c, _sh(fill(script)), data, timeout)[1]
        r = _field(out, "MJSIZE")
        return out, int(r[0]) if r and r[0].isdigit() else None
    at, stuck = go(_SIZE)[1], 0
    if at is None:
        raise OSError("主目录写不进去")
    if at > size:
        go(_EMPTY)
        at = 0
    with _GATE, open(p, "rb") as f:
        while at < size:
            f.seek(at)
            now = go(_APPEND, f.read(CHUNK), 180)[1]
            now = at if now is None else now
            stuck = stuck + 1 if now <= at else 0
            if stuck >= 3 or now > size:
                raise OSError("传不过去（硬盘或配额满了？）")
            at = now
    if "MJGOT" not in go(_CHECK, timeout=120)[0]:
        raise OSError("传过去的安装包校验不对")


def _local_node():
    """本机该用哪个 node；装不了抛 Never。"""
    m = platform.machine().lower()
    arch = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}.get(m, m)
    if sys.platform == "win32":
        key = "win-" + arch                                      # ARM 的 Windows 能跑 x64 的 node
        if key == "win-aarch64":
            key = "win-x86_64"
    elif sys.platform == "darwin":
        if _ver(platform.mac_ver()[0]) < MACOS:
            raise Never("系统太旧（要 macOS 13.5 以上）")
        key = "mac-" + ("arm64" if arch == "aarch64" else arch)
    else:
        key = arch
        if _ver(platform.libc_ver()[1]) < GLIBC:
            raise Never("系统太旧（要 glibc 2.28 以上）")
    if key not in _NODE:
        raise Never("处理器架构 %s 没有对应的组件" % (m or "未知"))
    return _NODE[key]


def install_local():
    """装到本机（这台电脑自己）。和 install 一样的返回约定。解压到临时目录、node 跑得起来才改成正式名字。"""
    d = local_dir()
    node = os.path.join(d, "node.exe" if sys.platform == "win32" else "node")
    if os.path.isfile(node) and os.path.isfile(os.path.join(d, "basedpyright", "langserver.index.js")):
        return False
    item = _local_node()
    parent = os.path.dirname(d)
    os.makedirs(parent, exist_ok=True)
    if shutil.disk_usage(parent).free < NEED_MB << 20:
        raise OSError("硬盘剩余空间不够")
    t0 = time.time()
    ls, nd = _local(_LS), _local(item)
    tmp = d + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with zipfile.ZipFile(ls) as z:
            z.extractall(tmp, [n for n in z.namelist() if n.startswith("basedpyright/") and not n.endswith((".map", ".py"))])
        with zipfile.ZipFile(nd) as z:
            src = "nodejs_wheel/node.exe" if sys.platform == "win32" else "nodejs_wheel/bin/node"
            with z.open(src) as a, open(os.path.join(tmp, os.path.basename(node)), "wb") as b:
                shutil.copyfileobj(a, b)
        exe = os.path.join(tmp, os.path.basename(node))
        os.chmod(exe, 0o755)
        r = subprocess.run([exe, "--version"], capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode:
            raise Never("node 跑不起来：%s" % r.stderr.decode("utf-8", "replace")[:200])
        shutil.rmtree(d, ignore_errors=True)                     # 上次坏在半路的
        os.replace(tmp, d)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for p in (nd,):                                              # 解开了就不用留着压缩包；Linux 那个还要推给别的主机
        if sys.platform != "linux":
            os.remove(p)
    log.info("本机装好了代码分析组件（%.0f 秒）", time.time() - t0)
    return True


def install(alias):
    """装一台。已经有了返回 False，装上了返回 True；装不了抛 Never，这次没成抛别的。"""
    if localhost.is_local(alias):
        return install_local()
    c = exec_client(alias)
    if detect_os(c) not in ("Linux", "Darwin"):
        raise Never("不是 Linux 或 Mac")
    out = _run_long(c, _sh(_fill(_PROBE, VER=VER)), 30)[1]
    if "MJHAVE" in out:
        return False
    info = _field(out, "MJINFO")
    if info is None:
        raise OSError("探测没有结果")
    node, tool = plan(info)
    t0, how = time.time(), []
    me = hashlib.sha256(socket.gethostname().encode("utf-8", "replace")).hexdigest()[:8]      # 两台电脑同时往一台主机装，各用各的临时文件
    for item in (_LS, node):
        def fill(s, item=item):
            kw = {"NAME": _name(item), "SHA": item[2], "PART": "%s.%s.part" % (_name(item), me)}
            return _fill(s, **{k: v for k, v in kw.items() if "@%s@" % k in s})
        if "推送" not in how:                                     # 第一个就下不动的，第二个不用再试
            if "MJGOT" in _run_long(c, _sh(fill(_FETCH), *["%s/%s" % (m, item[0]) for m in MIRRORS]), 1200)[1]:
                how.append("自己下")
                continue
        how.append("推送")
        _push(c, item, fill)
    rc, out, err = _run_long(c, _sh(_fill(_UNPACK, VER=VER, ME=me, LS=_name(_LS), NODE=_name(node), TOOL=tool)), 300)
    if "MJDONE" not in out:
        bad = _field(out, "MJBAD")
        if bad:
            raise Never("node 跑不起来：%s" % bad[0][:200])
        raise OSError("解压没成（%s）：%s" % (rc, (err or out).strip()[-200:]))
    log.info("%s 装好了代码分析组件（%s，%.0f 秒）", alias, "、".join(how), time.time() - t0)
    return True


def auto(alias, again=False):
    """后台装，会阻塞到装完。装好过、正在装、刚失败过的直接返回。again=True：刚发现组件不在（容器重建过），装好过也重看。"""
    if os.environ.get("MAJING_NO_AUTO_PYLS"):
        return
    with _LOCK:
        st = _ST.setdefault(alias, {"run": False, "ok": False, "never": False, "t": 0})
        if st["run"] or st["never"] or (st["ok"] and not again) or (not st["ok"] and time.time() - st["t"] < RETRY):
            return
        st["run"] = True
    try:
        new = install(alias)
        st["ok"] = True
        if new and on_ready:
            on_ready(alias)
    except Never as e:
        st["never"] = True
        log.info("%s 不装代码分析组件：%s", alias, e)
    except Exception as e:                                       # noqa: BLE001
        st["ok"] = False
        log.info("%s 的代码分析组件这次没装上，过会儿再试：%s", alias, str(e) or type(e).__name__)
    finally:
        st.update(run=False, t=time.time())


def forget(alias):
    """主机信息改了：装不了、失败过的都重新看。"""
    with _LOCK:
        if not _ST.get(alias, {}).get("run"):
            _ST.pop(alias, None)
