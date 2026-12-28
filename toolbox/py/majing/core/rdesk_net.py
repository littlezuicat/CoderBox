# -*- coding: utf-8 -*-
"""远程桌面的网络探测：真实 DNS、公网出口 IP、Clash 这类 TUN 网卡的绕过。"""
import ctypes
import ipaddress
import json
import logging
import os
import re
import secrets
import shlex
import socket
import struct
import subprocess
import sys
import time
import urllib.request

from . import rdesk_base


log = logging.getLogger("majing.rdesk")
_DNS_CACHE = {"ip": "", "ts": 0.0}
_PUB_CACHE = {"ip": "", "ts": 0.0}
_NET_PROBE_CACHE = {"val": None, "ts": 0.0}
_TUN_ALIAS_RE = re.compile(r"Mihomo|Clash|Wintun|TUN|TAP|Meta", re.I)
_BYPASSED_IPS = set()
_AUTO_BYPASS_TRIED = False


def _is_valid_public_ipv4(ip):
    if not ip or not rdesk_base.IPV4_RE.match(ip):
        return False
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved:
        return False
    # 排除 Clash Fake-IP 网段 198.18.0.0/15
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return True


def _is_fake_ip(ip):
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network("198.18.0.0/15")
    except ValueError:
        return False


def _dns_a_direct(domain, server="223.5.5.5", timeout=1.5):
    """直接发 UDP DNS A 查询到公共 DNS，避免拿到 Clash Fake-IP（198.18.x.x）。"""
    tid = secrets.randbelow(65535)
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.strip(".").split(".")) + b"\x00"
    pkt = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (server, 53))
        resp, _ = s.recvfrom(512)
    finally:
        s.close()
    if len(resp) < 12 or struct.unpack("!H", resp[:2])[0] != tid:
        return ""
    qdcount, ancount = struct.unpack("!HH", resp[4:8])
    pos = 12
    # 跳过 Question 区
    for _ in range(qdcount):
        while pos < len(resp) and resp[pos] != 0:
            if resp[pos] & 0xC0 == 0xC0:
                pos += 2
                break
            pos += resp[pos] + 1
        else:
            pos += 1
        pos += 4
    # 读取 Answer 区里的第一个 A 记录
    for _ in range(ancount):
        if pos >= len(resp):
            break
        if resp[pos] & 0xC0 == 0xC0:
            pos += 2
        else:
            while pos < len(resp) and resp[pos] != 0:
                pos += resp[pos] + 1
            pos += 1
        if pos + 10 > len(resp):
            break
        rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", resp[pos:pos + 10])
        pos += 10
        if rtype == 1 and rclass == 1 and rdlen == 4 and pos + 4 <= len(resp):
            ip = socket.inet_ntoa(resp[pos:pos + 4])
            if _is_valid_public_ipv4(ip):
                return ip
        pos += rdlen
    return ""


def link_tier(mode, peer_ip):
    """远程桌面码率/帧率上限，延迟优先：码率封顶在链路带宽以下，数据就不会在路上排队。
    返回 (kbps, 帧率, 档位名)。
    - 同一个路由器下（对端和本机同一 /24，且是 192.168/172.16 家用网段）：50 Mbps / 60 帧
    - 其它内网直连（跨网段内网、跨路由器的反向内网桥）：30 Mbps / 60 帧
    - 公网（P2P / 中转）：带宽 1.5 Mbps，留两成余量给突发帧和协议开销 → 1.2 Mbps / 30 帧"""
    dbg = os.environ.get("MAJING_RD_KBPS", "").strip()   # 调试用：强制码率上限（kbps）
    if dbg.isdigit() and int(dbg) > 0:
        return int(dbg), (30 if mode != "lan" else 60), "调试"
    if mode != "lan":
        return 1200, 30, "公网"
    try:
        import ipaddress
        from . import sshserver
        pip = ipaddress.ip_address((peer_ip or "").strip())
        home = any(pip in ipaddress.ip_network(n) for n in ("192.168.0.0/16", "172.16.0.0/12"))
        if home:
            for ip in sshserver.local_ips():
                try:
                    if pip in ipaddress.ip_network(ip + "/24", strict=False):
                        return 50000, 60, "路由器内网"
                except ValueError:
                    pass
    except Exception:
        pass
    return 30000, 60, "跨网段内网"


def resolve_server_ip(force=False):
    """获取中控服务器真实公网 IP（优先 AliDNS 直解，过滤 Fake-IP，兜底 82.157.113.47）。"""
    now = time.time()
    if not force and _DNS_CACHE["ip"] and (now - _DNS_CACHE["ts"]) < 600:
        return _DNS_CACHE["ip"]
    ip = ""
    if _is_valid_public_ipv4(rdesk_base.SERVER_DOMAIN):
        ip = rdesk_base.SERVER_DOMAIN
    else:
        for dns_srv in ("223.5.5.5", "119.29.29.29"):
            try:
                ip = _dns_a_direct(rdesk_base.SERVER_DOMAIN, dns_srv, timeout=1.2)
                if ip:
                    break
            except Exception:
                pass
        if not ip:
            try:
                cand = socket.gethostbyname(rdesk_base.SERVER_DOMAIN)
                if _is_valid_public_ipv4(cand):
                    ip = cand
            except Exception:
                pass
    ip = ip or rdesk_base.SERVER_FALLBACK_IP
    _DNS_CACHE["ip"] = ip
    _DNS_CACHE["ts"] = now
    return ip


def detect_public_ip(force=False):
    """通过 jing:21117/myip 探测本机真实公网出口 IP（绕过 TUN 时拿到真实宽带/校网出口 IP，用于对端 P2P 绕 TUN）。"""
    now = time.time()
    if not force and _PUB_CACHE["ip"] and (now - _PUB_CACHE["ts"]) < 180:
        return _PUB_CACHE["ip"]
    srv = resolve_server_ip()
    try:
        req = urllib.request.Request("http://%s:%d/myip" % (srv, rdesk_base.RELAY_PORT), headers={"User-Agent": "MajingToolbox"})
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(req, timeout=2.5) as r:
            ip = r.read(64).decode("ascii", "ignore").strip()
        if _is_valid_public_ipv4(ip):
            _PUB_CACHE["ip"] = ip
            _PUB_CACHE["ts"] = now
            return ip
    except Exception:
        pass
    return _PUB_CACHE["ip"] or ""


def is_admin():
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _ps_json(script, timeout=8):
    if sys.platform != "win32":
        return None
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=rdesk_base.NOWIN,
        )
        out = (r.stdout or "").strip()
        if not out:
            return None
        return json.loads(out)
    except Exception as e:
        log.debug("ps_json failed: %s", e)
        return None


def _get_best_if_index(ip_str):
    """调用 Windows iphlpapi.GetBestInterface（<1ms，零子进程）查某 IPv4 地址实际出站网卡索引。"""
    if sys.platform != "win32" or not rdesk_base.IPV4_RE.match(ip_str or ""):
        return -1
    try:
        packed = struct.unpack("<I", socket.inet_aton(ip_str))[0]
        idx = ctypes.c_ulong(0)
        rc = ctypes.windll.iphlpapi.GetBestInterface(ctypes.c_ulong(packed), ctypes.byref(idx))
        return int(idx.value) if rc == 0 else -1
    except Exception:
        return -1


def _mac_route_command(*argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=3)
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _mac_route_interface(ip):
    output = _mac_route_command("/sbin/route", "-n", "get", "-inet", ip)
    match = re.search(r"^\s*interface:\s*(\S+)", output, re.M)
    return match.group(1) if match else ""


def _mac_network_probe():
    routes = _mac_route_command("/usr/sbin/netstat", "-rn", "-f", "inet")
    phy, gateway, tun = "", "", set()
    for line in routes.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        dest, gw, flags, interface = parts[:4]
        if not phy and dest == "default" and "G" in flags and re.fullmatch(r"en[0-9]+", interface) and rdesk_base.IPV4_RE.fullmatch(gw):
            phy, gateway = interface, gw
        if re.fullmatch(r"utun[0-9]+", interface) and (dest in ("default", "0/1", "128.0/1") or dest.startswith(("198.18.", "198.19."))):
            tun.add(interface)
    server = resolve_server_ip()
    current = _mac_route_interface(server)
    if current.startswith("utun"):
        tun.add(current)
    return {"tun_active": bool(tun), "tun_ifs": sorted(tun), "phys_if": phy, "phys_alias": phy, "phys_gw": gateway,
            "server_ip": server, "server_bypassed": not tun or bool(current and current not in tun)}


def _mac_apply_tun_bypass(extra_ips, prompt):
    probe = network_probe()
    targets = list(dict.fromkeys(ip for ip in [probe["server_ip"], *(extra_ips or [])] if _is_valid_public_ipv4(ip)))
    tun = probe["tun_ifs"]
    if not tun:
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True}
    need = [ip for ip in targets if not _ip_is_bypassed(ip, tun)]
    if not need:
        return {"ok": True, "tun_active": True, "bypassed": True, "already": True, "ips": targets}
    gw = probe["phys_gw"]
    if not gw:
        return {"ok": False, "tun_active": True, "bypassed": False, "error": "未找到物理默认网关"}
    if not prompt and not is_admin():
        return {"ok": False, "tun_active": True, "bypassed": False, "need_uac": True, "error": "绕过 TUN 需要 macOS 管理员授权"}

    commands = [["/sbin/route", "-n", "add", "-host", ip, gw] for ip in need]
    try:
        if is_admin():
            for argv in commands:
                subprocess.run(argv, capture_output=True, timeout=5)
        else:
            cmd = "; ".join(shlex.join(argv) for argv in commands)
            script = "do shell script " + json.dumps(cmd) + " with administrator privileges"
            subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info("macOS TUN 路由配置失败：%s", exc)
    ok = all(_mac_route_interface(ip) == probe["phys_alias"] for ip in targets)
    _PUB_CACHE["ts"] = 0.0
    return {"ok": ok, "tun_active": True, "bypassed": ok, "ips": targets,
            "error": "" if ok else "未能将远程桌面流量切换至物理网卡"}


def _win_network_probe_fast():
    """纯 Win32 iphlpapi 探测默认网关与 TUN 接口（~1-3ms，零 PowerShell 子进程）。"""
    from ctypes import wintypes
    iphlp = ctypes.windll.iphlpapi
    iphlp.GetIpForwardTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    iphlp.GetIpAddrTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    iphlp.ConvertInterfaceIndexToLuid.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_uint64)]
    iphlp.ConvertInterfaceLuidToAlias.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.LPWSTR, ctypes.c_size_t]

    alias_cache = {}

    def _alias(idx):
        if idx in alias_cache:
            return alias_cache[idx]
        luid = ctypes.c_uint64(0)
        name = ""
        if iphlp.ConvertInterfaceIndexToLuid(wintypes.DWORD(idx), ctypes.byref(luid)) == 0:
            buf = ctypes.create_unicode_buffer(257)
            if iphlp.ConvertInterfaceLuidToAlias(ctypes.byref(luid), buf, 257) == 0:
                name = buf.value
        alias_cache[idx] = name
        return name

    tun_ifs = set()
    sz = wintypes.DWORD(0)
    iphlp.GetIpAddrTable(None, ctypes.byref(sz), False)
    if sz.value >= 4:
        buf = (ctypes.c_ubyte * sz.value)()
        if iphlp.GetIpAddrTable(buf, ctypes.byref(sz), False) == 0:
            raw = bytes(buf)
            cnt = struct.unpack_from("<I", raw, 0)[0]
            for i in range(cnt):
                off = 4 + i * 24
                if off + 24 > len(raw):
                    break
                dw_addr, dw_idx = struct.unpack_from("<II", raw, off)
                ip_s = socket.inet_ntoa(struct.pack("<I", dw_addr))
                al = _alias(dw_idx)
                if ip_s.startswith("198.18.") or _TUN_ALIAS_RE.search(al):
                    tun_ifs.add(int(dw_idx))

    tun_routes = 0
    phys_cands = []
    sz2 = wintypes.DWORD(0)
    iphlp.GetIpForwardTable(None, ctypes.byref(sz2), False)
    if sz2.value >= 4:
        buf2 = (ctypes.c_ubyte * sz2.value)()
        if iphlp.GetIpForwardTable(buf2, ctypes.byref(sz2), False) == 0:
            raw2 = bytes(buf2)
            cnt2 = struct.unpack_from("<I", raw2, 0)[0]
            for i in range(cnt2):
                off = 4 + i * 56
                if off + 56 > len(raw2):
                    break
                dest, mask, _pol, nhop, if_idx, _ty, _pr, _age, _as, m1 = struct.unpack_from("<10I", raw2, off)
                if dest != 0 or mask != 0:
                    continue
                gw = socket.inet_ntoa(struct.pack("<I", nhop))
                al = _alias(if_idx)
                if gw.startswith("198.18.") or _TUN_ALIAS_RE.search(al):
                    tun_routes += 1
                    tun_ifs.add(int(if_idx))
                elif gw != "0.0.0.0" and not rdesk_base.TUN_NAME_RE.search(al):
                    phys_cands.append((m1, int(if_idx), al, gw))

    phys_cands.sort(key=lambda x: x[0])
    phys_if, phys_alias, phys_gw = (-1, "", "")
    if phys_cands:
        _, phys_if, phys_alias, phys_gw = phys_cands[0]
    tun_list = sorted(tun_ifs)
    tun_active = tun_routes > 0
    srv_ip = resolve_server_ip()
    srv_if = _get_best_if_index(srv_ip)
    return {
        "tun_active": tun_active,
        "tun_ifs": tun_list,
        "phys_if": phys_if,
        "phys_alias": phys_alias,
        "phys_gw": phys_gw,
        "server_ip": srv_ip,
        "server_bypassed": (not tun_active) or (srv_if > 0 and srv_if not in tun_list),
    }


def network_probe(force=False):
    """探测默认网关、TUN 虚拟网卡以及中控的实际出站接口。"""
    if sys.platform == "darwin":
        return _mac_network_probe()
    if sys.platform != "win32":
        return {"tun_active": False, "phys_if": -1, "phys_alias": "", "phys_gw": "", "tun_ifs": [], "server_bypassed": True}
    now = time.time()
    if not force and _NET_PROBE_CACHE["val"] is not None and (now - _NET_PROBE_CACHE["ts"]) < 10.0:
        return dict(_NET_PROBE_CACHE["val"])
    try:
        res = _win_network_probe_fast()
        _NET_PROBE_CACHE["val"] = res
        _NET_PROBE_CACHE["ts"] = now
        return dict(res)
    except Exception as e:
        log.debug("win_network_probe_fast fallback: %s", e)
    ps = r"""
$routes = Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue
$tunIfs = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
  Where-Object { $_.IPAddress -like '198.18.*' -or $_.InterfaceAlias -match 'Mihomo|Clash|Wintun|TUN|TAP|Meta' } |
  Select-Object -ExpandProperty InterfaceIndex -Unique)
$tunRoutes = @($routes | Where-Object { $_.NextHop -like '198.18.*' -or $_.InterfaceAlias -match 'Mihomo|Clash|Wintun|TUN|TAP|Meta' })
foreach ($r in $tunRoutes) { if ($tunIfs -notcontains $r.InterfaceIndex) { $tunIfs += $r.InterfaceIndex } }
$phys = $routes | Where-Object {
  $_.NextHop -ne '0.0.0.0' -and $_.NextHop -notlike '198.18.*' -and
  $_.InterfaceAlias -notmatch 'Mihomo|Clash|Wintun|TUN|TAP|WireGuard|Tailscale|ZeroTier|WSL|vEthernet|Meta'
} | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
@{
  tun_active = ($tunRoutes.Count -gt 0)
  tun_ifs = @($tunIfs)
  phys_if = $(if ($phys) { [int]$phys.InterfaceIndex } else { -1 })
  phys_alias = $(if ($phys) { [string]$phys.InterfaceAlias } else { '' })
  phys_gw = $(if ($phys) { [string]$phys.NextHop } else { '' })
} | ConvertTo-Json -Compress
"""
    d = _ps_json(ps, timeout=6) or {}
    tun_ifs = [int(x) for x in (d.get("tun_ifs") or [])]
    tun_active = bool(d.get("tun_active"))
    srv_ip = resolve_server_ip()
    srv_if = _get_best_if_index(srv_ip)
    server_bypassed = (not tun_active) or (srv_if > 0 and srv_if not in tun_ifs)
    res = {
        "tun_active": tun_active,
        "tun_ifs": tun_ifs,
        "phys_if": int(d.get("phys_if", -1)),
        "phys_alias": str(d.get("phys_alias") or ""),
        "phys_gw": str(d.get("phys_gw") or ""),
        "server_ip": srv_ip,
        "server_bypassed": server_bypassed,
    }
    _NET_PROBE_CACHE["val"] = res
    _NET_PROBE_CACHE["ts"] = now
    return dict(res)


def _ip_is_bypassed(ip_str, tun_ifs):
    if not tun_ifs:
        return True
    if sys.platform == "darwin":
        interface = _mac_route_interface(ip_str)
        return bool(interface and not interface.startswith("utun"))
    idx = _get_best_if_index(ip_str)
    return idx > 0 and idx not in tun_ifs


def _run_elevated_ps(ps_path, timeout=45):
    """以管理员权限（UAC）静默执行临时 PowerShell 脚本并等待完成。返回 (launched, exit_code)。"""
    # 使用 PowerShell Start-Process -Verb RunAs -Wait，方便准确拿到退出码并处理取消 UAC
    wrapper = (
        "$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -Wait -PassThru "
        "-ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','%s'); "
        "exit $p.ExitCode"
    ) % ps_path.replace("'", "''")
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapper],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=rdesk_base.NOWIN,
        )
        return r.returncode == 0, r.returncode, (r.stderr or r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, -2, "等待管理员授权超时"
    except Exception as e:
        return False, -1, str(e)


def apply_tun_bypass(extra_ips=None, prompt_uac=True):
    """Windows 管理员热修复：给中控服务器 IP + 对端公网 IP 添加临时 /32 物理网卡路由（ActiveStore，不改 Clash 配置）。"""
    if sys.platform == "darwin":
        return _mac_apply_tun_bypass(extra_ips, prompt_uac)
    if sys.platform != "win32":
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True}
    probe = network_probe()
    if not probe["tun_active"]:
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True, "note": "当前未开启 TUN，无需绕过"}
    if probe["phys_if"] <= 0 or not probe["phys_gw"]:
        return {"ok": False, "tun_active": True, "bypassed": False, "error": "未找到物理默认网关，无法自动绕过 TUN"}

    targets = []
    for ip in [resolve_server_ip()] + list(extra_ips or []):
        ip = str(ip or "").strip()
        if _is_valid_public_ipv4(ip) and ip not in targets:
            targets.append(ip)
    need = [ip for ip in targets if not _ip_is_bypassed(ip, probe["tun_ifs"])]
    if not need:
        _BYPASSED_IPS.update(targets)
        return {"ok": True, "tun_active": True, "bypassed": True, "already": True, "ips": targets}

    gw = probe["phys_gw"]
    if_idx = probe["phys_if"]
    lines = ["$ErrorActionPreference = 'Continue'"]
    for ip in need:
        prefix = "%s/32" % ip
        lines.append(
            "Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '%s' -ErrorAction SilentlyContinue | "
            "Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue" % prefix
        )
        lines.append(
            "New-NetRoute -AddressFamily IPv4 -DestinationPrefix '%s' -InterfaceIndex %d "
            "-NextHop '%s' -RouteMetric 1 -PolicyStore ActiveStore -ErrorAction Stop | Out-Null"
            % (prefix, if_idx, gw)
        )
    ps_code = "\r\n".join(lines) + "\r\n"

    if is_admin():
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_code],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=rdesk_base.NOWIN,
        )
        ok = r.returncode == 0
        err = (r.stderr or r.stdout or "").strip()
    elif prompt_uac:
        ps_file = os.path.join(rdesk_base.home_dir(), "tun_bypass.ps1")
        with open(ps_file, "w", encoding="utf-8") as f:
            f.write(ps_code)
        ok, _code, err = _run_elevated_ps(ps_file, timeout=45)
    else:
        return {"ok": False, "tun_active": True, "bypassed": False, "need_uac": True, "error": "需要管理员权限添加绕过路由"}

    if not ok:
        log.info("TUN 绕过热修复未执行：%s", err)
        return {"ok": False, "tun_active": True, "bypassed": False, "cancelled": True, "error": err or "未授予管理员权限"}

    still = [ip for ip in targets if not _ip_is_bypassed(ip, probe["tun_ifs"])]
    _BYPASSED_IPS.update(ip for ip in targets if ip not in still)
    # 路由切回物理网卡后，顺手刷新真实公网出口 IP 与网络探测缓存
    _PUB_CACHE["ts"] = 0.0
    _NET_PROBE_CACHE["ts"] = 0.0
    log.info("TUN 绕过热修复生效：%s -> %s (%s)", ", ".join(need), gw, probe["phys_alias"])
    return {
        "ok": len(still) == 0,
        "tun_active": True,
        "bypassed": len(still) == 0,
        "ips": targets,
        "phys_alias": probe["phys_alias"],
        "phys_gw": gw,
    }


def auto_bypass_tun_silent():
    """启动时后台静默自动绕过 TUN（仅在检测到本机开了 TUN 且中控 IP 尚未绕过时触发一次 UAC，失败/取消不再打扰）。"""
    global _AUTO_BYPASS_TRIED
    if sys.platform != "win32" or _AUTO_BYPASS_TRIED:
        return {"ok": True, "skipped": True}
    _AUTO_BYPASS_TRIED = True
    try:
        probe = network_probe()
        if not probe["tun_active"] or probe["server_bypassed"]:
            return {"ok": True, "tun_active": probe["tun_active"], "bypassed": True}
        return apply_tun_bypass(prompt_uac=True)
    except Exception as e:                                   # noqa: BLE001
        log.debug("自动绕过 TUN 失败：%s", e)
        return {"ok": False, "error": str(e)}
