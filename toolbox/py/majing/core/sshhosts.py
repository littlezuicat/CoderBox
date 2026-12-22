# -*- coding: utf-8 -*-
"""主机与两端直连传输：和用户的 ~/.ssh/config 双向同步，密码加密保存，一把通用密钥配给所有主机，SFTP 直连收发文件。

- 主机列表 = ~/.ssh/config 里的 Host 条目（单个、不带通配符的）。本程序新增的条目前面有一行 “# 克劳德工具箱” 标记；
  改动只触及对应条目的 HostName/User/Port/IdentityFile 几行，其它内容原样保留，首次写入前备份成 config.bak-toolbox。
- 密码不写进 ssh config，单独用系统用户加密（Windows DPAPI）存放；私钥是用户自己 ~/.ssh 里的文件。
- 通用密钥：~/.ssh/claude_toolbox_ed25519 和 .pub 两个文件，所有主机共用。
- 主机指纹单独记在应用自己的 known_hosts，首次连接信任并记录，之后指纹变了就拒绝。"""
import logging
import getpass
import hashlib
import json
import os
import posixpath
import queue
import re
import shlex
import base64
import contextlib
import socket
import stat as statmod
import subprocess
import sys
import threading
import tempfile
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
            out.append({"host": host, "port": port, **({"user": u} if u and not re.search(r"[\s'\"#@:/\\]", u) else {})})
    return out


def _at(p, a):
    """连接参数换成地址 a（地址自带用户名时用它的）。"""
    return {**p, "host": a["host"], "port": a["port"], **({"user": a["user"]} if a.get("user") else {})}


def _addrs_for(alias, host, port):
    """这个主机的完整地址顺序：以 ssh config 里的为第一个（config 被外部改过就以 config 为准），其余按存下来的顺序跟在后面。"""
    pool = _load_pool().get(alias, [])
    same = next((a for a in pool if a["host"] == host and a["port"] == port), None)
    primary = {"host": host, "port": port, **({"user": same["user"]} if same and same.get("user") else {})}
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
            }
    except Exception:                                        # noqa: BLE001
        pass
    return {"remarks": {}, "pinned": {}}


def _save_host_meta(d):
    p = _host_meta_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"remarks": d.get("remarks") or {}, "pinned": d.get("pinned") or {}}, f, ensure_ascii=False)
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


def delete_host(alias):
    with _LOCK:
        lines, _ = _read_lines()
        for s, e, pats in _blocks(lines):
            if pats == [alias]:
                if s > 0 and lines[s - 1].strip() == MARK:
                    s -= 1
                    if s > 0 and not lines[s - 1].strip():
                        s -= 1
                del lines[s:e]
                _write_lines(lines)
                break
        data = _load_pw()
        if data.pop(alias, None) is not None:
            _store_pw(data)
        pool_d = _load_pool()
        if pool_d.pop(alias, None) is not None:
            _store_pool(pool_d)
        hm = _load_host_meta()
        if (hm["remarks"].pop(alias, None) is not None) or (hm["pinned"].pop(alias, None) is not None):
            _save_host_meta(hm)
        _put_status(alias, None)
    unmark_temp_share(alias)
    drop_exec(alias)
    _drop(alias)
    return True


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
def shared_keys_dir():
    return os.path.join(ssh_dir(), "shared_keys")


def save_shared_key_pem(pem_text):
    """把接收到的私密 SSH 密钥保存到 ~/.ssh/shared_keys/shared_<hash>.key（0600），绝不碰本机通用密钥。"""
    pem = (pem_text or "").strip()
    if not pem:
        return ""
    d = shared_keys_dir()
    os.makedirs(d, exist_ok=True)
    if sys.platform != "win32":
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    import hashlib
    tag = hashlib.sha256(pem.encode("utf-8")).hexdigest()[:12]
    kp = os.path.join(d, "shared_%s.key" % tag)
    if not os.path.isfile(kp):
        tmp = kp + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(pem + "\n")
        if sys.platform != "win32":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        os.replace(tmp, kp)
    elif sys.platform != "win32":
        try:
            os.chmod(kp, 0o600)
        except OSError:
            pass
    return kp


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


def _collect_host_keys(addrs, hk_map, probe=False):
    keys = set()
    for a in addrs or []:
        ah = str(a.get("host") or "").strip().lower()
        ap = int(a.get("port") or 22)
        if not ah or _is_rev(ah):
            continue
        keys |= hk_map.get((ah, ap), set())
    if probe and not keys:
        for a in (addrs or [])[:3]:
            k = _probe_server_key(a.get("host"), a.get("port", 22), timeout=1.2)
            if k:
                keys.add(k)
                break
    return sorted(keys)


def export_share_hosts(aliases):
    """导出指定主机的完整直连配置（含 IP 池、密码、可用私钥、跳板机与主机公钥指纹），供跨账号分享。"""
    wanted = [str(a or "").strip() for a in (aliases or []) if str(a or "").strip()]
    if not wanted:
        raise ValueError("请选择要分享的主机。")
    all_hosts = {h["alias"]: h for h in list_hosts()}
    pw_map = _load_pw()
    hk_map = _load_all_known_host_keys()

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
        priv_pem = ""
        for cand in _key_candidates(h):
            try:
                raw = open(cand, "r", encoding="utf-8").read().strip()
                if "PRIVATE KEY" in raw and len(raw) <= 16000:
                    priv_pem = raw
                    break
            except OSError:
                continue
        hkeys = _collect_host_keys(addrs, hk_map, probe=True)
        out.append({
            "alias": al,
            "remark": h.get("remark") or "",
            "host": addrs[0]["host"],
            "port": addrs[0]["port"],
            "user": h.get("user") or "root",
            "addrs": addrs,
            "jump": h.get("jump") or "",
            "password": pw_map.get(al) or "",
            "private_key_pem": priv_pem,
            "host_keys": hkeys,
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


def import_shared_hosts(shared_hosts, from_user=""):
    """接收他人分享的主机列表：
    · 同主机过滤：若已有主机的地址重叠，或 SSH 主机公钥指纹一致（即使地址不同，也是同一台物理机），
      则不会新建重复主机；
    · IP 池合并：若是同一台机器但分享带来了新的地址（如对方有内网 IP、本机只有公网 IP），
      自动合并到已有主机的地址池（IP 池）里；
    · 完整凭证：若带有私钥，独立保存到 ~/.ssh/shared_keys/，不覆盖本机通用密钥。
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
    added, merged, skipped = [], [], []

    for sh in incoming:
        raw_alias = str(sh.get("alias") or "").strip() or "shared-host"
        in_user = str(sh.get("user") or "root").strip()
        in_user_l = in_user.lower()
        in_addrs = _norm_addrs(sh.get("addrs") or [{"host": sh.get("host"), "port": sh.get("port", 22)}])
        in_addrs = [a for a in in_addrs if not _is_rev(a["host"])]
        if not in_addrs:
            continue
        in_addr_set = {(a["host"].lower(), a["port"]) for a in in_addrs}
        in_keys = set(str(k).strip() for k in (sh.get("host_keys") or []) if str(k).strip())
        if not in_keys:
            in_keys = set(_collect_host_keys(in_addrs, hk_map, probe=True))

        match_alias = None
        for al, info in local_info.items():
            same_u = (not info["user"]) or (not in_user_l) or (info["user"] == in_user_l)
            if not same_u:
                continue
            if info["addr_set"] & in_addr_set:
                match_alias = al
                break
        if match_alias is None and in_keys:
            for al, info in local_info.items():
                same_u = (not info["user"]) or (not in_user_l) or (info["user"] == in_user_l)
                if not same_u:
                    continue
                if info["keys"] & in_keys:
                    match_alias = al
                    break
            if match_alias is None:
                probed = 0
                for al, info in local_info.items():
                    same_u = (not info["user"]) or (not in_user_l) or (info["user"] == in_user_l)
                    if not same_u or info["keys"] or probed >= 4:
                        continue
                    probed += 1
                    pk = _collect_host_keys(info["addrs"], hk_map, probe=True)
                    if pk:
                        info["keys"].update(pk)
                        if info["keys"] & in_keys:
                            match_alias = al
                            break

        sh_pw = str(sh.get("password") or "")
        sh_pem = str(sh.get("private_key_pem") or "").strip()

        if match_alias is not None:
            alias_remap[raw_alias] = match_alias
            info = local_info[match_alias]
            lh = info["host"]
            new_addrs = [a for a in in_addrs if (a["host"].lower(), a["port"]) not in info["addr_set"]]
            need_cred = (not lh.get("has_password") and not lh.get("identity")) and (bool(sh_pw) or bool(sh_pem))
            if new_addrs or need_cred:
                merged_addrs = list(info["addrs"]) + new_addrs
                ident = lh.get("identity") or ""
                if not ident and sh_pem:
                    ident = save_shared_key_pem(sh_pem)
                payload = {
                    "alias": match_alias,
                    "host": merged_addrs[0]["host"],
                    "port": merged_addrs[0]["port"],
                    "user": lh.get("user") or in_user,
                    "addrs": merged_addrs,
                    "identity": ident,
                    "keep_jump": True,
                }
                if sh_pw and not pw_map.get(match_alias):
                    payload["password"] = sh_pw
                saved = save_host(payload, match_alias)
                info["host"] = saved
                info["addrs"] = merged_addrs
                info["addr_set"] |= {(a["host"].lower(), a["port"]) for a in new_addrs}
                info["keys"] |= in_keys
                if new_addrs:
                    merged.append(match_alias)
                else:
                    skipped.append(match_alias)
            else:
                skipped.append(match_alias)
            continue

        new_alias = _unique_alias(raw_alias, taken_aliases, suffix=from_user)
        taken_aliases.add(new_alias)
        alias_remap[raw_alias] = new_alias
        ident = save_shared_key_pem(sh_pem) if sh_pem else ""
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
            "identity": ident,
        }
        if sh_pw:
            payload["password"] = sh_pw
        remark = str(sh.get("remark") or "").strip()[:80]
        if remark:
            payload["remark"] = remark
        saved = save_host(payload)
        local_info[new_alias] = {
            "host": saved,
            "addrs": list(in_addrs),
            "addr_set": set(in_addr_set),
            "keys": set(in_keys),
            "user": in_user_l,
        }
        added.append(new_alias)

    return {"ok": True, "added": added, "merged": merged, "skipped": skipped, "aliases": added + merged}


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


# ------------------------------------------------------------------ 连接
log = logging.getLogger("majing.ssh")


class _TOFU(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)


def _known_hosts():
    return os.path.join(_data_dir(), "known_hosts")


def _expand(p):
    return os.path.expanduser(p) if p else p


def _load_key(path):
    try:
        return paramiko.PKey.from_path(path)
    except paramiko.PasswordRequiredException:
        raise ValueError("私钥 %s 有密码短语，暂时不支持，请用没有密码短语的私钥，或点“一键创建密钥”。" % os.path.basename(path))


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


def _winerr(e):
    """从各种包装过的异常里取 Windows 套接字错误码（没有就 None）。"""
    seen = 0
    while e is not None and seen < 5:
        w = getattr(e, "winerror", None)
        if w:
            return w
        if isinstance(e, paramiko.ssh_exception.NoValidConnectionsError):
            for sub in (getattr(e, "errors", None) or {}).values():
                w = getattr(sub, "winerror", None)
                if w:
                    return w
        e = e.__cause__ or e.__context__
        seen += 1
    return None


def _explain(e, host, port):
    if _winerr(e) == 10013:
        return ("本机的网络访问被拦截了（WinError 10013）：Windows 防火墙、杀毒/VPN（如 aTrust）或 Clash 虚拟网卡不让工具箱连 %s:%d。"
                "请把“码境工具箱”加进防火墙/代理软件的放行名单，或退出冲突的 VPN 后重试。") % (host, port)
    if isinstance(e, paramiko.SSHException) and "banner" in str(e).lower():
        if isinstance(e.__cause__ or e.__context__, (socket.timeout, TimeoutError)):
            return "连接 %s:%d 超时，请检查 IP、端口和网络。" % (host, port)
        return "%s:%d 的 SSH 握手被中途断开了（中转或网络不稳，已自动重试仍失败），请稍后再试。" % (host, port)
    if isinstance(e, paramiko.BadHostKeyException):
        return "主机“%s”的身份和上次记录的不一致（可能被冒充，也可能重装过系统）。如果确认是重装，请删掉应用数据目录里 known_hosts 对应的行。" % host
    if isinstance(e, paramiko.AuthenticationException):
        return "认证失败：密码或密钥不对。"
    if isinstance(e, (socket.timeout, TimeoutError)) or (isinstance(e, paramiko.SSHException) and "no existing session" in str(e).lower()):
        return "连接 %s:%d 超时，请检查 IP、端口和网络。" % (host, port)
    if isinstance(e, socket.gaierror):
        return "找不到主机“%s”，请检查 IP 或域名。" % host
    if isinstance(e, (ConnectionRefusedError, paramiko.ssh_exception.NoValidConnectionsError)):
        return "%s:%d 拒绝了连接，对方可能没开 SSH 服务或端口不对。" % (host, port)
    if isinstance(e, ValueError):
        return str(e)
    return "连接失败：%s" % (e,)


class AuthError(ConnectionError):
    """认证失败（密码/密钥不对）或没有凭据：换地址也没用，不再往下试。"""


class NeedLoginError(AuthError):
    """主控连接共享设备时未登录码境账号或登录已失效。"""


def _tag(c, a, via, prio):
    c.tb_addr = a
    c.tb_via = via
    c.tb_prio = prio                    # 在地址池里的序号，越小优先级越高
    if getattr(c, "tb_jump", None):                     # 经跳板：对端是跳板转发出来的，目标的地址对本机来说不算“内网”
        c.tb_ip, c.tb_internal = a["host"], False
        return
    try:
        c.tb_ip = c.get_transport().getpeername()[0]
        c.tb_internal = is_internal(c.tb_ip) is True
    except Exception:
        c.tb_ip, c.tb_internal = a["host"], bool(is_internal(a["host"]))


def _is_rev(host):
    try:
        from majing.core import devdisco
        return bool(devdisco.rev_device(host))
    except Exception:                                            # noqa: BLE001
        return False


def ordered_addrs(p):
    """连接用的地址顺序：内网 IP（10.x/172.16–31.x/192.168.x）排前面，然后是同账号设备的“反向直连”，其余保持地址池里的顺序。"""
    addrs = _norm_addrs(p["addrs"]) if p.get("addrs") else _norm_addrs([{"host": p.get("host"), "port": p.get("port")}])
    inner = [a for a in addrs if is_internal(a["host"]) is True]
    rev = [a for a in addrs if _is_rev(a["host"])]
    return inner + rev + [a for a in addrs if is_internal(a["host"]) is not True and not _is_rev(a["host"])]


def connect(p, timeout=10, use_password=True, use_key=True, on_better=None):
    """p: {host,port,user,identity,password,addrs?}。**内网优先，内网不行再走公网**（2026-12-06 用户要求）：
    1) 先试内网地址：不做单独的 TCP 探测（Clash/Mihomo TUN 会对任何地址假成功，且会给对方 sshd 多造一条未认证连接），
       直接连且把 TCP/banner 超时收短到 2 秒——真在内网时毫秒级拿到 banner，握手偶发被 sshd 掐断（<1 秒）会快重试；
       不在内网（含开着 Clash TUN）时约 2 秒放弃，立刻改走公网；
    2) 内网都不行，才去连其余地址（多个时同时连，谁先连上用谁；后面优先级更高的连上了就调 on_better(client, via)，没给回调就关掉）。
    认证失败（密码/密钥不对）换地址也没用，直接报错（内网 IP 的认证失败除外：可能是别的局域网里同 IP 的另一台机器，还会再试公网）。
    返回 (client, via)；via 是 'key' 或 'password'。client.tb_addr / tb_ip / tb_internal / tb_prio 记录实际用的是哪个地址、对端 IP、是不是内网、优先级序号（按 ordered_addrs 的顺序）。"""
    addrs = ordered_addrs(p)
    if not addrs:
        raise ConnectionError("没有可用的地址。")
    inner = [i for i, a in enumerate(addrs) if is_internal(a["host"]) is True]
    if inner and len(inner) < len(addrs):
        jump = (p.get("jump") or "").strip().lower() not in ("", "none")
        inner_err = None
        for i in inner:
            a = addrs[i]
            t0 = time.time()
            # 经跳板时要等跳板建连，超时放宽；直连内网时收短 TCP/banner 超时，不在内网或经 Clash TUN 时 ~2s 快速切公网
            t_conn = min(timeout, 6) if jump else min(timeout, 2.0)
            t_banner = min(timeout, 4) if jump else min(timeout, 2.0)
            t_auth = min(timeout, 6)
            try:
                c, via = _connect_one(_at(p, a), t_conn, use_password, use_key,
                                      retry_slow=False, banner_timeout=t_banner, auth_timeout=t_auth)
            except Exception as e:                                   # noqa: BLE001
                log.info("内网 %s:%s 没连上（%.1fs），改走公网：%s", a["host"], a["port"], time.time() - t0, e)
                if isinstance(e, AuthError):
                    inner_err = e
                continue
            log.info("连接 %s:%s 成功（内网，%.1fs，%s 登录）", a["host"], a["port"], time.time() - t0, via)
            _tag(c, a, via, i)
            return c, via
        try:
            return _race(p, addrs, [i for i in range(len(addrs)) if i not in inner], timeout, use_password, use_key, on_better)
        except AuthError:
            raise
        except Exception:
            if inner_err is not None:                                # 公网连不上、内网是密码不对：报密码不对更有用
                raise inner_err
            raise
    return _race(p, addrs, list(range(len(addrs))), timeout, use_password, use_key, on_better)


def _race(p, addrs, idx, timeout, use_password, use_key, on_better):
    """addrs 里序号在 idx 中的地址同时去连，谁先连上先用谁。"""
    n = len(idx)
    q = queue.Queue()

    def one(i, a):
        t = timeout if i == idx[-1] else min(timeout, 4)        # 前面的地址连不上要快点放弃
        t0 = time.time()
        try:
            c, via = _connect_one(_at(p, a), t, use_password, use_key)
        except AuthError as e:
            log.warning("连接 %s:%s 认证失败（%.1fs）：%s", a["host"], a["port"], time.time() - t0, e)
            q.put((i, None, None, e))
            return
        except Exception as e:                                   # noqa: BLE001
            log.info("连接 %s:%s 没连上（%.1fs，超时设 %ss）：%s", a["host"], a["port"], time.time() - t0, t, e)
            q.put((i, None, None, e))
            return
        log.info("连接 %s:%s 成功（%.1fs，%s 登录）", a["host"], a["port"], time.time() - t0, via)
        _tag(c, a, via, i)
        q.put((i, c, via, None))

    for i in idx:
        threading.Thread(target=one, args=(i, addrs[i]), daemon=True).start()
    pending = set(idx)
    last = None
    got = None                                                   # (i, c, via)
    while pending:
        i, c, via, err = q.get()
        pending.discard(i)
        if c is not None:
            got = (i, c, via)
            break
        if isinstance(err, AuthError):
            if pending:
                threading.Thread(target=_drain, args=(q, pending, n, None, None), daemon=True).start()
            raise err
        last = err
    if got is None:
        if n > 1:
            raise ConnectionError("所有地址都连不上（共 %d 个）。最后一个：%s" % (n, last))
        raise last
    # 剩下还在连的：优先级更高的连上了就换过去，其余关掉
    if pending:
        threading.Thread(target=_drain, args=(q, pending, n, got[0], on_better), daemon=True).start()
    return got[1], got[2]


def _drain(q, pending, n, cur, on_better):
    """收尾：把还没出结果的连接处理掉。cur 是已经在用的那个连接的序号（None=没有）。"""
    best = cur
    while pending:
        i, c, via, err = q.get()
        pending.discard(i)
        if c is None:
            continue
        if on_better is not None and (best is None or i < best) and cur is not None:
            best = i
            try:
                on_better(c, via)
                continue
            except Exception as e:                               # noqa: BLE001
                log.info("换到优先级更高的地址失败：%s", e)
        try:
            c.close()
        except Exception:                                        # noqa: BLE001
            pass


RELAY_TOKEN_PREFIX = "\x00cl1\x00"
RELAY_ASK_PREFIX = "\x00cl2\x00"
RELAY_CHK_PREFIX = "\x00cl2c\x00"
RELAY_ASK_PW_PREFIX = "\x00cl2p\x00"


def is_share_relay(host, port):
    """这个地址是不是码境工具箱的共享中转（默认 code.zuicat.cn:41764，支持 MAJING_RELAY_HOST/PORT 测试覆盖）。"""
    from majing.core import sharetunnel
    return (host or "").strip().lower() == sharetunnel.CFG["host"].lower() and int(port or 22) == int(sharetunnel.CFG["port"])


def _relay_token():
    """主控连接共享中转必须已登录码境账号；返回登录凭证，否则抛 NeedLoginError。"""
    tok = account.token()
    if not tok:
        raise NeedLoginError("连接共享设备需要先登录码境账号（设置 → 码境账号，或运行 coderland account login）。")
    return tok


def _trust_openssh_known_host(host, port, key):
    """把中转的主机指纹同步进 ~/.ssh/known_hosts（仅当该主机尚无记录时追加，绝不覆盖冲突指纹），
    让配置密钥后的原生 ssh / VS Code / Claude 首次直连无需手工确认 yes。"""
    if not host or key is None:
        return
    try:
        spec = "[%s]:%d" % (host, int(port)) if int(port) != 22 else host
        ktype, kb64 = key.get_name(), key.get_base64()
        kh = os.path.join(ssh_dir(), "known_hosts")
        lines = []
        if os.path.exists(kh):
            with open(kh, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            for ln in lines:
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split()
                if len(parts) >= 3 and spec in parts[0].split(",") and parts[1] == ktype:
                    return                                   # 已有该主机同类型记录，不动它
        nl = "\n"
        with open(kh, "a", encoding="utf-8", newline="\n") as f:
            if lines and not lines[-1].endswith("\n"):
                f.write(nl)
            f.write("%s %s %s\n" % (spec, ktype, kb64))
    except Exception as e:                                   # noqa: BLE001
        log.debug("写入 ~/.ssh/known_hosts 跳过：%s", e)


def bind_relay_key(key_file=None):
    """向共享中转（tb-relay）登记“本机 SSH 公钥 ↔ 当前码境账号”，让原生 ssh / VS Code / Claude 也能免密直连。"""
    from majing.core import sharetunnel
    tok = _relay_token()
    kp = key_file or key_path()
    pkey = _load_key(kp)
    host, port = sharetunnel.CFG["host"], int(sharetunnel.CFG["port"])
    c = paramiko.SSHClient()
    kh = _known_hosts()
    if os.path.exists(kh):
        try:
            c.load_host_keys(kh)
        except Exception:                                    # noqa: BLE001
            pass
    c.set_missing_host_key_policy(_TOFU())
    try:
        c.connect(hostname=host, port=port, username="_bindkey", pkey=pkey, timeout=10,
                  banner_timeout=10, auth_timeout=10, allow_agent=False, look_for_keys=False)
        try:
            c.save_host_keys(kh)
        except Exception:                                    # noqa: BLE001
            pass
        _trust_openssh_known_host(host, port, c.get_transport().get_remote_server_key())
        code, out, err = _run(c, "bind " + tok, timeout=12)
        if code != 0:
            if "invalid_token" in err:
                raise NeedLoginError("码境账号登录已失效，请重新登录后再试。")
            raise ConnectionError("向中转绑定密钥失败：%s" % (err.strip() or code))
        parts = out.strip().split(None, 1)
        return {"ok": True, "username": parts[1] if len(parts) > 1 else ""}
    except NeedLoginError:
        raise
    except ConnectionError:
        raise
    except Exception as e:                                   # noqa: BLE001
        raise ConnectionError(_explain(e, host, port))
    finally:
        try:
            c.close()
        except Exception:                                    # noqa: BLE001
            pass


def unbind_relay_key(key_file=None):
    """退出码境账号时通知中转解除本机通用公钥绑定（网络不通时静默忽略）。"""
    from majing.core import sharetunnel
    kp = key_file or key_path()
    if not os.path.isfile(kp):
        return False
    c = paramiko.SSHClient()
    kh = _known_hosts()
    if os.path.exists(kh):
        try:
            c.load_host_keys(kh)
        except Exception:                                    # noqa: BLE001
            pass
    c.set_missing_host_key_policy(_TOFU())
    try:
        pkey = _load_key(kp)
        c.connect(hostname=sharetunnel.CFG["host"], port=int(sharetunnel.CFG["port"]), username="_unbindkey", pkey=pkey,
                  timeout=6, banner_timeout=6, auth_timeout=6, allow_agent=False, look_for_keys=False)
        _run(c, "unbind", timeout=6)
        return True
    except Exception:                                        # noqa: BLE001
        return False
    finally:
        try:
            c.close()
        except Exception:                                    # noqa: BLE001
            pass


def find_share_host(code):
    """查找已保存的指向指定共享设备码的主机条目。"""
    low = (code or "").strip().lower()
    if not low:
        return None
    for h in list_hosts():
        if is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == low:
            return h
    return None


class JumpError(ConnectionError):
    """跳板主机这一段出了问题（连不上跳板 / 跳板不让转发 / 配置写错）：换密钥、换密码都没用，直接报错。"""


_JUMPING = threading.local()                                     # 本线程正在经过的跳板别名，防止 A→B→A 的循环设置把自己卡死


def _jump_channel(p, host, port, timeout):
    """经 p["jump"]（另一台主机的别名）开一条到 host:port 的转发通道（等同 ssh -J / ProxyJump），当作 socket 交给 paramiko。
    私钥/密码都只在本机用，跳板上看到的只是加密后的 SSH 流量（direct-tcpip 转发，没有 agent 转发）。"""
    jump = (p.get("jump") or "").strip()
    stack = getattr(_JUMPING, "s", None)
    if stack is None:
        stack = _JUMPING.s = []
    if jump in stack or jump == p.get("alias") or len(stack) >= 4:
        raise JumpError("跳板主机的设置绕成了一圈（%s），请检查各主机的“跳板主机”。" % " → ".join(stack + [jump]))
    if not any(h["alias"] == jump for h in list_hosts()):
        raise JumpError("跳板主机“%s”不在主机列表里（ssh config 的 ProxyJump 目前只支持写另一台主机的别名）。" % jump)
    stack.append(jump)
    try:
        try:
            jc = exec_client(jump)
        except Exception as e:                                   # noqa: BLE001
            raise JumpError("连不上跳板主机“%s”：%s" % (jump, e))
        try:
            return jc.get_transport().open_channel("direct-tcpip", (host, port), ("127.0.0.1", 0), timeout=timeout)
        except Exception as e:                                   # noqa: BLE001
            if isinstance(e, paramiko.ChannelException):
                raise JumpError("跳板主机“%s”没能转发到 %s:%d（对方端口没开、不通，或跳板的 sshd 禁止了端口转发 AllowTcpForwarding）。" % (jump, host, port))
            raise JumpError("经跳板主机“%s”转发到 %s:%d 失败：%s" % (jump, host, port, e))
    finally:
        stack.pop()


def _connect_one(p, timeout=10, use_password=True, use_key=True, retry_slow=True, banner_timeout=None, auth_timeout=None):
    """连一个地址。握手被掐断这类偶发错误会重试；retry_slow=False 时只重试“很快就被断开”的（sshd 的 MaxStartups 拒绝是立刻断，共试 4 次），
    等满超时才失败的不重试（多半是这个地址根本到不了，比如经 Clash TUN 的假连接），好让调用方快点换地址。"""
    host, port = p["host"], int(p.get("port") or 22)
    bt = banner_timeout if banner_timeout is not None else timeout
    at = auth_timeout if auth_timeout is not None else timeout
    jump = (p.get("jump") or "").strip()
    if jump.lower() == "none":
        jump = ""
        p = {**p, "jump": ""}
    relay = is_share_relay(host, port)
    relay_tok = _relay_token() if relay else ""
    allow_ask = bool(p.get("allow_ask"))
    from majing.core import devdisco
    rev_dev = devdisco.rev_device(host)                   # 同账号设备的“反向直连”：请对方连回本机，拿到的 TCP 直接跑 SSH
    wan_limit = relay and devdisco.is_auto_host(p)        # 同账号设备走公网中转：限速 1 Mbps，别挤占中转带宽
    user = (p.get("user") or getpass.getuser()).partition("+")[0] if relay else (p.get("user") or getpass.getuser())
    attempts = []
    explicit_share_pw = bool(relay and allow_ask and (p.get("unattended_pw") or "").strip())
    if explicit_share_pw:
        attempts.append(("share_ask", None))
    combo_pw = (not relay) and use_password and bool(p.get("password"))
    if use_key and combo_pw:
        # 有密码的普通主机：私钥和密码放在同一条连接里依次试（paramiko 支持）。原来每种方式各开一条连接，
        # 私钥没配上的主机每次检测都多出一两次“认证失败就断开”，OpenSSH 9.8+ 的 PerSourcePenalties 会把来源 IP
        # 拉黑一阵（直接回 “Not allowed at this time” 再断开 → banner 错误）。经跳板时所有主机共用跳板的 IP，
        # 后台每 45 秒的检测很快就把它攒满（2026-12-15 msh2 连了一分钟才连上）
        keys = _key_candidates(p)
        if keys:
            attempts.append(("key+password", keys))
    elif use_key:
        for kp in _key_candidates(p):
            attempts.append(("key", kp))
    if relay and not explicit_share_pw:
        if allow_ask:
            attempts.append(("share_ask", None))
        elif use_password:
            attempts.append(("share_check", None))
    elif not relay and use_password and p.get("password") and not attempts:
        attempts.append(("password", None))
    if not attempts:
        raise AuthError("这个主机还没有密码，也没有可用的私钥。")
    last = None
    ask_elapsed = 0.0
    max_tries = 4 if not retry_slow else 3
    cancel_ev = p.get("_cancel_ev")
    cancel_socks = p.get("_cancel_socks")
    for via, kp in attempts:
        for tries in range(max_tries):
            if cancel_ev is not None and cancel_ev.is_set():
                raise ConnectionError("已取消连接")
            c = paramiko.SSHClient()
            kh = _known_hosts()
            if os.path.exists(kh):
                try:
                    c.load_host_keys(kh)
                except Exception:
                    pass
            c.set_missing_host_key_policy(_TOFU())
            chan = None
            t_try = time.time()
            try:
                cur_at = max(at, 75) if via == "share_ask" else at
                kw = dict(hostname=host, port=port, username=user, timeout=timeout, banner_timeout=bt, auth_timeout=cur_at,
                          allow_agent=False, look_for_keys=False)
                if jump:
                    chan = _jump_channel(p, host, port, timeout)       # 每次登录尝试要一条新通道（通道只能用一次）
                    kw["sock"] = chan
                elif rev_dev:
                    chan = devdisco.open_rev(rev_dev, timeout=min(float(timeout), 4.0))
                    kw["sock"] = chan
                elif wan_limit:
                    chan = devdisco.wan_socket(host, port, timeout)
                    kw["sock"] = chan
                elif cancel_ev is not None and via == "share_ask":
                    chan = socket.create_connection((host, port), timeout=timeout)
                    if cancel_socks is not None:
                        cancel_socks.append(chan)
                    if cancel_ev.is_set():
                        raise ConnectionError("已取消连接")
                    kw["sock"] = chan
                if via == "key":
                    kw["pkey"] = _load_key(kp)
                elif via == "key+password":
                    kw["password"] = p["password"]
                    try:
                        kw["pkey"] = _load_key(kp[0])
                    except ValueError:
                        pass                                       # 有密码短语的钥跳过，只用密码
                    if len(kp) > 1:
                        kw["key_filename"] = list(kp[1:])
                elif via == "share_ask":
                    upw = (p.get("unattended_pw") or "").strip()
                    kw["password"] = (RELAY_ASK_PW_PREFIX + relay_tok + "\x00" + upw) if upw else (RELAY_ASK_PREFIX + relay_tok)
                elif via == "share_check":
                    kw["password"] = RELAY_CHK_PREFIX + relay_tok
                else:
                    kw["password"] = p["password"]
                c.connect(**kw)
                try:
                    c.save_host_keys(kh)
                except Exception:
                    pass
                tr = c.get_transport()
                tr.set_keepalive(20)
                if relay:
                    _trust_openssh_known_host(host, port, tr.get_remote_server_key())
                if jump:
                    c.tb_jump = jump                                   # _tag / probe_all 据此不把“跳板的 IP”当成这台主机的对端 IP
                try:
                    # Windows 默认的 TCP 发送缓冲很小，上传（本机→服务器）只能到 ~28MB/s（CPU 不忙、在等对端）；
                    # 放大到 8MB 后内网可达 ~95MB/s（实测 622：28 → 94）。只影响发送，几乎不占内存
                    tr.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8 * 1024 * 1024)
                except Exception:                                    # noqa: BLE001
                    pass
                if via == "key+password":
                    via = "key" if getattr(getattr(tr, "auth_handler", None), "auth_method", "") == "publickey" else "password"
                return c, ("share" if via in ("share_ask", "share_check") else via)
            except Exception as e:
                relay_banner = ""
                if relay and isinstance(e, paramiko.AuthenticationException):
                    try:
                        tr = c.get_transport()
                        raw = tr.get_banner() if tr else None
                        if raw is None and tr is not None and getattr(tr, "auth_handler", None):
                            raw = getattr(tr.auth_handler, "banner", None)
                        if isinstance(raw, bytes):
                            relay_banner = raw.decode("utf-8", "replace").strip()
                        elif isinstance(raw, str):
                            relay_banner = raw.strip()
                    except Exception:                                # noqa: BLE001
                        relay_banner = ""
                c.close()
                if chan is not None:
                    try:
                        chan.close()
                    except Exception:                                # noqa: BLE001
                        pass
                if isinstance(e, JumpError):
                    raise
                if cancel_ev is not None and cancel_ev.is_set():
                    raise ConnectionError("已取消连接")
                if relay_banner and ("限流" in relay_banner or "秒后再试" in relay_banner):
                    raise AuthError(relay_banner)
                last = e
                if via == "share_ask":
                    ask_elapsed = time.time() - t_try
                msg = str(e).lower()
                transient = (isinstance(e, paramiko.SSHException) and ("banner" in msg or "negotiation" in msg)) or _winerr(e) in (10013, 10048, 10053, 10054)
                # 握手被掐断这类偶发错误要留在“日志”档（排查“等一会儿/重启就好了”的问题靠它）：第几次尝试、经没经跳板、具体异常
                log.log(logging.INFO if transient else logging.DEBUG, "  %s:%s %s登录%s失败（第%d次%s）：%s: %s", host, port, via,
                        ("(%s)" % (",".join(os.path.basename(x) for x in kp) if isinstance(kp, list) else os.path.basename(kp))) if kp else "", tries + 1, "，经跳板 " + jump if jump else "", type(e).__name__, e)
                if tries < max_tries - 1 and transient and (retry_slow or time.time() - t_try < min(1.0, bt * 0.5)):
                    # 中转（frp 等）或 sshd MaxStartups 偶尔在握手时掐掉连接；Windows 的 10013/10048 多半是防火墙/代理软件（TUN、aTrust…）或临时端口一时被占，隔一会儿再来
                    time.sleep((0.35 if not retry_slow else 0.8) * (tries + 1))
                    continue
                break
        e = last
        if isinstance(e, paramiko.AuthenticationException) or (isinstance(e, ValueError) and via == "key"):
            continue            # 换下一种方式
        raise ConnectionError(_explain(e, host, port))
    if relay and isinstance(last, paramiko.AuthenticationException):
        try:
            from majing import APP_VERSION
            st = account.status(APP_VERSION)
            if not st.get("bound") and not st.get("offline"):
                raise NeedLoginError("码境账号登录已失效，请重新登录后再连接共享设备。")
        except NeedLoginError:
            raise
        except Exception:                                    # noqa: BLE001
            pass
        if allow_ask:
            if (p.get("unattended_pw") or "").strip():
                raise AuthError("密码不正确、对方未开启共享，或用户 ID / 用户名不对。")
            if ask_elapsed >= 55 or "timeout" in str(last).lower():
                raise AuthError("等待对方点击「允许」超时（60 秒），请提醒对方确认后重试。")
            raise AuthError("连接未通过：对方拒绝了连接、未开启共享，或用户 ID / 用户名不对。")
        raise AuthError("对方未开启共享或需要重新授权（请在「共享设备」或终端运行 coderland -ssh 重新连接）。")
    raise AuthError(_explain(last, host, port))


def _params(alias):
    h = next((x for x in list_hosts() if x["alias"] == alias), None)
    if not h:
        raise ConnectionError("没有这个主机。")
    return {**h, "password": _load_pw().get(alias, "")}


def _run(c, cmd, timeout=20):
    _, o, e = c.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    return o.channel.recv_exit_status(), out, err


_OS_CACHE = {}  # id(transport) -> os_name


def detect_os(c):
    tr = None
    try:
        tr = c.get_transport()
    except Exception:
        tr = None
    if tr is not None:
        tid = id(tr)
        cached = _OS_CACHE.get(tid)
        if cached:
            return cached
        rver = str(getattr(tr, "remote_version", "") or "").lower()
        if "openssh_for_windows" in rver:
            if len(_OS_CACHE) > 64:
                _OS_CACHE.clear()
            _OS_CACHE[tid] = "Windows"
            return "Windows"
    res = "Windows"
    try:
        code, out, _ = _run(c, "uname -s", 8)
        if code == 0 and out.strip():
            res = out.strip()
    except Exception:
        pass
    if tr is not None:
        if len(_OS_CACHE) > 64:
            _OS_CACHE.clear()
        _OS_CACHE[id(tr)] = res
    return res


_SYS_LINUX = r"""
. /etc/os-release 2>/dev/null
echo "NAME=${PRETTY_NAME:-$(uname -s)}"
echo "ARCH=$(uname -m)"
echo "CPU=$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//')"
# ---- 容器的额度：cgroup 的 CPU 配额、内存上限（cgroup v2 或 v1）；没设上限就是整机
if [ -r /sys/fs/cgroup/cpu.max ]; then
  V2=1; read q p < /sys/fs/cgroup/cpu.max
  MEMMAX=/sys/fs/cgroup/memory.max; MEMUSE=/sys/fs/cgroup/memory.current; MEMSTAT=/sys/fs/cgroup/memory.stat; INACT=inactive_file
else
  V2=0; q=$(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us 2>/dev/null); p=$(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us 2>/dev/null)
  ACCT=/sys/fs/cgroup/cpuacct/cpuacct.usage; [ -r "$ACCT" ] || ACCT=/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage
  MEMMAX=/sys/fs/cgroup/memory/memory.limit_in_bytes; MEMUSE=/sys/fs/cgroup/memory/memory.usage_in_bytes; MEMSTAT=/sys/fs/cgroup/memory/memory.stat; INACT=total_inactive_file
fi
acct() { if [ "$V2" = 1 ]; then awk '/^usage_usec/{print $2*1000}' /sys/fs/cgroup/cpu.stat; else cat "$ACCT"; fi; }
NCPU=$(nproc 2>/dev/null)
if [ -n "$q" ] && [ "$q" != max ] && [ "$q" -gt 0 ] 2>/dev/null; then QCPU=$(awk -v q="$q" -v p="$p" 'BEGIN{printf "%.2f", q/p}'); else QCPU=$NCPU; fi
echo "CORES=$(awk -v c="$QCPU" 'BEGIN{printf "%d", c+0.5}')"
a1=$(acct); t1=$(date +%s%N); sleep 0.5; a2=$(acct); t2=$(date +%s%N)
echo "CPUUSE=$(awk -v a="$a1" -v b="$a2" -v t1="$t1" -v t2="$t2" -v c="$QCPU" 'BEGIN{d=t2-t1; if(d>0 && c>0){v=(b-a)/d/c*100; if(v<0)v=0; if(v>100)v=100; printf "%.1f", v}}')"
TOT=$(awk '/^MemTotal:/{print $2*1024}' /proc/meminfo)
LIM=$(cat $MEMMAX 2>/dev/null)
case "$LIM" in ''|max|*[!0-9]*) LIM=$TOT;; esac
[ "$LIM" -gt "$TOT" ] 2>/dev/null && LIM=$TOT
USE=$(cat $MEMUSE 2>/dev/null); INA=$(awk -v k=$INACT '$1==k{print $2}' $MEMSTAT 2>/dev/null)
echo "MEM=$LIM $(awk -v u="${USE:-0}" -v i="${INA:-0}" 'BEGIN{x=u-i; if(x<0)x=0; printf "%.0f", x}')"
CONT=0; { [ "$(stat -f -c %T / 2>/dev/null)" = overlayfs ] || [ -e /.dockerenv ] || [ -e /run/.containerenv ]; } && CONT=1
echo "CONT=$CONT"
# 只有容器才要自己量根目录用了多少（df 报的是宿主机整块盘）；真机直接用 df，遍历整个根目录要二十多秒
[ "$CONT" = 1 ] && echo "DU=$(timeout 25 du -sxB1 --exclude=/proc --exclude=/sys --exclude=/dev / 2>/dev/null | tail -1 | awk '{print $1}')"
echo "GPUS=$(nvidia-smi -L 2>/dev/null | grep -c '^GPU')"
echo "RO=$(awk '$4 ~ /^ro(,|$)/ {print $2}' /proc/mounts 2>/dev/null | paste -sd, -)"
echo "VOLS=$(df -PB1 -T 2>/dev/null | awk 'NR>1 && $2 ~ /^(ext[234]|xfs|btrfs|zfs|ceph|nfs|nfs4|cifs|smbfs|fuse)/ && $7 !~ /^\/(etc|usr|proc|sys|dev|run|boot|snap)(\/|$)/ {print $1, $7, $3, $4, $2}' | while read src mnt tot used typ; do printf '%s|%s|%s|%s|%s;' "$mnt" "$tot" "$used" "$typ" "$src"; done)"
DESK=0
if [ -S /tmp/.X11-unix/X0 ] || [ -S /tmp/.X11-unix/X1 ] || ls /run/user/*/wayland-* >/dev/null 2>&1 || pgrep -x 'Xorg|Xwayland|gnome-shell|plasmashell|xfce4-session|cinnamon|mate-session|lxqt-session|lxsession|sway|hyprland|gdm3|gdm|sddm|lightdm' >/dev/null 2>&1; then DESK=1; fi
echo "DESK=$DESK"
"""

_SYS_WIN = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$o = Get-CimInstance Win32_OperatingSystem
$c = Get-CimInstance Win32_Processor | Select-Object -First 1
$d = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'"
$dm = (Get-Partition -DriveLetter C -ErrorAction SilentlyContinue | Get-Disk -ErrorAction SilentlyContinue).FriendlyName
[pscustomobject]@{ os = $o.Caption; cpu = $c.Name; cores = $c.NumberOfLogicalProcessors; cpuUse = $c.LoadPercentage;
  memTotal = [int64]$o.TotalVisibleMemorySize * 1024; memFree = [int64]$o.FreePhysicalMemory * 1024;
  diskTotal = [int64]$d.Size; diskFree = [int64]$d.FreeSpace; disk = $dm;
  sysDrive = $env:SystemDrive;
  drives = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { [pscustomobject]@{ id = $_.DeviceID; size = [int64]$_.Size; free = [int64]$_.FreeSpace } }) } | ConvertTo-Json -Compress -Depth 4
"""

_SYS_DARWIN = r"""
echo "NAME=macOS $(sw_vers -productVersion 2>/dev/null)"
echo "ARCH=$(uname -m)"
echo "CPU=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo Apple Silicon)"
echo "CORES=$(sysctl -n hw.logicalcpu 2>/dev/null || echo 0)"
echo "CPUUSE=$(top -l 1 -n 0 2>/dev/null | awk '/CPU usage:/ {gsub(/%/,""); printf "%.1f", $3+$5}')"
TOT=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
USED=$(vm_stat 2>/dev/null | awk '
  /page size of/ { match($0, /[0-9]+/); ps = substr($0, RSTART, RLENGTH) }
  /Pages active:/ { gsub(/\./,"",$3); a=$3 }
  /Pages wired down:/ { gsub(/\./,"",$4); w=$4 }
  /Pages occupied by compressor:/ { gsub(/\./,"",$5); c=$5 }
  END { if(!ps) ps=16384; printf "%.0f", (a+w+c)*ps }')
echo "MEM=${TOT:-0} ${USED:-0}"
echo "VOLS=$(df -kP / 2>/dev/null | awk 'NR==2 {u=$2-$4; if(u<0) u=$3; printf "/|%.0f|%.0f|apfs|%s;", $2*1024, u*1024, $1}')"
"""


def _num_or(s, default=0):
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return default


CONTAINER_DISK_BYTES = 200 * 1024 ** 3      # 容器没有显卡时的实例盘规格
CONTAINER_GPU_DISK_BYTES = 100 * 1024 ** 3  # 容器每张显卡配的实例盘（读不到真实额度时按这个算）


def _fnum(s, default=0.0):
    try:
        return round(float(s), 1)
    except (TypeError, ValueError):
        return default


def sysinfo(alias):
    """主机的系统信息：系统名、CPU 型号/核数/占用、内存和系统盘的总量/已用、硬盘型号。Linux/macOS 用 shell，Windows 用 PowerShell。"""
    try:
        c = exec_client(alias)
        os_name = detect_os(c)
        if os_name == "Windows":
            import base64
            enc = base64.b64encode(_SYS_WIN.encode("utf-16-le")).decode()
            code, out, err = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, 25)
            import json
            j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
            if not j:
                return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
            mt, mf = int(j.get("memTotal") or 0), int(j.get("memFree") or 0)
            dt, df_ = int(j.get("diskTotal") or 0), int(j.get("diskFree") or 0)
            sysd = (j.get("sysDrive") or "C:").upper()
            drives = j.get("drives") or []
            if isinstance(drives, dict):
                drives = [drives]
            disks = [{"kind": "system" if str(d.get("id", "")).upper() == sysd else "mount", "mount": d.get("id", ""), "total": int(d.get("size") or 0),
                      "used": max(0, int(d.get("size") or 0) - int(d.get("free") or 0))} for d in drives if int(d.get("size") or 0) > 0]
            if not disks:
                disks = [{"kind": "system", "mount": sysd, "total": dt, "used": max(0, dt - df_)}]
            disks.sort(key=lambda x: (x["kind"] != "system", x["mount"]))
            return {"ok": True, "family": "windows", "name": j.get("os") or "Windows", "container": False, "gpus": 0, "hasDesktop": True,
                    "cpu": {"model": j.get("cpu") or "", "cores": int(j.get("cores") or 0), "usage": int(j.get("cpuUse") or 0)},
                    "mem": {"total": mt, "used": max(0, mt - mf)},
                    "disks": disks}
        if os_name == "Darwin":
            code, out, err = _run(c, "sh -c " + shlex.quote(_SYS_DARWIN), 20)
            kv = {}
            for ln in out.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    kv[k.strip()] = v.strip()
            if not kv:
                return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
            mem_t, mem_u = (kv.get("MEM") or "0 0").split()[:2] if kv.get("MEM") else ("0", "0")
            disks = []
            for item in (kv.get("VOLS") or "").split(";"):
                p = item.split("|")
                if len(p) >= 3 and p[0] and _num_or(p[1]) > 0:
                    tot, used = _num_or(p[1]), _num_or(p[2])
                    disks.append({"kind": "system" if p[0] == "/" else "mount", "mount": p[0], "total": tot, "used": min(used, tot)})
            return {"ok": True, "family": "macos", "name": kv.get("NAME") or "macOS", "arch": kv.get("ARCH", ""), "container": False, "gpus": 0, "hasDesktop": True,
                    "cpu": {"model": kv.get("CPU", ""), "cores": _num_or(kv.get("CORES")), "usage": _fnum(kv.get("CPUUSE"))},
                    "mem": {"total": _num_or(mem_t), "used": min(_num_or(mem_u), _num_or(mem_t))},
                    "disks": disks, "cloudPath": ""}
        code, out, err = _run(c, "sh -c " + shlex.quote(_SYS_LINUX), 25)
        kv = {}
        for ln in out.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                kv[k.strip()] = v.strip()
        if not kv:
            return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
        mem_t, mem_u = (kv.get("MEM") or "0 0").split()[:2] if kv.get("MEM") else ("0", "0")
        in_container = kv.get("CONT") == "1"
        gpus = _num_or(kv.get("GPUS"))
        ro = set(filter(None, (kv.get("RO") or "").split(",")))
        disks, seen = [], set()
        for item in (kv.get("VOLS") or "").split(";"):
            p = item.split("|")
            if len(p) < 5 or not p[0] or p[0] in ro:                # 只读的（比如 /public 公共盘）不算
                continue
            mnt, tot, used, typ, src = p[0], _num_or(p[1]), _num_or(p[2]), p[3], p[4]
            if tot <= 0 or (src, tot) in seen:                      # 同一个设备被挂了多次（bind mount）只算一次
                continue
            seen.add((src, tot))
            if typ.startswith("ceph") or mnt.rstrip("/") == "/cloud":
                kind = "cloud"
            elif mnt == "/":
                kind = "system"
            else:
                kind = "mount"
            disks.append({"kind": kind, "mount": mnt, "total": tot, "used": min(used, tot)})
        if in_container:
            # 容器的系统盘：平台给的额度在容器里读不到（df 报的是宿主机整块盘），按每张显卡 100 GB 算，没有显卡就按 200 GB
            nominal = CONTAINER_GPU_DISK_BYTES * gpus if gpus > 0 else CONTAINER_DISK_BYTES
            disks = [d for d in disks if d["kind"] != "system"]
            disks.insert(0, {"kind": "system", "mount": "/", "total": nominal, "used": min(_num_or(kv.get("DU")), nominal), "nominal": True})
        elif not any(d["kind"] == "system" for d in disks):
            r = _num_or(kv.get("DU"))
            disks.insert(0, {"kind": "system", "mount": "/", "total": max(r, 0), "used": max(r, 0)})
        order = {"system": 0, "mount": 1, "cloud": 2}
        disks.sort(key=lambda d: (order[d["kind"]], d["mount"]))
        cloud = next((d["mount"] for d in disks if d["kind"] == "cloud"), "")
        return {"ok": True, "family": "linux", "name": kv.get("NAME") or "Linux", "arch": kv.get("ARCH", ""), "container": in_container, "gpus": gpus, "hasDesktop": kv.get("DESK") == "1",
                "cpu": {"model": kv.get("CPU", ""), "cores": _num_or(kv.get("CORES")), "usage": _fnum(kv.get("CPUUSE"))},
                "mem": {"total": _num_or(mem_t), "used": _num_or(mem_u)},
                "disks": disks, "cloudPath": cloud}
    except Exception as e:                                # noqa: BLE001
        drop_exec(alias)
        return {"ok": False, "error": str(e)[:200]}


def probe_all(p, timeout=6):
    """IP 池里的每个地址同时测一遍（互不等待）。返回 (总体结果, 每个地址的结果列表)。
    总体 ok = 任意一个地址连得上；via/addr/internal 内网优先，同类取地址池里排最前的那个连得上的。"""
    addrs = _norm_addrs(p["addrs"]) if p.get("addrs") else _norm_addrs([{"host": p.get("host"), "port": p.get("port")}])
    if not addrs:
        return {"ok": False, "error": "请先填主机的 IP 或域名。"}, []
    rows = [None] * len(addrs)
    clients = [None] * len(addrs)
    jump = (p.get("jump") or "").strip().lower() not in ("", "none")

    def one(i, a):
        t0 = time.time()
        try:
            if len(addrs) > 1 and not jump and is_internal(a["host"]) is True:
                c, via = _connect_one(_at(p, a), min(timeout, 2.0),
                                      retry_slow=False, banner_timeout=min(timeout, 2.0), auth_timeout=timeout)
            else:
                c, via = _connect_one(_at(p, a), timeout)
        except AuthError as e:
            rows[i] = {**a, "ok": False, "reachable": True, "error": str(e), "need_login": isinstance(e, NeedLoginError)}
            return
        except ConnectionError as e:
            rows[i] = {**a, "ok": False, "reachable": False, "error": str(e)}
            return
        except Exception as e:
            rows[i] = {**a, "ok": False, "reachable": False, "error": str(e)}
            return
        if getattr(c, "tb_jump", None):
            internal = False
        else:
            try:
                ip = c.get_transport().getpeername()[0]
                internal = is_internal(ip) is True
            except Exception:
                internal = bool(is_internal(a["host"]))
        c.tb_internal, c.tb_addr = internal, a
        clients[i] = c
        rows[i] = {**a, "ok": True, "via": via, "ms": int((time.time() - t0) * 1000), "internal": internal}

    ths = [threading.Thread(target=one, args=(i, a), daemon=True) for i, a in enumerate(addrs)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    order = sorted(range(len(addrs)), key=lambda i: is_internal(addrs[i]["host"]) is not True)      # 和 connect 一样内网优先
    # 实际对端是内网的优先（同账号设备的反向直连地址字面上不是 IP，但连上的对端是内网）
    order = sorted(order, key=lambda i: not (rows[i] and rows[i].get("ok") and rows[i].get("internal")))
    first = next((i for i in order if rows[i] and rows[i]["ok"]), None)
    if first is None:
        errs = [r["error"] for r in rows if r]
        # 认证失败比连不上更有信息量：地址通了，只是密码/密钥不对
        auth = next((r["error"] for r in rows if r and r.get("reachable")), None)
        msg = auth or (errs[0] if len(errs) == 1 else "所有地址都连不上（共 %d 个）。" % len(errs))
        need_login = any(r and r.get("need_login") for r in rows)
        return {"ok": False, "error": msg, **({"need_login": True} if need_login else {})}, rows
    res = {"ok": True, "via": rows[first]["via"], "ms": rows[first]["ms"], "internal": rows[first]["internal"], "addr": addrs[first], "_client": clients[first]}
    for i, c in enumerate(clients):
        if c is not None and i != first:
            try:
                c.close()
            except Exception:
                pass
    return res, rows


def test(p):
    """测试一组参数（还没保存的也行）。每个地址同时测。返回 {ok, via, os, error, addr, internal, rows}。"""
    try:
        res, rows = probe_all(p, timeout=8)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    c = res.pop("_client", None)
    res["rows"] = [{k: v for k, v in r.items()} for r in rows if r]
    if c is not None:
        try:
            res["os"] = detect_os(c)
        finally:
            c.close()
    return res


# ------------------------------------------------------------------ 连通性状态（存成文件，下次打开直接显示上次的结果）
def _status_path():
    return os.path.join(_data_dir(), "hosts_status.json")


def load_status():
    try:
        with open(_status_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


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


def check(alias):
    """快速测一台已保存主机的连通性（IP 池里的地址同时测）：{ok, via, ms, error, internal, addr, rows}。via=key 说明用密钥就能登录。"""
    try:
        p = _params(alias)
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    res, rows = probe_all(p, timeout=6)
    c = res.pop("_client", None)
    if c is not None:
        c.close()
    res["rows"] = [r for r in rows if r]
    _put_status(alias, {k: v for k, v in res.items() if k != "rows"})
    return res


# ------------------------------------------------------------------ 通用密钥
def key_status():
    kp = key_path()
    if not (os.path.isfile(kp) and os.path.isfile(kp + ".pub")):
        return {"exists": False, "path": kp}
    try:
        pk = paramiko.PKey.from_path(kp)
        fp = "SHA256:" + __import__("base64").b64encode(__import__("hashlib").sha256(pk.asbytes()).digest()).decode().rstrip("=")
    except Exception:
        fp = ""
    return {"exists": True, "path": kp, "fingerprint": fp}


def _my_sid():
    """当前用户的 SID。用 SID 授权最稳：用户名和电脑名相同（比如都叫 zuicat）时，按名字授权会授给电脑账户。"""
    r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, creationflags=0x08000000, timeout=15)
    m = re.search(r'S-1-[0-9-]+', r.stdout)
    return m.group(0) if m else None


def _lock_down(path):
    """私钥只让当前用户读写（OpenSSH 要求；Windows 上去掉继承、只授权给自己，POSIX 上 chmod 600）。"""
    try:
        if sys.platform == "win32":
            sid = _my_sid()
            if not sid:
                return
            flags = 0x08000000
            subprocess.run(["icacls", path, "/grant:r", "*%s:F" % sid], capture_output=True, creationflags=flags, timeout=15)
            subprocess.run(["icacls", path, "/inheritance:r"], capture_output=True, creationflags=flags, timeout=15)
            try:
                with open(path, "rb") as f:
                    f.read(1)
            except OSError:                        # 收紧后自己都读不了：恢复默认权限，宁可宽一点也别把密钥锁死
                subprocess.run(["icacls", path, "/reset"], capture_output=True, creationflags=flags, timeout=15)
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def ensure_key():
    """没有通用密钥就生成一对（私钥 + .pub 两个文件）；已有就原样返回。"""
    st = key_status()
    if st["exists"]:
        return st
    try:                                                     # 登录了码境账号：先拿账号里已有的通用密钥，别自己另生成一把
        from majing.core import hostsync
        if hostsync.pull_account_key():
            st = key_status()
            if st["exists"]:
                return st
    except Exception as e:                                   # noqa: BLE001
        log.info("取账号里的通用密钥失败，本机生成：%s", e)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    k = ed25519.Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    comment = re.sub(r"[^A-Za-z0-9._-]", "", "claude-toolbox@" + socket.gethostname())
    kp = key_path()
    with open(kp, "wb") as f:
        f.write(priv)
    _lock_down(kp)
    with open(kp + ".pub", "w", encoding="ascii", newline="\n") as f:
        f.write("%s %s\n" % (pub, comment))
    try:
        from majing.core import hostsync
        hostsync.mark_key_updated(generated=True)
    except Exception:
        log.warning("记录通用 SSH 密钥更新时间失败", exc_info=True)
    return key_status()


def _pub_line():
    with open(key_path() + ".pub", encoding="ascii") as f:
        return f.read().strip()


_SH = ("umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys; "
       "if [ -s ~/.ssh/authorized_keys ] && [ -n \"$(tail -c1 ~/.ssh/authorized_keys)\" ]; then echo >> ~/.ssh/authorized_keys; fi; "
       "grep -qxF '{k}' ~/.ssh/authorized_keys || echo '{k}' >> ~/.ssh/authorized_keys")
# sshd 的 AuthorizedKeysFile 不是默认位置时（Featurize 等云平台指到 ~/work/.ssh/authorized_keys，重装系统盘也留得住），公钥写在 ~/.ssh 里 sshd 根本不读。
# 读 sshd 配置里第一条 AuthorizedKeysFile（sshd 也是第一条生效），把公钥补写到家目录下的那几个文件里；只写家目录下的，别的路径不碰。
_SH_AKF = (r"""umask 077; H=$(cd ~ && pwd); U=$(id -un); """
           r"""L=$( (cat /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config 2>/dev/null; /usr/sbin/sshd -T 2>/dev/null | sed 's/^authorizedkeysfile /AuthorizedKeysFile /') """
           r"""| grep -iE '^[[:space:]]*AuthorizedKeysFile[[:space:]]' | head -n1 | sed -E 's/^[[:space:]]*[Aa]uthorized[Kk]eys[Ff]ile[[:space:]]+//' ); """
           r"""for f in $L; do f=$(printf '%s' "$f" | sed "s|%h|$H|g; s|%u|$U|g; s|%%|%|g"); case "$f" in /*) ;; *) f="$H/$f";; esac; """
           r"""case "$f" in "$H"/*) ;; *) continue;; esac; [ "$f" = "$H/.ssh/authorized_keys" ] && continue; """
           r"""d=$(dirname "$f"); [ -d "$d" ] || { mkdir -p "$d" && chmod 700 "$d"; }; touch "$f"; chmod 600 "$f"; """
           r"""if [ -s "$f" ] && [ -n "$(tail -c1 "$f")" ]; then echo >> "$f"; fi; """
           r"""grep -qxF '{k}' "$f" || echo '{k}' >> "$f"; echo "AKF:$f"; done""")
_PS = ("$k='{k}'; $d=Join-Path $env:USERPROFILE '.ssh'; New-Item -ItemType Directory -Force $d | Out-Null; "
       "$f=Join-Path $d 'authorized_keys'; if(-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch -Pattern $k -Quiet)) {{ Add-Content -Path $f -Value $k -Encoding ascii }}")
_PS_ADMIN = ("$k='{k}'; $f='C:\\ProgramData\\ssh\\administrators_authorized_keys'; "
             "if(-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch -Pattern $k -Quiet)) {{ Add-Content -Path $f -Value $k -Encoding ascii }}; "
             "icacls $f /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null")


def _ps_cmd(script):
    """把 PowerShell 脚本做成 -EncodedCommand：不管对方默认 shell 是 cmd 还是 PowerShell，都不会被引号/变量展开搞坏
    （以前直接拼 -Command "..."，对方默认 shell 是 PowerShell 时 $k 等变量先被外层展开，脚本变成乱码并卡住等输入）。"""
    import base64
    return "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + base64.b64encode(("$ErrorActionPreference='Stop'; " + script).encode("utf-16-le")).decode("ascii")


def _install_pub(c, pub, os_name):
    if os_name != "Windows":
        code, _, err = _run(c, _SH.format(k=pub))
        if code != 0:
            raise ConnectionError("写入对方 authorized_keys 失败：%s" % (err.strip() or code))
        return
    code, out, err = _run(c, _ps_cmd(_PS.format(k=pub)), 40)
    log.info("  Windows 写 authorized_keys：code=%s out=%r err=%r", code, out.strip()[:200], err.strip()[:300])
    if code != 0:
        raise ConnectionError("写入对方 authorized_keys 失败：%s" % (err.strip() or code))


def _verify_key(p):
    q = {**p, "password": ""}
    q["identity"] = key_path()
    try:
        c, via = connect(q, timeout=8, use_password=False)
        c.close()
        return via == "key"
    except ConnectionError as e:
        log.info("  验证通用密钥登录：不行（%s）", e)
        return False


def setup_key_for(alias, on_step=None):
    """给一个主机配上通用密钥：写公钥、验证能用密钥登录、把 ssh config 里的 IdentityFile 指向它。返回 {ok, error, note}。"""
    log.info("配置通用密钥 [%s] 开始", alias)
    p = _params(alias)
    st = ensure_key()
    log.info("  通用密钥：%s 指纹 %s；该主机地址池 %s，当前 identity=%r", st.get("path"), st.get("fingerprint"), [(x["host"], x["port"]) for x in p.get("addrs", [])], p.get("identity"))
    if on_step:
        on_step("key_login")
    try:
        c, via = connect(p, timeout=10)
    except ConnectionError as e:
        log.warning("  第1步 用现有凭据登录失败：%s", e)
        return {"ok": False, "error": "先要能登录这台主机才能配密钥：%s" % e}
    log.info("  第1步 已用 %s 登录（走 %s:%s）", via, c.tb_addr["host"], c.tb_addr["port"])
    p = {**p, "addrs": [c.tb_addr]}            # 后面的验证只走刚才连上的这个地址，不再重复等内网超时
    relay_conn = is_share_relay(c.tb_addr["host"], c.tb_addr["port"])
    try:
        os_name = detect_os(c)
        log.info("  第2步 对方系统：%s", os_name)
        if relay_conn:
            b = bind_relay_key(key_path())
            log.info("  第2b步 公钥已绑定到码境账号 %s", b.get("username") or "")
        pub = _pub_line()
        key_added = False
        if via == "key" and _verify_key(p):
            log.info("  通用密钥本来就能登录，跳过写入")
        else:
            if on_step:
                on_step("key_write")
            _install_pub(c, pub, os_name)
            key_added = True
            log.info("  第3步 公钥已写入 authorized_keys")
            if on_step:
                on_step("key_verify")
            ok = _verify_key(p)
            if not ok and os_name == "Windows" and not relay_conn:
                code, out, err = _run(c, _ps_cmd(_PS_ADMIN.format(k=pub)), 40)
                log.info("  第3b步 Windows 管理员组：写 administrators_authorized_keys code=%s out=%r err=%r", code, out.strip()[:200], err.strip()[:300])
                ok = _verify_key(p)
            if not ok and os_name != "Windows" and not relay_conn:
                code, out, err = _run(c, _SH_AKF.replace("{k}", pub), 20)
                paths = [x[4:] for x in out.splitlines() if x.startswith("AKF:")]
                log.info("  第3c步 sshd 指定的 AuthorizedKeysFile：补写 %s code=%s err=%r", paths, code, err.strip()[:200])
                if paths:
                    ok = _verify_key(p)
            if not ok:
                log.warning("  第4步 写入后用通用密钥仍然登录不上")
                return {"ok": False, "error": "公钥已写入，但用密钥登录没成功。对方 sshd 可能不允许公钥登录，或目录权限不对。"}
            log.info("  第4步 用通用密钥登录验证通过")
    except NeedLoginError as e:
        log.warning("  配置密钥需先登录：%s", e)
        return {"ok": False, "need_login": True, "error": str(e)}
    except ConnectionError as e:
        log.warning("  配置过程出错：%s", e)
        return {"ok": False, "error": str(e)}
    except Exception as e:
        log.exception("  配置过程异常")
        return {"ok": False, "error": "配置出错：%s" % e}
    finally:
        c.close()
    ident = "~/.ssh/" + KEY_NAME
    if p.get("identity") != ident:
        set_identity(alias, ident)
        log.info("  第5步 ssh config 里的 IdentityFile 改为 %s", ident)
    if relay_conn:
        clear_password(alias)
        log.info("  第5b步 已清除共享一次性密码（改用密钥登录）")
    log.info("配置通用密钥 [%s] 完成", alias)
    return {"ok": True, "key_added": key_added}


def _query_share_mode(c):
    """查询被控端本次共享会话的鉴权模式（temp = 临时密码/弹窗允许；permanent = 长期密码/同账号）。旧版被控端返回空串。"""
    try:
        code, out, _ = _run(c, "__MAJING_SHARE_MODE__", timeout=5)
        raw = (out or "").strip()
        if code == 0 and raw.startswith("{"):
            d = json.loads(raw)
            m = str(d.get("auth_mode") or "").strip()
            if m in ("temp", "permanent"):
                return m
    except Exception:                                        # noqa: BLE001
        pass
    return ""


def _remove_pub_fallback(c, pub, os_name):
    """兼容旧版被控端（不支持 __MAJING_SHARE_DISCONNECT__）：从对方 authorized_keys 移除本次写入的临时公钥。"""
    if not pub:
        return
    try:
        if os_name != "Windows":
            cmd = (
                "f=~/.ssh/authorized_keys; [ -f \"$f\" ] && "
                "grep -vxF %s \"$f\" > \"$f.mjtmp\" 2>/dev/null; "
                "[ -f \"$f.mjtmp\" ] && mv -f \"$f.mjtmp\" \"$f\" && chmod 600 \"$f\""
            ) % shlex.quote(pub)
            _run(c, cmd, timeout=6)
        else:
            ps = (
                "$k='%s'; $f=Join-Path $env:USERPROFILE '.ssh\\authorized_keys'; "
                "if(Test-Path $f){ $ls=@(Get-Content $f | Where-Object { $_.Trim() -ne $k }); "
                "Set-Content -Path $f -Value $ls -Encoding ascii }"
            ) % pub.replace("'", "''")
            _run(c, _ps_cmd(ps), timeout=8)
    except Exception:                                        # noqa: BLE001
        pass


def disconnect_temp_share(alias, remote=True):
    """彻底断开临时共享会话：关桌面、通知被控端撤销授权并删远端临时公钥、关本机终端与 SSH/SFTP 连接、从左侧主机列表移除。"""
    alias = (alias or "").strip()
    if not alias:
        return {"ok": True}
    try:
        from majing.core import rdesk
        rdesk.close_embedded_client(alias)
    except Exception:                                        # noqa: BLE001
        pass
    meta = _load_temp_shares().get(alias) or {}
    pub_line = ""
    pub_blob = ""
    try:
        pub_line = _pub_line()
        parts = pub_line.split()
        if len(parts) >= 2:
            pub_blob = "%s %s" % (parts[0], parts[1])
    except Exception:                                        # noqa: BLE001
        pass
    if remote:
        c = None
        owned = False
        try:
            with _LOCK:
                ent = _POOL.get(alias)
                c = ent[0] if (ent and ent[0].get_transport() and ent[0].get_transport().is_active()) else None
                if c is None:
                    ex = _EXEC.get(alias)
                    c = ex if (ex and ex.get_transport() and ex.get_transport().is_active()) else None
            if c is None:
                try:
                    c, _ = connect(_params(alias), timeout=4)
                    owned = True
                except Exception:                            # noqa: BLE001
                    c = None
            if c is not None:
                arg = json.dumps({"pub": pub_blob}, separators=(",", ":"))
                code, out, _ = _run(c, "__MAJING_SHARE_DISCONNECT__ " + arg, timeout=4)
                handled = False
                if code == 0 and (out or "").strip().startswith("{"):
                    try:
                        handled = bool(json.loads((out or "").strip()).get("ok"))
                    except Exception:                        # noqa: BLE001
                        handled = False
                if not handled and meta.get("key_added") and pub_line:
                    _remove_pub_fallback(c, pub_line, detect_os(c))
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            if owned and c is not None:
                _close_quiet(c)
    try:
        term_close_alias(alias)
    except Exception:                                        # noqa: BLE001
        pass
    _WIN_AGENT_CACHE.pop(alias, None)
    delete_host(alias)
    return {"ok": True, "disconnected": True}


def cleanup_temp_shares(remote=False):
    """启动或退出时清理残留的临时共享主机条目，确保临时会话不会残留在左侧主机列表。"""
    aliases = list(_load_temp_shares().keys())
    for al in aliases:
        try:
            disconnect_temp_share(al, remote=remote)
        except Exception:                                    # noqa: BLE001
            unmark_temp_share(al)


_SHARE_WAIT_LOCK = threading.Lock()
_SHARE_WAITS = []  # [{"code": low, "ev": Event, "socks": []}]
_SHARE_FINISH_LOCK = threading.Lock()


def cancel_share_connect(code="", except_ev=None):
    """取消等待对方授权的共享连接请求，立即关闭挂起的 TCP 套接字让被控端同步关闭授权弹窗。"""
    low = (code or "").strip().lower()
    socks_to_close = []
    with _SHARE_WAIT_LOCK:
        kept = []
        for w in _SHARE_WAITS:
            if w["ev"] is except_ev:
                kept.append(w)
                continue
            if low and w["code"] != low:
                kept.append(w)
                continue
            w["ev"].set()
            socks_to_close.extend(w["socks"])
        _SHARE_WAITS[:] = kept
    for s in socks_to_close:
        try:
            s.close()
        except Exception:                                    # noqa: BLE001
            pass
    return True


def connect_share(code, alias="", password="", on_step=None):
    """主控连接一台共享设备（coderland -ssh <用户ID或用户名> 与工具箱界面共用）：
    校验码境登录 → 连接并等待对方点击「允许」授权（已授权或带密码直接通过）→ 识别临时/长期模式 → 保存主机备注 → 绑定公钥并自动配置免密密钥。"""
    from majing import APP_VERSION
    from majing.core import sharetunnel

    code = (code or "").strip()
    if not code or not sharetunnel.NAME_RE.match(code):
        return {"ok": False, "error": "用户 ID 或用户名格式不对（只能含字母、数字、点、横线和下划线）。"}
    alias = (alias or "").strip() or code
    if not _ALIAS.match(alias):
        return {"ok": False, "error": "主机备注（别名）只能用字母、数字、点、横线和下划线（最长 64 位），方便直接 ssh <备注>。"}

    # 1) 强制校验主控码境账号登录
    if not account.token():
        return {"ok": False, "need_login": True, "error": "连接共享设备需要先登录码境账号。"}
    st = account.status(APP_VERSION)
    if not st.get("bound"):
        return {"ok": False, "need_login": True, "error": "码境账号登录已失效，请重新登录。"}
    if st.get("offline"):
        return {"ok": False, "error": "暂时连不上码境服务器，无法确认账号登录状态，请检查网络。"}

    host, port = sharetunnel.CFG["host"], int(sharetunnel.CFG["port"])
    existing = find_share_host(code)
    existing_permanent = bool(existing and not is_temp_share(existing["alias"]))
    for h in list_hosts():
        if h["alias"] == alias and not (is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == code.lower()):
            return {"ok": False, "error": "备注“%s”已被另一台主机占用，请换一个备注。" % alias}

    # 2) 连接（带密码时优先核验密码且与等待授权可并行；无密码时先试已有密钥再弹窗等待对方点击「允许」）
    cancel_ev = threading.Event()
    cancel_socks = []
    wait_rec = {"code": code.lower(), "ev": cancel_ev, "socks": cancel_socks}
    with _SHARE_WAIT_LOCK:
        _SHARE_WAITS.append(wait_rec)
    if on_step:
        on_step("approve")
    test_p = {
        "alias": alias, "host": host, "port": port, "user": code, "password": "",
        "unattended_pw": (password or "").strip(),
        "identity": (existing or {}).get("identity", ""), "allow_ask": True,
        "_cancel_ev": cancel_ev, "_cancel_socks": cancel_socks,
    }
    try:
        r, _rows = probe_all(test_p, timeout=8)
    except ValueError as e:
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)
        return {"ok": False, "error": str(e)}
    c_probe = r.pop("_client", None)
    if cancel_ev.is_set():
        if c_probe is not None:
            _close_quiet(c_probe)
        return {"ok": False, "cancelled": True, "error": "已取消连接"}
    if not r.get("ok"):
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)
        return {"ok": False, "need_login": bool(r.get("need_login")), "error": r.get("error") or "连接失败。"}

    # 授权通过：串行完成收尾，并立刻取消同一目标的其它并发等待（例如密码直连打断了弹窗等待）
    with _SHARE_FINISH_LOCK:
        if cancel_ev.is_set():
            if c_probe is not None:
                _close_quiet(c_probe)
            return {"ok": False, "cancelled": True, "error": "已取消连接"}
        cancel_share_connect(code, except_ev=cancel_ev)
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)

        share_mode = ""
        if c_probe is not None:
            try:
                share_mode = _query_share_mode(c_probe)
            finally:
                _close_quiet(c_probe)
        if share_mode not in ("temp", "permanent"):
            share_mode = "permanent" if existing_permanent else "temp"
        is_temp = (share_mode == "temp")

        # 3) 保存主机配置并应用备注（别名）
        if on_step:
            on_step("save")
        old_alias = existing["alias"] if existing else None
        try:
            saved = save_host({"alias": alias, "host": host, "port": port, "user": code, "password": "",
                               "identity": (existing or {}).get("identity", "")}, old_alias)
            clear_password(alias)
        except Exception as e:                                   # noqa: BLE001
            return {"ok": False, "error": "保存主机配置失败：%s" % e}

        # 4) 自动配置免密密钥（绑定公钥到主控码境账号 + 写入被控端 authorized_keys + 写 IdentityFile）
        if on_step:
            on_step("key")
        kr = setup_key_for(alias, on_step=on_step)
        # 连接过的设备保留在主机列表，不再标记为断开即删除的临时条目
        unmark_temp_share(alias)
        if old_alias and old_alias != alias:
            unmark_temp_share(old_alias)
        saved = next((x for x in list_hosts() if x["alias"] == alias), saved)
        saved["temp_share"] = False
        note = ("已连接并配好免密密钥，可直接 ssh %s" % alias) if kr.get("ok") else ("已连接，但密钥配置未完成：%s" % kr.get("error", ""))
        return {
            "ok": True, "host": saved, "alias": alias, "code": code,
            "share_mode": share_mode, "temp_share": False,
            "account": st.get("username") or st.get("name") or "",
            "key_ok": bool(kr.get("ok")), "key_error": kr.get("error", ""), "note": note,
        }


_LINUX_REV_PY = (
    "import socket,sys,threading\n"
    "ips=sys.argv[1].split(',');port=int(sys.argv[2]);tok=sys.argv[3].encode();dp=int(sys.argv[4])\n"
    "def tf(s):\n"
    " try: s.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)\n"
    " except: pass\n"
    "def sp(a,b):\n"
    " def cp(x,y):\n"
    "  try:\n"
    "   while True:\n"
    "    d=x.recv(65536)\n"
    "    if not d: break\n"
    "    y.sendall(d)\n"
    "  except: pass\n"
    "  finally:\n"
    "   try: y.shutdown(socket.SHUT_WR)\n"
    "   except: pass\n"
    " t1=threading.Thread(target=cp,args=(a,b),daemon=True);t2=threading.Thread(target=cp,args=(b,a),daemon=True)\n"
    " t1.start();t2.start()\n"
    " def wt():\n"
    "  t1.join();t2.join()\n"
    "  for s in (a,b):\n"
    "   try: s.close()\n"
    "   except: pass\n"
    " threading.Thread(target=wt,daemon=False).start()\n"
    "hit='';cur=None\n"
    "for ip in ips:\n"
    " try: s=socket.create_connection((ip,port),1.0);tf(s);s.sendall(tok);hit=ip;cur=s;break\n"
    " except: pass\n"
    "while cur:\n"
    " try:\n"
    "  cur.settimeout(95.0);g=cur.recv(1)\n"
    "  if g!=b'\\x01': cur.close();break\n"
    "  cur.settimeout(None);rs=cur;cur=None\n"
    "  ls=socket.create_connection(('127.0.0.1',dp),3.0);tf(ls);sp(rs,ls)\n"
    "  cur=socket.create_connection((hit,port),1.5);tf(cur);cur.sendall(tok)\n"
    " except:\n"
    "  try: cur.close()\n"
    "  except: pass\n"
    "  break\n"
)

_WIN_REV_CS_PS = r"""
$code = @'
using System;
using System.Collections.Generic;
using System.Net.Sockets;
using System.Text;
using System.Threading;
public static class MjRev {
  static TcpClient Conn(string host, int port, byte[] tok, int ms) {
    var tc = new TcpClient();
    var ar = tc.BeginConnect(host, port, null, null);
    if (!ar.AsyncWaitHandle.WaitOne(ms, false)) { tc.Close(); return null; }
    try { tc.EndConnect(ar); } catch { tc.Close(); return null; }
    tc.NoDelay = true; tc.SendBufferSize = 524288; tc.ReceiveBufferSize = 524288;
    tc.GetStream().Write(tok, 0, tok.Length);
    return tc;
  }
  static void Pipe(TcpClient a, TcpClient b, ManualResetEvent done) {
    var t1 = new Thread(() => {
      try { a.GetStream().CopyTo(b.GetStream(), 65536); } catch {}
      try { b.Client.Shutdown(SocketShutdown.Send); } catch {}
    }) { IsBackground = true };
    var t2 = new Thread(() => {
      try { b.GetStream().CopyTo(a.GetStream(), 65536); } catch {}
      try { a.Client.Shutdown(SocketShutdown.Send); } catch {}
    }) { IsBackground = true };
    t1.Start(); t2.Start();
    new Thread(() => {
      t1.Join(); t2.Join();
      try { a.Close(); } catch {}
      try { b.Close(); } catch {}
      done.Set();
    }) { IsBackground = false }.Start();
  }
  public static void Run(string[] ips, int port, string tokStr, int dp) {
    var tok = Encoding.ASCII.GetBytes(tokStr);
    string hit = null; TcpClient cur = null;
    foreach (var ip in ips) { cur = Conn(ip, port, tok, 1000); if (cur != null) { hit = ip; break; } }
    if (cur == null) return;
    var waits = new List<ManualResetEvent>();
    while (cur != null) {
      try {
        var rs = cur.GetStream(); rs.ReadTimeout = 95000;
        int b = rs.ReadByte();
        if (b != 1) { cur.Close(); break; }
        rs.ReadTimeout = Timeout.Infinite;
        var rt = cur; cur = null;
        var lt = new TcpClient(); lt.Connect("127.0.0.1", dp);
        lt.NoDelay = true; lt.SendBufferSize = 524288; lt.ReceiveBufferSize = 524288;
        var ev = new ManualResetEvent(false); waits.Add(ev);
        Pipe(rt, lt, ev);
        cur = Conn(hit, port, tok, 1500);
      } catch { try { if (cur != null) cur.Close(); } catch {} break; }
    }
    foreach (var ev in waits) { ev.WaitOne(); }
  }
}
'@
Add-Type -TypeDefinition $code
[MjRev]::Run(@(__IPS__), __PORT__, '__TOK__', __DPORT__)
"""


def _spawn_win_rev_fallback(c, lan_ips, rev_port, rev_tok, direct_port):
    """兼容尚未重启更新到 v2.0.136 的旧版 Windows 工具箱 / 独立版 RustDesk：经后台 SSH 通道直接运行反向内网直连器。"""
    ips_ps = ",".join("'%s'" % ip.replace("'", "") for ip in lan_ips)
    inner = (
        _WIN_REV_CS_PS
        .replace("__IPS__", ips_ps)
        .replace("__PORT__", str(int(rev_port)))
        .replace("__TOK__", rev_tok.replace("'", ""))
        .replace("__DPORT__", str(int(direct_port)))
    )
    script_b64 = base64.b64encode(inner.encode("utf-8-sig")).decode("ascii") + "\n"
    loader = (
        "$b = [Console]::In.ReadToEnd().Trim(); "
        "$f = Join-Path $env:TEMP ('mj_rev_' + $PID + '.ps1'); "
        "[IO.File]::WriteAllBytes($f, [Convert]::FromBase64String($b)); "
        "try { & $f } finally { Remove-Item $f -Force -ErrorAction SilentlyContinue }"
    )
    l_enc = base64.b64encode(loader.encode("utf-16-le")).decode("ascii")

    def _bg():
        chan = None
        try:
            chan = c.get_transport().open_session()
            chan.exec_command("powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + l_enc)
            chan.sendall(script_b64.encode("ascii"))
            chan.shutdown_write()
            while not chan.exit_status_ready():
                while chan.recv_ready():
                    chan.recv(4096)
                while chan.recv_stderr_ready():
                    chan.recv_stderr(4096)
                time.sleep(0.2)
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            if chan is not None:
                try:
                    chan.close()
                except Exception:                            # noqa: BLE001
                    pass

    threading.Thread(target=_bg, daemon=True).start()


_CALLER_ID_CACHE = {"ts": 0.0, "name": "", "avatar": ""}
_CALLER_AVATAR_CACHE = {"ts": 0.0, "url": "", "b64": "", "size": 0}
_WIN_AGENT_CACHE = {}  # alias -> {"port": int, "token": str, "ver": str, "hud": bool, "ts": float}


def warmup_remote_desktop():
    """后台静默预热网络路由、公网 IP、账号昵称与圆形头像缓存，让首次点击远程桌面零冷启动耗时。"""
    try:
        from majing.core import rdesk
        rdesk.resolve_server_ip()
        rdesk.network_probe()
        rdesk.detect_public_ip()
    except Exception:                                        # noqa: BLE001
        pass
    try:
        _name, av = _local_caller_identity()
        if av:
            _local_caller_avatar_rgb(av)
    except Exception:                                        # noqa: BLE001
        pass


def _http_post_via_ssh_tunnel(c, port, token, body_bytes, path="/prep", timeout=55.0):
    """经 Paramiko SSH direct-tcpip 隧道直连远端 127.0.0.1:<port> 轻量远控组件（零 PowerShell / cmd 进程启动）。"""
    tr = c.get_transport()
    if not tr or not tr.is_active():
        return None
    chan = None
    try:
        chan = tr.open_channel("direct-tcpip", ("127.0.0.1", int(port)), ("127.0.0.1", 0), timeout=4.0)
        chan.settimeout(timeout)
        hdr = (
            "POST %s HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "X-Majing-Token: %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n\r\n"
        ) % (path, int(port), token, len(body_bytes))
        chan.sendall(hdr.encode("ascii") + body_bytes)
        chunks = []
        while True:
            d = chan.recv(16384)
            if not d:
                break
            chunks.append(d)
        raw = b"".join(chunks)
        if b"\r\n\r\n" not in raw:
            return None
        head, body = raw.split(b"\r\n\r\n", 1)
        first = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
        if " 200 " not in first:
            return None
        obj = json.loads(body.decode("utf-8", "replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:                                        # noqa: BLE001
        return None
    finally:
        if chan is not None:
            try:
                chan.close()
            except Exception:                                # noqa: BLE001
                pass


def _try_win_agent_fast_prep(c, alias, body_bytes, want_ver):
    """Windows OpenSSH 极速通道：优先复用缓存的 (port, token) 走 direct-tcpip 直连 /prep；
    未命中时用极轻量 cmd.exe 一次读取 agent.json / rdesk_local.json 后走 direct-tcpip，完全跳过 ~1.5-2.5 秒的远端 PowerShell 冷启动。"""
    def _ver_ok(ver, hud_ok):
        if ver and ver == want_ver:
            return True
        return bool(hud_ok and not ver)

    ent = _WIN_AGENT_CACHE.get(alias)
    if ent and _ver_ok(ent.get("ver") or "", ent.get("hud")):
        res = _http_post_via_ssh_tunnel(c, ent["port"], ent["token"], body_bytes, timeout=25.0)
        if isinstance(res, dict) and (res.get("ok") or res.get("loopback")):
            return res
        _WIN_AGENT_CACHE.pop(alias, None)

    cmd = (
        'echo ===AJ=== & '
        'if exist "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json" (type "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json") & '
        'echo. & echo ===TP=== & '
        'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json" (type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json")'
    )
    try:
        rc, out, _ = _run(c, cmd, timeout=8)
    except Exception:                                        # noqa: BLE001
        return None
    txt = out or ""
    sections = []
    if "===AJ===" in txt and "===TP===" in txt:
        p1 = txt.split("===AJ===", 1)[1]
        aj_part, tp_part = p1.split("===TP===", 1)
        sections = [aj_part.strip(), tp_part.strip()]
    else:
        sections = [txt.strip()]

    for sec in sections:
        m = re.search(r"\{.*\}", sec, re.S)
        if not m:
            continue
        try:
            j = json.loads(m.group(0))
        except Exception:                                    # noqa: BLE001
            continue
        if not isinstance(j, dict):
            continue
        port = int(j.get("port") or 0)
        tok = str(j.get("token") or "").strip()
        ver = str(j.get("version") or "").strip()
        hud_ok = bool(j.get("hud") is True)
        if not (port > 0 and tok and _ver_ok(ver, hud_ok)):
            continue
        res = _http_post_via_ssh_tunnel(c, port, tok, body_bytes, timeout=25.0)
        if isinstance(res, dict) and res.get("loopback"):
            return res
        if isinstance(res, dict) and res.get("ok"):
            _WIN_AGENT_CACHE[alias] = {"port": port, "token": tok, "ver": ver, "hud": hud_ok, "ts": time.time()}
            return res
    return None


def _check_remote_loopback_file(c, os_name, my_ident):
    """快速读取远端主机的 rdesk_outbound.json，判断远端主机当前是否正在远程控制本机（防止经过独立 Agent 或 OpenSSH 绕过回环拦截）。"""
    from majing.core import rdesk
    try:
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            cmd = (
                'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json" ('
                'type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json"'
                ')'
            )
            _rc, out, _er = _run(c, cmd, timeout=4)
        elif os_name == "Darwin":
            cmd = 'P="$HOME/Library/Application Support/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        else:
            cmd = 'P="$HOME/.local/share/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        raw = (out or "").strip()
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        doc = json.loads(m.group(0))
        return rdesk.check_remote_outbound_doc(doc, my_ident=my_ident)
    except Exception:                                        # noqa: BLE001
        return None


def _write_remote_win_incoming(c, my_ident, chain):
    """给走独立 Agent 的 Windows 被控端同步写入 rdesk_incoming.json（用于被控端打开工具箱时立刻识别上游控制链）。"""
    try:
        payload = json.dumps({
            "chain": list(chain or []),
            "lan_ips": list(my_ident.get("lan_ips") or []),
            "rd_ids": [my_ident["rd_id"]] if my_ident.get("rd_id") else [],
            "hostnames": [my_ident["hostname"]] if my_ident.get("hostname") else [],
            "ts": time.time(),
        }, separators=(",", ":"))
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        ps = (
            "$d = Join-Path $env:LOCALAPPDATA 'MajingToolbox'; "
            "New-Item -ItemType Directory -Force -Path $d | Out-Null; "
            "$b = [System.Convert]::FromBase64String('%s'); "
            "[IO.File]::WriteAllBytes((Join-Path $d 'rdesk_incoming.json'), $b)"
        ) % b64
        enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, timeout=6)
    except Exception:                                        # noqa: BLE001
        pass


def _local_caller_identity():
    """读取本机主控的码境账号用户名与头像（缓存 5 分钟，未登录回退本机系统用户名），供被控端右下角控制悬浮栏展示。"""
    now = time.time()
    if now - _CALLER_ID_CACHE["ts"] < 300.0 and _CALLER_ID_CACHE["name"]:
        return _CALLER_ID_CACHE["name"], _CALLER_ID_CACHE["avatar"]
    name, avatar = "", ""
    try:
        from majing import APP_VERSION
        st = account.status(APP_VERSION)
        if isinstance(st, dict) and st.get("bound"):
            name = (st.get("name") or st.get("username") or "").strip()
            avatar = (st.get("avatar") or "").strip()
    except Exception:                                        # noqa: BLE001
        pass
    if not name:
        try:
            name = getpass.getuser()
        except Exception:                                    # noqa: BLE001
            name = "码境用户"
    _CALLER_ID_CACHE.update({"ts": now, "name": name, "avatar": avatar})
    return name, avatar


def _launch_linux_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 Linux X11 桌面后台拉起码境控制悬浮栏并隐藏 RustDesk 原生 --cm 弹窗（零额外安装包、不阻塞连接启动）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = _local_caller_avatar_rgb(caller_avatar)
        payload = json.dumps({
            "ver": rdesk_hud.LINUX_HUD_VER,
            "info": {
                "name": str(caller_name or "码境用户").strip() or "码境用户",
                "avatar_rgb": av_b64,
                "avatar_size": av_sz,
                "brand_logo_png": rdesk_hud.brand_logo_png_b64(),
                "ts": time.time(),
            },
            "script": rdesk_hud.LINUX_HUD_SCRIPT,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        boot = (
            "import json,os,signal,subprocess,sys; "
            "d=json.loads(sys.stdin.read()); "
            "cd=os.path.join(os.path.expanduser('~'),'.cache'); os.makedirs(cd,exist_ok=True); "
            "ip=os.path.join(cd,'majing_rdesk_hud.json'); sp=os.path.join(cd,'majing_rdesk_hud.py'); pp=os.path.join(cd,'majing_rdesk_hud.pid'); "
            "tp=ip+'.tmp'; open(tp,'w',encoding='utf-8').write(json.dumps(d['info'],ensure_ascii=False)); os.replace(tp,ip); "
            "tag='# MAJING_LINUX_HUD_VER='+str(d['ver']); "
            "need_write=(not os.path.isfile(sp)) or (tag not in open(sp,encoding='utf-8',errors='ignore').read(256)); "
            "need_write and open(sp,'w',encoding='utf-8').write(d['script']); "
            "alive=False\n"
            "if os.path.isfile(pp) and not need_write:\n"
            "  try:\n"
            "    pid=int(open(pp).read().strip()); os.kill(pid,0); alive=True\n"
            "  except Exception: pass\n"
            "if not alive:\n"
            "  subprocess.Popen(['python3',sp],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\n"
        )
        _run_stdin(c, "python3 -c " + shlex.quote(boot), payload, timeout=10)
    except Exception:                                        # noqa: BLE001
        pass


def _launch_mac_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 macOS 图形会话后台拉起码境原生 Cocoa 悬浮控制栏并隐藏 RustDesk 原生 --cm 弹窗（纯系统自带 sh + base64 + osascript，无需 Xcode/Python）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = _local_caller_avatar_rgb(caller_avatar)
        bmp_b64 = ""
        if av_b64 and av_sz > 0:
            try:
                bmp = rdesk_hud.rgb_to_bmp_bytes(base64.b64decode(av_b64), av_sz)
                if bmp:
                    bmp_b64 = base64.b64encode(bmp).decode("ascii")
            except Exception:                                # noqa: BLE001
                bmp_b64 = ""
        brand_b64 = rdesk_hud.brand_logo_png_b64()
        info_b64 = base64.b64encode(json.dumps({
            "name": str(caller_name or "码境用户").strip() or "码境用户",
            "ts": time.time(),
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")
        script_b64 = base64.b64encode(rdesk_hud.MAC_HUD_SCRIPT.encode("utf-8")).decode("ascii")
        tag = "// MAJING_MAC_HUD_VER=" + str(rdesk_hud.MAC_HUD_VER)
        sh = (
            "set -e; "
            "CD=\"$HOME/.cache\"; /bin/mkdir -p \"$CD\"; "
            "IP=\"$CD/majing_rdesk_hud.json\"; BP=\"$CD/majing_rdesk_hud.bmp\"; BRP=\"$CD/majing_rdesk_brand.png\"; SP=\"$CD/majing_rdesk_hud.js\"; PP=\"$CD/majing_rdesk_hud.pid\"; "
            "printf '%s' %s | /usr/bin/base64 -D > \"$IP.tmp\" && /bin/mv -f \"$IP.tmp\" \"$IP\"; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BP.tmp\" && /bin/mv -f \"$BP.tmp\" \"$BP\"; fi; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BRP.tmp\" && /bin/mv -f \"$BRP.tmp\" \"$BRP\"; fi; "
            "NEED=1; if [ -f \"$SP\" ] && /usr/bin/grep -qF %s \"$SP\" 2>/dev/null; then NEED=0; fi; "
            "if [ \"$NEED\" = \"1\" ]; then printf '%s' %s | /usr/bin/base64 -D > \"$SP.tmp\" && /bin/mv -f \"$SP.tmp\" \"$SP\"; fi; "
            "ALIVE=0; if [ \"$NEED\" = \"0\" ] && [ -f \"$PP\" ]; then PID=$(/bin/cat \"$PP\" 2>/dev/null || true); [ -n \"$PID\" ] && /bin/kill -0 \"$PID\" 2>/dev/null && ALIVE=1; fi; "
            "if [ \"$ALIVE\" = \"0\" ]; then "
            "  UIDN=$(/usr/bin/id -u); "
            "  if /bin/launchctl print \"gui/$UIDN\" >/dev/null 2>&1; then "
            "    /usr/bin/nohup /bin/launchctl asuser \"$UIDN\" /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  else "
            "    /usr/bin/nohup /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  fi; "
            "fi"
        ) % (
            shlex.quote(info_b64),
            shlex.quote(bmp_b64), shlex.quote(bmp_b64),
            shlex.quote(brand_b64), shlex.quote(brand_b64),
            shlex.quote(tag),
            shlex.quote(script_b64),
        )
        _run_stdin(c, "/bin/sh -s", sh.encode("utf-8"), timeout=10)
    except Exception:                                        # noqa: BLE001
        pass


def _local_caller_avatar_rgb(avatar_url, size=0):
    """预先在本机下载并渲染圆形抗锯齿头像（默认 128×128 RGB24，约 48 KB，被控端按自己的缩放下采样才清晰），
    随 /prep 直接发给远端轻量组件，即使远端断网也能显示真实头像。"""
    url = str(avatar_url or "").strip()
    if not url:
        return "", 0
    from majing.core import rdesk_hud
    size = int(size or rdesk_hud.AVATAR_SEND_SIZE)
    now = time.time()
    if (_CALLER_AVATAR_CACHE["url"] == url and _CALLER_AVATAR_CACHE.get("want") == size
            and now - _CALLER_AVATAR_CACHE["ts"] < 1800.0):
        return _CALLER_AVATAR_CACHE["b64"], _CALLER_AVATAR_CACHE["size"]
    try:
        from majing.core import rdesk_hud
        raw = rdesk_hud.fetch_avatar_bytes(url)
        if raw:
            rgb = rdesk_hud.build_circle_rgb(raw, size=size)
            if rgb:
                b64 = base64.b64encode(rgb).decode("ascii")
                _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": b64, "size": size, "want": size})
                return b64, size
    except Exception:                                        # noqa: BLE001
        pass
    _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": "", "size": 0, "want": size})
    return "", 0


def _run_stdin(c, cmd, stdin_bytes, timeout=62):
    """通过 SSH exec 通道执行命令并从 stdin 喂入数据（规避 Windows cmd.exe 8191 字符命令行限制与引号转义问题）。"""
    chan = c.get_transport().open_session()
    chan.settimeout(timeout)
    try:
        chan.exec_command(cmd)
        if stdin_bytes:
            chan.sendall(stdin_bytes)
        chan.shutdown_write()
        out_chunks, err_chunks = [], []
        deadline = time.monotonic() + float(timeout or 60)
        while True:
            got = False
            while chan.recv_ready():
                chunk = chan.recv(16384)
                if not chunk:
                    break
                got = True
                out_chunks.append(chunk)
            while chan.recv_stderr_ready():
                chunk = chan.recv_stderr(4096)
                if not chunk:
                    break
                got = True
                err_chunks.append(chunk)
            if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
                break
            if time.monotonic() > deadline:
                break
            if not got:
                time.sleep(0.03)
        code = chan.recv_exit_status() if chan.exit_status_ready() else -1
        return (
            code,
            b"".join(out_chunks).decode("utf-8", "replace"),
            b"".join(err_chunks).decode("utf-8", "replace"),
        )
    finally:
        try:
            chan.close()
        except Exception:                                    # noqa: BLE001
            pass


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(262144)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def _win_to_sftp_path(sftp, win_path):
    p = str(win_path).replace("\\", "/")
    home = ""
    try:
        home = sftp.normalize(".") or ""
    except Exception:                                        # noqa: BLE001
        pass
    if home.startswith("/") and len(p) >= 2 and p[1] == ":" and not p.startswith("/"):
        return "/" + p
    return p


def _sftp_put_fast(sftp, local_path, remote_path, on_chunk=None):
    """高速管道化 SFTP 上传（128 KB 块 + set_pipelined，局域网实测 40–100 MB/s）。"""
    total = os.path.getsize(local_path)
    sent = 0
    last_t = 0.0
    with open(local_path, "rb") as src, sftp.open(remote_path, "wb") as dst:
        dst.set_pipelined(True)
        while True:
            buf = src.read(131072)
            if not buf:
                break
            dst.write(buf)
            sent += len(buf)
            now = time.time()
            if on_chunk and (now - last_t >= 0.25 or sent >= total):
                last_t = now
                on_chunk(sent, total)
    got = sftp.stat(remote_path).st_size or 0
    if got != sent:                                          # 管道写入时服务器报错（磁盘满）不会抛异常，要自己核对
        raise OSError("只传过去 %d / %d 字节，对方磁盘可能满了。" % (got, sent))


def _deploy_win_agent(c, alias, emit):
    """在远程 Windows 主机上部署/静默热更新「码境轻量远控组件」（majing_rdesk_core.exe --agent + 隔离远控内核），
    无需安装完整 75 MB 码境工具箱，全离线 SFTP 推送并复用已有远控内核缓存，启动后自动在右下角展示码境控制浮窗。"""
    from majing.core import rdesk

    core_local = rdesk.embedded_core_exe()
    if not core_local or not os.path.isfile(core_local):
        return {"ok": False, "error": "本机未找到码境轻量远控核心（majing_rdesk_core.exe）"}
    rd_local = rdesk.bundled_installer()
    core_sha = _file_sha256(core_local)
    rd_sha = _file_sha256(rd_local) if (rd_local and os.path.isfile(rd_local)) else ""

    emit(6, "正在检查 %s 远控组件状态…" % alias)
    ps_probe = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
        "New-Item -ItemType Directory -Force -Path $dir | Out-Null; "
        "$core = Join-Path $dir 'majing_rdesk_core.exe'; "
        "$coreSha = ''; if (Test-Path $core) { try { $coreSha = (Get-FileHash $core -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "$rdHomeExe = Join-Path $dir 'rd_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$rdHomeVer = Join-Path $dir 'rd_home\\.rdesk_ver'; "
        "$hasUnpacked = (Test-Path $rdHomeExe) -and (Test-Path $rdHomeVer) -and ((Get-Content $rdHomeVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5'); "
        "$tbRdExe = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$tbRdVer = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\.rdesk_ver'; "
        "$hasTbCache = (Test-Path $tbRdExe) -and (( -not (Test-Path $tbRdVer) ) -or ((Get-Content $tbRdVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5')); "
        "$rdInst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
        "$rdInstSha = ''; if (Test-Path $rdInst) { try { $rdInstSha = (Get-FileHash $rdInst -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "@{ dir = $dir; core_sha = $coreSha; has_unpacked = $hasUnpacked; has_tb_cache = $hasTbCache; rd_inst_sha = $rdInstSha } | ConvertTo-Json -Compress"
    )
    enc_p = base64.b64encode(ps_probe.encode("utf-16-le")).decode("ascii")
    _rc, out_p, err_p = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc_p, timeout=20)
    m_p = re.search(r"\{.*\}", (out_p or "").strip(), re.S)
    if not m_p:
        return {"ok": False, "error": "检查远端目录失败：%s" % ((err_p or out_p or "无响应").strip()[:160])}
    try:
        st = json.loads(m_p.group(0))
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "error": "解析远端状态失败：%s" % e}

    rem_dir = str(st.get("dir") or "").strip()
    if not rem_dir:
        return {"ok": False, "error": "无法获取远端用户目录"}
    need_core = (str(st.get("core_sha") or "").lower() != core_sha)
    has_unpacked = bool(st.get("has_unpacked"))
    has_tb_cache = bool(st.get("has_tb_cache"))
    need_rd_upload = (not has_unpacked) and (not has_tb_cache) and (not rd_sha or str(st.get("rd_inst_sha") or "").lower() != rd_sha)

    if need_rd_upload and (not rd_local or not os.path.isfile(rd_local)):
        return {"ok": False, "error": "本机未找到内置远控内核（%s）" % rdesk.RUSTDESK_BIN_NAME}

    if need_core or need_rd_upload:
        try:
            sftp = c.open_sftp()
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "无法通过 SFTP 传输远控组件：%s" % e}
        try:
            if need_core:
                # 若旧版代理正在运行，先优雅退出以免锁定 exe 文件
                ps_stop_old = (
                    "$aj = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\agent.json'; "
                    "if (Test-Path $aj) { try { $j = Get-Content $aj -Raw | ConvertFrom-Json; "
                    "Invoke-RestMethod -Uri ('http://127.0.0.1:' + $j.port + '/shutdown') -Method Post -Headers @{ 'X-Majing-Token' = $j.token } -TimeoutSec 2 | Out-Null } catch {} }; "
                    "Get-Process -Name 'majing_rdesk_core' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; "
                    "Start-Sleep -Milliseconds 300"
                )
                _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_stop_old.encode("utf-16-le")).decode("ascii"), timeout=10)

                p_end = 38 if need_rd_upload else 72
                emit(12, "正在部署码境轻量远控核心…")
                core_part_win = rem_dir + "\\majing_rdesk_core.exe.part"
                core_part_sftp = _win_to_sftp_path(sftp, core_part_win)

                def _cb_core(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(12 + (p_end - 12) * frac)
                    emit(pct, "正在传输码境轻量远控核心（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, core_local, core_part_sftp, on_chunk=_cb_core)
                ps_mv_core = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'majing_rdesk_core.exe.part') (Join-Path $dir 'majing_rdesk_core.exe')"
                )
                rc_mv, _, err_mv = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_core.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv != 0:
                    return {"ok": False, "error": "替换远端远控核心失败：%s" % (err_mv.strip()[:160] or rc_mv)}

            if need_rd_upload:
                emit(40, "正在推送隔离远控内核（离线可用）…")
                rd_part_win = rem_dir + "\\rustdesk-1.5.5-x86_64.exe.part"
                rd_part_sftp = _win_to_sftp_path(sftp, rd_part_win)

                def _cb_rd(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(40 + 38 * frac)
                    emit(pct, "正在推送隔离远控内核（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, rd_local, rd_part_sftp, on_chunk=_cb_rd)
                ps_mv_rd = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe.part') (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe')"
                )
                rc_mv2, _, err_mv2 = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_rd.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv2 != 0:
                    return {"ok": False, "error": "保存远控内核失败：%s" % (err_mv2.strip()[:160] or rc_mv2)}
            elif not has_unpacked and has_tb_cache:
                emit(75, "检测到远端已有远控内核缓存，零传输直接复用…")
        finally:
            try:
                sftp.close()
            except Exception:                                # noqa: BLE001
                pass

    # 若 rd_home 尚未解压，直接本地复用缓存或自解压到隔离目录（一次完成，后续秒连）
    if not has_unpacked:
        emit(80, "正在初始化隔离远控环境…")
        ps_unpack = (
            "$ErrorActionPreference = 'Stop'; "
            "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
            "$rdHome = Join-Path $dir 'rd_home'; "
            "$rdDstDir = Join-Path $rdHome 'AppData\\Local\\rustdesk'; "
            "$rdDstExe = Join-Path $rdDstDir 'rustdesk.exe'; "
            "$marker = Join-Path $rdHome '.rdesk_ver'; "
            "$tbSrcDir = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk'; "
            "New-Item -ItemType Directory -Force -Path (Join-Path $rdHome 'AppData\\Roaming\\RustDesk\\config') | Out-Null; "
            "New-Item -ItemType Directory -Force -Path $rdDstDir | Out-Null; "
            "if (Test-Path (Join-Path $tbSrcDir 'rustdesk.exe')) { "
            "  Copy-Item -Path (Join-Path $tbSrcDir '*') -Destination $rdDstDir -Recurse -Force "
            "} else { "
            "  $inst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
            "  $env:USERPROFILE = $rdHome; $env:APPDATA = Join-Path $rdHome 'AppData\\Roaming'; $env:LOCALAPPDATA = Join-Path $rdHome 'AppData\\Local'; "
            "  & $inst --get-id *> $null; "
            "  if (-not (Test-Path $rdDstExe)) { Copy-Item -Force $inst $rdDstExe } "
            "} "
            "[IO.File]::WriteAllText($marker, '1.5.5', [Text.Encoding]::ASCII)"
        )
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_unpack.encode("utf-16-le")).decode("ascii"), timeout=50)

    # 通过一次性 InteractiveToken 计划任务 + UTF-16LE VBS 静默启动 --agent（0 黑窗闪烁、不留桌面快捷方式）
    emit(88, "正在目标桌面会话启动码境轻量远控组件…")
    ps_launch = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'
$exe = Join-Path $dir 'majing_rdesk_core.exe'
$vbs = Join-Path $dir 'launch_agent.vbs'
$aj  = Join-Path $dir 'agent.json'
Remove-Item $aj -Force -ErrorAction SilentlyContinue
$q = [char]34
$vbsBody = 'CreateObject(' + $q + 'WScript.Shell' + $q + ').Run ' + $q + $q + $q + $exe + $q + $q + ' --agent' + $q + ', 0, False'
[IO.File]::WriteAllText($vbs, $vbsBody, [Text.Encoding]::Unicode)
$taskName = 'MajingRdeskAgentLaunch'
$escVbs = [System.Security.SecurityElement]::Escape($vbs)
$escDir = [System.Security.SecurityElement]::Escape($dir)
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowStartOnDemand>true</AllowStartOnDemand>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//B //Nologo "$escVbs"</Arguments>
      <WorkingDirectory>$escDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
$xmlFile = Join-Path $env:TEMP 'mj_agent_launch.xml'
[IO.File]::WriteAllText($xmlFile, $xml, [Text.Encoding]::Unicode)
schtasks.exe /Create /TN $taskName /XML $xmlFile /F | Out-Null
schtasks.exe /Run /TN $taskName | Out-Null
Start-Sleep -Milliseconds 400
schtasks.exe /Delete /TN $taskName /F | Out-Null
Remove-Item $xmlFile -Force -ErrorAction SilentlyContinue

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 350
  if (Test-Path $aj) {
    try {
      $j = Get-Content $aj -Raw | ConvertFrom-Json
      if ($j.port -and $j.token) {
        $tc = New-Object System.Net.Sockets.TcpClient
        $ar = $tc.BeginConnect('127.0.0.1', [int]$j.port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(350, $false)) {
          $tc.EndConnect($ar); $tc.Close(); $ready = $true; break
        }
        $tc.Close()
      }
    } catch {}
  }
}
if ($ready) { Write-Output 'AGENT_OK' } else { Write-Output 'AGENT_TIMEOUT' }
"""
    rc_l, out_l, err_l = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_launch.encode("utf-16-le")).decode("ascii"), timeout=30)
    if "AGENT_OK" not in (out_l or ""):
        return {
            "ok": False,
            "error": "组件已部署，但目标主机当前没有已登录的交互桌面会话（或启动超时），请在对方电脑登录后重试。" + ((" (%s)" % err_l.strip()[:120]) if err_l.strip() else ""),
        }
    emit(94, "码境轻量远控组件已就绪")
    _WIN_AGENT_CACHE.pop(alias, None)
    return {"ok": True}


def open_remote_desktop(alias, force_relay=False, on_progress=None, _allow_auto_wake=True, reconnect=False):
    """通过已连接/已授权的 SSH 主机一键拉起内置远程桌面：
    · 自动尝试双向内网直连（含跨路由器校园网反向内网桥，60+ Mbps / 2-3ms，0 消耗 jing 带宽），不通时无缝回退公网 P2P / jing 中转。
    · 若对端是运行码境工具箱共享通道的电脑：直接触发 __MAJING_RDESK_PREP__ 拿到隔离 ID + 临时会话密码 + 内网/公网 IP，零二次密码直连。
    · 若对端是经 Windows OpenSSH 连入的局域网 Windows 主机（如 622）：通过运行在桌面会话（Session 1）的码境工具箱本地回环桥拉起便携宿主。
    · 若对端是装有 RustDesk 的 Linux 主机（如 worker）：自动读取其 RustDesk ID + 局域网/公网 IP 并经 SSH 注入一次性随机密码拉起内置客户端。
    """
    from majing.core import rdesk, sshserver

    def _prog(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    def _run_ticked(fn, start_pct, max_pct, first_msg, wait_msg):
        """执行可能较慢的对端初始化步骤（如首次连接解压 RustDesk 15~30 秒），每 2 秒平滑推进进度并展示等待提示。"""
        _prog(start_pct, first_msg)
        done = threading.Event()
        t0 = time.time()

        def _tick():
            cur = start_pct
            while not done.wait(2.0):
                el = int(time.time() - t0)
                if cur < max_pct:
                    cur = min(max_pct, cur + max(1, (max_pct - cur) // 5))
                if el >= 3:
                    _prog(cur, "%s（已等待 %d 秒）…" % (wait_msg, el))
                else:
                    _prog(cur, first_msg)

        threading.Thread(target=_tick, daemon=True).start()
        try:
            return fn()
        finally:
            done.set()

    _prog(8, "正在准备本机网络通道…")
    my_ident = rdesk.local_identity()
    my_chain = rdesk.outgoing_control_chain()
    # 0) 发起远控前本地预检：禁止远程桌面控制本机自己，或反控正在控制本机桌面的上游主机（SSH 仍完全不受影响）
    try:
        _hobj = next((x for x in list_hosts() if x["alias"] == alias), None)
        _pre_addrs = (_hobj.get("addrs") or [{"host": _hobj.get("host"), "port": _hobj.get("port")}]) if _hobj else []
        _pre_meta = {}
        try:
            from majing.core import devdisco
            _dev_id = devdisco.device_of_host(_hobj) if _hobj else ""
            if _dev_id:
                _pre_meta["machine_id"] = _dev_id
        except Exception:                                    # noqa: BLE001
            pass
        _lb_pre = rdesk.check_outbound_loopback(target_addrs=_pre_addrs, target_meta=_pre_meta)
        if _lb_pre is not None:
            return _lb_pre
    except Exception:                                        # noqa: BLE001
        pass
    # 公网 IP 优先读内存缓存，冷启动时放到后台并行探测，避免拖慢内网直连启动
    my_pub = rdesk._PUB_CACHE.get("ip") or ""
    if not my_pub or (time.time() - rdesk._PUB_CACHE.get("ts", 0.0)) >= 300.0:
        threading.Thread(target=rdesk.detect_public_ip, daemon=True).start()
    my_lan_ips = [ip for ip in sshserver.local_ips() if not ip.startswith(("127.", "169.254.", "198.18.", "198.19."))][:4]
    bridge = None
    used_bridge = False
    if not force_relay and my_lan_ips:
        try:
            bridge = rdesk.start_rev_bridge()
        except Exception:                                    # noqa: BLE001
            bridge = None

    try:
        caller_name, caller_avatar = _local_caller_identity()
        c = None
        code, out, err = -1, "", ""
        is_openssh = False
        for attempt in range(2):
            try:
                _prog(16, "正在通过 SSH 连接 %s…" % alias)
                if reconnect and attempt == 0:
                    # 掉线重连时先探测复用连接是否仍存活，避免半开死连接卡死重连周期
                    with _LOCK:
                        _cur_c = (_POOL.get(alias) or (None,))[0] or _EXEC.get(alias)
                    if _cur_c is not None:
                        try:
                            _tr = _cur_c.get_transport()
                            if not _tr or not _tr.is_active():
                                raise EOFError("ssh transport inactive")
                            _tr.send_ignore()
                        except Exception:                    # noqa: BLE001
                            drop_exec(alias)
                            _drop(alias)
                            _WIN_AGENT_CACHE.pop(alias, None)
                c = exec_client(alias)
                tr = c.get_transport()
                rver = str(getattr(tr, "remote_version", "") or "").lower() if tr else ""
                is_openssh = ("openssh" in rver) or ("dropbear" in rver)
                if not is_openssh:
                    my_pub = rdesk._PUB_CACHE.get("ip") or my_pub
                    prep_arg = json.dumps({
                        "caller_ip": my_pub,
                        "caller_lan_ips": my_lan_ips if bridge else [],
                        "rev_port": bridge.lan_port if bridge else 0,
                        "rev_token": bridge.token if bridge else "",
                        "caller_name": caller_name,
                        "caller_avatar": caller_avatar,
                        "caller_machine_id": my_ident["machine_id"],
                        "caller_chain": my_chain,
                        "caller_rd_id": my_ident["rd_id"],
                        "caller_hostname": my_ident["hostname"],
                    }, separators=(",", ":"))
                    cmd = "__MAJING_RDESK_PREP__ " + prep_arg
                    code, out, err = _run_ticked(
                        lambda: _run(c, cmd, timeout=(18 if reconnect else 55)),
                        24, 64,
                        "正在通知 %s 启动远程桌面…" % alias,
                        "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
                    )
                break
            except Exception as e:                           # noqa: BLE001
                drop_exec(alias)
                _drop(alias)
                _WIN_AGENT_CACHE.pop(alias, None)
                if attempt == 1:
                    return {"ok": False, "error": "连不上主机“%s”：%s" % (alias, e)}

        # 1) 优先走码境工具箱内置协议（被控端 ShareServer._exec 直接拦截）
        raw = (out or "").strip()
        if raw.startswith("{"):
            try:
                d = json.loads(raw)
            except Exception:                                # noqa: BLE001
                d = None
            if isinstance(d, dict):
                if not d.get("ok"):
                    return {"ok": False, **({"loopback": True} if d.get("loopback") else {}), "error": d.get("error") or "对端远程桌面未能就绪。"}
                _lb_post = rdesk.check_outbound_loopback(target_meta=d)
                if _lb_post is not None:
                    return _lb_post
                rev_target, rev_peer = "", ""
                if bridge and d.get("rev_started"):
                    _prog(70, "正在探测内网直连 / P2P 通道…")
                    if bridge.wait_ready(1.5):
                        rev_target, rev_peer = bridge.target, bridge.peer_ip
                r = rdesk.connect_peer(
                    d.get("rd_id", ""),
                    d.get("rd_pw", ""),
                    lan_ips=d.get("lan_ips") or [],
                    public_ip=d.get("public_ip") or "",
                    direct_port=int(d.get("direct_port") or rdesk.DIRECT_PORT),
                    force_relay=bool(force_relay),
                    rev_target=rev_target,
                    rev_peer_ip=rev_peer,
                    on_progress=_prog,
                    session_key=alias,
                    target_meta={"alias": alias, "machine_id": d.get("machine_id") or "", "rd_id": d.get("rd_id") or "", "lan_ips": d.get("lan_ips") or [], "public_ip": d.get("public_ip") or "", "hostname": d.get("hostname") or ""},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                share_mode = str(d.get("auth_mode") or "")
                return {**r, "alias": alias, "kind": "toolbox", **({"share_mode": share_mode, "temp_share": (share_mode == "temp")} if share_mode else {})}

        # 2) Windows OpenSSH 主机（兼容 cmd.exe / PowerShell / Git Bash）：
        #    优先走码境轻量远控组件（MajingRdeskAgent）或已带浮窗的最新完整工具箱；
        #    先经 SSH direct-tcpip 直连本地回环口（零 PowerShell 冷启动，~0.2s），不通或未安装时回落 PowerShell 检测并自动唤醒/热更新。
        os_name = detect_os(c)
        _lb_rem = _check_remote_loopback_file(c, os_name, my_ident)
        if _lb_rem is not None:
            return _lb_rem
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            av_rgb_b64, av_rgb_sz = _local_caller_avatar_rgb(caller_avatar)
            srv_ip_now = rdesk.resolve_server_ip()
            my_pub = rdesk._PUB_CACHE.get("ip") or my_pub
            body_json = json.dumps({
                "caller_ip": my_pub,
                "caller_lan_ips": my_lan_ips if bridge else [],
                "rev_port": bridge.lan_port if bridge else 0,
                "rev_token": bridge.token if bridge else "",
                "caller_name": caller_name,
                "caller_avatar": caller_avatar,
                "caller_avatar_rgb": av_rgb_b64,
                "caller_avatar_size": av_rgb_sz,
                "caller_machine_id": my_ident["machine_id"],
                "caller_chain": my_chain,
                "caller_rd_id": my_ident["rd_id"],
                "caller_hostname": my_ident["hostname"],
                "server_ip": srv_ip_now,
                "server_key": rdesk.SERVER_KEY,
            }, separators=(",", ":"))
            body_bytes = body_json.encode("utf-8")
            want_ver = rdesk.AGENT_VERSION
            dw = _run_ticked(
                lambda: _try_win_agent_fast_prep(c, alias, body_bytes, want_ver),
                32, 62,
                "正在通知 %s 启动远程桌面…" % alias,
                "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
            )
            if dw is None:
                ps_rpc = (
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "$bodyStr = [Console]::In.ReadToEnd(); "
                    "$bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyStr); "
                    "$wantVer = '%s'; "
                    "$aj = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\agent.json'; "
                    "if (Test-Path $aj) { "
                    "  try { "
                    "    $j = Get-Content $aj -Raw | ConvertFrom-Json; "
                    "    if ([string]$j.version -eq $wantVer -and $j.port -and $j.token) { "
                    "      $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $j.port + '/prep') -Method Post "
                    "        -Headers @{ 'X-Majing-Token' = $j.token } -ContentType 'application/json; charset=utf-8' -Body $bodyBytes -TimeoutSec 55; "
                    "      $r | ConvertTo-Json -Compress; exit 0 "
                    "    } "
                    "  } catch {} "
                    "} "
                    "$tp = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rdesk_local.json'; "
                    "if (Test-Path $tp) { "
                    "  try { "
                    "    $tj = Get-Content $tp -Raw | ConvertFrom-Json; "
                    "    if ($tj.hud -eq $true -and $tj.port -and $tj.token) { "
                    "      $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $tj.port + '/prep') -Method Post "
                    "        -Headers @{ 'X-Majing-Token' = $tj.token } -ContentType 'application/json; charset=utf-8' -Body $bodyBytes -TimeoutSec 55; "
                    "      $r | ConvertTo-Json -Compress; exit 0 "
                    "    } "
                    "  } catch {} "
                    "} "
                    "$agExe = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\majing_rdesk_core.exe'; "
                    "$hasAg = Test-Path $agExe; "
                    "$rdCache1 = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\rd_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
                    "$rdCache2 = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
                    "$hasRdCache = (Test-Path $rdCache1) -or (Test-Path $rdCache2); "
                    "$hasOldTb = Test-Path $tp; "
                    "@{ ok = $false; need_setup = $true; os = 'windows'; setup_kind = 'agent'; agent_installed = $hasAg; has_rd_cache = $hasRdCache; has_old_toolbox = $hasOldTb } | ConvertTo-Json -Compress"
                ) % want_ver
                enc = base64.b64encode(ps_rpc.encode("utf-16-le")).decode("ascii")
                _cr, out_r, _er = _run_ticked(
                    lambda: _run_stdin(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, body_bytes, timeout=(18 if reconnect else 62)),
                    36, 64,
                    "正在 %s 上检查并启动远程桌面…" % alias,
                    "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
                )
                raw_r = (out_r or "").strip()
                m_json = re.search(r"\{.*\}", raw_r, re.S)
                if m_json:
                    try:
                        dw = json.loads(m_json.group(0))
                    except Exception:                        # noqa: BLE001
                        dw = None
            if isinstance(dw, dict) and dw.get("loopback"):
                return {"ok": False, "loopback": True, "error": dw.get("error") or "不允许回环远程桌面控制（SSH 仍可正常使用）"}
            if isinstance(dw, dict) and dw.get("ok"):
                _lb_w = rdesk.check_outbound_loopback(target_meta=dw)
                if _lb_w is not None:
                    return _lb_w
                if dw.get("agent"):
                    threading.Thread(target=_write_remote_win_incoming, args=(c, my_ident, my_chain), daemon=True).start()
                lan_list = dw.get("lan_ips") or []
                if isinstance(lan_list, str):
                    lan_list = [lan_list]
                dport = int(dw.get("direct_port") or rdesk.DIRECT_PORT)
                rev_target, rev_peer = "", ""
                if bridge:
                    if dw.get("rev_started"):
                        _prog(70, "正在探测内网直连 / P2P 通道…")
                        if bridge.wait_ready(1.5):
                            rev_target, rev_peer = bridge.target, bridge.peer_ip
                    else:
                        _prog(68, "正在建立内网直连桥接通道…")
                        _spawn_win_rev_fallback(c, my_lan_ips, bridge.lan_port, bridge.token, dport)
                        if bridge.wait_ready(6.0):
                            rev_target, rev_peer = bridge.target, bridge.peer_ip
                r = rdesk.connect_peer(
                    dw.get("rd_id", ""),
                    dw.get("rd_pw", ""),
                    lan_ips=lan_list,
                    public_ip=dw.get("public_ip") or "",
                    direct_port=dport,
                    force_relay=bool(force_relay),
                    rev_target=rev_target,
                    rev_peer_ip=rev_peer,
                    on_progress=_prog,
                    session_key=alias,
                    target_meta={"alias": alias, "machine_id": dw.get("machine_id") or "", "rd_id": dw.get("rd_id") or "", "lan_ips": lan_list, "public_ip": dw.get("public_ip") or "", "hostname": dw.get("hostname") or ""},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "majing-agent" if dw.get("agent") else (dw.get("kind") or "toolbox-win-ssh")}
            if isinstance(dw, dict) and dw.get("need_setup"):
                # 已安装过轻量组件但主机重启后未唤醒或版本需热更新：静默拉起/热更新后直接连，不再弹窗打扰
                if dw.get("agent_installed") and _allow_auto_wake:
                    dep = _deploy_win_agent(c, alias, lambda p, t: _prog(int(35 + p * 0.45), t))
                    if not dep.get("ok"):
                        return dep
                    if bridge is not None:
                        bridge.close()
                        bridge = None
                    return open_remote_desktop(alias, force_relay=force_relay, on_progress=on_progress, _allow_auto_wake=False)
                return {
                    "ok": False,
                    "need_setup": True,
                    "os": "windows",
                    "setup_kind": "agent",
                    "alias": alias,
                    "installed": bool(dw.get("agent_installed")),
                    "has_rd_cache": bool(dw.get("has_rd_cache")),
                    "has_old_toolbox": bool(dw.get("has_old_toolbox")),
                    "error": "“%s”尚未安装码境轻量远控组件。" % alias,
                }
            return {"ok": False, "error": "未能连接“%s”的远控组件，请确认对方已登录 Windows 桌面。" % alias}

        # 2b) macOS OpenSSH 主机：优先经桌面会话的码境工具箱回环桥拉起便携宿主，否则回退独立 RustDesk.app
        if os_name == "Darwin":
            import secrets
            srv_ip = rdesk.resolve_server_ip()
            av_rgb_b64, av_rgb_sz = _local_caller_avatar_rgb(caller_avatar)
            body_json = json.dumps({
                "caller_ip": my_pub,
                "caller_lan_ips": my_lan_ips if bridge else [],
                "rev_port": bridge.lan_port if bridge else 0,
                "rev_token": bridge.token if bridge else "",
                "caller_name": caller_name,
                "caller_avatar": caller_avatar,
                "caller_avatar_rgb": av_rgb_b64,
                "caller_avatar_size": av_rgb_sz,
                "caller_machine_id": my_ident["machine_id"],
                "caller_chain": my_chain,
                "caller_rd_id": my_ident["rd_id"],
                "caller_hostname": my_ident["hostname"],
            }, separators=(",", ":"))
            mac_rpc_cmd = (
                "P=\"$HOME/Library/Application Support/MajingToolbox/rdesk_local.json\"; "
                "if [ -f \"$P\" ]; then "
                "  PORT=$(/usr/bin/sed -En 's/.*\"port\"[[:space:]]*:[[:space:]]*([0-9]+).*/\\1/p' \"$P\"); "
                "  TOK=$(/usr/bin/sed -En 's/.*\"token\"[[:space:]]*:[[:space:]]*\"([A-Za-z0-9_-]+)\".*/\\1/p' \"$P\"); "
                "  if [ -n \"$PORT\" ] && [ -n \"$TOK\" ]; then "
                "    curl -fsS --max-time 55 -X POST \"http://127.0.0.1:${PORT}/prep\" "
                "      -H \"X-Majing-Token: ${TOK}\" -H 'Content-Type: application/json' "
                "      -d %s 2>/dev/null && exit 0; "
                "  fi; "
                "fi; "
                "RD=''; "
                "for cand in '/Applications/RustDesk.app/Contents/MacOS/RustDesk' "
                "  \"$HOME/.local/share/MajingToolbox/rustdesk_home/RustDesk.app/Contents/MacOS/RustDesk\" "
                "  \"$HOME/Library/Application Support/MajingToolbox/rustdesk_home/RustDesk.app/Contents/MacOS/RustDesk\"; do "
                "  [ -x \"$cand\" ] && RD=\"$cand\" && break; "
                "done; "
                "if [ -n \"$RD\" ]; then "
                "  RDID=$(\"$RD\" --get-id 2>/dev/null | tr -dc '0-9'); "
                "  PUB=$(curl -fsS --max-time 2 http://%s:%d/myip 2>/dev/null || true); "
                "  LANS=$(for i in en0 en1 en2 en3; do ipconfig getifaddr $i 2>/dev/null; done | tr '\\n' ' '); "
                "  echo \"MAC_RDID=$RDID PUB=$PUB LANS=$LANS\"; "
                "else echo 'NO_MAC_RDESK'; fi"
            ) % (shlex.quote(body_json), srv_ip, rdesk.RELAY_PORT)
            _cm, out_m, _em = _run_ticked(
                lambda: _run(c, mac_rpc_cmd, timeout=62),
                32, 64,
                "正在 %s (macOS) 上检查并启动远程桌面…" % alias,
                "正在 %s (macOS) 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
            )
            raw_m = (out_m or "").strip()
            if raw_m.startswith("{"):
                try:
                    dm = json.loads(raw_m)
                except Exception:                            # noqa: BLE001
                    dm = None
                if isinstance(dm, dict) and dm.get("loopback"):
                    return {"ok": False, "loopback": True, "error": dm.get("error") or "不允许回环远程桌面控制（SSH 仍可正常使用）"}
                if isinstance(dm, dict) and dm.get("ok"):
                    _lb_m = rdesk.check_outbound_loopback(target_meta=dm)
                    if _lb_m is not None:
                        return _lb_m
                    permissions = dm.get("mac_perms") or {}
                    if not permissions.get("screen", True) or not permissions.get("accessibility", True):
                        return {"ok": False, "error": "请在远端 Mac 的「系统设置 → 隐私与安全性」为远程桌面启用屏幕录制和辅助功能，再重试。"}
                    # 若远端 Mac 工具箱尚未内置 macOS 悬浮控制栏，后台异步注入原生 Cocoa 悬浮栏并隐藏 RustDesk 原生 --cm 弹窗
                    if not dm.get("mac_hud"):
                        threading.Thread(target=_launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_list = dm.get("lan_ips") or []
                    dport = int(dm.get("direct_port") or rdesk.DIRECT_PORT)
                    rev_target, rev_peer = "", ""
                    if bridge and dm.get("rev_started"):
                        _prog(70, "正在探测内网直连 / P2P 通道…")
                        if bridge.wait_ready(1.5):
                            rev_target, rev_peer = bridge.target, bridge.peer_ip
                    r = rdesk.connect_peer(
                        dm.get("rd_id", ""),
                        dm.get("rd_pw", ""),
                        lan_ips=lan_list,
                        public_ip=dm.get("public_ip") or "",
                        direct_port=dport,
                        force_relay=bool(force_relay),
                        rev_target=rev_target,
                        rev_peer_ip=rev_peer,
                        on_progress=_prog,
                        session_key=alias,
                        target_meta={"alias": alias, "machine_id": dm.get("machine_id") or "", "rd_id": dm.get("rd_id") or "", "lan_ips": lan_list, "public_ip": dm.get("public_ip") or "", "hostname": dm.get("hostname") or ""},
                    )
                    if r.get("ok") and rev_target and r.get("target") == rev_target:
                        used_bridge = True
                    if not r.get("ok"):
                        return r
                    _prog(100, "远程桌面已启动")
                    return {**r, "alias": alias, "kind": "toolbox-mac-ssh"}
                if isinstance(dm, dict) and dm.get("error"):
                    return {"ok": False, "error": dm.get("error")}
            if "MAC_RDID=" in raw_m:
                m_id = re.search(r"MAC_RDID=(\d{6,})", raw_m)
                m_pub = re.search(r"PUB=(\d+\.\d+\.\d+\.\d+)", raw_m)
                m_lans = re.search(r"LANS=(.*)$", raw_m)
                if m_id:
                    rd_id = m_id.group(1)
                    pub_ip = m_pub.group(1) if m_pub else ""
                    threading.Thread(target=_launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_ips = [tok for tok in (m_lans.group(1).split() if m_lans else [])
                               if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18."))]
                    rev_target, rev_peer = "", ""
                    if bridge and my_lan_ips:
                        py_b64 = base64.b64encode(_LINUX_REV_PY.encode("utf-8")).decode("ascii")
                        rev_cmd = (
                            "if command -v python3 >/dev/null 2>&1; then "
                            "nohup python3 -c \"import base64;exec(base64.b64decode('%s'))\" %s %d %s %d </dev/null >/dev/null 2>&1 & "
                            "fi"
                        ) % (py_b64, shlex.quote(",".join(my_lan_ips)), bridge.lan_port, shlex.quote(bridge.token), rdesk.DIRECT_PORT)
                        try:
                            _run(c, rev_cmd, timeout=5)
                            if bridge.wait_ready(1.5):
                                rev_target, rev_peer = bridge.target, bridge.peer_ip
                        except Exception:                    # noqa: BLE001
                            pass
                    _lb_m2 = rdesk.check_outbound_loopback(target_meta={"rd_id": rd_id, "lan_ips": lan_ips})
                    if _lb_m2 is not None:
                        return _lb_m2
                    r = rdesk.connect_peer(
                        rd_id, "", lan_ips=lan_ips, public_ip=pub_ip,
                        force_relay=bool(force_relay), rev_target=rev_target, rev_peer_ip=rev_peer,
                        on_progress=_prog, session_key=alias,
                        target_meta={"alias": alias, "rd_id": rd_id, "lan_ips": lan_ips, "public_ip": pub_ip},
                    )
                    if r.get("ok") and rev_target and r.get("target") == rev_target:
                        used_bridge = True
                    if not r.get("ok"):
                        return r
                    _prog(100, "远程桌面已启动")
                    return {**r, "alias": alias, "kind": "mac-rustdesk"}
            _, installed, _ = _run(c, _MAC_APP_FIND, timeout=6)
            return {"ok": False, "need_setup": True, "installed": bool(installed.strip()), "platform": "darwin"}

        # 3) 对端是 Linux SSH 主机：单次 SSH 合并检测图形桌面 + 读取 ID + 注入会话密码 + 拉起反向内网桥（省去多轮往返）
        if not rdesk.available():
            return {"ok": False, "error": "本机未找到内置远程桌面组件"}
        _prog(35, "正在检测 %s 的图形桌面并建立连接…" % alias)
        import secrets
        srv_ip = rdesk.resolve_server_ip()
        sess_pw = secrets.token_urlsafe(14).replace("-", "a").replace("_", "b")
        rev_snippet = ""
        if bridge and my_lan_ips:
            py_b64 = base64.b64encode(_LINUX_REV_PY.encode("utf-8")).decode("ascii")
            rev_snippet = (
                "if command -v python3 >/dev/null 2>&1; then "
                "nohup python3 -c \"import base64;exec(base64.b64decode('%s'))\" %s %d %s %d </dev/null >/dev/null 2>&1 & "
                "fi; "
            ) % (py_b64, shlex.quote(",".join(my_lan_ips)), bridge.lan_port, shlex.quote(bridge.token), rdesk.DIRECT_PORT)
        probe_cmd = (
            "DESK=0; if [ -S /tmp/.X11-unix/X0 ] || [ -S /tmp/.X11-unix/X1 ] || ls /run/user/*/wayland-* >/dev/null 2>&1 "
            "|| pgrep -x 'Xorg|Xwayland|gnome-shell|plasmashell|xfce4-session|cinnamon|mate-session|lxqt-session|lxsession|sway|hyprland|gdm3|gdm|sddm|lightdm' >/dev/null 2>&1; then DESK=1; fi; "
            "if [ \"$DESK\" = \"0\" ]; then echo 'NO_DESKTOP'; exit 0; fi; "
            "if ! command -v rustdesk >/dev/null 2>&1; then echo 'NO_RUSTDESK'; exit 0; fi; "
            "%s"
            "RDID=''; for cf in \"$HOME/.config/rustdesk/RustDesk.toml\" /root/.config/rustdesk/RustDesk.toml; do "
            "  if [ -r \"$cf\" ]; then RDID=$(sed -En \"s/^[[:space:]]*id[[:space:]]*=[[:space:]]*['\\\"]?([0-9]{6,}).*/\\1/p\" \"$cf\" | head -n1); [ -n \"$RDID\" ] && break; fi; "
            "done; "
            "[ -z \"$RDID\" ] && RDID=$(rustdesk --get-id 2>/dev/null | tr -dc '0-9'); "
            "LANS=$(hostname -I 2>/dev/null || true); "
            "PWOK=0; "
            "if [ \"$(id -u)\" = \"0\" ]; then rustdesk --password %s >/dev/null 2>&1 && PWOK=1; "
            "elif sudo -n rustdesk --password %s >/dev/null 2>&1; then PWOK=1; "
            "elif rustdesk --password %s >/dev/null 2>&1; then PWOK=1; fi; "
            "PUB=$(curl -fsS --max-time 0.7 http://%s:%d/myip 2>/dev/null || true); "
            "echo \"RDID=$RDID PUB=$PUB PWOK=$PWOK LANS=$LANS\""
        ) % (rev_snippet, sess_pw, sess_pw, sess_pw, srv_ip, rdesk.RELAY_PORT)
        _c2, out2, _e2 = _run(c, probe_cmd, timeout=14)
        s2 = (out2 or "").strip()
        if "NO_DESKTOP" in s2:
            return {"ok": False, "no_desktop": True, "error": "未检测到远程桌面"}
        if "NO_RUSTDESK" in s2:
            return {"ok": False, "error": "检测到图形桌面环境，但对方尚未安装 RustDesk"}
        if "RDID=" in s2:
            m_id = re.search(r"RDID=(\d{6,})", s2)
            m_pub = re.search(r"PUB=(\d+\.\d+\.\d+\.\d+)", s2)
            m_pwok = re.search(r"PWOK=(\d)", s2)
            m_lans = re.search(r"LANS=(.*)$", s2)
            if m_id:
                rd_id = m_id.group(1)
                pub_ip = m_pub.group(1) if m_pub else ""
                rd_pw = sess_pw if (m_pwok and m_pwok.group(1) == "1") else ""
                # 异步拉起远端 Linux 码境悬浮控制栏并隐藏 RustDesk 原生 --cm 弹窗（零额外连接延迟）
                threading.Thread(target=_launch_linux_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                lan_ips = []
                if m_lans:
                    for tok in m_lans.group(1).split():
                        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18.", "172.17.")):
                            lan_ips.append(tok)
                rev_target, rev_peer = "", ""
                if bridge:
                    _prog(70, "正在探测内网直连 / P2P 通道…")
                    if bridge.wait_ready(1.5):
                        rev_target, rev_peer = bridge.target, bridge.peer_ip
                _lb_l = rdesk.check_outbound_loopback(target_meta={"rd_id": rd_id, "lan_ips": lan_ips})
                if _lb_l is not None:
                    return _lb_l
                r = rdesk.connect_peer(
                    rd_id, rd_pw, lan_ips=lan_ips, public_ip=pub_ip,
                    force_relay=bool(force_relay), rev_target=rev_target, rev_peer_ip=rev_peer,
                    on_progress=_prog, session_key=alias,
                    target_meta={"alias": alias, "rd_id": rd_id, "lan_ips": lan_ips, "public_ip": pub_ip},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "linux"}
        return {"ok": False, "error": "未能读取对端 RustDesk ID，请确认 RustDesk 服务正在运行"}
    except Exception as e:                                   # noqa: BLE001
        drop_exec(alias)
        _drop(alias)
        _WIN_AGENT_CACHE.pop(alias, None)
        return {"ok": False, "error": "连接主机“%s”失败：%s" % (alias, e)}
    finally:
        if bridge is not None and not used_bridge:
            bridge.close()


_MAC_APP_FIND = """
for app in "$HOME/Applications/MajingToolbox.app" /Applications/MajingToolbox.app; do
    if [ -x "$app/Contents/MacOS/MajingToolbox" ]; then
        printf '%s\\n' "$app"
        break
    fi
done
"""

_MAC_INSTALL = """
set -eu
umask 077
dest="$HOME/Applications/MajingToolbox.app"
mkdir -p "$HOME/Applications"
stage=$(/usr/bin/mktemp -d "$HOME/Applications/.coderbox-install.XXXXXXXX")
mounted=
cleanup() {
    if [ -n "$mounted" ]; then
        /usr/bin/hdiutil detach "$stage/mount" -quiet || return
    fi
    /bin/rm -f "$stage/setup.dmg"
    /bin/rmdir "$stage/mount" "$stage" 2>/dev/null || true
}
trap cleanup EXIT
/usr/bin/curl --proto '=https' -fLsS --connect-timeout 15 --max-time 220 -o "$stage/setup.dmg" "$1"
printf '%s  %s\\n' "$2" "$stage/setup.dmg" | /usr/bin/shasum -a 256 -c - >&2
mkdir "$stage/mount"
/usr/bin/hdiutil attach "$stage/setup.dmg" -readonly -nobrowse -quiet -mountpoint "$stage/mount"
mounted=yes
app="$stage/mount/MajingToolbox.app"
test -x "$app/Contents/MacOS/MajingToolbox"
/usr/bin/ditto "$app" "$stage/MajingToolbox.app"
if [ ! -e "$dest" ]; then
    /bin/mv "$stage/MajingToolbox.app" "$dest"
fi
test -x "$dest/Contents/MacOS/MajingToolbox"
"""


def _setup_remote_mac(c, alias, emit):
    from majing.core import updater

    try:
        emit(12, "正在检查远端 Mac 的桌面会话…")
        rc, out, err = _run(c, '/bin/launchctl print "gui/$(/usr/bin/id -u)" >/dev/null', timeout=8)
        if rc:
            return {"ok": False, "error": "请先在远端 Mac 登录同一个 macOS 用户的图形桌面。"}
        _, app, _ = _run(c, _MAC_APP_FIND, timeout=8)
        app = app.strip()
        if not app:
            rc, arch, err = _run(c, "/usr/bin/uname -m", timeout=8)
            if rc or arch.strip() not in ("arm64", "x86_64"):
                return {"ok": False, "error": "无法识别远端 Mac 的架构。"}
            release = updater.mac_release(arch=arch.strip(), require_digest=True)
            if not release:
                return {"ok": False, "error": "当前架构的 macOS 安装包尚未发布。"}
            emit(30, "正在远端 Mac 下载并校验安装包…")
            cmd = "/bin/bash -c %s coderbox-install %s %s" % (
                shlex.quote(_MAC_INSTALL), shlex.quote(release["url"]), shlex.quote(release["sha256"]))
            rc, out, err = _run(c, cmd, timeout=300)
            if rc:
                return {"ok": False, "error": "远端 Mac 安装失败：" + (err.strip()[-260:] or str(rc))}
            _, app, _ = _run(c, _MAC_APP_FIND, timeout=8)
            app = app.strip()
        if not app:
            return {"ok": False, "error": "远端 Mac 安装后未找到工具箱。"}
        emit(85, "正在远端桌面会话启动工具箱…")
        cmd = '/bin/launchctl asuser "$(/usr/bin/id -u)" /usr/bin/open -gj -a %s --args --autostart' % shlex.quote(app)
        rc, out, err = _run(c, cmd, timeout=15)
        if rc:
            return {"ok": False, "error": "无法在远端桌面启动工具箱：" + (err.strip()[-200:] or str(rc))}
        cmd = 'test -s "$HOME/Library/Application Support/MajingToolbox/rdesk_local.json"'
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            rc, _, _ = _run(c, cmd, timeout=5)
            if not rc:
                emit(96, "工具箱已就绪，正在打开远程桌面…")
                result = open_remote_desktop(alias)
                if not result.get("need_setup"):
                    return result
            time.sleep(0.7)
        return {"ok": False, "error": "远端工具箱未就绪。请在远端 Mac 检查是否有首次启动的系统确认。"}
    except Exception as exc:
        return {"ok": False, "error": "远端 Mac 安装或启动失败：%s" % exc}


def setup_remote_desktop(alias, on_progress=None):
    """在远程 Windows 主机上部署「码境轻量远控组件」（无需安装完整工具箱，含精简远控后台与右下角控制浮窗）并自动连接；
    macOS 主机沿用原有工具箱安装启动逻辑。"""
    def emit(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    emit(2, "正在连接远端主机…")
    try:
        c = exec_client(alias)
        remote_os = detect_os(c)
    except Exception as e:
        drop_exec(alias)
        return {"ok": False, "error": "连不上主机“%s”：%s" % (alias, e)}

    if remote_os == "Darwin":
        return _setup_remote_mac(c, alias, emit)
    if remote_os != "Windows" and not remote_os.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
        return {"ok": False, "error": "仅支持为 Windows 与 macOS 主机自动部署远控组件。"}

    dep = _deploy_win_agent(c, alias, emit)
    if not dep.get("ok"):
        return dep

    emit(96, "码境轻量远控组件已就绪，正在打开远程桌面…")
    return open_remote_desktop(alias, _allow_auto_wake=False)


def setup_key_all(progress=None):
    """给所有已配置的主机配同一把密钥。主机没密码又连不上的会跳过。返回 [{alias, ok, error}]。"""
    st = ensure_key()
    out = []
    hosts = list_hosts()
    for i, h in enumerate(hosts):
        if progress:
            progress(i, len(hosts), h["alias"])
        r = setup_key_for(h["alias"])
        out.append({"alias": h["alias"], "ok": r["ok"], "error": r.get("error", "")})
    return {"key": st, "results": out}


# ------------------------------------------------------------------ SFTP
_POOL = {}
_ALOCKS = {}                              # alias -> RLock：同一台主机同一时刻只建一条连接（文件页/GPU 采样/终端同时要连时，后来的等着复用，别一起去敲中转的门）


def _alias_lock(alias):
    with _LOCK:
        return _ALOCKS.setdefault(alias, threading.RLock())


def _drop(alias):
    with _LOCK:
        ent = _POOL.pop(alias, None)
    if ent:
        try:
            ent[0].close()
        except Exception:
            pass


_EXEC = {}                                # 只跑命令的长连接（不开 SFTP）：有的服务器（容器里的 sshd）没装 sftp 子系统，open_sftp 会报 “EOF during negotiation”，但命令照样能跑


def exec_client(alias):
    """只用来跑命令的连接（GPU 采样等）。优先复用文件页的长连接，没有就自己连一条，不开 SFTP。"""
    with _LOCK:
        ent = _POOL.get(alias)
        if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
            return ent[0]
        c = _EXEC.get(alias)
        if c and c.get_transport() and c.get_transport().is_active():
            return c
    with _alias_lock(alias):
        with _LOCK:
            ent = _POOL.get(alias)
            if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                return ent[0]
            c = _EXEC.get(alias)
            if c and c.get_transport() and c.get_transport().is_active():
                return c
        c, _ = connect(_params(alias))
        with _LOCK:
            _EXEC[alias] = c
        return c


_PYPATH = {}  # alias -> (时间, [路径…])：远端 python 的 sys.path，给编辑器“跳到第三方库源码”找包用


def py_paths(alias, refresh=False):
    """远端 Python 的模块搜索路径（只读一次，缓存 10 分钟）。语义分析在本机做，这里只是问一句“你的包都装在哪”。"""
    ent = _PYPATH.get(alias)
    if ent and not refresh and time.time() - ent[0] < 600:
        return {"ok": True, "paths": ent[1]}
    try:
        c = exec_client(alias)
        # -lic：登录 + 交互，才会读 .bashrc 里的 conda 初始化；输出里可能混着欢迎语，只认以 [ 开头的最后一行
        cmd = ("bash -lic 'for p in python3 python; do command -v $p >/dev/null 2>&1 && "
               "{ $p -c \"import sys,json;print(json.dumps([x for x in sys.path if x]))\"; break; }; done' 2>/dev/null")
        _, out, _ = _run(c, cmd, 20)
        paths = []
        for ln in reversed(out.splitlines()):
            ln = ln.strip()
            if ln.startswith("["):
                try:
                    paths = [x for x in json.loads(ln) if isinstance(x, str) and x.startswith("/")]
                except ValueError:
                    paths = []
                break
        _PYPATH[alias] = (time.time(), paths)
        return {"ok": True, "paths": paths}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "paths": []}


def drop_exec(alias):
    with _LOCK:
        c = _EXEC.pop(alias, None)
    if c:
        try:
            c.close()
        except Exception:                 # noqa: BLE001
            pass


_AUTOFIX = {}                             # alias -> {t, running, ok, error}：自动修复 SFTP 的记录


def _emit_sftp(alias, pct, text, done=False):
    cb = on_sftp_progress
    if cb:
        try:
            cb(alias, {"pct": int(pct), "text": str(text), "done": bool(done)})
        except Exception:                                        # noqa: BLE001
            pass


def _auto_fix_sftp(alias, client=None):
    """发现服务器没有 SFTP 就自动修（不弹提示、不用点按钮）。同一台 10 分钟内只自动试一次，免得反复改配置。返回 True=刚修好。
    client：手上已经连好的那条连接，修复直接用它，不再另起一条（再连一次容易撞上同一个偶发的断连）。"""
    now = time.time()
    with _LOCK:
        st = _AUTOFIX.get(alias)
        if st and (st["running"] or now - st["t"] < 600):
            return False
        st = _AUTOFIX[alias] = {"t": now, "running": True, "ok": None, "error": ""}
    log.info("%s 没有 SFTP，自动修复", alias)
    _emit_sftp(alias, 15, "正在检测文件服务（SFTP）…")
    try:
        r = fix_sftp(alias, client)
    except Exception as e:                                       # noqa: BLE001
        r = {"ok": False, "error": str(e)}
    with _LOCK:
        st.update(running=False, ok=bool(r.get("ok")), error=r.get("error", ""), conn=bool(r.get("conn")), t=time.time())
        if r.get("conn"):                                        # 是连接出的问题，不是服务器没 SFTP：别占掉 10 分钟的“只试一次”额度
            _AUTOFIX.pop(alias, None)
    if not r.get("ok"):
        log.warning("%s 自动修复 SFTP 没成功：%s", alias, r.get("error"))
        _emit_sftp(alias, 0, "", done=True)
    return bool(r.get("ok"))


def _alive(c):
    """连接是不是真的还能用（transport 显示活着不算数：中转掐掉后还要等一会儿才发现）：跑一条最简单的命令。"""
    try:
        t = c.get_transport()
        if t is None or not t.is_active():
            return False
        code, _, _ = _run(c, "echo 1", 8)
        return code == 0
    except Exception:                                            # noqa: BLE001
        return False


def _session(alias):
    """浏览用的长连接（断了自动重连）。返回 (client, sftp)。"""
    with _LOCK:
        ent = _POOL.get(alias)
        if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
            return ent
    with _alias_lock(alias):
        with _LOCK:
            ent = _POOL.get(alias)
            if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                return ent                                       # 排队期间别的线程已经连好了
        return _open_session(alias)


_CHAN_MAX = 2                                                    # 每条连接最多缓存多少条空闲的 SFTP 通道
_CHAN_LIVE = 4                                                   # 每条连接同时最多借出多少条（sshd 默认 MaxSessions=10，终端/监控/共享也要占会话，别占满）


@contextlib.contextmanager
def _lease(alias):
    """借一条独立的 SFTP 通道来做一件事（返回 (client, sftp)），做完放回池子。
    paramiko 的 SFTPClient 不能被多个线程同时用（各线程抢读应答包，抢不到的永远等），而 VS Code 工作台一次会并发很多请求；
    所以同一条 SSH 连接上开多条通道，每个操作独占一条。"""
    c, _base = _session(alias)
    with _LOCK:
        sem = c.__dict__.setdefault("_tb_sem", threading.BoundedSemaphore(_CHAN_LIVE))
    if not sem.acquire(timeout=120):
        raise TimeoutError("文件操作排队太久，请稍后再试。")
    try:
        with _LOCK:
            free = c.__dict__.setdefault("_tb_free", [])
            s = free.pop() if free else None
        if s is None:
            s = c.open_sftp()
        try:
            yield c, s
        except BaseException:
            ch = getattr(s, "sock", None)
            tr = c.get_transport()
            if ch is None or getattr(ch, "closed", True) or tr is None or not tr.is_active():
                _close_quiet(s)                                  # 通道已经坏了，别放回池子
            else:
                _give_back(c, s)
            raise
        else:
            _give_back(c, s)
    finally:
        sem.release()


def _give_back(c, s):
    with _LOCK:
        free = c.__dict__.setdefault("_tb_free", [])
        if len(free) < _CHAN_MAX:
            free.append(s)
            return
    _close_quiet(s)


def _open_session(alias):
    """建连接并开 SFTP。开 SFTP 失败要分清三种情况：连接中途被掐断（重连再试）／偶发失败（同一条连接再试一次）／命令能跑但真的没有 SFTP 服务（自动修）。"""
    # 若已有活跃的命令长连接（_EXEC），先直接借它试开 SFTP 并升级到 _POOL，避免同时连两条被 sshd MaxStartups 限流
    with _LOCK:
        ex_c = _EXEC.get(alias)
    if ex_c is not None and ex_c.get_transport() and ex_c.get_transport().is_active():
        try:
            sftp = ex_c.open_sftp()
            with _LOCK:
                if _EXEC.get(alias) is ex_c:
                    _EXEC.pop(alias, None)
                _POOL[alias] = (ex_c, sftp)
            cb = on_session
            if cb:
                threading.Thread(target=lambda: cb(alias), daemon=True).start()
            return ex_c, sftp
        except Exception:                                        # noqa: BLE001
            pass

    last = None
    for attempt in range(3):
        if attempt > 0:
            _emit_sftp(alias, 20 + attempt * 20, "正在建立文件连接…")
        c, _ = connect(_params(alias), on_better=lambda nc, via: _upgrade(alias, nc))
        try:
            sftp = c.open_sftp()
        except (paramiko.SSHException, EOFError, OSError) as e:
            last = e
            log.info("%s 开 SFTP 失败（第 %d 次）：%s: %s", alias, attempt + 1, type(e).__name__, e)
            if not _alive(c):                                    # 连接本身已经被掐断（中转/代理/防火墙）：不是没有 SFTP，重连再来
                _close_quiet(c)
                time.sleep(0.6 * (attempt + 1))
                continue
            time.sleep(0.6)
            try:
                sftp = c.open_sftp()                             # 连接好好的，可能只是这一次握手偶发失败
            except (paramiko.SSHException, EOFError, OSError):
                fixed = _auto_fix_sftp(alias, c)                 # 命令能跑、SFTP 连开两次都不行：才当作服务器没有 SFTP，自动修
                _close_quiet(c)
                if fixed:
                    with _LOCK:
                        ent = _POOL.get(alias)
                    if ent and ent[0].get_transport() and ent[0].get_transport().is_active():
                        return ent
                    return _session(alias)                       # 修好后 fix_sftp 已经连上并放进池子了
                st = _AUTOFIX.get(alias) or {}
                if st.get("conn"):
                    raise ConnectionError("连接不稳定：%s" % st.get("error"))
                raise NoSftp("这台服务器没有开启 SFTP，自动修复也没成功：%s" % (st.get("error") or last))
        with _LOCK:
            _POOL[alias] = (c, sftp)
        _emit_sftp(alias, 100, "文件服务已就绪", done=True)
        cb = on_session
        if cb:                                                   # 长连接第一次建好：通知上层（自动给这台主机装 VS Code Server 等），不阻塞当前操作
            threading.Thread(target=lambda: cb(alias), daemon=True).start()
        return c, sftp
    _emit_sftp(alias, 0, "", done=True)
    raise ConnectionError("连接在握手中途被断开了（中转、代理或防火墙掐掉了连接），请稍后再试：%s" % last)


def _close_quiet(c):
    try:
        c.close()
    except Exception:                                            # noqa: BLE001
        pass


on_session = None          # 回调 alias：某台主机的长连接新建好了（api 里设置）
on_route = None            # 回调 (alias, {addr, internal, via})：长连接自动换到了优先级更高的地址时通知界面（api 里设置）
on_sftp_progress = None    # 回调 (alias, {pct, text, done})：SFTP 自动配置/重连进度（api 里设置）


def _upgrade(alias, nc):
    """先用公网连上了，内网随后也连通：把浏览用的长连接换成内网这条。旧的等一会儿再关，让正在进行的操作做完。"""
    for _ in range(40):                                      # 等 _session 把先连上的那条放进池子
        with _LOCK:
            ent = _POOL.get(alias)
        if ent:
            break
        time.sleep(0.05)
    else:
        raise ConnectionError("连接已经被丢弃")
    if getattr(ent[0], "tb_prio", 99) <= getattr(nc, "tb_prio", 99):
        raise ConnectionError("没有更优")
    sftp = nc.open_sftp()
    with _LOCK:
        if _POOL.get(alias) is not ent:
            sftp.close()
            raise ConnectionError("连接已经变了")
        _POOL[alias] = (nc, sftp)
    old = ent[0]
    threading.Timer(30, lambda: old.close()).start()
    log.info("已换到优先级更高的地址 %s:%s（%s）", nc.tb_addr["host"], nc.tb_addr["port"], "内网" if nc.tb_internal else "公网")
    info = {"addr": {"host": nc.tb_addr["host"], "port": nc.tb_addr["port"]}, "internal": bool(nc.tb_internal), "via": nc.tb_via}
    _put_status(alias, {**load_status().get(alias, {}), "ok": True, **info})
    cb = on_route
    if cb:
        try:
            cb(alias, info)
        except Exception:                                    # noqa: BLE001
            pass


def _link_targets(sftp, cwd, items):
    """符号链接：列目录给的是链接本身（lstat），只能知道“它是个链接”，要 stat 一下才知道指向文件夹还是文件。
    不处理的话，指向文件夹的链接会被当成文件：图标不对、点开还提示“这是文件夹”。最多解析 300 个，断链保持原样。"""
    out, n = {}, 0
    for a in items:
        if statmod.S_ISLNK(a.st_mode or 0):
            n += 1
            if n > 300:
                break
            try:
                out[a.filename] = sftp.stat(posixpath.join(cwd, a.filename))
            except Exception:                            # noqa: BLE001
                pass
    return out


def fs_list(alias, path=""):
    links = {}
    try:
        try:
            with _lease(alias) as (cli, sftp):
                cwd = sftp.normalize(path or ".")
                items = sftp.listdir_attr(cwd)
                links = _link_targets(sftp, cwd, items)
        except (OSError, EOFError, paramiko.SSHException):
            _drop(alias)
            with _lease(alias) as (cli, sftp):
                cwd = sftp.normalize(path or ".")
                items = sftp.listdir_attr(cwd)
                links = _link_targets(sftp, cwd, items)
    except NoSftp as e:
        return {"ok": False, "error": str(e), "nosftp": True}
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})       # 连不上就把这台主机的状态点同步成失败
        return {"ok": False, "error": str(e), "conn": True}
    except PermissionError:
        return {"ok": False, "error": "没有权限打开这个目录。"}
    except FileNotFoundError:
        return {"ok": False, "error": "目录不存在。"}
    except Exception as e:
        return {"ok": False, "error": "读取目录失败：%s" % e}
    ents = []
    for a in items:
        if _SAVE_TMP.match(a.filename):                  # 保存时的临时文件，一闪而过，不显示
            continue
        t = links.get(a.filename) or a                   # 符号链接用目标的信息（是不是文件夹、大小、时间）
        e = {"name": a.filename, "dir": statmod.S_ISDIR(t.st_mode or 0), "size": t.st_size or 0, "mtime": t.st_mtime or 0}
        if statmod.S_ISLNK(a.st_mode or 0):
            e["link"] = True
        ents.append(e)
    ents.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    ta = getattr(cli, "tb_addr", None)
    return {"ok": True, "path": cwd, "entries": ents, "addr": {"host": ta["host"], "port": ta["port"]} if ta else None, "internal": bool(getattr(cli, "tb_internal", False)), "via": getattr(cli, "tb_via", None)}      # addr：实际连上的地址（内网超时会自动换公网）


def fs_mkdir(alias, parent, name):
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return {"ok": False, "error": "文件夹名不合法。"}
    try:
        with _lease(alias) as (_c, sftp):
            sftp.mkdir(posixpath.join(parent, name))
    except Exception as e:
        return {"ok": False, "error": "新建失败：%s" % e}
    return {"ok": True}


# ------------------------------------------------------------------ 远程文件操作（重命名 / 删除 / 复制 / 移动）
def _fs_op(alias, fn):
    """跑一个文件操作；连不上就把主机状态点同步成失败。fn(sftp, client) 返回要带回前端的字段。每次借用独立的 SFTP 通道（可并发）。"""
    try:
        for attempt in (0, 1):
            try:
                with _lease(alias) as (c, sftp):
                    extra = fn(sftp, c)
                break
            except (EOFError, paramiko.SSHException, OSError) as e:            # 长连接断了：重连再试一次
                if attempt or (isinstance(e, OSError) and not isinstance(e, EOFError) and str(e) != "Socket is closed"):
                    raise
                _drop(alias)
        return {"ok": True, **(extra or {})}
    except NoSftp as e:
        return {"ok": False, "error": str(e), "nosftp": True}
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})
        return {"ok": False, "error": str(e), "conn": True}
    except PermissionError:
        return {"ok": False, "error": "没有权限。"}
    except FileNotFoundError:
        return {"ok": False, "error": "文件不存在（可能已被改动，刷新看看）。"}
    except Exception as e:
        return {"ok": False, "error": "操作失败：%s" % e}


def _bad_name(n):
    return not n or "/" in n or "\\" in n or n in (".", "..")


def _rm_rf(sftp, p):
    st = sftp.lstat(p)
    if statmod.S_ISDIR(st.st_mode or 0):
        for a in sftp.listdir_attr(p):
            _rm_rf(sftp, posixpath.join(p, a.filename))
        sftp.rmdir(p)
    else:
        sftp.remove(p)


def _cp_sftp(sftp, src, dst):
    """经过本机中转的复制（对方是 Windows 等没有 cp 命令时用）。"""
    st = sftp.stat(src)
    if statmod.S_ISDIR(st.st_mode or 0):
        sftp.mkdir(dst)
        for a in sftp.listdir_attr(src):
            _cp_sftp(sftp, posixpath.join(src, a.filename), posixpath.join(dst, a.filename))
    else:
        with sftp.open(src, "rb") as fi, sftp.open(dst, "wb") as fo:
            fo.set_pipelined(True)
            n = 0
            while True:
                b = fi.read(262144)
                if not b:
                    break
                fo.write(b)
                n += len(b)
        if (sftp.stat(dst).st_size or 0) != n:               # 磁盘满之类的写入错误在管道模式下不会抛出来
            raise OSError("复制 %s 没写完整，对方磁盘可能满了。" % posixpath.basename(src))


def fs_rename(alias, parent, old, new):
    new = (new or "").strip()
    if _bad_name(new) or _bad_name(old):
        return {"ok": False, "error": "名字不合法。"}

    def go(sftp, c):
        dst = posixpath.join(parent, new)
        if new != old and _remote_exists(sftp, dst):
            raise ValueError("已经有同名的文件或文件夹了。")
        sftp.rename(posixpath.join(parent, old), dst)
    r = _fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败：已经有同名"):
        r["error"] = "已经有同名的文件或文件夹了。"
    return r


def fs_delete(alias, parent, names):
    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            _rm_rf(sftp, posixpath.join(parent, n))
        return {"count": len(names)}
    return _fs_op(alias, go)


TRASH_LIMIT = 100 * 1024 * 1024          # 100MB 以内进垃圾目录（可撤销），超过的要用户确认后永久删除
_TRASH_WALK_MAX = 20000                  # 量大小时最多看这么多个条目，再多就当“大”处理


def _tree_size(sftp, p, acc):
    """递归量 p 的总大小，累计到 acc[0]（条目数 acc[1]）；超过上限就提前返回。不跟随符号链接。"""
    st = sftp.lstat(p)
    acc[1] += 1
    if statmod.S_ISDIR(st.st_mode or 0):
        for a in sftp.listdir_attr(p):
            if acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX:
                return
            _tree_size(sftp, posixpath.join(p, a.filename), acc)
    elif not statmod.S_ISLNK(st.st_mode or 0):
        acc[0] += st.st_size or 0


def _mkdirs(sftp, p):
    """mkdir -p（sftp 没有自带的）。"""
    if p in ("", "/"):
        return
    try:
        sftp.stat(p)
        return
    except IOError:
        pass
    _mkdirs(sftp, posixpath.dirname(p.rstrip("/")))
    try:
        sftp.mkdir(p)
    except IOError:
        sftp.stat(p)                    # 并发创建了也算成功；真失败这里会抛


def _trash_dirs(sftp):
    """对方机器上的垃圾目录（~/.local/share/Trash 的 files / info，和桌面系统的回收站同一套格式）。没有就建出来。"""
    home = sftp.normalize(".")
    base = posixpath.join(home, ".local", "share", "Trash")
    files, info = posixpath.join(base, "files"), posixpath.join(base, "info")
    _mkdirs(sftp, files)
    _mkdirs(sftp, info)
    return files, info


def _quote_path(p):
    from urllib.parse import quote
    return quote(p, safe="/")


def fs_trash(alias, parent, names):
    """删除：100MB 以内的移进对方机器的垃圾目录（可用 fs_restore 恢复），超过的什么都不做、返回 big=True 让前端确认后走 fs_delete。"""
    import shlex

    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
        acc = [0, 0]
        for n in names:
            _tree_size(sftp, posixpath.join(parent, n), acc)
            if acc[0] > TRASH_LIMIT or acc[1] > _TRASH_WALK_MAX:
                log.info("删除 %s：超过 100MB（或条目太多），需要确认后永久删除", names)
                return {"big": True, "count": 0}
        files, info = _trash_dirs(sftp)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        pairs = []
        for n in names:
            src = posixpath.join(parent, n)
            dst = _unique_remote(sftp, posixpath.join(files, n))
            try:
                sftp.rename(src, dst)
            except IOError:                                 # 跨磁盘/分区 rename 不了：用对方的 mv
                code, _, err = _run(c, "mv -- %s %s" % (shlex.quote(src), shlex.quote(dst)), 600)
                if code != 0:
                    raise IOError("无法移到垃圾目录：%s" % (err or "").strip()[:120])
            try:
                with sftp.open(posixpath.join(info, posixpath.basename(dst) + ".trashinfo"), "w") as f:
                    f.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n" % (_quote_path(src), stamp))
            except Exception as e:                          # noqa: BLE001  信息文件写不了不影响恢复
                log.info("写 trashinfo 失败：%s", e)
            pairs.append([src, dst])
        return {"count": len(pairs), "pairs": pairs, "big": False}
    return _fs_op(alias, go)


def fs_restore(alias, pairs):
    """把 fs_trash 移走的东西放回原处（原位置被占了就自动加序号）。pairs 是 fs_trash 返回的 [原路径, 垃圾目录里的路径]。"""
    def go(sftp, c):
        out = []
        for orig, trashed in pairs:
            dst = _unique_remote(sftp, orig)
            sftp.rename(trashed, dst)
            try:
                sftp.remove(posixpath.join(posixpath.dirname(posixpath.dirname(trashed)), "info", posixpath.basename(trashed) + ".trashinfo"))
            except Exception:                               # noqa: BLE001
                pass
            out.append(dst)
        return {"count": len(out)}
    return _fs_op(alias, go)


def fs_move(alias, parent, names, dest):
    """把 parent 里的 names 移到 dest 目录里（同名自动加序号，不覆盖）。"""
    def go(sftp, c):
        d = sftp.normalize(dest)
        pairs = []
        for n in names:
            src = posixpath.join(parent, n)
            if _bad_name(n) or src == d or d.startswith(src.rstrip("/") + "/"):
                raise ValueError("不能把文件夹移到它自己里面。")
            if posixpath.dirname(src) == d:
                continue
            dst = _unique_remote(sftp, posixpath.join(d, n))
            sftp.rename(src, dst)
            pairs.append([src, dst])
        return {"count": len(pairs), "pairs": pairs}            # pairs：实际的 原路径→新路径，撤销时按它们原路退回
    return _fs_op(alias, go)


def fs_copy(alias, src_dir, names, dest):
    """把 src_dir 里的 names 复制到 dest 目录里（同名自动加序号）。优先用对方的 cp（不占本机网速），不行再经本机中转。"""
    import shlex

    def go(sftp, c):
        d = sftp.normalize(dest)
        created = []
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            src = posixpath.join(src_dir, n)
            if d.startswith(src.rstrip("/") + "/"):
                raise ValueError("不能把文件夹复制到它自己里面。")
            dst = _unique_remote(sftp, posixpath.join(d, n))
            ok = False
            try:
                code, _, _ = _run(c, "cp -a -- %s %s" % (shlex.quote(src), shlex.quote(dst)), 600)
                ok = code == 0
            except Exception:
                ok = False
            if not ok:
                if _remote_exists(sftp, dst):
                    try:
                        _rm_rf(sftp, dst)           # 清掉 cp 失败时留下的半成品
                    except Exception:
                        pass
                _cp_sftp(sftp, src, dst)
            created.append(dst)
        return {"count": len(names), "created": created}        # created：新生成的副本路径，撤销就是删掉它们
    return _fs_op(alias, go)


def fs_move_paths(alias, pairs):
    """按完整路径移动：[[from, to], ...]。目标已存在就自动加序号，不覆盖。撤销移动/重命名用。返回实际落点 pairs。"""
    def go(sftp, c):
        out = []
        for a, b in pairs:
            dst = _unique_remote(sftp, b)
            sftp.rename(a, dst)
            out.append([a, dst])
        return {"count": len(out), "pairs": out}
    return _fs_op(alias, go)


def fs_rm_paths(alias, paths):
    """按完整路径递归删除。撤销“复制”用（删掉当时生成的副本）。"""
    def go(sftp, c):
        for p in paths:
            _rm_rf(sftp, p)
        return {"count": len(paths)}
    return _fs_op(alias, go)


# ------------------------------------------------------------------ 压缩 / 解压（在对方机器上做，不经过本机）
_PY_UNZIP = r'''
import os, shutil, sys, time, zipfile
arc, dest, skip = sys.argv[1], sys.argv[2], sys.argv[3] == "1"

def fix(info):
    n = info.filename
    if info.flag_bits & 0x800:
        return n
    try:
        raw = n.encode("cp437")
    except UnicodeEncodeError:
        return n
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return n

root = os.path.realpath(dest)
with zipfile.ZipFile(arc) as z:
    for info in z.infolist():
        name = fix(info).replace("\\", "/").lstrip("/")
        target = os.path.realpath(os.path.join(dest, name))
        if target != root and not target.startswith(root + os.sep):
            continue
        if name.endswith("/"):
            os.makedirs(target, exist_ok=True)
            continue
        if skip and os.path.lexists(target):
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with z.open(info) as s, open(target, "wb") as o:
            shutil.copyfileobj(s, o)
        mode = (info.external_attr >> 16) & 0o777
        if mode:
            os.chmod(target, mode)
        try:
            t = time.mktime(info.date_time + (0, 0, -1))
            os.utime(target, (t, t))
        except Exception:
            pass
'''

_PY_ZIP = r'''
import os, sys, zipfile
out, names = sys.argv[1], sys.argv[2:]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
    for n in names:
        if os.path.isdir(n) and not os.path.islink(n):
            z.write(n, n.rstrip("/") + "/")
            for d, ds, fs in os.walk(n):
                for x in ds:
                    p = os.path.join(d, x)
                    if not os.path.islink(p):
                        z.write(p, p + "/")
                for x in fs:
                    z.write(os.path.join(d, x))
        else:
            z.write(n)
'''

_ARC_EXT = [(".tar.gz", "tar"), (".tgz", "tar"), (".tar.bz2", "tar"), (".tbz2", "tar"), (".tar.xz", "tar"), (".txz", "tar"), (".tar.zst", "tar"), (".tar.lz", "tar"),
            (".tar", "tar"), (".zip", "zip"), (".jar", "zip"), (".7z", "7z"), (".rar", "rar"), (".gz", "gz"), (".bz2", "bz2"), (".xz", "xz")]


def _arc_kind(name):
    low = name.lower()
    for ext, kind in _ARC_EXT:
        if low.endswith(ext):
            return kind, name[:-len(ext)] or name
    return None, name


def _run_long(c, cmd, timeout=3600, cap=0):
    """跑一条可能很久的命令（压缩/解压大文件）：边跑边把输出读走，免得缓冲区塞满卡住。返回 (退出码, 标准输出, 错误输出)。
    输出太长时默认只留最后 30KB（给提示用）；cap>0 表示要完整输出（搜索），最多收 cap 字节，超出就停。"""
    chan = c.get_transport().open_session()
    chan.exec_command(cmd)
    out, err = bytearray(), bytearray()
    t0 = time.time()
    while True:
        got = False
        while chan.recv_ready():
            out += chan.recv(65536)
            got = True
        while chan.recv_stderr_ready():
            err += chan.recv_stderr(65536)
            got = True
        if cap:
            if len(out) > cap:
                chan.close()
                break
        elif len(out) > 60000:
            del out[:-30000]
        if len(err) > 60000:
            del err[:-30000]
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            break
        if time.time() - t0 > timeout:
            chan.close()
            raise TimeoutError("操作超时（%d 分钟）。" % (timeout // 60))
        if not got:
            time.sleep(0.1)
    return chan.recv_exit_status(), out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _extract_script(kind, arc, dest, here):
    import shlex
    q = shlex.quote
    A, D = q(arc), q(dest)
    stem = q(posixpath.join(dest, _arc_kind(posixpath.basename(arc))[1]))
    if kind == "zip":
        return ("if command -v python3 >/dev/null 2>&1; then python3 -c %s %s %s %s; "
                "elif command -v unzip >/dev/null 2>&1; then unzip -q -n %s -d %s; "
                "elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; "
                "elif command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; "
                "else echo '服务器上没有可用的解压工具（python3 / unzip / 7z）' >&2; exit 127; fi"
                % (q(_PY_UNZIP), A, D, "1" if here else "0", A, D, A, D, D, A))
    if kind == "tar":
        if here:
            return "tar --skip-old-files -xf %s -C %s 2>/dev/null || tar -xkf %s -C %s" % (A, D, A, D)
        return "tar -xf %s -C %s" % (A, D)
    if kind == "7z":
        return ("if command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; elif command -v 7za >/dev/null 2>&1; then 7za x -y -aos -o%s %s >/dev/null; "
                "elif command -v 7zr >/dev/null 2>&1; then 7zr x -y -aos -o%s %s >/dev/null; elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; "
                "else echo '服务器上没有 7z（可以先 apt install p7zip-full）' >&2; exit 127; fi" % (D, A, D, A, D, A, A, D))
    if kind == "rar":
        return ("if command -v unrar >/dev/null 2>&1; then unrar x -y -o- %s %s/; elif command -v 7z >/dev/null 2>&1; then 7z x -y -aos -o%s %s >/dev/null; "
                "elif command -v bsdtar >/dev/null 2>&1; then bsdtar -xf %s -C %s; else echo '服务器上没有 unrar 或 7z' >&2; exit 127; fi" % (A, D, D, A, A, D))
    tool = {"gz": "gzip", "bz2": "bzip2", "xz": "xz"}[kind]
    return "%s -dc %s > %s" % (tool, A, stem) if not here else "[ -e %s ] && echo '同名文件已存在，没有覆盖' >&2 && exit 1; %s -dc %s > %s" % (stem, tool, A, stem)


def fs_extract(alias, parent, names, here=False):
    """解压 parent 里的 names。默认解到和压缩包同名的新文件夹里（重名自动加序号，不会覆盖任何东西）；here=True 解到当前文件夹，已有同名文件跳过不覆盖。
    zip 优先用对方的 python3 解（国内常见的 GBK 文件名压缩包也能解对），没有 python3 再用 unzip/bsdtar/7z。返回 created（新生成的文件夹，撤销就是删掉它们）。"""
    def go(sftp, c):
        created = []
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
            kind, stem = _arc_kind(n)
            if not kind:
                raise ValueError("不支持解压这种文件：%s（支持 zip / tar / tar.gz / tar.bz2 / tar.xz / 7z / rar / gz / bz2 / xz）" % n)
            arc = posixpath.join(parent, n)
            dest = parent if here else _unique_remote(sftp, posixpath.join(parent, stem))
            if not here:
                sftp.mkdir(dest)
            code, out, err = _run_long(c, "sh -c " + _q(_extract_script(kind, arc, dest, here)))
            if code != 0:
                if not here:
                    try:
                        sftp.rmdir(dest)                      # 没解出东西就别留一个空文件夹
                    except Exception:                         # noqa: BLE001
                        pass
                raise ValueError("解压“%s”失败：%s" % (n, (err or out).strip()[-300:] or "退出码 %s" % code))
            if not here:
                created.append(dest)
        return {"count": len(names), "created": created}
    return _fs_op(alias, go)


def _q(s):
    import shlex
    return shlex.quote(s)


def fs_archive(alias, parent, names, kind="zip"):
    """把 parent 里的 names 压缩成一个包放在同一个文件夹里（重名自动加序号）。kind: zip | tgz。返回 created=[包路径]。"""
    def go(sftp, c):
        for n in names:
            if _bad_name(n):
                raise ValueError("名字不合法：%s" % n)
        if len(names) == 1:
            stem = names[0]
            base, ext = posixpath.splitext(stem)
            if base and not stem.startswith(".") and 1 < len(ext) <= 6:
                stem = base
        else:
            stem = posixpath.basename(parent.rstrip("/")) or "压缩包"
        ext = ".zip" if kind == "zip" else ".tar.gz"
        out = _unique_remote(sftp, posixpath.join(parent, stem + ext))
        rel = posixpath.basename(out)
        args = " ".join(_q(n) for n in names)
        if kind == "zip":
            # 优先 python3：它给非 ASCII 文件名打 UTF-8 标志，Windows/macOS 打开中文名才不乱码；Info-ZIP 的 zip 在 POSIX 语言环境下不打标志（要加 -UN=UTF8）
            cmd = ("cd %s && if command -v python3 >/dev/null 2>&1; then python3 -c %s %s %s; "
                   "elif command -v zip >/dev/null 2>&1; then zip -UN=UTF8 -rq %s -- %s 2>/dev/null || zip -rq %s -- %s; "
                   "else echo '服务器上没有 python3 或 zip，可以改选“压缩为 tar.gz”' >&2; exit 127; fi") % (_q(parent), _q(_PY_ZIP), _q(rel), args, _q(rel), args, _q(rel), args)
        else:
            cmd = "cd %s && tar -czf %s -- %s" % (_q(parent), _q(rel), args)
        code, o, e = _run_long(c, "sh -c " + _q(cmd))
        if code != 0:
            try:
                sftp.remove(out)                              # 清掉压到一半的半成品
            except Exception:                                 # noqa: BLE001
                pass
            raise ValueError("压缩失败：%s" % ((e or o).strip()[-300:] or "退出码 %s" % code))
        return {"count": len(names), "created": [out]}
    return _fs_op(alias, go)


# ------------------------------------------------------------------ 服务器没开 SFTP：一键修复
# 常见情况：自己编译的 sshd（装在 /usr/local/openssh），配置里 Subsystem 还指着 /usr/lib/openssh/sftp-server，但这个文件根本不存在。
# 命令行、GPU 采样都不受影响（走的是命令通道），只有文件页（SFTP）打不开，报 “EOF during negotiation”。
_FIX_SFTP = r'''
set -u
if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo -n"
  $SUDO true 2>/dev/null || { echo "ERR 需要 root 权限：当前用户不是 root，也不能免密 sudo"; exit 2; }
else
  SUDO=""
fi
PID=$(pgrep -o -x sshd 2>/dev/null)
[ -n "$PID" ] || { echo "ERR 没找到正在运行的 sshd 进程"; exit 2; }
EXE=$(readlink /proc/$PID/exe 2>/dev/null)
case "$(basename "$EXE")" in sshd) ;; *) EXE=$(command -v sshd 2>/dev/null || ls /usr/sbin/sshd /usr/local/sbin/sshd /usr/local/openssh/sbin/sshd 2>/dev/null | head -1);; esac
[ -n "$EXE" ] && [ -x "$EXE" ] || { echo "ERR 找不到 sshd 程序"; exit 2; }
CFG=$(tr '\0' ' ' < /proc/$PID/cmdline 2>/dev/null | sed -n 's/.* -f \([^ ]*\).*/\1/p')
[ -n "$CFG" ] || CFG=/etc/ssh/sshd_config
[ -f "$CFG" ] || { echo "ERR 找不到 sshd 配置文件 $CFG"; exit 2; }
BIN=""
for p in "$(dirname "$(dirname "$EXE")")/libexec/sftp-server" "$(dirname "$(dirname "$EXE")")/libexec/openssh/sftp-server" /usr/lib/openssh/sftp-server /usr/lib/ssh/sftp-server /usr/libexec/openssh/sftp-server /usr/libexec/sftp-server /usr/local/libexec/sftp-server /usr/local/openssh/libexec/sftp-server; do
  if [ -x "$p" ]; then BIN="$p"; break; fi
done
TARGET=${BIN:-internal-sftp}
CUR=$($SUDO "$EXE" -T -f "$CFG" 2>/dev/null | grep -i '^subsystem' | head -1)
CURCMD=$(echo "$CUR" | awk '{print $3}')
if [ -n "$CURCMD" ] && { [ "$CURCMD" = "internal-sftp" ] || [ -x "$CURCMD" ]; }; then
  echo "ERR 服务器的 SFTP 配置没问题（$CUR），问题不在这里，可能是登录 shell 的启动脚本（.bashrc 等）往外输出了内容"; exit 3
fi
TS=$(date +%Y%m%d%H%M%S)
$SUDO cp -p "$CFG" "$CFG.bak-toolbox-$TS" || { echo "ERR 备份配置失败"; exit 2; }
TMP=$(mktemp)
sed -E '/^[[:space:]]*Subsystem[[:space:]]+sftp([[:space:]]|$)/d' "$CFG" | awk -v line="Subsystem\tsftp\t$TARGET" '/^[ \t]*Match[ \t]/ && !done {print line; done=1} {print} END{if(!done) print line}' > "$TMP"
$SUDO sh -c 'cat "$1" > "$2"' _ "$TMP" "$CFG"
rm -f "$TMP"
restore() { $SUDO sh -c 'cat "$1" > "$2"' _ "$CFG.bak-toolbox-$TS" "$CFG"; }
if ! $SUDO "$EXE" -t -f "$CFG" 2>/tmp/.mj_sshd_t; then restore; echo "ERR 改完的配置没通过 sshd -t 检查，已还原：$(head -c 200 /tmp/.mj_sshd_t)"; rm -f /tmp/.mj_sshd_t; exit 4; fi
rm -f /tmp/.mj_sshd_t
if ! $SUDO "$EXE" -T -f "$CFG" 2>/dev/null | grep -i '^subsystem' | grep -q -F "$TARGET"; then restore; echo "ERR 配置里别处（Include 的文件）还有 Subsystem 设置盖住了这一行，已还原，需要手动处理"; exit 4; fi
$SUDO kill -HUP "$PID" 2>/dev/null || { restore; echo "ERR 通知 sshd 重新读取配置失败，已还原"; exit 4; }
sleep 1
kill -0 "$PID" 2>/dev/null || pgrep -x sshd >/dev/null 2>&1 || { echo "ERR sshd 重新读取配置后没起来！请马上去服务器上检查（备份在 $CFG.bak-toolbox-$TS）"; exit 5; }
echo "OK $TARGET $CFG.bak-toolbox-$TS"
'''


class NoSftp(Exception):
    """能连上、能跑命令，但服务器没有可用的 SFTP 服务。"""


def fix_sftp(alias, client=None):
    """诊断并修复服务器的 SFTP：找得到 sftp-server 就指过去，找不到就用 sshd 自带的 internal-sftp（不用装任何包）；
    改之前备份配置，改完用 sshd -t 检查、没通过就还原，然后给 sshd 发 HUP 重新读取配置（已连上的会话不受影响）。需要 root。
    返回里 conn=True 表示是连不上/连接断了，不是服务器的问题。"""
    import shlex
    try:
        _emit_sftp(alias, 25, "正在检查服务器 SFTP 配置…")
        try:
            c = client or exec_client(alias)
        except ConnectionError as e:
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "conn": True, "error": str(e)}
        if not _alive(c):
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "conn": True, "error": "连接中途断开了"}
        sysname = detect_os(c)
        if sysname == "Windows":
            _emit_sftp(alias, 0, "", done=True)
            return {"ok": False, "error": "Windows 主机的 SFTP 要在系统设置里装“OpenSSH 服务器”，这里没法自动修。"}
        _emit_sftp(alias, 45, "正在自动配置 SFTP 文件服务…")
        code, out, err = _run_long(c, "sh -c " + shlex.quote(_FIX_SFTP), 120)
    except Exception as e:                                       # noqa: BLE001
        _emit_sftp(alias, 0, "", done=True)
        return {"ok": False, "error": "修复失败：%s" % e}
    lines = [x.strip() for x in out.splitlines() if x.strip()]
    last = lines[-1] if lines else ""
    if not last.startswith("OK "):
        _emit_sftp(alias, 0, "", done=True)
        return {"ok": False, "error": (last[4:] if last.startswith("ERR ") else (err or out).strip()[-300:] or "没有成功（退出码 %s）" % code)}
    _, target, backup = last.split(None, 2)
    _drop(alias)
    # sshd 收到 HUP 后重新加载可能需要 1~3 秒，这里直接带退避重试建立新 SFTP 连接（不再重入 _session 撞上 _AUTOFIX 锁）
    _emit_sftp(alias, 75, "正在重载 SFTP 服务并验证连接…")
    last_err = None
    for i, wait_s in enumerate((0.4, 0.9, 1.3, 1.8, 2.2)):
        if i > 0:
            time.sleep(wait_s)
            _emit_sftp(alias, min(95, 75 + i * 5), "等待 SFTP 服务就绪…")
        c2 = None
        try:
            c2, _ = connect(_params(alias), on_better=lambda nc, via: _upgrade(alias, nc))
            sftp2 = c2.open_sftp()
            with _LOCK:
                _POOL[alias] = (c2, sftp2)
            cb = on_session
            if cb:
                threading.Thread(target=lambda: cb(alias), daemon=True).start()
            _emit_sftp(alias, 100, "文件服务已就绪", done=True)
            log.info("%s 的 SFTP 已修复：%s（备份 %s）", alias, target, backup)
            how = "指到了已有的 sftp-server（%s）" % target if target != "internal-sftp" else "改用 sshd 自带的 internal-sftp（不需要安装任何东西）"
            return {"ok": True, "text": "已修复：SFTP 服务%s。原配置备份在服务器的 %s。" % (how, backup), "target": target, "backup": backup}
        except Exception as e:                                   # noqa: BLE001
            last_err = e
            if c2 is not None:
                _close_quiet(c2)
    _emit_sftp(alias, 0, "", done=True)
    return {"ok": False, "error": "已经改好配置（%s），但再连一次 SFTP 还是没成功：%s" % (target, last_err), "backup": backup}


# ------------------------------------------------------------------ 在编辑器里打开/保存远程文本文件
EDIT_LIMIT = 5 * 1024 * 1024            # 超过这个大小不在编辑器里打开（大日志请下载或用命令行 less/tail）


def _decode_text(data):
    """返回 (文本, 编码名)。UTF-8（含 BOM）优先；不是 UTF-8 就按 GB18030（国内常见的 GBK 文件）；再不行用 latin-1 保证能显示。"""
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data[3:].decode("utf-8"), "utf-8-sig"
        except UnicodeDecodeError:                           # 有 BOM 但后面不是合法 UTF-8：不能用替换字符凑合，一保存原内容就没了
            return data.decode("latin-1"), "latin-1"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gb18030"), "gb18030"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


READ_CHUNK = 64 * 1024


def fs_read_text(alias, path, progress=None):
    """读远程文本文件。progress(已读字节, 总字节)：分块读取，每块回调一次，给编辑器画进度条。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        if size > EDIT_LIMIT:
            raise ValueError("文件太大（%.1f MB），超过 %d MB 不在编辑器里打开。" % (size / 1048576, EDIT_LIMIT // 1048576))
        parts, got = [], 0
        if progress:
            progress(0, size)
        with sftp.open(path, "rb") as f:
            f.prefetch(size)                                 # 让 SFTP 请求在后台并发拉取，分块读也不慢
            while True:
                chunk = f.read(READ_CHUNK)
                if not chunk:
                    break
                parts.append(chunk)
                got += len(chunk)
                if progress:
                    progress(got, size)
        data = b"".join(parts)
        if b"\x00" in data[:8192]:
            raise ValueError("看起来是二进制文件，不能当文本打开。")
        text, enc = _decode_text(data)
        return {"text": text, "encoding": enc, "size": len(data), "mtime": st.st_mtime or 0, "rev": _rev(st, data)}
    r = _fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


class SaveConflict(Exception):
    """要保存的文件在服务器上已经不是打开时的那一份了。"""


class NeedInplace(Exception):
    """这个文件不能用“临时文件替换”的办法保存（目录不可写、权限/所有者还原不了、改名被拒绝）。"""


_SAVE_TAG = os.urandom(4).hex()          # 临时文件名里的标记：同一次运行里重复保存同一个文件，会覆盖上次可能残留的那份
_SAVE_TMP = re.compile(r"^\..*\.mj-[0-9a-f]{8}\.tmp$")
_SAVE_LOCKS = {}


def _save_lock(alias, path):
    with _LOCK:
        return _SAVE_LOCKS.setdefault((alias, path), threading.Lock())


def _rev(st, data):
    """文件版本号：修改时间 + 大小 + 内容摘要。保存时用它判断服务器上的文件有没有被别人改过。"""
    return "%d:%d:%s" % (st.st_mtime or 0, st.st_size or 0, hashlib.sha1(data).hexdigest())


def _read_all(sftp, path, size):
    with sftp.open(path, "rb") as f:
        if size:
            f.prefetch(size)
        return f.read()


def _check_rev(sftp, path, st, base_rev, data=b""):
    """base_rev："" / None 不检查；"new" 要求文件还不存在；其它是打开时拿到的版本号。
    只是时间变了、内容没变，或者服务器上已经是要保存的内容（上一次存成功了但回应断在路上），都不算冲突。"""
    if not base_rev:
        return
    if base_rev == "new":
        if st is not None:
            raise SaveConflict("已经有同名文件了。")
        return
    if st is None:
        raise SaveConflict("这个文件在服务器上已经被删除或改名了。")
    try:
        mtime, size, digest = base_rev.split(":")
    except ValueError:
        return
    if int(mtime) == (st.st_mtime or 0) and int(size) == (st.st_size or 0):
        return
    known = {(int(size), digest), (len(data), hashlib.sha1(data).hexdigest())}
    now = st.st_size or 0
    if now not in {n for n, _ in known} or (now, hashlib.sha1(_read_all(sftp, path, now)).hexdigest()) not in known:
        raise SaveConflict("这个文件在服务器上被改过了，和你打开时的不一样。")


def _put_verified(sftp, path, data):
    """写完必须核对大小：管道写入时服务器报的错（比如磁盘满）paramiko 不会抛出来，只看返回值会把写坏的文件当成功。"""
    with sftp.open(path, "wb") as f:
        f.set_pipelined(True)
        f.write(data)
    st = sftp.stat(path)
    if (st.st_size or 0) != len(data):
        raise OSError("只写进去 %d / %d 字节，服务器磁盘可能满了或超出配额。" % (st.st_size or 0, len(data)))
    return st


def _replace_via_tmp(sftp, real, st, data):
    """先完整写到同目录的临时文件，核对无误再换上去：中途断线、磁盘满都不会碰到原文件。"""
    tmp = posixpath.join(posixpath.dirname(real), ".%s.mj-%s.tmp" % (posixpath.basename(real)[:200], _SAVE_TAG))
    try:
        try:
            sftp.open(tmp, "wb").close()
        except (EOFError, paramiko.SSHException):
            raise
        except OSError as e:
            raise NeedInplace("目录不可写：%s" % e)
        new = _put_verified(sftp, tmp, data)
        if st is not None:
            if (new.st_uid, new.st_gid) != (st.st_uid, st.st_gid):
                try:
                    sftp.chown(tmp, st.st_uid, st.st_gid)
                except OSError as e:
                    raise NeedInplace("还原不了所有者：%s" % e)
            mode = statmod.S_IMODE(st.st_mode or 0)
            if mode and statmod.S_IMODE(new.st_mode or 0) != mode:      # chown 可能清掉特殊权限位，所以放在它后面
                try:
                    sftp.chmod(tmp, mode)
                except OSError as e:
                    raise NeedInplace("还原不了权限：%s" % e)
        try:
            sftp.posix_rename(tmp, real)
        except (EOFError, paramiko.SSHException):
            raise
        except OSError:                                      # 服务器没有 posix-rename 扩展：普通改名在有些服务器上也能覆盖
            try:
                sftp.rename(tmp, real)
            except OSError as e:
                raise NeedInplace("替换不了：%s" % e)
    except BaseException:
        with contextlib.suppress(Exception):
            sftp.remove(tmp)
        raise


def _write_inplace(sftp, real, st, data):
    """只能原地覆盖时（别人的文件、挂载进容器的单个文件…）：先把旧内容留在本机，写坏了立刻写回去。"""
    old = _read_all(sftp, real, st.st_size) if st is not None else None
    try:
        _put_verified(sftp, real, data)
    except (PermissionError, FileNotFoundError):
        raise
    except Exception as e:
        if old is None:
            raise
        try:
            _put_verified(sftp, real, old)
        except Exception:                                    # noqa: BLE001
            keep = _keep_local(real, old)
            raise OSError("%s 而且原内容也没能写回去，原文件已备份在本机：%s" % (e, keep)) from e
        raise


def _keep_local(real, old):
    d = os.path.join(_data_dir(), "save-backup")
    os.makedirs(d, exist_ok=True)
    keep = os.path.join(d, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", posixpath.basename(real))[:120]))
    with open(keep, "wb") as f:
        f.write(old)
    return keep


def _safe_write(sftp, path, data, base_rev=None):
    """安全地写一个远程文件，返回写完后的 stat。符号链接写到它指向的文件，链接本身保留。"""
    try:
        real = sftp.normalize(path)
    except OSError:
        real = path
    try:
        st = sftp.stat(real)
    except FileNotFoundError:
        st = None
    if st is not None and statmod.S_ISDIR(st.st_mode or 0):
        raise ValueError("这是文件夹。")
    _check_rev(sftp, real, st, base_rev, data)
    # 设备、管道之类不是普通文件的不能替换；st_mode 为 0 = 服务器没给类型，按普通文件算
    special = st is not None and statmod.S_IFMT(st.st_mode or 0) not in (0, statmod.S_IFREG)
    try:
        if special:
            raise NeedInplace("不是普通文件")
        _replace_via_tmp(sftp, real, st, data)
    except NeedInplace as e:
        log.info("保存 %s 改用原地覆盖：%s", real, e)
        _write_inplace(sftp, real, st, data)
    return sftp.stat(real)


def _save_result(r):
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = "保存失败：" + r["error"][len("操作失败："):]
    return r


def fs_write_text(alias, path, text, encoding="utf-8", base_rev=None):
    """编辑器保存。编码沿用打开时识别的那个；base_rev 是打开（或上次保存）时的版本号，对不上就返回 conflict 而不是覆盖。
    新内容用原来的编码存不下时返回 unencodable，绝不拿问号顶替。"""
    enc = encoding if encoding in ("utf-8", "utf-8-sig", "gb18030", "latin-1") else "utf-8"
    try:
        data = text.encode(enc)
    except UnicodeEncodeError as e:
        return {"ok": False, "unencodable": True, "encoding": enc,
                "error": "这个文件是 %s 编码，存不下“%s”这样的字符，还没有保存。" % (enc, text[e.start:e.start + 1].encode("utf-8", "replace").decode("utf-8"))}

    def go(sftp, c):
        try:
            st = _safe_write(sftp, path, data, base_rev)
        except SaveConflict as e:
            return {"ok": False, "conflict": True, "error": str(e)}
        return {"size": len(data), "mtime": st.st_mtime or 0, "rev": _rev(st, data)}
    with _save_lock(alias, path):
        return _save_result(_fs_op(alias, go))


BYTES_LIMIT = 200 * 1024 * 1024         # 工作台（VS Code）按字节读文件的上限；更大的请下载或用命令行


def fs_stat(alias, path):
    """给 VS Code 工作台的文件系统用：是文件还是文件夹、大小、修改时间。"""
    def go(sftp, c):
        st = sftp.stat(path)
        return {"dir": statmod.S_ISDIR(st.st_mode or 0), "size": st.st_size or 0, "mtime": st.st_mtime or 0, "mode": st.st_mode or 0}
    return _fs_op(alias, go)


def fs_read_bytes(alias, path, limit=None):
    """按原始字节读整个文件（base64），不做任何解码，编码交给编辑器去猜。并发预取，千兆内网能跑满。"""
    def go(sftp, c):
        st = sftp.stat(path)
        size = st.st_size or 0
        if statmod.S_ISDIR(st.st_mode or 0):
            raise ValueError("这是文件夹。")
        cap = min(int(limit), BYTES_LIMIT) if limit else BYTES_LIMIT           # 预览按类型给更小的上限（图片/PDF/表格），免得在界面里 base64 一个几百 MB 的文件
        if size > cap:
            raise ValueError("文件太大（%.1f MB），超过 %d MB 不在编辑器里预览，请下载后查看。" % (size / 1048576, cap // 1048576))
        parts = []
        with sftp.open(path, "rb") as f:
            if size:
                f.prefetch(size, max_concurrent_requests=400)
            while True:
                chunk = f.read(262144)
                if not chunk:
                    break
                parts.append(chunk)
        data = b"".join(parts)
        return {"b64": base64.b64encode(data).decode("ascii"), "size": len(data), "mtime": st.st_mtime or 0}
    return _fs_op(alias, go)


def fs_write_bytes(alias, path, b64, create=True, overwrite=True):
    """按原始字节写文件（覆盖时保留原来的权限和所有者）。"""
    def go(sftp, c):
        data = base64.b64decode(b64 or "")
        exists = _remote_exists(sftp, path)
        if exists and not overwrite:
            raise FileExistsError("已经有同名文件了。")
        if not exists and not create:
            raise FileNotFoundError(path)
        st = _safe_write(sftp, path, data)
        return {"size": len(data), "mtime": st.st_mtime or 0}
    with _save_lock(alias, path):
        return _save_result(_fs_op(alias, go))


def fs_rename_path(alias, src, dst, overwrite=False):
    """按完整路径重命名/移动（同一台主机内）。overwrite 为假且目标已存在就报错。"""
    def go(sftp, c):
        if _remote_exists(sftp, dst):
            if not overwrite:
                raise FileExistsError("目标已存在。")
            try:
                sftp.posix_rename(src, dst)
                return {}
            except (IOError, OSError):
                _rm_rf(sftp, dst)
        sftp.rename(src, dst)
    r = _fs_op(alias, go)
    if not r["ok"] and r["error"].startswith("操作失败："):
        r["error"] = r["error"][len("操作失败："):]
    return r


def fs_remove_path(alias, path):
    """删一个文件/文件夹：100MB 以内悄悄移进服务器的回收目录，超过的才永久删除（VS Code 删除前已经问过用户了）。"""
    parent, name = posixpath.split(path.rstrip("/"))
    parent = parent or "/"
    r = fs_trash(alias, parent, [name])
    if r.get("conn") or r.get("nosftp"):
        return r
    if not r.get("ok") or r.get("big"):          # 太大，或者这台主机没法进回收目录（Windows 没有 mv）：直接删
        r = fs_delete(alias, parent, [name])
    return r


_SKIP_DIRS = (".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", ".idea", ".mypy_cache", ".pytest_cache", ".tox", "site-packages")


def _search_prep(alias, root):
    """搜索用：返回 (连接, 去掉前导 / 的根目录)；Windows 主机没有 find/grep，直接报错。"""
    c = exec_client(alias)
    if detect_os(c) == "Windows":
        raise ValueError("这台是 Windows 主机，暂不支持在编辑器里搜索（Linux/macOS 主机可以）。")
    return c


def fs_search_files(alias, root, limit=30000):
    """列出 root 下的文件（相对路径），给 Ctrl+P 找文件用；跳过 .git、node_modules 等。"""
    import shlex
    try:
        c = _search_prep(alias, root)
        prune = " -o ".join("-name %s" % shlex.quote(d) for d in _SKIP_DIRS)
        cmd = "cd %s || exit 9; find . \( %s \) -prune -o -type f -print 2>/dev/null | head -n %d" % (shlex.quote(root), prune, int(limit) + 1)
        code, out, err = _run_long(c, cmd, 120, cap=24 * 1024 * 1024)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        files = [l[2:] if l.startswith("./") else l for l in out.split("\n") if l.strip()]
        return {"ok": True, "files": files[:limit], "limitHit": len(files) > limit}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}


def fs_search_text(alias, root, pattern, regex=False, case=False, word=False, includes=None, excludes=None, limit=3000):
    """在 root 下按内容搜索（grep -rIn）。返回 [{path(相对), line(从 1 起), text}]；每个文件最多 200 处，总共 limit 处。"""
    import shlex
    q = shlex.quote
    try:
        c = _search_prep(alias, root)
        # 先用 find 挑出要搜的文件（跳过 .git/node_modules 等目录和超过 2MB 的文件，按 include/exclude 通配符过滤），再 4 路并行 grep
        prune = " -o ".join("-name %s" % q(x) for x in _SKIP_DIRS)
        flt = ""
        if includes:
            flt += " \( " + " -o ".join("-name %s" % q(g) for g in includes) + " \)"
        for g in (excludes or []):
            flt += " ! -name %s" % q(g)
        gp = ["grep", "-InH", "--color=never", "-m", "200", "--binary-files=without-match", "-E" if regex else "-F"]
        rg = ["\"$RG\"", "--hidden", "-n", "--no-heading", "--with-filename", "--color", "never", "--max-filesize", "2M", "--max-count", "200", "--no-messages"]
        if regex:
            pass
        else:
            rg.append("-F")
        rg.append("-i" if not case else "-s")
        if not case:
            gp.append("-i")
        if word:
            gp.append("-w"); rg.append("-w")
        for dname in _SKIP_DIRS:
            rg += ["-g", q("!" + dname)]
        for g in (includes or []):
            rg += ["-g", q(g)]
        for g in (excludes or []):
            rg += ["-g", q("!" + g)]
        gp += ["-e", q(pattern)]
        rg += ["-e", q(pattern), "."]
        grep_cmd = "find . \( %s \) -prune -o -type f -size -2M%s -print0 2>/dev/null | LC_ALL=C xargs -0 -r -P 4 %s" % (prune, flt, " ".join(gp))
        # 优先用 ripgrep：PATH 里的 rg，或者装过 VS Code Remote 的服务器上自带的那份；都没有就用 find + 并行 grep
        pick = 'RG=$(command -v rg 2>/dev/null || ls -d "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/rg "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/linux-*/rg 2>/dev/null | head -n 1)'
        cmd = "cd %s || exit 9; %s; if [ -n \"$RG\" ]; then %s; else %s; fi 2>/dev/null | head -n %d" % (q(root), pick, " ".join(rg), grep_cmd, int(limit) + 1)
        code, out, err = _run_long(c, cmd, 120, cap=24 * 1024 * 1024)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        res = []
        for ln in out.split("\n"):
            if not ln:
                continue
            a = ln.split(":", 2)
            if len(a) < 3 or not a[1].isdigit():
                continue
            res.append({"path": a[0][2:] if a[0].startswith("./") else a[0], "line": int(a[1]), "text": a[2][:2000]})
        return {"ok": True, "matches": res[:limit], "limitHit": len(res) > limit}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}


def fs_rmdir(alias, path):
    """只删空文件夹。撤销“新建文件夹”用：里面已经放了东西就不删。"""
    def go(sftp, c):
        sftp.rmdir(path)
    r = _fs_op(alias, go)
    if not r["ok"] and not r.get("conn"):
        r["error"] = "这个文件夹里已经有东西了，没有删除。"
    return r


class Cancelled(Exception):
    pass


def _remote_exists(sftp, p):
    try:
        sftp.stat(p)
        return True
    except IOError:
        return False


def _unique_remote(sftp, p):
    if not _remote_exists(sftp, p):
        return p
    base, ext = posixpath.splitext(p)
    k = 2
    while _remote_exists(sftp, "%s (%d)%s" % (base, k, ext)):
        k += 1
    return "%s (%d)%s" % (base, k, ext)


def _unique_local(p, reserved=()):
    if not os.path.lexists(p) and os.path.normcase(p) not in reserved:
        return p
    base, ext = os.path.splitext(p)
    k = 2
    while os.path.exists("%s (%d)%s" % (base, k, ext)):
        k += 1
    return "%s (%d)%s" % (base, k, ext)


class _Meter:
    def __init__(self, total, emit, cancelled):
        self.total, self.done, self.emit, self.cancelled = total, 0, emit, cancelled
        self.t0 = self.last = time.time()
        self.file = ""

    def step(self, n):
        self.done += n
        if self.cancelled():
            raise Cancelled()
        now = time.time()
        if now - self.last >= 0.25:
            self.last = now
            self.emit({"sent": self.done, "total": self.total, "speed": self.done / max(now - self.t0, 0.001), "file": self.file})


def upload(alias, locals_, remote_dir, emit, cancelled):
    """把本地文件/文件夹传到对方的 remote_dir。已有同名就自动改名，不覆盖。返回 {ok, count, error}。"""
    try:
        c, _ = connect(_params(alias))
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    count = 0
    try:
        sftp = c.open_sftp()
        plan = []          # (本地路径, 远端路径)；目录项远端路径末尾带 /
        for p in locals_:
            p = os.path.normpath(p)
            if os.path.isdir(p):
                top = _unique_remote(sftp, posixpath.join(remote_dir, os.path.basename(p)))
                plan.append((None, top))
                for root, dirs, files in os.walk(p):
                    rel = os.path.relpath(root, p).replace(os.sep, "/")
                    rdir = top if rel == "." else posixpath.join(top, rel)
                    for d in dirs:
                        plan.append((None, posixpath.join(rdir, d)))
                    for fn in files:
                        plan.append((os.path.join(root, fn), posixpath.join(rdir, fn)))
            elif os.path.isfile(p):
                plan.append((p, _unique_remote(sftp, posixpath.join(remote_dir, os.path.basename(p)))))
        total = sum(os.path.getsize(a) for a, _ in plan if a)
        m = _Meter(total, emit, cancelled)
        for src, dst in plan:
            if src is None:
                try:
                    sftp.mkdir(dst)
                except IOError:
                    pass
                continue
            m.file = os.path.basename(src)
            last = [0]

            def cb(done, _t, last=last):
                m.step(done - last[0]); last[0] = done
            sftp.put(src, dst, callback=cb)
            count += 1
        emit({"sent": total, "total": total, "speed": 0, "file": ""})
        return {"ok": True, "count": count}
    except Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True}
    except Exception as e:
        return {"ok": False, "error": "上传失败：%s" % e}
    finally:
        c.close()


class ClipSource:
    """“复制服务器上的文件”的数据来源（给 vclip 用）：复制时什么都不读；粘贴时系统才来要文件清单和内容，这时才连服务器读。
    用一条独立的连接（不占文件页那条长连接），断了会在下次读的时候自动重连；剪贴板被顶掉时 close()。"""

    def __init__(self, alias, items):
        self.alias, self.items = alias, items
        self._c = self._sftp = None
        self._ents = []
        self._listed = False
        self._list_lock = threading.RLock()

    def _conn(self):
        t = self._c.get_transport() if self._c else None
        if self._sftp is None or t is None or not t.is_active():
            self.close()
            self._c, _ = connect(_params(self.alias))
            self._sftp = self._c.open_sftp()
        return self._sftp

    def prefetch(self):
        """后台先把文件清单列好（拖出去时用：用户一松手系统就要清单，现列大目录会让界面等很久）。"""
        threading.Thread(target=lambda: self._safe_list(), daemon=True).start()

    def _safe_list(self):
        try:
            self.list_entries()
        except Exception:                                            # noqa: BLE001
            pass

    def list_entries(self):
        with self._list_lock:
            if self._listed:
                return self._ents
            self._ents = self._do_list()
            self._listed = True
            return self._ents

    def _find_dir(self, it):
        """一条 find 命令列完整棵目录（Linux/macOS）：比逐层 SFTP listdir 快几十倍；出错返回 None 让调用方退回逐层列。"""
        import shlex
        cmd = "find %s -printf '%%y\\t%%Y\\t%%s\\t%%T@\\t%%P\\0' 2>/dev/null" % shlex.quote(it["path"])
        try:
            _i, so, _e = self._c.exec_command(cmd, timeout=600)
            raw = so.read()
            if so.channel.recv_exit_status() not in (0, 1) or not raw:
                return None
        except Exception:                                            # noqa: BLE001
            return None
        out = []
        for rec in raw.split(b"\x00"):
            if not rec:
                continue
            try:
                y, yy, size, mt, rel = rec.decode("utf-8", "replace").split("\t", 4)
            except ValueError:
                continue
            if not rel:                                              # 起点本身
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": float(mt or 0), "path": it["path"]})
                continue
            full = posixpath.join(it["path"], rel)
            if y == "d" or (y == "l" and yy == "d"):
                if y == "l":
                    continue                                         # 指向文件夹的符号链接不展开（避免绕圈）
                out.append({"rel": it["name"] + "/" + rel, "isdir": True, "size": 0, "mtime": float(mt or 0), "path": full})
            else:
                sz = int(size or 0)
                if y == "l":                                         # 符号链接：读的是它指向的文件，大小要取目标的
                    try:
                        sz = self._sftp.stat(full).st_size or 0
                    except Exception:                                # noqa: BLE001
                        continue
                out.append({"rel": it["name"] + "/" + rel, "isdir": False, "size": sz, "mtime": float(mt or 0), "path": full})
        return out

    def _do_list(self):
        sftp = self._conn()
        out = []

        def walk(rpath, rel):
            for a in sorted(sftp.listdir_attr(rpath), key=lambda x: x.filename):
                p, r = posixpath.join(rpath, a.filename), rel + "/" + a.filename
                if statmod.S_ISDIR(a.st_mode or 0):
                    out.append({"rel": r, "isdir": True, "size": 0, "mtime": a.st_mtime or 0, "path": p})
                    walk(p, r)
                else:
                    out.append({"rel": r, "isdir": False, "size": a.st_size or 0, "mtime": a.st_mtime or 0, "path": p})
        for it in self.items:
            if it["dir"]:
                got = self._find_dir(it)
                if got is not None:
                    out.extend(got)
                    continue
                out.append({"rel": it["name"], "isdir": True, "size": 0, "mtime": 0, "path": it["path"]})
                walk(it["path"], it["name"])
            else:
                st = sftp.stat(it["path"])
                out.append({"rel": it["name"], "isdir": False, "size": st.st_size or 0, "mtime": st.st_mtime or 0, "path": it["path"]})
        return out

    def open(self, i):
        e = self._ents[i]
        f = self._conn().open(e["path"], "rb")
        try:
            # 顺序读：并发预取。在途请求数要给够：paramiko 满了就 sleep(0.01) 轮询，48 个时实测只有 ~12 MB/s，
            # 200 以上 ~95 MB/s（1Gbps 内网跑满）；每个请求 32KB，400 个 ≈ 12.8MB，内存有界
            f.prefetch(e["size"], max_concurrent_requests=400)
        except Exception:                                            # noqa: BLE001
            pass
        return f

    def close(self):
        c, self._c, self._sftp = self._c, None, None
        if c is not None:
            try:
                c.close()
            except Exception:                                        # noqa: BLE001
                pass


def download(alias, items, local_dir, emit, cancelled):
    """items: [{path, name, dir}]。保存到 local_dir，同名自动改名。"""
    try:
        c, _ = connect(_params(alias))
    except ConnectionError as e:
        return {"ok": False, "error": str(e)}
    count = 0
    try:
        sftp = c.open_sftp()
        plan = []
        stack = []
        chosen = set()

        def child(parent, name):
            if not name or name in (".", "..") or os.path.basename(name) != name or "\\x00" in name:
                raise ValueError("无效的远端文件名。")
            target = os.path.join(parent, name)
            if os.path.dirname(os.path.abspath(target)) != os.path.abspath(parent):
                raise ValueError("无效的远端文件路径。")
            return target

        for it in items:
            target = child(local_dir, it["name"])
            dest = _unique_local(target, chosen)
            chosen.add(os.path.normcase(dest))
            if it["dir"]:
                stack.append((it["path"], dest))
            else:
                plan.append((it["path"], dest, sftp.stat(it["path"]).st_size or 0))
        while stack:
            rdir, ldir = stack.pop()
            os.makedirs(ldir, exist_ok=True)
            for a in sftp.listdir_attr(rdir):
                rp = posixpath.join(rdir, a.filename)
                lp = child(ldir, a.filename)
                if statmod.S_ISDIR(a.st_mode or 0):
                    stack.append((rp, lp))
                else:
                    plan.append((rp, lp, a.st_size or 0))
        total = sum(x[2] for x in plan)
        m = _Meter(total, emit, cancelled)
        for rp, lp, _sz in plan:
            m.file = posixpath.basename(rp)
            last = [0]

            def cb(done, _t, last=last):
                m.step(done - last[0]); last[0] = done
            os.makedirs(os.path.dirname(lp), exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".coderbox-", suffix=".part", dir=os.path.dirname(lp))
            os.close(fd)
            try:
                sftp.get(rp, tmp, callback=cb)
                os.replace(tmp, lp)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            count += 1
        emit({"sent": total, "total": total, "speed": 0, "file": ""})
        return {"ok": True, "count": count}
    except Cancelled:
        return {"ok": False, "error": "已取消。", "cancelled": True}
    except Exception as e:
        return {"ok": False, "error": "下载失败：%s" % e}
    finally:
        c.close()


# ------------------------------------------------------------------ 内嵌命令行（交互式 shell）
_TERMS = {}
_TERM_RINGS = {}          # tid -> {"alias": str, "chunks": deque, "chars": int, "ts": float}


def term_recent_outputs(alias, max_age=3600):
    """返回本机内置终端在该主机上最近的纯文本输出片段列表 [(tid, ts, text), ...]，供本地无-W&B 训练监控复用（0 SSH 开销）。"""
    now = time.time()
    out = []
    with _LOCK:
        for tid, ent in list(_TERM_RINGS.items()):
            if ent["alias"] != alias:
                continue
            if now - ent["ts"] > max_age:
                if tid not in _TERMS:
                    _TERM_RINGS.pop(tid, None)
                continue
            txt = "".join(ent["chunks"])
            if txt.strip():
                out.append((tid, ent["ts"], txt))
    out.sort(key=lambda x: x[1], reverse=True)
    return out


class _TermCodec:
    """交互 shell 的编解码。Windows 上 exec 通道里 chcp 报的代码页（常是 936/GBK）和交互 shell 实际输出的编码可能不一样
    （新版 Windows 的 ConPTY 常直接输出 UTF-8，按 GBK 解就成了“鍏”这种乱码）。所以第一次出现非 ASCII 字节时判断一次：
    是合法 UTF-8 就按 UTF-8，否则按代码页，之后固定。Linux 不猜，按 locale 声明的编码。"""

    def __init__(self, enc, auto):
        import codecs
        self._codecs = codecs
        self.enc, self.auto = enc, auto
        self.mode = None if auto else enc
        self.dec = None if auto else codecs.getincrementaldecoder(enc)("replace")

    def decode(self, data):
        if self.mode is None:
            if all(b < 0x80 for b in data):
                return data.decode("ascii")
            probe = self._codecs.getincrementaldecoder("utf-8")("strict")
            try:
                txt = probe.decode(data, False)                    # 允许末尾被切在多字节字符中间
                self.mode, self.dec = "utf-8", self._codecs.getincrementaldecoder("utf-8")("replace")
                return self.dec.decode(data, False) if txt is not None else ""
            except UnicodeDecodeError:
                self.mode, self.dec = self.enc, self._codecs.getincrementaldecoder(self.enc)("replace")
        return self.dec.decode(data)

    def encode(self, text):
        return text.encode(self.mode or self.enc, "replace")


def _remote_encoding(c):
    """交互 shell 的字符编码与 Windows OpenSSH 提示符探测，返回 (编码名, 是否需要强制 UTF-8, 是否去掉 Windows OpenSSH 默认的 user@host 提示符前缀)。
    Windows 的 OpenSSH 按控制台代码页输出（中文系统是 GBK/cp936），且 sshd 会强行注入 PROMPT=user@host $P$G；
    Linux 看登录 shell 的 locale：UTF-8 → 不动；GBK/GB2312/GB18030 → 按 gb18030 解码；POSIX/ASCII → 开 shell 时要求用 UTF-8。"""
    import codecs
    try:
        if detect_os(c) != "Windows":
            _, out, _ = _run(c, '"${SHELL:-sh}" -lc "locale charmap" 2>/dev/null', 8)
            cm = out.strip().upper()
            if not cm or cm.startswith("UTF"):
                return "utf-8", False, False
            if cm.startswith("ANSI_X3.4") or cm in ("ASCII", "POSIX", "C"):
                return "utf-8", True, False
            if cm in ("GBK", "GB2312", "GB18030", "CP936"):
                return "gb18030", False, False
            try:
                codecs.lookup(cm)
                return cm.lower(), False, False
            except LookupError:
                return "utf-8", False, False
        _, out, _ = _run(c, "chcp & echo __MJ_P__%PROMPT%", 8)
        m_p = re.search(r"__MJ_P__([^\r\n]+)", out)
        pr = m_p.group(1).strip() if m_p else ""
        # Windows OpenSSH sshd 默认以 cmd.exe 启动并把 PROMPT 设成 "user@HOST $P$G"；
        # 仅当 %PROMPT% 真正被 cmd 展开且符合 "user@host $P$G" 形态时启用精简提示符（不影响 PowerShell/Git Bash 及自定义 PROMPT）
        clean_prompt = bool(pr and pr != "%PROMPT%" and re.match(r"^\S+@\S+\s+\$P\$G$", pr, re.IGNORECASE))
        m = re.search(r"(\d{3,5})", out.split("__MJ_P__", 1)[0])
        if m:
            name = "cp" + m.group(1)
            codecs.lookup(name)
            return ("utf-8" if m.group(1) == "65001" else name), False, clean_prompt
        return "utf-8", False, clean_prompt
    except Exception:
        pass
    return "utf-8", False, False


def term_open(alias, cols, rows, on_data, on_close):
    """在应用里开一个到主机的交互 shell。on_data(id, 文本) / on_close(id, 原因, 是否正常退出) 在后台线程里回调。返回 {ok, id, error}。
    正常退出 = shell 自己结束了（用户敲 exit、服务器发回退出码，连接还在）；否则是连接断了（对方重启/网络断），界面会自动重连。"""
    import codecs
    import uuid
    try:
        c, via = connect(_params(alias))
        enc, force_utf8, win_clean_prompt = _remote_encoding(c)
        chan = c.get_transport().open_session()
        env_ok = True
        if force_utf8:
            try:
                chan.set_environment_variable("LANG", "C.UTF-8")          # 服务器没开放 AcceptEnv 的话会被拒，下面再用命令补
            except Exception:
                env_ok = False
        chan.get_pty(term="xterm-256color", width=max(int(cols), 20), height=max(int(rows), 5))
        if win_clean_prompt:
            chan.exec_command("cmd.exe /k prompt $P$G")
        else:
            chan.invoke_shell()
        if force_utf8 and not env_ok:
            chan.send(b" export LANG=C.UTF-8 2>/dev/null; clear\r")
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})
        return {"ok": False, "error": str(e), "conn": True}
    except Exception as e:
        return {"ok": False, "error": "打开命令行失败：%s" % e}
    tid = uuid.uuid4().hex[:8]
    codec = _TermCodec(enc, enc.startswith("cp") and enc != "cp65001")
    from collections import deque as _deque
    with _LOCK:
        _TERMS[tid] = (c, chan, codec)
        ring = _TERM_RINGS[tid] = {"alias": alias, "chunks": _deque(maxlen=400), "chars": 0, "ts": time.time()}

    def pump():
        reason = ""
        try:
            while True:
                data = chan.recv(32768)
                if not data:
                    break
                txt = codec.decode(data)
                if txt:
                    with _LOCK:
                        ring["chunks"].append(txt)
                        ring["chars"] += len(txt)
                        ring["ts"] = time.time()
                        while ring["chars"] > 65536 and len(ring["chunks"]) > 1:
                            ring["chars"] -= len(ring["chunks"].popleft())
                    on_data(tid, txt)
        except Exception as e:
            reason = str(e)
        finally:
            try:                                              # 收到过退出码，或连接本身还活着 → shell 正常结束；否则是掉线
                exited = chan.exit_status != -1                # 真收到了退出码（掉线时 paramiko 也会置 status_event，所以不能看它）
                if not exited:                                # paramiko 掉线时先唤醒通道、后标记连接失效，稍等再看
                    tr = c.get_transport()
                    t_end = time.time() + 0.5
                    while tr and tr.is_active() and time.time() < t_end:
                        time.sleep(0.05)
                    exited = bool(tr and tr.is_active())
            except Exception:
                exited = False
            with _LOCK:
                _TERMS.pop(tid, None)
                ring["ts"] = time.time()
            try:
                c.close()
            except Exception:
                pass
            on_close(tid, reason, exited)

    threading.Thread(target=pump, daemon=True).start()
    return {"ok": True, "id": tid, "via": via}


def term_input(tid, data):
    ent = _TERMS.get(tid)
    if not ent:
        return False
    try:
        ent[1].send(ent[2].encode(data))
        return True
    except Exception:
        return False


def term_resize(tid, cols, rows):
    ent = _TERMS.get(tid)
    if ent:
        try:
            ent[1].resize_pty(width=max(int(cols), 20), height=max(int(rows), 5))
        except Exception:
            pass
    return True


def term_close(tid):
    ent = _TERMS.get(tid)
    if ent:
        try:
            ent[1].close()
            ent[0].close()
        except Exception:
            pass
    return True


def term_close_alias(alias):
    """关闭指定主机的所有内置交互终端并清理输出缓冲。"""
    alias = (alias or "").strip()
    if not alias:
        return 0
    with _LOCK:
        tids = [tid for tid, ring in list(_TERM_RINGS.items()) if ring.get("alias") == alias]
        ents = []
        for tid in tids:
            ent = _TERMS.pop(tid, None)
            if ent:
                ents.append(ent)
            _TERM_RINGS.pop(tid, None)
    for ent in ents:
        try:
            ent[1].close()
        except Exception:                                    # noqa: BLE001
            pass
        try:
            ent[0].close()
        except Exception:                                    # noqa: BLE001
            pass
    return len(ents)
