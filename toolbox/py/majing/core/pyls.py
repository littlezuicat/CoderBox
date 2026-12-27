# -*- coding: utf-8 -*-
"""Python 代码分析：在用户自己的服务器上跑 basedpyright（Pylance 的开源平替），经 SSH 通道说 LSP。
“本机”（这台电脑自己，Windows、Mac、Linux 都行）不走 SSH，直接起进程，见 LocalSession。

分析放在服务器上才看得到那边装的包（torch 之类）。组件放在服务器的 ~/.cache/majing/pyls-版本/（node + basedpyright），
没有就 open() 返回 ok=False，前端退回本机的简易分析（pysem.ts）。进程跟着 SSH 通道走：断开、闲置都会退出，不留在服务器上。
一台主机一个进程，多个项目用多个 workspaceFolder。界面那边的文件内容、改动由前端按顺序送来，这里只转发和裁剪。
"""
import json
import logging
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.parse
from urllib.parse import quote

from majing.settings import _path, settings
from majing.core import localhost
from majing.core.sshpool import exec_client

log = logging.getLogger("majing.pyls")
VER = "1.40.2"
IDLE = 5 * 60                             # 这么久没有任何请求就退出，把内存还给服务器
HEAP = (512, 1024, 2048)                  # 内存上限（MB）：用到七成五时分析器自己会清缓存；项目太大撑爆了就换下一档重启，并记住这台用哪一档
# 停手几秒就主动回收一次、把空出来的内存还给系统：node 自己不急着收，同样的活会多占两三百 MB
_GC = ('let t,b=0;const f=process.env.LS,g=()=>{const r=process.memoryUsage().rss;if(r<b*1.1)return;'
       'try{gc({type:"major",flavor:"last-resort"})}catch{gc()}b=process.memoryUsage().rss};'
       'process.stdin.on("data",()=>{clearTimeout(t);t=setTimeout(g,4000)});process.argv.splice(1,0,f);require(f)')
ASK = {"textDocument/hover", "textDocument/completion", "textDocument/definition", "textDocument/references", "textDocument/semanticTokens/full", "completionItem/resolve"}
LATEST = {"textDocument/hover", "textDocument/completion", "textDocument/semanticTokens/full"}      # 新的来了，旧的就不用答了
SYNC = {"textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"}
# 解释器装包的目录（还没建出来的用户目录也算上）
_LIBS = ('import sys,site,json;print(json.dumps([p for p in sys.path if p.endswith(("site-packages","dist-packages"))]'
         '+[site.getusersitepackages()]))')

# 只标真会出错的：没导入、名字写错、参数个数不对。类型对不上的一律不报——没写类型标注的代码会满屏波浪线
CONFIG = {
    "diagnosticMode": "openFilesOnly", "typeCheckingMode": "off", "autoSearchPaths": True, "useLibraryCodeForTypes": True, "autoImportCompletions": True,
    "exclude": ["**/node_modules", "**/__pycache__", "**/.*", "**/wandb", "**/site-packages"],
    "diagnosticSeverityOverrides": {"reportUndefinedVariable": "warning", "reportCallIssue": "error", "reportMissingImports": "warning",
                                    "reportMissingModuleSource": "none", "reportAttributeAccessIssue": "none", "reportIndexIssue": "none"},
}

# 找项目根：往上找有标记的目录；没有就用打开着的文件夹（主目录和 / 不行，会把整个盘扫一遍），再不行用文件所在目录。
# 跳进库里的文件（site-packages）不算项目，按打开着的文件夹来，不然会选错解释器
_ROOT = r'''
f=$1; w=$2
case "$f" in */site-packages/*|*/dist-packages/*|*/lib/python3*) [ -n "$w" ] && f=$w/x;; esac
d=$(dirname "$f"); r=
while [ "$d" != / ] && [ "$d" != "$HOME" ] && [ -n "$d" ] && [ "$d" != . ]; do
  for m in .git pyproject.toml setup.py setup.cfg requirements.txt pyrightconfig.json venv/bin/python .venv/bin/python; do [ -e "$d/$m" ] && r=$d && break 2; done
  d=$(dirname "$d")
done
if [ -z "$r" ]; then case "$f" in "$w"/*) [ "$w" != "$HOME" ] && [ "$w" != / ] && [ -n "$w" ] && r=$w;; esac; fi
[ -z "$r" ] && r=$(dirname "$f")
v=; for m in .venv venv; do [ -x "$r/$m/bin/python" ] && v=$r/$m/bin/python && break; done
'''
_FIND = _ROOT + r'''printf 'MJROOT\t%s\t%s\n' "$r" "$v"'''
_START = r'''
P=$HOME/.cache/majing/pyls-%s
[ -x "$P/node" ] && [ -f "$P/basedpyright/langserver.index.js" ] || { echo MJNO; exit 0; }
echo "MJOK	$$"
export LC_ALL=zh_CN.UTF-8
export LS=$P/basedpyright/langserver.index.js MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=131072 MALLOC_MMAP_THRESHOLD_=131072
exec nice -n 5 "$P/node" --expose-gc --max-semi-space-size=4 --max-old-space-size=@HEAP@ -e '%s' -- --stdio
''' % (VER, _GC)

emit = None                               # 回调 (类型, 数据)，api 里设置
missing = None                            # 回调 alias：这台没有组件（pylsetup 去装），api 里设置
_LOCK = threading.Lock()
_S = {}                                   # alias -> Session
_OPENING = {}                             # alias -> 锁：同一台只起一个
_NONE = {}                                # alias -> 没装组件，什么时候再看一次
_SID = [0]


def _level(alias):
    return min(int(settings.get("pyls_heap", {}).get(alias, 0)), len(HEAP) - 1)


def uri(path):
    return "file://" + quote(path)


def path_of(u):
    p = urllib.parse.unquote(u[7:]) if u.startswith("file://") else u
    return re.sub(r"^/([a-z]):", lambda m: "/%s:" % m.group(1).upper(), p)        # Windows 上分析器回的盘符是小写的，文件栏用大写


def local_dir():
    """本机那份组件装在哪。"""
    return os.path.join(os.path.dirname(_path()), "pyls", "run-" + VER)


def _fs(path):
    """文件栏里的写法（Windows 是 /C:/…）→ 本机真正的路径。"""
    return os.path.normpath(path[1:] if re.match(r"^/[A-Za-z]:", path) else path) if path else ""


def _editor(path):
    p = path.replace("\\", "/")
    return p if p.startswith("/") else "/" + p


def local_root(path, folder):
    """和 _ROOT 一样的找法，在本机直接看。返回 (项目根, 项目自带的 venv 解释器)，根是文件栏的写法。"""
    f, w, home = _fs(path), _fs(folder), os.path.normpath(os.path.expanduser("~"))
    inside = lambda a, b: os.path.normcase(a).startswith(os.path.normcase(b).rstrip(os.sep) + os.sep)        # noqa: E731
    if w and re.search(r"[\\/](site-packages|dist-packages|lib[\\/]python3[^\\/]*)[\\/]", f, re.I):
        f = os.path.join(w, "x")
    exe = os.path.join("Scripts", "python.exe") if sys.platform == "win32" else os.path.join("bin", "python")
    marks = (".git", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pyrightconfig.json", os.path.join("venv", exe), os.path.join(".venv", exe))
    d, r = os.path.dirname(f), ""
    while d != os.path.dirname(d) and os.path.normcase(d) != os.path.normcase(home):
        if any(os.path.exists(os.path.join(d, m)) for m in marks):
            r = d
            break
        d = os.path.dirname(d)
    if not r and w and inside(f, w) and os.path.normcase(w) != os.path.normcase(home) and w != os.path.dirname(w):
        r = w
    r = r or os.path.dirname(f)
    venv = next((p for p in (os.path.join(r, n, exe) for n in (".venv", "venv")) if os.path.isfile(p)), "")
    return _editor(r), venv


def _pick_python(alias, venv):
    """选过环境就用选的；没选过先用项目里自带的 venv，再用服务器默认的那个。"""
    from majing.core import sshenv
    if not sshenv._pref(alias) and venv:
        return venv
    r = sshenv.run_python(alias)
    return r or venv or ""


class Session:
    pid_for_server = None                                        # 本机起的进程：告诉它工具箱的进程号，工具箱没了它自己退
    POLL = 10                                                    # 隔几秒看一次装包目录

    def __init__(self, alias, client):
        with _LOCK:
            _SID[0] += 1
            self.sid = _SID[0]
        self.alias, self.client = alias, client
        self.dead, self.n, self.wait, self.items = False, 0, {}, []
        self.docs = set()                                        # 开着的 Python 文件；全关了就不用再占着内存
        self.roots = {}                                          # 项目根 -> 解释器
        self.latest = {}                                         # 方法 -> 最近一次请求的编号
        self.extra, self.sought = [], set()                      # 代码里 sys.path 加进去的目录；找过的模块名
        self.libs = ((), [])                                     # 解释器 -> 它们装包的目录
        self.lock, self.last = threading.Lock(), time.time()
        self._spawn()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _spawn(self):
        """起进程，备好 self.ch（发请求、读报错）和 self.f（读回答）。没装组件抛 FileNotFoundError。"""
        alias, client = self.alias, self.client
        self.ch = client.get_transport().open_session(timeout=15)
        self.ch.exec_command("sh -c " + shlex.quote(_START.replace("@HEAP@", str(HEAP[_level(alias)]))))
        self.f = self.ch.makefile("rb")
        self.ch.settimeout(25)
        for _ in range(500):                                     # 登录脚本可能先打印一堆东西
            ln = self.f.readline().decode("utf-8", "replace").strip()
            if ln.startswith("MJOK"):
                self.pid = int(ln.split("\t")[1])
                break
            if ln == "MJNO" or not ln and self.ch.exit_status_ready():
                self.ch.close()
                raise FileNotFoundError
        else:
            self.ch.close()
            raise OSError("没有起来")
        self.ch.settimeout(None)

    def begin(self, root, py):
        self.roots[root] = py
        self.call("initialize", {
            "processId": self.pid_for_server, "rootUri": uri(root), "workspaceFolders": [{"uri": uri(root), "name": root}],
            "capabilities": {"workspace": {"configuration": True, "workspaceFolders": True}, "textDocument": {
                "synchronization": {}, "hover": {"contentFormat": ["plaintext"]}, "publishDiagnostics": {"tagSupport": {"valueSet": [1, 2]}}, "definition": {"linkSupport": False}, "references": {},
                "completion": {"contextSupport": True, "completionItem": {"snippetSupport": False, "documentationFormat": ["plaintext"], "resolveSupport": {"properties": ["documentation", "detail", "additionalTextEdits"]}}},
                "semanticTokens": {"requests": {"full": True}, "tokenTypes": _TYPES, "tokenModifiers": _MODS, "formats": ["relative"]}}}}, 30)
        self.send({"method": "initialized", "params": {}})

    def add_root(self, root, venv):
        if root not in self.roots:
            self.roots[root] = _pick_python(self.alias, venv)
            self.send({"method": "workspace/didChangeWorkspaceFolders", "params": {"event": {"added": [{"uri": uri(root), "name": root}], "removed": []}}})

    def send(self, m):
        b = json.dumps({"jsonrpc": "2.0", **m}, ensure_ascii=False).encode("utf-8")
        try:
            with self.lock:
                self.ch.sendall(b"Content-Length: %d\r\n\r\n" % len(b) + b)
        except Exception:                                        # noqa: BLE001
            self.close()
            raise OSError("代码分析断开了") from None

    def call(self, method, params, timeout=8):
        w = [threading.Event(), None]
        with self.lock:
            if self.dead:
                raise OSError("代码分析断开了")
            self.n += 1
            i = self.n
            self.wait[i] = w
            old = self.latest.get(method) if method in LATEST else None
            if method in LATEST:
                self.latest[method] = i
        if old in self.wait:
            self.send({"method": "$/cancelRequest", "params": {"id": old}})
        self.send({"id": i, "method": method, "params": params})
        if not w[0].wait(timeout):
            self.wait.pop(i, None)
            self.send({"method": "$/cancelRequest", "params": {"id": i}})
            raise TimeoutError
        if w[1] is None:
            raise OSError("代码分析断开了")
        if "error" in w[1]:
            raise RuntimeError(str(w[1]["error"].get("message") or "")[:200])
        return w[1].get("result")

    def _config(self, section, scope=""):
        if section == "python":
            py = self.roots.get(path_of(scope or "")) or next(iter(self.roots.values()), "")
            return {"pythonPath": py} if py else {}
        if section in ("basedpyright.analysis", "python.analysis"):
            return {**CONFIG, "extraPaths": self.extra}
        return {"analysis": {**CONFIG, "extraPaths": self.extra}} if section == "basedpyright" else None

    def _missing(self, rows):
        """说找不到的模块，在项目里找一找：代码里用 sys.path.insert 加了子目录的很常见，分析器看不懂那句，会误报。"""
        names = set()
        for d in rows:
            m = re.search(r'"([A-Za-z_]\w*)[\w.]*"', str(d.get("message") or "")) if d.get("code") == "reportMissingImports" else None
            if m and m.group(1) not in self.sought:
                names.add(m.group(1))
        if names:
            self.sought |= names
            threading.Thread(target=self._seek, args=(sorted(names)[:20],), daemon=True).start()

    def _seek(self, names):
        from majing.core.sshconn import _run
        cond = " -o ".join("-name %s -o -name %s.py" % (n, n) for n in names)
        cmd = "T=; command -v timeout >/dev/null 2>&1 && T='timeout 8'; for r in %s; do $T find \"$r\" -maxdepth 5 \\( -name '.*' -o -name node_modules -o -name site-packages -o -name wandb -o -name __pycache__ \\) -prune -o \\( %s \\) -print 2>/dev/null | head -40; done" % (" ".join(shlex.quote(r) for r in self.roots), cond)
        try:
            out = _run(self.client, "sh -c " + shlex.quote(cmd), 20)[1]
            new = []
            for n in names:
                hit = sorted((x for x in out.splitlines() if x.rsplit("/", 1)[-1] in (n, n + ".py")), key=lambda x: (x.count("/"), x))
                if hit and hit[0].rsplit("/", 1)[0] not in self.extra + new:
                    new.append(hit[0].rsplit("/", 1)[0])
            if new:
                self.extra += new
                log.info("%s 的代码分析补上搜索目录：%s", self.alias, new)
                self.send({"method": "workspace/didChangeConfiguration", "params": {"settings": None}})
        except Exception as e:                                   # noqa: BLE001
            log.info("%s 找模块没成：%s", self.alias, e)

    def _drain(self):
        try:
            for ln in self.ch.makefile_stderr("rb"):
                ln = ln.decode("utf-8", "replace").strip()
                log.info("[%s] %s", self.alias, ln[:300])
                if "heap out of memory" in ln:
                    settings.set("pyls_heap", {**settings.get("pyls_heap", {}), self.alias: min(_level(self.alias) + 1, len(HEAP) - 1)})
        except Exception:                                        # noqa: BLE001
            pass

    def _read(self):
        try:
            while True:
                n = 0
                while True:
                    ln = self.f.readline()
                    if not ln:
                        raise EOFError
                    if ln in (b"\r\n", b"\n"):
                        break
                    if ln.lower().startswith(b"content-length:"):
                        n = int(ln.split(b":")[1])
                m = json.loads(self.f.read(n).decode("utf-8"))
                if "method" not in m:
                    w = self.wait.pop(m.get("id"), None)
                    if w:
                        w[1] = m
                        w[0].set()
                elif "id" in m:
                    r = [self._config(x.get("section"), x.get("scopeUri")) for x in m["params"]["items"]] if m["method"] == "workspace/configuration" else None
                    self.send({"id": m["id"], "result": r})
                elif m["method"] == "textDocument/publishDiagnostics" and emit:
                    p = m["params"]
                    self._missing(p["diagnostics"])
                    emit("py:diag", {"alias": self.alias, "sid": self.sid, "path": path_of(p["uri"]), "items": diags(p["diagnostics"])})
        except Exception as e:                                   # noqa: BLE001
            if not self.dead:
                log.info("%s 的代码分析退出了：%s", self.alias, str(e) or type(e).__name__)
        finally:
            self.close()

    def close(self):
        if self.dead:
            return
        self.dead = True
        for w in list(self.wait.values()):
            w[0].set()
        try:
            self.ch.close()
        except Exception:                                        # noqa: BLE001
            pass
        with _LOCK:
            if _S.get(self.alias) is self:
                _S.pop(self.alias)
        if emit:
            emit("py:down", {"alias": self.alias, "sid": self.sid})

    def _libs(self, py):
        from majing.core.sshconn import _run
        return json.loads(_run(self.client, "sh -c " + shlex.quote("%s -c %s" % (shlex.quote(py), shlex.quote(_LIBS))), 15)[1].strip().splitlines()[-1])

    def _look(self, dirs):
        """(装好了的包和它们的时间, 目录里现有的东西)"""
        from majing.core.sshconn import _run
        a = " ".join(shlex.quote(d) + "/" + pat for d in dirs for pat in ("*.dist-info/INSTALLER", "*.egg-info", "*.egg-link", "*.pth"))
        all_ = " ".join(shlex.quote(d) + "/*" for d in dirs)
        cmd = "if [ \"$(uname)\" = Darwin ]; then stat -f '%%N %%m' %s; else stat -c '%%n %%Y' %s; fi 2>/dev/null; echo //; printf '%%s\\n' %s" % (a, a, all_)
        done, _, names = _run(self.client, "sh -c " + shlex.quote(cmd), 10)[1].partition("//\n")
        return done, frozenset(n for n in names.splitlines() if not n.rsplit("/", 1)[-1].startswith("~") and not n.endswith("__pycache__"))

    def _stamp(self):
        """装包目录现在的样子，见 _changed。"""
        pys = tuple(sorted({p for p in self.roots.values() if p}))
        if pys != self.libs[0]:
            dirs = []
            for p in pys:
                try:
                    dirs += self._libs(p)
                except Exception as e:                           # noqa: BLE001
                    log.info("%s 问不到装包目录：%s", self.alias, e)
            self.libs = (pys, dirs)
        return self._look(self.libs[1]) if self.libs[1] else ((), frozenset())

    @staticmethod
    def _changed(old, new):
        """要不要重新分析。新东西只认写完了 INSTALLER 的：pip 解压、编译完才写它，装到一半文件夹已经在了，那时不算装好。
        少了东西一律算：卸掉半截的包（它没有 INSTALLER）也得重新看。"""
        return new[0] != old[0] or bool(old[1] - new[1])

    def watch(self):
        """分析器自己察觉不到装了新包：盯着装包目录，变了就让它重新扫一遍。闲置太久就退出。"""
        seen = None
        while not self.dead:
            try:
                if self.docs or seen is None:
                    now = self._stamp()
                    if seen is not None and self._changed(seen, now):
                        log.info("%s 装的包变了，代码分析重新扫一遍", self.alias)
                        self.send({"method": "workspace/didChangeConfiguration", "params": {"settings": None}})
                    seen = now
            except Exception as e:                               # noqa: BLE001
                log.debug("%s 看装包目录没成：%s", self.alias, e)
            time.sleep(self.POLL)
            if time.time() - self.last > (IDLE if self.docs else 60):
                log.info("%s 的代码分析闲置太久，先退出", self.alias)
                self.close()


class _Proc:
    """本机直接起的进程，长得像 Session 用到的那部分 SSH 通道。"""

    def __init__(self, argv, env):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                  cwd=os.path.expanduser("~"), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def sendall(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def makefile_stderr(self, _mode):
        return self.p.stderr

    def close(self):
        try:
            self.p.kill()
        except OSError:
            pass


class LocalSession(Session):
    pid_for_server = os.getpid()

    POLL = 3

    def _libs(self, py):
        r = subprocess.run([py, "-c", _LIBS], capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])

    def _look(self, dirs):
        out, have = [], set()
        for d in dirs:
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for n in names:
                if n.startswith("~") or n == "__pycache__":      # pip 腾挪用的临时目录不算
                    continue
                have.add(os.path.join(d, n))
                if n.endswith(".dist-info"):
                    p = os.path.join(d, n, "INSTALLER")
                elif n.endswith((".egg-info", ".egg-link", ".pth")):
                    p = os.path.join(d, n)
                else:
                    continue
                try:
                    out.append((p, os.stat(p).st_mtime_ns))
                except OSError:
                    pass
        return tuple(out), frozenset(have)

    def _spawn(self):
        d = local_dir()
        node = os.path.join(d, "node.exe" if sys.platform == "win32" else "node")
        ls = os.path.join(d, "basedpyright", "langserver.index.js")
        if not (os.path.isfile(node) and os.path.isfile(ls)):
            raise FileNotFoundError
        self.ch = _Proc([node, "--expose-gc", "--max-semi-space-size=4", "--max-old-space-size=%d" % HEAP[_level(self.alias)], "-e", _GC, "--", "--stdio"],
                        {**os.environ, "LS": ls})
        self.f = self.ch.p.stdout

    def _seek(self, names):
        want, found = set(names), {}
        for root in list(self.roots):
            top, t0 = _fs(root), time.time()
            for d, dirs, files in os.walk(top):
                if d[len(top):].count(os.sep) >= 4 or time.time() - t0 > 8:
                    dirs.clear()
                dirs[:] = [x for x in dirs if not x.startswith(".") and x not in ("node_modules", "site-packages", "wandb", "__pycache__")]
                for x in dirs + files:
                    n = x[:-3] if x.endswith(".py") else x
                    if n in want and (n not in found or d.count(os.sep) < found[n].count(os.sep)):
                        found[n] = d
        new = [p for p in dict.fromkeys(found.values()) if p not in self.extra]
        if new:
            self.extra += new
            log.info("%s 的代码分析补上搜索目录：%s", self.alias, new)
            try:
                self.send({"method": "workspace/didChangeConfiguration", "params": {"settings": None}})
            except OSError:
                pass


_TYPES = ["namespace", "type", "class", "enum", "typeParameter", "parameter", "variable", "property", "enumMember", "function", "method", "keyword", "decorator", "selfParameter", "clsParameter"]
_MODS = ["declaration", "definition", "readonly", "static", "async", "defaultLibrary", "builtin", "classMember", "parameter"]
_RO = 1 << _MODS.index("readonly")


# 语义着色：分析器的十几种分类换算成界面的四种（类和模块、函数、变量、常量）。关键字、装饰器不要，界面自己的分词更准；4 = 只读属性，界面再看名字定
SEM = {**dict.fromkeys(("namespace", "type", "class", "enum", "typeParameter"), 0), "function": 1, "method": 1,
       **dict.fromkeys(("parameter", "variable", "property", "selfParameter", "clsParameter"), 2), "enumMember": 3}


def sem(data):
    """LSP 的五元组是相对上一个的位置，去掉几个（关键字）之后要把位置补回来。"""
    out, line, col, pl, pc = [], 0, 0, 0, 0
    for i in range(0, len(data) - 4, 5):
        dl, dc, n, t, m = data[i:i + 5]
        line, col = line + dl, dc if dl else col + dc
        k = SEM.get(_TYPES[t]) if t < len(_TYPES) else None
        if k is None:
            continue
        if k == 2 and m & _RO:
            k = 4 if _TYPES[t] == "property" else 3
        out += [line - pl, col - pc if line == pl else col, n, k, 0]
        pl, pc = line, col
    return out


def diags(rows):
    """只留错误和警告，外加“没用到”“已弃用”（只把字变淡、划掉，不画波浪线，和 VSCode 一样）；重载对不上那种多半是类型标注太严，不算真错。"""
    out = []
    for d in rows:
        msg = str(d.get("message") or "").replace("\xa0", " ")
        if d.get("severity", 1) > 2 and d.get("tags"):
            out.append({"r": _rng(d["range"]), "s": 4, "m": msg, "t": d["tags"], "c": ""})
            continue
        if d.get("severity", 1) > 2 or (d.get("code") == "reportCallIssue" and ("重载" in msg or "overload" in msg.lower())):
            continue
        out.append({"r": _rng(d["range"]), "s": d.get("severity", 1), "m": msg, "c": d.get("code") or ""})
    return out


def _rng(r):
    return [r["start"]["line"], r["start"]["character"], r["end"]["line"], r["end"]["character"]]


def _locs(r):
    r = r if isinstance(r, list) else [r] if r else []
    return [{"path": path_of(x["uri"]), "r": _rng(x["range"])} for x in r if str(x.get("uri", "")).startswith("file://")]


def open_(alias, path, folder=""):
    """确保这台主机的分析在跑，并认得这个文件所在的项目。返回 {ok, sid}。"""
    if time.time() < _NONE.get(alias, 0):
        return {"ok": False}
    with _LOCK:
        gate = _OPENING.setdefault(alias, threading.Lock())
    with gate:
        try:
            from majing.core.sshconn import _run, detect_os
            local = localhost.is_local(alias)
            c = None if local else exec_client(alias)
            s = _S.get(alias)
            if s and (s.dead or s.client is not c):
                s.close()
                s = None
            if not s and not local and detect_os(c) not in ("Linux", "Darwin"):
                _NONE[alias] = time.time() + 3600
                return {"ok": False}
            new = s is None
            t0 = time.time()
            if new:
                s = (LocalSession if local else Session)(alias, c)
            if local:
                root, venv = local_root(path, folder)
            else:
                _, out, _ = _run(c, "sh -c %s sh %s %s" % (shlex.quote(_FIND), shlex.quote(path), shlex.quote(folder or "")), 15)
                root, venv = next((ln.split("\t")[1:3] for ln in out.splitlines() if ln.startswith("MJROOT\t")), (path.rsplit("/", 1)[0] or "/", ""))
            if new:
                s.begin(root, _pick_python(alias, venv))
                with _LOCK:
                    _S[alias] = s
                threading.Thread(target=s.watch, daemon=True).start()
                log.info("%s 的代码分析已就绪（%.1f 秒），项目 %s，解释器 %s", alias, time.time() - t0, root, s.roots[root] or "默认")
            else:
                s.add_root(root, venv)
            s.last = time.time()
            return {"ok": True, "sid": s.sid}
        except FileNotFoundError:
            _NONE[alias] = time.time() + 600
            if missing:
                missing(alias)
            return {"ok": False}
        except Exception as e:                                   # noqa: BLE001
            log.info("%s 的代码分析没起来：%s", alias, str(e) or type(e).__name__)
            _NONE[alias] = time.time() + 60
            return {"ok": False}


def _of(alias, sid):
    s = _S.get(alias)
    return s if s and s.sid == sid and not s.dead else None


def sync(alias, sid, msgs):
    """按顺序转发打开 / 改动 / 关闭文件。"""
    s = _of(alias, sid)
    if not s:
        return {"ok": False}
    s.last = time.time()
    try:
        for m in msgs or []:
            if m.get("method") in SYNC:
                d = m["params"]["textDocument"]
                p = d.pop("path")
                (s.docs.discard if m["method"].endswith("didClose") else s.docs.add)(p)
                d["uri"] = uri(p)
                s.send({"method": m["method"], "params": m["params"]})
        return {"ok": True}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e)}


def ask(alias, sid, method, params):
    s = _of(alias, sid)
    if not s or method not in ASK:
        return {"ok": False}
    s.last = time.time()
    try:
        if method == "completionItem/resolve":
            it = s.items[int(params["i"])]
            if it["label"] != params.get("l"):                   # 列表已经换成新的一批了
                return {"ok": False}
            r = s.call(method, it, 4) or {}
            doc = r.get("documentation")
            return {"ok": True, "r": {"detail": r.get("detail") or "", "doc": (doc.get("value") if isinstance(doc, dict) else doc) or "", "edits": _edits(r)}}
        p = {**params, "textDocument": {"uri": uri(params["path"])}}
        p.pop("path")
        r = s.call(method, p, 15 if method.endswith("references") else 6)
        if method == "textDocument/completion":
            its = (r.get("items") if isinstance(r, dict) else r) or []
            s.items = its
            return {"ok": True, "more": bool(isinstance(r, dict) and r.get("isIncomplete")), "r": [slim(x) for x in its]}
        if method == "textDocument/semanticTokens/full":
            return {"ok": True, "r": sem((r or {}).get("data") or [])}
        if method == "textDocument/hover":
            c = (r or {}).get("contents") or ""
            return {"ok": True, "r": (c.get("value") if isinstance(c, dict) else c) or ""}
        return {"ok": True, "r": _locs(r)}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) or type(e).__name__}


def _edits(x):
    return [{"r": _rng(e["range"]), "t": e["newText"]} for e in x.get("additionalTextEdits") or []]


def slim(x):
    """补全一次可能上千项，只留界面用得到的。"""
    o = {"l": x["label"], "k": x.get("kind") or 6, "s": x.get("sortText") or x["label"]}
    te, ld = x.get("textEdit"), x.get("labelDetails") or {}
    ins = (te or {}).get("newText") or x.get("insertText")
    if ins and ins != x["label"]:
        o["t"] = ins
    if ld.get("description"):
        o["d"] = ld["description"]
    if x.get("additionalTextEdits"):
        o["e"] = _edits(x)
    return o


def ready(alias):
    """组件刚装好：马上能用，让界面把开着的文件接上。"""
    _NONE.pop(alias, None)
    if emit:
        emit("py:ready", {"alias": alias})


def stop(alias):
    """换了 Python 环境：停掉，下次用到时按新环境重新起。"""
    _NONE.pop(alias, None)
    s = _S.get(alias)
    if s:
        s.close()
