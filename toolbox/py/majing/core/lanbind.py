# -*- coding: utf-8 -*-
"""局域网一键分享主机：必须在同一路由器局域网内，免绑定、免分享码、对方免确认直接丢过去。

安全与网络边界：
- 双端均强制校验小网段（RFC1918 私有网段且前缀长度 >= 22，排除校园网 /16、/17 大网段、公网、Clash/Docker/CGNAT 虚拟网卡）；
- 每台设备每隔几秒在同路由器小网段上主动发一个出站 UDP TTL=1 广播信标（含每分钟轮换的随机局域网口令）：
  即使 Linux 开启了 ufw 拦入站（allow outgoing），出站信标依然能被同路由器的 Windows/Mac 收到；
- 发送时优先局域网直连 TCP；若对方防火墙拦了入站 TCP，则自动携带刚从 TTL=1 广播里收到的轮换口令，
  经对方已有的端到端加密通道（ShareTunnel）送达，对方核对口令匹配才放行（中转、公网、校园网均拿不到该 TTL=1 口令）；
- 专用推送身份禁止打开 shell / exec / SFTP，仅允许 lan-push-v1@majing，不传私钥、证书、跳板机或设备 ID 主机。"""
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import select
import socket
import struct
import threading
import time

import paramiko

from majing.core import hosttransfer, myname, sharelan, sharetunnel, sshconf, sshserver_net

log = logging.getLogger("majing.lanpush")

USER_PUSH = "majing-lan-push-v1"
USER_PUSH_TOKEN = "majing-lan-push-v2:"
REQ_PUSH = "lan-push-v1@majing"
MAGIC_PEERS_Q = b"MJLAN2Q "
MAGIC_PEERS_R = b"MJLAN2R "
MAGIC_BEACON = b"MJLAN2B "
BEACON_GAP = 4.0             # 出站信标间隔（秒）
BEACON_TTL = 25.0            # 收到信标后在内存保留多久（秒）
TOKEN_STEP = 60              # 局域网口令轮换周期（秒）
MIN_PREFIX = 22              # 仅允许同一路由器小网段（/22~/30），拒绝 /16、/17 校园网等大网段
ALLOW_LOOPBACK = False       # 仅自动化测试可设为 True

_BEACON_SECRET = secrets.token_bytes(32)
_SEEN_LOCK = threading.Lock()
_SEEN = {}                   # device_id -> {id, name, ip, port, token, ts}

_NET_RFC1918 = (
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
)
_NET_DENY = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),   # Clash 等代理虚拟网段
    ipaddress.IPv4Network("100.64.0.0/10"),   # CGNAT / Tailscale 等虚拟网段
    ipaddress.IPv4Network("172.17.0.0/16"),   # Docker 默认网桥
    ipaddress.IPv4Network("172.18.0.0/16"),
)


class LanPushError(Exception):
    pass


def clean_name(v):
    s = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", str(v or "")).strip()
    return s[:32] or "局域网设备"


def _norm_id(code):
    c = re.sub(r"\s+", "", str(code or ""))
    if not sharetunnel.ID_RE.match(c):
        raise LanPushError("设备 ID 格式不对。")
    return c


def _is_lan_ipv4(ip):
    try:
        a = ipaddress.IPv4Address(str(ip))
    except ValueError:
        return False
    return any(a in n for n in _NET_RFC1918) and not any(a in n for n in _NET_DENY)


def same_router(local_ip, peer_ip, subnets=None):
    """校验两台设备是否处于同一路由器下的同一个小局域网子网（拒绝公网、跨路由器和 /16 /17 校园网）。"""
    lip, pip = str(local_ip or "").strip(), str(peer_ip or "").strip()
    if ALLOW_LOOPBACK and lip == "127.0.0.1" and pip == "127.0.0.1":
        return True
    if not (_is_lan_ipv4(lip) and _is_lan_ipv4(pip)):
        return False
    paddr = ipaddress.IPv4Address(pip)
    for ip, pf in (subnets if subnets is not None else sshserver_net.local_subnets()):
        if ip != lip:
            continue
        if not (MIN_PREFIX <= int(pf) <= 30):
            return False
        net = ipaddress.IPv4Network("%s/%d" % (ip, int(pf)), strict=False)
        return paddr in net
    return False


def same_router_peer(peer_ip, subnets=None):
    """检查一个来源 IP 是否落在本机任意一张同路由器小网段网卡的子网内（供 UDP 广播过滤使用）。"""
    pip = str(peer_ip or "").strip()
    if ALLOW_LOOPBACK and pip == "127.0.0.1":
        return True
    if not _is_lan_ipv4(pip):
        return False
    paddr = ipaddress.IPv4Address(pip)
    for ip, pf in (subnets if subnets is not None else sshserver_net.local_subnets()):
        if not _is_lan_ipv4(ip) or not (MIN_PREFIX <= int(pf) <= 30):
            continue
        net = ipaddress.IPv4Network("%s/%d" % (ip, int(pf)), strict=False)
        if paddr in net:
            return True
    return False


def _router_ifaces():
    """本机符合同一路由器条件（私有小网段 prefix>=22）的网卡列表：[(ip, prefix, bcast), ...]。"""
    out = []
    for ip, pf in sshserver_net.local_subnets():
        if not _is_lan_ipv4(ip) or not (MIN_PREFIX <= int(pf) <= 30):
            continue
        net = ipaddress.IPv4Network("%s/%d" % (ip, int(pf)), strict=False)
        out.append((ip, int(pf), str(net.broadcast_address)))
    return out


# ------------------------------------------------------------------ 同路由器 TTL=1 轮换口令与信标缓存
def beacon_token(slot=None):
    """当前时间片（60 秒）的同路由器证明口令，仅随 TTL=1 局域网广播发出。"""
    s = int(time.time() // TOKEN_STEP) if slot is None else int(slot)
    return hmac.new(_BEACON_SECRET, str(s).encode("ascii"), hashlib.sha256).hexdigest()[:24]


def verify_beacon_token(tok):
    """核对对方出示的局域网证明口令（允许当前和上一分钟两个窗口，且本机必须在小网段路由器下）。"""
    tok = str(tok or "").strip()
    if len(tok) != 24 or not (ALLOW_LOOPBACK or _router_ifaces()):
        return False
    now_slot = int(time.time() // TOKEN_STEP)
    return any(secrets.compare_digest(tok, beacon_token(now_slot - d)) for d in (0, 1))


def note_beacon(cid, name, ip, port, tok=""):
    """记下同路由器下收到信标的设备（TTL 25 秒）。"""
    cid = str(cid or "").strip()
    if not sharetunnel.ID_RE.match(cid) or not same_router_peer(ip):
        return
    try:
        pt = int(port or 0)
    except (TypeError, ValueError):
        return
    if not (1 <= pt <= 65535):
        return
    with _SEEN_LOCK:
        _SEEN[cid] = {
            "id": cid,
            "name": clean_name(name),
            "ip": str(ip),
            "port": pt,
            "token": str(tok or "")[:32],
            "ts": time.time(),
        }


def clear_seen():
    with _SEEN_LOCK:
        _SEEN.clear()


def send_beacon(code, port):
    """向本机每个同路由器小网段发一次出站 TTL=1 广播信标（Linux ufw 默认放行出站）。"""
    if not code or not port:
        return
    payload = MAGIC_BEACON + json.dumps(
        {"c": str(code), "n": myname.get(), "p": int(port), "k": beacon_token()},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    for lip, _pf, bcast in _router_ifaces():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)
            s.bind((lip, 0))
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lip))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
            except OSError:
                pass
            for dest in ((bcast, sharelan.DISCOVER_PORT), ("255.255.255.255", sharelan.DISCOVER_PORT), (sharelan.MCAST_GRP, sharelan.DISCOVER_PORT)):
                try:
                    s.sendto(payload, dest)
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            try:
                s.close()
            except OSError:
                pass
    extras = list(_extra_discover_targets() or ())
    if ALLOW_LOOPBACK and extras:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.bind(("127.0.0.1", 0))
            for ip in extras:
                try:
                    s.sendto(payload, (ip, sharelan.DISCOVER_PORT))
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            try:
                s.close()
            except OSError:
                pass


def _extra_discover_targets():
    """测试可打桩的探测目标（生产环境恒为空）。"""
    return []


def discover_peers(my_id="", timeout=0.65):
    """汇总同一路由器下在线的码境设备：被动收到的出站信标 + 主动 UDP TTL=1 查询，返回 [{id, name, ip, port, token}, ...]。"""
    found = {}
    now = time.time()
    my = str(my_id or "")
    with _SEEN_LOCK:
        for cid, rec in list(_SEEN.items()):
            if now - rec["ts"] > BEACON_TTL:
                _SEEN.pop(cid, None)
                continue
            if cid != my and same_router_peer(rec["ip"]):
                found[cid] = {k: rec[k] for k in ("id", "name", "ip", "port", "token")}

    nonce = secrets.token_hex(6)
    pkt = MAGIC_PEERS_Q + json.dumps({"n": nonce}, separators=(",", ":")).encode("utf-8")
    socks, plan = [], []
    for lip, _pf, bcast in _router_ifaces():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 1)                    # 绝不跨路由器
            s.bind((lip, 0))
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lip))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
            except OSError:
                pass
            s.setblocking(False)
            dests = [(bcast, sharelan.DISCOVER_PORT), ("255.255.255.255", sharelan.DISCOVER_PORT), (sharelan.MCAST_GRP, sharelan.DISCOVER_PORT)]
            socks.append((s, lip))
            plan.append((s, dests))
        except OSError:
            try:
                s.close()
            except OSError:
                pass

    extras = list(_extra_discover_targets() or ())
    if ALLOW_LOOPBACK and extras:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            s.bind(("127.0.0.1", 0))
            s.setblocking(False)
            socks.append((s, "127.0.0.1"))
            plan.append((s, [(ip, sharelan.DISCOVER_PORT) for ip in extras]))
        except OSError:
            try:
                s.close()
            except OSError:
                pass

    if socks:
        sock_map = {s: lip for s, lip in socks}
        raw_socks = [s for s, _ in socks]

        def burst():
            for s, dests in plan:
                for d in dests:
                    try:
                        s.sendto(pkt, d)
                    except OSError:
                        pass

        deadline = time.time() + max(0.15, float(timeout))
        retry_at = time.time() + min(0.22, float(timeout) * 0.45)
        retried = False
        try:
            burst()
            while True:
                now = time.time()
                if not retried and now >= retry_at:
                    burst()
                    retried = True
                left = deadline - now
                if left <= 0:
                    break
                wait = min(left, max(0.02, retry_at - now) if not retried else left)
                try:
                    ready, _, _ = select.select(raw_socks, [], [], wait)
                except OSError:
                    break
                for s in ready:
                    try:
                        data, addr = s.recvfrom(1024)
                    except OSError:
                        continue
                    if not data.startswith(MAGIC_PEERS_R):
                        continue
                    try:
                        rsp = json.loads(data[len(MAGIC_PEERS_R):].decode("utf-8"))
                    except Exception:                        # noqa: BLE001
                        continue
                    if not isinstance(rsp, dict) or str(rsp.get("n") or "") != nonce:
                        continue
                    cid = str(rsp.get("c") or "").strip()
                    if not sharetunnel.ID_RE.match(cid) or cid == my:
                        continue
                    try:
                        port = int(rsp.get("p") or 0)
                    except (TypeError, ValueError):
                        continue
                    if not (1 <= port <= 65535):
                        continue
                    lip = sock_map[s]
                    src_ip = addr[0]
                    if not same_router(lip, src_ip):
                        continue
                    found[cid] = {
                        "id": cid,
                        "name": clean_name(rsp.get("name")),
                        "ip": src_ip,
                        "port": port,
                        "token": str(rsp.get("k") or "")[:32],
                    }
        finally:
            for s in raw_socks:
                try:
                    s.close()
                except OSError:
                    pass
    return sorted(found.values(), key=lambda x: (x["name"], x["id"]))


def receive_push(sender_id, sender_name, raw_bytes, on_received=None):
    """自动接收并保存同路由器设备丢过来的主机（免确认），已有同 (user, host, port) 主机则原地更新密码/备注。"""
    try:
        rows = hosttransfer._clean(json.loads(raw_bytes.decode("utf-8")))
    except hosttransfer.TransferError as e:
        return {"ok": False, "error": str(e)}
    except Exception:                                        # noqa: BLE001
        return {"ok": False, "error": "收到的数据格式有误。"}

    saved, updated = [], []
    with sshconf._LOCK:
        existing = sshconf.list_hosts()
        by_endpoint = {}
        for h in existing:
            if h.get("temp_share"):
                continue
            for a in h.get("addrs") or []:
                by_endpoint.setdefault((a.get("user", h.get("user", "")), a["host"].lower(), int(a["port"])), h)

        for row in rows:
            match = None
            for a in row["addrs"]:
                match = by_endpoint.get((row["user"], a["host"].lower(), int(a["port"])))
                if match:
                    break
            if match:
                al = match["alias"]
                upd = {
                    "alias": al,
                    "user": match["user"],
                    "addrs": match["addrs"],
                    "identity": match.get("identity") or "",
                }
                if row.get("password"):
                    upd["password"] = row["password"]
                if row.get("remark") and not match.get("remark"):
                    upd["remark"] = row["remark"]
                sshconf.save_host(upd, old_alias=al)
                updated.append(al)
            else:
                planned = hosttransfer._plan([row])[0]
                sshconf.save_host(planned)
                saved.append(planned["alias"])
                for a in planned["addrs"]:
                    by_endpoint[(planned["user"], a["host"].lower(), int(a["port"]))] = planned

    for al in saved + updated:
        from majing.core import hostcheck, sshhosts, wallmon
        sshhosts.host_changed(al)
        hostcheck.forget(al)
        wallmon.wall.forget(al)
    peer = {"id": str(sender_id or ""), "name": clean_name(sender_name)}
    if (saved or updated) and on_received:
        on_received(peer, saved, updated)
    return {"ok": True, "saved": saved, "updated": updated}


def _send_over_transport(tr, peer_id, auth_user, my_hostkey, data):
    tr.banner_timeout = tr.auth_timeout = 8
    tr.start_client(timeout=8)
    rkey = tr.get_remote_server_key()
    if sharetunnel.device_id(rkey) != peer_id:
        raise LanPushError("目标设备身份核对不通过，已中止发送。")
    tr.auth_publickey(auth_user, my_hostkey)
    off = 0
    res = None
    sender_name = myname.get().encode("utf-8")
    while off < len(data):
        chunk = data[off:off + hosttransfer.CHUNK]
        off += len(chunk)
        more = off < len(data)
        reply = tr.global_request(REQ_PUSH, data=(more, sender_name, chunk), wait=True)
        if reply is None:
            raise LanPushError("发送中断，请重试。")
        if not more:
            res = json.loads(reply.get_string().decode("utf-8"))
    return res


def _push_direct(target, peer_id, my_hostkey, data):
    with socket.create_connection((target["ip"], int(target["port"])), timeout=2.0) as sock:
        local_ip, peer_ip = sock.getsockname()[0], sock.getpeername()[0]
        if not same_router(local_ip, peer_ip):
            raise LanPushError("对方不在同一路由器局域网内，不能发送。")
        with paramiko.Transport(sock) as tr:
            return _send_over_transport(tr, peer_id, USER_PUSH, my_hostkey, data)


def _push_via_tunnel(peer_id, token, my_hostkey, data):
    """对方防火墙拦截入站 TCP 时：携带刚从 TTL=1 同路由器广播收到的轮换口令，经对方已连着的中转端到端加密送达。"""
    cfg = sharetunnel.CFG
    with socket.create_connection((cfg["host"], int(cfg["port"])), timeout=8) as sock, paramiko.Transport(sock) as outer:
        outer.banner_timeout = outer.auth_timeout = 8
        outer.start_client(timeout=8)
        outer.auth_publickey("_dial", paramiko.ECDSAKey.generate())
        chan = outer.open_channel("direct-tcpip", (peer_id, 1), ("127.0.0.1", 0), timeout=10)
        with paramiko.Transport(chan) as inner:
            return _send_over_transport(inner, peer_id, USER_PUSH_TOKEN + token, my_hostkey, data)


def push_hosts(peer_id, aliases, my_hostkey, my_id="", peer_hint=None):
    """直接把选中的主机丢给同一路由器下的指定设备（直连优先，入站被防火墙拦时凭 TTL=1 信标口令走加密通道）。"""
    peer_id = _norm_id(peer_id)
    if peer_id == str(my_id or ""):
        raise LanPushError("不能发送给本机自己。")
    try:
        data = hosttransfer._export(aliases)
    except hosttransfer.TransferError as e:
        raise LanPushError(str(e)) from None

    target = None
    if isinstance(peer_hint, dict) and peer_hint.get("ip") and peer_hint.get("port"):
        if same_router_peer(peer_hint["ip"]):
            target = {
                "id": peer_id,
                "name": clean_name(peer_hint.get("name")),
                "ip": str(peer_hint["ip"]),
                "port": int(peer_hint["port"]),
                "token": str(peer_hint.get("token") or ""),
            }
    if target is None:
        peers = discover_peers(my_id=my_id, timeout=0.9)
        target = next((p for p in peers if p["id"] == peer_id), None)
    if target is None:
        raise LanPushError("同一路由器下未找到这台设备，请确认两台电脑在线且连着同一个路由器。")

    res = None
    direct_err = None
    try:
        res = _push_direct(target, peer_id, my_hostkey, data)
    except LanPushError:
        raise
    except (OSError, EOFError, paramiko.SSHException) as e:
        direct_err = e

    if res is None:
        tok = target.get("token") or ""
        if not tok:
            raise LanPushError("连接「%s」失败，请确认对方防火墙未拦截或已更新到最新版。" % target["name"]) from direct_err
        try:
            log.info("局域网直连 %s 被拦截，改凭同路由器信标口令走加密通道发送", peer_id)
            res = _push_via_tunnel(peer_id, tok, my_hostkey, data)
        except LanPushError:
            raise
        except paramiko.AuthenticationException:
            raise LanPushError("同路由器口令已过期，请刷新设备列表后再试。") from None
        except (OSError, EOFError, paramiko.SSHException):
            raise LanPushError("连接「%s」失败，请确认对方在线且在同一路由器下。" % target["name"]) from None

    if not isinstance(res, dict) or not res.get("ok"):
        raise LanPushError(str((res or {}).get("error") or "对方保存主机失败。"))
    return {
        "ok": True,
        "peer_id": peer_id,
        "peer_name": target["name"],
        "saved": res.get("saved") or [],
        "updated": res.get("updated") or [],
    }
