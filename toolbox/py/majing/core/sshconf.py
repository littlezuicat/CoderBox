# -*- coding: utf-8 -*-
"""主机配置：~/.ssh/config 读写、地址池、备注置顶、密码、跨账号分享、连通状态文件。最底层，不建立连接。
对外统一从 majing.core.sshhosts 引用。"""
import hashlib
import json
import logging
import os
import re
import socket
import sys
import threading
import time

import paramiko
from majing.core import account


MARK = "# 克劳德工具箱"          # 标记保持旧名：改了就认不出之前加进 ssh config 的主机
KEY_NAME = "claude_toolbox_ed25519"
_ALIAS = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_LOCK = threading.RLock()
# ------------------------------------------------------------------ 非 UTF-8 文件名（GBK 压缩包解出来的文件名等）
# paramiko 把文件名严格按 UTF-8 解码，目录里只要有一个 GBK 名字，整个目录都读不出来。
# 这里改成：UTF-8 解不了就按 GB18030 解码给界面显示，同时记下原始字节；之后用这个显示名做路径时，发给服务器的还是原始字节，重命名/删除/下载都照常。
_RAW = {}                                # 显示名 → 原始字节（只有非 UTF-8 的名字才会进来）


def _patch_paramiko_names():
    from paramiko import message as _msg
    from paramiko import sftp_client as _sc

    def get_text(self):
        raw = self.get_string()
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            txt = raw.decode("gb18030", "replace")
            if len(_RAW) < 20000:
                _RAW[txt] = raw
            return txt

    orig_b = _sc.b

    def b(s, encoding="utf8"):
        if _RAW and isinstance(s, str):
            segs = s.split("/")
            if any(x in _RAW for x in segs):
                return b"/".join(_RAW.get(x, x.encode("utf-8")) for x in segs)
        return orig_b(s, encoding)

    _msg.Message.get_text = get_text
    _sc.b = b


try:
    _patch_paramiko_names()
except Exception:                        # noqa: BLE001  换了 paramiko 版本结构不同就算了，只是回到原来的行为
    logging.getLogger("majing.ssh").warning("没能打上非 UTF-8 文件名补丁", exc_info=True)


# ------------------------------------------------------------------ 路径
def ssh_dir():
    d = os.environ.get("CLAUDE_SSH_DIR") or os.path.join(os.path.expanduser("~"), ".ssh")
    os.makedirs(d, exist_ok=True)
    return d


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def key_path():
    return os.path.join(ssh_dir(), KEY_NAME)


def _config_path():
    return os.path.join(ssh_dir(), "config")


# ------------------------------------------------------------------ ssh config 读写
def _read_lines():
    try:
        with open(_config_path(), "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return [], "\n"
    text = raw.decode("utf-8", errors="surrogateescape")
    nl = "\r\n" if "\r\n" in text else "\n"
    return text.splitlines(True), nl


def _write_lines(lines):
    p = _config_path()
    bak = p + ".bak-toolbox"
    if os.path.exists(p) and not os.path.exists(bak):
        try:
            with open(p, "rb") as f, open(bak, "wb") as g:
                g.write(f.read())
        except OSError:
            pass
    tmp = p + ".tmp-toolbox"
    with open(tmp, "wb") as f:
        f.write("".join(lines).encode("utf-8", errors="surrogateescape"))
    os.replace(tmp, p)


_HOST_RE = re.compile(r"^\s*Host\s+(.+?)\s*$", re.I)
_MATCH_RE = re.compile(r"^\s*Match\s", re.I)
_KV_RE = re.compile(r"^\s*([A-Za-z]+)\s*(?:=|\s)\s*(.*?)\s*$")


def _blocks(lines):
    """[(start, end, patterns)]：每个 Host 条目占 lines[start:end]（end 不含）。"""
    out, cur = [], None
    for i, ln in enumerate(lines):
        m = _HOST_RE.match(ln)
        if m or _MATCH_RE.match(ln):
            if cur:
                out.append((cur[0], i, cur[1]))
            cur = (i, m.group(1).split() if m else None)
    if cur:
        out.append((cur[0], len(lines), cur[1]))
    return [b for b in out if b[2]]


def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v


def _fields(block):
    f = {}
    for ln in block[1:]:
        if ln.lstrip().startswith("#"):
            continue
        m = _KV_RE.match(ln)
        if m:
            f.setdefault(m.group(1).lower(), _unquote(m.group(2)))
    return f


def _hidden(alias):
    return alias.startswith("coderland-")      # “远程连接”临时建的别名，不算用户的主机


# ------------------------------------------------------------------ 地址池（IP 池）
# 一个主机可以有多个地址（内网 / 公网 / 备用）。ssh config 里只写第一个（系统的 ssh 命令用它），完整顺序存在应用自己的 hosts_pool.json。
def _pool_path():
    return os.path.join(_data_dir(), "hosts_pool.json")


def _load_pool():
    try:
        with open(_pool_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _store_pool(d):
    try:
        with open(_pool_path(), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def is_internal(host):
    """是不是内网地址（RFC1918：10.x、172.16–31.x、192.168.x）。只看字面 IP；域名返回 None（连上以后再按实际对端 IP 判断）。"""
    import ipaddress
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None
    return any(ip in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _norm_addrs(addrs):
    out = []
    for a in addrs or []:
        host = str(a.get("host") or "").strip()
        if not host:
            continue
        if re.search(r"[\s'\"#]", host):
            raise ValueError("地址“%s”里不能有空格或引号。" % host)
        try:
            port = int(a.get("port") or 22)
            assert 1 <= port <= 65535
        except Exception:
            raise ValueError("地址“%s”的端口应是 1–65535 的数字。" % host)
        if not any(x["host"] == host and x["port"] == port for x in out):
            u = str(a.get("user") or "").strip()                 # 这个地址单独的登录用户（同账号设备：系统 sshd 用系统账号，中转用设备 ID）
            via = a.get("via")                                   # 这个地址单独的跳板（同账号设备选路时写）："" 是一定直连，没有这一项就按主机的跳板设置
            out.append({"host": host, "port": port, **({"user": u} if u and not re.search(r"[\s'\"#@:/\\]", u) else {}),
                        **({"via": via} if isinstance(via, str) and (not via or _ALIAS.match(via)) else {})})
    return out


def _at(p, a):
    """连接参数换成地址 a（地址自带用户名时用它的）。"""
    return {**p, "host": a["host"], "port": a["port"], **({"user": a["user"]} if a.get("user") else {}), **({"jump": a["via"], "dial_back": bool(a["via"])} if "via" in a else {})}


def _addrs_for(alias, host, port):
    """这个主机的完整地址顺序：以 ssh config 里的为第一个（config 被外部改过就以 config 为准），其余按存下来的顺序跟在后面。"""
    pool = _load_pool().get(alias, [])
    same = next((a for a in pool if a["host"] == host and a["port"] == port), None)
    primary = {"host": host, "port": port, **{k: same[k] for k in ("user", "via") if same and (same.get(k) or k == "via" and k in same)}}
    rest = [a for a in pool if not (a["host"] == host and a["port"] == port)]
    return [primary] + rest


def _temp_shares_path():
    return os.path.join(_data_dir(), "temp_shares.json")


def _load_temp_shares():
    try:
        with open(_temp_shares_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _save_temp_shares(d):
    p = _temp_shares_path()
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


def is_temp_share(alias):
    alias = (alias or "").strip()
    if not alias:
        return False
    with _LOCK:
        return alias in _load_temp_shares()


def mark_temp_share(alias, meta=None):
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        d = _load_temp_shares()
        d[alias] = {**(meta or {}), "ts": time.time()}
        _save_temp_shares(d)


def unmark_temp_share(alias):
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        d = _load_temp_shares()
        if d.pop(alias, None) is not None:
            _save_temp_shares(d)


# ------------------------------------------------------------------ 主机元数据（备注 / 置顶）
def _host_meta_path():
    return os.path.join(_data_dir(), "host_meta.json")


def _load_host_meta():
    try:
        with open(_host_meta_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return {
                "remarks": d.get("remarks") if isinstance(d.get("remarks"), dict) else {},
                "pinned": d.get("pinned") if isinstance(d.get("pinned"), dict) else {},
                "envs": d.get("envs") if isinstance(d.get("envs"), dict) else {},
            }
    except Exception:                                        # noqa: BLE001
        pass
    return {"remarks": {}, "pinned": {}, "envs": {}}


def _save_host_meta(d):
    p = _host_meta_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"remarks": d.get("remarks") or {}, "pinned": d.get("pinned") or {}, "envs": d.get("envs") or {}}, f, ensure_ascii=False)
    os.replace(tmp, p)


def set_remark(alias, remark):
    """给主机设置或清空显示备注（不改 ~/.ssh/config 里的 Host 别名）。"""
    alias = (alias or "").strip()
    remark = (remark or "").strip()[:80]
    with _LOCK:
        if not any(x["alias"] == alias for x in list_hosts()):
            raise ValueError("没有这个主机。")
        m = _load_host_meta()
        if remark:
            m["remarks"][alias] = remark
        else:
            m["remarks"].pop(alias, None)
        _save_host_meta(m)
    return next(x for x in list_hosts() if x["alias"] == alias)


def set_pinned(alias, pinned):
    """置顶或取消置顶主机。"""
    alias = (alias or "").strip()
    with _LOCK:
        if not any(x["alias"] == alias for x in list_hosts()):
            raise ValueError("没有这个主机。")
        m = _load_host_meta()
        if pinned:
            m["pinned"][alias] = int(time.time())
        else:
            m["pinned"].pop(alias, None)
        _save_host_meta(m)
    return next(x for x in list_hosts() if x["alias"] == alias)


def list_hosts():
    lines, _ = _read_lines()
    pw = _load_pw()
    temp_map = _load_temp_shares()
    hmeta = _load_host_meta()
    remarks_map = hmeta["remarks"]
    pinned_map = hmeta["pinned"]
    hosts = []
    for s, e, pats in _blocks(lines):
        if len(pats) != 1 or any(c in pats[0] for c in "*?!") or _hidden(pats[0]):
            continue
        f = _fields(lines[s:e])
        alias = pats[0]
        host, port = f.get("hostname", alias), int(f["port"]) if f.get("port", "").isdigit() else 22
        addrs = _addrs_for(alias, host, port)
        ident = f.get("identityfile", "")
        common = bool(ident) and os.path.normcase(os.path.normpath(_expand(ident))) == os.path.normcase(os.path.normpath(key_path()))      # 这台主机的 IdentityFile 是不是通用密钥
        jump = f.get("proxyjump", "").strip()
        if jump.lower() == "none":
            jump = ""
        pin_ts = int(pinned_map.get(alias) or 0)
        hosts.append({
            "alias": alias, "host": host, "user": f.get("user", ""), "port": port, "jump": jump,
            "addrs": [{**a, "internal": is_internal(a["host"])} for a in addrs],
            "identity": ident, "has_password": alias in pw, "common_key": common,
            "managed": s > 0 and lines[s - 1].strip() == MARK,
            "auto": any(a["host"].lower().endswith(".rev.majing") for a in addrs),     # 自动发现的同账号设备（devdisco）
            "temp_share": alias in temp_map,                                          # 经临时密码/弹窗授权建立的临时共享会话（断开即清除）
            "remark": str(remarks_map.get(alias) or ""),
            "pinned": pin_ts > 0,
            "pinned_at": pin_ts,
        })
    return hosts


def _fmt(v):
    return '"%s"' % v if re.search(r"\s", v) else v


def _check(h):
    alias = (h.get("alias") or "").strip()
    if not _ALIAS.match(alias):
        raise ValueError("别名只能用字母、数字、点、横线和下划线（最长 64 位）。")
    addrs = _norm_addrs(h["addrs"]) if h.get("addrs") else _norm_addrs([{"host": h.get("host"), "port": h.get("port")}])
    if not addrs:
        raise ValueError("请填写主机的 IP 或域名。")
    host, port = addrs[0]["host"], addrs[0]["port"]
    user = (h.get("user") or "").strip()
    if re.search(r"[\s'\"#]", user):
        raise ValueError("用户名里不能有空格或引号。")
    ident = (h.get("identity") or "").strip()
    if re.search(r"['\"#]", ident):
        raise ValueError("私钥路径里不能有引号。")
    return alias, host, user, port, ident, addrs


def _find_key(blk, key):
    for i in range(1, len(blk)):
        if blk[i].lstrip().startswith("#"):
            continue
        m = _KV_RE.match(blk[i])
        if m and m.group(1).lower() == key.lower():
            return i
    return None


def _set_key(blk, key, val, nl, only_if_missing=False):
    """在一个 Host 条目（行列表）里设置/删除一项，其余行不动。"""
    idx = _find_key(blk, key)
    if val:
        if idx is not None:
            if not only_if_missing:
                blk[idx] = re.match(r"\s*", blk[idx]).group(0) + "%s %s%s" % (key, _fmt(val), nl)
        else:
            last = max(i for i, ln in enumerate(blk) if ln.strip())
            if not blk[last].endswith("\n"):
                blk[last] += nl
            blk.insert(last + 1, "    %s %s%s" % (key, _fmt(val), nl))
    elif idx is not None and key.lower() != "hostname":
        del blk[idx]


def save_host(h, old_alias=None):
    """新增或更新一个主机（同步到 ssh config），密码若给了就加密保存。返回 list_hosts() 里这一项。"""
    alias, host, user, port, ident, addrs = _check(h)
    old = (old_alias or alias).strip()
    with _LOCK:
        lines, nl = _read_lines()
        blocks = _blocks(lines)
        if alias != old and any(b[2] == [alias] for b in blocks):
            raise ValueError("别名“%s”已经有了。" % alias)
        target = next((b for b in blocks if b[2] == [old]), None)
        if not target and any(b[2] == [alias] for b in blocks):
            target = next(b for b in blocks if b[2] == [alias])
            old = alias
        want = [("HostName", host), ("User", user), ("Port", str(port) if port != 22 else ""), ("IdentityFile", ident)]
        if "jump" in h and not h.get("keep_jump"):               # 没带这一项（旧界面/别处调用）就不动 ssh config 里原有的 ProxyJump
            jump = (h.get("jump") or "").strip()
            if jump:
                if not _ALIAS.match(jump) or jump == alias or jump == old:
                    raise ValueError("跳板主机要选另一台已有的主机。")
                if not any(b[2] == [jump] for b in blocks):
                    raise ValueError("跳板主机“%s”不在主机列表里。" % jump)
                nxt, seen = jump, {alias, old}
                while nxt:                                        # 顺着跳板一路查下去，不能绕回自己
                    if nxt in seen:
                        raise ValueError("跳板主机的设置绕成了一圈，请换一台。")
                    seen.add(nxt)
                    nb = next((b for b in blocks if b[2] == [nxt]), None)
                    nxt = _fields(lines[nb[0]:nb[1]]).get("proxyjump", "").strip() if nb else ""
                    if nxt.lower() == "none":
                        nxt = ""
            want.append(("ProxyJump", jump))
        if target:
            s, e, _ = target
            blk = lines[s:e]
            blk[0] = re.match(r"\s*Host\s+", blk[0], re.I).group(0) + alias + (nl if blk[0].endswith("\n") else "")
            for key, val in want:
                _set_key(blk, key, val, nl)
            if ident:
                _set_key(blk, "IdentitiesOnly", "yes", nl, only_if_missing=True)
            lines[s:e] = blk
        else:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += nl
            if lines and lines[-1].strip():
                lines.append(nl)
            lines.append(MARK + nl)
            lines.append("Host %s%s" % (alias, nl))
            for key, val in want:
                if val:
                    lines.append("    %s %s%s" % (key, _fmt(val), nl))
            if ident:
                lines.append("    IdentitiesOnly yes" + nl)
        _write_lines(lines)
        pool_d = _load_pool()
        pool_d.pop(old, None)
        pool_d[alias] = addrs
        _store_pool(pool_d)
        _put_status(old, None)
        _put_status(alias, None)
        pw = h.get("password")
        data = _load_pw()
        if old != alias and old in data:
            data[alias] = data.pop(old)
        if pw:
            data[alias] = pw
        elif h.get("clear_password"):                      # 编辑框里把已存的密码清空了 → 删掉
            data.pop(alias, None)
        _store_pw(data)
        hm = _load_host_meta()
        hm_changed = False
        if old != alias:
            if old in hm["remarks"]:
                hm["remarks"][alias] = hm["remarks"].pop(old)
                hm_changed = True
            if old in hm["pinned"]:
                hm["pinned"][alias] = hm["pinned"].pop(old)
                hm_changed = True
            if old in hm["envs"]:
                hm["envs"][alias] = hm["envs"].pop(old)
                hm_changed = True
        if "remark" in h:
            rv = str(h.get("remark") or "").strip()[:80]
            if rv:
                hm["remarks"][alias] = rv
            else:
                hm["remarks"].pop(alias, None)
            hm_changed = True
        if "pinned" in h:
            if h.get("pinned"):
                hm["pinned"][alias] = int(h.get("pinned_at") or hm["pinned"].get(alias) or time.time())
            else:
                hm["pinned"].pop(alias, None)
            hm_changed = True
        if hm_changed:
            _save_host_meta(hm)
    return next(x for x in list_hosts() if x["alias"] == alias)


def set_identity(alias, ident):
    h = next((x for x in list_hosts() if x["alias"] == alias), None)
    if not h:
        raise ValueError("没有这个主机。")
    save_host({**h, "identity": ident}, alias)


def clear_password(alias):
    """清除已保存的一次性密码（例如共享设备配完免密密钥后，避免过期共享密码残留在密码库里）。"""
    with _LOCK:
        data = _load_pw()
        if data.pop(alias, None) is not None:
            _store_pw(data)


# ------------------------------------------------------------------ 跨账号主机配置分享（导出 + 同主机去重 + IP 池合并）
def _load_all_known_host_keys():
    """读取工具箱及 ~/.ssh/known_hosts 中的全部主机公钥映射：(host_lower, port) -> set('<type> <b64>')。"""
    hk_map = {}
    for path in (_known_hosts(), os.path.join(ssh_dir(), "known_hosts")):
        if not os.path.isfile(path):
            continue
        try:
            hk = paramiko.HostKeys(path)
            for host_pat, sub in hk.items():
                hp = str(host_pat or "").strip().lower()
                if not hp or hp.startswith("|1|"):
                    continue
                if hp.startswith("[") and "]:" in hp:
                    h_part, p_part = hp[1:].rsplit("]:", 1)
                    port = int(p_part) if p_part.isdigit() else 22
                else:
                    h_part, port = hp, 22
                s = hk_map.setdefault((h_part, port), set())
                for ktype, pkey in sub.items():
                    try:
                        s.add("%s %s" % (ktype, pkey.get_base64()))
                    except Exception:                        # noqa: BLE001
                        pass
        except Exception:                                    # noqa: BLE001
            continue
    return hk_map


def _probe_server_key(host, port, timeout=1.3):
    """无认证快速探测 SSH 主机公钥（用于不同 IP/端口识别是否为同一台物理机器）。"""
    h = str(host or "").strip()
    if not h or _is_rev(h):
        return ""
    s = None
    t = None
    try:
        s = socket.create_connection((h, int(port or 22)), timeout=timeout)
        s.settimeout(timeout)
        t = paramiko.Transport(s)
        t.set_log_channel("majing.probe")
        t.banner_timeout = timeout
        t.start_client(timeout=timeout + 0.5)
        k = t.get_remote_server_key()
        return "%s %s" % (k.get_name(), k.get_base64()) if k else ""
    except Exception:                                        # noqa: BLE001
        return ""
    finally:
        if t is not None:
            try:
                t.close()
            except Exception:                                # noqa: BLE001
                pass
        elif s is not None:
            try:
                s.close()
            except Exception:                                # noqa: BLE001
                pass


def _probe_many(addrs, timeout=1.3):
    """几个地址同时探测（一个个来，连不上的每个都要等一两秒）。返回和 addrs 一一对应的公钥，没拿到的是空串。"""
    out = [""] * len(addrs)

    def one(i, a):
        out[i] = _probe_server_key(a.get("host"), a.get("port", 22), timeout=timeout)
    ts = [threading.Thread(target=one, args=(i, a), daemon=True) for i, a in enumerate(addrs)]
    for t in ts:
        t.start()
    end = time.time() + timeout * 2 + 1
    for t in ts:
        t.join(max(0, end - time.time()))
    return list(out)


def _cloned_keys(groups):
    """groups = [(地址集合, 公钥集合)]。同一把主机公钥出现在两台没有共同地址的主机上，就是同一个镜像开出来的容器
    （如 msh、msh2、msh3），这种公钥认不出是哪一台。返回这些公钥。"""
    seen, bad = {}, set()
    for addrs, keys in groups:
        for k in keys:
            if any(not (addrs & o) for o in seen.get(k, ())):
                bad.add(k)
            seen.setdefault(k, []).append(addrs)
    return bad


def _addr_set(addrs):
    return {(str(a["host"]).lower(), int(a.get("port") or 22)) for a in addrs or [] if a.get("host") and not _is_rev(a["host"])}


def _same_ip_other_port(a, b):
    """两组地址里有同一个 IP 的不同端口：多半是一台服务器上的几个容器。"""
    return any(h == h2 and p != p2 for h, p in a for h2, p2 in b)


def _collect_host_keys(addrs, hk_map, probe=False):
    keys = set()
    for a in addrs or []:
        ah = str(a.get("host") or "").strip().lower()
        ap = int(a.get("port") or 22)
        if not ah or _is_rev(ah):
            continue
        keys |= hk_map.get((ah, ap), set())
    if probe and not keys:
        keys.update([k for k in _probe_many((addrs or [])[:3], 1.2) if k][:1])
    return sorted(keys)


def export_share_hosts(aliases):
    """导出指定主机的连接配置（IP 池、密码、跳板机、主机公钥指纹），供跨账号分享。
    私钥绝不发出去：它能登录所有配过的主机，发了就收不回。对方用密码连上后，他的工具箱会配他自己的密钥。"""
    wanted = [str(a or "").strip() for a in (aliases or []) if str(a or "").strip()]
    if not wanted:
        raise ValueError("请选择要分享的主机。")
    all_hosts = {h["alias"]: h for h in list_hosts()}
    pw_map = _load_pw()
    hk_map = _load_all_known_host_keys()
    cloned = _cloned_keys([(_addr_set(h.get("addrs") or [h]), _collect_host_keys(h.get("addrs") or [h], hk_map)) for h in all_hosts.values()])

    ordered_aliases = []
    seen = set()

    def _add_with_jump(al, stack):
        if al in seen or al in stack:
            return
        h = all_hosts.get(al)
        if not h:
            return
        stack.add(al)
        jmp = (h.get("jump") or "").strip()
        if jmp and jmp in all_hosts:
            _add_with_jump(jmp, stack)
        stack.discard(al)
        seen.add(al)
        ordered_aliases.append(al)

    for al in wanted:
        _add_with_jump(al, set())

    out = []
    for al in ordered_aliases:
        h = all_hosts[al]
        addrs = [{"host": a["host"], "port": int(a.get("port") or 22)}
                 for a in (h.get("addrs") or [{"host": h["host"], "port": h["port"]}])
                 if a.get("host") and not _is_rev(a.get("host"))]
        if not addrs:
            continue
        hkeys = _collect_host_keys(addrs, hk_map, probe=not h.get("jump"))      # 要经跳板的，直接探测到的可能是另一台
        out.append({
            "alias": al,
            "remark": h.get("remark") or "",
            "host": addrs[0]["host"],
            "port": addrs[0]["port"],
            "user": h.get("user") or "root",
            "addrs": addrs,
            "jump": h.get("jump") or "",
            "password": pw_map.get(al) or "",
            "host_keys": [] if set(hkeys) & cloned else hkeys,      # 这把公钥好几台都在用（同一个镜像的容器），发过去只会让对方认错
            "cloned": bool(set(hkeys) & cloned),
        })
    if not out:
        raise ValueError("没有找到可分享的主机地址。")
    return out


def _unique_alias(base, taken, suffix=""):
    base = re.sub(r"[^A-Za-z0-9._-]", "-", str(base or "host")).strip(".-_")[:56] or "host"
    if base not in taken:
        return base
    if suffix:
        suf = re.sub(r"[^A-Za-z0-9._-]", "", suffix)[:12]
        cand = ("%s-%s" % (base, suf))[:64]
        if suf and cand not in taken:
            return cand
    i = 2
    while True:
        cand = ("%s-%d" % (base, i))[:64]
        if cand not in taken:
            return cand
        i += 1


_SHARE_BAD = re.compile(r"[\x00-\x20\x7f'\"#;&|<>`$(){}*?!,]")


def _check_shared(user, addrs):
    """别人发来的主机不经确认就写进 ssh config，所以比手填的查得严：不许有空白、引号和命令行特殊字符，也不许用 - 开头冒充 ssh 参数。"""
    for v in [user] + [a["host"] for a in addrs]:
        if _SHARE_BAD.search(v) or v.startswith("-"):
            raise ValueError("分享来的主机地址或用户名不合法。")


def _verified_addrs(info, new_addrs, hk_map):
    """分享里“同一台主机的另一个地址”，要当场连上去、主机公钥和本机已知的一致才能并进已有主机。
    不核对的话，随便谁发个假地址过来，下次连接就会把已存的密码交给它。对方自称的公钥不算数。"""
    if not new_addrs:
        return []
    if not info["keys"]:
        info["keys"].update(_collect_host_keys(info["addrs"], hk_map, probe=True))
    good = []
    for a, k in zip(new_addrs[:6], _probe_many(new_addrs[:6]) if info["keys"] else ()):
        if k and k in info["keys"]:
            _remember_host_key(a["host"], a["port"], k)      # 记下来：这个地址以后换了公钥会被拒绝
            good.append(a)
    return good


def _remember_host_key(host, port, line):
    name = host if port == 22 else "[%s]:%d" % (host, port)
    try:
        with _LOCK:
            hk = paramiko.HostKeys()
            if os.path.exists(_known_hosts()):
                hk.load(_known_hosts())
            e = paramiko.hostkeys.HostKeyEntry.from_line("%s %s" % (name, line))
            hk.add(name, e.key.get_name(), e.key)
            hk.save(_known_hosts())
    except Exception as e:                                   # noqa: BLE001
        logging.getLogger("majing.ssh").info("记录主机公钥失败：%s", e)


def import_shared_hosts(shared_hosts, from_user="", on_save=None):
    """接收他人分享的主机列表（收到就自动导入，没有确认这一步，所以内容一律当不可信的处理）：
    · 同主机过滤：若已有主机的地址重叠，或 SSH 主机公钥指纹一致（即使地址不同，也是同一台物理机），
      则不会新建重复主机；
    · IP 池合并：若是同一台机器但分享带来了新的地址（如对方有内网 IP、本机只有公网 IP），
      核对过主机公钥后合并到已有主机的地址池（IP 池）里，核对不了的不合并；
      同一个镜像开出来的容器公钥都一样（msh2、msh3），公钥分不清时按两台处理：多一条重复的，好过把别的机器的地址并进来；
    · on_save(别名)：写入前调用。同步那边先记成“刚改过”，不然以前删过同名主机的话，刚加进去就会被当成已删除清掉；
    · 登录只用对方给的密码，旧版对方带来的私钥一律不用；连上后由 api._auto_setup_key 配本机自己的密钥。
    """
    incoming = [h for h in (shared_hosts or []) if isinstance(h, dict) and (h.get("host") or h.get("addrs"))]
    if not incoming:
        return {"ok": True, "added": [], "merged": [], "skipped": [], "aliases": []}

    hk_map = _load_all_known_host_keys()
    local_list = [h for h in list_hosts() if not h.get("temp_share")]
    taken_aliases = set(h["alias"] for h in list_hosts())
    pw_map = _load_pw()

    local_info = {}
    for lh in local_list:
        l_addrs = [{"host": a["host"], "port": int(a.get("port") or 22)}
                   for a in (lh.get("addrs") or [{"host": lh["host"], "port": lh["port"]}])
                   if a.get("host")]
        l_addr_set = {(a["host"].lower(), a["port"]) for a in l_addrs if not _is_rev(a["host"])}
        l_keys = set(_collect_host_keys(l_addrs, hk_map, probe=False))
        local_info[lh["alias"]] = {
            "host": lh,
            "addrs": l_addrs,
            "addr_set": l_addr_set,
            "keys": l_keys,
            "user": (lh.get("user") or "").strip().lower(),
        }

    alias_remap = {}
    added, merged, skipped, failed, split = [], [], [], [], []
    cloned = _cloned_keys([(i["addr_set"], i["keys"]) for i in local_info.values()]
                          + [(_addr_set(sh.get("addrs") or [sh]), {str(k).strip() for k in sh.get("host_keys") or []}) for sh in incoming])

    def save(payload, old=None):
        if on_save:
            on_save(payload["alias"])
        return save_host(payload, old)

    def one(sh):
        raw_alias = str(sh.get("alias") or "").strip() or "shared-host"
        in_user = str(sh.get("user") or "root").strip()
        in_user_l = in_user.lower()
        in_addrs = _norm_addrs(sh.get("addrs") or [{"host": sh.get("host"), "port": sh.get("port", 22)}])
        in_addrs = [a for a in in_addrs if not _is_rev(a["host"])]
        if not in_addrs:
            return
        _check_shared(in_user, in_addrs)
        in_addr_set = {(a["host"].lower(), a["port"]) for a in in_addrs}
        in_keys = set(str(k).strip() for k in (sh.get("host_keys") or []) if str(k).strip())
        if not in_keys:
            in_keys = set(_collect_host_keys(in_addrs, hk_map, probe=not sh.get("jump")))
        is_clone = bool(sh.get("cloned")) or bool(in_keys & cloned)

        match_alias = None
        for al, info in local_info.items():
            same_u = (not info["user"]) or (not in_user_l) or (info["user"] == in_user_l)
            if not same_u:
                continue
            if info["addr_set"] & in_addr_set:
                match_alias = al
                break
        if match_alias is not None and is_clone and match_alias != raw_alias and in_addr_set < local_info[match_alias]["addr_set"] \
                and _same_ip_other_port(in_addr_set, local_info[match_alias]["addr_set"] - in_addr_set):
            # 2.1.12 以前把 msh3 的地址错并进了 msh2：拆出来，下面按新主机加
            info = local_info[match_alias]
            info["addrs"] = [a for a in info["addrs"] if (a["host"].lower(), a["port"]) not in in_addr_set]
            info["addr_set"] -= in_addr_set
            lh = info["host"]
            info["host"] = save({"alias": match_alias, "host": info["addrs"][0]["host"], "port": info["addrs"][0]["port"], "user": lh.get("user") or in_user,
                                 "addrs": info["addrs"], "identity": lh.get("identity") or "", "keep_jump": True}, match_alias)
            split.append(match_alias)
            match_alias = None
        if match_alias is None and in_keys and not is_clone:
            for al, info in local_info.items():
                same_u = (not info["user"]) or (not in_user_l) or (info["user"] == in_user_l)
                if not same_u:
                    continue
                if info["keys"] & in_keys and not _same_ip_other_port(in_addr_set, info["addr_set"]):
                    match_alias = al
                    break
            if match_alias is None:                          # 还没连过、不知道公钥的几台，同时探一下（每台只探一次）
                todo = [(al, i) for al, i in local_info.items() if not i["keys"] and not i.get("probed") and i["addrs"] and not i["host"].get("jump")
                        and (not i["user"] or not in_user_l or i["user"] == in_user_l)][:6]
                same = []
                for (al, info), k in zip(todo, _probe_many([i["addrs"][0] for _, i in todo], 1.2)):
                    info["probed"] = True
                    if k:
                        info["keys"].add(k)
                        if k in in_keys and not _same_ip_other_port(in_addr_set, info["addr_set"]):
                            same.append(al)
                match_alias = same[0] if len(same) == 1 else None      # 好几台都对得上，就是公钥分不清

        sh_pw = str(sh.get("password") or "")

        if match_alias is not None:
            alias_remap[raw_alias] = match_alias
            info = local_info[match_alias]
            lh = info["host"]
            new_addrs = _verified_addrs(info, [a for a in in_addrs if (a["host"].lower(), a["port"]) not in info["addr_set"]], hk_map)
            need_cred = bool(sh_pw) and not lh.get("has_password") and not lh.get("identity")
            if new_addrs or need_cred:
                merged_addrs = list(info["addrs"]) + new_addrs
                payload = {
                    "alias": match_alias,
                    "host": merged_addrs[0]["host"],
                    "port": merged_addrs[0]["port"],
                    "user": lh.get("user") or in_user,
                    "addrs": merged_addrs,
                    "identity": lh.get("identity") or "",
                    "keep_jump": True,
                }
                if sh_pw and not pw_map.get(match_alias):
                    payload["password"] = sh_pw
                saved = save(payload, match_alias)
                info["host"] = saved
                info["addrs"] = merged_addrs
                info["addr_set"] |= {(a["host"].lower(), a["port"]) for a in new_addrs}
                if new_addrs:
                    merged.append(match_alias)
                else:
                    skipped.append(match_alias)
            else:
                skipped.append(match_alias)
            return

        new_alias = _unique_alias(raw_alias, taken_aliases, suffix=from_user)
        taken_aliases.add(new_alias)
        alias_remap[raw_alias] = new_alias
        raw_jump = str(sh.get("jump") or "").strip()
        mapped_jump = alias_remap.get(raw_jump, raw_jump)
        if mapped_jump and mapped_jump not in taken_aliases:
            mapped_jump = ""
        payload = {
            "alias": new_alias,
            "host": in_addrs[0]["host"],
            "port": in_addrs[0]["port"],
            "user": in_user,
            "addrs": in_addrs,
            "jump": mapped_jump,
            "identity": "",
        }
        if sh_pw:
            payload["password"] = sh_pw
        remark = str(sh.get("remark") or "").strip()[:80]
        if remark:
            payload["remark"] = remark
        saved = save(payload)
        local_info[new_alias] = {
            "host": saved,
            "addrs": list(in_addrs),
            "addr_set": set(in_addr_set),
            "keys": set(in_keys),
            "user": in_user_l,
        }
        added.append(new_alias)

    for sh in incoming:
        try:
            one(sh)
        except ValueError as e:                              # 一台不合法不影响其它的
            failed.append(str(sh.get("alias") or "")[:64])
            logging.getLogger("majing.ssh").warning("分享来的主机没有加入：%s", e)

    return {"ok": True, "added": added, "merged": merged, "skipped": skipped, "failed": failed, "aliases": added + merged + split}


# ------------------------------------------------------------------ 密码（明文保存，2026-12-14 用户要求：编辑主机时要能反复看到）
def _pw_path():
    return os.path.join(_data_dir(), "hosts_pw.json")


def _old_pw_path():
    return os.path.join(_data_dir(), "hosts.bin")          # 2.0.201 及以前：DPAPI 加密保存


def _load_pw():
    try:
        with open(_pw_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        pass
    except Exception:
        return {}
    try:                                                    # 第一次：把旧的加密文件迁过来
        with open(_old_pw_path(), "rb") as f:
            d = json.loads(account._unprotect(f.read()).decode("utf-8"))
    except Exception:
        return {}
    try:
        _store_pw(d)
        os.remove(_old_pw_path())
    except OSError:
        pass
    return d


def _store_pw(d):
    p = _pw_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def get_password(alias):
    return _load_pw().get(alias, "")


def _known_hosts():
    return os.path.join(_data_dir(), "known_hosts")


def _expand(p):
    return os.path.expanduser(p) if p else p


def _key_candidates(p):
    """按顺序尝试的私钥文件：主机自己写的 IdentityFile，其次通用密钥。"""
    out, seen = [], set()
    for c in (_expand(p.get("identity")), key_path()):
        # “~/.ssh/x” 展开出来是正斜杠、通用密钥路径是反斜杠：按规范化路径去重，否则同一把钥会试两遍（多一次失败登录）
        k = os.path.normcase(os.path.abspath(c)) if c else ""
        if c and os.path.isfile(c) and k not in seen:
            seen.add(k)
            out.append(c)
    return out


def _is_rev(host):
    try:
        from majing.core import devdisco
        return bool(devdisco.rev_device(host))
    except Exception:                                            # noqa: BLE001
        return False


# ------------------------------------------------------------------ 连通性状态（存成文件，下次打开直接显示上次的结果）
def _status_path():
    return os.path.join(_data_dir(), "hosts_status.json")


def load_status():
    try:
        with open(_status_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _os_path():
    return os.path.join(_data_dir(), "hosts_os.json")


def load_os():
    """每台主机上次认出来的操作系统：{别名: {family, name}}。不在线时也照样显示。"""
    try:
        with open(_os_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def put_os(alias, info):
    """记下操作系统；和原来一样就不写，返回有没有变。"""
    with _LOCK:
        d = load_os()
        if d.get(alias) == info:
            return False
        d[alias] = info
        try:
            with open(_os_path(), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
        except OSError:
            pass
    return True


def _put_status(alias, res):
    with _LOCK:
        d = load_status()
        if res is None:
            if d.pop(alias, None) is None:
                return
        else:
            d[alias] = {**res, "t": time.time()}
        try:
            with open(_status_path(), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
        except OSError:
            pass
