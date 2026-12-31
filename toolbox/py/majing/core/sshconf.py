# -*- coding: utf-8 -*-
"""主机配置：~/.ssh/config 读写、地址池、备注置顶、密码、跨账号分享、连通状态文件。最底层，不建立连接。
对外统一从 majing.core.sshhosts 引用。"""
import hashlib
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time

import paramiko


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


log = logging.getLogger("majing.ssh")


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
def _patient(fn, secs=3):
    """Windows 上别的线程或 VS Code 正好在读这个文件时，替换会被拒绝（反过来，替换的那一瞬间也读不了）：等一下再试。"""
    end = time.time() + secs
    while True:
        try:
            return fn()
        except PermissionError:
            if time.time() > end:
                raise
            time.sleep(0.01)


def _read_lines():
    def rd():
        with open(_config_path(), "rb") as f:
            return f.read()
    try:
        raw = _patient(rd, 1)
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
    _patient(lambda: os.replace(tmp, p))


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
        _patient(lambda: os.replace(tmp, p))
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
                "certs": d.get("certs") if isinstance(d.get("certs"), dict) else {},
                "providers": d.get("providers") if isinstance(d.get("providers"), dict) else {},
            }
    except Exception:                                        # noqa: BLE001
        pass
    return {"remarks": {}, "pinned": {}, "envs": {}, "certs": {}, "providers": {}}


def _save_host_meta(d):
    p = _host_meta_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "remarks": d.get("remarks") or {},
            "pinned": d.get("pinned") or {},
            "envs": d.get("envs") or {},
            "certs": d.get("certs") or {},
            "providers": d.get("providers") or {},
        }, f, ensure_ascii=False)
    _patient(lambda: os.replace(tmp, p))


def provider_meta():
    """返回由插件同步的主机元信息：{alias: {provider, instance_id, released_at}}。"""
    with _LOCK:
        return dict(_load_host_meta().get("providers") or {})


def set_provider_meta(alias, meta):
    """设置或清除某台主机的插件同步元信息。"""
    alias = (alias or "").strip()
    if not alias:
        return
    with _LOCK:
        m = _load_host_meta()
        if meta:
            m["providers"][alias] = dict(meta)
        else:
            m["providers"].pop(alias, None)
        _save_host_meta(m)


def _is_ssh_cert_file(path):
    """是不是 OpenSSH 证书（*-cert-v01@openssh.com）；普通 .pub 公钥不能写进 ssh config 的 CertificateFile。"""
    p = _expand((path or "").strip())
    if not p:
        return False
    try:
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            head = (f.readline() or "").strip().split()
        if head:
            return "-cert-v01@openssh.com" in head[0]
    except OSError:
        pass
    return p.lower().endswith("-cert.pub")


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
    certs_map = hmeta["certs"]
    providers_map = hmeta["providers"]
    hosts = []
    for s, e, pats in _blocks(lines):
        if len(pats) != 1 or any(c in pats[0] for c in "*?!") or _hidden(pats[0]):
            continue
        f = _fields(lines[s:e])
        alias = pats[0]
        host, port = f.get("hostname", alias), int(f["port"]) if f.get("port", "").isdigit() else 22
        addrs = _addrs_for(alias, host, port)
        ident = f.get("identityfile", "")
        cert = f.get("certificatefile", "") or str(certs_map.get(alias) or "")
        common = bool(ident) and os.path.normcase(os.path.normpath(_expand(ident))) == os.path.normcase(os.path.normpath(key_path()))      # 这台主机的 IdentityFile 是不是通用密钥
        jump = f.get("proxyjump", "").strip()
        if jump.lower() == "none":
            jump = ""
        pin_ts = int(pinned_map.get(alias) or 0)
        pinfo = providers_map.get(alias) if isinstance(providers_map.get(alias), dict) else {}
        hosts.append({
            "alias": alias, "host": host, "user": f.get("user", ""), "port": port, "jump": jump,
            "addrs": [{**a, "internal": is_internal(a["host"])} for a in addrs],
            "identity": ident, "cert": cert, "has_password": alias in pw, "common_key": common,
            "managed": s > 0 and lines[s - 1].strip() == MARK,
            "temp_share": alias in temp_map,                                          # 经临时密码/弹窗授权建立的临时共享会话（断开即清除）
            "remark": str(remarks_map.get(alias) or ""),
            "pinned": pin_ts > 0,
            "pinned_at": pin_ts,
            "provider": str(pinfo.get("provider") or ""),
            "released_at": int(pinfo.get("released_at") or 0),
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
    cert = (h.get("cert") or "").strip()
    if re.search(r"['\"#]", cert):
        raise ValueError("公钥或证书路径里不能有引号。")
    return alias, host, user, port, ident, cert, addrs


SHARE_PROXY = "ssh -q -i %s -p %%p -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new -W %%r:1 _dial@%%h"
LINK_NAME = "majing-share-link.exe"
_LINK = ""                                # 放好了的转接程序（sshlink/，先找局域网再走中转）；空的就只走中转


def _share_proxy(ident):
    """外面的 ssh（VS Code、终端）连共享设备时怎么走。"""
    if not ident:
        return ""
    return '"%s" %s %%r %%h %%p' % (_LINK.replace("\\", "/").replace("%", "%%"), ident) if _LINK else SHARE_PROXY % ident


def _is_share_proxy(v):
    return "_dial@%h" in v or LINK_NAME in v


def setup_link(src=None):
    """启动时：把转接程序放到固定位置（程序本体每次更新换文件夹，ssh 配置里不能写那个），再把已有的共享主机换成走它。只有 Windows 有。"""
    global _LINK
    src = src or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", LINK_NAME)
    base = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not base or not os.path.isfile(src):
        return
    dst = os.path.join(base, "MajingToolbox", "ssh", LINK_NAME)
    try:
        with open(src, "rb") as f:
            new = f.read()
        try:
            with open(dst, "rb") as f:
                same = f.read() == new
        except OSError:
            same = False
        if not same:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst + ".new", "wb") as f:
                f.write(new)
            for n in os.listdir(os.path.dirname(dst)):
                if ".old-" in n:
                    try:
                        os.remove(os.path.join(os.path.dirname(dst), n))
                    except OSError:                          # VS Code 还连着，用着旧的那份
                        pass
            if os.path.exists(dst):
                os.replace(dst, "%s.old-%d" % (dst, time.time()))    # 正在用的程序不能覆盖，但能改名
            os.replace(dst + ".new", dst)
        _LINK = dst
        _rewrite_share_proxy()
    except OSError as e:
        logging.getLogger("majing.ssh").warning("外部 ssh 的转接程序没放好，照旧只走中转：%s", e)


def drop_link():
    """卸载时：换回只用系统 ssh 的写法，不然那几台在 VS Code 里就打不开了。"""
    global _LINK
    _LINK = ""
    _rewrite_share_proxy()


def _rewrite_share_proxy():
    """只动我们自己写的那一行 ProxyCommand。"""
    with _LOCK:
        lines, _nl = _read_lines()
        dirty = False
        for s, e, _ in _blocks(lines):
            f = _fields(lines[s:e])
            old = f.get("proxycommand", "")
            new = _share_proxy(f.get("identityfile", "")) if _is_share_proxy(old) else ""
            i = _find_key(lines[s:e], "ProxyCommand")
            if new and i is not None and old != new:
                ln = lines[s + i]
                lines[s + i] = re.match(r"\s*", ln).group(0) + "ProxyCommand " + new + ln[len(ln.rstrip("\r\n")):]
                dirty = True
        if dirty:
            _write_lines(lines)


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
                blk[idx] = re.match(r"\s*", blk[idx]).group(0) + "%s %s%s" % (key, val if key == "ProxyCommand" else _fmt(val), nl)
        else:
            last = max(i for i, ln in enumerate(blk) if ln.strip())
            if not blk[last].endswith("\n"):
                blk[last] += nl
            blk.insert(last + 1, "    %s %s%s" % (key, val if key == "ProxyCommand" else _fmt(val), nl))
    elif idx is not None and key.lower() != "hostname":
        del blk[idx]


def save_host(h, old_alias=None):
    """新增或更新一个主机（同步到 ssh config），密码若给了就加密保存。返回 list_hosts() 里这一项。"""
    alias, host, user, port, ident, cert, addrs = _check(h)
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
        has_cert_field = "cert" in h
        cert_in_cfg = bool(cert) and _is_ssh_cert_file(cert)
        if has_cert_field:
            want.append(("CertificateFile", cert if cert_in_cfg else ""))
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
        from majing.core import sharetunnel
        if host.lower() == sharetunnel.CFG["host"].lower() and port == int(sharetunnel.CFG["port"]):      # 共享设备：经中转直接和对方电脑协商（端到端加密），VS Code、原生 ssh 也走这条
            want += [("ProxyCommand", _share_proxy(ident)), ("HostKeyAlias", "tb-" + user)]
        elif target and _is_share_proxy(_fields(lines[target[0]:target[1]]).get("proxycommand", "")):
            want += [("ProxyCommand", ""), ("HostKeyAlias", "")]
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
                    lines.append("    %s %s%s" % (key, val if key == "ProxyCommand" else _fmt(val), nl))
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
            if old in hm["certs"]:
                hm["certs"][alias] = hm["certs"].pop(old)
                hm_changed = True
            if old in hm["providers"]:
                hm["providers"][alias] = hm["providers"].pop(old)
                hm_changed = True
        if has_cert_field:
            if cert and not cert_in_cfg:
                hm["certs"][alias] = cert
                hm_changed = True
            elif hm["certs"].pop(alias, None) is not None:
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


# ------------------------------------------------------------------ 密码（2026-12-26 用户要求加密存放；编辑主机时照样能看到）
_PW_LOCK = threading.RLock()


def _pw_path():
    return os.path.join(_data_dir(), "hosts_pw.bin")


def _protect(data):
    """Windows 用当前用户的系统密钥加密，macOS 的密钥放在钥匙串里：别的账户、拷走文件的人都解不开。
    Linux 不一定有钥匙串，靠文件权限只让自己读；Mac 的钥匙串用不了时也先这样存，下次启动再加密。"""
    if sys.platform == "win32":
        return b"W1" + _dpapi("CryptProtectData", data)
    if sys.platform == "darwin":
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            n = secrets.token_bytes(12)
            return b"K1" + n + AESGCM(_mac_key(True)).encrypt(n, data, b"K1")
        except KeyBusy as e:
            log.warning("钥匙串用不了，密码先只靠文件权限保护：%s", e)
    return b"P0" + data


def _unprotect(blob):
    tag, body = blob[:2], blob[2:]
    if tag == b"P0":
        return body
    if tag == b"K1" and sys.platform == "darwin":
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(_mac_key(False)).decrypt(body[:12], body[12:], b"K1")
    if tag != b"W1" or sys.platform != "win32":
        raise ValueError("bad blob")
    return _dpapi("CryptUnprotectData", body)


class KeyBusy(OSError):
    """钥匙串锁着、没响应：密码还在，只是这会儿读不了，不能当成坏文件。"""


_KC_NAME = "cn.zuicat.majing.hosts"                        # 钥匙串里那一条的名字
_KC = {"key": None, "wait": 0}                             # 读到的密钥；读不到时，过这个时间点再试


def _security(args, text=None):
    """跑系统自带的 security。text 从标准输入送：密钥写在命令行上，别的程序看得到。"""
    try:
        r = subprocess.run(["/usr/bin/security"] + args, input=text, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        raise KeyBusy(type(e).__name__) from None
    return r.returncode, r.stdout.strip()


def _mac_key(create):
    """主机密码文件的密钥，32 字节，随机生成后只放在登录钥匙串里。"""
    if _KC["key"]:
        return _KC["key"]
    if time.time() < _KC["wait"]:
        raise KeyBusy("刚才没读到")
    find = ["find-generic-password", "-s", _KC_NAME, "-a", "hosts", "-w"]
    try:
        rc, out = _security(find)
        if rc == 44 and create:                            # 44 = 没有这一条
            _security(["-i"], 'add-generic-password -s "%s" -a "hosts" -w "%s"\n' % (_KC_NAME, secrets.token_hex(32)))
            rc, out = _security(find)                      # 以钥匙串里的为准：两个程序同时建，只有一个能建成
            if rc == 44:
                raise KeyBusy("存不进去")
        if rc not in (0, 44):
            raise KeyBusy("security 返回 %d" % rc)
    except KeyBusy:
        _KC["wait"] = time.time() + 60                     # 别每次读主机列表都卡 20 秒
        raise
    if rc == 44:
        raise ValueError("钥匙串里没有密钥")
    key = bytes.fromhex(out)
    if len(key) != 32:
        raise ValueError("钥匙串里的密钥不对")
    _KC["key"] = key
    return key


def _dpapi(fn, body):
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    src = Blob(len(body), ctypes.cast(ctypes.create_string_buffer(body, len(body)), ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    if not getattr(ctypes.windll.crypt32, fn)(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise OSError(fn + " failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _old_pw_path():
    return os.path.join(_data_dir(), "hosts_pw.json")      # 2.0.202 到 2.1.84：明文


def _read_pw():
    """(密码表, 文件坏了没有)。钥匙串暂时读不了抛 KeyBusy。"""
    def rd():
        with open(_pw_path(), "rb") as f:
            return f.read()
    try:
        blob = _patient(rd)
        d = json.loads(_unprotect(blob).decode("utf-8"))
        return (d, False) if isinstance(d, dict) else ({}, True)
    except FileNotFoundError:
        return {}, False
    except KeyBusy:
        raise
    except Exception as e:                                 # noqa: BLE001  换了系统账户、重置过系统密码就解不开
        log.warning("已存的主机密码读不出来：%s", e)
        return {}, True


class _Unread(dict):
    """钥匙串读不了时给出去的空密码表。认得出来，改完再存时就不会拿它盖掉原来的。"""


_UPGRADED = set()                                          # 这次运行已经试过加密的文件


def _encrypt_old(d):
    """macOS 上以前没加密的文件，换成加密的。一次运行只试一回，不成就维持原样。"""
    p = _pw_path()
    if sys.platform != "darwin" or p in _UPGRADED or not os.path.isfile(p):
        return
    _UPGRADED.add(p)
    try:
        with open(p, "rb") as f:
            plain = f.read(2) == b"P0"
        if plain:
            _write_pw(d)
    except Exception as e:                                 # noqa: BLE001
        log.warning("已存的主机密码没能换成加密的：%s", e)


def _load_pw():
    with _PW_LOCK:
        try:
            d, bad = _read_pw()
        except KeyBusy as e:
            log.warning("钥匙串暂时读不了，先当没存密码：%s", e)
            return _Unread()
        if not bad:
            _encrypt_old(d)
        old = _old_pw_path()
        if not os.path.isfile(old):
            return d
        try:                                               # 旧版留下的明文：并进来，确认加密的那份读得回来再删
            with open(old, encoding="utf-8") as f:
                plain = json.load(f)
            d = {**d, **plain}
            _store_pw(d)
            if _read_pw()[0] == d:
                os.remove(old)
        except Exception as e:                             # noqa: BLE001
            log.warning("旧的明文密码没迁过来：%s", e)
        return d


def _store_pw(d):
    with _PW_LOCK:
        try:
            if isinstance(d, _Unread):
                raise KeyBusy
            cur, bad = _read_pw()
        except KeyBusy:
            if not d:
                return                                     # 本来就没读到，没有要存的
            raise OSError("钥匙串锁着，密码没存上。解锁后再试。") from None
        p = _pw_path()
        if cur == d and not bad and os.path.isfile(p):
            return
        if bad:
            os.replace(p, p + ".bad")                      # 解不开的留着，别直接盖掉
        _write_pw(d)


def _write_pw(d):
    from majing.core import sshkeys
    p = _pw_path()
    tmp, data = p + ".tmp", json.dumps(d, ensure_ascii=False).encode("utf-8")
    blob = _protect(data)
    if _unprotect(blob) != data:
        raise OSError("密码加密后读不回来，没有保存。")
    with open(tmp, "wb") as f:
        f.write(blob)
    sshkeys._lock_down(tmp)
    _patient(lambda: os.replace(tmp, p))


def get_password(alias):
    return _load_pw().get(alias, "")


def _known_hosts():
    return os.path.join(_data_dir(), "known_hosts")


def _expand(p):
    return os.path.expanduser(p) if p else p


def _key_candidates(p):
    """按顺序尝试的私钥文件：主机明确配了 IdentityFile 就只用它；没配时依次试通用密钥和本机默认 OpenSSH 密钥。"""
    ident = _expand(p.get("identity"))
    if ident:
        return [ident] if os.path.isfile(ident) else []
    sd = ssh_dir()
    cands = (key_path(), os.path.join(sd, "id_ed25519"), os.path.join(sd, "id_rsa"), os.path.join(sd, "id_ecdsa"))
    out, seen = [], set()
    for c in cands:
        # “~/.ssh/x” 展开出来是正斜杠、通用密钥路径是反斜杠：按规范化路径去重，否则同一把钥会试两遍（多一次失败登录）
        k = os.path.normcase(os.path.abspath(c)) if c else ""
        if c and os.path.isfile(c) and k not in seen:
            seen.add(k)
            out.append(c)
    return out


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
