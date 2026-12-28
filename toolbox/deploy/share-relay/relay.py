#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""码境工具箱「共享本机 SSH」的公网中转（跑在 code.zuicat.cn 背后的服务器上，只监听 127.0.0.1，由 SakuraFrp 的 TCP 隧道对外）。

分工（2026-12 简化版：用户 ID / 用户名直连 + 弹窗授权，无需共享密码）：
  · 被控端（设备）不要求登录码境账号：以用户名 `_device` + 本机持久化 Ed25519 主机密钥做公钥认证上线，
    中转由公钥指纹推导出固定 9 位数字用户 ID（如 `482910374`，重启不变、不可冒充；同时兼容旧版 `d`+8位十六进制）。
    `tcpip-forward` 时上报本次共享的内部随机 secret，以及可选的码境登录凭证（`j:{"s":secret,"t":token}`）：
    若被控端也登录了码境账号，中转核实后同时把该码境用户名登记到同一条隧道上，主控用「用户 ID」或「用户名」均可连到这台电脑。
  · 主控端（访客）必须登录码境账号：
    1) 无密码授权连接：工具箱/CLI 发送 `\\x00cl2\\x00<token>`（主动请求，未授权时在被控端弹窗显示主控用户名和头像等待点击允许）
       或 `\\x00cl2c\\x00<token>`（静默检查，仅已授权放行、不弹窗）。中转先去 code.zuicat.cn/api/auth/me 真实核对主控的
       uid / username / display_name / avatar_url，再带本次 secret 与已核实的身份信息发给被控端决定是否放行。
    2) 配置密钥后免密连接：主控先以 `_bindkey`（公钥签名认证后 exec `bind <token>`）把自己的 SSH 公钥绑定到码境账号
       （存 /var/lib/tb-relay/bound_keys.json）；此后工具箱、原生 ssh、VS Code、Claude 用该密钥连 `<ID或用户名>@code.zuicat.cn`
       时，中转验完私钥签名和账号绑定，带 `secret + uid + 公钥` 交给被控端核对“是否已授权且公钥有效”，通过即放行。
    3) 兼容旧版 `\\x00cl1\\x00<token>\\x00<password>` 密码连接。
  · 端到端加密（v2，2026-12-24 起的工具箱）：设备登记时报 `j:{"v":2}`，不给 secret，上面几条旧路对它一律不通。
    主控用自己的公钥以 `_dial` 登录（不用账号），开 direct-tcpip 到 `<设备ID>:1`，中转把字节原样搬到设备那条通道上。
    里面是两台电脑直接协商的 SSH，这里看不到内容，放不放行也由设备自己定。旧版全部更新后，上面几条连同账号核对都可以删。

防攻击（2026-12-24）：每台电脑的完整公钥第一次上线时记下来（device_keys.txt），之后同一个 ID 只认那把，见 KeyPins；
总连接数、没登录的连接数、单个 IP 的连接数都有上限，老是登录失败的 IP 封一阵，见 Gate。

环境变量：LISTEN_HOST(127.0.0.1) LISTEN_PORT(22302) DATA_DIR(/var/lib/tb-relay) AUTH_ME_URL(https://code.zuicat.cn/api/auth/me)
PROXY_PROTOCOL=1：隧道会先发一段 PROXY 头说明真实 IP，没有这段的连接一律不接。隧道没开的时候别设，否则谁都连不上；
隧道开了却没设也连不上。所以两边要一起切。
"""
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import struct
import threading
import time
from urllib import request as urlreq
from urllib.error import HTTPError, URLError

import paramiko
from paramiko.common import cMSG_USERAUTH_BANNER

HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
PORT = int(os.environ.get("LISTEN_PORT", "22302"))
DATA = os.environ.get("DATA_DIR", "/var/lib/tb-relay")
AUTH = os.environ.get("AUTH_ME_URL", "https://code.zuicat.cn/api/auth/me")
AUTH_ORIGIN = os.environ.get("AUTH_ORIGIN") or (AUTH.split("/api/")[0] if "/api/" in AUTH else "https://code.zuicat.cn")
COOKIE = "coderland_session"
TOKEN_PREFIX = "\x00cl1\x00"        # 旧版：带共享密码
TOKEN_ASK_PREFIX = "\x00cl2\x00"    # 新版：无密码，未授权时弹窗请求被控端点击允许
TOKEN_CHK_PREFIX = "\x00cl2c\x00"   # 新版：无密码静默检查，仅已授权放行、不弹窗
TOKEN_ASK_PW_PREFIX = "\x00cl2p\x00"  # 新版：带可选长期/临时密码（无需弹窗确认）
IDLE_NEW, IDLE_TRIED = 20, 60          # 连上后这么久没有登录动作就断；试过一次的宽一些，可能在输密钥口令
RATE_LOCK_SECS = 60                 # 连续失败限流时长（秒）
ID_LIKE = re.compile(r"^(\d{9}|d[0-9a-f]{8})$")      # 长得像设备 ID 的用户名不登记成别名，否则能顶掉别人的电脑
PROXY = os.environ.get("PROXY_PROTOCOL") == "1"
REJECT_LEGACY = os.environ.get("REJECT_LEGACY", "1") != "0"      # 拦截 v1 旧版客户端：中转提示去官网更新（更新后即支持自动更新）
OLD_CLIENT_MSG = (
    "你的码境工具箱版本太旧啦，已经跟不上新中转的步伐了～"
    "求求你去官网 https://www.zuicat.cn/download/ 更新一下吧🥺 "
    "这次更新之后就自带自动更新啦，以后点一下就行，再也不用手动折腾重装了！"
)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
log = logging.getLogger("tb-relay")

DEVICES = {}                  # 用户ID / 旧设备码 / 码境用户名(小写) -> {"t": Transport, "since": 时间, "dev_id": 主ID, "uid": 标识, "secret": 内部秘钥}
DLOCK = threading.Lock()
# 只在内存里保留随机的三位路由和在线通道，不接收完整分享码，不写入设备登记表或日志。
OFFER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
OFFERS = {}  # prefix -> (device, channel, deadline)，与 DEVICES 共用 DLOCK
OFFER_CHANNEL = "host-offer-v1@majing"
OFFER_SECS = 3600  # 分享码有效一小时，和工具箱的 hosttransfer.CODE_TTL 一致


def _drop_offer(route):
    with DLOCK:
        item = OFFERS.pop(route, None)
    if item:
        _close_quiet(item[1])


def _register_offer(iface, chan):
    with DLOCK:
        dev = DEVICES.get(iface.cuser)
        if not dev or dev["t"] is not iface.transport or dev["ver"] != 2:
            return None
        for _ in range(32):
            route = "".join(secrets.choice(OFFER_ALPHABET) for _ in range(3))
            if route not in OFFERS:
                OFFERS[route] = (dev, chan, time.monotonic() + OFFER_SECS)
                return route
    return None


def _device_loop(iface, t):
    # 用独立通道登记，避免和共享隧道的保活请求串线。每台在线设备最多一个有效路由。
    start = time.monotonic()
    route = None
    try:
        while t.is_active() and (iface.aliases or time.monotonic() - start < 30):
            chan = t.accept(1)
            if route:
                with DLOCK:
                    _, offer, deadline = OFFERS[route]
                if chan is not None or offer.closed or time.monotonic() >= deadline:
                    _drop_offer(route)
                    route = None
            if chan is not None:
                route = _register_offer(iface, chan)
                if not route:
                    _close_quiet(chan)
                    continue
                try:
                    chan.settimeout(3)
                    chan.sendall(route.encode("ascii"))
                except Exception:
                    _drop_offer(route)
                    route = None
    finally:
        if route:
            _drop_offer(route)
        with DLOCK:
            for k in iface.aliases or [iface.cuser]:
                if DEVICES.get(k, {}).get("t") is t:
                    DEVICES.pop(k, None)



CACHE = {}                    # 凭证哈希 -> (过期时间, uid, username, name, avatar)
FAILS = {}                    # (访客uid或目标) -> (次数, 解锁时间)
BOUND_KEYS = {}               # "<key_type> <base64>" -> {"uid": uid, "username": uname, "name": display_name, "avatar": avatar_url, "ts": 时间}
KLOCK = threading.Lock()
# v2 拨号，一分钟里最多几次。公钥谁都能随手造，所以真正管用的是按来源 IP 算的那两个；共享网络的一个出口后面有很多人，别调太小。
# DIAL_DEV 是整台设备的合计，只当保险：要远大于 DIAL_IP_DEV，不然一个人就能把别人的份用光，正常的人连不进来（2026-12-24 查到）
DIAL_KEY, DIAL_IP_DEV, DIAL_IP, DIAL_DEV = 60, 240, 600, 3000
DIALS = {}                    # ("key", 公钥) / ("ipdev", IP, 设备) / ("ip", IP) / ("dev", 设备) -> 最近一分钟的拨号时间


def _allow(limits):
    """limits：{名目: 上限}。都没满才放行，各记一次；有一个满了就都不记，被拒的不占别人的份。"""
    now = time.time()
    with KLOCK:
        for old in [x for x, ts in DIALS.items() if now - ts[-1] > 60]:
            DIALS.pop(old)
        got = {k: [x for x in DIALS.get(k, []) if now - x < 60] for k in limits}
        if any(len(got[k]) >= n for k, n in limits.items()):
            return False
        for k, ts in got.items():
            DIALS[k] = ts + [now]
        return True


class KeyPins:
    """设备 ID -> 完整公钥指纹，先到先得。ID 只有 9 位数字，多试几亿把密钥就能撞出别人的 ID，所以不能只看 ID。
    只往文件末尾加，一行一个；同一个 ID 有好几行时认第一行。"""
    MAX = 200000                                        # 文件封顶约 15 MB：谁都能上线，不能让人灌满硬盘

    def __init__(self):
        self.known, self.lock = {}, threading.Lock()

    @staticmethod
    def path():
        return os.path.join(DATA, "device_keys.txt")

    def load(self):
        """读不出来就抛异常、不启动：当成空的话，谁先来谁就占了别人的 ID。"""
        self.known = {}
        if not os.path.exists(self.path()):
            return
        with open(self.path(), encoding="ascii") as f:
            for line in f:
                p = line.split()
                if len(p) == 2 and len(p[1]) == 64:
                    self.known.setdefault(p[0], p[1])
        with open(self.path(), "rb+") as f:             # 上次写到一半断电的话补个换行，别和下一条粘在一起
            if f.seek(0, 2) and (f.seek(-1, 2), f.read(1))[1] != b"\n":
                f.write(b"\n")

    def ok(self, dev_id, fp):
        with self.lock:
            old = self.known.get(dev_id)
            if old is not None:
                return old == fp
            if len(self.known) >= self.MAX:
                return False
            with open(self.path(), "a", encoding="ascii") as f:
                f.write("%s %s\n" % (dev_id, fp))
                f.flush()
                os.fsync(f.fileno())
            self.known[dev_id] = fp
            return True


PINS = KeyPins()


class Gate:
    """连接名额。IP 不知道时（ip=""，隧道没带过来）只看总数。"""
    TOTAL = int(os.environ.get("MAX_CONN", "3000"))     # 全部连接，占满约 1 GB 内存
    PRE = int(os.environ.get("MAX_PREAUTH", "150"))     # 还没登录的；满了先关最早的那条，正常登录一两秒就过去了
    IP_TOTAL = int(os.environ.get("MAX_CONN_PER_IP", "150"))      # 一个共享出口后面可能有很多人，放宽
    IP_PRE = int(os.environ.get("MAX_PREAUTH_PER_IP", "30"))
    BAD, BAD_SECS, BAN_SECS = int(os.environ.get("BAN_AFTER", "120")), 300, 600      # 5 分钟里这么多条连接没登录成功，封 10 分钟；已经连着的不动

    def __init__(self):
        self.lock = threading.Lock()
        self.conns, self.pre, self.ips, self.bad, self.bans = set(), {}, {}, {}, {}

    def enter(self, c):
        """c.ip、c.close()、c.busy。放行返回 True。"""
        now, old = time.time(), None
        with self.lock:
            if c.ip and self.bans.get(c.ip, 0) > now:
                return False
            tot, pre = self.ips.get(c.ip, (0, 0))
            if len(self.conns) >= self.TOTAL or (c.ip and (tot >= self.IP_TOTAL or pre >= self.IP_PRE)):
                return False
            if len(self.pre) >= self.PRE:
                old = next((x for x in self.pre if not x.busy), None)      # 正等对方点「允许」的不关
                if old is None:
                    return False
                self._drop_pre(old)
            self.conns.add(c)
            self.pre[c] = now
            if c.ip:
                self.ips[c.ip] = (tot + 1, self.ips.get(c.ip, (0, 0))[1] + 1)
        if old is not None:
            old.close()
        return True

    def _drop_pre(self, c):
        if self.pre.pop(c, None) is not None and c.ip in self.ips:
            t, p = self.ips[c.ip]
            self.ips[c.ip] = (t, max(0, p - 1))

    def authed(self, c):
        with self.lock:
            self._drop_pre(c)

    def leave(self, c, ok):
        now = time.time()
        with self.lock:
            self._drop_pre(c)
            if c not in self.conns:
                return
            self.conns.discard(c)
            if not c.ip:
                return
            t, p = self.ips.get(c.ip, (1, 0))
            if t <= 1:
                self.ips.pop(c.ip, None)
            else:
                self.ips[c.ip] = (t - 1, p)
            if ok:
                return
            if len(self.bad) > 5000 or len(self.bans) > 5000:
                self.bad = {k: v for k, v in self.bad.items() if v[1] > now}
                self.bans = {k: v for k, v in self.bans.items() if v > now}
            n, end = self.bad.get(c.ip, (0, 0))
            n, end = (n + 1, end) if end > now else (1, now + self.BAD_SECS)
            self.bad[c.ip] = (n, end)
            if n >= self.BAD:
                self.bad.pop(c.ip, None)
                self.bans[c.ip] = now + self.BAN_SECS
                log.warning("%s 五分钟内 %d 次没登录成功，封 %d 分钟", c.ip, n, self.BAN_SECS // 60)


GATE = Gate()


def _exact(s, n):
    b = b""
    while len(b) < n:
        d = s.recv(n - len(b))
        if not d:
            raise ConnectionError("没发完就断了")
        b += d
    return b


def read_proxy(s):
    """读隧道加在最前面的 PROXY 头（v1 文字、v2 二进制都认），返回来源 IP；IPv6 按 /64 算一家。不对就抛异常。"""
    s.settimeout(5)
    head = _exact(s, 12)
    if head == b"\r\n\r\n\x00\r\nQUIT\n":
        cmd, fam, n = struct.unpack("!BBH", _exact(s, 4))
        if cmd >> 4 != 2 or n > 2048:
            raise ValueError("PROXY v2 头不对")
        body, fam = _exact(s, n), fam >> 4
        if cmd & 15 == 0:
            ip = ""                                     # 隧道自己的探活
        elif fam in (1, 2):
            ip = str(ipaddress.ip_address(body[:4 if fam == 1 else 16]))
        else:
            raise ValueError("PROXY v2 头里没有 IP")
    elif head.startswith(b"PROXY "):
        while not head.endswith(b"\r\n"):
            if len(head) > 107:
                raise ValueError("PROXY v1 头太长")
            head += _exact(s, 1)
        p = head.decode("ascii").split()
        ip = str(ipaddress.ip_address(p[2])) if p[1] in ("TCP4", "TCP6") else ""
    else:
        raise ValueError("没有 PROXY 头")
    s.settimeout(None)
    if ip:
        a = ipaddress.ip_address(ip)
        a = getattr(a, "ipv4_mapped", None) or a
        ip = str(a) if a.version == 4 else str(ipaddress.ip_network((a, 64), strict=False))
    return ip


def device_id_of(key):
    """由设备 SSH 公钥推导出的固定 9 位数字用户 ID（100000000–999999999），客户端与中转公式一致。"""
    n = int.from_bytes(hashlib.sha256(key.asbytes()).digest()[:8], "big")
    return str(100_000_000 + (n % 900_000_000))


def legacy_device_id_of(key):
    """兼容旧版设备码（d + 8 位小写十六进制）。"""
    return "d" + hashlib.sha256(key.asbytes()).hexdigest()[:8]


def key_blob_str(key):
    return "%s %s" % (key.get_name(), key.get_base64())


def _keys_path():
    return os.path.join(DATA, "bound_keys.json")


def _load_bound_keys():
    global BOUND_KEYS
    try:
        with open(_keys_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            BOUND_KEYS = d
    except FileNotFoundError:
        BOUND_KEYS = {}
    except Exception as e:                              # noqa: BLE001
        log.warning("读取 bound_keys.json 失败：%s", e)


def _save_bound_keys_locked():
    os.makedirs(DATA, exist_ok=True)
    p = _keys_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(BOUND_KEYS, f, ensure_ascii=False)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def bind_key(key_str, uid, uname, name="", avatar=""):
    with KLOCK:
        BOUND_KEYS[key_str] = {
            "uid": uid, "username": uname, "name": name or uname, "avatar": avatar or "",
            "ts": int(time.time()),
        }
        _save_bound_keys_locked()


def unbind_key(key_str):
    with KLOCK:
        if BOUND_KEYS.pop(key_str, None) is not None:
            _save_bound_keys_locked()


def lookup_bound_key(key_str):
    with KLOCK:
        v = BOUND_KEYS.get(key_str)
        return dict(v) if v else None


def who(token):
    """核对码境凭证，返回 (uid, username, name, avatar)；无效返回 None；码境连不上抛 RuntimeError。"""
    if not token:
        return None
    h = hashlib.sha256(token.encode()).hexdigest()
    hit = CACHE.get(h)
    if hit and hit[0] > time.time():
        return hit[1], hit[2], hit[3], hit[4]
    req = urlreq.Request(AUTH, headers={"Cookie": "%s=%s" % (COOKIE, token), "Accept": "application/json",
                                        "Origin": "https://code.zuicat.cn", "User-Agent": "MajingToolbox-share-relay"})
    try:
        with urlreq.urlopen(req, timeout=8) as r:
            u = (json.loads(r.read().decode("utf-8")).get("user") or {})
    except HTTPError as e:
        if e.code in (401, 403):
            return None
        raise RuntimeError("auth http %d" % e.code)
    except (URLError, ValueError, OSError):
        raise RuntimeError("auth unreachable")
    uname = str(u.get("username") or "").strip()
    uid = str(u.get("id") or uname)
    name = str(u.get("display_name") or uname).strip()
    av = str(u.get("avatar_url") or "").strip()
    if av.startswith("/"):
        av = AUTH_ORIGIN.rstrip("/") + av
    if not uname:
        return None
    if len(CACHE) > 500:
        CACHE.clear()
    CACHE[h] = (time.time() + 60, uid, uname, name, av)
    return uid, uname, name, av


def _host_key():
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, "host_ed25519")
    if not os.path.exists(path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        k = ed25519.Ed25519PrivateKey.generate()
        with open(path, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        os.chmod(path, 0o600)
    return paramiko.PKey.from_path(path)


def _pipe(src_recv, dst_send, on_eof=None):
    try:
        while True:
            d = src_recv(32768)
            if not d:
                break
            dst_send(d)
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        if on_eof:
            try:
                on_eof()
            except Exception:                           # noqa: BLE001
                pass


class Transport(paramiko.Transport):
    """先把“命令已接受”发出去，再开始干活。命令太快的话，结果和关通道会抢在前面到，对方就报 Channel closed（2026-12-24 抓到）。"""

    def after_reply(self, fn):
        """只在处理请求的回调里用：等这个请求的答复发出去后，另起线程跑 fn。"""
        todo = [fn]

        def go():
            try:
                f = todo.pop()
            except IndexError:
                return
            threading.Thread(target=f, daemon=True).start()
        self._tb_next = go
        t = threading.Timer(0.5, go)                         # 对方没要答复的话，不会有“发出去”这一步
        t.daemon = True
        t.start()

    def _send_user_message(self, data):
        super()._send_user_message(data)
        if threading.current_thread() is self:
            go = self.__dict__.pop("_tb_next", None)
            if go:
                go()


class Session:
    """一个访客 session 通道 ↔ 设备上对应的 session 通道。"""

    def __init__(self, chan, up_tr):
        self.chan, self.up_tr = chan, up_tr
        self.pty = None
        self.up = None
        self.started = False

    def open_up(self):
        self.up = self.up_tr.open_session(timeout=15)
        if self.pty:
            term, w, h, pw, ph = self.pty
            self.up.get_pty(term, w, h, pw, ph)

    def start(self, how):
        """how: 对上游通道做的启动动作（invoke_shell / exec_command / invoke_subsystem），然后开始双向搬运。"""
        how(self.up)
        self.started = True
        self.chan.get_transport().after_reply(self._carry)

    def _carry(self):
        up, chan = self.up, self.chan
        threading.Thread(target=_pipe, args=(chan.recv, up.sendall, lambda: up.shutdown_write()), daemon=True).start()
        err = threading.Thread(target=_pipe, args=(up.recv_stderr, chan.sendall_stderr), daemon=True)
        err.start()

        def out():
            _pipe(up.recv, chan.sendall)
            err.join(5)                                     # 等报错也转发完再关通道，不然约有一成的命令会丢掉报错文字
            try:
                code = up.recv_exit_status()
                chan.send_exit_status(code if code >= 0 else 0)
            except Exception:                           # noqa: BLE001
                pass
            for c in (chan, up):
                try:
                    c.close()
                except Exception:                       # noqa: BLE001
                    pass
        threading.Thread(target=out, daemon=True).start()


def _close_quiet(x):
    if x is not None:
        try:
            x.close()
        except Exception:                               # noqa: BLE001
            pass


class Iface(paramiko.ServerInterface):
    def __init__(self, addr):
        self.addr = addr
        self.transport = None
        self.role = None                                # "device" / "visitor" / "bindkey"
        self.cuser = ""                                 # 设备主标识：9 位数字用户 ID（或旧版码境用户名）
        self.legacy_id = ""                             # 兼容旧版设备码 d + 8hex
        self.aliases = []                               # 本条设备连接在 DEVICES 里登记的全部键
        self.uid = ""
        self.fp = ""                                    # 设备完整公钥的指纹
        self.ip = addr if isinstance(addr, str) else ""
        self.busy = 0                                   # 正在核对身份（可能在等对方点「允许」）
        self.last, self.tried = time.time(), False      # 上一次登录动作的时间
        self.bind_key_str = ""                          # _bindkey/_unbindkey：经签名验证的客户端公钥
        self.up_tr = None                               # 访客：连到设备的上游 Transport
        self._pk_up_key = None                          # (target, key_str)：复用探测阶段已建好的上游连接，避免 OpenSSH 两阶段探测重复建连
        self.sessions = {}                              # chanid -> Session
        self.direct = {}                                # chanid -> (目标主机, 端口)

    def close(self):
        _close_quiet(self.transport)

    # ---- 认证
    def get_allowed_auths(self, username):
        u = (username or "").strip()
        if u in ("_bindkey", "_unbindkey", "_dial"):
            return "publickey"
        return "publickey,password"

    def check_auth_publickey(self, username, key):
        return self._timed(self._check_publickey, username, key)

    def check_auth_password(self, username, password):
        return self._timed(self._check_password, username, password)

    def _timed(self, fn, *a):
        self.busy += 1
        try:
            return fn(*a)
        finally:
            self.busy -= 1
            self.last, self.tried = time.time(), True

    def _check_publickey(self, username, key):
        username = (username or "").strip()
        try:
            if username == "_device":
                dev_id = device_id_of(key)
                self.role, self.cuser, self.uid = "device", dev_id, dev_id
                self.legacy_id = legacy_device_id_of(key)
                self.fp = hashlib.sha256(key.asbytes()).hexdigest()
                return paramiko.AUTH_SUCCESSFUL
            if username in ("_bindkey", "_unbindkey"):
                if REJECT_LEGACY:
                    self._send_banner(OLD_CLIENT_MSG)
                    log.info("拒绝旧版公钥绑定请求（提示更新）：%s", self.ip or "未知 IP")
                    return paramiko.AUTH_FAILED
                self.role = "bindkey"
                self.bind_key_str = key_blob_str(key)
                return paramiko.AUTH_SUCCESSFUL
            if username == "_dial":
                self.role, self.uid = "dial", hashlib.sha256(key.asbytes()).hexdigest()[:16]
                return paramiko.AUTH_SUCCESSFUL
            if REJECT_LEGACY:
                self._send_banner(OLD_CLIENT_MSG)
                log.info("拒绝旧版访客公钥连接（提示更新）：%s -> %s", self.ip or "未知 IP", username)
                return paramiko.AUTH_FAILED
            return self._auth_visitor_key(username.lower(), key)
        except Exception as e:                          # noqa: BLE001
            log.warning("公钥认证出错：%s: %s", type(e).__name__, e)
            return paramiko.AUTH_FAILED

    def _check_password(self, username, password):
        username = (username or "").strip()
        try:
            if username == "_device":
                if REJECT_LEGACY:
                    self._send_banner(OLD_CLIENT_MSG)
                    log.info("拒绝旧版密码被控端（提示更新）：%s", self.ip or "未知 IP")
                    return paramiko.AUTH_FAILED
                return self._auth_device_legacy(password)
            if username in ("_bindkey", "_unbindkey", "_dial"):
                return paramiko.AUTH_FAILED
            if REJECT_LEGACY:
                self._send_banner(OLD_CLIENT_MSG)
                log.info("拒绝旧版密码访客（提示更新）：%s -> %s", self.ip or "未知 IP", username)
                return paramiko.AUTH_FAILED
            return self._auth_visitor_password(username.lower(), password)
        except Exception as e:                          # noqa: BLE001
            log.warning("密码认证出错：%s: %s", type(e).__name__, e)
            return paramiko.AUTH_FAILED

    def _auth_device_legacy(self, token):
        """兼容旧版工具箱被控端（用码境登录凭证上线），升级后自动切到公钥无账号上线。"""
        r = who(token)
        if not r:
            time.sleep(1)
            return paramiko.AUTH_FAILED
        if not NAME_RE.match(r[1]) or ID_LIKE.match(r[1].lower()):
            log.info("拒绝旧版设备：用户名不是英文 %r", r[1])
            return paramiko.AUTH_FAILED
        self.role, self.cuser, self.uid = "device", r[1].lower(), r[0]
        return paramiko.AUTH_SUCCESSFUL

    def _send_banner(self, text):
        """认证阶段向客户端发 SSH_MSG_USERAUTH_BANNER（工具箱和原生 ssh 均能收到限流/提示文案）。"""
        tr = self.transport
        if tr is None or not tr.is_active():
            return
        try:
            m = paramiko.Message()
            m.add_byte(cMSG_USERAUTH_BANNER)
            m.add_string(text if text.endswith("\n") else (text + "\n"))
            m.add_string("zh-CN")
            tr._send_message(m)
        except Exception:                               # noqa: BLE001
            pass

    def _fail_remaining(self, key, limit=8):
        """若已触发限流，返回剩余解封秒数（向上取整，至少 1 秒）；未限流返回 0。"""
        n, until = FAILS.get(key, (0, 0))
        rem = until - time.time()
        if n >= limit and rem > 0:
            return max(1, int(rem + 0.999))
        return 0

    def _note_fail(self, key, limit=8, lock_secs=RATE_LOCK_SECS, sleep_sec=1.0):
        """记录一次失败；若本次刚好达到限流阈值返回解封秒数，否则返回 0。"""
        now = time.time()
        n, until = FAILS.get(key, (0, 0))
        new_n = (n + 1) if until > now else 1
        if len(FAILS) > 5000:                           # 键里有对方随便填的目标名，不能越攒越多
            for k in [k for k, v in list(FAILS.items()) if v[1] <= now]:
                FAILS.pop(k, None)
            if len(FAILS) > 20000:
                FAILS.clear()
        FAILS[key] = (new_n, now + lock_secs)
        if sleep_sec:
            time.sleep(sleep_sec)
        return lock_secs if new_n >= limit else 0

    def _auth_visitor_ask(self, target, token, ask, unattended_pw=""):
        """新版无密码/带密码连接：核对主控码境凭证（拿到真实用户名与头像）→ 交给被控端判断是否已授权、验密或弹窗请求允许。"""
        r = who(token)
        if not r:
            log.info("拒绝无效码境凭证访客 -> %s", target)
            time.sleep(0.5)
            return paramiko.AUTH_FAILED
        v_uid, v_uname, v_name, v_avatar = r
        with DLOCK:
            dev = DEVICES.get(target)
        if not dev:
            return paramiko.AUTH_FAILED
        tr = dev.get("t")
        secret = dev.get("secret", "")
        dev_id = dev.get("dev_id") or target
        if tr is None or not tr.is_active() or not secret:
            return paramiko.AUTH_FAILED
        rate_key = ("ask", v_uid, dev_id)
        if ask:
            rem = self._fail_remaining(rate_key, limit=5)
            if rem > 0:
                log.info("访客 %s 向 %s 请求授权过于频繁，暂时限流（剩余 %d 秒）", v_uname, dev_id, rem)
                self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % rem)
                time.sleep(0.5)
                return paramiko.AUTH_FAILED
        ok = False
        up = None
        payload = secret + "\n" + json.dumps(
            {"uid": v_uid, "username": v_uname, "name": v_name, "avatar": v_avatar, "ask": bool(ask), "pw": unattended_pw or ""},
            ensure_ascii=False,
        )
        try:
            ch = tr.open_forwarded_tcpip_channel(("127.0.0.1", 0), ("127.0.0.1", 0))
            up = paramiko.Transport(ch)
            up.auth_timeout = 15 if unattended_pw else (75 if ask else 12)
            up.start_client(timeout=12)
            up.auth_password("relay-ask" if ask else "relay-chk", payload)
            _close_quiet(self.up_tr)
            self.up_tr = up
            self._pk_up_key = None
            ok = True
        except paramiko.AuthenticationException:
            pass
        except Exception as e:                          # noqa: BLE001
            log.info("访客 %s 连设备 %s 失败：%s: %s", v_uname, dev_id, type(e).__name__, e)
        if not ok:
            _close_quiet(up)
            if ask:
                locked = self._note_fail(rate_key, limit=5, lock_secs=RATE_LOCK_SECS, sleep_sec=0)
                if locked > 0:
                    log.info("访客 %s 向 %s 连续失败达到上限，限流 %d 秒", v_uname, dev_id, locked)
                    msg = ("密码不正确，已触发限流，请 %d 秒后再试。" if unattended_pw else "连接未通过，已触发限流，请 %d 秒后再试。") % locked
                    self._send_banner(msg)
            return paramiko.AUTH_FAILED
        FAILS.pop(rate_key, None)
        self.role = "visitor"
        log.info("访客授权登录 %s（经 %s）← 码境用户 %s", dev_id, target, v_uname)
        return paramiko.AUTH_SUCCESSFUL

    def _auth_visitor_password(self, user, password):
        """主控端凭证/密码连接：
          - 新版带密码：\\x00cl2p\\x00<token>\\x00<pw>（临时密码或长期密码）
          - 新版无密码：\\x00cl2\\x00<token>（弹窗请求允许）或 \\x00cl2c\\x00<token>（静默仅放行已授权）
          - 旧版兼容：\\x00cl1\\x00<token>\\x00<share_pw>
        """
        target = user.partition("+")[0]
        if password and password.startswith(TOKEN_ASK_PW_PREFIX):
            rest = password[len(TOKEN_ASK_PW_PREFIX):]
            tok, sep, upw = rest.partition("\x00")
            if not sep or not tok:
                return paramiko.AUTH_FAILED
            return self._auth_visitor_ask(target, tok, ask=True, unattended_pw=upw)
        if password and password.startswith(TOKEN_ASK_PREFIX):
            return self._auth_visitor_ask(target, password[len(TOKEN_ASK_PREFIX):], ask=True)
        if password and password.startswith(TOKEN_CHK_PREFIX):
            return self._auth_visitor_ask(target, password[len(TOKEN_CHK_PREFIX):], ask=False)
        rem = self._fail_remaining(target, limit=8)
        if rem > 0:
            self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % rem)
            time.sleep(0.5)
            return paramiko.AUTH_FAILED
        if not password or not password.startswith(TOKEN_PREFIX):
            log.info("拒绝未登录密码访客 -> %s", target)
            locked = self._note_fail(target, limit=8, lock_secs=RATE_LOCK_SECS)
            if locked > 0:
                self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % locked)
            return paramiko.AUTH_FAILED
        rest = password[len(TOKEN_PREFIX):]
        token, sep, share_pw = rest.partition("\x00")
        if not sep or not token or not share_pw:
            locked = self._note_fail(target, limit=8, lock_secs=RATE_LOCK_SECS)
            if locked > 0:
                self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % locked)
            return paramiko.AUTH_FAILED
        r = who(token)
        if not r:
            log.info("拒绝无效码境凭证访客 -> %s", target)
            locked = self._note_fail(target, limit=8, lock_secs=RATE_LOCK_SECS)
            if locked > 0:
                self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % locked)
            return paramiko.AUTH_FAILED
        visitor_name = r[1]
        with DLOCK:
            dev = DEVICES.get(target)
        tr = dev["t"] if dev else None
        ok = False
        up = None
        if tr is not None and tr.is_active():
            try:
                ch = tr.open_forwarded_tcpip_channel(("127.0.0.1", 0), ("127.0.0.1", 0))
                up = paramiko.Transport(ch)
                up.auth_timeout = 15
                up.start_client(timeout=12)
                up.auth_password("relay+" + visitor_name, share_pw)
                _close_quiet(self.up_tr)
                self.up_tr = up
                self._pk_up_key = None
                ok = True
            except paramiko.AuthenticationException:
                pass
            except Exception as e:                      # noqa: BLE001
                log.info("访客 %s 连设备 %s 失败：%s: %s", visitor_name, target, type(e).__name__, e)
        if not ok:
            _close_quiet(up)
            locked = self._note_fail(target, limit=8, lock_secs=RATE_LOCK_SECS)
            if locked > 0:
                self._send_banner("连接尝试过于频繁，已暂时限流，请 %d 秒后再试。" % locked)
            return paramiko.AUTH_FAILED
        FAILS.pop(target, None)
        self.role = "visitor"
        log.info("访客密码登录 %s ← 码境用户 %s", target, visitor_name)
        return paramiko.AUTH_SUCCESSFUL

    def _auth_visitor_key(self, user, key):
        """主控端公钥连接：要求公钥已绑定码境账号（bound_keys.json），且被控端已授权该用户并接受该公钥。"""
        target = user.partition("+")[0]
        kstr = key_blob_str(key)
        bound = lookup_bound_key(kstr)
        if not bound or not bound.get("username"):
            log.info("拒绝未绑定码境账号的公钥 -> %s", target)
            return paramiko.AUTH_FAILED
        # OpenSSH 先发无签名探测（PK_OK），再发带签名正式请求：两次会连续进这里，复用第一次建好的上游连接，避免重复连被控端
        if self._pk_up_key == (target, kstr) and self.up_tr is not None and self.up_tr.is_active():
            self.role = "visitor"
            return paramiko.AUTH_SUCCESSFUL
        v_uid = str(bound.get("uid") or bound["username"])
        v_uname = bound["username"]
        v_name = bound.get("name") or v_uname
        v_avatar = bound.get("avatar") or ""
        with DLOCK:
            dev = DEVICES.get(target)
        tr = dev["t"] if dev else None
        secret = dev.get("secret", "") if dev else ""
        dev_id = (dev.get("dev_id") or target) if dev else target
        if tr is None or not tr.is_active() or not secret:
            return paramiko.AUTH_FAILED
        ok = False
        up = None
        payload = secret + "\n" + json.dumps(
            {"uid": v_uid, "username": v_uname, "name": v_name, "avatar": v_avatar, "key": kstr},
            ensure_ascii=False,
        )
        try:
            ch = tr.open_forwarded_tcpip_channel(("127.0.0.1", 0), ("127.0.0.1", 0))
            up = paramiko.Transport(ch)
            up.auth_timeout = 12
            up.start_client(timeout=12)
            up.auth_password("relay-key+" + v_uname, payload)
            _close_quiet(self.up_tr)
            self.up_tr = up
            self._pk_up_key = (target, kstr)
            ok = True
        except paramiko.AuthenticationException:
            pass
        except Exception as e:                          # noqa: BLE001
            log.info("访客密钥 %s 连设备 %s 失败：%s: %s", v_uname, dev_id, type(e).__name__, e)
        if not ok:
            _close_quiet(up)
            return paramiko.AUTH_FAILED
        self.role = "visitor"
        log.info("访客密钥通过预检 %s（经 %s）← 码境用户 %s", dev_id, target, v_uname)
        return paramiko.AUTH_SUCCESSFUL

    # ---- 设备：tcpip-forward（登记用户 ID + 可选码境用户名 + 内部秘钥；通道由中转主动开）
    def check_port_forward_request(self, address, port):
        if self.role != "device" or not self.transport.is_authenticated():
            return False
        secret, cl_tok, ver = "", "", 1
        if isinstance(address, str):
            if address.startswith("j:"):
                try:
                    obj = json.loads(address[2:])
                    if isinstance(obj, dict):
                        secret = str(obj.get("s") or "")
                        cl_tok = str(obj.get("t") or "")
                        ver = 2 if obj.get("v") == 2 else 1
                except Exception:                       # noqa: BLE001
                    pass
            elif address.startswith("s:"):
                secret = address[2:]
        if REJECT_LEGACY and ver != 2:
            log.info("拒绝旧版 v1 被控端上线（需更新到最新版）：%s（%s）", self.cuser, self.ip or "未知 IP")
            return False
        cl_uname = ""
        if cl_tok:
            try:
                r = who(cl_tok)
                if r and NAME_RE.match(r[1]) and not ID_LIKE.match(r[1].lower()):
                    cl_uname = r[1].lower()
            except Exception as e:                      # noqa: BLE001
                log.info("设备 %s 附加码境用户名核验跳过：%s", self.cuser, e)
        t = self.transport
        entry = {"t": t, "since": time.time(), "dev_id": self.cuser, "uid": self.uid, "secret": "" if ver == 2 else secret, "username": cl_uname, "ver": ver}
        if self.fp and not PINS.ok(self.cuser, self.fp):
            log.warning("拒绝冒充：%s 的密钥和第一次上线时的不一样（来自 %s）", self.cuser, self.ip or "未知 IP")
            return False
        aliases = [self.cuser]
        if self.legacy_id and self.legacy_id not in aliases and PINS.ok(self.legacy_id, self.fp):
            aliases.append(self.legacy_id)
        if cl_uname and cl_uname not in aliases:
            aliases.append(cl_uname)
        with DLOCK:
            old_primary = DEVICES.get(self.cuser)
            for k in aliases:
                DEVICES[k] = entry
            self.aliases = aliases
            online_cnt = len({id(v["t"]) for v in DEVICES.values()})
        extra = (" / @" + cl_uname) if cl_uname else ""
        log.info("设备上线：%s%s（共 %d 台）", self.cuser, extra, online_cnt)
        # 仅同一个主设备 ID 重连时才关掉旧连接；用户名别名被另一台自己的电脑接管时不踢掉旧电脑的 ID 连接
        if old_primary and old_primary.get("dev_id") == self.cuser and old_primary["t"] is not t:
            _close_quiet(old_primary["t"])
        return port or 22301

    def cancel_port_forward_request(self, address, port):
        pass

    # ---- 通道（Paramiko 保证认证成功后才调用；仍检查 is_authenticated 兜底）
    def check_channel_request(self, kind, chanid):
        if not self.transport.is_authenticated():
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        if len(self.transport._channels) >= 100:        # 一条连接开太多通道
            return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
        if self.role == "device" and kind == OFFER_CHANNEL and self.aliases:
            if not _allow({("offer", self.uid): 30}):
                return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
            return paramiko.OPEN_SUCCEEDED
        if self.role in ("visitor", "bindkey") and kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        if not self.transport.is_authenticated() or self.role not in ("visitor", "dial"):
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        if len(self.transport._channels) >= 100:
            return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
        if self.role == "dial":
            up = self._dial(str(destination[0]).strip())
            if isinstance(up, int):
                return up
            self.direct[chanid] = up
            return paramiko.OPEN_SUCCEEDED
        self.direct[chanid] = destination
        return paramiko.OPEN_SUCCEEDED

    def _dial(self, target):
        """v2：在设备那条连接上开一条通道。返回通道，或者拒绝的原因（对方按原因提示）。"""
        if target.startswith("hosts:"):
            # 找不到的路由也限速。通道只进入接收主机专用入口，不授权普通 SSH。
            limits = {("pickup", self.uid): 12}
            if self.ip:
                limits[("pickup-ip", self.ip)] = 90
            if not _allow(limits):
                return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
            with DLOCK:
                item = OFFERS.get(target[6:])
                if not item or item[1].closed or time.monotonic() >= item[2]:
                    return paramiko.OPEN_FAILED_CONNECT_FAILED
                dev = item[0]
                if DEVICES.get(dev["dev_id"]) is not dev or not dev["t"].is_active():
                    return paramiko.OPEN_FAILED_CONNECT_FAILED
            if not _allow({("pickup-device", dev["dev_id"]): 30}):
                return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
            try:
                return dev["t"].open_channel("forwarded-tcpip", ("127.0.0.1", 2), ("127.0.0.1", 0), timeout=10)
            except Exception:
                return paramiko.OPEN_FAILED_CONNECT_FAILED
        with DLOCK:
            dev = DEVICES.get(target)
        if not dev or dev.get("ver") != 2 or not dev["t"].is_active():
            return paramiko.OPEN_FAILED_CONNECT_FAILED if not dev else paramiko.OPEN_FAILED_UNKNOWN_CHANNEL_TYPE
        limits = {("key", self.uid): DIAL_KEY, ("dev", target): DIAL_DEV}
        if self.ip:                                     # 不知道 IP 时（没开 PROXY_PROTOCOL）不能把所有人算成一家，只看上面两个
            limits.update({("ipdev", self.ip, target): DIAL_IP_DEV, ("ip", self.ip): DIAL_IP})
        if not _allow(limits):
            log.info("拨号太频繁：%s（%s）-> %s", self.uid, self.ip or "未知 IP", target)
            return paramiko.OPEN_FAILED_RESOURCE_SHORTAGE
        try:
            up = dev["t"].open_channel("forwarded-tcpip", ("127.0.0.1", 0), ("127.0.0.1", 0), timeout=10)
        except Exception as e:                          # noqa: BLE001
            log.info("设备 %s 没接：%s: %s", target, type(e).__name__, e)
            return paramiko.OPEN_FAILED_CONNECT_FAILED
        log.info("拨号 %s -> %s", self.uid, target)
        return up

    def _sess(self, channel):
        s = self.sessions.get(channel.get_id())
        if s is None:
            s = self.sessions.setdefault(channel.get_id(), Session(channel, self.up_tr))      # 两个线程会同时来，用同一份
        return s

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        if self.role != "visitor":
            return False
        self._sess(channel).pty = (term.decode() if isinstance(term, bytes) else term, width, height, pixelwidth, pixelheight)
        return True

    def check_channel_window_change_request(self, channel, width, height, pixelwidth, pixelheight):
        s = self.sessions.get(channel.get_id())
        if s and s.up:
            try:
                s.up.resize_pty(width, height, pixelwidth, pixelheight)
            except Exception:                           # noqa: BLE001
                pass
        return True

    def check_channel_env_request(self, channel, name, value):
        return False

    def _go(self, channel, how):
        if self.role != "visitor" or self.up_tr is None:
            return False
        s = self._sess(channel)
        try:
            s.open_up()
            s.start(how)
            return True
        except Exception as e:                          # noqa: BLE001
            log.info("开会话失败：%s: %s", type(e).__name__, e)
            return False

    def check_channel_shell_request(self, channel):
        return self._go(channel, lambda up: up.invoke_shell())

    def check_channel_exec_request(self, channel, command):
        cmd = command.decode("utf-8", "replace") if isinstance(command, bytes) else command
        if self.role == "bindkey":
            threading.Thread(target=self._handle_bindkey, args=(channel, cmd), daemon=True).start()
            return True
        return self._go(channel, lambda up: up.exec_command(cmd))

    def check_channel_subsystem_request(self, channel, name):
        return self._go(channel, lambda up: up.invoke_subsystem(name))

    def _handle_bindkey(self, channel, cmd):
        """处理已通过私钥签名验证的公钥绑定/解绑命令：bind <coderland_token> | unbind。"""
        try:
            parts = cmd.strip().split(None, 1)
            op = parts[0] if parts else ""
            if op == "bind" and len(parts) == 2:
                r = who(parts[1].strip())
                if not r:
                    channel.sendall_stderr(b"ERR invalid_token\n")
                    channel.send_exit_status(1)
                else:
                    bind_key(self.bind_key_str, r[0], r[1], r[2], r[3])
                    log.info("公钥已绑定到码境用户：%s", r[1])
                    channel.sendall(("OK %s\n" % r[1]).encode("utf-8"))
                    channel.send_exit_status(0)
            elif op == "unbind":
                unbind_key(self.bind_key_str)
                log.info("公钥已解除绑定")
                channel.sendall(b"OK\n")
                channel.send_exit_status(0)
            else:
                channel.sendall_stderr(b"ERR bad_command\n")
                channel.send_exit_status(2)
        except Exception as e:                          # noqa: BLE001
            log.warning("bindkey 失败：%s: %s", type(e).__name__, e)
            try:
                channel.sendall_stderr(("ERR %s\n" % e).encode("utf-8", "replace"))
                channel.send_exit_status(1)
            except Exception:                           # noqa: BLE001
                pass
        finally:
            _close_quiet(channel)


def _splice(chan, up):
    """两条通道对着搬，任何一头关了就都关。"""
    def end():
        _close_quiet(up)
        _close_quiet(chan)
    threading.Thread(target=_pipe, args=(chan.recv, up.sendall, end), daemon=True).start()
    _pipe(up.recv, chan.sendall, end)


def _dial_loop(iface, t):
    """v2 主控：每条 direct-tcpip 接到 _dial 开好的那条设备通道上。"""
    idle = time.time() + 30
    live = []
    try:
        while t.is_active():
            chan = t.accept(1)
            live = [x for x in live if x.is_alive()]
            if chan is None:
                if live:
                    idle = time.time() + 30
                elif time.time() > idle:                # 登上来什么也不干的，不留着
                    return
                continue
            up = iface.direct.pop(chan.get_id(), None)
            if up is None:
                chan.close()
                continue
            th = threading.Thread(target=_splice, args=(chan, up), daemon=True)
            th.start()
            live.append(th)
    finally:
        for up in list(iface.direct.values()):
            _close_quiet(up)


def _direct_loop(iface, t):
    """访客开的 direct-tcpip 通道（ssh -L / -J）：经设备原样转发。"""
    while t.is_active() and iface.up_tr is not None and iface.up_tr.is_active():        # 设备那头断了（被踢、撤销授权、关闭共享），访客这条也一起断
        chan = t.accept(1)
        if chan is None:
            continue
        dest = iface.direct.pop(chan.get_id(), None)
        if dest is None:
            iface._sess(chan)                           # paramiko 只弱引用通道：这里不留着，排队等处理的会被回收关掉（同时开几条就大多失败）
            del chan
            continue                                    # 之后在 check_channel_*_request 里处理

        def run(chan=chan, dest=dest):
            try:
                up = iface.up_tr.open_channel("direct-tcpip", dest, ("127.0.0.1", 0))
            except Exception:                           # noqa: BLE001
                chan.close()
                return
            threading.Thread(target=_pipe, args=(chan.recv, up.sendall, lambda: up.shutdown_write()), daemon=True).start()
            _pipe(up.recv, chan.sendall, lambda: (chan.close(), up.close()))
        threading.Thread(target=run, daemon=True).start()


def serve(cl, addr, hostkey):
    try:
        ip = read_proxy(cl) if PROXY else ""
    except Exception:                                   # noqa: BLE001
        _close_quiet(cl)
        return
    iface = Iface(ip)
    if not GATE.enter(iface):
        _close_quiet(cl)
        return
    ok = False
    try:
        t = Transport(cl)
        iface.transport = t
        ok = _serve(iface, t, hostkey)
    except Exception as e:                              # noqa: BLE001
        log.info("连接处理出错：%s: %s", type(e).__name__, e)
    finally:
        _close_quiet(cl)
        GATE.leave(iface, ok)


def _serve(iface, t, hostkey):
    """返回有没有登录成功。"""
    ok = False
    t.add_server_key(hostkey)
    t.set_keepalive(20)
    try:
        t.start_server(server=iface)
        for _ in range(850):                            # 等真正通过认证（最多 85 秒，覆盖被控端 60 秒弹窗授权等待；公钥认证先于验签调 check_auth_publickey，必须看 is_authenticated）
            if t.is_authenticated() or not t.is_active():
                break
            if not iface.busy and time.time() - iface.last > (IDLE_TRIED if iface.tried else IDLE_NEW):      # 占着不登录
                break
            time.sleep(0.1)
        if not t.is_authenticated():
            return ok
        ok = True
        GATE.authed(iface)
        if iface.role == "device":
            _device_loop(iface, t)
            log.info("设备下线：%s", iface.cuser)
        elif iface.role == "bindkey":
            deadline = time.time() + 15
            while t.is_active() and time.time() < deadline:
                time.sleep(0.2)
        elif iface.role == "dial":
            _dial_loop(iface, t)
        else:
            _direct_loop(iface, t)
    except Exception as e:                              # noqa: BLE001
        if ok:                                          # 没登录成的不记，免得有人拿它刷日志
            log.info("连接处理出错：%s: %s", type(e).__name__, e)
    finally:
        # 无论怎么结束（含验签失败、认证后立刻断开），通往设备的上游连接和访客连接都要关掉，绝不泄漏
        _close_quiet(iface.up_tr)
        _close_quiet(t)
    return ok


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    _load_bound_keys()
    PINS.load()
    hostkey = _host_key()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    s.listen(100)
    log.info("中转已启动 %s:%d（%d 把绑定公钥，记着 %d 个设备 ID，%s真实 IP）", HOST, PORT, len(BOUND_KEYS), len(PINS.known), "带" if PROXY else "不带")
    opening = threading.BoundedSemaphore(GATE.TOTAL + 200)      # 还没数进名额的也不能无限开线程

    def run(cl, addr):
        try:
            serve(cl, addr, hostkey)
        finally:
            opening.release()
    while True:
        try:
            cl, addr = s.accept()
        except OSError as e:                            # 文件句柄用光之类：等一下，别退出
            log.warning("接新连接出错：%s", e)
            time.sleep(0.5)
            continue
        if not opening.acquire(blocking=False):
            _close_quiet(cl)
            continue
        try:
            threading.Thread(target=run, args=(cl, addr), daemon=True).start()
        except RuntimeError:                            # 开不了线程了
            opening.release()
            _close_quiet(cl)


if __name__ == "__main__":
    main()
