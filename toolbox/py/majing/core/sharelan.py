# -*- coding: utf-8 -*-
"""共享设备的局域网直连发现：不依赖公网中转与 DNS，同一路由器下通过设备 ID 直接发现并建连。

安全模型与公网中转完全一致：
- 查询包必须携带目标的 9 位设备 ID（不响应泛洪/通配扫描），只有对应设备回复自己的局域网监听端口；
- 拿到局域网地址后，主控直接建立 TCP 连接并走同一套端到端加密 SSH（sharelink.py），
  仍严格校验目标主机公钥（推导出的设备 ID 匹配 + 首次连入指纹绑定）以及一次性密码 / 弹窗允许 / 成员名单。"""
import json
import logging
import os
import secrets
import select
import socket
import struct
import threading
import time

import majing

log = logging.getLogger("majing.share")

ENABLED = os.environ.get("MAJING_LAN_SHARE", "1") != "0"
DISCOVER_PORT = int(os.environ.get("MAJING_LAN_DISCOVER_PORT") or 41765)
MCAST_GRP = "239.255.41.76"
MAGIC_REQ = b"MJLAN1Q "
MAGIC_RSP = b"MJLAN1R "
CACHE_TTL = 300.0
MISS_TTL = 45.0
LINGER = 10.0

_LOCK = threading.Lock()
_LAN_CACHE = {}                           # code -> {ip, port, ts, net}
_LATE = {}                                # code -> (nonce, [socket], 到什么时候)：刚才没等到的，回话可能还在路上
_LAN_MISS = {}                            # code -> {until, net}
_DISK_CACHE = None                        # code -> last_ip（懒加载，仅存最近见过的一个局域网 IP）


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _cache_path():
    return os.path.join(_data_dir(), "share_lan_cache.json")


def _load_disk():
    global _DISK_CACHE
    if _DISK_CACHE is not None:
        return _DISK_CACHE
    try:
        with open(_cache_path(), encoding="utf-8") as f:
            d = json.load(f)
        _DISK_CACHE = {str(k): str(v) for k, v in d.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        _DISK_CACHE = {}
    return _DISK_CACHE


def _save_disk(d):
    try:
        p = _cache_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


def _my_ips():
    try:
        from majing.core import sshserver
        return [ip for ip in sshserver.local_ips()
                if not ip.startswith(("127.", "169.254.", "0.", "198.18.", "198.19."))]
    except Exception:                                        # noqa: BLE001
        return []


def _net_sig():
    return tuple(_my_ips())


def _is_ipv4(ip):
    try:
        socket.inet_aton(str(ip))
        return True
    except OSError:
        return False


def _subnet_bcast(ip):
    parts = ip.split(".")
    if len(parts) == 4:
        return "%s.%s.%s.255" % (parts[0], parts[1], parts[2])
    return ""


def _tune_tcp(s):
    try:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for k, v in (("TCP_KEEPIDLE", 30), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, k):
                s.setsockopt(socket.IPPROTO_TCP, getattr(socket, k), v)
    except OSError:
        pass


def _note_addr(code, ip, port):
    """给外面的 ssh 用的转接程序（sshlink/）看：上次连通的地址，一行一台。"""
    p = os.path.join(_data_dir(), "share_lan_addr.txt")
    try:
        with open(p, encoding="ascii", errors="replace") as f:
            rows = f.read().splitlines()
    except OSError:
        rows = []
    row = "%s %s %d" % (code, ip, port)
    if row in rows:
        return
    rows = [r for r in rows if not r.startswith(code + " ")][-63:] + [row]
    try:
        with open(p + ".tmp", "w", encoding="ascii") as f:
            f.write("\n".join(rows) + "\n")
        os.replace(p + ".tmp", p)
    except (OSError, ValueError):
        pass


def remember(code, ip, port):
    """记住设备在当前局域网上的最新地址（同时把 IP 落盘，方便禁广播的路由器走单播探测）。"""
    if not code or not _is_ipv4(ip) or not (1 <= int(port or 0) <= 65535):
        return
    net = _net_sig()
    with _LOCK:
        _LAN_CACHE[code] = {"ip": ip, "port": int(port), "ts": time.time(), "net": net}
        _LAN_MISS.pop(code, None)
        if not ip.startswith("127."):
            disk = _load_disk()
            _note_addr(code, ip, int(port))
            if disk.get(code) != ip:
                disk[code] = ip
                while len(disk) > 64:
                    disk.pop(next(iter(disk)))
                _save_disk(disk)


def cached(code):
    """返回当前网络里还没过期的局域网缓存 (ip, port)，没有则 None。"""
    if not code:
        return None
    net = _net_sig()
    with _LOCK:
        ent = _LAN_CACHE.get(code)
        if ent and (time.time() - ent["ts"]) < CACHE_TTL and ent["net"] == net:
            return ent["ip"], ent["port"]
    return None


def forget(code):
    with _LOCK:
        _LAN_CACHE.pop(code, None)


def mark_miss(code, ttl=MISS_TTL):
    if not code:
        return
    with _LOCK:
        _LAN_MISS[code] = {"until": time.time() + ttl, "net": _net_sig()}


def is_recent_miss(code):
    if not code:
        return False
    net = _net_sig()
    with _LOCK:
        ent = _LAN_MISS.get(code)
        return bool(ent and time.time() < ent["until"] and ent["net"] == net)


def clear_cache():
    global _DISK_CACHE
    with _LOCK:
        _LAN_CACHE.clear()
        _LAN_MISS.clear()
        _DISK_CACHE = None


def sock_eof(sock):
    """判断底层连接（paramiko Channel 或原始 TCP socket）是否已被对端关闭。"""
    if sock is None:
        return True
    if getattr(sock, "closed", False) or getattr(sock, "eof_received", False) or getattr(sock, "_closed", False):
        return True
    if isinstance(sock, socket.socket):
        try:
            r, _, _ = select.select([sock], [], [], 0)
            if r:
                data = sock.recv(1, socket.MSG_PEEK)
                if data == b"":
                    return True
        except BlockingIOError:
            pass
        except OSError:
            return True
    return False


class LanShareServer:
    """被控端局域网直连监听：一个随机 TCP 端口接端到端 SSH + 一个固定 UDP 端口响应设备 ID 探测。"""

    def __init__(self):
        self.port = 0
        self.code = ""
        self._on_socket = None
        self._stop = threading.Event()
        self._tcp = None
        self._udp = None
        self._threads = []

    def start(self, code, on_socket):
        if not ENABLED or getattr(majing, "IN_CLI", False):
            return False
        self.stop()
        self.code = str(code or "").strip()
        self._on_socket = on_socket
        self._stop = threading.Event()
        tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                tcp.bind(("0.0.0.0", DISCOVER_PORT))
            except OSError:
                tcp.bind(("0.0.0.0", 0))
            tcp.listen(16)
            tcp.settimeout(0.5)
            self.port = tcp.getsockname()[1]
            self._tcp = tcp
        except OSError as e:
            log.warning("局域网共享 TCP 监听失败：%s", e)
            try:
                tcp.close()
            except OSError:
                pass
            return False

        t_tcp = threading.Thread(target=self._accept_loop, daemon=True)
        t_tcp.start()
        self._threads = [t_tcp]

        udp = self._open_udp()
        if udp is not None:
            self._udp = udp
            t_udp = threading.Thread(target=self._discover_loop, daemon=True)
            t_udp.start()
            self._threads.append(t_udp)
        t_bcn = threading.Thread(target=self._beacon_loop, daemon=True)
        t_bcn.start()
        self._threads.append(t_bcn)
        log.info("局域网共享已就绪：设备 ID %s，TCP 端口 %d，发现端口 %s",
                 self.code, self.port, DISCOVER_PORT if self._udp else "不可用")
        return True

    def _beacon_loop(self):
        """定期在同路由器小网段发一个出站 TTL=1 广播信标，让开了 ufw 拦入站的 Linux 设备也能被同路由器发现。"""
        from majing.core import lanbind
        while not self._stop.is_set() and self.port and self.code:
            try:
                lanbind.send_beacon(self.code, self.port)
            except Exception:                                # noqa: BLE001
                pass
            if self._stop.wait(lanbind.BEACON_GAP):
                break

    def _open_udp(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except OSError:
                    pass
            s.bind(("0.0.0.0", DISCOVER_PORT))
            s.settimeout(0.5)
            # 加入组播组（默认接口 + 每张本地网卡），避免多网卡/Clash TUN 下收不到组播包
            joined = set()
            for iface in ("0.0.0.0", *_my_ips()):
                if iface in joined:
                    continue
                try:
                    mreq = socket.inet_aton(MCAST_GRP) + socket.inet_aton(iface)
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                    joined.add(iface)
                except OSError:
                    pass
            return s
        except OSError as e:
            log.warning("局域网发现端口 %d 监听失败：%s", DISCOVER_PORT, e)
            try:
                s.close()
            except OSError:
                pass
            return None

    def _accept_loop(self):
        tcp = self._tcp
        while not self._stop.is_set() and tcp is not None:
            try:
                cl, addr = tcp.accept()
            except socket.timeout:
                continue
            except OSError:                                  # 对方刚连上就断了也会报到这里，不能当成端口坏了
                if self._stop.wait(0.05):
                    break
                continue
            _tune_tcp(cl)
            try:
                self._on_socket(cl, addr[0])
            except Exception:                                # noqa: BLE001
                try:
                    cl.close()
                except OSError:
                    pass

    def _discover_loop(self):
        udp = self._udp
        while not self._stop.is_set() and udp is not None:
            try:
                data, addr = udp.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:                                  # Windows：上一个问的人没等回话就走了，下一次收会报 10054；一停就再也找不到这台了
                if self._stop.wait(0.05):
                    break
                continue
            if len(data) > 512:
                continue
            if data.startswith(b"MJLAN2B "):
                try:
                    bcn = json.loads(data[8:].decode("utf-8"))
                except Exception:                            # noqa: BLE001
                    continue
                if isinstance(bcn, dict):
                    cid = str(bcn.get("c") or "").strip()
                    if cid and cid != self.code:
                        from majing.core import lanbind
                        lanbind.note_beacon(cid, bcn.get("n"), addr[0], bcn.get("p"), bcn.get("k"))
                continue
            if data.startswith(b"MJLAN2Q "):
                try:
                    req = json.loads(data[8:].decode("utf-8"))
                except Exception:                            # noqa: BLE001
                    continue
                if not isinstance(req, dict) or not self.port or not self.code:
                    continue
                from majing.core import lanbind, myname
                if not lanbind.same_router_peer(addr[0]):
                    continue
                nonce = str(req.get("n") or "")[:32]
                rsp = lanbind.MAGIC_PEERS_R + json.dumps(
                    {"c": self.code, "n": nonce, "p": self.port, "name": myname.get(), "k": lanbind.beacon_token()},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
                try:
                    udp.sendto(rsp, addr)
                except OSError:
                    pass
                continue
            if not data.startswith(MAGIC_REQ):
                continue
            try:
                req = json.loads(data[len(MAGIC_REQ):].decode("utf-8"))
            except Exception:                                # noqa: BLE001
                continue
            if not isinstance(req, dict) or str(req.get("c") or "") != self.code or not self.port:
                continue
            nonce = str(req.get("n") or "")[:32]
            rsp = MAGIC_RSP + json.dumps(
                {"c": self.code, "n": nonce, "p": self.port, "ips": _my_ips()[:4]},
                separators=(",", ":"),
            ).encode("utf-8")
            try:
                udp.sendto(rsp, addr)
            except OSError:
                pass

    def stop(self):
        self._stop.set()
        self.port = 0
        for s in (self._tcp, self._udp):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        self._tcp = None
        self._udp = None
        for t in self._threads:
            if t.is_alive() and t is not threading.current_thread():
                t.join(1.5)
        self._threads = []


def _extra_targets():
    """测试可覆盖的额外探测目标列表（生产环境为空）。"""
    return []


def discover(code, timeout=0.5, extra_targets=None):
    """在局域网内按 9 位设备 ID 探测目标设备，返回按优先级排序的 [(ip, port), ...]。
    每张物理网卡分别发 /24 定向广播 + 255.255.255.255 + 组播（并补发上次见过 IP 的单播），
    就算本机开着 Clash TUN 劫持了默认路由，/24 定向广播依然直达路由器，且完全不依赖 DNS 或外网。"""
    code = str(code or "").strip()
    if not ENABLED or not code:
        return []
    with _LOCK:
        late = _LATE.pop(code, None)
    nonce = late[0] if late else secrets.token_hex(6)        # 接着上一次等：DNS 坏了的旧版本回话慢，那时才到
    pkt = MAGIC_REQ + json.dumps({"c": code, "n": nonce}, separators=(",", ":")).encode("utf-8")
    extras = list(extra_targets or ()) + list(_extra_targets() or ())
    with _LOCK:
        disk_ip = _load_disk().get(code)
    if disk_ip and _is_ipv4(disk_ip) and disk_ip not in extras:
        extras.append(disk_ip)

    socks = []
    send_plan = []                                           # [(sock, [(host, port), ...])]
    lan_ips = _my_ips()
    for lip in lan_ips:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind((lip, 0))
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lip))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 2))
            except OSError:
                pass
            s.setblocking(False)
            dests = []
            bc = _subnet_bcast(lip)
            if bc:
                dests.append((bc, DISCOVER_PORT))
            dests.append(("255.255.255.255", DISCOVER_PORT))
            dests.append((MCAST_GRP, DISCOVER_PORT))
            socks.append(s)
            send_plan.append((s, dests))
        except OSError:
            try:
                s.close()
            except OSError:
                pass

    # 兜底未绑定接口的 socket：用来发缓存 IP 单播、测试目标、以及无已知网卡时的广播
    fb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        fb.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        fb.bind(("0.0.0.0", 0))
        try:
            fb.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 2))
        except OSError:
            pass
        fb.setblocking(False)
        fb_dests = [(ip, DISCOVER_PORT) for ip in extras if _is_ipv4(ip)]
        if not lan_ips:
            fb_dests += [("255.255.255.255", DISCOVER_PORT), (MCAST_GRP, DISCOVER_PORT)]
        socks.append(fb)
        if fb_dests:
            send_plan.append((fb, fb_dests))
    except OSError:
        try:
            fb.close()
        except OSError:
            pass

    socks += late[1] if late else []
    if not socks:
        return []

    def burst():
        for s, dests in send_plan:
            for d in dests:
                try:
                    s.sendto(pkt, d)
                except OSError:
                    pass

    allow_loop = any(str(x).startswith("127.") for x in extras)
    deadline = time.time() + max(0.1, float(timeout))
    retry_at = time.time() + min(0.18, float(timeout) * 0.45)
    retried = found = False
    try:
        burst()
        while True:
            now = time.time()
            if not retried and now >= retry_at:
                burst()
                retried = True
            left = deadline - now
            if left <= 0:
                return []
            wait = min(left, max(0.02, retry_at - now) if not retried else left)
            try:
                ready, _, _ = select.select(socks, [], [], wait)
            except OSError:
                return []
            for s in ready:
                try:
                    data, addr = s.recvfrom(1024)
                except OSError:
                    continue
                if not data.startswith(MAGIC_RSP):
                    continue
                try:
                    rsp = json.loads(data[len(MAGIC_RSP):].decode("utf-8"))
                except Exception:                            # noqa: BLE001
                    continue
                if not isinstance(rsp, dict) or str(rsp.get("c") or "") != code or str(rsp.get("n") or "") != nonce:
                    continue
                try:
                    port = int(rsp.get("p") or 0)
                except (TypeError, ValueError):
                    continue
                if not (1 <= port <= 65535):
                    continue
                cands = []
                src_ip = addr[0]
                if _is_ipv4(src_ip) and (allow_loop or not src_ip.startswith("127.")):
                    cands.append((src_ip, port))
                for rip in (rsp.get("ips") or []):
                    rip = str(rip or "").strip()
                    if _is_ipv4(rip) and (allow_loop or not rip.startswith("127.")) and (rip, port) not in cands:
                        cands.append((rip, port))
                if cands:
                    remember(code, cands[0][0], cands[0][1])
                    log.info("局域网发现共享设备 %s：%s:%d", code, cands[0][0], cands[0][1])
                    found = True
                    return cands
    finally:
        # 晚一点再关：2.1.69 及更早的被控端回话时要是发现这边已经关了，它的应答线程就停了，重启前谁也找不到它
        until = time.time() + LINGER
        if not found:                                        # 找到了就不接着等：对方要是重启换了端口，迟到的那些说的还是旧端口
            with _LOCK:
                _LATE[code] = (nonce, socks + (_LATE[code][1] if code in _LATE else []), until)

        def close():
            gone = socks
            if not found:
                with _LOCK:
                    if _LATE.get(code, (0, 0, 0))[2] != until:       # 又被接着用了，由后面那次关
                        return
                    gone = _LATE.pop(code)[1]
            for s in gone:
                try:
                    s.close()
                except OSError:
                    pass
        t = threading.Timer(LINGER, close)
        t.daemon = True
        t.start()
