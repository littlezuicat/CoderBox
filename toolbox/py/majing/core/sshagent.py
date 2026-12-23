# -*- coding: utf-8 -*-
"""服务器端的只读小助手：让看文件夹、开文件一趟来回就够。

SFTP 列一次目录要来回 4～6 趟（定位、打开、读、再读到空、关闭），跨公网每趟几十毫秒，加起来就是半秒。VS Code 的做法是在服务器上
常驻一个服务，一趟就拿到结果。这里照这个思路：SSH 连上后在同一条连接里跑一小段 Python（代码随命令带过去，不落盘、不装东西），
连接一断它自己退出。只读：只会列目录、读文件、找模块文件，写文件仍然走 SFTP。没有 python3、Windows、起不来的，一律退回 SFTP。
"""
import base64
import json
import logging
import struct
import threading
import time
import zlib

log = logging.getLogger("majing.ssh")

READ_LIMIT = 2 * 1024 * 1024                    # 超过这么大的走 SFTP（那边有进度）
_MAGIC = b"\x00MJFS1\n"

# 在服务器上跑的部分。要兼容 Python 3.5
REMOTE = r'''
import json, os, stat, struct, sys, threading, time
I, O, L, S = sys.stdin.buffer, sys.stdout.buffer, threading.Lock(), threading.Semaphore(8)
SKIP = {"node_modules", ".git", "__pycache__", ".cache", ".venv", "venv", ".npm", ".conda", "site-packages"}
def send(h, b=b""):
    d = json.dumps(h).encode()
    with L:
        O.write(struct.pack(">II", len(d), len(b)) + d + b)
        O.flush()
def ls(p):
    r = []
    for e in os.scandir(p):
        try:
            s = e.stat(follow_symlinks=False)
        except OSError:
            continue
        k = stat.S_ISLNK(s.st_mode)
        if k:
            try:
                s = os.stat(e.path)
            except OSError:
                pass
        r.append([e.name, int(stat.S_ISDIR(s.st_mode)), s.st_size, int(s.st_mtime), int(k)])
    return r
def find(roots, parts):
    for r in roots:
        b = os.path.join(r, *parts)
        for f in (b + ".py", os.path.join(b, "__init__.py"), b + ".pyi"):
            if os.path.isfile(f):
                return f
def do(q):
    i, p = q["i"], q.get("p")
    try:
        if q["op"] == "ls":
            e = ls(p)
            send({"i": i, "e": e})
            if q.get("deep"):
                t, n, m = time.time(), 0, {}
                for x in sorted((x for x in e if x[1] and x[0] not in SKIP), key=lambda x: x[0].lower())[:80]:
                    if time.time() - t > 0.6 or n > 6000:
                        break
                    d = os.path.join(p, x[0])
                    try:
                        c = ls(d)
                    except OSError:
                        continue
                    if len(c) <= 2000:
                        m[d] = c
                        n += len(c)
                if m:
                    send({"i": 0, "sub": m})
        elif q["op"] == "read":
            s = os.stat(p)
            if stat.S_ISDIR(s.st_mode):
                return send({"i": i, "err": "dir"})
            if not stat.S_ISREG(s.st_mode) or s.st_size > q["max"]:
                return send({"i": i, "err": "big"})
            with open(p, "rb") as f:
                b = f.read(q["max"] + 1)
            send({"i": i, "size": s.st_size, "mtime": int(s.st_mtime)}, b)
        elif q["op"] == "find":
            send({"i": i, "path": find(q["roots"], q["parts"])})
    except PermissionError:
        send({"i": i, "err": "perm"})
    except (FileNotFoundError, NotADirectoryError):
        send({"i": i, "err": "none"})
    except Exception as x:
        send({"i": i, "err": "other", "msg": str(x)[:200]})
def go(q):
    with S:
        do(q)
O.write(b"\0MJFS1\n")
O.flush()
for line in iter(I.readline, b""):
    threading.Thread(target=go, args=(json.loads(line.decode()),), daemon=True).start()
os._exit(0)
'''


def command():
    src = base64.b64encode(zlib.compress(REMOTE.encode("utf-8"), 9)).decode("ascii")
    return "exec python3 -u -c 'import base64,zlib;exec(zlib.decompress(base64.b64decode(\"%s\")).decode())'" % src


class Agent:
    """一条 SSH 连接上的小助手。call() 可以多线程同时用，应答按编号对上。"""

    def __init__(self, transport, on_sub=None):
        self.ready = threading.Event()
        self.dead = False
        self.on_sub = on_sub
        self._n = 0
        self._wait = {}
        self._lock = threading.Lock()
        self._wlock = threading.Lock()
        self.ch = transport.open_session(timeout=15)
        self.ch.exec_command(command())
        threading.Thread(target=self._read, daemon=True).start()

    def _exact(self, n):
        parts = []
        while n:
            b = self.ch.recv(min(n, 1 << 20))
            if not b:
                raise EOFError
            parts.append(b)
            n -= len(b)
        return b"".join(parts)

    def _read(self):
        try:
            head = b""
            self.ch.settimeout(20)
            while _MAGIC not in head:                             # 登录脚本可能先打印一堆东西，等到自己的标记才算开始
                b = self.ch.recv(4096)
                if not b or len(head) > 200_000:
                    raise EOFError("没有起来")
                head += b
            rest = head.split(_MAGIC, 1)[1]
            if rest:
                raise EOFError("多出来的内容")                     # 还没发请求，不该有应答
            self.ch.settimeout(None)
            self.ready.set()
            while True:
                a, b = struct.unpack(">II", self._exact(8))
                h = json.loads(self._exact(a).decode("utf-8"))
                body = self._exact(b) if b else b""
                if h.get("sub") is not None:
                    if self.on_sub:
                        self.on_sub(h["sub"])
                    continue
                with self._lock:
                    w = self._wait.pop(h.get("i"), None)
                if w:
                    w[1:] = [h, body]
                    w[0].set()
        except Exception as e:                                   # noqa: BLE001
            if not self.ready.is_set():
                log.info("文件小助手没起来，用 SFTP：%s", str(e) or type(e).__name__)
        finally:
            self.close()

    def close(self):
        self.dead = True
        with self._lock:
            ws, self._wait = list(self._wait.values()), {}
        for w in ws:
            w[0].set()
        try:
            self.ch.close()
        except Exception:                                        # noqa: BLE001
            pass

    def call(self, op, timeout=20, **kw):
        """返回 (应答, 内容)；断了或者太久没回应返回 None，调用方改走 SFTP。"""
        w = [threading.Event()]
        with self._lock:
            if self.dead:
                return None
            self._n += 1
            i = self._n
            self._wait[i] = w
        try:
            with self._wlock:
                self.ch.sendall(json.dumps({"i": i, "op": op, **kw}).encode("ascii") + b"\n")
        except Exception:                                        # noqa: BLE001
            self.close()
            return None
        if not w[0].wait(timeout):
            log.info("文件小助手 %d 秒没回应，改用 SFTP", timeout)
            self.close()
            return None
        return (w[1], w[2]) if len(w) > 1 else None


on_sub = None               # 回调 (alias, {目录: 条目})：列目录时顺带读好的下一层（api 里设置）
_LOCK = threading.Lock()


def start(alias, client, is_windows):
    """连接建好后在后台起小助手，不耽误当前操作。同一条连接最多起两次。is_windows：判断对方系统的函数（可能要跑一条命令）。"""
    with _LOCK:
        tries = client.__dict__.get("_tb_agent_tries", 0)
        old = client.__dict__.get("_tb_agent")
        if tries >= 2 or (old is not None and not old.dead) or client.__dict__.get("_tb_agent_busy"):
            return
        client.__dict__["_tb_agent_busy"] = True
        client.__dict__["_tb_agent_tries"] = tries + 1

    def run():
        try:
            if is_windows(client):
                client.__dict__["_tb_agent_tries"] = 9
                return
            t0 = time.time()
            a = Agent(client.get_transport(), lambda m: on_sub and on_sub(alias, {k: entries(v) for k, v in m.items()}))
            client.__dict__["_tb_agent"] = a
            if a.ready.wait(20):
                log.info("%s 的文件小助手已就绪（%.1f 秒）", alias, time.time() - t0)
            else:
                a.close()
        except Exception as e:                                   # noqa: BLE001
            log.info("%s 的文件小助手没起来：%s", alias, e)
        finally:
            client.__dict__["_tb_agent_busy"] = False
    threading.Thread(target=run, daemon=True).start()


def of(client):
    """这条连接上能用的小助手；没有、还没起好、断了都是 None。"""
    a = client.__dict__.get("_tb_agent") if client is not None else None
    if a is None or a.dead or not a.ready.is_set():
        return None
    t = client.get_transport()
    return a if t is not None and t.is_active() else None


def entries(rows):
    out = []
    for name, is_dir, size, mtime, link in rows:
        e = {"name": name, "dir": bool(is_dir), "size": size, "mtime": mtime}
        if link:
            e["link"] = True
        out.append(e)
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return out
