"""一次性分享 SSH 主机。中转只分配三位路由，完整六位分享码只在两端核对。"""
import json
import re
import secrets
import socket
import threading
import time

import paramiko

from majing.core import sharelink, sharetunnel, sshconf

USER = "majing-host-pickup-v3"
REQUEST = "hosts-v1@majing"
TTL = 600  # 接收端预览
CODE_TTL = 3600  # 中转那边（relay.py 的 OFFER_SECS）要一起改
MAX_ERRORS = 3
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
MAX_BYTES = 512 * 1024
CHUNK = 24000
INVALID = "分享码有误或已失效。"


class TransferError(Exception):
    pass


def _password(code):
    # 与设备连接的六位临时密码分开，沿用 sharelink 的双向核对。
    return "hosts-v3/" + code


def _invite(tunnel):
    chan = None
    try:
        chan = tunnel.open_host_offer()
        chan.settimeout(6)
        buf = bytearray()
        while len(buf) < 3:
            part = chan.recv(3 - len(buf))
            if not part:
                raise EOFError
            buf.extend(part)
        route = buf.decode("ascii")
        if any(c not in ALPHABET for c in route):
            raise ValueError
        while True:
            code = route + "".join(secrets.choice(ALPHABET) for _ in range(3))
            if not code.isalpha() and not code.isdigit():
                return chan, code
    except (OSError, EOFError, ValueError, paramiko.SSHException):
        if chan is not None:
            chan.close()
        raise TransferError("暂时无法生成分享码，请检查中转连接后重试。") from None


def _authenticate(inner, code):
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
    seen = set()
    for row in rows:
        _require(isinstance(row, dict) and set(row) == {"alias", "user", "addrs", "password", "remark"})
        _require(all(isinstance(v, str) for k, v in row.items() if k != "addrs"))
        name = row["alias"]
        _require(sshconf._ALIAS.fullmatch(name) and not name.startswith("-") and not sshconf._hidden(name)
                 and name not in (".", "..", "__proto__", "prototype", "constructor") and name not in seen)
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
        seen.add(name)
    return rows


def _targets(hosts, aliases):
    # 多选时即便勾了整条链，也只发末端目标。单独选择一台则按目标机处理。
    index = {h["alias"].lower(): h for h in hosts}
    pending = [name.lower() for name in aliases]
    seen, jumps = set(), set()
    while pending:
        name = pending.pop()
        if name in seen or name not in index:
            continue
        seen.add(name)
        h = index[name]
        for via in [h["jump"], *(a.get("via") for a in h["addrs"])]:
            for part in (via or "").split(","):
                hop = part.strip().rsplit("@", 1)[-1].split(":", 1)[0].lower()
                if hop:
                    jumps.add(hop)
                    pending.append(hop)
    return [n for n in dict.fromkeys(aliases) if n.lower() not in jumps]


def _export(aliases):
    _require(isinstance(aliases, list) and 0 < len(aliases) <= 256 and all(isinstance(a, str) for a in aliases))
    with sshconf._LOCK:
        hosts = sshconf.list_hosts()
        passwords = sshconf._load_pw()
        rows = []
        for name in _targets(hosts, aliases):
            matches = [h for h in hosts if h["alias"] == name]
            if len(matches) != 1:
                raise TransferError("所选主机已不存在或别名重复，请刷新列表。")
            h = matches[0]
            if h["temp_share"]:
                raise TransferError("临时共享的电脑不能转分享。")
            if any(a.get("user", h["user"]) != h["user"] for a in h["addrs"]):
                raise TransferError("主机 %s 的地址有独立的用户，暂不能分享。" % name)
            rows.append({"alias": name, "user": h["user"], "remark": h["remark"],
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
    result = []
    for h in rows:
        src = name = h["alias"]
        i = 1
        while name.lower() in taken:
            i += 1
            suffix = "-%d" % i
            name = src[:64 - len(suffix)] + suffix
        taken.add(name.lower())
        result.append({**h, "alias": name})
    return result


def _same(rows):
    """每一行在本机有没有登录用户和地址都相同的主机，有就给出别名。只是提醒：两个内网里可能有同样的地址。"""
    have = {}
    for h in sshconf.list_hosts():
        if not h["temp_share"]:
            for a in h["addrs"]:
                have.setdefault((a.get("user", h["user"]), a["host"].lower(), a["port"]), h["alias"])
    return [next((have[k] for k in ((h["user"], a["host"].lower(), a["port"]) for a in h["addrs"]) if k in have), "") for h in rows]


def _view(rows, planned):
    same = _same(rows)
    return [{**{k: v for k, v in h.items() if k != "password"}, "has_password": bool(h["password"]),
             "source": rows[i]["alias"], "same": same[i]} for i, h in enumerate(planned)]


def _receive(code):
    if not isinstance(code, str) or not code.isascii():
        raise TransferError("请输入 6 位字母数字分享码。")
    code = re.sub(r"[\s-]", "", code).upper()
    if len(code) != 6 or any(c not in ALPHABET for c in code) or code.isalpha() or code.isdigit():
        raise TransferError("请输入 6 位字母数字分享码。")
    cfg = sharetunnel.CFG
    try:
        with socket.create_connection((cfg["host"], int(cfg["port"])), timeout=10) as sock, paramiko.Transport(sock) as outer:
            outer.banner_timeout = outer.auth_timeout = 10
            outer.start_client(timeout=10)
            outer.auth_publickey("_dial", paramiko.ECDSAKey.generate())
            chan = outer.open_channel("direct-tcpip", ("hosts:" + code[:3], 1), ("127.0.0.1", 0), timeout=12)
            with paramiko.Transport(chan) as inner:
                inner.banner_timeout = inner.auth_timeout = 10
                inner.start_client(timeout=10)
                _authenticate(inner, code)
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
    except (paramiko.AuthenticationException, paramiko.ChannelException):
        raise TransferError(INVALID) from None
    except (OSError, EOFError, paramiko.SSHException):
        raise TransferError("分享方不在线或连接失败，请检查分享码和网络。") from None
    return _clean(json.loads(data.decode("utf-8")))


class Transfers:
    """每台电脑各保留一份发送和接收预览，仅在内存中，退出不恢复。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._out = self._in = None
        self._why = ("", "expired")            # 上一份分享是怎么失效的：(id, 原因)

    def _end(self, why="expired"):
        if self._out:
            self._why = (self._out["id"], why if "data" in self._out else "claimed")
            self._out["channel"].close()
            self._out = None

    @staticmethod
    def _reason(o):
        # 中转到点也会关通道，前后差一两秒；离到期还早就断了，才是连接断了
        return "lost" if o["channel"].closed and o["until"] - time.monotonic() > 5 else "expired"

    @staticmethod
    def _expired(o):
        return time.monotonic() >= o["until"] or ("data" in o and o["channel"].closed)

    def expire(self, clear=False):
        with self._lock:
            if self._out and (clear or self._expired(self._out)):
                self._end("lost" if clear else self._reason(self._out))
            if clear or (self._in and time.monotonic() >= self._in["until"]):
                self._in = None

    def create(self, tunnel, aliases):
        data = _export(aliases)
        with self._lock:
            self._end()
            chan, code = _invite(tunnel)
            ticket = secrets.token_hex(12)
            self._out = {"id": ticket, "until": time.monotonic() + CODE_TTL, "channel": chan,
                         "password": _password(code), "data": data, "errors": 0}
            return {"id": ticket, "code": code, "seconds": CODE_TTL}

    def challenge(self):
        with self._lock:
            o = self._out
            if o and "data" in o and not self._expired(o):
                return o["id"], o["password"]
            return None, None

    def claim(self, ticket, verified):
        # 只对发起核对时那一份计数和消费。重新生成、关闭或超时均作废，包括并发中的请求。
        with self._lock:
            o = self._out
            if not o or ticket != o["id"] or "data" not in o or self._expired(o):
                return None
            if not verified:
                o["errors"] += 1
                if o["errors"] >= MAX_ERRORS:
                    self._end("locked")
                return None
            o["channel"].close()
            del o["password"]
            return o.pop("data")

    def status(self, ticket):
        """active 等人领 / claimed 领走了 / expired 到点或作废 / locked 输错太多次 / lost 和中转的连接断了"""
        with self._lock:
            o = self._out
            if not o or o["id"] != ticket:
                return self._why[1] if self._why[0] == ticket else "expired"
            if self._expired(o):
                return self._reason(o) if "data" in o else "claimed"
            return "active" if "data" in o else "claimed"

    def discard(self, ticket):
        with self._lock:
            if self._out and self._out["id"] == ticket:
                self._end()
            if self._in and self._in["id"] == ticket:
                self._in = None

    def preview(self, code):
        rows = _receive(code)
        with sshconf._LOCK:
            planned = _plan(rows)
            view = _view(rows, planned)
        ticket = secrets.token_hex(12)
        with self._lock:
            self._in = {"id": ticket, "until": time.monotonic() + TTL, "rows": rows, "planned": planned}
        return {"id": ticket, "hosts": view}

    def accept(self, ticket, names=None):
        """导入预览里的主机。names 是勾选的那几台（对方的别名），不给就是全部。没导成的留在预览里：分享码已经用掉，不能让用户重新去要。"""
        with self._lock:
            item = self._in
            if not item or item["id"] != ticket or time.monotonic() >= item["until"]:
                raise TransferError("预览已失效，请让对方重新生成分享码。")
            _require(names is None or isinstance(names, list))
            rows = item["rows"]
            pick = [i for i, h in enumerate(rows) if names is None or h["alias"] in names]
            _require(pick)
            with sshconf._LOCK:
                planned = _plan(rows)
                if any(planned[i] != item["planned"][i] for i in pick):
                    item["planned"] = planned
                    return {"ok": False, "hosts": _view(rows, planned), "error": "本机主机列表有变动，导入后的名字已更新，请再确认一次。"}
                saved = []
                for i in pick:
                    try:
                        sshconf.save_host(planned[i])
                    except Exception:
                        done = set(pick[:len(saved)])
                        item["rows"] = rest = [h for k, h in enumerate(rows) if k not in done]
                        item["planned"] = _plan(rest)
                        return {"ok": False, "saved": saved, "hosts": _view(rest, item["planned"]),
                                "error": "已导入 %d 台，写入 %s 失败，请检查本机 SSH 配置。" % (len(saved), planned[i]["alias"])}
                    saved.append(planned[i]["alias"])
                self._in = None
                return {"saved": saved}
