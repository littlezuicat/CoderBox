# -*- coding: utf-8 -*-
"""内网远控的加密连接，被控端这一头。RustDesk 按 IP 直连不加密，所以在外面套一层 TLS，内网里只走这一条。

主控每开一次远控生成一张临时证书，把 sec = 口令（32 位）+ 证书指纹（SHA-256，64 位）经 SSH 告诉这边。
不管谁先拨号，TLS 里主控都是服务端：这边先核对指纹，对上了才在加密的连接里报口令，两边就都认准了对方。

这个文件会原样发到 Linux 主机上，用那边的 python3 直接跑：只能用标准库，Python 3.6 也要能跑，不能引用工具箱的别的模块。"""
import hashlib
import os
import socket
import sys
import threading
import time

ssl = __import__("ssl")                   # exe 里本来就有；写成 import 语句会让运行时编号变，所有人得重下整包
TOKEN = 32
SEC = TOKEN + 64
SHAKE = 4.0                               # 握手最多等几秒


class Tls(object):
    """套在 socket 外面的 TLS，用起来和 socket 一样。ssl.SSLSocket 不能一个线程收、另一个线程同时发，所以加解密自己加锁，收发不占锁。"""

    def __init__(self, sock, ctx, server):
        self.sock = sock
        self._in, self._out = ssl.MemoryBIO(), ssl.MemoryBIO()
        self._o = ctx.wrap_bio(self._in, self._out, server_side=server)
        self._st, self._wr = threading.Lock(), threading.Lock()

    def _flush(self):
        with self._st:
            d = self._out.read()
        if d:
            self.sock.sendall(d)

    def _feed(self):
        d = self.sock.recv(65536)
        if d:
            with self._st:
                self._in.write(d)
        return bool(d)

    def handshake(self, timeout=SHAKE):
        end = time.time() + timeout
        while True:
            try:
                self._o.do_handshake()
                self._flush()
                return
            except ssl.SSLWantReadError:
                self._flush()
            left = end - time.time()
            if left <= 0:
                raise socket.timeout("加密握手超时")
            self.sock.settimeout(left)
            if not self._feed():
                raise OSError("加密握手时对方断开了")

    def pin(self):
        return hashlib.sha256(self._o.getpeercert(True) or b"").hexdigest()

    def recv(self, n):
        while True:
            try:
                with self._st:
                    return self._o.read(n)
            except ssl.SSLWantReadError:
                pass
            except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                return b""
            if not self._feed():
                return b""

    def sendall(self, data):
        with self._wr:                                       # 加密和发出去的先后要一致
            with self._st:
                self._o.write(data)
                d = self._out.read()
            self.sock.sendall(d)

    def settimeout(self, t):
        self.sock.settimeout(t)

    def shutdown(self, how):
        self.sock.shutdown(how)

    def close(self):
        self.sock.close()


def tune(s):
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
        try:
            s.setsockopt(socket.SOL_SOCKET, opt, 524288)
        except OSError:
            pass


def tls12(ctx):
    """至少 TLS 1.2。3.6 没有 minimum_version，3.10 起用老写法又会报警告。"""
    if hasattr(ctx, "minimum_version"):
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    else:
        ctx.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1


def prove(sock, secs):
    """在接通的 socket 上握手、核对主控的证书、报口令。对不上抛 OSError。"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False                               # 不看域名和签发机构，只认指纹
    ctx.verify_mode = ssl.CERT_NONE
    tls12(ctx)
    t = Tls(sock, ctx, False)
    t.handshake()
    pin = t.pin()
    for sec in list(secs):
        if sec[TOKEN:] == pin:
            t.sendall(sec[:TOKEN].encode("ascii"))
            return t
    raise OSError("主控的证书对不上")


def dial(ip, port, sec, timeout):
    """拨给主控，不成返回 None。旧版主控只给了口令、没给指纹，那条还是明文。"""
    s = None
    try:
        s = socket.create_connection((ip, port), timeout)
        tune(s)
        if len(sec) == TOKEN:
            s.sendall(sec.encode("ascii"))
            return s
        return prove(s, [sec])
    except (OSError, ValueError):
        if s is not None:
            s.close()
        return None


def first(ips, port, sec):
    """几个地址一起拨，谁先通过核对用谁。返回 (连接, 地址)。"""
    lock, ev, got, left = threading.Lock(), threading.Event(), [], [len(ips)]

    def one(ip):
        s = dial(ip, port, sec, 1.0)
        with lock:
            left[0] -= 1
            if s is not None and not got:
                got.append((s, ip))
                s = None
            if got or left[0] <= 0:
                ev.set()
        if s is not None:
            s.close()
    for ip in ips:
        threading.Thread(target=one, args=(ip,), daemon=True).start()
    ev.wait(1.0 + SHAKE + 1)
    with lock:
        if not got:
            got.append((None, ""))                          # 之后才通的不要了
        return got[0]


def splice(a, b):
    """两头对接，任何一头断开或到点没动静就一起收尾。"""
    def go(x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                y.sendall(d)
        except (OSError, ValueError):
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def run():
        t = threading.Thread(target=go, args=(a, b))
        t.daemon = True
        t.start()
        go(b, a)
        t.join()
        a.close()
        b.close()
    t = threading.Thread(target=run)
    t.daemon = True
    t.start()
    return t


def serve(conn, dp, idle):
    """等主控说开始（0x01），接到本机的桌面端口。返回对接线程，没接成返回 None。"""
    try:
        conn.settimeout(95.0)
        if conn.recv(1) != b"\x01":
            raise OSError("主控没用这条")
        conn.settimeout(idle)                                # 主控一直有心跳，这么久没动静就是没了
        for i in range(16):
            try:
                s = socket.create_connection(("127.0.0.1", dp), 3.0)
                break
            except ConnectionRefusedError:                   # Linux 上的 RustDesk 每次远控结束会重启，端口还没开
                if i == 15:
                    raise
                time.sleep(0.25)
        s.settimeout(None)
        tune(s)
        return splice(conn, s)
    except (OSError, ValueError):
        conn.close()
        return None


def back(ips, port, sec, dp, idle, on=None):
    """连回主控；每用掉一条就补一条备用的（传文件、重连要用）。"""
    cur, hit = first(ips, port, sec)
    if cur is not None and on:
        on(hit)
    while cur is not None:
        t = serve(cur, dp, idle)
        if t is None:
            return
        LIVE.append(t)
        cur = dial(hit, port, sec, 1.5)


LIVE = []                                 # 正接着的


def accept(ls, secs, dp, idle):
    """主控连不回来时由它（或者借道的主机）拨过来。外人通不过证书核对，碰不到桌面端口。"""
    gate = threading.BoundedSemaphore(32)

    def one(s):
        try:
            tune(s)
            t = serve(prove(s, secs), dp, idle)
            if t is not None:
                LIVE.append(t)
        except (OSError, ValueError):
            s.close()
        finally:
            gate.release()
    while True:
        try:
            s, _ = ls.accept()
        except OSError:
            return
        if not gate.acquire(False):
            s.close()
            continue
        t = threading.Thread(target=one, args=(s,))
        t.daemon = True
        t.start()


def main():
    """Linux 上：参数是 地址,… 主控端口 桌面端口 没动静几秒断开 自己开的端口 标记；sec 从环境变量来（命令行参数同一台机器上的别人看得到）。"""
    ips, port, dp, idle, lport, tag = sys.argv[1].split(","), int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]), int(sys.argv[5]), sys.argv[6]
    sec = os.environ.pop("MJ_SEC", "")
    for p in (os.listdir("/proc") if os.path.isdir("/proc") else []):       # 同一个主控上次留下的
        try:
            if p.isdigit() and int(p) != os.getpid() and open("/proc/%s/cmdline" % p, "rb").read().rstrip(b"\0").split(b"\0")[-1] == tag.encode():
                os.kill(int(p), 9)
        except Exception:
            pass
    if len(sec) != SEC:
        return
    if lport:
        try:
            ls = socket.socket()
            ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            ls.bind(("0.0.0.0", lport))
            ls.listen(8)
            t = threading.Thread(target=accept, args=(ls, [sec], dp, idle))
            t.daemon = True
            t.start()
        except OSError:
            pass
    t = threading.Thread(target=back, args=(ips, port, sec, dp, idle))
    t.daemon = True
    t.start()
    quiet = time.time()
    while time.time() - quiet < 100:                         # 没人用了就退
        time.sleep(1)
        LIVE[:] = [x for x in LIVE if x.is_alive()]
        if LIVE:
            quiet = time.time()


if __name__ == "__main__":
    main()
