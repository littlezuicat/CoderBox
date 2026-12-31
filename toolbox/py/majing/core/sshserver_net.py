# -*- coding: utf-8 -*-
"""这台电脑自己的内网地址。"""
import re
import socket
import subprocess
import sys


def _win_ip_masks():
    """直接读网卡的 (IPv4, 子网掩码前缀长度)。不走 getaddrinfo，DNS 坏了也不会卡。"""
    import ctypes
    f, n = ctypes.WinDLL("iphlpapi").GetIpAddrTable, ctypes.c_ulong(0)
    f(None, ctypes.byref(n), 0)
    n.value += 1024                                          # 两次调用之间可能多出一块网卡
    b = ctypes.create_string_buffer(n.value)
    if f(b, ctypes.byref(n), 0):
        return []
    raw = b.raw
    out = []
    for i in range(int.from_bytes(raw[:4], "little")):
        off = 4 + 24 * i
        ip = socket.inet_ntoa(raw[off:off + 4])
        mask = int.from_bytes(raw[off + 8:off + 12], "big")
        out.append((ip, bin(mask).count("1")))
    return out


def _win_ips():
    return [ip for ip, _ in _win_ip_masks()]


def local_subnets():
    """返回本机可用 IPv4 网卡的 [(ip, prefixlen), ...]，供同路由器子网校验使用。"""
    pairs = []
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True, timeout=3)
            for ip, hm in re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)\s+netmask\s+0x([0-9a-fA-F]+)", r.stdout or "", re.M):
                pairs.append((ip, bin(int(hm, 16)).count("1")))
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        try:
            r = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=2)
            for ip, pf in re.findall(r"\binet (\d+\.\d+\.\d+\.\d+)/(\d+)", r.stdout or ""):
                pairs.append((ip, int(pf)))
        except Exception:
            pass
    else:
        try:
            pairs = _win_ip_masks()
        except Exception:
            pass
    out, seen = [], set()
    for ip, pf in pairs:
        if ip.startswith(("127.", "169.254.", "0.", "198.18.", "198.19.")) or ip in seen:
            continue
        seen.add(ip)
        out.append((ip, int(pf)))
    return out


def local_ips():
    """这台电脑的 IPv4 地址（局域网 / VPN），主出口地址排第一。"""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    if sys.platform == "darwin":
        # Mac 上按主机名查自己的地址（getaddrinfo）经常要卡几十秒，更新后旧程序因此退不掉；直接读网卡
        try:
            r = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True, timeout=3)
            ips += re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", r.stdout or "", re.M)
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        # Linux 在 DNS 损坏时 getaddrinfo(hostname) 可能卡数秒；优先直接读内核网卡地址
        try:
            r = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=2)
            ips += re.findall(r"\binet (\d+\.\d+\.\d+\.\d+)/", r.stdout or "")
        except Exception:
            pass
        if not ips:
            try:
                for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                    ips.append(ai[4][0])
            except Exception:
                pass
    else:
        try:
            ips += _win_ips()
        except Exception:
            pass
    out = []
    for ip in ips:
        if ip.startswith(("127.", "169.254.", "0.", "198.18.", "198.19.")) or ip in out:      # 198.18/15 是 Clash 等工具的虚拟网卡，别人连不上
            continue
        out.append(ip)

    def rank(ip):                       # 常见局域网地址排前面，docker 之类的排最后
        a = ip.split(".")
        if ip.startswith("192.168."):
            return 0
        if a[0] == "10":
            return 1
        if a[0] == "172" and 16 <= int(a[1]) <= 31:
            return 3 if a[1] in ("17", "18") else 2
        return 4
    out.sort(key=rank)
    return out
