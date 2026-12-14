#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""码境工具箱 SSH 主机配置同步服务（放在 www.zuicat.cn 的服务器上，只用 Python 标准库）。

它只存**密文**：桌面和手机客户端在本机加密 SSH 主机配置，再通过此服务交换密文。
身份用码境账号：工具箱在 Authorization 头里带码境的登录凭证，本服务拿它去 code.zuicat.cn 的 /api/auth/me 核对是谁，
每个账号一个文件。接口（nginx 把 /toolbox/api/vault 转到这里，见 README.md）：
  GET    /?ns=hosts  → 免口令三端自动主机同步：{exists,user,rev,sync_key,[blob,updated]}
  PUT    /?ns=hosts  body {base_rev,blob} → {ok,user,rev}；base_rev 过期 → 409 {error,rev}
  DELETE /?ns=hosts  → 备份并清空该账号的主机同步快照
  GET/PUT/DELETE /   → 兼容旧版带同步口令的 wrap+blob 桶（独立文件，互不干扰）
  POST   /?ns=presence → 同账号设备发现（只放内存、不落盘）：
         body {device_id,name,os,lan_ips,lan_port,pub,sshd?,wait}      上报本机地址并长轮询（最多 20 秒）→ {ok,user,me:{pub_ip},peers,events}
                                                                        sshd = 系统 sshd {user,port,key,wan}（工具箱退出后原生 ssh 也能内网直连）
         body {device_id,rev:{to,token,ips,port}}                       请同账号的另一台设备反向连回来（对方长轮询立刻收到 rev 事件）
         有设备 PUT 了 ns=hosts：同账号在线设备的长轮询立刻收到 {type:"hosts",rev} 事件，马上去拉新的主机列表
         body {device_id,bye:true}                                      下线（退出工具箱/解绑账号）
环境变量：LISTEN_HOST(127.0.0.1) LISTEN_PORT(8765) DATA_DIR(/var/lib/toolbox-vault) AUTH_ME_URL(https://code.zuicat.cn/api/auth/me)
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse as urlparse
from urllib import request as urlreq
from urllib.error import HTTPError, URLError

HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
PORT = int(os.environ.get("LISTEN_PORT", "8765"))
DATA = os.environ.get("DATA_DIR", "/var/lib/toolbox-vault")
AUTH = os.environ.get("AUTH_ME_URL", "https://code.zuicat.cn/api/auth/me")
COOKIE = "coderland_session"
MAX_BODY = 8 * 1024 * 1024
LOCK = threading.Lock()
CACHE = {}                    # 凭证哈希 -> (过期时间, {uid, username, name, avatar})；只缓存 60 秒，减少对码境的请求
_USERS_LOADED = False
USERS_IDX = {}                # uid -> {uid, username, name, avatar, devices: [...], seen}
SHARES_LOADED = False
HOST_SHARES = {}              # to_uid -> [offer_dict]
SHARE_TTL = 7 * 86400
SHARE_MAX_PER_USER = 50
SHARE_MAX_HOSTS = 50
SHARE_MAX_BODY = 512 * 1024


def _users_idx_path():
    return os.path.join(DATA, "users_index.json")


def _shares_path():
    return os.path.join(DATA, "host_shares.json")


def _load_users_idx():
    global _USERS_LOADED
    if _USERS_LOADED:
        return
    _USERS_LOADED = True
    try:
        with open(_users_idx_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            USERS_IDX.update(d)
    except Exception:                                        # noqa: BLE001
        pass


def _save_users_idx():
    try:
        os.makedirs(DATA, mode=0o700, exist_ok=True)
        p = _users_idx_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(USERS_IDX, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        os.chmod(p, 0o600)
    except OSError:
        pass


def _record_user(info, device_id=""):
    uid = str(info.get("uid") or "")
    if not uid:
        return
    with LOCK:
        _load_users_idx()
        cur = USERS_IDX.get(uid) or {"uid": uid, "username": "", "name": "", "avatar": "", "devices": [], "seen": 0}
        changed = False
        for k in ("username", "name", "avatar"):
            v = str(info.get(k) or "")
            if v and cur.get(k) != v:
                cur[k] = v
                changed = True
        devs = list(cur.get("devices") or [])
        if device_id and device_id not in devs:
            devs.append(device_id)
            devs = devs[-20:]
            cur["devices"] = devs
            changed = True
        now = int(time.time())
        if changed or now - int(cur.get("seen") or 0) > 3600:
            cur["seen"] = now
            USERS_IDX[uid] = cur
            _save_users_idx()


def _resolve_target(q):
    """把目标用户名 / 账号 ID / 9位设备 ID 解析为 (uid, user_meta)。找不到返回 (None, None)。"""
    key = str(q or "").strip()
    if not key:
        return None, None
    key_l = key.lower()
    # 1) 优先查当前在线设备 ID
    with PCOND:
        for uid, devs in PRES.items():
            if key in devs:
                with LOCK:
                    _load_users_idx()
                    return uid, USERS_IDX.get(uid) or {"uid": uid, "username": "", "name": ""}
            for dev_id in devs:
                if dev_id.lower() == key_l:
                    with LOCK:
                        _load_users_idx()
                        return uid, USERS_IDX.get(uid) or {"uid": uid, "username": "", "name": ""}
    # 2) 查持久化用户索引（用户名 / 设备 ID / uid）
    with LOCK:
        _load_users_idx()
        if key in USERS_IDX:
            return key, USERS_IDX[key]
        for uid, rec in USERS_IDX.items():
            if str(rec.get("username") or "").lower() == key_l:
                return uid, rec
        for uid, rec in USERS_IDX.items():
            for d in rec.get("devices") or []:
                if str(d).lower() == key_l:
                    return uid, rec
    return None, None


def _load_shares():
    global SHARES_LOADED
    if SHARES_LOADED:
        return
    SHARES_LOADED = True
    try:
        with open(_shares_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            HOST_SHARES.update(d)
    except Exception:                                        # noqa: BLE001
        pass


def _save_shares():
    try:
        os.makedirs(DATA, mode=0o700, exist_ok=True)
        p = _shares_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(HOST_SHARES, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        os.chmod(p, 0o600)
    except OSError:
        pass


def _gc_shares(now):
    dirty = False
    for uid in list(HOST_SHARES):
        lst = [o for o in (HOST_SHARES.get(uid) or []) if now - float(o.get("created_at") or 0) <= SHARE_TTL]
        if len(lst) != len(HOST_SHARES.get(uid) or []):
            dirty = True
        if lst:
            HOST_SHARES[uid] = lst[-SHARE_MAX_PER_USER:]
        else:
            HOST_SHARES.pop(uid, None)
    if dirty:
        _save_shares()


def who_info(token):
    """核对凭证，返回 {uid, username, name, avatar}；无效返回 None；码境连不上抛 RuntimeError。"""
    h = hashlib.sha256(token.encode()).hexdigest()
    hit = CACHE.get(h)
    if hit and hit[0] > time.time():
        return hit[1]
    req = urlreq.Request(AUTH, headers={"Cookie": "%s=%s" % (COOKIE, token), "Accept": "application/json",
                                        "Origin": "https://code.zuicat.cn", "User-Agent": "MajingToolbox-vault-sync"})
    try:
        with urlreq.urlopen(req, timeout=8) as r:
            u = (json.loads(r.read().decode("utf-8")).get("user") or {})
    except HTTPError as e:
        if e.code in (401, 403):
            return None
        raise RuntimeError("auth http %d" % e.code)
    except (URLError, ValueError, OSError):
        raise RuntimeError("auth unreachable")
    uid = str(u.get("id") or u.get("username") or "")
    if not uid:
        return None
    avatar = str(u.get("avatar_url") or "")
    if avatar.startswith("/"):
        avatar = "https://code.zuicat.cn" + avatar
    info = {
        "uid": uid,
        "username": str(u.get("username") or ""),
        "name": str(u.get("display_name") or u.get("username") or ""),
        "avatar": avatar,
    }
    if len(CACHE) > 500:
        CACHE.clear()
    CACHE[h] = (time.time() + 60, info)
    _record_user(info)
    return info


def who(token):
    info = who_info(token)
    return info["uid"] if info else None


_MASTER_KEY = None


def _master_key():
    """持久化服务端主密钥（0600），用于为每个码境账号派生独立的 32 字节主机同步密钥。"""
    global _MASTER_KEY
    if _MASTER_KEY is not None:
        return _MASTER_KEY
    with LOCK:
        if _MASTER_KEY is not None:
            return _MASTER_KEY
        os.makedirs(DATA, mode=0o700, exist_ok=True)
        p = os.path.join(DATA, "master.key")
        if os.path.isfile(p):
            with open(p, "rb") as f:
                k = f.read()
            if len(k) == 32:
                _MASTER_KEY = k
                return k
        k = os.urandom(32)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(k)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
        _MASTER_KEY = k
        return k


def sync_key_for(uid):
    raw = hmac.new(_master_key(), ("majing-hostsync-v2:" + str(uid)).encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(raw).decode("ascii")


def path_for(uid, ns=""):
    suffix = ".hosts.json" if ns == "hosts" else ".json"
    return os.path.join(DATA, hashlib.sha256(uid.encode()).hexdigest()[:40] + suffix)


def read(uid, ns=""):
    try:
        with open(path_for(uid, ns), "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def write(uid, doc, ns=""):
    p = path_for(uid, ns)
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    if os.path.exists(p):
        try:
            os.replace(p, p + ".prev")                      # 上一版留一份，万一客户端传坏了能手工找回
        except OSError:
            pass
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    os.chmod(p, 0o600)


# ------------------------------------------------------------------ 同账号设备发现（presence，只在内存里）
PRES_TTL = 75                 # 多久没上报就算离线（客户端每 ≤20 秒长轮询一次）
PRES_WAIT_MAX = 20            # 长轮询最长等待秒数（nginx proxy_read_timeout 30s 之内）
PRES_MAX_WAITERS = 300        # 同时挂起的长轮询上限（超出就不等，立刻返回），防止线程耗尽
PRES_EV_TTL = 30
PCOND = threading.Condition()
PRES = {}                     # uid -> {device_id: {..., seen}}
PEVQ = {}                     # (uid, device_id) -> [event]
_PWAITERS = [0]
_DEV_RE = re.compile(r"^[A-Za-z0-9]{6,20}$")
_IP4_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_B64_RE = re.compile(r"^[A-Za-z0-9+/=]{16,400}$")


def _clean_ips(v, cap=8):
    out = []
    for x in (v if isinstance(v, list) else [])[:16]:
        x = str(x).strip()
        if _IP4_RE.match(x) and all(0 <= int(p) <= 255 for p in x.split(".")) and x not in out:
            out.append(x)
    return out[:cap]


def _pres_gc(now):
    for uid in list(PRES):
        devs = PRES[uid]
        for d in [d for d, v in devs.items() if now - v["seen"] > PRES_TTL]:
            devs.pop(d, None)
        if not devs:
            PRES.pop(uid, None)
    for k in list(PEVQ):
        q = [e for e in PEVQ[k] if now - e.get("ts", 0) <= PRES_EV_TTL]
        if q:
            PEVQ[k] = q
        else:
            PEVQ.pop(k, None)


def _peers(uid, me, now):
    out = []
    for d, v in (PRES.get(uid) or {}).items():
        if d == me or now - v["seen"] > PRES_TTL:
            continue
        out.append({k: v.get(k) for k in ("device_id", "name", "os", "lan_ips", "lan_port", "pub", "pub_ip", "sshd", "seen")})
    return out


def _clean_sshd(v):
    """系统 sshd 信息：{user, port, key(ed25519 公钥 base64), wan("路由器外侧IP:映射端口"，可空)}；不合法就当没有。"""
    if not isinstance(v, dict):
        return None
    user = str(v.get("user") or "").strip()
    key = str(v.get("key") or "").strip()
    try:
        port = int(v.get("port") or 22)
    except (TypeError, ValueError):
        return None
    if not user or len(user) > 64 or re.search(r"[\s\x00-\x1f\x7f\"'#\\/@:]", user) or not _B64_RE.match(key) or not (1 <= port <= 65535):
        return None
    wan = str(v.get("wan") or "").strip()
    m = re.match(r"^((?:\d{1,3}\.){3}\d{1,3}):(\d{1,5})$", wan)
    if not (m and _clean_ips([m.group(1)]) and 1 <= int(m.group(2)) <= 65535):
        wan = ""
    return {"user": user, "port": port, "key": key, "wan": wan}


def _push(uid, dev, ev):
    q = PEVQ.setdefault((uid, dev), [])
    q.append(ev)
    del q[:-20]


def notify_hosts(uid, rev):
    """主机列表有新版本：叫醒同账号所有在线设备的长轮询，让它们马上拉（不用等 45 秒的定时轮询）。"""
    now = time.time()
    with PCOND:
        devs = PRES.get(uid) or {}
        for d in devs:
            q = PEVQ.setdefault((uid, d), [])
            q[:] = [e for e in q if e.get("type") != "hosts"]      # 只留最新的一条
            q.append({"type": "hosts", "rev": int(rev), "ts": now})
            del q[:-20]
        if devs:
            PCOND.notify_all()


def presence(uid, body, client_ip):
    """处理一次 presence 请求，返回响应 dict（可能会在这里长轮询等待）。"""
    dev = str(body.get("device_id") or "").strip()
    if not _DEV_RE.match(dev):
        return 400, {"error": "设备 ID 格式不对。"}
    now = time.time()
    if body.get("bye"):
        with PCOND:
            if (PRES.get(uid) or {}).pop(dev, None) is not None:
                for d in (PRES.get(uid) or {}):
                    _push(uid, d, {"type": "peers", "ts": now})
                PCOND.notify_all()
        return 200, {"ok": True}
    rev = body.get("rev")
    if isinstance(rev, dict):
        to = str(rev.get("to") or "").strip()
        tok = str(rev.get("token") or "").strip()
        try:
            port = int(rev.get("port") or 0)
        except (TypeError, ValueError):
            port = 0
        ips = _clean_ips(rev.get("ips"))
        if not _DEV_RE.match(to) or not re.match(r"^[A-Za-z0-9_-]{16,64}$", tok) or not (1 <= port <= 65535) or not ips:
            return 400, {"error": "反向连接请求格式不对。"}
        with PCOND:
            if to not in (PRES.get(uid) or {}):
                return 200, {"ok": False, "error": "对方设备不在线。"}
            _push(uid, to, {"type": "rev", "from": dev, "token": tok, "ips": ips, "port": port, "ts": now})
            PCOND.notify_all()
        return 200, {"ok": True}

    try:
        lan_port = int(body.get("lan_port") or 0)
    except (TypeError, ValueError):
        lan_port = 0
    pub = str(body.get("pub") or "").strip()
    info = {
        "device_id": dev,
        "name": re.sub(r"[^\w.\- ]", "", str(body.get("name") or ""))[:48] or dev,
        "os": re.sub(r"[^a-z]", "", str(body.get("os") or "").lower())[:8],
        "lan_ips": _clean_ips(body.get("lan_ips")),
        "lan_port": lan_port if 1 <= lan_port <= 65535 else 0,
        "pub": pub if _B64_RE.match(pub) else "",
        "pub_ip": client_ip,
        "sshd": _clean_sshd(body.get("sshd")),
    }
    try:
        wait = max(0.0, min(float(body.get("wait") or 0), PRES_WAIT_MAX))
    except (TypeError, ValueError):
        wait = 0.0
    with PCOND:
        _pres_gc(now)
        devs = PRES.setdefault(uid, {})
        old = devs.get(dev)
        changed = old is None or any(old.get(k) != info[k] for k in ("name", "lan_ips", "lan_port", "pub", "pub_ip", "sshd"))
        devs[dev] = {**info, "seen": now}
        if old is None:
            _record_user({"uid": uid}, device_id=dev)
        if changed:                                         # 新上线或地址变了：叫醒同账号的其它设备，马上重新尝试直连
            for d in devs:
                if d != dev:
                    _push(uid, d, {"type": "peers", "ts": now})
            PCOND.notify_all()
        key = (uid, dev)
        if wait > 0 and not PEVQ.get(key) and _PWAITERS[0] < PRES_MAX_WAITERS:
            _PWAITERS[0] += 1
            try:
                end = time.time() + wait
                while not PEVQ.get(key):
                    left = end - time.time()
                    if left <= 0:
                        break
                    PCOND.wait(left)
            finally:
                _PWAITERS[0] -= 1
            now = time.time()
            if dev in (PRES.get(uid) or {}):
                PRES[uid][dev]["seen"] = now                # 长轮询期间一直算在线
        events = PEVQ.pop(key, [])
        return 200, {"ok": True, "user": uid, "me": {"pub_ip": client_ip}, "peers": _peers(uid, dev, now), "events": events}


def _clean_share_host(h):
    if not isinstance(h, dict):
        return None
    alias = str(h.get("alias") or "").strip()[:64]
    host = str(h.get("host") or "").strip()[:255]
    if not alias or not host:
        return None
    try:
        port = max(1, min(65535, int(h.get("port") or 22)))
    except (TypeError, ValueError):
        port = 22
    addrs = []
    for a in (h.get("addrs") or [])[:16]:
        if isinstance(a, dict) and str(a.get("host") or "").strip():
            ah = str(a.get("host")).strip()[:255]
            if ah.lower().endswith(".rev.majing"):
                continue
            try:
                ap = max(1, min(65535, int(a.get("port") or 22)))
            except (TypeError, ValueError):
                ap = 22
            addrs.append({"host": ah, "port": ap})
    if not addrs:
        addrs = [{"host": host, "port": port}]
    hkeys = []
    for k in (h.get("host_keys") or [])[:16]:
        ks = str(k or "").strip()[:512]
        if ks and ks not in hkeys:
            hkeys.append(ks)
    return {
        "alias": alias,
        "remark": str(h.get("remark") or "").strip()[:80],
        "host": addrs[0]["host"],
        "port": addrs[0]["port"],
        "user": str(h.get("user") or "root").strip()[:64] or "root",
        "addrs": addrs,
        "jump": str(h.get("jump") or "").strip()[:64],
        "password": str(h.get("password") or "")[:512],
        "private_key_pem": str(h.get("private_key_pem") or "")[:16384],
        "host_keys": hkeys,
    }


def hostshare(uinfo, body):
    """主机配置分享（跨账号）：send / list / respond。"""
    uid = uinfo["uid"]
    action = str(body.get("action") or "").strip().lower()
    now = time.time()
    if action == "list":
        with LOCK:
            _load_shares()
            _gc_shares(now)
            offers = list(HOST_SHARES.get(uid) or [])
        return 200, {"ok": True, "offers": offers}

    if action == "send":
        target = str(body.get("target") or "").strip()
        raw_hosts = body.get("hosts")
        if not target:
            return 400, {"error": "请输入对方的 ID 或用户名。"}
        if not isinstance(raw_hosts, list) or not raw_hosts or len(raw_hosts) > SHARE_MAX_HOSTS:
            return 400, {"error": "请选择 1～%d 台要分享的主机。" % SHARE_MAX_HOSTS}
        cleaned = [x for x in (_clean_share_host(h) for h in raw_hosts) if x]
        if not cleaned:
            return 400, {"error": "没有可分享的有效主机配置。"}
        to_uid, to_meta = _resolve_target(target)
        if not to_uid:
            return 404, {"error": "未找到“%s”对应的码境用户（请确认对方已登录码境工具箱）。" % target}
        if to_uid == uid:
            return 400, {"error": "不能将主机分享给自己（你的同账号设备会自动同步）。"}
        offer = {
            "id": secrets.token_hex(12),
            "from_uid": uid,
            "from_user": uinfo.get("username") or uid,
            "from_name": uinfo.get("name") or uinfo.get("username") or uid,
            "from_avatar": uinfo.get("avatar") or "",
            "to_uid": to_uid,
            "hosts": cleaned,
            "created_at": int(now),
        }
        with LOCK:
            _load_shares()
            _gc_shares(now)
            lst = HOST_SHARES.setdefault(to_uid, [])
            lst.append(offer)
            del lst[:-SHARE_MAX_PER_USER]
            _save_shares()
        online_devs = 0
        with PCOND:
            _pres_gc(now)
            devs = PRES.get(to_uid) or {}
            online_devs = len(devs)
            for d in devs:
                _push(to_uid, d, {"type": "hostshare", "offer": offer, "ts": now})
            if devs:
                PCOND.notify_all()
        return 200, {
            "ok": True,
            "id": offer["id"],
            "to_user": (to_meta or {}).get("username") or target,
            "to_name": (to_meta or {}).get("name") or (to_meta or {}).get("username") or target,
            "online_devices": online_devs,
            "count": len(cleaned),
        }

    if action == "respond":
        oid = str(body.get("id") or "").strip()
        decision = str(body.get("decision") or "").strip().lower()
        if not oid or decision not in ("accept", "reject"):
            return 400, {"error": "参数无效。"}
        found = None
        with LOCK:
            _load_shares()
            _gc_shares(now)
            lst = HOST_SHARES.get(uid) or []
            keep = []
            for o in lst:
                if o.get("id") == oid and found is None:
                    found = o
                else:
                    keep.append(o)
            if keep:
                HOST_SHARES[uid] = keep
            else:
                HOST_SHARES.pop(uid, None)
            if found is not None:
                _save_shares()
        if found is None:
            return 404, {"error": "这条分享请求已处理或已过期。"}
        with PCOND:
            devs = PRES.get(uid) or {}
            for d in devs:
                _push(uid, d, {"type": "hostshare_done", "id": oid, "decision": decision, "ts": now})
            if devs:
                PCOND.notify_all()
        return 200, {"ok": True, "decision": decision, "offer": found}

    return 400, {"error": "未知操作。"}


class H(BaseHTTPRequestHandler):
    server_version = "vault-sync"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):                         # 不记请求内容，只记方法、状态
        print("%s %s %s" % (self.command, a[1] if len(a) > 1 else "", self.client_address[0]), flush=True)

    def send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if code >= 400:                                      # 出错时请求体可能没读完：关掉连接，免得剩下的内容被当成下一个请求
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def user_info(self):
        m = re.match(r"^Bearer ([A-Za-z0-9._~+/=-]{10,2048})$", self.headers.get("Authorization", ""))
        if not m:
            self.send(401, {"error": "没有登录凭证。"})
            return None
        try:
            info = who_info(m.group(1))
        except RuntimeError:
            self.send(503, {"error": "暂时连不上码境账号服务，稍后再试。"})
            return None
        if not info:
            self.send(401, {"error": "码境账号登录已失效。"})
            return None
        return info

    def user(self):
        info = self.user_info()
        return info["uid"] if info else None

    def _ns(self):
        qs = urlparse.parse_qs(urlparse.urlsplit(self.path).query)
        return "hosts" if (qs.get("ns") or [""])[0] == "hosts" else ""

    def do_GET(self):
        uid = self.user()
        if uid is None:
            return
        ns = self._ns()
        with LOCK:
            doc = read(uid, ns)
        if ns == "hosts":
            sk = sync_key_for(uid)
            if not doc:
                return self.send(200, {"exists": False, "user": uid, "rev": 0, "sync_key": sk})
            return self.send(200, {"exists": True, "user": uid, "rev": doc["rev"], "sync_key": sk, "blob": doc["blob"], "updated": doc["updated"]})
        if not doc:
            return self.send(200, {"exists": False, "user": uid})
        self.send(200, {"exists": True, "user": uid, "rev": doc["rev"], "wrap": doc["wrap"], "blob": doc["blob"], "updated": doc["updated"]})

    def _client_ip(self):
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):                       # 经 nginx 转发：取 nginx 填的真实来源
            xr = (self.headers.get("X-Real-IP") or "").strip()
            if _IP4_RE.match(xr) or ":" in xr:
                return xr[:45]
        return ip

    def do_POST(self):
        ns = self._ns_raw()
        if ns not in ("presence", "hostshare"):
            return self.send(404, {"error": "不支持的接口。"})
        uinfo = self.user_info()
        if uinfo is None:
            return
        cap = SHARE_MAX_BODY if ns == "hostshare" else 16 * 1024
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > cap:
            self.rfile.read(min(n, cap)) if n > 0 else None
            return self.send(413, {"error": "数据太大或为空。"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            assert isinstance(body, dict)
        except Exception:                                   # noqa: BLE001
            return self.send(400, {"error": "请求格式不对。"})
        if ns == "hostshare":
            code, obj = hostshare(uinfo, body)
        else:
            code, obj = presence(uinfo["uid"], body, self._client_ip())
        self.send(code, obj)

    def _ns_raw(self):
        qs = urlparse.parse_qs(urlparse.urlsplit(self.path).query)
        return (qs.get("ns") or [""])[0]

    def do_PUT(self):
        uid = self.user()
        if uid is None:
            return
        ns = self._ns()
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            self.rfile.read(min(n, MAX_BODY)) if n > 0 else None
            return self.send(413, {"error": "数据太大或为空。"})
        try:
            b = json.loads(self.rfile.read(n).decode("utf-8"))
            base, blob = int(b["base_rev"]), b["blob"]
            assert isinstance(blob, dict) and isinstance(blob.get("ct"), str) and isinstance(blob.get("nonce"), str)
            if ns == "hosts":
                wrap = None
            else:
                wrap = b["wrap"]
                assert isinstance(wrap, dict)
        except Exception:                                   # noqa: BLE001
            return self.send(400, {"error": "请求格式不对。"})
        with LOCK:
            cur = read(uid, ns)
            rev = cur["rev"] if cur else 0
            if base != rev:
                return self.send(409, {"error": "服务器上有更新的版本。", "rev": rev})
            doc = {"rev": rev + 1, "blob": blob, "updated": int(time.time())}
            if wrap is not None:
                doc["wrap"] = wrap
            write(uid, doc, ns)
        if ns == "hosts":
            notify_hosts(uid, rev + 1)
        self.send(200, {"ok": True, "user": uid, "rev": rev + 1})

    def do_DELETE(self):
        uid = self.user()
        if uid is None:
            return
        ns = self._ns()
        with LOCK:
            try:
                os.replace(path_for(uid, ns), path_for(uid, ns) + ".deleted")   # 先改名留一份，不直接抹掉；确认没问题后可手工清理
            except FileNotFoundError:
                pass
        self.send(200, {"ok": True})


if __name__ == "__main__":
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    print("vault-sync 监听 %s:%d 数据目录 %s" % (HOST, PORT, DATA), flush=True)
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
