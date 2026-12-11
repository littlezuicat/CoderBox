# -*- coding: utf-8 -*-
"""PC ↔ 手机端 SSH 主机配置端到端加密同步（方式 B：零改服务器，复用 /toolbox/api/vault）。

设计要点：
· 通过现有的同步服务上传本地加密后的 SSH 主机配置。
· 与手机端 Android `HostSyncCrypto.kt` / `HostRepository.kt` 100% 字节级兼容：
  - KDF: Argon2id(t=3, m=64 MiB, p=4, len=32)
  - 加密: AES-256-GCM (WRAP_AAD=b"majing-sync-wrap-v1", BLOB_AAD=b"majing-sync-blob-v1")
  - Schema: "majing-hosts-v1"（同步主机列表、IP 池、跳板机、主机密码、通用 Ed25519 密钥与删除墓碑）。
· 同步密钥 K 用 Windows DPAPI 存在 %APPDATA%\\MajingToolbox\\hostsync.bin，日常同步免输主口令。
"""
import base64
import json
import logging
import os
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
_LOCK = threading.RLock()


class HostSyncError(Exception):
    pass


def base_url():
    return (os.environ.get("MAJING_SYNC_URL") or "https://www.zuicat.cn/toolbox/api/vault").rstrip("/")


def _b64(b):
    return base64.b64encode(b).decode("ascii")


def _unb64(s):
    return base64.b64decode(s.encode("ascii"))


def _state_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "hostsync.bin")


def _meta_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "hostsync_meta.json")


def _load_state():
    try:
        with open(_state_path(), "rb") as f:
            st = json.loads(account._unprotect(f.read()).decode("utf-8"))
        st["k"] = _unb64(st["k"])
        return st
    except Exception:
        return None


def _save_state(st):
    s = dict(st)
    s["k"] = _b64(st["k"])
    tmp = _state_path() + ".tmp"
    with open(tmp, "wb") as f:
        f.write(account._protect(json.dumps(s).encode("utf-8")))
    os.replace(tmp, _state_path())


def _load_meta():
    try:
        with open(_meta_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"updated": {}, "deleted": {}, "key_updated_at": 0}


def _save_meta(m):
    tmp = _meta_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    os.replace(tmp, _meta_path())


def mark_host_updated(alias):
    with _LOCK:
        m = _load_meta()
        now = int(time.time())
        m.setdefault("updated", {})[alias] = now
        m.setdefault("deleted", {}).pop(alias, None)
        _save_meta(m)


def mark_host_deleted(alias):
    with _LOCK:
        m = _load_meta()
        now = int(time.time())
        m.setdefault("deleted", {})[alias] = now
        m.setdefault("updated", {}).pop(alias, None)
        _save_meta(m)


def mark_key_updated():
    with _LOCK:
        meta = _load_meta()
        meta["key_updated_at"] = max(int(time.time()), int(meta.get("key_updated_at") or 0) + 1)
        _save_meta(meta)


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
        raise HostSyncError("云端密文解不开（可能在其他设备重置过同步），请关闭后重新开启。")


def _req(method, body=None):
    tok = account.token()
    if not tok:
        raise HostSyncError("还没有登录码境账号，请先在设置页登录。")
    try:
        r = requests.request(
            method,
            base_url(),
            json=body,
            timeout=20,
            headers={"Authorization": "Bearer " + tok, "User-Agent": "MajingToolbox/" + APP_VERSION, "Accept": "application/json"},
        )
    except requests.RequestException:
        raise HostSyncError("连不上同步服务器，请检查网络。")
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


def status():
    st = _load_state()
    return {
        "account": bool(account.token()),
        "enabled": bool(st),
        "user": (st or {}).get("user", ""),
        "last_ok": (st or {}).get("last_ok", 0),
    }


def probe():
    _, j = _req("GET")
    return {"exists": bool(j.get("exists")), "user": j.get("user", "")}


def _export_local_snapshot():
    meta = _load_meta()
    upd_map = meta.get("updated") or {}
    pw_map = sshhosts._load_pw()
    now = int(time.time())
    hosts_out = []
    for h in sshhosts.list_hosts():
        alias = h["alias"]
        addrs = h.get("addrs") or []
        extra = []
        for a in addrs[1:]:
            ah = a.get("host") or ""
            ap = int(a.get("port") or 22)
            if ah:
                extra.append(ah if ap == 22 else "%s:%d" % (ah, ap))
        is_share = (h.get("host") == "code.zuicat.cn" and int(h.get("port") or 22) == 41764)
        hosts_out.append({
            "alias": alias,
            "host": h.get("host") or "",
            "port": int(h.get("port") or 22),
            "user": h.get("user") or "root",
            "password": pw_map.get(alias) or "",
            "extra_addrs": extra,
            "proxy_jump": h.get("jump") or "",
            "note": "",
            "is_share": is_share,
            "share_code": h.get("user") if is_share else "",
            "updated_at": int(upd_map.get(alias) or now),
        })

    kp = sshhosts.key_path()
    pub_p = kp + ".pub"
    priv_pem = ""
    pub_ssh = ""
    key_ts = int(meta.get("key_updated_at") or 0)
    if os.path.isfile(kp):
        try:
            with open(kp, "r", encoding="utf-8") as f:
                priv_pem = f.read()
            if not key_ts:
                key_ts = int(os.path.getmtime(kp))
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
        "deleted": meta.get("deleted") or {},
        "ssh_key": {"private_pem": priv_pem, "public_ssh": pub_ssh, "updated_at": key_ts},
    }


def _merge_remote(remote):
    if not isinstance(remote, dict) or remote.get("schema") != SCHEMA:
        return
    meta = _load_meta()
    upd_map = meta.setdefault("updated", {})
    del_map = meta.setdefault("deleted", {})

    for k, ts in (remote.get("deleted") or {}).items():
        ts = int(ts or 0)
        if ts > int(del_map.get(k) or 0):
            del_map[k] = ts

    local_by_alias = {h["alias"]: h for h in sshhosts.list_hosts()}
    for rh in (remote.get("hosts") or []):
        alias = (rh.get("alias") or "").strip()
        if not alias:
            continue
        r_ts = int(rh.get("updated_at") or 0)
        if int(del_map.get(alias) or 0) > r_ts:
            continue
        l_ts = int(upd_map.get(alias) or 0)
        if alias not in local_by_alias or r_ts > l_ts:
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
            payload = {
                "alias": alias,
                "host": rh.get("host") or "",
                "port": int(rh.get("port") or 22),
                "user": rh.get("user") or "root",
                "jump": rh.get("proxy_jump") or "",
                "addrs": addrs,
            }
            if rh.get("password"):
                payload["password"] = rh["password"]
            try:
                sshhosts.save_host(payload)
                upd_map[alias] = r_ts or int(time.time())
            except Exception as e:
                log.warning("合并远端主机 %s 失败：%s", alias, e)

    for alias in list(local_by_alias.keys()):
        if int(del_map.get(alias) or 0) > int(upd_map.get(alias) or 0):
            try:
                sshhosts.delete_host(alias)
                upd_map.pop(alias, None)
            except Exception as e:
                log.warning("删除已移除主机 %s 失败：%s", alias, e)

    # 同步通用 Ed25519 密钥（仅当本地不存在或远端更新）
    rk = remote.get("ssh_key") or {}
    r_priv = (rk.get("private_pem") or "").strip()
    r_pub = (rk.get("public_ssh") or "").strip()
    r_kts = int(rk.get("updated_at") or 0)
    kp = sshhosts.key_path()
    l_kts = int(meta.get("key_updated_at") or (os.path.getmtime(kp) if os.path.isfile(kp) else 0))
    if r_priv and (not os.path.isfile(kp) or r_kts > l_kts):
        try:
            with open(kp, "w", encoding="utf-8", newline="\n") as f:
                f.write(r_priv + "\n")
            if r_pub:
                with open(kp + ".pub", "w", encoding="utf-8", newline="\n") as f:
                    f.write(r_pub + "\n")
            meta["key_updated_at"] = r_kts or int(time.time())
        except OSError as e:
            log.warning("写入同步密钥失败：%s", e)

    _save_meta(meta)


def _push_or_merge(st):
    for _ in range(4):
        _, remote = _req("GET")
        exists = bool(remote.get("exists"))
        rev = int(remote.get("rev") or 0) if exists else 0
        if exists:
            _merge_remote(unseal(st["k"], remote["blob"]))
        snap = _export_local_snapshot()
        blob = seal(st["k"], snap)
        code, resp = _req("PUT", {"base_rev": rev, "wrap": st["wrap"], "blob": blob})
        if code == 409:
            st["rev"] = int(resp.get("rev") or rev)
            continue
        st["rev"] = int(resp.get("rev") or rev + 1)
        st["user"] = resp.get("user") or st.get("user") or ""
        st["last_ok"] = int(time.time())
        _save_state(st)
        return len(snap["hosts"])
    raise HostSyncError("同步冲突过多，请稍后重试。")


def enable(password, confirm=None):
    with _LOCK:
        if not password or len(password) < 4:
            raise HostSyncError("同步口令至少 4 位。")
        if confirm is not None and confirm != password:
            raise HostSyncError("两次输入的同步口令不一致。")
        _, remote = _req("GET")
        exists = bool(remote.get("exists"))
        user = remote.get("user") or ""
        if exists:
            wrap = remote["wrap"]
            k = open_wrap(password, wrap)
            st = {"k": k, "wrap": wrap, "rev": int(remote.get("rev") or 0), "user": user, "last_ok": 0}
            n = _push_or_merge(st)
            return {"ok": True, "count": n, "message": "已连接云端并合并同步（共 %d 台主机）" % n}
        k = os.urandom(32)
        wrap = make_wrap(password, k)
        st = {"k": k, "wrap": wrap, "rev": 0, "user": user, "last_ok": 0}
        n = _push_or_merge(st)
        return {"ok": True, "count": n, "message": "已开启加密同步并上传（共 %d 台主机）" % n}


def sync_now():
    with _LOCK:
        st = _load_state()
        if not st:
            raise HostSyncError("还没有开启主机云同步。")
        n = _push_or_merge(st)
        return {"ok": True, "count": n, "last_ok": st["last_ok"], "message": "同步完成（共 %d 台主机）" % n}


def disable():
    with _LOCK:
        try:
            os.remove(_state_path())
        except OSError:
            pass
        return {"ok": True}
