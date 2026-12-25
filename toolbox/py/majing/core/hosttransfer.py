"""一次性分享 SSH 主机。分享码由分享方的 SSH 主机公钥指纹和随机领取凭据组成。
两者都由客户端处理。中转只拿到路由用的设备 ID，不能获得主机列表或领取凭据。
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time

import paramiko

from majing.core import sharetunnel, sshconf

USER = "majing-host-pickup"
REQUEST = "hosts-v1@majing"
TTL = 600
MAX_BYTES = 512 * 1024
CHUNK = 24000
INVALID = "分享码无效、已领取或已过期。"


class TransferError(Exception):
    pass


def _fingerprint(key):
    return hashlib.sha256(key.asbytes()).digest()[:16]


def _code(pin, token):
    return "MJ1-" + base64.urlsafe_b64encode(pin + token).decode("ascii").rstrip("=")


def _parse(code):
    code = str(code).strip()
    if not re.fullmatch(r"MJ1-[A-Za-z0-9_-]{43}", code):
        raise TransferError("分享码格式不对。")
    data = base64.urlsafe_b64decode(code[4:] + "=")
    pin, token = data[:16], data[16:]
    if _code(pin, token) != code:
        raise TransferError("分享码格式不对。")
    return pin, token


def _require(ok):
    if not ok:
        raise TransferError("主机信息不完整或格式不受支持。")


def _clean(rows):
    """只接收白名单字段，不接受文件路径、命令、额外路由或本地已存在的跳板引用。"""
    _require(isinstance(rows, list) and 0 < len(rows) <= 256)
    pending = {}
    for row in rows:
        _require(isinstance(row, dict) and set(row) == {"alias", "user", "addrs", "password", "remark", "jump"})
        _require(all(isinstance(v, str) for k, v in row.items() if k != "addrs"))
        name = row["alias"]
        _require(sshconf._ALIAS.fullmatch(name) and not name.startswith("-") and not sshconf._hidden(name)
                 and name not in (".", "..", "__proto__", "prototype", "constructor") and name not in pending)
        _require(re.fullmatch(r"[\w.][\w.\\@+$-]{0,127}", row["user"]) or not row["user"])
        _require(len(row["password"]) <= 8192 and len(row["remark"]) <= 80)
        _require(not re.search(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", row["remark"]))
        addrs = row["addrs"]
        _require(isinstance(addrs, list) and 0 < len(addrs) <= 32)
        for a in addrs:
            _require(isinstance(a, dict) and set(a) == {"host", "port"})
            host, port = a["host"], a["port"]
            _require(isinstance(host, str) and re.fullmatch(r"[\w.:\[][\w.:\[\]-]{0,252}", host))
            _require(type(port) is int and 1 <= port <= 65535)
            if host.lower().rstrip(".") == sharetunnel.CFG["host"].lower() and port == int(sharetunnel.CFG["port"]):
                raise TransferError("通过设备 ID 连接的电脑不能转分享。")
        pending[name] = row
    # 跳板先于目标机。不能引用接收方本机的别名。
    ordered = []
    while pending:
        ready = [h for h in pending.values() if not h["jump"] or h["jump"] not in pending]
        _require(ready)
        for h in ready:
            _require(not h["jump"] or any(x["alias"] == h["jump"] for x in ordered))
            ordered.append(pending.pop(h["alias"]))
    return ordered


def _export(aliases):
    _require(isinstance(aliases, list) and 0 < len(aliases) <= 256 and all(isinstance(a, str) for a in aliases))
    with sshconf._LOCK:
        hosts = sshconf.list_hosts()
        passwords = sshconf._load_pw()
        rows = []
        for name in dict.fromkeys(aliases):
            matches = [h for h in hosts if h["alias"] == name]
            if len(matches) != 1:
                raise TransferError("所选主机已不存在或别名重复，请刷新列表。")
            h = matches[0]
            if h["temp_share"]:
                raise TransferError("临时共享的电脑不能转分享。")
            if h["jump"] and h["jump"] not in aliases:
                raise TransferError("请在多选里同时选中 %s 的跳板机 %s。" % (name, h["jump"]))
            if any(a.get("user", h["user"]) != h["user"] or a.get("via", h["jump"]) != h["jump"] for a in h["addrs"]):
                raise TransferError("主机 %s 的地址有独立的用户或跳板，暂不能分享。" % name)
            rows.append({"alias": name, "user": h["user"], "remark": h["remark"], "jump": h["jump"],
                         "password": passwords.get(name, ""),
                         "addrs": [{"host": a["host"], "port": a["port"]} for a in h["addrs"]]})
    data = json.dumps(_clean(rows), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_BYTES:
        raise TransferError("主机信息太多，请分批分享。")
    return data


def _plan(rows):
    # 不覆盖原有配置，也不让新增别名接管原有主机失效的跳板。
    lines, _ = sshconf._read_lines()
    taken = {a.lower() for _, _, names in sshconf._blocks(lines) for a in names}
    taken.update(a.lower() for a in sshconf._load_pw())
    taken.update(a.lower() for a in sshconf._load_temp_shares())
    for meta in sshconf._load_host_meta().values():
        taken.update(a.lower() for a in meta)
    taken.update(h["jump"].lower() for h in sshconf.list_hosts() if h["jump"])
    names = {}
    result = []
    for h in rows:
        src = name = h["alias"]
        i = 1
        while name.lower() in taken:
            i += 1
            suffix = "-%d" % i
            name = src[:64 - len(suffix)] + suffix
        taken.add(name.lower())
        names[src] = name
        result.append({**h, "alias": name, "jump": names.get(h["jump"], "")})
    return result


def _receive(code):
    pin, token = _parse(code)
    device = sharetunnel.id_from_digest(pin)
    cfg = sharetunnel.CFG
    try:
        with socket.create_connection((cfg["host"], int(cfg["port"])), timeout=10) as sock, paramiko.Transport(sock) as outer:
            outer.banner_timeout = outer.auth_timeout = 10
            outer.start_client(timeout=10)
            outer.auth_publickey("_dial", paramiko.ECDSAKey.generate())
            chan = outer.open_channel("direct-tcpip", (device, 1), ("127.0.0.1", 0), timeout=12)
            with paramiko.Transport(chan) as inner:
                inner.banner_timeout = inner.auth_timeout = 10
                inner.start_client(timeout=10)
                if not hmac.compare_digest(_fingerprint(inner.get_remote_server_key()), pin):
                    raise TransferError("分享方身份不匹配，已停止接收。")
                inner.auth_password(USER, token.hex(), fallback=False)
                # global_request 自身没有超时；限定整次传输的等待时间和包大小。
                timer = threading.Timer(25, inner.close)
                timer.daemon = True
                timer.start()
                try:
                    data = bytearray()
                    while True:
                        reply = inner.global_request(REQUEST)
                        if reply is None:
                            raise TransferError("接收中断，请让对方重新生成分享码。")
                        more, chunk = reply.get_boolean(), reply.get_string()
                        _require(0 < len(chunk) <= CHUNK and len(data) + len(chunk) <= MAX_BYTES)
                        data.extend(chunk)
                        if not more:
                            break
                finally:
                    timer.cancel()
    except paramiko.AuthenticationException:
        raise TransferError(INVALID) from None
    except (OSError, EOFError, paramiko.SSHException):
        raise TransferError("分享方不在线或连接失败，请检查分享码和网络。") from None
    return _clean(json.loads(data.decode("utf-8")))


class Transfers:
    """每台电脑各保留一份发送和接收预览，仅在内存中，退出不恢复。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._out = self._in = None

    def expire(self, clear=False):
        with self._lock:
            now = time.monotonic()
            if clear or (self._out and now >= self._out["until"]):
                self._out = None
            if clear or (self._in and now >= self._in["until"]):
                self._in = None

    def create(self, key, aliases):
        data = _export(aliases)
        token = secrets.token_bytes(16)
        with self._lock:
            self._out = {"id": secrets.token_hex(12), "until": time.monotonic() + TTL, "token": token, "data": data}
            return {"id": self._out["id"], "code": _code(_fingerprint(key), token), "seconds": TTL}

    def claim(self, token):
        with self._lock:
            o = self._out
            if not o or "token" not in o or time.monotonic() >= o["until"] or not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
                return None
            if not hmac.compare_digest(o["token"].hex(), token):
                return None
            data = o.pop("data")
            o.pop("token")
            return data

    def status(self, ticket):
        with self._lock:
            o = self._out
            if not o or o["id"] != ticket or time.monotonic() >= o["until"]:
                return "expired"
            return "active" if "token" in o else "claimed"

    def discard(self, ticket):
        with self._lock:
            if self._out and self._out["id"] == ticket:
                self._out = None
            if self._in and self._in["id"] == ticket:
                self._in = None

    def preview(self, code):
        rows = _receive(code)
        with sshconf._LOCK:
            planned = _plan(rows)
        ticket = secrets.token_hex(12)
        with self._lock:
            self._in = {"id": ticket, "until": time.monotonic() + TTL, "rows": rows, "planned": planned}
        return {"id": ticket, "hosts": [{**{k: v for k, v in h.items() if k != "password"},
                                        "has_password": bool(h["password"]), "source": rows[i]["alias"]}
                                       for i, h in enumerate(planned)]}

    def accept(self, ticket):
        with self._lock:
            item = self._in
            if not item or item["id"] != ticket or time.monotonic() >= item["until"]:
                raise TransferError("预览已失效，请重新领取。")
            with sshconf._LOCK:
                planned = item["planned"]
                if _plan(item["rows"]) != planned:
                    raise TransferError("本机主机列表有变动，请重新领取。")
                self._in = None
                saved = []
                for h in planned:
                    try:
                        sshconf.save_host(h)
                    except Exception:
                        return {"ok": False, "saved": saved, "error": "已导入 %d 台，写入 %s 失败，请检查本机 SSH 配置。" % (len(saved), h["alias"])}
                    saved.append(h["alias"])
                return {"saved": saved}
