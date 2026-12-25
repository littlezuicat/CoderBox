"""一次性分享 SSH 主机。设备 ID 只管路由，四位分享码只在两端核对。"""
import json
import re
import secrets
import socket
import threading
import time

import paramiko

from majing.core import sharelink, sharetunnel, sshconf

USER = "majing-host-pickup-v2"
REQUEST = "hosts-v1@majing"
TTL = 600  # 接收端预览
CODE_TTL = 180
MAX_ERRORS = 3
MAX_BYTES = 512 * 1024
CHUNK = 24000
INVALID = "设备 ID 或分享码有误，或分享已失效。"


class TransferError(Exception):
    pass


def _password(code):
    # 与设备连接的六位临时密码分开，沿用 sharelink 的双向核对。
    return "hosts-v2/" + code


def _authenticate(inner, device, code):
    if sharetunnel.device_id(inner.get_remote_server_key()) != device:
        raise TransferError("分享方设备 ID 不匹配，已停止接收。")
    join = sharelink.ClientJoin(inner, paramiko.ECDSAKey.generate(), "", _password(code))
    inner.auth_interactive(USER, join)
    if not join.verified or not inner.is_authenticated():
        raise TransferError(INVALID)


class Pickup:
    """只接受本次分享的密码证明。与共享设备的成员、弹窗和登录授权完全隔离。"""

    def __init__(self, transfers):
        self.transfers = transfers
        self.ticket = None
        self.data = None

    def join_known(self, who):
        return False

    def join_ask(self, who, t):
        return False

    def join_pw(self, who):
        self.ticket, password = self.transfers.challenge()
        return password

    def join_pw_done(self, who, pw, ok):
        self.data = self.transfers.claim(self.ticket, ok)
        return self.data is not None

    def join_enter(self, who, t):
        return self.data is not None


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


def _receive(device, code):
    if not isinstance(device, str) or not re.fullmatch("[1-9][0-9]{8}", device):
        raise TransferError("请输入分享方的 9 位设备 ID。")
    if not isinstance(code, str) or not re.fullmatch("[0-9]{4}", code):
        raise TransferError("请输入 4 位数字分享码。")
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
                _authenticate(inner, device, code)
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
        device = sharetunnel.device_id(key)
        with self._lock:
            code = "%04d" % secrets.randbelow(10000)
            ticket = secrets.token_hex(12)
            self._out = {"id": ticket, "until": time.monotonic() + CODE_TTL,
                         "password": _password(code), "data": data, "errors": 0}
            return {"id": ticket, "device": device, "code": code, "seconds": CODE_TTL}

    def challenge(self):
        with self._lock:
            o = self._out
            if o and "data" in o and time.monotonic() < o["until"]:
                return o["id"], o["password"]
            return None, None

    def claim(self, ticket, verified):
        # 只对发起核对时那一份计数和消费。重新生成、关闭或超时均作废，包括并发中的请求。
        with self._lock:
            o = self._out
            if not o or ticket != o["id"] or "data" not in o or time.monotonic() >= o["until"]:
                return None
            if not verified:
                o["errors"] += 1
                if o["errors"] >= MAX_ERRORS:
                    self._out = None
                return None
            del o["password"]
            return o.pop("data")

    def status(self, ticket):
        with self._lock:
            o = self._out
            if not o or o["id"] != ticket or time.monotonic() >= o["until"]:
                return "expired"
            return "active" if "data" in o else "claimed"

    def discard(self, ticket):
        with self._lock:
            if self._out and self._out["id"] == ticket:
                self._out = None
            if self._in and self._in["id"] == ticket:
                self._in = None

    def preview(self, device, code):
        rows = _receive(device, code)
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
