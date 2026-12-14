# -*- coding: utf-8 -*-
"""UPnP IGD 端口映射（2026-12-14，配合 syssshd：被控在路由器后面时，让路由器把一个外侧端口转到本机系统 sshd）。

· 发现：每块内网网卡各发一次 SSDP M-SEARCH（源地址绑在网卡 IP 上 —— 开着 Clash/Mihomo TUN 时私网地址也会被路由进 TUN，
  不绑就收不到路由器的回应）；拿到 igd.xml 里的 WANIPConnection / WANPPPConnection 控制地址。
· 只读：GetExternalIPAddress、GetSpecificPortMappingEntry；写：AddPortMapping、DeletePortMapping。
  UPnP 不需要路由器后台密码（路由器开着 UPnP 时，局域网里的程序都能这样加映射）。
· 安全：只映射到“本机”这个内网 IP；路由器外侧地址不是内网地址（10/172.16/192.168）时不映射——那等于把 sshd 暴露到公网。
"""
import http.client
import ipaddress
import logging
import re
import socket
import time
from urllib.parse import urljoin, urlparse

log = logging.getLogger("majing.upnp")

_SERVICES = ("urn:schemas-upnp-org:service:WANIPConnection:2", "urn:schemas-upnp-org:service:WANIPConnection:1",
             "urn:schemas-upnp-org:service:WANPPPConnection:1")
DESC_PREFIX = "Majing sshd "


class UpnpError(Exception):
    def __init__(self, msg, code=0):
        super().__init__(msg)
        self.code = code


def is_private(ip):
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return False
    return any(a in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class Gateway:
    def __init__(self, local_ip, location, control, service):
        self.local_ip, self.location, self.control, self.service = local_ip, location, control, service
        u = urlparse(control)
        self.host, self.port, self.path = u.hostname, u.port or 80, (u.path or "/") + (("?" + u.query) if u.query else "")

    def __repr__(self):
        return "<Gateway %s via %s>" % (self.host, self.local_ip)

    def _soap(self, action, args=(), timeout=4.0):
        body = "".join("<%s>%s</%s>" % (k, _esc(v), k) for k, v in args)
        env = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
               's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:%s xmlns:u="%s">%s</u:%s>'
               '</s:Body></s:Envelope>' % (action, self.service, body, action))
        c = http.client.HTTPConnection(self.host, self.port, timeout=timeout, source_address=(self.local_ip, 0))
        try:
            c.request("POST", self.path, env.encode("utf-8"), {
                "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": '"%s#%s"' % (self.service, action)})
            r = c.getresponse()
            data = r.read(65536).decode("utf-8", "replace")
        finally:
            c.close()
        if r.status != 200:
            m = re.search(r"<errorCode>(\d+)</errorCode>", data)
            d = re.search(r"<errorDescription>(.*?)</errorDescription>", data)
            raise UpnpError("%s 失败：%s" % (action, d.group(1) if d else "HTTP %d" % r.status), int(m.group(1)) if m else r.status)
        return data

    @staticmethod
    def _get(xml, tag):
        m = re.search(r"<%s>(.*?)</%s>" % (tag, tag), xml, re.S)
        return _unesc(m.group(1).strip()) if m else ""

    def external_ip(self):
        return self._get(self._soap("GetExternalIPAddress"), "NewExternalIPAddress")

    def get_mapping(self, ext_port, proto="TCP"):
        """查某个外侧端口的映射；没有返回 None。"""
        try:
            x = self._soap("GetSpecificPortMappingEntry", (("NewRemoteHost", ""), ("NewExternalPort", ext_port), ("NewProtocol", proto)))
        except UpnpError as e:
            if e.code in (714, 402, 500, 501, 713):              # NoSuchEntryInArray 等：没有这条
                return None
            raise
        return {"client": self._get(x, "NewInternalClient"), "port": int(self._get(x, "NewInternalPort") or 0),
                "desc": self._get(x, "NewPortMappingDescription"), "enabled": self._get(x, "NewEnabled") not in ("0", "false")}

    def add_mapping(self, ext_port, int_port, desc, lease=0, proto="TCP"):
        self._soap("AddPortMapping", (("NewRemoteHost", ""), ("NewExternalPort", ext_port), ("NewProtocol", proto),
                                       ("NewInternalPort", int_port), ("NewInternalClient", self.local_ip), ("NewEnabled", 1),
                                       ("NewPortMappingDescription", desc), ("NewLeaseDuration", lease)))

    def delete_mapping(self, ext_port, proto="TCP"):
        self._soap("DeletePortMapping", (("NewRemoteHost", ""), ("NewExternalPort", ext_port), ("NewProtocol", proto)))


def _esc(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _unesc(v):
    return v.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")


def _http_get(url, local_ip, timeout=4.0):
    u = urlparse(url)
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout, source_address=(local_ip, 0))
    try:
        c.request("GET", (u.path or "/") + (("?" + u.query) if u.query else ""))
        r = c.getresponse()
        return r.read(262144).decode("utf-8", "replace")
    finally:
        c.close()


def discover(local_ips, timeout=2.5):
    """在给定的本机内网 IP 上找 UPnP 路由器，返回第一个能用的 Gateway；找不到返回 None。"""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
    socks = []
    for ip in local_ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.bind((ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            s.setblocking(False)
            s.sendto(msg, ("239.255.255.250", 1900))
            socks.append((ip, s))
        except OSError as e:
            log.debug("SSDP 在 %s 上发不出去：%s", ip, e)
    found = []                                                   # (local_ip, location)
    end = time.time() + timeout
    import select
    try:
        while time.time() < end and socks:
            r, _, _ = select.select([s for _, s in socks], [], [], max(0.05, end - time.time()))
            for s in r:
                ip = next(i for i, x in socks if x is s)
                try:
                    d, _addr = s.recvfrom(4096)
                except OSError:
                    continue
                m = re.search(rb"(?im)^location:\s*(\S+)", d)
                if m:
                    loc = m.group(1).decode("ascii", "replace")
                    if (ip, loc) not in found:
                        found.append((ip, loc))
    finally:
        for _, s in socks:
            s.close()
    for ip, loc in found:
        try:
            x = _http_get(loc, ip)
        except Exception as e:                                   # noqa: BLE001
            log.debug("读路由器设备描述 %s 失败：%s", loc, e)
            continue
        mb = re.search(r"<URLBase>(.*?)</URLBase>", x, re.S)
        base = mb.group(1).strip() if mb and mb.group(1).strip() else loc
        for st in _SERVICES:
            i = x.find(st)
            if i < 0:
                continue
            m = re.search(r"<controlURL>(.*?)</controlURL>", x[i:], re.S)
            if not m:
                continue
            gw = Gateway(ip, loc, urljoin(base, m.group(1).strip()), st)
            log.info("找到 UPnP 路由器 %s（%s）", gw.host, st.rsplit(":", 2)[-2])
            return gw
    return None


def ensure_mapping(gw, int_port, tag, prefer_port, tries=12):
    """让路由器把一个外侧 TCP 端口映射到本机 int_port，返回 (外侧IP, 外侧端口)。
    tag 写进映射说明（“Majing sshd <设备ID>”），据此认出“自己以前加的”（本机内网 IP 变了也能接着用同一个外侧端口）。"""
    ext_ip = gw.external_ip()
    if not is_private(ext_ip):
        raise UpnpError("路由器外侧是公网地址（%s），为了安全不做映射。" % (ext_ip or "未知"))
    desc = DESC_PREFIX + tag
    port = prefer_port
    last = None
    for _ in range(tries):
        cur = gw.get_mapping(port)
        if cur and cur["client"] == gw.local_ip and cur["port"] == int_port:
            return ext_ip, port                                   # 已经是我们的映射
        if cur and cur["desc"] != desc:
            port = 20000 + (port - 20000 + 7919) % 40000          # 被别的设备/程序占了：换一个
            continue
        if cur:                                                  # 自己以前加的，但内网 IP/端口变了：先删再加
            try:
                gw.delete_mapping(port)
            except UpnpError:
                pass
        for lease in (0, 7 * 86400):                             # 0 = 不过期；有的路由器只收有限租期
            try:
                gw.add_mapping(port, int_port, desc, lease)
                log.info("UPnP 映射已加：%s:%d → %s:%d（租期 %s）", ext_ip, port, gw.local_ip, int_port, lease or "不过期")
                return ext_ip, port
            except UpnpError as e:
                last = e
                if e.code == 718:                                # ConflictInMappingEntry
                    break
        port = 20000 + (port - 20000 + 7919) % 40000
    raise UpnpError("路由器不接受端口映射：%s" % (last or "外侧端口都被占了"))


def remove_mapping(gw, ext_port, tag):
    """只删自己加的那条（说明对得上才删）。"""
    cur = gw.get_mapping(ext_port)
    if cur and cur["desc"] == DESC_PREFIX + tag:
        gw.delete_mapping(ext_port)
        return True
    return False
