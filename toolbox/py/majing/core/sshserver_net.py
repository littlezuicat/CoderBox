# -*- coding: utf-8 -*-
"""这台电脑自己的内网地址。"""
import re
import socket
import subprocess
import sys


def _win_ips():
    """直接读网卡。按主机名查（getaddrinfo）在 DNS 坏了的电脑上会卡好几秒，局域网里找它的人早就不等了。"""
    import ctypes
    f, n = ctypes.WinDLL("iphlpapi").GetIpAddrTable, ctypes.c_ulong(0)
    f(None, ctypes.byref(n), 0)
    n.value += 1024                                          # 两次调用之间可能多出一块网卡
    b = ctypes.create_string_buffer(n.value)
    if f(b, ctypes.byref(n), 0):
        return []
    raw = b.raw
    return [socket.inet_ntoa(raw[4 + 24 * i:8 + 24 * i]) for i in range(int.from_bytes(raw[:4], "little"))]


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
