# -*- coding: utf-8 -*-
"""内网直连：两头对接、反向桥、加密入口。"""
import datetime
import hashlib
import hmac
import ipaddress
import logging
import os
import queue
import secrets
import socket
import sys
import tempfile
import threading
import time

from . import rdesk_base, rdesk_net, revpeer


log = logging.getLogger("majing.rdesk")
_REV_BRIDGES = []
_REV_SLOT = 2


def _set_tcp_fast(sock):
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, 524288)
        except OSError:
            pass


def _rd_close_frame(why):
    """RustDesk 的“关闭连接”消息（Message.misc.close_reason）。客户端到桥这一段（只在本机里）不加密，桥可以自己发一条。why 是英文原文，客户端会翻译。"""
    s = why.encode("ascii")
    misc = b"\x4a" + bytes([len(s)]) + s
    msg = b"\x9a\x01" + bytes([len(misc)]) + misc
    return bytes([len(msg) << 2]) + msg


RD_BYE = _rd_close_frame("")                                 # 关标签时客户端最后说的一句
RD_KICK = _rd_close_frame("Closed manually by the peer")     # 收到带 manually 的，客户端停在提示上，不再自动重连


def _splice_pair(a, b, on_done=None, on_hangup=None, on_leave=None):
    """双向零拷贝感 TCP 转发（64KB 块 + TCP_NODELAY），任一端关闭（或 a 设了超时、到点没动静）就两头一起收尾。
    a 是原版客户端时也要正常关：给它 RST 的话它弹一个要人选的框（10054，再试 / 中继连接），不会自己重连。
    on_hangup：b 先干净地挂断时叫一声（对方点了断开；断网是超时或报错，不算）。
    on_leave：a 说完再见才挂断时叫一声（用户关了标签，或者点了重连）。"""
    ended = []

    def _pipe(src, dst):
        tail = b""
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    if src is b and not ended and on_hangup:
                        on_hangup()
                    if src is a and on_leave and tail == RD_BYE:
                        on_leave()
                    break
                if src is a and on_leave:
                    tail = (tail + data[-len(RD_BYE):])[-len(RD_BYE):]
                dst.sendall(data)
        except OSError:
            pass
        finally:
            ended.append(src)
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    t1 = threading.Thread(target=_pipe, args=(a, b), daemon=True)
    t2 = threading.Thread(target=_pipe, args=(b, a), daemon=True)
    t1.start()
    t2.start()

    def _wait():
        t1.join()
        t2.join()
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass
        if on_done:
            on_done()

    threading.Thread(target=_wait, daemon=True).start()


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return b""
        buf += chunk
    return buf


def _tls_identity():
    """给一座桥现做一张证书，返回 (TLS 设置, 指纹)。load_cert_chain 只认文件，私钥要落一下盘，读完马上删。"""
    # 这几个 exe 里都有（paramiko 要用）；写成 import 语句会让运行时编号变，所有人得重下整包
    x509, ec, hashes, ser = (__import__("cryptography." + m, fromlist=["x"]) for m in (
        "x509", "hazmat.primitives.asymmetric.ec", "hazmat.primitives.hashes", "hazmat.primitives.serialization"))
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "majing")])
    now = datetime.datetime(2020, 1, 1)                      # 两台电脑的钟常常对不上，只认指纹，有效期写死
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now).not_valid_after(now.replace(year=2049)).sign(key, hashes.SHA256()))
    ctx = revpeer.ssl.SSLContext(revpeer.ssl.PROTOCOL_TLS_SERVER)
    revpeer.tls12(ctx)
    fd, path = tempfile.mkstemp(prefix="mj")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()) + cert.public_bytes(ser.Encoding.PEM))
        ctx.load_cert_chain(path)
    finally:
        os.remove(path)
    return ctx, hashlib.sha256(cert.public_bytes(ser.Encoding.DER)).hexdigest()


class RevBridge:
    """内网直连桥，主控这一头：对方连回来，或者我们拨过去、借别的主机转过去，都在这里套上 TLS 再交给本机的客户端。
    内网里没有明文：不是 TLS、口令不对的一律挂断（对方那头见 revpeer.py）。"""

    def __init__(self):
        global _REV_SLOT
        self._tls, pin = _tls_identity()
        self.token = secrets.token_hex(16) + pin             # 经 SSH 交给对方。旧版本看长度不对就不会来连，也就不会把口令明文发出来
        self.closed = False
        self.ready_ev = threading.Event()
        self.peer_ip = ""
        self._standby = queue.Queue()
        self._ready = queue.Queue()      # 从 SSH 里接好的整条连接：拿来就能用，不用再发 0x01
        self._lock = threading.Lock()
        self._active = 0
        self._ever_used = False
        self._last_ts = time.time()
        self.viewer = None       # 用原版客户端看时是它的 ViewerSession：窗口开着桥就不收
        self.redial = None       # 让对方重新连回来；原版客户端掉线后自己重连，得有人给它接线
        self._redialing = False
        self._locs = set()       # 正接着的客户端连接

        self.lan_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.lan_sock.bind(("0.0.0.0", 0))
        self.lan_sock.listen(8)
        self.lan_sock.settimeout(1.0)
        self.lan_port = self.lan_sock.getsockname()[1]

        # 优先绑定 127.0.10.<slot>:21118（Windows 上 target 无冒号最稳）；macOS lo0 默认只有 127.0.0.1，直接绑 127.0.0.1:<随机端口>
        self.loc_sock = None
        self.target = ""
        if sys.platform != "darwin":
            with rdesk_base._LOCK:
                start_slot = _REV_SLOT
                _REV_SLOT = 2 if _REV_SLOT >= 200 else (_REV_SLOT + 1)
            for off in range(12):
                slot = 2 + ((start_slot - 2 + off) % 199)
                ip = "127.0.10.%d" % slot
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    s.bind((ip, rdesk_base.DIRECT_PORT))
                    s.listen(8)
                    s.settimeout(1.0)
                    self.loc_sock = s
                    self.target = ip
                    break
                except OSError:
                    s.close()
        if self.loc_sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            s.listen(8)
            s.settimeout(1.0)
            self.loc_sock = s
            self.target = "127.0.0.1:%d" % s.getsockname()[1]

        threading.Thread(target=self._accept_lan, daemon=True).start()
        threading.Thread(target=self._accept_loc, daemon=True).start()
        threading.Thread(target=self._reaper, daemon=True).start()

    def _accept_lan(self):
        while not self.closed:
            try:
                conn, addr = self.lan_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            ip = addr[0] if addr else ""
            try:
                if not ipaddress.IPv4Address(ip).is_private:
                    conn.close()
                    continue
            except ValueError:
                conn.close()
                continue
            threading.Thread(target=self._verify_rev, args=(conn, ip), daemon=True).start()

    def secure(self, conn):
        """在接通的连接上握手、核对口令，返回加密后的连接；不对就挂断，返回 None。对方核对的是证书指纹。"""
        try:
            _set_tcp_fast(conn)
            t = revpeer.Tls(conn, self._tls, True)
            t.handshake()
            conn.settimeout(3.0)
            if hmac.compare_digest(_recv_exact(t, revpeer.TOKEN), self.token[:revpeer.TOKEN].encode("ascii")):
                conn.settimeout(None)
                return t
            log.warning("内网连接口令不对，已挂断")
        except (OSError, ValueError) as e:
            log.info("内网连接没通过核对：%s", e)
        conn.close()
        return None

    def add(self, t, ip):
        """核对过的连接，等客户端来用。"""
        if self.closed:
            t.close()
            return
        self.peer_ip = self.peer_ip or ip
        self._standby.put(t)
        self.ready_ev.set()

    def _verify_rev(self, conn, ip):
        t = self.secure(conn)
        if t is not None:
            self.add(t, ip)

    def _accept_loc(self):
        while not self.closed:
            try:
                lsock, _addr = self.loc_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._pair_loc, args=(lsock,), daemon=True).start()

    def put_ready(self, sock, ip):
        """已经一直接到对方桌面端口的连接（SSH 里的转发通道，本身就是加密的）。"""
        self.peer_ip = self.peer_ip or ip
        self._ready.put(sock)
        self.ready_ev.set()

    def _pair_loc(self, lsock):
        _set_tcp_fast(lsock)
        if self.viewer is not None and self.viewer.kicked:
            try:                                             # 这台已经断开了，窗口里还有别的主机：告诉客户端别再重连
                lsock.sendall(RD_KICK)
                lsock.shutdown(socket.SHUT_WR)
                lsock.settimeout(3)
                while lsock.recv(4096):
                    pass
            except OSError:
                pass
            lsock.close()
            return
        rsock, t0 = None, time.time()
        while rsock is None and not self.closed and time.time() < t0 + (15.0 if self.redial else 5.0):
            try:
                cand, go = self._ready.get_nowait(), b""
            except queue.Empty:
                try:
                    cand, go = self._standby.get(timeout=0.3), b"\x01"
                except queue.Empty:
                    self._ask_redial()
                    continue
            try:
                # 连上后总是被控端先说话。一句没说就断的是它的 RustDesk 正在重启（Linux 上每次远控结束都会重启一遍），换一条再等等，
                # 别把空连接交给客户端：那边会当成对方断开了
                cand.settimeout(rdesk_base.FIRST_WORD)
                if go:
                    cand.sendall(go)
                first = cand.recv(65536)
                if not first:
                    raise ConnectionError("对方马上断开了")
                cand.settimeout(None)
                lsock.sendall(first)
                rsock = cand
            except OSError as e:
                log.info("内网桥 %s 换一条连接：%s", self.target, e)
                try:
                    cand.close()
                except OSError:
                    pass
        if rsock is None:
            try:
                lsock.close()
            except OSError:
                pass
            return
        with self._lock:
            self._active += 1
            self._locs.add(lsock)
            self._ever_used = True
            self._last_ts = time.time()

        t_on = time.time()

        def _hung():
            if time.time() - t_on > rdesk_base.SETTLED:                       # 刚接上就断的不是人点的：让客户端自己重连
                self._hangup()

        def _done():
            with self._lock:
                self._active = max(0, self._active - 1)
                self._locs.discard(lsock)
                self._last_ts = time.time()

        def _left():
            if self.viewer is not None:
                self.viewer.leave()

        if self.viewer is not None:
            self.viewer.link()
        if self.viewer is not None:                          # 对方每秒都有心跳；一直没动静就是网断了，原版客户端自己不会发现，画面会一直定住
            rsock.settimeout(rdesk_base.VIEWER_IDLE)
        _splice_pair(lsock, rsock, on_done=_done, on_hangup=_hung if self.viewer is not None else None, on_leave=_left)

    def _hangup(self):
        """对方点了断开：原版客户端会自己重连，不收掉的话对方的断开等于没用。"""
        if self.closed or self.viewer.poll() is not None:
            return
        log.info("对方断开了远控：%s", self.target)
        self.viewer.by_peer = True
        self.viewer.terminate()
        if not self.viewer.kicked:                           # 窗口里还有别的主机时桥先留着，等客户端来重连时回绝它
            self.close()

    def watch(self, viewer):
        """开关都跟着原版窗口里的这个标签走。"""
        self.viewer, viewer.on_kick = viewer, self._cut
        if self._active:                                     # 客户端比我们快，已经连上了
            viewer.link()

    def _cut(self):
        with self._lock:
            socks = list(self._locs)
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _ask_redial(self):
        with self._lock:
            if self._redialing or not self.redial:
                return
            self._redialing = True

        def run():
            try:
                self.ready_ev.clear()
                self.redial()
            except Exception as e:                           # noqa: BLE001
                log.info("让对方重新连回来没成：%s", e)
            finally:
                time.sleep(1.0)
                self._redialing = False
        threading.Thread(target=run, daemon=True).start()

    def _reaper(self):
        while not self.closed:
            time.sleep(5.0)
            with self._lock:
                idle = time.time() - self._last_ts
                active = self._active
                ever = self._ever_used
            if self.viewer is not None:
                if self.viewer.poll() is not None:
                    if time.time() - self.viewer.kicked < 60:
                        continue
                    self.close()
                    return
                continue
            if active == 0 and ((ever and idle > 90) or (not ever and idle > 45)):
                self.close()
                return

    def wait_ready(self, timeout=1.5):
        return self.ready_ev.wait(timeout) and not self.closed

    def close(self):
        if self.closed:
            return
        self.closed = True
        for s in (self.lan_sock, self.loc_sock):
            try:
                s.close()
            except OSError:
                pass
        for q in (self._standby, self._ready):
            while True:
                try:
                    q.get_nowait().close()
                except queue.Empty:
                    break
                except OSError:
                    pass


def start_rev_bridge():
    """启动一条反向内网直连桥并登记生命周期。"""
    b = RevBridge()
    with rdesk_base._LOCK:
        _REV_BRIDGES[:] = [x for x in _REV_BRIDGES if not x.closed]
        _REV_BRIDGES.append(b)
    return b


def stop_all_bridges():
    with rdesk_base._LOCK:
        items = list(_REV_BRIDGES)
        _REV_BRIDGES.clear()
    for b in items:
        b.close()


def _route_via_fake_tun(dst_ip, port):
    """快速检查到目标内网 IP 的路由出口是否落在 Clash/Mihomo TUN（198.18.0.0/15），防止 TUN 假 ACK 误判为内网连通。"""
    u = None
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect((dst_ip, int(port) or 1))
        src_ip = u.getsockname()[0]
        return rdesk_net._is_fake_ip(src_ip)
    except OSError:
        return False
    finally:
        if u is not None:
            try:
                u.close()
            except OSError:
                pass


def lan_dialable(ips, port):
    """能拨的内网地址：去掉假 IP，和会被本机代理的虚拟网卡接走的（那种总是“马上连上”）。"""
    out = []
    for ip in ips or []:
        ip = str(ip or "").strip()
        if rdesk_base.IPV4_RE.match(ip) and not ip.startswith("127.") and not rdesk_net._is_fake_ip(ip) and not _route_via_fake_tun(ip, port) and ip not in out:
            out.append(ip)
    return out


def near(a, b):
    """两个地址像是在同一个内网里：都在 10.x，或者前两段一样。"""
    a, b = str(a).split("."), str(b).split(".")
    return a[:1] == b[:1] and (a[0] == "10" or (a[:2] == b[:2] and a[0] in ("172", "192")))


def start_rev_connector(caller_lan_ips, rev_port, rev_token, direct_port=rdesk_base.DIRECT_PORT):
    """被控端：加密连回主控，主控要用时接到本机 127.0.0.1:21118。旧版主控（只给 32 位口令）不会加密，不连，它会改走设备 ID 那条加密的路。"""
    port, sec = int(rev_port or 0), str(rev_token or "").strip()
    if not (1 <= port <= 65535) or len(sec) != revpeer.SEC:
        return False
    ips = lan_dialable(caller_lan_ips, port)
    if not ips:
        return False
    threading.Thread(target=revpeer.back, args=(ips, port, sec, int(direct_port), rdesk_base.PEER_IDLE), daemon=True,
                     kwargs={"on": lambda ip: log.info("反向内网直连已接通主控 %s:%d", ip, port)}).start()
    return True


_ENC = {"ls": None, "secs": []}           # 加密入口：主控、借道的主机从这里拨进来


def open_enc_port(sec):
    """被控端：开一个加密入口，返回端口；开不了返回 0。只认通过 SSH 送来的证书指纹，关掉共享就一起关。"""
    if len(str(sec or "")) != revpeer.SEC:
        return 0
    with rdesk_base._LOCK:
        secs = _ENC["secs"]
        secs.append(sec)
        del secs[:-16]
        if _ENC["ls"] is None:
            ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                ls.bind(("0.0.0.0", 0))
                ls.listen(8)
            except OSError as e:
                ls.close()
                log.warning("内网远控的加密入口没开起来：%s", e)
                return 0
            _ENC["ls"] = ls
            threading.Thread(target=revpeer.accept, args=(ls, secs, rdesk_base.DIRECT_PORT, rdesk_base.PEER_IDLE), daemon=True).start()
        return _ENC["ls"].getsockname()[1]


def close_enc_port():
    with rdesk_base._LOCK:
        ls, _ENC["ls"], _ENC["secs"] = _ENC["ls"], None, []
    if ls is not None:
        try:
            ls.shutdown(socket.SHUT_RDWR)                    # Linux、macOS 上只 close 的话，正等着的 accept 不会醒
        except OSError:
            pass
        ls.close()
