# -*- coding: utf-8 -*-
"""内网里的两件小事：认出“这条主机就是本机自己”；让内网里另一台主机连回本机，把远程桌面借道接过来。"""
import json
import logging
import secrets
import shlex
import socket
import time

import majing
from majing.core import linkwatch

log = logging.getLogger("majing.rdesk")
REV_MAGIC = b"MJREV1 "
RETRY = 600                               # 没成功的多久再试一次
_SELF_CACHE = {"t": 0.0, "v": None}


def _self_sig():
    """本机的 (IP 集合, sshd 端口, 登录用户名)，30 秒缓存。"""
    now = time.time()
    if _SELF_CACHE["v"] is not None and now - _SELF_CACHE["t"] < 30:
        return _SELF_CACHE["v"]
    from majing.core import sshserver
    ips = {"127.0.0.1", "localhost", "::1"}
    try:
        ips |= {ip.lower() for ip in sshserver.local_ips()}
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from majing.core import syssshd
        port, user = syssshd.sshd_port(), (syssshd.login_user() or "").lower()
    except Exception:                                        # noqa: BLE001
        port, user = 22, ""
    _SELF_CACHE.update(t=now, v=(ips, port, user))
    return _SELF_CACHE["v"]


def is_self_host(h):
    """这条主机就是本机自己：地址是本机 IP、端口是本机 sshd 端口、用户名是本机登录账号，三样都对上才算
    。只在列表里隐藏，不删。"""
    ips, port, user = _self_sig()
    if not user:
        return False
    for a in [{"host": h.get("host"), "port": h.get("port"), "user": h.get("user")}] + list(h.get("addrs") or []):
        host = str(a.get("host") or "").lower()
        u = str(a.get("user") or h.get("user") or "").lower()
        try:
            pt = int(a.get("port") or 22)
        except (TypeError, ValueError):
            continue
        if host in ips and pt == port and u == user:
            return True
    return False


def my_lan_ips():
    from majing.core import sshserver
    # docker/WSL 默认网段（172.17/18）别人连不上，去掉；最多报 3 个：对端会逐个以 2 秒超时试内网，太多会拖慢回退到中转
    return [ip for ip in sshserver.local_ips()
            if not ip.startswith(("127.", "169.254.", "198.18.", "198.19.", "172.17.", "172.18."))][:3]


def wait_back(ls, rtok, timeout):
    """在 ls 上等对方连回来，先报对口令的才算。返回 (socket, 对方 IP)；等不到抛 ConnectionError。"""
    end = time.time() + timeout
    want = REV_MAGIC + rtok.encode() + b"\n"
    while True:
        left = end - time.time()
        if left <= 0:
            raise ConnectionError("对方没能反向连回本机（不在同一内网）。")
        ls.settimeout(left)
        try:
            cl, addr = ls.accept()
        except socket.timeout:
            raise ConnectionError("对方没能反向连回本机（不在同一内网）。")
        try:
            cl.settimeout(3.0)
            buf = b""
            while len(buf) < len(want) and not buf.endswith(b"\n"):
                chunk = cl.recv(len(want) - len(buf))
                if not chunk:
                    break
                buf += chunk
            if secrets.compare_digest(buf, want):
                cl.settimeout(None)
                cl.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return cl, addr[0]
        except OSError:
            pass
        try:
            cl.close()
        except OSError:
            pass


def helpers(alias, orig_jump):
    """可能在对方内网里的主机：原来的跳板、别的主机在用的跳板、填了内网地址的主机。共享设备不算（它自己就走中转）。"""
    from majing.core import sshconf, sshhosts
    hosts = {h["alias"]: h for h in sshhosts.list_hosts()}
    st = sshconf.load_status()
    names = [orig_jump] + [h.get("jump") for h in hosts.values()] + [a for a, h in hosts.items() if any(sshconf.is_internal(x["host"]) for x in h["addrs"])]
    out = []
    for n in names:
        h = hosts.get(n or "")
        if not h or n in out or n == alias or sshhosts.is_share_relay(h.get("host"), h.get("port")) or h.get("temp_share") or (alias and h.get("jump") == alias) or (st.get(n) or {}).get("ok") is False:
            continue
        out.append(n)
    return out[:6]


# 在借道的主机上跑的一小段：连到对方、连回本机，两头对接。不落文件，任何一头断开就退出（本机突然断网靠 keepalive 发现）
_BRIDGE = """
import json,socket,sys,threading
ips,port,hello,to,idle=json.loads(sys.argv[1])
b=socket.create_connection(tuple(to),4)
a=None
for ip in ips:
    try:
        a=socket.create_connection((ip,port),2);break
    except OSError:pass
if a is None:sys.exit(3)
for s in (a,b):
    s.settimeout(None);s.setsockopt(6,socket.TCP_NODELAY,1);s.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,1)
    for k,v in (("TCP_KEEPIDLE",60),("TCP_KEEPINTVL",20),("TCP_KEEPCNT",3)):
        if hasattr(socket,k):s.setsockopt(6,getattr(socket,k),v)
a.sendall(hello.encode())
a.settimeout(idle or None)
def go(x,y):
    try:
        while 1:
            d=x.recv(65536)
            if not d:break
            y.sendall(d)
    except OSError:pass
    for s in (a,b):
        try:s.shutdown(2)
        except OSError:pass
t=threading.Thread(target=go,args=(a,b));t.start();go(b,a);t.join()
"""
_NO_BACK = {}                             # (借道的主机, 本机内网地址) -> 什么时候再试：连不回来的别每次都等


def dial_back(client, via, host, port, idle=0):
    """让借道的主机 via 从内网连回本机，并接到 host:port。返回接好的 socket，不成返回 None。
    直接用它当跳板的话，本机到它那一段常常要绕公网入口（worker：102 ms，连回来只要 4 ms）。
    idle：本机这么多秒没发过东西就断开（远程桌面一直有心跳）。"""
    if majing.IN_CLI:                                        # 等人连回来要开对外端口，Windows 会弹防火墙提示；命令行直接用普通跳板
        return None
    ips = my_lan_ips()
    k = (via, tuple(ips))
    if not ips or time.time() < _NO_BACK.get(k, 0):
        return None
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        ls.bind(("0.0.0.0", 0))
        ls.listen(4)
        tok = secrets.token_urlsafe(24)
        arg = json.dumps([ips, ls.getsockname()[1], REV_MAGIC.decode("latin-1") + tok + "\n", [host, port], idle])
        client.exec_command("exec python3 -c %s %s </dev/null >/dev/null 2>&1" % (shlex.quote(_BRIDGE), shlex.quote(arg)), timeout=5)
        s, ip = wait_back(ls, tok, 5)
        log.info("经 %s（%s）在内网里转到 %s:%s", via, ip, host, port)
        return s
    except Exception as e:                                   # noqa: BLE001
        log.info("%s 没能从内网连回本机，改用普通跳板：%s", via, e)
        return None
    finally:
        ls.close()
