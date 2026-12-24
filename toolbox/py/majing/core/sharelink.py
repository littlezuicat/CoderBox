# -*- coding: utf-8 -*-
"""共享连接的端到端加密。

主控 ── 外层 SSH ──> 中转 ── 设备自己连上去的通道 ──> 被控
主控 ════════════ 里层 SSH（两台电脑直接协商，中转只搬字节）════════════ 被控

里层 SSH 防偷看，但防不了中转冒充对方：设备 ID 只有 9 位，造得出 ID 相同的密钥。所以第一次连要确认“里层对面真是那台电脑”：
· 填了一次性密码：CPace 那一类的密码核对（生成元由密码算出来，在 2048 位安全素数群里做 DH）。双方证明自己知道密码，而且说的是同一条里层 SSH。
  中转夹在中间时两边的会话编号不一样，核对必然不过；它每冒充一次只能猜一个密码，截下来的东西不能拿回去慢慢猜。
· 没填密码：两边显示同一个 6 位核对码，人对过了再点允许。被控先交承诺再亮随机数，中转没法凑出一样的码。
确认过就记下对方的主机公钥（pin），以后只认它，靠公钥登录。

身份就是公钥（uid = 公钥的哈希），没有账号；名字是对方自己报的，只用来显示。
消息走 SSH 的 keyboard-interactive，每条是一个 JSON。改协议要改 V，并同时想好旧版怎么提示。"""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets

import paramiko
from paramiko.kex_group14 import KexGroup14SHA256

log = logging.getLogger("majing.share")

V = 1
USER = "majing-join"                      # 加入时用的用户名；普通 ssh 客户端用的是设备 ID，不会走到这里看到一堆 JSON（paramiko 服务端读不到 submethods，只能靠用户名分）
P = KexGroup14SHA256.P                    # RFC 3526 的 2048 位安全素数
_LBL = b"majing-share-v1"


class Refused(Exception):
    """核对没通过，文字直接给用户看。"""


def _join(*parts):
    """每段带长度再拼，不同的切法拼不出一样的结果。"""
    return b"".join(len(p).to_bytes(4, "big") + p for p in parts)


def uid_of(key):
    return "k:" + hashlib.sha256(key.asbytes()).hexdigest()[:40]


def clean_name(s):
    """对方自己报的名字：去掉控制字符和会改变文字方向、看不见的字符，免得冒充界面上的别的文字。"""
    s = re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]", "", str(s or "")).strip()
    return s[:32] or "未命名"


def _base(password, sid):
    h = hashlib.shake_256(_join(_LBL, b"base", password.encode("utf-8"), sid)).digest(288)      # 比 P 多 256 位，取模的偏差可以忽略
    return pow(int.from_bytes(h, "big") % P, 2, P)       # 平方落在素数阶子群里


class Pake:
    """密码核对的一方。ctx 是双方都看得到的东西（会话编号、两边公钥），写进校验值里。"""

    def __init__(self, password, sid, ctx):
        self._x = secrets.randbits(512) | 1
        self._ctx = ctx
        self.y = pow(_base(password, sid), self._x, P)

    def keys(self, peer, client):
        """返回 (主控的校验值, 被控的校验值)。"""
        if not isinstance(peer, int) or not 1 < peer < P - 1:
            raise Refused("密码核对的数据不对。")
        k = pow(peer, self._x, P).to_bytes(256, "big")
        yc, ys = (self.y, peer) if client else (peer, self.y)
        m = hmac.new(k, _join(_LBL, b"key", self._ctx, yc.to_bytes(256, "big"), ys.to_bytes(256, "big")), hashlib.sha256).digest()
        return hmac.new(m, b"client", hashlib.sha256).hexdigest(), hmac.new(m, b"server", hashlib.sha256).hexdigest()


def _commit(nonce):
    return hashlib.sha256(_join(_LBL, b"commit", nonce)).hexdigest()


def check_code(ctx, nc, ns):
    """两边屏幕上的 6 位核对码。"""
    n = int.from_bytes(hashlib.sha256(_join(_LBL, b"code", ctx, nc, ns)).digest()[:8], "big") % 1000000
    return "%06d" % n


def _ctx(sid, server_key, client_key):
    return _join(sid, server_key.asbytes(), client_key.asbytes())


def _load(s):
    try:
        d = json.loads(s)
    except (ValueError, TypeError):
        d = None
    if not isinstance(d, dict):
        raise Refused("对方发来的内容看不懂，可能两边工具箱的版本不一样。")
    return d


def _num(v):
    if not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{1,512}", v):
        raise Refused("密码核对的数据不对。")
    return int(v, 16)


def _nonce(v):
    if not isinstance(v, str) or not re.fullmatch(r"[0-9a-f]{64}", v):
        raise Refused("对方发来的内容看不懂，可能两边工具箱的版本不一样。")
    return bytes.fromhex(v)


# ------------------------------------------------------------------ 主控
class ClientJoin:
    """第一次连（或带新密码续时间）时用：t.auth_interactive(USER, join)。
    成功后还要看 verified：假的对方可以直接说“登录成功”，那不算数。"""

    def __init__(self, t, key, name, password="", pinned=False, on_code=None):
        self.t, self.key, self.name, self.password = t, key, name, password
        self.on_code = on_code or (lambda code: None)
        self.pinned, self.verified = pinned, bool(pinned)
        self.error = None
        self._step, self._nc = 0, secrets.token_bytes(32)

    def __call__(self, title, instructions, prompts):
        try:
            if not prompts:
                return []
            return [json.dumps(self._answer(_load(prompts[0][0])))]
        except Refused as e:
            self.error = str(e)
            raise paramiko.AuthenticationException(self.error)

    def _answer(self, d):
        self._step += 1
        if self._step == 1:
            if d.get("v") != V:
                raise Refused("两边工具箱的版本不一样，请都更新到最新版。")
            sid, sk = self.t.session_id, self.t.get_remote_server_key()
            self._c, self._ctx = d.get("c"), _ctx(sid, sk, self.key)
            out = {"v": V, "key": "%s %s" % (self.key.get_name(), self.key.get_base64()), "name": self.name, "n": self._nc.hex(), "pinned": self.pinned,
                   "sig": base64.b64encode(self.key.sign_ssh_data(_join(_LBL, b"join", self._ctx)).asbytes()).decode()}
            if self.password:
                self._pake = Pake(self.password, sid, self._ctx)
                out["y"] = "%x" % self._pake.y
            return out
        if self.password:
            if self._step == 2:
                self._mc, self._ms = self._pake.keys(_num(d.get("y")), True)
                return {"m": self._mc}
            if self._step == 3 and hmac.compare_digest(str(d.get("m") or "").encode(), self._ms.encode()):
                self.verified = True
                return {}
        elif self._step == 2:
            ns = _nonce(d.get("n"))
            if _commit(ns) != self._c:
                raise Refused("对方电脑的身份核对没通过，连接可能被人动了手脚。")
            self.on_code(check_code(self._ctx, self._nc, ns))
            self.verified = True                             # 码对不对由两边的人看，被控那边点了允许才会登录成功
            return {}
        raise Refused("对方电脑的身份核对没通过，连接可能被人动了手脚。")


# ------------------------------------------------------------------ 被控
class ServerJoin:
    """一条连接的加入过程。srv 提供三件事（都可能堵住或拒绝）：
    join_known(who) 已经有授权、直接放行；join_pw() 现在的密码；join_pw_done(who, pw, ok) 密码核对完；join_ask(who, code, t) 等人点允许。
    who = {uid, name, key}。"""

    def __init__(self, srv, t, server_key):
        self.srv, self.t, self.server_key = srv, t, server_key
        self._step, self._ns = 0, secrets.token_bytes(32)

    def begin(self):
        return self._ask({"v": V, "c": _commit(self._ns)})

    @staticmethod
    def _ask(d):
        return paramiko.InteractiveQuery("", "", (json.dumps(d), False))

    def answer(self, responses):
        try:
            return self._next(_load(responses[0] if responses else ""))
        except Refused as e:
            log.info("拒绝一个连接：%s", e)
            return paramiko.AUTH_FAILED

    def _next(self, d):
        self._step += 1
        if self._step == 1:
            return self._hello(d)
        if self._step == 2 and self._pw is not None:
            ok = hmac.compare_digest(str(d.get("m") or "").encode(), self._mc.encode())
            self._ok = self.srv.join_pw_done(self.who, self._pw, ok)
            return self._ask({"m": self._ms}) if self._ok else paramiko.AUTH_FAILED
        if self._step == 3 and self._pw is not None and self._ok:
            return paramiko.AUTH_SUCCESSFUL if self.srv.join_enter(self.who, self.t) else paramiko.AUTH_FAILED
        if self._step == 2 and self._pw is None:
            ok = self.srv.join_ask(self.who, check_code(self._ctx, self._nc, self._ns), self.t)
            return paramiko.AUTH_SUCCESSFUL if ok and self.srv.join_enter(self.who, self.t) else paramiko.AUTH_FAILED
        return paramiko.AUTH_FAILED

    def _hello(self, d):
        if d.get("v") != V:
            raise Refused("版本不一样")
        try:
            kind, blob = str(d.get("key") or "").split()
            key = paramiko.PKey.from_type_string(kind, base64.b64decode(blob, validate=True))
            sig = paramiko.Message(base64.b64decode(str(d.get("sig") or ""), validate=True))
        except Exception:                                    # noqa: BLE001
            raise Refused("公钥不对")
        self._ctx = _ctx(self.t.session_id, self.server_key, key)
        try:
            good = key.verify_ssh_sig(_join(_LBL, b"join", self._ctx), sig)
        except Exception:                                    # noqa: BLE001
            good = False
        if not good:                                         # 公钥谁都能抄一份来报，签名对上才算是他
            raise Refused("签名不对")
        self.who = {"uid": uid_of(key), "name": clean_name(d.get("name")), "key": "%s %s" % (key.get_name(), key.get_base64())}
        self._nc, self._pw = _nonce(d.get("n")), None
        if d.get("y"):
            self._pw = self.srv.join_pw(self.who)            # 没在共享、已停用就是空的：照样走完一遍再说不对，不告诉对方是哪种
            p = Pake(self._pw or secrets.token_hex(16), self.t.session_id, self._ctx)
            self._mc, self._ms = p.keys(_num(d["y"]), False)
            return self._ask({"y": "%x" % p.y})
        if d.get("pinned") is True and self.srv.join_known(self.who):
            return paramiko.AUTH_SUCCESSFUL if self.srv.join_enter(self.who, self.t) else paramiko.AUTH_FAILED
        if not self.srv.join_may_ask(self.who):
            return paramiko.AUTH_FAILED
        return self._ask({"n": self._ns.hex()})
