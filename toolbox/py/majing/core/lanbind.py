# -*- coding: utf-8 -*-
"""局域网一键分享主机：必须在同一路由器局域网内，免绑定、免分享码、对方免确认直接丢过去。

安全与网络边界：
- 绝不走公网中转，只走同路由器二层广播发现（UDP TTL=1）与直连 TCP；
- 双端均强制校验对端 IP 与本机网卡在同一个私有小网段（前缀长度 >= 22，排除校园网 /16、/17 大网段、公网、VPN/Clash/Docker 虚拟网卡）；
- 复用 ShareServer 的局域网端到端 SSH 端口，只开放专用的 global_request，禁止打开 shell / exec / SFTP；
- 校验目标设备 Ed25519 主机公钥与 9 位设备 ID 一致，不传私钥、证书、跳板机或设备 ID 主机。"""
import ipaddress
import json
import logging
import re
import secrets
import select
import socket
import struct
import time

import paramiko

from majing.core import hosttransfer, myname, sharelan, sharetunnel, sshconf, sshserver_net

log = logging.getLogger("majing.lanpush")

USER_PUSH = "majing-lan-push-v1"
REQ_PUSH = "lan-push-v1@majing"
MAGIC_PEERS_Q = b"MJLAN2Q "
MAGIC_PEERS_R = b"MJLAN2R "
MIN_PREFIX = 22              # 仅允许同一路由器小网段（/22~/30），拒绝 /16、/17 校园网等大网段
ALLOW_LOOPBACK = False       # 仅自动化测试可设为 True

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
    """检查一个来源 IP 是否落在本机任意一张同路由器小网段网卡的子网内（供 UDP 广播应答过滤使用）。"""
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


def _extra_discover_targets():
    """测试可打桩的探测目标（生产环境恒为空）。"""
    return []


def discover_peers(my_id="", timeout=0.65):
    """扫描同一路由器局域网内所有在线的码境工具箱设备（UDP TTL=1，跳过本机）。
    返回按名称排序的 [{id, name, ip, port}, ...]。"""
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

    if not socks:
        return []

    sock_map = {s: lip for s, lip in socks}
    raw_socks = [s for s, _ in socks]

    def burst():
        for s, dests in plan:
            for d in dests:
                try:
                    s.sendto(pkt, d)
                except OSError:
                    pass

    found = {}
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
                except Exception:                            # noqa: BLE001
                    continue
                if not isinstance(rsp, dict) or str(rsp.get("n") or "") != nonce:
                    continue
                cid = str(rsp.get("c") or "").strip()
                if not sharetunnel.ID_RE.match(cid) or cid == str(my_id or ""):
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


def push_hosts(peer_id, aliases, my_hostkey, my_id="", peer_hint=None):
    """直接把选中的主机丢给同一路由器下的指定设备（对方免确认自动保存）。"""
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
            target = {"id": peer_id, "name": clean_name(peer_hint.get("name")), "ip": str(peer_hint["ip"]), "port": int(peer_hint["port"])}
    if target is None:
        peers = discover_peers(my_id=my_id, timeout=0.9)
        target = next((p for p in peers if p["id"] == peer_id), None)
    if target is None:
        raise LanPushError("同一路由器下未找到这台设备，请确认两台电脑在线且连着同一个路由器。")

    try:
        with socket.create_connection((target["ip"], int(target["port"])), timeout=5) as sock:
            local_ip, peer_ip = sock.getsockname()[0], sock.getpeername()[0]
            if not same_router(local_ip, peer_ip):
                raise LanPushError("对方不在同一路由器局域网内，不能发送。")
            with paramiko.Transport(sock) as tr:
                tr.banner_timeout = tr.auth_timeout = 8
                tr.start_client(timeout=8)
                rkey = tr.get_remote_server_key()
                if sharetunnel.device_id(rkey) != peer_id:
                    raise LanPushError("目标设备身份核对不通过，已中止发送。")
                tr.auth_publickey(USER_PUSH, my_hostkey)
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
    except LanPushError:
        raise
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
