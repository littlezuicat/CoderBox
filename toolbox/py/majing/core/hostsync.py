# -*- coding: utf-8 -*-
"""Windows / macOS / Android 三端 SSH 设备免口令全自动云同步。

设计要点：
· 登录工具箱账号即自动启用同步，无需同步口令、无需手动点同步按钮。
· 服务端端点：https://www.zuicat.cn/toolbox/api/vault?ns=hosts（与旧版口令库彻底隔离）。
· 每账号由服务端主密钥派生独立 32 字节 AES-256-GCM 同步密钥（HTTPS + Bearer token 鉴权下发），
  云端落盘始终为 AES-256-GCM 密文（BLOB_AAD=b"majing-sync-blob-v1"），与 Android 端字节级兼容。
· Schema "majing-hosts-v1"：同步主机列表、多 IP 池、跳板机（拓扑排序写入）、主机密码、共享设备及删除墓碑。
· **私钥不上传也不接收**：每台设备用自己的密钥，拿到同步来的密码后由工具箱自己连上去配（api._auto_setup_key）。
  同步绝不读写本机的密钥文件；云端快照里的 ssh_key 字段留空，只为旧版和安卓端能照常解析。
· 自动触发：应用启动、工具箱账号登录、本地增删改主机/共享设备（防抖），
  以及每 45 秒静默轮询（通过 rev + 内容哈希跳过无效 PUT，远端有变更实时推送 hosts:synced 刷新界面）。

主机跟着账号走（2026-12-24 用户定的，规则见 docs/共享与同步.md）：hostsync_meta.json 里
· acct 现在是哪个账号（第一次同步成功前不知道，先记成 "*"；登录过期不清，退出登录才清）；
· owner[主机] 属于哪个账号，没有就是只在本机的，绝不上传、也不受云端的删除影响；
· orig 登录前就在这台电脑上的，退出时不删；
· names[本机名字] = 云端名字，只在两台不同的机器重名、本机给后来的加了 -2 时才有；
· acc[账号] = {deleted 删除记录, stored 云端已经有的主机和时间, local 用户选了只留在本机的}。deleted、stored 按云端名字记，其余按本机名字。
"""
import base64
import hashlib
import random
import json
import logging
import os
import sys
import threading
import time

import requests
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from majing import APP_VERSION
from majing.core import account, sshhosts

log = logging.getLogger("majing.hostsync")
SCHEMA = "majing-hosts-v1"
WRAP_AAD = b"majing-sync-wrap-v1"
BLOB_AAD = b"majing-sync-blob-v1"
POLL_INTERVAL = 45
DEBOUNCE_SECS = 0.6
TOMBSTONE_TTL = 90 * 86400
MAX_TOMBSTONES = 500
STRIP_GAP = 86400            # 云端还有私钥时隔多久清一次：旧版设备会再传上来，次次都清就会互相来回上传
NO_KEY = {"private_pem": "", "public_ssh": "", "updated_at": 0}
_LOCK = threading.RLock()


class HostSyncError(Exception):
    pass


def base_url():
    return (os.environ.get("MAJING_SYNC_URL") or "https://www.zuicat.cn/toolbox/api/vault").rstrip("/")


def auto_url():
    u = base_url()
    return u if "ns=hosts" in u else (u + ("&" if "?" in u else "?") + "ns=hosts")


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _unb64(s):
    return base64.b64decode(s.encode("ascii"))


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path():
    return os.path.join(_data_dir(), "hostsync_state.json")


def _legacy_state_path():
    return os.path.join(_data_dir(), "hostsync.bin")


def _meta_path():
    return os.path.join(_data_dir(), "hostsync_meta.json")


def _chmod_private(path, mode=0o600):
    if sys.platform != "win32":
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def _replace(tmp, dst):
    """Windows 上目标文件正被读着（界面在查状态、杀毒在扫）时替换会报“拒绝访问”，等一下再试。"""
    for i in range(20):
        try:
            return os.replace(tmp, dst)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)


def _load_state():
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _save_state(st):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    _chmod_private(tmp, 0o600)
    _replace(tmp, _state_path())


def _load_meta():
    try:
        with open(_meta_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:                                        # noqa: BLE001
        d = None
    d = d if isinstance(d, dict) else {}
    for k, v in (("updated", {}), ("owner", {}), ("orig", []), ("names", {}), ("jump_hint", {}), ("acct", "")):
        d.setdefault(k, v)
    if "acc" not in d:
        _adopt_old(d)
    return d


def _adopt_old(m):
    """2.1.47 以前不分账号：登录着升上来的，现有主机和删除记录都算这个账号的；没登录的算本机的，那时的删除记录分不清是谁的，不要了
    （真在账号里删过的，云端自己有记录）。"""
    m["acc"] = {}
    gone = m.pop("deleted", None) or {}
    uid = str(_load_state().get("user") or "")
    if uid:
        m["acct"] = uid
        m["owner"] = {k: uid for k in m["updated"] if not k.startswith(DEV_PREFIX)}
        m["acc"][uid] = {"deleted": gone, "stored": {k: 0 for k in m["owner"]}, "local": []}


def _me(m):
    """现在登录的账号；登录了但还没同步过、不知道是谁时是 "*"，没登录是空串。"""
    return m.get("acct") or ("*" if account.token() else "")


def _acc(m, uid):
    a = m.setdefault("acc", {}).setdefault(uid, {})
    for k, v in (("deleted", {}), ("stored", {}), ("local", [])):
        a.setdefault(k, v)
    return a


def _cloud(m, alias):
    return (m.get("names") or {}).get(alias) or alias


def _save_meta(m):
    # 清理过于古老的墓碑，避免体积无限增长
    for a in (m.get("acc") or {}).values():
        del_map = a.get("deleted") or {}
        if len(del_map) > MAX_TOMBSTONES:
            cutoff = int(time.time()) - TOMBSTONE_TTL
            kept = sorted(((k, int(v or 0)) for k, v in del_map.items() if int(v or 0) >= cutoff), key=lambda x: x[1], reverse=True)[:MAX_TOMBSTONES]
            a["deleted"] = dict(kept)
    tmp = _meta_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    _chmod_private(tmp, 0o600)
    _replace(tmp, _meta_path())


def _next_rev(m, alias, uid):
    d = int(_acc(m, uid)["deleted"].get(_cloud(m, alias)) or 0) if uid else 0
    return max(int(time.time()), max(int(m["updated"].get(alias) or 0), d) + 1)


def _real_hosts():
    """能同步的主机：不算自动发现的同账号设备和临时共享。"""
    return [h for h in sshhosts.list_hosts() if not h.get("auto") and not h.get("temp_share")]


def _ensure_local_baseline(meta):
    """给没登记过的主机补时间。登录期间冒出来的（直接改 ssh config、VS Code 或命令行加的）就是新建的，算这个账号的；
    其余补一个固定基准时间（config mtime 或 1），绝不用 now，防止覆盖其他端的新修改。返回有没有新归到账号里的。"""
    upd_map = meta["updated"]
    try:
        base_ts = max(1, int(os.path.getmtime(sshhosts._config_path())))
    except OSError:
        base_ts = 1
    dirty = took = False
    for h in _real_hosts():
        alias = h["alias"]
        if alias not in upd_map:
            if meta.get("acct"):
                _take(meta, alias, meta["acct"])
                took = True
            else:
                upd_map[alias] = base_ts
            dirty = True
    if dirty:
        _save_meta(meta)
    return took


def _take(m, alias, uid):
    """这台主机归这个账号。云端名字和本机一样；已经被账号里另一台占着的就换一个。"""
    a = _acc(m, uid)
    m["names"].pop(alias, None)
    m["owner"][alias] = uid
    used = {_cloud(m, x) for x, o in m["owner"].items() if o == uid and x != alias}
    if alias in used:
        m["names"][alias] = sshhosts._unique_alias(alias, used | set(a["stored"]))
    c = _cloud(m, alias)
    m["updated"][alias] = _next_rev(m, alias, uid)
    a["stored"].pop(c, None)                                 # 云端要是已经有一台同名的，合并时会看是不是同一台机器（刚删掉又加回来的有删除记录，不会认错）


def _drop(m, alias):
    for k in ("updated", "owner", "names", "jump_hint"):
        m[k].pop(alias, None)
    m["orig"] = [x for x in m["orig"] if x != alias]
    for a in m["acc"].values():
        a["local"] = [x for x in a.get("local") or [] if x != alias]


def mark_host_updated(alias, new=False):
    """主机改过了。new：这是刚新建的，登录着就归到账号里。"""
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        m = _load_meta()
        me = _me(m)
        if alias.startswith(DEV_PREFIX):
            if me:
                m["updated"][alias] = _next_rev(m, alias, me)
                _acc(m, me)["deleted"].pop(alias, None)
        elif me and (new or (me != "*" and alias not in m["updated"])):
            _take(m, alias, me)
        else:
            o = m["owner"].get(alias) or ""
            m["updated"][alias] = _next_rev(m, alias, o)
            if o:
                _acc(m, o)["deleted"].pop(_cloud(m, alias), None)
        _save_meta(m)
    monitor.schedule()


def _bury(m, alias, uid):
    """给账号 uid 留一条删除记录。刚登录还不知道是谁时先记在 "*" 下，连同这台主机原来是谁的，第一次同步时再对。"""
    c = _cloud(m, alias)
    ts = _next_rev(m, alias, uid)
    me = _me(m)
    a = _acc(m, me)
    a["deleted"][c] = max(ts, int(a["deleted"].get(c) or 0) + 1)
    if me == "*":
        a.setdefault("by", {})[c] = uid


def mark_host_deleted(alias):
    """主机删掉了。只有登录着、并且是这个账号的，云端和其他设备才跟着删；没登录时只删本机的（用户定的）。"""
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        m = _load_meta()
        me = _me(m)
        o = me if alias.startswith(DEV_PREFIX) else m["owner"].get(alias) or ""
        if me and o and (o == me or me == "*"):
            _bury(m, alias, o)
        _drop(m, alias)
        _save_meta(m)
    monitor.schedule()


def mark_host_renamed(old, new):
    """主机改名：归谁、是不是原来就有的都跟着走；在账号里的，云端也换成新名字。"""
    with _LOCK:
        m = _load_meta()
        me = _me(m)
        o = m["owner"].get(old) or ""
        orig = old in m["orig"]
        local = [u for u, a in m["acc"].items() if old in (a.get("local") or [])]
        hint = m["jump_hint"].get(old)
        if o and me and (o == me or me == "*"):
            _bury(m, old, o)
        _drop(m, old)
        if o:
            _take(m, new, o)
        else:
            m["updated"][new] = int(time.time())
        if orig:
            m["orig"].append(new)
        for u in local:
            _acc(m, u)["local"].append(new)
        if hint:
            m["jump_hint"][new] = hint
        _save_meta(m)
    monitor.schedule()


DEV_PREFIX = "@dev:"        # 自动发现的同账号设备：各设备上别名不同，删除标记按设备 ID 记，借墓碑表同步到所有设备（安卓端原样保留）


def mark_device_deleted(dev):
    dev = (dev or "").strip()
    if dev:
        from majing.core import devsame
        mark_host_deleted(DEV_PREFIX + dev)
        for alias in devsame.moved_aliases(dev):             # 手动加的主机暂时走设备通道：云端还有它原来那份，一起删
            mark_host_deleted(alias)


def hidden_devices():
    """在任意一台同账号设备上删掉过的自动设备 ID（不加锁：元数据文件是整体替换写入的）。"""
    m = _load_meta()
    me = _me(m)
    upd = m.get("updated") or {}
    return {k[len(DEV_PREFIX):] for k, v in (_acc(m, me)["deleted"] if me else {}).items()
            if k.startswith(DEV_PREFIX) and int(v or 0) > int(upd.get(k) or 0)}


# ------------------------------------------------------------------ 两堆：已同步的、只在本机的
def annotate(hosts):
    """给 list_hosts 的结果加 synced：在账号里的（同账号设备也算）。没登录、或者刚登录还没对上账号时都算本机的。"""
    m = _load_meta()
    me = m.get("acct") or ""
    for h in hosts:
        h["synced"] = bool(me) and (bool(h.get("auto")) or m["owner"].get(h["alias"]) == me)


def signed_in():
    """有没有账号在用：登录过期不算退出。"""
    return bool(_me(_load_meta()))


def pending():
    """登录后还没问过用户的本机主机：账号里没有，也没说过只留在本机。第一次同步完才知道有哪些。"""
    from majing.core import devdisco
    with _LOCK:
        m = _load_meta()
        me = m.get("acct") or ""
        if not me or not account.token() or _load_state().get("user") != me:
            return []
        local = set(_acc(m, me)["local"])
        return [h for h in _real_hosts() if m["owner"].get(h["alias"]) != me and h["alias"] not in local and not devdisco.is_self_host(h)]


def choose(aliases, up):
    """用户答了：这几台同步到云端，还是只留在本机。"""
    want = set(aliases or [])
    with _LOCK:
        todo = [h["alias"] for h in pending() if h["alias"] in want]
        m = _load_meta()
        me = m.get("acct") or ""
        for alias in todo:
            if up:
                _take(m, alias, me)
                m["orig"] = sorted(set(m["orig"]) | {alias})
            else:
                _acc(m, me)["local"].append(alias)
        if todo:
            _save_meta(m)
    if todo:
        log.info("本机的 %d 台主机%s", len(todo), "同步到云端" if up else "只留在本机")
        monitor.trigger_now()
    return todo


def leaving():
    """退出登录时可以从本机删掉的：账号里的，登录前就在这台电脑上的除外。"""
    m = _load_meta()
    me = m.get("acct") or ""
    return [h for h in sshhosts.list_hosts() if me and m["owner"].get(h["alias"]) == me and h["alias"] not in m["orig"] and not h.get("temp_share")]


def unsaved(aliases):
    """其中最新的样子还没存到云端的。"""
    m = _load_meta()
    st = _acc(m, m.get("acct") or "*")["stored"]
    return [a for a in aliases if int(st.get(_cloud(m, a), -1)) < int(m["updated"].get(a) or 1)]


def forget_hosts(aliases):
    """已经从本机删掉的：忘掉归属，但不留删除记录，云端那份还在。"""
    with _LOCK:
        m = _load_meta()
        for a in aliases:
            _drop(m, a)
        _save_meta(m)


def _enter(m, uid):
    """同步时才知道登录的是哪个账号。返回是不是刚换过来的。"""
    star = m["acc"].pop("*", None)
    if m.get("acct") == uid and not star:
        return False
    _ensure_local_baseline({**m, "acct": ""})                # 这时已经在本机的都是登录前的，不能当成登录后新建的
    m["acct"] = uid
    a = _acc(m, uid)
    for c, ts in ((star or {}).get("deleted") or {}).items():
        if (star.get("by") or {}).get(c, "*") in ("*", uid):
            a["deleted"][c] = max(int(ts), int(a["deleted"].get(c) or 0))
    for k in [k for k, o in m["owner"].items() if o == "*"]:
        _take(m, k, uid)
    _save_meta(m)
    return True


# ------------------------------------------------------------------ 加密（保持与 Android HostSyncCrypto.kt 字节级兼容）
def _kdf(password, salt, t=3, m=64, p=4):
    return Argon2id(salt=salt, length=32, iterations=t, lanes=p, memory_cost=m * 1024).derive(password.encode("utf-8"))


def make_wrap(password, k):
    salt, nonce = os.urandom(16), os.urandom(12)
    ct = AESGCM(_kdf(password, salt)).encrypt(nonce, k, WRAP_AAD)
    return {"kdf": "argon2id", "t": 3, "m": 64, "p": 4, "salt": _b64(salt), "nonce": _b64(nonce), "ct": _b64(ct)}


def open_wrap(password, wrap):
    try:
        key = _kdf(password, _unb64(wrap["salt"]), int(wrap.get("t", 3)), int(wrap.get("m", 64)), int(wrap.get("p", 4)))
        return AESGCM(key).decrypt(_unb64(wrap["nonce"]), _unb64(wrap["ct"]), WRAP_AAD)
    except InvalidTag:
        raise HostSyncError("同步口令不正确。")
    except Exception:
        raise HostSyncError("云端同步数据格式不对。")


def seal(k, snap):
    nonce = os.urandom(12)
    raw = json.dumps(snap, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return {"v": 1, "nonce": _b64(nonce), "ct": _b64(AESGCM(k).encrypt(nonce, raw, BLOB_AAD))}


def unseal(k, blob):
    try:
        return json.loads(AESGCM(k).decrypt(_unb64(blob["nonce"]), _unb64(blob["ct"]), BLOB_AAD).decode("utf-8"))
    except Exception:
        raise HostSyncError("云端同步密文校验失败。")


def _canonical_hash(snap):
    """计算快照规范化内容的 SHA-256，用于跳过无实质变动的 PUT。密钥相关的不算：那是各设备自己的事，不值得为它上传。"""
    hosts = sorted(
        (
            {
                "alias": h.get("alias") or "",
                "host": h.get("host") or "",
                "port": int(h.get("port") or 22),
                "user": h.get("user") or "root",
                "password": h.get("password") or "",
                "extra_addrs": list(h.get("extra_addrs") or []),
                "proxy_jump": h.get("proxy_jump") or "",
                "note": h.get("note") or "",
                "pinned": bool(h.get("pinned")),
                "is_share": bool(h.get("is_share")),
                "share_code": h.get("share_code") or "",
                "updated_at": int(h.get("updated_at") or 0),
            }
            for h in (snap.get("hosts") or [])
        ),
        key=lambda x: x["alias"].lower(),
    )
    norm = {
        "schema": snap.get("schema") or SCHEMA,
        "hosts": hosts,
        "deleted": {k: int(v or 0) for k, v in sorted((snap.get("deleted") or {}).items())},
    }
    return hashlib.sha256(json.dumps(norm, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _req(method, body=None, token=None):
    tok = token or account.token()
    if not tok:
        raise HostSyncError("还没有登录。")
    r = None
    for attempt in range(4):
        try:
            r = requests.request(
                method,
                auto_url(),
                json=body,
                timeout=20,
                headers={"Authorization": "Bearer " + tok, "User-Agent": "MajingToolbox/" + APP_VERSION, "Accept": "application/json"},
            )
        except requests.RequestException:
            raise HostSyncError("连不上同步服务器，请检查网络。")
        # 服务器的限流是“每个来源 IP 每分钟 60 次”，而经隧道进来时所有设备的来源都是 127.0.0.1，大家共用一份额度：
        # 被限流（429）就错开几秒再试，不要立刻算失败
        if r.status_code != 429:
            break
        time.sleep(4 + attempt * 5 + random.random() * 4)
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code == 401:
        raise HostSyncError("登录已失效，请重新登录。")
    if not isinstance(j, dict):
        raise HostSyncError("同步服务不可用（%d）。" % r.status_code)
    if r.status_code == 409:
        return 409, j
    if r.status_code >= 400:
        raise HostSyncError(j.get("error") or "同步服务器出错（%d）。" % r.status_code)
    return r.status_code, j


def _export_local_snapshot():
    meta = _load_meta()
    _ensure_local_baseline(meta)
    me = _me(meta) or "*"
    upd_map = meta.get("updated") or {}
    jump_hint = meta.get("jump_hint") or {}        # 同步下来时本机没有那台跳板而去掉的跳板设置：上传时原样带回去，别让云端那份丢掉
    pw_map = sshhosts._load_pw()
    hosts_out = []
    for h in sorted(sshhosts.list_hosts(), key=lambda x: x["alias"].lower()):
        alias = h["alias"]
        if h.get("auto") or h.get("temp_share") or meta["owner"].get(alias) != me:
            continue                                         # 自动发现的同账号设备、临时共享会话、不是这个账号的不上云
        addrs = h.get("addrs") or []
        extra = []
        for a in addrs[1:]:
            ah = a.get("host") or ""
            ap = int(a.get("port") or 22)
            if ah:
                extra.append(ah if ap == 22 else "%s:%d" % (ah, ap))
        is_share = (h.get("host") == "code.zuicat.cn" and int(h.get("port") or 22) == 41764)
        hosts_out.append({
            "alias": _cloud(meta, alias),
            "host": h.get("host") or "",
            "port": int(h.get("port") or 22),
            "user": h.get("user") or "root",
            "password": pw_map.get(alias) or "",
            "extra_addrs": extra,
            "proxy_jump": _cloud(meta, h["jump"]) if h.get("jump") else jump_hint.get(alias, ""),
            "note": h.get("remark") or "",
            "pinned": bool(h.get("pinned")),
            "pinned_at": int(h.get("pinned_at") or 0),
            "shared_key_pem": "",
            "is_share": is_share,
            "share_code": h.get("user") if is_share else "",
            "use_common_key": bool(h.get("common_key")),
            "updated_at": int(upd_map.get(alias) or 1),
        })

    return {
        "schema": SCHEMA,
        "hosts": hosts_out,
        "deleted": {k: int(v or 0) for k, v in _acc(meta, me)["deleted"].items()},
        "ssh_key": dict(NO_KEY),
    }


def _topo_order(remote_hosts, existing_aliases):
    """按跳板机依赖做拓扑排序，确保跳板主机先写入 ~/.ssh/config，避免 save_host 校验跳板不存在而失败。"""
    ready = set(existing_aliases)
    pending = list(remote_hosts)
    ordered = []
    while pending:
        progressed = False
        nxt = []
        for rh in pending:
            alias = (rh.get("alias") or "").strip()
            jump = (rh.get("proxy_jump") or "").strip()
            if not jump or jump in ready:
                ordered.append((rh, True))
                if alias:
                    ready.add(alias)
                progressed = True
            else:
                nxt.append(rh)
        if not progressed:
            # 跳板已不存在或存在环：去掉无效 jump 兜底写入，不丢主机
            for rh in nxt:
                ordered.append((rh, False))
            break
        pending = nxt
    return ordered


def _addrs_of(rh):
    addrs = [{"host": rh.get("host") or "", "port": int(rh.get("port") or 22)}]
    for ex in (rh.get("extra_addrs") or []):
        ex = str(ex).strip()
        if not ex:
            continue
        if ":" in ex and not ex.startswith("["):
            eh, ep = ex.rsplit(":", 1)
            addrs.append({"host": eh, "port": int(ep) if ep.isdigit() else 22})
        else:
            addrs.append({"host": ex, "port": 22})
    return addrs


def _same_machine(h, rh):
    """同名的本机主机 h 和云端主机 rh 是不是同一台：有共同的地址，登录用户也一样。"""
    key = lambda a: (str(a["host"]).lower(), int(a.get("port") or 22))
    mine = {key(a) for a in (h.get("addrs") or []) + [h] if a.get("host")}
    return (h.get("user") or "root") == (rh.get("user") or "root") and any(key(a) in mine for a in _addrs_of(rh))


def _place(meta, remote_hosts, moved):
    """给云端的每台主机定下在本机叫什么。返回 {云端名字: 本机名字}，本机不该有的不在里面。
    账号里的对账号里的；本机另有一台同名的：同一台机器就认下来（两边内容都不动），不同的机器两台都留，后来的加 -2。"""
    me = _me(meta) or "*"
    a = _acc(meta, me)
    local = {h["alias"]: h for h in sshhosts.list_hosts()}
    owned = {_cloud(meta, x): x for x in local if meta["owner"].get(x) == me}
    clouds = {(rh.get("alias") or "").strip() for rh in remote_hosts}
    out = {}

    def beside(c):                                           # 本机已有一台不同的机器叫这个名字
        n = sshhosts._unique_alias(c, set(local) | clouds | set(out.values()))
        meta["names"][n] = c
        log.info("本机已有一台不同的主机叫 %s，账号里的那台在这台电脑上叫 %s", c, n)
        return n

    for rh in remote_hosts:
        c = (rh.get("alias") or "").strip()
        al = owned.get(c)
        if al:
            if al not in moved and not local[al].get("auto") and c not in a["stored"] and not _same_machine(local[al], rh):
                # 本机刚新建、还没传上去，别的设备已经有一台同名的
                meta["names"][al] = sshhosts._unique_alias(c, clouds | set(owned))
                al = beside(c)
        elif c not in local:
            al = c
            meta["names"].pop(c, None)
        elif c in moved or local[c].get("auto"):
            continue                                         # 本机同名的是自动发现的同账号设备，不让云端主机覆盖它
        elif meta["owner"].get(c) != me and _same_machine(local[c], rh):
            al = c
            meta["names"].pop(c, None)
            meta["owner"][c] = me
            meta["orig"] = sorted(set(meta["orig"]) | {c})
            meta["updated"][c] = int(rh.get("updated_at") or 0) or 1
        else:
            al = beside(c)
        out[c] = al
    return out


def _merge_remote(remote):
    """合并远端快照到本地 ~/.ssh/config。返回主机有没有变。云端带来的私钥（旧版传的）一律不用。"""
    if not isinstance(remote, dict) or remote.get("schema") != SCHEMA:
        return False
    meta = _load_meta()
    hosts_changed = _ensure_local_baseline(meta)
    me = _me(meta) or "*"
    upd_map = meta["updated"]
    del_map = _acc(meta, me)["deleted"]

    # 1) 合并删除墓碑
    for k, ts in (remote.get("deleted") or {}).items():
        ts = int(ts or 0)
        if ts > int(del_map.get(k) or 0):
            del_map[k] = ts

    # 2) 筛选需要写入的远端主机并按跳板依赖拓扑排序
    kp = sshhosts.key_path()
    pw_map = sshhosts._load_pw()
    from majing.core import devsame
    moved = devsame.moved_aliases()
    alive = []
    for rh in (remote.get("hosts") or []):
        alias = (rh.get("alias") or "").strip()
        if not alias:
            continue
        if any(str(x).lower().split(":")[0].endswith(".rev.majing") for x in (rh.get("extra_addrs") or [])):
            continue                                         # 别的版本误传上来的自动设备，不落地
        del_ts = int(del_map.get(alias) or 0)
        if del_ts > 0 and del_ts >= int(rh.get("updated_at") or 0):
            continue
        alive.append(rh)
    before = dict(meta["owner"])
    place = _place(meta, alive, moved)
    hosts_changed = hosts_changed or meta["owner"] != before
    local_by_alias = {h["alias"]: h for h in sshhosts.list_hosts()}
    to_write = []
    for rh in alive:
        al = place.get((rh.get("alias") or "").strip())
        if not al or al in moved or (local_by_alias.get(al) or {}).get("auto"):
            continue
        if al not in local_by_alias or int(rh.get("updated_at") or 0) > int(upd_map.get(al) or 0):
            jump = (rh.get("proxy_jump") or "").strip()
            to_write.append({**rh, "alias": al, "proxy_jump": place.get(jump, jump), "cloud_jump": jump})

    for rh, keep_jump in _topo_order(to_write, set(local_by_alias.keys())):
        alias = rh["alias"]
        r_ts = int(rh.get("updated_at") or 0)
        existing = local_by_alias.get(alias)
        # 用哪把密钥是各设备自己的事：已有的主机保持本机原来的；新来的先用密码连，连上后工具箱自己配（没有密码的只能试本机的通用密钥）
        if existing:
            ident = existing.get("identity", "")
        else:
            ident = kp if (rh.get("use_common_key") and not rh.get("password") and os.path.isfile(kp)) else ""
        payload = {
            "alias": alias,
            "host": rh.get("host") or "",
            "port": int(rh.get("port") or 22),
            "user": rh.get("user") or "root",
            "jump": rh["proxy_jump"] if keep_jump else "",
            "addrs": _addrs_of(rh),
            "identity": ident,
            "remark": str(rh.get("note") or ""),
            "pinned": bool(rh.get("pinned")),
            "pinned_at": int(rh.get("pinned_at") or 0),
        }
        r_pw = rh.get("password") or ""
        if r_pw:
            payload["password"] = r_pw
        try:
            saved = sshhosts.save_host(payload)
            # 跳板是本机没有的主机（常见：另一台电脑把“这台设备自己”设成跳板，本机直连就行）：去掉但记下来，上传时带回去
            if rh["cloud_jump"] and not keep_jump:
                meta["jump_hint"][alias] = rh["cloud_jump"]
            else:
                meta["jump_hint"].pop(alias, None)
            if not r_pw and pw_map.get(alias):
                sshhosts.clear_password(alias)
            local_by_alias[alias] = saved
            meta["owner"][alias] = me
            upd_map[alias] = r_ts or int(time.time())
            hosts_changed = True
        except Exception as e:                               # noqa: BLE001
            log.warning("合并远端主机 %s 失败：%s", alias, e)

    # 3) 执行远端删除墓碑（同秒删除优先，与 Android isHostDeleted 保持一致）；只在本机的不受影响
    for alias, h in list(local_by_alias.items()):
        if h.get("auto") or meta["owner"].get(alias) != me:
            continue                                         # 自动发现的同账号设备只由本机 devdisco 管
        del_ts = int(del_map.get(_cloud(meta, alias)) or 0)
        if del_ts > 0 and del_ts >= int(upd_map.get(alias) or 0):
            try:
                sshhosts.delete_host(alias)
                _drop(meta, alias)
                hosts_changed = True
            except Exception as e:                           # noqa: BLE001
                log.warning("删除已移除主机 %s 失败：%s", alias, e)

    here = {h["alias"] for h in sshhosts.list_hosts()}
    meta["names"] = {k: v for k, v in meta["names"].items() if k in here}
    _save_meta(meta)
    return hosts_changed


def _collides(remote):
    """本机有还没传上去的新主机，云端正好也有同名的：版本号没变也得先合并一次，不能直接盖过去。"""
    m = _load_meta()
    me = _me(m) or "*"
    st = _acc(m, me)["stored"]
    there = {h.get("alias") for h in remote.get("hosts") or []}
    return any(o == me and _cloud(m, a) in there and _cloud(m, a) not in st for a, o in m["owner"].items())


def _note_stored(snap):
    """记下云端现在有哪些主机。"""
    m = _load_meta()
    a = _acc(m, _me(m) or "*")
    new = {h["alias"]: int(h.get("updated_at") or 0) for h in snap.get("hosts") or [] if h.get("alias")}
    if a["stored"] != new:
        a["stored"] = new
        _save_meta(m)


def _has_keys(snap):
    return bool((snap.get("ssh_key") or {}).get("private_pem") or any(h.get("shared_key_pem") for h in snap.get("hosts") or []))


def _settle(local, remote):
    """准备上传的快照：每一项只有本机确实更新时才用本机的，时间打平或云端更新就保留云端那份（只去掉里面的私钥）。
    两台设备对同一台主机时间相同、内容不同时（比如一台配好了通用密钥、另一台没有），谁都不会再去盖对方——
    以前这种情况两台会无限互相上传（2026-12-22 查到：每小时约 370 版）。"""
    out = {**local, "ssh_key": dict(NO_KEY)}
    if not remote:
        return out
    rdel = {k: int(v or 0) for k, v in (remote.get("deleted") or {}).items()}
    out["deleted"] = dict(rdel)
    for k, v in (local.get("deleted") or {}).items():
        out["deleted"][k] = max(int(v or 0), rdel.get(k, 0))
    ts = lambda h: int(h.get("updated_at") or 0)
    merged = {h["alias"]: h for h in local.get("hosts") or []}
    for rh in remote.get("hosts") or []:
        alias = (rh.get("alias") or "").strip()
        if not alias or (out["deleted"].get(alias) or 0) >= max(1, ts(rh)):
            continue                                         # 已经删掉的不带回去
        if alias not in merged or ts(rh) >= ts(merged[alias]):
            merged[alias] = {**rh, "shared_key_pem": ""}     # 本机没写进去的（跟自动设备同名、信息不合法）也原样留在云端
    out["hosts"] = sorted((h for h in merged.values() if (out["deleted"].get(h["alias"]) or 0) < max(1, ts(h))), key=lambda h: h["alias"].lower())
    return out


def _sync_once():
    """执行一次免口令双向同步（拉取合并 + 有实质变更才上传）。"""
    tok = account.token()
    if not tok:
        return {"ok": False, "logged_in": False, "changed": False}
    with _LOCK:
        st = _load_state()
        hosts_changed = False
        for _ in range(4):
            _, remote = _req("GET", token=tok)
            user = str(remote.get("user") or "")
            sk_b64 = str(remote.get("sync_key") or "")
            if not sk_b64:
                raise HostSyncError("同步服务器未下发同步密钥，请先升级同步服务。")
            k = _unb64(sk_b64)
            exists = bool(remote.get("exists"))
            rev = int(remote.get("rev") or 0) if exists else 0

            # 换了账号：重置同步游标；上一个账号的主机还是它的，不并进来
            if st.get("user") and user and st.get("user") != user:
                st = {}
            hosts_changed = _enter(_load_meta(), user) or hosts_changed

            remote_hash = ""
            if exists:
                remote_snap = unseal(k, remote["blob"])
                remote_hash = _canonical_hash(remote_snap)
                if rev != int(st.get("rev") or 0) or st.get("user") != user or _collides(remote_snap):
                    hosts_changed = _merge_remote(remote_snap) or hosts_changed

            hosts_changed = _ensure_local_baseline(_load_meta()) or hosts_changed
            local = _export_local_snapshot()
            snap = _settle(local, remote_snap if exists else None)
            local_hash = _canonical_hash(snap)
            now = int(time.time())
            stripped = int(st.get("stripped") or 0)
            strip = exists and _has_keys(remote_snap) and now - stripped > STRIP_GAP
            if strip:
                stripped = now
                log.info("云端主机列表里还有私钥，清掉（密钥不再同步）")

            if not exists or local_hash != remote_hash or strip:
                blob = seal(k, snap)
                code, resp = _req("PUT", {"base_rev": rev, "blob": blob}, token=tok)
                if code == 409:
                    # 409 说明远端已有尚未合并的新版本，下一轮必须重新拉取并合并
                    st["rev"] = -1
                    continue
                new_rev = int(resp.get("rev") or (rev + 1))
                st = {"user": resp.get("user") or user, "rev": new_rev, "hash": local_hash, "last_ok": now, "stripped": stripped}
            else:
                st = {"user": user, "rev": rev, "hash": local_hash, "last_ok": now, "stripped": stripped}
            _save_state(st)
            _note_stored(snap)
            return {
                "ok": True,
                "logged_in": True,
                "user": st["user"],
                "rev": st["rev"],
                "count": len(local["hosts"]),
                "last_ok": now,
                "changed": hosts_changed,
            }
        raise HostSyncError("同步冲突过多，稍后自动重试。")


class Monitor:
    """后台全自动同步调度器：启动拉取 + 变更防抖推送 + 定时静默轮询。"""

    def __init__(self):
        self._emit = lambda t, d=None: None
        self._wake = threading.Event()
        self._started = False
        self._busy = False
        self._error = ""
        self._count = 0
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._debounce = None
        self._asked = []

    def start(self, emit):
        self._emit = emit
        with self._lock:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._loop, daemon=True, name="hostsync").start()

    def status(self):
        st = _load_state()
        logged = bool(account.token())
        with self._lock:
            busy = self._busy
            err = self._error if logged else ""
            cnt = self._count
        return {
            "account": logged,
            "enabled": logged,
            "busy": busy,
            "user": (st.get("user") or "") if logged else "",
            "last_ok": int(st.get("last_ok") or 0) if logged else 0,
            "count": cnt,
            "error": err,
        }

    def schedule(self, delay=DEBOUNCE_SECS):
        """本地主机或密钥变化后防抖触发后台同步。"""
        if not account.token():
            return
        with self._lock:
            if self._debounce is not None:
                self._debounce.cancel()
            t = threading.Timer(max(0.1, float(delay)), self._wake.set)
            t.daemon = True
            t.start()
            self._debounce = t

    def trigger_now(self):
        self._wake.set()

    def on_push_event(self):
        """服务端推来的“有新版本”：马上同步。万一两台设备的快照总对不上（每次同步都会再上传、再触发对方），
        1 分钟内超过 8 次就先不理推送、退回定时轮询，别让两台设备无限来回。"""
        now = time.time()
        with self._lock:
            self._evt_t = [t for t in getattr(self, "_evt_t", []) if now - t < 60] + [now]
            if len(self._evt_t) > 8:
                if not getattr(self, "_evt_warned", False):
                    log.warning("主机同步推送 1 分钟内超过 8 次，暂时只按定时轮询同步")
                    self._evt_warned = True
                return
            self._evt_warned = False
        self._wake.set()

    def on_account_unbind(self):
        """退出登录：主机都变回本机的，归谁的记着，同一个账号再登录就接着同步。"""
        with _LOCK:
            m = _load_meta()
            m["acct"] = ""
            m["acc"].pop("*", None)
            m["owner"] = {k: o for k, o in m["owner"].items() if o != "*"}
            _save_meta(m)
            for p in (_state_path(), _legacy_state_path()):
                try:
                    os.remove(p)
                except OSError:
                    pass
        with self._lock:
            self._error = ""
            self._count = 0
            self._asked = []
        self._emit_status()

    def _ask(self):
        """本机有不在账号里的主机：让界面问一次。"""
        names = [h["alias"] for h in pending()]
        if names and names != self._asked:
            self._emit("hostsync:ask", {"count": len(names)})
        self._asked = names

    def _emit_status(self):
        try:
            self._emit("hostsync:status", self.status())
        except Exception:                                    # noqa: BLE001
            pass

    def _run_once(self, wait=False):
        if not account.token():
            return None
        if not self._run_lock.acquire(blocking=wait):
            return None
        try:
            with self._lock:
                self._busy = True
            self._emit_status()
            try:
                r = _sync_once()
                with self._lock:
                    self._error = ""
                    self._count = int(r.get("count") or 0)
                if r.get("changed"):
                    try:
                        self._emit("hosts:synced", {
                            "count": r.get("count", 0),
                            "rev": r.get("rev", 0),
                            "last_ok": r.get("last_ok", 0),
                        })
                    except Exception:                        # noqa: BLE001
                        pass
                self._ask()
                return r
            except Exception as e:                           # noqa: BLE001
                msg = str(e)
                log.info("自动同步 SSH 设备失败：%s", msg)
                with self._lock:
                    self._error = msg
                return {"ok": False, "error": msg}
            finally:
                with self._lock:
                    self._busy = False
                self._emit_status()
        finally:
            self._run_lock.release()

    def _loop(self):
        time.sleep(3)
        while True:
            self._wake.clear()
            if account.token():
                self._run_once()
            self._wake.wait(POLL_INTERVAL)


monitor = Monitor()


def on_remote_rev(rev):
    """服务端经设备发现的长轮询推来“主机列表有新版本 rev”：比本机已同步的新就马上同步（自己刚上传的那版会被跳过）。"""
    try:
        r = int(rev or 0)
    except (TypeError, ValueError):
        r = 0
    if r and r <= int(_load_state().get("rev") or 0):
        return
    log.info("收到主机列表更新通知（版本 %s），马上同步", r or "?")
    monitor.on_push_event()


# ------------------------------------------------------------------ 兼容旧调用接口
def status():
    return monitor.status()


def probe():
    _, j = _req("GET")
    return {"exists": bool(j.get("exists")), "user": j.get("user", "")}


def enable(password="", confirm=None):
    r = monitor._run_once()
    if r and r.get("ok"):
        return {"ok": True, "count": r.get("count", 0), "message": "已开启自动同步（共 %d 台主机）" % r.get("count", 0)}
    raise HostSyncError((r or {}).get("error") or "请先登录。")


def sync_now():
    r = monitor._run_once(wait=True)
    if r and r.get("ok"):
        return {"ok": True, "count": r.get("count", 0), "last_ok": r.get("last_ok", 0), "message": "同步完成（共 %d 台主机）" % r.get("count", 0)}
    raise HostSyncError((r or {}).get("error") or "请先登录。")


def disable():
    monitor.on_account_unbind()
    return {"ok": True}
