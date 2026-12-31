# -*- coding: utf-8 -*-
"""算力平台与云服务器插件引擎（.coderland 格式）。

.coderland 是标准 ZIP 包，包含：
  manifest.json   插件元信息（schema=1, id, name, version, category, description, fields）
  plugin.py       适配器实现（纯标准库，导出 login(creds) 与 list_instances(creds, session)）

本机导入的插件仅存放在 %APPDATA%\\MajingToolbox\\plugins\\，不做设备绑定；
登录凭据加密存放在 plugins_auth.bin（与 hosts_pw.bin 共用 DPAPI / 钥匙串保护）。
同步出的实例会在 host_meta 里记录 provider 与 released_at：
释放/关机后不删除主机记录，大屏模式在 12 小时内继续显示离线，超过 12 小时自动隐藏。"""
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile

from majing.core import hostcheck, sshconf, sshhosts, sshkeys, wallmon

log = logging.getLogger("majing.plugins")

MAX_PKG_BYTES = 5 * 1024 * 1024
MAX_EXTRACT_BYTES = 10 * 1024 * 1024
RELEASE_HIDE_SEC = 12 * 3600

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
_FIELD_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
_ALIAS_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_LOCK = threading.RLock()
_SYNC_LOCKS = {}

# 公开插件市场目录（两类：gpu = 算力平台主机对接，cloud = 云服务器服务）。
# builtin=True 的公开插件默认显示在「我的插件」里。
MARKET = [
    {
        "id": "featurize",
        "name": "Featurize",
        "category": "gpu",
        "version": "0.1.0",
        "description": "对接 Featurize 算力平台，自动同步运行中实例的 SSH 地址与连接配置。",
        "builtin": True,
        "ready": False,
        "status_text": "即将支持",
        "fields": [],
    },
    {
        "id": "autodl",
        "name": "AutoDL",
        "category": "gpu",
        "version": "0.1.0",
        "description": "对接 AutoDL 算力平台，开机自动同步容器 SSH 端口与密码。",
        "builtin": False,
        "ready": False,
        "status_text": "即将上线",
        "fields": [],
    },
    {
        "id": "aliyun-ecs",
        "name": "阿里云 ECS",
        "category": "cloud",
        "version": "0.1.0",
        "description": "对接阿里云 ECS 云服务器，自动同步实例列表与 SSH 主机配置。",
        "builtin": False,
        "ready": False,
        "status_text": "即将上线",
        "fields": [],
    },
    {
        "id": "tencent-cvm",
        "name": "腾讯云 CVM",
        "category": "cloud",
        "version": "0.1.0",
        "description": "对接腾讯云服务器与轻量应用服务器，统一同步 SSH 连接信息。",
        "builtin": False,
        "ready": False,
        "status_text": "即将上线",
        "fields": [],
    },
]
_MARKET_IDS = {x["id"] for x in MARKET}


def _plugins_dir():
    d = os.path.join(sshconf._data_dir(), "plugins")
    os.makedirs(d, exist_ok=True)
    return d


def _plugin_dir(pid):
    return os.path.join(_plugins_dir(), pid)


def _auth_path():
    return os.path.join(sshconf._data_dir(), "plugins_auth.bin")


def _sync_lock(pid):
    with _LOCK:
        return _SYNC_LOCKS.setdefault(pid, threading.Lock())


# ------------------------------------------------------------------ 凭据加密存储（与 hosts_pw.bin 同套保护）
class _Unread(dict):
    pass


def _read_auth():
    def rd():
        with open(_auth_path(), "rb") as f:
            return f.read()
    try:
        blob = sshconf._patient(rd)
        d = json.loads(sshconf._unprotect(blob).decode("utf-8"))
        return (d, False) if isinstance(d, dict) else ({}, True)
    except FileNotFoundError:
        return {}, False
    except sshconf.KeyBusy:
        raise
    except Exception as e:                                   # noqa: BLE001
        log.warning("插件登录凭据读不出来：%s", e)
        return {}, True


def _load_auth():
    with _LOCK:
        try:
            d, _ = _read_auth()
            return d
        except sshconf.KeyBusy as e:
            log.warning("钥匙串暂时读不了，先当未登录插件：%s", e)
            return _Unread()


def _store_auth(d):
    with _LOCK:
        try:
            if isinstance(d, _Unread):
                raise sshconf.KeyBusy
            cur, bad = _read_auth()
        except sshconf.KeyBusy:
            if not d:
                return
            raise OSError("钥匙串锁着，插件凭据没存上。解锁后再试。") from None
        p = _auth_path()
        if cur == d and not bad and os.path.isfile(p):
            return
        if bad:
            os.replace(p, p + ".bad")
        tmp = p + ".tmp"
        raw = json.dumps(d, ensure_ascii=False).encode("utf-8")
        blob = sshconf._protect(raw)
        if sshconf._unprotect(blob) != raw:
            raise OSError("插件凭据加密后读不回来，没有保存。")
        with open(tmp, "wb") as f:
            f.write(blob)
        sshkeys._lock_down(tmp)
        sshconf._patient(lambda: os.replace(tmp, p))


# ------------------------------------------------------------------ manifest / state 读写与校验
def _validate_manifest(m):
    if not isinstance(m, dict):
        raise ValueError("manifest.json 必须是 JSON 对象。")
    if m.get("schema") != 1:
        raise ValueError("不支持的插件包版本（schema 必须为 1）。")
    pid = str(m.get("id") or "").strip()
    if not _ID_RE.match(pid):
        raise ValueError("插件 id 格式不对，只能用小写字母、数字、横线或下划线（2~48 位）。")
    name = str(m.get("name") or "").strip()
    if not name or len(name) > 40:
        raise ValueError("插件名称不能为空且不能超过 40 字。")
    ver = str(m.get("version") or "1.0.0").strip()[:24]
    cat = str(m.get("category") or "gpu").strip().lower()
    if cat not in ("gpu", "cloud"):
        raise ValueError("插件分类只支持 gpu（算力平台）或 cloud（云服务器）。")
    desc = str(m.get("description") or "").strip()[:200]
    raw_fields = m.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        raise ValueError("manifest.json 缺少登录字段定义（fields）。")
    fields, seen_k = [], set()
    for f in raw_fields:
        if not isinstance(f, dict):
            raise ValueError("fields 里每一项必须是对象。")
        k = str(f.get("key") or "").strip()
        if not _FIELD_KEY_RE.match(k) or k in seen_k:
            raise ValueError("字段名不合法或重复：%s" % k)
        seen_k.add(k)
        ft = str(f.get("type") or "text").strip().lower()
        if ft not in ("text", "password", "url"):
            raise ValueError("不支持的字段类型：%s" % ft)
        fields.append({
            "key": k,
            "label": str(f.get("label") or k).strip()[:32],
            "type": ft,
            "required": bool(f.get("required", True)),
            "placeholder": str(f.get("placeholder") or "").strip()[:80],
            "default": str(f.get("default") or "").strip()[:200],
        })
    return {
        "schema": 1,
        "id": pid,
        "name": name,
        "version": ver,
        "category": cat,
        "description": desc,
        "auto_sync": bool(m.get("auto_sync", True)),
        "fields": fields,
    }


def _read_state(pdir):
    try:
        with open(os.path.join(pdir, "state.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _write_state(pdir, st):
    p = os.path.join(pdir, "state.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False)
    sshconf._patient(lambda: os.replace(tmp, p))


def _load_code(src, filename):
    code = compile(src, filename, "exec")
    ns = {"__name__": "majing_plugin", "__file__": filename}
    exec(code, ns)  # noqa: S102
    if not callable(ns.get("login")) or not callable(ns.get("list_instances")):
        raise ValueError("plugin.py 必须提供 login(creds) 和 list_instances(creds, session) 函数。")
    return ns


def _load_plugin_module(pid):
    pdir = _plugin_dir(pid)
    py_path = os.path.join(pdir, "plugin.py")
    if not os.path.isfile(py_path):
        raise ValueError("插件“%s”没有安装或文件缺失。" % pid)
    with open(py_path, "r", encoding="utf-8") as f:
        src = f.read()
    return _load_code(src, py_path)


def _read_manifest(pdir):
    with open(os.path.join(pdir, "manifest.json"), "r", encoding="utf-8") as f:
        return _validate_manifest(json.load(f))


# ------------------------------------------------------------------ 导入 / 卸载 / 列表
def import_package(path):
    """导入 .coderland 插件包到本机 plugins 目录。"""
    path = str(path or "").strip()
    if not path or not os.path.isfile(path):
        raise ValueError("找不到指定的插件包文件。")
    if not path.lower().endswith(".coderland"):
        raise ValueError("只支持导入 .coderland 格式的插件包。")
    if os.path.getsize(path) > MAX_PKG_BYTES:
        raise ValueError("插件包体积超过 5 MB 上限。")
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile:
        raise ValueError("不是有效的 .coderland 插件包（ZIP 格式损坏）。") from None

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise ValueError("插件包是空的。")
        total = 0
        norm = {}
        for info in infos:
            name = info.filename.replace("\\", "/").lstrip("/")
            parts = [p for p in name.split("/") if p]
            if not parts or any(p in (".", "..") for p in parts) or ":" in parts[0]:
                raise ValueError("插件包包含非法路径：%s" % info.filename)
            total += max(0, info.file_size)
            if total > MAX_EXTRACT_BYTES:
                raise ValueError("插件包解压后体积超过 10 MB 上限。")
            norm["/".join(parts)] = info

        # 支持根目录直接放 manifest.json + plugin.py，也支持外层包一层同名文件夹
        prefix = ""
        if "manifest.json" not in norm:
            roots = {k.split("/")[0] for k in norm}
            if len(roots) == 1:
                only = next(iter(roots))
                if only + "/manifest.json" in norm:
                    prefix = only + "/"
        m_key, py_key = prefix + "manifest.json", prefix + "plugin.py"
        if m_key not in norm or py_key not in norm:
            raise ValueError("插件包缺少 manifest.json 或 plugin.py。")

        try:
            manifest = _validate_manifest(json.loads(zf.read(norm[m_key]).decode("utf-8")))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("manifest.json 解析失败：%s" % e) from None

        try:
            py_src = zf.read(norm[py_key]).decode("utf-8")
            _load_code(py_src, "<%s/plugin.py>" % manifest["id"])
        except ValueError:
            raise
        except Exception as e:                               # noqa: BLE001
            raise ValueError("plugin.py 校验失败：%s" % e) from None

        pid = manifest["id"]
        with _LOCK:
            dst = _plugin_dir(pid)
            old_state = _read_state(dst) if os.path.isdir(dst) else {}
            tmp = dst + ".tmp-" + str(int(time.time() * 1000))
            os.makedirs(tmp, exist_ok=True)
            try:
                for rel, info in norm.items():
                    if prefix and not rel.startswith(prefix):
                        continue
                    sub = rel[len(prefix):]
                    if not sub or sub == "state.json":
                        continue
                    target = os.path.join(tmp, *sub.split("/"))
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as out:
                        out.write(zf.read(info))
                # 规范化写入校验过的 manifest.json，并保留旧状态（覆盖更新插件时不丢同步记录）
                with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as out:
                    json.dump(manifest, out, ensure_ascii=False, indent=2)
                if old_state:
                    _write_state(tmp, old_state)
                if os.path.isdir(dst):
                    shutil.rmtree(dst, ignore_errors=False)
                os.replace(tmp, dst)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
    log.info("已导入本地插件：%s v%s", pid, manifest["version"])
    return _plugin_view(pid, _load_auth())


def remove_plugin(pid):
    pid = str(pid or "").strip()
    if not _ID_RE.match(pid):
        raise ValueError("插件标识不对。")
    with _LOCK:
        pdir = _plugin_dir(pid)
        if not os.path.isdir(pdir):
            raise ValueError("没有安装这个本地插件。")
        shutil.rmtree(pdir)
        auth = _load_auth()
        if not isinstance(auth, _Unread) and auth.pop(pid, None) is not None:
            _store_auth(auth)
    log.info("已卸载本地插件：%s", pid)
    return True


def _non_secret_saved(manifest, creds):
    out = {}
    for f in manifest.get("fields") or []:
        if f.get("type") != "password":
            v = creds.get(f["key"])
            if v is not None and str(v) != "":
                out[f["key"]] = str(v)
    return out


def _account_label(manifest, creds):
    for f in manifest.get("fields") or []:
        if f.get("type") != "password":
            v = str(creds.get(f["key"]) or "").strip()
            if v:
                return v
    return "已登录"


def _plugin_view(pid, auth):
    pdir = _plugin_dir(pid)
    m = _read_manifest(pdir)
    st = _read_state(pdir)
    rec = auth.get(pid) if isinstance(auth, dict) else None
    creds = (rec or {}).get("creds") if isinstance(rec, dict) else None
    logged = bool(creds)
    return {
        **m,
        "builtin": False,
        "local": True,
        "ready": True,
        "logged_in": logged,
        "account": _account_label(m, creds) if logged else "",
        "saved_fields": _non_secret_saved(m, creds) if logged else {},
        "last_sync": int(st.get("last_sync") or 0),
        "last_error": str(st.get("last_error") or ""),
        "instances_count": int(st.get("total") or 0),
        "running_count": int(st.get("running") or 0),
    }


def list_all():
    """返回插件市场与我的插件列表。"""
    auth = _load_auth()
    local_items = []
    with _LOCK:
        root = _plugins_dir()
        for name in sorted(os.listdir(root)):
            pdir = os.path.join(root, name)
            if not os.path.isdir(pdir) or not os.path.isfile(os.path.join(pdir, "manifest.json")):
                continue
            try:
                local_items.append(_plugin_view(name, auth))
            except Exception as e:                           # noqa: BLE001
                log.warning("跳过损坏的本地插件 %s：%s", name, e)
    local_by_id = {x["id"]: x for x in local_items}
    mine = []
    for item in MARKET:
        if item.get("builtin"):
            if item["id"] in local_by_id:
                mine.append(local_by_id.pop(item["id"]))
            else:
                mine.append({
                    **item,
                    "local": False,
                    "logged_in": False,
                    "account": "",
                    "saved_fields": {},
                    "last_sync": 0,
                    "last_error": "",
                    "instances_count": 0,
                    "running_count": 0,
                })
    mine.extend(local_by_id.values())
    market = [
        {**item, "installed": bool(item.get("builtin")) or item["id"] in {x["id"] for x in local_items}}
        for item in MARKET
    ]
    return {"market": market, "mine": mine}


def logged_in_ids(auto_only=False):
    """返回所有已登录的本地插件 id；auto_only=True 时跳过单端登录平台（auto_sync=False），避免后台重登把网页踢下线。"""
    auth = _load_auth()
    if not isinstance(auth, dict):
        return []
    out = []
    with _LOCK:
        for pid, rec in auth.items():
            pdir = _plugin_dir(pid)
            if not (isinstance(rec, dict) and rec.get("creds") and os.path.isfile(os.path.join(pdir, "plugin.py"))):
                continue
            if auto_only:
                try:
                    if not _read_manifest(pdir).get("auto_sync", True):
                        continue
                except Exception:                            # noqa: BLE001
                    continue
            out.append(pid)
    return sorted(out)


# ------------------------------------------------------------------ 登录 / 退出 / 同步到主机
def login(pid, creds):
    pid = str(pid or "").strip()
    pdir = _plugin_dir(pid)
    if not os.path.isdir(pdir):
        raise ValueError("没有安装这个插件。")
    m = _read_manifest(pdir)
    clean_creds = {}
    raw = creds if isinstance(creds, dict) else {}
    for f in m["fields"]:
        v = str(raw.get(f["key"]) if raw.get(f["key"]) is not None else f.get("default") or "").strip()
        if f.get("required") and not v:
            raise ValueError("请填写「%s」。" % f["label"])
        clean_creds[f["key"]] = v

    mod = _load_plugin_module(pid)
    session = mod["login"](dict(clean_creds))
    if session is None:
        session = {}
    if not isinstance(session, dict):
        raise ValueError("插件 login() 返回格式不对。")

    with _LOCK:
        auth = _load_auth()
        if isinstance(auth, _Unread):
            raise OSError("钥匙串锁着，插件凭据没存上。解锁后再试。")
        auth[pid] = {"creds": clean_creds, "session": session}
        _store_auth(auth)
        st = _read_state(pdir)
        st["last_error"] = ""
        _write_state(pdir, st)
    return sync(pid)


def logout(pid):
    pid = str(pid or "").strip()
    pdir = _plugin_dir(pid)
    with _LOCK:
        auth = _load_auth()
        if not isinstance(auth, _Unread) and auth.pop(pid, None) is not None:
            _store_auth(auth)
        if os.path.isdir(pdir):
            st = _read_state(pdir)
            st.update(last_error="", total=0, running=0)
            _write_state(pdir, st)
    return True


def _make_alias(pid, iid, name, taken):
    stem = _ALIAS_SAFE.sub("-", str(name or "").strip()).strip("-.")[:48]
    if not stem or not sshconf._ALIAS.match(stem):
        short = _ALIAS_SAFE.sub("", str(iid or ""))[:12] or "node"
        stem = ("%s-%s" % (pid, short))[:48]
    if stem not in taken and sshconf._ALIAS.match(stem):
        return stem
    for n in range(2, 1000):
        cand = ("%s-%d" % (stem[:56], n))[:64]
        if cand not in taken and sshconf._ALIAS.match(cand):
            return cand
    return ("%s-%d" % (pid[:20], int(time.time())))[:64]


def sync(pid):
    """拉取该插件的实例列表并幂等同步到主机列表（释放后保留主机记录、记下 released_at）。"""
    pid = str(pid or "").strip()
    pdir = _plugin_dir(pid)
    if not os.path.isdir(pdir):
        raise ValueError("没有安装这个插件。")
    with _sync_lock(pid):
        auth = _load_auth()
        rec = auth.get(pid) if isinstance(auth, dict) else None
        if not isinstance(rec, dict) or not rec.get("creds"):
            raise ValueError("这个插件还没有登录。")
        creds = dict(rec["creds"])
        session = dict(rec.get("session") or {})
        mod = _load_plugin_module(pid)

        try:
            got = mod["list_instances"](dict(creds), dict(session))
        except Exception as e:                               # noqa: BLE001
            err = str(e) or e.__class__.__name__
            st = _read_state(pdir)
            st["last_error"] = err[:200]
            _write_state(pdir, st)
            raise

        new_session = None
        if isinstance(got, tuple) and len(got) == 2:
            instances, new_session = got
        else:
            instances = got
        if not isinstance(instances, list):
            raise ValueError("插件 list_instances() 必须返回列表。")
        if isinstance(new_session, dict) and new_session != session:
            with _LOCK:
                cur_auth = _load_auth()
                if not isinstance(cur_auth, _Unread) and pid in cur_auth:
                    cur_auth[pid]["session"] = new_session
                    _store_auth(cur_auth)

        now = int(time.time())
        hosts_now = {h["alias"]: h for h in sshconf.list_hosts()}
        taken = set(hosts_now)
        pmeta = sshconf.provider_meta()
        by_iid = {}
        for al, pm in pmeta.items():
            if isinstance(pm, dict) and pm.get("provider") == pid and pm.get("instance_id") and al in hosts_now:
                by_iid[str(pm["instance_id"])] = al

        seen_iids = set()
        changed_aliases = []
        meta_changed = False
        added, updated, released, running_cnt = 0, 0, 0, 0

        for raw in instances:
            if not isinstance(raw, dict):
                continue
            iid = str(raw.get("id") or "").strip()
            if not iid:
                continue
            seen_iids.add(iid)
            running = bool(raw.get("running"))
            host = str(raw.get("host") or "").strip()
            try:
                port = int(raw.get("port") or 22)
            except (TypeError, ValueError):
                port = 22
            if not (1 <= port <= 65535):
                port = 22
            user = str(raw.get("user") or "root").strip() or "root"
            password = str(raw.get("password") or "")
            name = str(raw.get("name") or "").strip()
            old_alias = by_iid.get(iid)

            if running and host:
                running_cnt += 1
                alias = old_alias or _make_alias(pid, iid, name, taken)
                taken.add(alias)
                cur_h = hosts_now.get(alias)
                cur_pw = sshconf.get_password(alias) if cur_h else ""
                need_save = cur_h is None or cur_h.get("host") != host or int(cur_h.get("port") or 22) != port or cur_h.get("user") != user or (bool(password) and cur_pw != password)
                if need_save:
                    payload = {
                        "alias": alias,
                        "host": host,
                        "port": port,
                        "user": user,
                        "addrs": [{"host": host, "port": port}],
                    }
                    if password:
                        payload["password"] = password
                    if cur_h is not None and cur_h.get("identity"):
                        payload["identity"] = cur_h["identity"]
                    if cur_h is None and name and name != alias:
                        payload["remark"] = name[:80]
                    sshhosts.save_host(payload, old_alias=alias if cur_h else None)
                    sshhosts.host_changed(alias)
                    hostcheck.forget(alias)
                    wallmon.wall.forget(alias)
                    changed_aliases.append(alias)
                    if cur_h is None:
                        added += 1
                    else:
                        updated += 1
                prev_pm = pmeta.get(alias) if isinstance(pmeta.get(alias), dict) else {}
                new_pm = {"provider": pid, "instance_id": iid, "released_at": 0}
                if prev_pm != new_pm:
                    sshconf.set_provider_meta(alias, new_pm)
                    meta_changed = True
            elif old_alias:
                prev_pm = pmeta.get(old_alias) if isinstance(pmeta.get(old_alias), dict) else {}
                rel_at = int(prev_pm.get("released_at") or 0) or now
                if int(prev_pm.get("released_at") or 0) != rel_at:
                    sshconf.set_provider_meta(old_alias, {"provider": pid, "instance_id": iid, "released_at": rel_at})
                    meta_changed = True
                released += 1

        # 平台列表里已消失的实例：保留主机记录，记下释放时间（12 小时后大屏自动隐藏）
        for iid, al in by_iid.items():
            if iid in seen_iids:
                continue
            prev_pm = pmeta.get(al) if isinstance(pmeta.get(al), dict) else {}
            rel_at = int(prev_pm.get("released_at") or 0) or now
            if int(prev_pm.get("released_at") or 0) != rel_at:
                sshconf.set_provider_meta(al, {"provider": pid, "instance_id": iid, "released_at": rel_at})
                meta_changed = True
            released += 1

        _write_state(pdir, {
            "last_sync": now,
            "last_error": "",
            "total": len(seen_iids),
            "running": running_cnt,
        })
        return {
            "ok": True,
            "plugin_id": pid,
            "total": len(seen_iids),
            "running": running_cnt,
            "added": added,
            "updated": updated,
            "released": released,
            "changed_aliases": changed_aliases,
            "meta_changed": meta_changed,
        }
