# -*- coding: utf-8 -*-
"""同账号设备自动发现与直连（2026-12-14 用户需求）。

两台设备登录同一个工具箱账号后：
· 各自每 ≤20 秒向 www.zuicat.cn/toolbox/api/vault?ns=presence 长轮询上报：本机内网地址（跨网段内网 10.x / 路由器 192.168.x 等）、
  内置 SSH 服务的内网监听端口、本机通用密钥公钥；服务端记下它看到的公网出口 IP，并把同账号其它在线设备回给我们。
· 发现同账号设备后自动在主机列表里建一台主机（别名取对方电脑名），地址池 =
    对方各内网地址:内网端口（直连，最快）
  → 反向直连（对方主动连回本机：对方在 192.168 路由器后面、路由器本身又在 10.x 内网里时，单向能通也走内网）
  → 公网中转 code.zuicat.cn（兜底，限速 1 Mbps，主机列表显示黄色感叹号）。
  不管看起来在不在同一网络都会互相尝试，连上哪条由 sshhosts.connect 的“内网优先”自动决定。
· 自动建的主机不参与 hostsync 云同步（每台设备自己发现自己的对端，否则会把“自己”同步给自己）。
· 用户在列表里删掉的自动设备记住不再自动加回。
信任关系：内网直连只接受「同账号设备上报的公钥」或本机通用密钥（三端同步的同一把），经中转的同账号连接免弹窗。
"""
import base64
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time

import requests

import majing
from majing import APP_VERSION
from majing.core import account

log = logging.getLogger("majing.devdisco")
logging.getLogger("majing.probe").setLevel(logging.CRITICAL)

REV_SUFFIX = ".rev.majing"                # 地址池里的“反向直连”伪地址：<对端设备ID>.rev.majing:1
REV_MAGIC = b"MJREV1 "
WAIT_SECS = 20                            # 长轮询时长（服务端上限 20）
WAN_LIMIT_BPS = 1_000_000                 # 公网中转限速：1 Mbps（每个方向各 1 Mbps）
_ALIAS_OK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_LOCK = threading.RLock()
_ST_LOCK = threading.Lock()               # 只管 devdisco.json 的“读出来改一项再写回去”


def presence_url():
    from majing.core import hostsync
    u = os.environ.get("MAJING_PRESENCE_URL") or hostsync.base_url()
    u = re.sub(r"([?&])ns=[^&]*&?", r"\1", u).rstrip("?&")
    return u + ("&" if "?" in u else "?") + "ns=presence"


def hostshare_url():
    from majing.core import hostsync
    u = os.environ.get("MAJING_HOSTSHARE_URL") or hostsync.base_url()
    u = re.sub(r"([?&])ns=[^&]*&?", r"\1", u).rstrip("?&")
    return u + ("&" if "?" in u else "?") + "ns=hostshare"


def hostshare_req(body, timeout=15):
    tok = account.token()
    if not tok:
        return {"ok": False, "need_login": True, "error": "请先登录。"}
    try:
        r = requests.post(hostshare_url(), json=body, timeout=timeout, headers=_headers(tok))
    except requests.RequestException:
        return {"ok": False, "offline": True, "error": "连不上服务器，请检查网络。"}
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code == 401:
        return {"ok": False, "need_login": True, "error": "登录已失效，请重新登录。"}
    if not isinstance(j, dict):
        return {"ok": False, "offline": True, "error": "服务器返回异常（%d）。" % r.status_code}
    if r.status_code >= 400 or not j.get("ok"):
        return {"ok": False, "gone": r.status_code == 404, "error": j.get("error") or ("操作失败（%d）。" % r.status_code)}
    return j


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path():
    return os.path.join(_data_dir(), "devdisco.json")


def _load_state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault("known", [])
            d.setdefault("hidden", [])
            return d
    except Exception:                                        # noqa: BLE001
        pass
    return {"known": [], "hidden": []}


def _save_state(st):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    os.replace(tmp, _state_path())


# ------------------------------------------------------------------ 供 sshhosts / hostsync / sshserver 查询
def rev_device(host):
    """地址是不是“反向直连”伪地址：是就返回对端设备 ID。"""
    h = str(host or "").strip().lower()
    return h[: -len(REV_SUFFIX)] if h.endswith(REV_SUFFIX) and len(h) > len(REV_SUFFIX) else ""


def device_of_host(h):
    """主机（list_hosts 的一项或连接参数）是不是自动发现的同账号设备：是就返回对端设备 ID。"""
    for a in (h or {}).get("addrs") or []:
        d = rev_device(a.get("host"))
        if d:
            return d
    return ""


def is_auto_host(h):
    return bool(device_of_host(h))


# ------------------------------------------------------------------ 主机列表标注：本机自己 / 同账号设备（2026-12-14 用户要求）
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
    （典型：622 上从账号同步下来的“622”）。只在列表里隐藏，不删、不影响同步。"""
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


def annotate_hosts(hosts):
    """给 list_hosts 的结果加两个标记：self_host（本机自己，界面不显示）、same_account（同账号登录的设备，排最前，用线隔开）。
    手动加的主机按“地址在对方上报的内网 IP 里 + 用户名对得上”认出是哪台同账号设备，认出后记下来，对方离线时徽标也不丢。"""
    with monitor._lock:
        peers = [dict(p) for p in monitor._peers.values()]
    try:
        st = _load_state()
    except Exception:                                        # noqa: BLE001
        st = {"known": [], "hidden": []}
    from majing.core import hostsync
    if not hostsync.signed_in():                             # 退出登录后没有“同账号设备”这回事
        for h in hosts:
            h["same_account"], h["self_host"] = False, is_self_host(h)
        return hosts
    same = dict(st.get("same") or {})
    aliases = {h["alias"] for h in hosts}
    for h in hosts:
        dev = device_of_host(h)
        if not dev:
            for p in peers:
                ips = {str(x).lower() for x in (p.get("lan_ips") or [])}
                su = str((p.get("sshd") or {}).get("user") or "").lower()
                for a in [{"host": h.get("host"), "user": h.get("user")}] + list(h.get("addrs") or []):
                    u = str(a.get("user") or h.get("user") or "").lower()
                    if str(a.get("host") or "").lower() in ips and (not su or not u or u == su):
                        dev = p.get("device_id") or ""
                        break
                if dev:
                    break
            if dev:
                same[h["alias"]] = dev
            else:
                dev = same.get(h["alias"], "")
        h["same_account"] = bool(dev)
        h["self_host"] = (not device_of_host(h)) and is_self_host(h)
    same = {k: v for k, v in same.items() if k in aliases}
    if same != (st.get("same") or {}):
        try:
            with _ST_LOCK:                                   # 后台整理可能刚写过别的项：重新读一遍，只改这一项
                st = _load_state()
                st["same"] = same
                _save_state(st)
        except OSError:
            pass
    return hosts


def _blob_of(line):
    parts = str(line or "").split()
    for i, p in enumerate(parts):
        if p.startswith(("ssh-", "ecdsa-", "sk-")) and i + 1 < len(parts):
            return parts[i + 1]
    return parts[0] if len(parts) == 1 else ""


def _own_pub_blob():
    try:
        from majing.core import sshhosts
        with open(sshhosts.key_path() + ".pub", encoding="ascii") as f:
            return _blob_of(f.read().strip())
    except Exception:                                        # noqa: BLE001
        return ""


def trusted_key(blob):
    """内网直连 / 反向直连时，这把公钥（base64）是不是同账号设备的：本机通用密钥（老设备之间可能是同一把）或同账号在线设备上报的。"""
    blob = str(blob or "").strip()
    if not blob:
        return False
    if blob == _own_pub_blob():
        return True
    with monitor._lock:
        return any(p.get("pub") == blob for p in monitor._peers.values())


def my_uid():
    """当前工具箱账号在服务端的标识（与中转核对出来的 uid 同一规则：user.id，没有则 username）。"""
    with monitor._lock:
        return monitor._uid if account.token() else ""


def peer_name(dev):
    with monitor._lock:
        p = monitor._peers.get(dev) or {}
    return p.get("name") or dev


# ------------------------------------------------------------------ 公网限速 socket（paramiko 直接用）
class _Bucket:
    def __init__(self, bps):
        self.rate = max(1.0, bps / 8.0)                     # 字节/秒
        self.burst = self.rate * 0.5
        self.tokens = self.burst
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def take(self, n):
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
            self.t = now
            self.tokens -= n
            wait = -self.tokens / self.rate if self.tokens < 0 else 0.0
        if wait > 0:
            time.sleep(min(wait, 5.0))


class ThrottledSocket:
    """包一层 socket：收发各自按令牌桶限速。只用于同账号设备走公网中转时（1 Mbps），其余连接不受影响。"""
    CHUNK = 16 * 1024

    def __init__(self, sock, bps=WAN_LIMIT_BPS):
        self._s = sock
        self._up = _Bucket(bps)
        self._down = _Bucket(bps)

    def send(self, data):
        data = data[: self.CHUNK]
        self._up.take(len(data))
        return self._s.send(data)

    def sendall(self, data):
        mv = memoryview(data)
        while len(mv):
            n = self.send(mv[: self.CHUNK])
            mv = mv[n:]

    def recv(self, n, *a):
        d = self._s.recv(min(n, self.CHUNK), *a)
        if d:
            self._down.take(len(d))
        return d

    def __getattr__(self, name):
        return getattr(self._s, name)


def wan_socket(host, port, timeout):
    """连公网中转用的限速 socket。"""
    s = socket.create_connection((host, int(port)), timeout=timeout)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return ThrottledSocket(s)


# ------------------------------------------------------------------ 反向直连
def _my_lan_ips():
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


def open_rev(dev, timeout=4.0):
    """请对端设备主动连回本机（经 presence 下发事件），返回已连上、已核对口令的 socket；不成功抛 ConnectionError。
    适用：对方在 192.168 路由器后面（我们连不进去），但它能连到我们的 10.x 地址。"""
    if majing.IN_CLI:
        raise ConnectionError("命令行里不用反向直连。")       # 要开对外端口，Windows 会弹防火墙提示
    tok = account.token()
    me = monitor.device_id()
    if not tok or not me:
        raise ConnectionError("还没登录，不能反向直连。")
    with monitor._lock:
        if dev not in monitor._peers:
            raise ConnectionError("对方设备当前不在线。")
    ips = _my_lan_ips()
    if not ips:
        raise ConnectionError("本机没有内网地址。")
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        ls.bind(("0.0.0.0", 0))
        ls.listen(4)
        port = ls.getsockname()[1]
        rtok = secrets.token_urlsafe(24)
        try:
            r = requests.post(presence_url(), json={"device_id": me, "rev": {"to": dev, "token": rtok, "ips": ips, "port": port}},
                              timeout=min(6.0, timeout + 2), headers=_headers(tok))
            j = r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {}
        except (requests.RequestException, ValueError):
            raise ConnectionError("发不出反向连接请求。")
        if not j.get("ok"):
            raise ConnectionError(j.get("error") or "反向连接请求被拒绝。")
        cl, ip = wait_back(ls, rtok, timeout)
        log.info("反向直连成功：%s 经 %s 连回本机", dev, ip)
        return cl
    finally:
        try:
            ls.close()
        except OSError:
            pass


def _serve_rev(ev):
    """收到同账号设备的反向连接请求：依次连它给的内网地址，连上就把这条 TCP 当成一条普通的 SSH 进站连接交给共享服务。"""
    share = monitor._share
    if share is None or not share.on:
        return
    tok = str(ev.get("token") or "")
    port = int(ev.get("port") or 0)
    for ip in ev.get("ips") or []:
        try:
            s = socket.create_connection((ip, port), timeout=1.5)
        except OSError:
            continue
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.sendall(REV_MAGIC + tok.encode() + b"\n")
            s.settimeout(None)
        except OSError:
            s.close()
            continue
        log.info("已反向连到同账号设备 %s（%s:%d）", ev.get("from"), ip, port)
        share.serve_socket(s, ip)
        return
    log.info("反向连接同账号设备 %s 失败：它给的地址都连不上", ev.get("from"))


# ------------------------------------------------------------------ 自动建主机
def _alias_for(name, dev, taken):
    base = re.sub(r"[^A-Za-z0-9._-]", "", str(name or "").replace(" ", "-"))[:40].strip(".-_")
    if not base:
        base = "dev-" + dev[-4:]
    if base not in taken:
        return base
    cand = "%s-%s" % (base, dev[-4:])
    i = 2
    while cand in taken:
        cand = "%s-%s-%d" % (base, dev[-4:], i)
        i += 1
    return cand


# ------------------------------------------------------------------ 对端的系统 sshd（工具箱退出也能用原生 ssh 内网直连）
NATIVE_RECHECK = 300                      # 多久重新核对一次对端系统 sshd 的地址


def _probe_key(host, port, timeout=2.5):
    """连一下 host:port，拿对方 ed25519 主机公钥（base64）；连不上返回 ""。只握手，不登录。"""
    import paramiko
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
    except OSError:
        return ""
    s.settimeout(timeout)
    t = paramiko.Transport(s)
    t.set_log_channel("majing.probe")                     # 连不上时 paramiko 会打整段异常，静音
    try:
        t.banner_timeout = timeout
        t.get_security_options().key_types = ("ssh-ed25519",)
        t.start_client(timeout=timeout + 1)
        k = t.get_remote_server_key()
        return k.get_base64() if k.get_name() == "ssh-ed25519" else ""
    except Exception:                                        # noqa: BLE001
        return ""
    finally:
        t.close()


def _native_candidates(p):
    sd = p.get("sshd") or {}
    try:
        port = int(sd.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    out = []
    if port:
        out += [(ip, port) for ip in p.get("lan_ips") or []]
    m = re.match(r"^((?:\d{1,3}\.){3}\d{1,3}):(\d{1,5})$", str(sd.get("wan") or ""))
    if m:
        out.append((m.group(1), int(m.group(2))))
    seen, res = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            res.append(c)
    return res


def _verify_native(p):
    """对端上报了系统 sshd：并发连它的各个地址，主机公钥对得上的才算（内网地址优先于路由器映射）。返回 {host,port,user,key} 或 None。"""
    sd = p.get("sshd") or {}
    want, user = str(sd.get("key") or ""), str(sd.get("user") or "")
    cands = _native_candidates(p)
    if not want or not user or not cands:
        return None
    got = [""] * len(cands)

    def one(i, c):
        got[i] = _probe_key(*c)

    ts = [threading.Thread(target=one, args=(i, c), daemon=True) for i, c in enumerate(cands)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    for (h, port), k in zip(cands, got):
        if k and k == want:
            return {"host": h, "port": port, "user": user, "key": want}
    return None


def _trust_native(n):
    """把对端系统 sshd 的主机公钥写进 ~/.ssh/known_hosts（原生 ssh / VS Code 第一次连不用敲 yes）。"""
    try:
        import paramiko
        from majing.core import sshhosts
        sshhosts._trust_openssh_known_host(n["host"], n["port"], paramiko.Ed25519Key(data=base64.b64decode(n["key"])))
    except Exception as e:                                   # noqa: BLE001
        log.info("写 known_hosts 失败：%s", e)


def _addrs_for_peer(p, native=None, fresh=False, way=None):
    """地址池。native = 核对过的对端系统 sshd 地址；fresh = 这次刚核对通过。
    刚核对通过 → 它排第一（写进 ssh config：工具箱退了原生 ssh 也能内网直连）；
    way = devsame.route 核对过的内网路 → 排第一，可能要借一台主机转（via）；
    都没有才是中转排第一（对方工具箱在线，原生 ssh 在哪都能经中转连上），旧的系统 sshd 地址留在池里给工具箱自己试。"""
    from majing.core import sharetunnel
    dev = p["device_id"]
    out = [{"host": sharetunnel.CFG["host"], "port": int(sharetunnel.CFG["port"]), "user": dev}]
    nat = {"host": native["host"], "port": int(native["port"]), "user": native["user"]} if native else None
    if nat and fresh:
        out.insert(0, nat)
    lp = int(p.get("lan_port") or 0)
    if lp:
        for ip in p.get("lan_ips") or []:
            out.append({"host": ip, "port": lp, "user": dev})
    out.append({"host": dev + REV_SUFFIX, "port": 1, "user": dev})
    if nat and not fresh:
        out.append(nat)
    if way:
        a = {"host": way["host"], "port": way["port"], "user": dev, "via": way["via"]}
        rest = [{**x, "via": ""} for x in out if (x["host"], x["port"]) != (a["host"], a["port"])]      # 借道只对这一个地址，其余照旧直连
        out = rest[:1] + [a] + rest[1:] if nat and fresh else [a] + rest
    return out


def _part(st, uid):
    """把跟账号走的两项（认出来的设备、用户删掉不再加的）收起来，换成 uid 的。"""
    by = st.setdefault("by", {})
    if st.get("uid"):
        by[st["uid"]] = {"same": st.get("same") or {}, "hidden": st.get("hidden") or []}
    old = by.pop(uid, None) or {} if uid else {}
    st["uid"], st["same"], st["hidden"], st["known"] = uid, old.get("same") or {}, old.get("hidden") or [], []


def _take_away(st):
    """收走自动加的同账号设备；暂时改走设备通道的手动主机，换回它原来的设置。"""
    from majing.core import devsame, hostsync, sshhosts
    hosts = [h for h in sshhosts.list_hosts() if h.get("auto")]
    moved = devsame.moved(st)
    for h in hosts:
        o = moved.pop(device_of_host(h), None)
        if o:
            devsame._save(h["alias"], o)
            if o.get("cloud") and o["cloud"] != h["alias"]:
                hostsync.mark_host_renamed(o["cloud"], h["alias"])
        else:
            sshhosts.delete_host(h["alias"])
    st["moved"] = {}
    return bool(hosts)


_LEFT = [None]                            # 正在退出的那个登录凭证：用它查来的设备列表回来得晚，不能再加进去


def leave():
    """退出登录：同账号设备从列表里消失，再登录就回来。"""
    with _LOCK:
        _LEFT[0] = account.token()
        st = _load_state()
        st["uid"] = st.get("uid") or monitor._uid
        _take_away(st)
        _part(st, "")
        with _ST_LOCK:
            _save_state(st)


def use_account(uid):
    """现在登录的是 uid。没退出就直接换了账号（登录过期后登了别的号）的话，上一个账号的设备收走。返回列表有没有变。"""
    with _LOCK:
        st = _load_state()
        if st.get("uid") == uid:
            return False
        changed = False
        if st.get("uid") is None:                            # 老版本升上来的，没记过是谁
            st["uid"] = uid
        else:
            changed = bool(st["uid"]) and _take_away(st)
            _part(st, uid)
        with _ST_LOCK:
            _save_state(st)
        return changed


def _sync_hosts(peers, merged=None, tok=None):
    """把在线的同账号设备写进主机列表（新增 / 地址变了就更新）。返回是否有改动；merged 给个列表就把“哪两条并成了一条”放进去。
    tok 是查这份设备列表用的登录凭证：这期间退出了登录就作废。"""
    from majing.core import devsame, sshhosts
    with _LOCK:
        if tok and (tok == _LEFT[0] or account.token() != tok):
            return False
        st = _load_state()
        back = devsame.restore(peers, st)                    # 改走设备通道的主机，能直接连了就换回来
        changed = bool(back)
        known, hidden = set(st["known"]) - back, set(st["hidden"])
        hosts = sshhosts.list_hosts()
        by_dev = {}
        for h in hosts:
            d = device_of_host(h)
            if d:
                by_dev[d] = h
        natives = st.setdefault("native", {})
        # 在别的同账号设备上删掉的（经云同步的删除标记传过来）：这里也删，并且不再加回
        try:
            from majing.core import hostsync
            synced_hidden = hostsync.hidden_devices()
        except Exception:                                    # noqa: BLE001
            synced_hidden = set()
        for d in list(by_dev):
            if d in synced_hidden:
                try:
                    sshhosts.delete_host(by_dev[d]["alias"])
                    changed = True
                    log.info("同账号设备 %s（%s）已在别的设备上删除，本机同步删除", by_dev[d]["alias"], d)
                except Exception as e:                       # noqa: BLE001
                    log.warning("同步删除同账号设备 %s 失败：%s", d, e)
                    continue
                by_dev.pop(d)
                known.discard(d)
                natives.pop(d, None)
        hidden |= synced_hidden
        # 之前自动加过、现在列表里没了：用户删掉的，记住不再加回
        for d in list(known):
            if d not in by_dev:
                known.discard(d)
                hidden.add(d)
        taken = {h["alias"] for h in hosts}
        ident = ""
        todo = [p for p in peers if p.get("device_id") and p["device_id"] not in hidden]
        checked = {}
        ths = []
        for p in todo:                                       # 各对端的系统 sshd 同时核对（每个最多约 4 秒）
            if (p.get("sshd") or {}).get("key"):
                th = threading.Thread(target=lambda q=p: checked.__setitem__(q["device_id"], _verify_native(q)), daemon=True)
                th.start()
                ths.append(th)
        for th in ths:
            th.join(8)
        manual = []                                          # 用户自己加的主机的地址：同一台机器已经手动配过，就不再自动加一条
        for h in hosts:
            if device_of_host(h):
                continue
            for a in [{"host": h.get("host"), "user": h.get("user")}] + list(h.get("addrs") or []):
                if a.get("host"):
                    manual.append((str(a["host"]).lower(), str(a.get("user") or h.get("user") or "").lower(), h["alias"]))
        for p in todo:
            dev = p["device_id"]
            sd = p.get("sshd") or {}
            ips = {str(x).lower() for x in (p.get("lan_ips") or [])}
            su = str(sd.get("user") or "").lower()
            dup = next((al for host, u, al in manual if host in ips and (not su or not u or u == su)), None)
            if dup:
                cur = by_dev.pop(dev, None)
                known.discard(dev)
                if cur is not None:
                    try:
                        sshhosts.delete_host(cur["alias"])
                        changed = True
                        log.info("同账号设备 %s（%s）就是已有的主机 %s，去掉自动加的那条", cur["alias"], dev, dup)
                    except Exception as e:                   # noqa: BLE001
                        log.warning("去掉重复的同账号设备 %s 失败：%s", dev, e)
                continue
            nat = checked.get(dev)
            if nat:
                if natives.get(dev) != nat:
                    _trust_native(nat)
                    log.info("同账号设备 %s 的系统 sshd 核对通过：%s@%s:%s", dev, nat["user"], nat["host"], nat["port"])
                natives[dev] = nat
            elif not sd.get("key"):
                natives.pop(dev, None)                       # 对方关掉了系统 sshd
            elif (natives.get(dev) or {}).get("key") != sd.get("key"):
                natives.pop(dev, None)                       # 对方重装了 sshd（主机公钥变了），旧地址作废
            cur = by_dev.get(dev)
            addrs = _addrs_for_peer(p, natives.get(dev), fresh=bool(nat), way=devsame.route(p, (cur or {}).get("alias") or "", st))
            jump = addrs[0].get("via") or ""
            if cur is not None:
                known.add(dev)
                if (cur.get("jump") or "") == jump and [(a["host"], int(a["port"]), a.get("user") or "", a.get("via")) for a in cur.get("addrs") or []] == \
                        [(a["host"], a["port"], a.get("user") or "", a.get("via")) for a in addrs]:
                    continue
                alias = cur["alias"]
                old = alias
            else:
                alias = _alias_for(p.get("name"), dev, taken)
                old = None
            if not ident:
                try:
                    sshhosts.ensure_key()
                    ident = sshhosts.key_path()
                except Exception as e:                       # noqa: BLE001
                    log.warning("准备通用密钥失败：%s", e)
            try:
                sshhosts.save_host({"alias": alias, "host": addrs[0]["host"], "port": addrs[0]["port"], "user": addrs[0].get("user") or dev,
                                    "addrs": addrs, "jump": jump, "identity": (cur or {}).get("identity") or ident}, old)
                taken.add(alias)
                known.add(dev)
                changed = True
                log.info("%s同账号设备 %s（%s）", "更新" if cur else "自动添加", alias, dev)
                if cur and sshhosts.is_internal(addrs[0]["host"]) is True:
                    threading.Thread(target=sshhosts.to_lan, args=(alias,), daemon=True).start()      # 刚换网时可能已经落到中转上了
            except Exception as e:                           # noqa: BLE001
                log.warning("自动添加同账号设备 %s 失败：%s", dev, e)
        gone = devsame.merge(peers, st, lambda: _save_state(st))
        for _old, _keep, dev, via_dev in gone:
            changed = True
            if not via_dev:
                known.discard(dev)                           # 不再是自动加的了；留着会被当成用户删掉的
        if merged is not None:
            merged += [{"from": g[0], "to": g[1]} for g in gone]
        st["known"], st["hidden"] = sorted(known), sorted(hidden)
        with _ST_LOCK:
            st["same"] = _load_state().get("same") or {}     # 这一项归 annotate_hosts 管，用它刚写的
            _save_state(st)
    return changed


def unhide(dev):
    """把用户删掉过的自动设备重新允许自动加回（目前没入口，留给设置页）。"""
    with _LOCK:
        st = _load_state()
        st["hidden"] = [d for d in st["hidden"] if d != dev]
        _save_state(st)
    try:
        from majing.core import hostsync
        hostsync.mark_host_updated(hostsync.DEV_PREFIX + dev)   # 盖过同步来的删除标记
    except Exception:                                        # noqa: BLE001
        pass
    monitor.wake()


# ------------------------------------------------------------------ 后台上报 / 长轮询
def _headers(tok):
    return {"Authorization": "Bearer " + tok, "User-Agent": "MajingToolbox/" + APP_VERSION, "Accept": "application/json"}


def _os_name():
    return "win" if sys.platform == "win32" else ("mac" if sys.platform == "darwin" else "linux")


class Monitor:
    def __init__(self):
        self._lock = threading.Lock()
        self._emit = lambda t, d=None: None
        self._share = None
        self._started = False
        self._uid = ""
        self._peers = {}               # device_id -> 服务端回来的信息
        self._pub_ip = ""
        self._error = ""
        self._wake = threading.Event()
        self._last_sig = None
        self._native_t = 0.0
        self._share_checked_uid = ""
        self._http = requests.Session()        # 只给 _loop 那个线程用

    def start(self, emit, share):
        self._emit, self._share = emit, share
        with self._lock:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._loop, daemon=True, name="devdisco").start()
        try:
            from majing.core import syssshd
            syssshd.start()
        except Exception as e:                               # noqa: BLE001
            log.warning("系统 sshd 收尾线程没起来：%s", e)

    def device_id(self):
        try:
            return self._share.device_id() if self._share is not None else ""
        except Exception:                                    # noqa: BLE001
            return ""

    def wake(self):
        self._wake.set()

    def status(self):
        with self._lock:
            return {"uid": self._uid, "pub_ip": self._pub_ip, "error": self._error,
                    "peers": [{k: v.get(k) for k in ("device_id", "name", "os", "lan_ips", "pub_ip")} for v in self._peers.values()]}

    def bye(self):
        tok, dev = account.token(), self.device_id()
        with self._lock:
            self._peers, self._uid = {}, ""
        if tok and dev:
            try:
                requests.post(presence_url(), json={"device_id": dev, "bye": True}, timeout=4, headers=_headers(tok))
            except requests.RequestException:
                pass

    def _report(self, tok, dev, wait):
        share = self._share
        body = {
            "device_id": dev, "name": socket.gethostname(), "os": _os_name(),
            "lan_ips": _my_lan_ips(),
            "lan_port": int(getattr(share, "lan_port", 0) or 0) if share is not None and share.on else 0,
            "pub": _own_pub_blob(), "wait": wait,
        }
        try:                                                 # 一直用同一条连接：每次新建 HTTPS 连接要花约 150 毫秒 CPU
            r = self._http.post(presence_url(), json=body, timeout=wait + 15, headers=_headers(tok))
        except requests.RequestException:
            self._http.close()
            self._http = requests.Session()
            raise
        if r.status_code == 401:
            raise RuntimeError("登录已失效")
        if r.status_code == 404:
            raise RuntimeError("同步服务器还没升级到支持设备发现的版本")
        j = r.json()
        if r.status_code >= 400 or not isinstance(j, dict) or not j.get("ok"):
            raise RuntimeError((j or {}).get("error") if isinstance(j, dict) else "设备发现服务出错（%d）" % r.status_code)
        return j

    def _loop(self):
        time.sleep(5)
        backoff = 5
        while True:
            tok, dev = account.token(), self.device_id()
            if not tok or not dev or tok == _LEFT[0]:
                with self._lock:
                    self._peers, self._uid = {}, ""
                self._share_checked_uid = ""
                self._wake.wait(30)
                self._wake.clear()
                continue
            j = None
            try:
                j = self._report(tok, dev, WAIT_SECS if self._share_checked_uid else 0)      # 刚上线那次不等，马上去领离线期间收到的主机
                backoff = 5
                peers = {p["device_id"]: p for p in (j.get("peers") or []) if p.get("device_id") and p["device_id"] != dev}
                with self._lock:
                    self._uid = str(j.get("user") or "")
                    self._pub_ip = str((j.get("me") or {}).get("pub_ip") or "")
                    self._peers = peers
                    self._error = ""
                for ev in j.get("events") or []:
                    if ev.get("type") == "rev" and ev.get("from") in peers:
                        threading.Thread(target=_serve_rev, args=(ev,), daemon=True, name="devdisco-rev").start()
                    elif ev.get("type") == "hosts":            # 别的设备刚上传了主机列表：马上同步，不等定时轮询
                        try:
                            from majing.core import hostsync
                            hostsync.on_remote_rev(ev.get("rev"))
                        except Exception as e:                # noqa: BLE001
                            log.info("处理主机同步通知失败：%s", e)
                    elif ev.get("type") == "hostshare" and isinstance(ev.get("offer"), dict):
                        try:
                            self._emit("hostshare:offer", ev["offer"])
                        except Exception:                    # noqa: BLE001
                            pass
                # 首次上线、断线重连或切换账号时，领取离线期间别人发来的主机
                cur_uid = str(j.get("user") or "")
                if cur_uid and cur_uid != self._share_checked_uid:
                    self._share_checked_uid = cur_uid
                    try:
                        sr = hostshare_req({"action": "list"}, timeout=8)
                        for offer in (sr.get("offers") or []):
                            if isinstance(offer, dict) and offer.get("id"):
                                self._emit("hostshare:offer", offer)
                    except Exception:                        # noqa: BLE001
                        pass
                if cur_uid and account.token() == tok and tok != _LEFT[0] and use_account(cur_uid):
                    self._emit("hosts:synced", {"auto": True})
                from majing.core import devsame
                try:
                    from majing.core import hostsync
                    gone = sorted(hostsync.hidden_devices())
                except Exception:                            # noqa: BLE001
                    gone = []
                sig = json.dumps([sorted((d, p.get("lan_ips"), p.get("lan_port"), p.get("name"), p.get("sshd")) for d, p in peers.items()),
                                  _my_lan_ips(), gone, tok], sort_keys=True)   # 本机换了网络、别的设备删了某台、退出又登录（设备刚被收走），也重新整理
                recheck = (any((p.get("sshd") or {}).get("key") for p in peers.values()) or devsame.want_retry(peers)) and time.time() - self._native_t > NATIVE_RECHECK
                if sig != self._last_sig or recheck or any(ev.get("type") == "peers" for ev in j.get("events") or []):
                    self._last_sig = sig
                    self._native_t = time.time()
                    merged = []
                    try:
                        ok = _sync_hosts(list(peers.values()), merged, tok)
                        for m in merged:                     # 界面正选着被并掉的那条：跟过去
                            self._emit("hosts:merged", m)
                        if ok:
                            self._emit("hosts:synced", {"count": len(peers), "auto": True})
                    except Exception as e:                   # noqa: BLE001
                        log.warning("同步同账号设备到主机列表失败：%s", e)
                    if peers:
                        self._emit("devdisco:peers", self.status())
            except Exception as e:                           # noqa: BLE001
                if j is not None:                            # 上报成功了，是本机处理时出的错：照常等下一轮，别五秒一次地重报
                    log.exception("处理同账号设备列表出错")
                    self._wake.wait(5)
                    self._wake.clear()
                    continue
                with self._lock:
                    self._error = str(e)
                log.info("设备发现上报失败：%s", e)
                self._share_checked_uid = ""
                self._wake.wait(backoff)
                self._wake.clear()
                backoff = min(backoff * 2, 120)


monitor = Monitor()
