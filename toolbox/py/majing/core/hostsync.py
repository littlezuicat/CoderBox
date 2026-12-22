# -*- coding: utf-8 -*-
"""Windows / macOS / Android 三端 SSH 设备免口令全自动云同步。

设计要点：
· 登录码境账号即自动启用同步，无需同步口令、无需手动点同步按钮。
· 服务端端点：https://www.zuicat.cn/toolbox/api/vault?ns=hosts（与旧版口令库彻底隔离）。
· 每账号由服务端主密钥派生独立 32 字节 AES-256-GCM 同步密钥（HTTPS + Bearer token 鉴权下发），
  云端落盘始终为 AES-256-GCM 密文（BLOB_AAD=b"majing-sync-blob-v1"），与 Android 端字节级兼容。
· Schema "majing-hosts-v1"：同步主机列表、多 IP 池、跳板机（拓扑排序写入）、主机密码、
  共享设备、通用 Ed25519 密钥（macOS/Linux 自动设 0600 权限并绑定 IdentityFile）及删除墓碑。
· 自动触发：应用启动、码境账号登录、本地增删改主机/共享设备/通用密钥（1.5s 防抖），
  以及每 45 秒静默轮询（通过 rev + 内容哈希跳过无效 PUT，远端有变更实时推送 hosts:synced 刷新界面）。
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
        if isinstance(d, dict):
            d.setdefault("updated", {})
            d.setdefault("deleted", {})
            d.setdefault("key_updated_at", 0)
            return d
    except Exception:                                        # noqa: BLE001
        pass
    return {"updated": {}, "deleted": {}, "key_updated_at": 0}


def _save_meta(m):
    # 清理过于古老的墓碑，避免体积无限增长
    del_map = m.get("deleted") or {}
    if len(del_map) > MAX_TOMBSTONES:
        cutoff = int(time.time()) - TOMBSTONE_TTL
        kept = sorted(((k, int(v or 0)) for k, v in del_map.items() if int(v or 0) >= cutoff), key=lambda x: x[1], reverse=True)[:MAX_TOMBSTONES]
        m["deleted"] = dict(kept)
    tmp = _meta_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    _chmod_private(tmp, 0o600)
    _replace(tmp, _meta_path())


def _next_rev(meta, alias):
    now = int(time.time())
    u = int((meta.get("updated") or {}).get(alias) or 0)
    d = int((meta.get("deleted") or {}).get(alias) or 0)
    return max(now, max(u, d) + 1)


def _ensure_local_baseline(meta):
    """给尚未登记时间戳的历史本地主机补一个固定基准时间（config mtime 或 1），绝不用 now，防止覆盖其他端的新修改或复活已删主机。"""
    upd_map = meta.setdefault("updated", {})
    del_map = meta.setdefault("deleted", {})
    cfg_p = sshhosts._config_path()
    try:
        base_ts = max(1, int(os.path.getmtime(cfg_p)))
    except OSError:
        base_ts = 1
    dirty = False
    for h in sshhosts.list_hosts():
        if h.get("auto") or h.get("temp_share"):
            continue
        alias = h["alias"]
        if alias not in upd_map:
            # 若该主机存在但曾留有删除记录，保持不高于删除记录除非用户显式重新保存
            upd_map[alias] = min(base_ts, int(del_map[alias]) - 1) if alias in del_map and int(del_map[alias]) > 1 else base_ts
            dirty = True
    if dirty:
        _save_meta(meta)


def mark_host_updated(alias):
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        m = _load_meta()
        m.setdefault("updated", {})[alias] = _next_rev(m, alias)
        m.setdefault("deleted", {}).pop(alias, None)
        _save_meta(m)
    monitor.schedule()


def mark_host_deleted(alias):
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        m = _load_meta()
        m.setdefault("deleted", {})[alias] = _next_rev(m, alias)
        m.setdefault("updated", {}).pop(alias, None)
        _save_meta(m)
    monitor.schedule()


DEV_PREFIX = "@dev:"        # 自动发现的同账号设备：各设备上别名不同，删除标记按设备 ID 记，借墓碑表同步到所有设备（安卓端原样保留）


def mark_device_deleted(dev):
    dev = (dev or "").strip()
    if dev:
        mark_host_deleted(DEV_PREFIX + dev)


def hidden_devices():
    """在任意一台同账号设备上删掉过的自动设备 ID（不加锁：元数据文件是整体替换写入的）。"""
    m = _load_meta()
    upd = m.get("updated") or {}
    return {k[len(DEV_PREFIX):] for k, v in (m.get("deleted") or {}).items()
            if k.startswith(DEV_PREFIX) and int(v or 0) > int(upd.get(k) or 0)}


def mark_key_updated(generated=False):
    """generated=True：本机刚自动生成的钥（还没配到任何服务器），时间记成 1——账号里已有的钥一律优先，
    免得新装工具箱的设备自己生成一把、再同步覆盖掉其它设备上已经配好的钥。"""
    with _LOCK:
        meta = _load_meta()
        if generated:
            meta["key_updated_at"] = 1
            _save_meta(meta)
            monitor.schedule()
            return
        meta = _load_meta()
        meta["key_updated_at"] = max(int(time.time()), int(meta.get("key_updated_at") or 0) + 1)
        _save_meta(meta)
    monitor.schedule()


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
    """计算快照规范化内容的 SHA-256，用于跳过无实质变动的 PUT。"""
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
                "shared_key_pem": (h.get("shared_key_pem") or "").strip(),
                "is_share": bool(h.get("is_share")),
                "share_code": h.get("share_code") or "",
                "use_common_key": bool(h.get("use_common_key")),
                "updated_at": int(h.get("updated_at") or 0),
            }
            for h in (snap.get("hosts") or [])
        ),
        key=lambda x: x["alias"].lower(),
    )
    rk = snap.get("ssh_key") or {}
    norm = {
        "schema": snap.get("schema") or SCHEMA,
        "hosts": hosts,
        "deleted": {k: int(v or 0) for k, v in sorted((snap.get("deleted") or {}).items())},
        "ssh_key": {
            "private_pem": (rk.get("private_pem") or "").strip(),
            "public_ssh": (rk.get("public_ssh") or "").strip(),
            "updated_at": int(rk.get("updated_at") or 0),
        },
    }
    return hashlib.sha256(json.dumps(norm, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _req(method, body=None, token=None):
    tok = token or account.token()
    if not tok:
        raise HostSyncError("还没有登录码境账号。")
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
        raise HostSyncError("码境账号登录已失效，请重新登录。")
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
    upd_map = meta.get("updated") or {}
    jump_hint = meta.get("jump_hint") or {}        # 同步下来时本机没有那台跳板而去掉的跳板设置：上传时原样带回去，别让云端那份丢掉
    pw_map = sshhosts._load_pw()
    hosts_out = []
    for h in sorted(sshhosts.list_hosts(), key=lambda x: x["alias"].lower()):
        if h.get("auto") or h.get("temp_share"):
            continue                                         # 自动发现的同账号设备及临时共享会话不上云
        alias = h["alias"]
        addrs = h.get("addrs") or []
        extra = []
        for a in addrs[1:]:
            ah = a.get("host") or ""
            ap = int(a.get("port") or 22)
            if ah:
                extra.append(ah if ap == 22 else "%s:%d" % (ah, ap))
        is_share = (h.get("host") == "code.zuicat.cn" and int(h.get("port") or 22) == 41764)
        shared_pem = ""
        ident = (h.get("identity") or "").strip()
        if ident and not h.get("common_key"):
            try:
                sk_dir = os.path.normcase(os.path.normpath(sshhosts.shared_keys_dir()))
                id_norm = os.path.normcase(os.path.normpath(os.path.expanduser(ident)))
                if id_norm.startswith(sk_dir + os.sep) and os.path.isfile(id_norm):
                    shared_pem = open(id_norm, "r", encoding="utf-8").read().strip()
            except OSError:
                pass
        hosts_out.append({
            "alias": alias,
            "host": h.get("host") or "",
            "port": int(h.get("port") or 22),
            "user": h.get("user") or "root",
            "password": pw_map.get(alias) or "",
            "extra_addrs": extra,
            "proxy_jump": h.get("jump") or jump_hint.get(alias, ""),
            "note": h.get("remark") or "",
            "pinned": bool(h.get("pinned")),
            "pinned_at": int(h.get("pinned_at") or 0),
            "shared_key_pem": shared_pem,
            "is_share": is_share,
            "share_code": h.get("user") if is_share else "",
            "use_common_key": bool(h.get("common_key")),
            "updated_at": int(upd_map.get(alias) or 1),
        })

    kp = sshhosts.key_path()
    pub_p = kp + ".pub"
    priv_pem = ""
    pub_ssh = ""
    key_ts = int(meta.get("key_updated_at") or 0)
    if os.path.isfile(kp):
        try:
            with open(kp, "r", encoding="utf-8") as f:
                priv_pem = f.read().strip()
            if not key_ts:
                key_ts = max(1, int(os.path.getmtime(kp)))
        except OSError:
            pass
    if os.path.isfile(pub_p):
        try:
            with open(pub_p, "r", encoding="utf-8") as f:
                pub_ssh = f.read().strip()
        except OSError:
            pass

    return {
        "schema": SCHEMA,
        "hosts": hosts_out,
        "deleted": {k: int(v or 0) for k, v in (meta.get("deleted") or {}).items()},
        "ssh_key": {"private_pem": priv_pem, "public_ssh": pub_ssh, "updated_at": key_ts},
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


def _merge_remote(remote):
    """合并远端快照到本地 ~/.ssh/config 与通用密钥。返回 (hosts_changed, key_changed)。"""
    if not isinstance(remote, dict) or remote.get("schema") != SCHEMA:
        return False, False
    meta = _load_meta()
    _ensure_local_baseline(meta)
    upd_map = meta.setdefault("updated", {})
    del_map = meta.setdefault("deleted", {})
    hosts_changed = False
    key_changed = False

    if has_local_key_conflict(meta, remote) and not _WARNED.get("key"):
        _WARNED["key"] = True
        log.warning("通用密钥和别的设备不一致且时间相同：保留本机的，不自动替换（需要时在设置里手动统一）")

    # 1) 合并删除墓碑
    for k, ts in (remote.get("deleted") or {}).items():
        ts = int(ts or 0)
        if ts > int(del_map.get(k) or 0):
            del_map[k] = ts

    # 2) 先同步通用 Ed25519 密钥（必须在写入主机之前，并给 macOS/Linux 设 0600 权限）
    rk = remote.get("ssh_key") or {}
    r_priv = (rk.get("private_pem") or "").strip()
    r_pub = (rk.get("public_ssh") or "").strip()
    r_kts = int(rk.get("updated_at") or 0)
    kp = sshhosts.key_path()
    has_local_key = os.path.isfile(kp)
    l_kts = int(meta.get("key_updated_at") or (int(os.path.getmtime(kp)) if has_local_key else 0))
    # 只在本机没有密钥、或远端的明确更新时才换。绝不按别的规则（如公钥大小）去换：本机的钥可能已经配在一堆服务器上
    if r_priv and (not has_local_key or r_kts > l_kts) and not (has_local_key and _same_key(kp, r_pub)):
        try:
            if has_local_key:
                _backup_key(kp)
            d = sshhosts.ssh_dir()
            os.makedirs(d, exist_ok=True)
            _chmod_private(d, 0o700)
            with open(kp, "w", encoding="utf-8", newline="\n") as f:
                f.write(r_priv + "\n")
            _chmod_private(kp, 0o600)
            if r_pub:
                with open(kp + ".pub", "w", encoding="utf-8", newline="\n") as f:
                    f.write(r_pub + "\n")
                _chmod_private(kp + ".pub", 0o644)
            meta["key_updated_at"] = r_kts or int(time.time())
            has_local_key = True
            key_changed = True
        except OSError as e:
            log.warning("写入同步通用密钥失败：%s", e)

    # 3) 筛选需要写入的远端主机并按跳板依赖拓扑排序
    local_by_alias = {h["alias"]: h for h in sshhosts.list_hosts()}
    pw_map = sshhosts._load_pw()
    to_write = []
    for rh in (remote.get("hosts") or []):
        alias = (rh.get("alias") or "").strip()
        if not alias:
            continue
        if any(str(x).lower().split(":")[0].endswith(".rev.majing") for x in (rh.get("extra_addrs") or [])):
            continue                                         # 别的版本误传上来的自动设备，不落地
        if (local_by_alias.get(alias) or {}).get("auto"):
            continue                                         # 本机同名的是自动发现的同账号设备，不让云端主机覆盖它
        r_ts = int(rh.get("updated_at") or 0)
        del_ts = int(del_map.get(alias) or 0)
        if del_ts > 0 and del_ts >= r_ts:
            continue
        l_ts = int(upd_map.get(alias) or 0)
        if alias not in local_by_alias or r_ts > l_ts:
            to_write.append(rh)

    for rh, keep_jump in _topo_order(to_write, set(local_by_alias.keys())):
        alias = (rh.get("alias") or "").strip()
        r_ts = int(rh.get("updated_at") or 0)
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
        existing = local_by_alias.get(alias)
        use_common = bool(rh.get("use_common_key"))
        if "use_common_key" not in rh and has_local_key:
            # 兼容尚未写入 use_common_key 的旧快照：共享设备或无密码主机在无自定义私钥时自动绑定通用密钥
            if rh.get("is_share") or (not rh.get("password") and not (existing and existing.get("identity"))):
                use_common = True
        ident = kp if (use_common and has_local_key) else (existing.get("identity", "") if existing else "")
        r_shared_pem = (rh.get("shared_key_pem") or "").strip()
        if r_shared_pem and not use_common:
            try:
                ident = sshhosts.save_shared_key_pem(r_shared_pem)
            except OSError:
                pass
        payload = {
            "alias": alias,
            "host": rh.get("host") or "",
            "port": int(rh.get("port") or 22),
            "user": rh.get("user") or "root",
            "jump": (rh.get("proxy_jump") or "") if keep_jump else "",
            "addrs": addrs,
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
            r_jump = (rh.get("proxy_jump") or "").strip()
            if r_jump and not keep_jump:
                meta.setdefault("jump_hint", {})[alias] = r_jump
            else:
                (meta.get("jump_hint") or {}).pop(alias, None)
            if not r_pw and pw_map.get(alias):
                sshhosts.clear_password(alias)
            local_by_alias[alias] = saved
            upd_map[alias] = r_ts or int(time.time())
            hosts_changed = True
        except Exception as e:                               # noqa: BLE001
            log.warning("合并远端主机 %s 失败：%s", alias, e)

    # 4) 执行远端删除墓碑（同秒删除优先，与 Android isHostDeleted 保持一致）
    for alias in list(local_by_alias.keys()):
        if (local_by_alias.get(alias) or {}).get("auto"):
            continue                                         # 自动发现的同账号设备只由本机 devdisco 管
        del_ts = int(del_map.get(alias) or 0)
        l_ts = int(upd_map.get(alias) or 0)
        if del_ts > 0 and del_ts >= l_ts:
            try:
                sshhosts.delete_host(alias)
                upd_map.pop(alias, None)
                (meta.get("jump_hint") or {}).pop(alias, None)
                hosts_changed = True
            except Exception as e:                           # noqa: BLE001
                log.warning("删除已移除主机 %s 失败：%s", alias, e)

    _save_meta(meta)
    return hosts_changed, key_changed


_WARNED = {}


def _same_key(kp, pub_line):
    try:
        with open(kp + ".pub", "r", encoding="utf-8") as f:
            return f.read().split()[:2] == (pub_line or "").split()[:2]
    except OSError:
        return False


def _backup_key(kp):
    """换通用密钥前把本机原来的留一份（claude_toolbox_ed25519.bak-时间），最多留 5 份。"""
    tag = time.strftime("%Y%m%d-%H%M%S")
    for suf in ("", ".pub"):
        src = kp + suf
        if os.path.isfile(src):
            dst = "%s.bak-%s%s" % (kp, tag, suf)
            try:
                with open(src, "rb") as f, open(dst, "wb") as g:
                    g.write(f.read())
                if not suf:
                    _chmod_private(dst, 0o600)
            except OSError as e:
                log.warning("备份通用密钥失败：%s", e)
    try:
        d = os.path.dirname(kp)
        base = os.path.basename(kp) + ".bak-"
        olds = sorted(n for n in os.listdir(d) if n.startswith(base) and not n.endswith(".pub"))
        for n in olds[:-5]:
            for suf in ("", ".pub"):
                try:
                    os.remove(os.path.join(d, n + suf))
                except OSError:
                    pass
    except OSError:
        pass
    log.warning("通用密钥将被同步来的新钥替换，原来的已备份为 %s.bak-%s", kp, tag)


def has_local_key_conflict(meta, remote):
    rk = (remote or {}).get("ssh_key") or {}
    kp = sshhosts.key_path()
    return bool(rk.get("public_ssh") and os.path.isfile(kp) and int(rk.get("updated_at") or 0) == int(meta.get("key_updated_at") or 0)
                and not _same_key(kp, rk.get("public_ssh")))


def _settle(local, remote):
    """准备上传的快照：每一项只有本机确实更新时才用本机的，时间打平或云端更新就原样保留云端那份。
    两台设备对同一台主机时间相同、内容不同时（比如一台配好了通用密钥、另一台没有），谁都不会再去盖对方——
    以前这种情况两台会无限互相上传（2026-12-22 查到：每小时约 370 版）。"""
    if not remote:
        return local
    out = dict(local)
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
            merged[alias] = rh                               # 本机没写进去的（跟自动设备同名、信息不合法）也原样留在云端
    out["hosts"] = sorted((h for h in merged.values() if (out["deleted"].get(h["alias"]) or 0) < max(1, ts(h))), key=lambda h: h["alias"].lower())
    lk, rk = local.get("ssh_key") or {}, remote.get("ssh_key") or {}
    if rk.get("private_pem") and (not lk.get("private_pem") or int(rk.get("updated_at") or 0) >= int(lk.get("updated_at") or 0)):
        out["ssh_key"] = rk
    return out


def _sync_once():
    """执行一次免口令双向同步（拉取合并 + 有实质变更才上传）。"""
    tok = account.token()
    if not tok:
        return {"ok": False, "logged_in": False, "changed": False}
    with _LOCK:
        st = _load_state()
        hosts_changed = False
        key_changed = False
        for _ in range(4):
            _, remote = _req("GET", token=tok)
            user = str(remote.get("user") or "")
            sk_b64 = str(remote.get("sync_key") or "")
            if not sk_b64:
                raise HostSyncError("同步服务器未下发同步密钥，请先升级同步服务。")
            k = _unb64(sk_b64)
            exists = bool(remote.get("exists"))
            rev = int(remote.get("rev") or 0) if exists else 0

            # 切换码境账号时重置本地同步游标（保留本地主机，自动合并到新账号）
            if st.get("user") and user and st.get("user") != user:
                st = {}

            remote_hash = ""
            if exists:
                remote_snap = unseal(k, remote["blob"])
                remote_hash = _canonical_hash(remote_snap)
                if rev != int(st.get("rev") or 0) or st.get("user") != user or not os.path.isfile(sshhosts.key_path()):
                    hc, kc = _merge_remote(remote_snap)
                    hosts_changed = hosts_changed or hc
                    key_changed = key_changed or kc

            local = _export_local_snapshot()
            snap = _settle(local, remote_snap) if exists else local
            local_hash = _canonical_hash(snap)
            now = int(time.time())

            if not exists or local_hash != remote_hash:
                blob = seal(k, snap)
                code, resp = _req("PUT", {"base_rev": rev, "blob": blob}, token=tok)
                if code == 409:
                    # 409 说明远端已有尚未合并的新版本，下一轮必须重新拉取并合并
                    st["rev"] = -1
                    continue
                new_rev = int(resp.get("rev") or (rev + 1))
                st = {"user": resp.get("user") or user, "rev": new_rev, "hash": local_hash, "last_ok": now}
            else:
                st = {"user": user, "rev": rev, "hash": local_hash, "last_ok": now}
            _save_state(st)
            return {
                "ok": True,
                "logged_in": True,
                "user": st["user"],
                "rev": st["rev"],
                "count": len(local["hosts"]),
                "last_ok": now,
                "changed": hosts_changed,
                "key_changed": key_changed,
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
        with _LOCK:
            for p in (_state_path(), _legacy_state_path()):
                try:
                    os.remove(p)
                except OSError:
                    pass
        with self._lock:
            self._error = ""
            self._count = 0
        self._emit_status()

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
                if r.get("changed") or r.get("key_changed"):
                    try:
                        self._emit("hosts:synced", {
                            "count": r.get("count", 0),
                            "rev": r.get("rev", 0),
                            "last_ok": r.get("last_ok", 0),
                            "key_changed": bool(r.get("key_changed")),
                        })
                    except Exception:                        # noqa: BLE001
                        pass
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


def pull_account_key():
    """本机没有通用密钥时：先同步一次，把账号里的那把拿下来。拿到返回 True。"""
    if not account.token():
        return False
    r = monitor._run_once(wait=True)
    return bool(r and r.get("ok") and os.path.isfile(sshhosts.key_path()))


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
    raise HostSyncError((r or {}).get("error") or "请先登录码境账号。")


def sync_now():
    r = monitor._run_once(wait=True)
    if r and r.get("ok"):
        return {"ok": True, "count": r.get("count", 0), "last_ok": r.get("last_ok", 0), "message": "同步完成（共 %d 台主机）" % r.get("count", 0)}
    raise HostSyncError((r or {}).get("error") or "请先登录码境账号。")


def disable():
    monitor.on_account_unbind()
    return {"ok": True}
