#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具箱账号服务（www.zuicat.cn/toolbox/api/account/，只监听本机回环，由 nginx 转进来）。只用标准库。

一个工具箱账号可以有：用户名 + 密码、手机号、邮箱、码境、GitHub、Google；任何一样都能拿来登录，没有账号就自动建一个。
每样东西只能属于一个工具箱账号，一个账号每样也只能绑一个（links 表的两个唯一约束保证，码境账号和工具箱账号因此是一对一）。

别的服务怎么认人：主机同步（vaultsync）和共享中转（tb-relay）拿着用户的令牌来问 GET /api/auth/me，
这里的回答和码境网站那个接口同一格式，所以它们只要把环境变量 AUTH_ME_URL 指到这里，代码不用改。
老版本工具箱拿的还是码境的令牌：这里替它们去码境核对，再换成对应的工具箱账号；没有就照码境的资料建一个，
账号编号直接沿用码境的用户编号，所以同步数据（按编号派生密钥）、绑定的公钥、分享记录都接得上。

手机号和邮箱只存打码后的样子和带密钥的摘要（查重、登录够用），数据库里没有完整的号码。
环境变量见 toolbox-account.service；测试见 tests/test_account_server.py。"""
import base64
import hashlib
import hmac
import html
import http.client
import json
import os
import re
import secrets
import smtplib
import socket
import sqlite3
import sys
import threading
import time
import zlib
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import request as urlreq
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit

E = os.environ.get
DATA = E("DATA_DIR", "/var/lib/toolbox-account")
PUBLIC = E("PUBLIC_URL", "https://www.zuicat.cn/toolbox/api/account").rstrip("/")
CL_URL = E("CODERLAND_URL", "http://127.0.0.1:8787").rstrip("/")           # 码境，本机直连
CL_PUBLIC = E("CODERLAND_PUBLIC", "https://code.zuicat.cn").rstrip("/")     # 头像地址用
CL_SECRET = E("CODERLAND_TOOLBOX_SECRET", "")                               # 取完整手机号/邮箱的内部接口用，和码境那边同一份
PG_SOCK, PG_SECRET = E("PG_SOCK", "/run/phone-gateway/gw.sock"), E("PG_SECRET", "")
SMTP = {k: E("CODERLAND_SMTP_" + k.upper(), "") for k in ("host", "port", "username", "password", "sender")}
OAUTH = {
    "github": {"id": E("GITHUB_CLIENT_ID", ""), "secret": E("GITHUB_CLIENT_SECRET", ""), "auth": "https://github.com/login/oauth/authorize",
               "token": "https://github.com/login/oauth/access_token", "me": "https://api.github.com/user", "scope": "", "label": "GitHub"},
    "google": {"id": E("GOOGLE_CLIENT_ID", ""), "secret": E("GOOGLE_CLIENT_SECRET", ""), "auth": "https://accounts.google.com/o/oauth2/v2/auth",
               "token": "https://oauth2.googleapis.com/token", "me": "https://openidconnect.googleapis.com/v1/userinfo", "scope": "openid email profile", "label": "Google"},
}
KINDS = {"phone": "手机号", "email": "邮箱", "coderland": "码境账号", "github": "GitHub 账号", "google": "Google 账号"}
COOKIE = "coderland_session"
UNAME = re.compile(r"[A-Za-z][A-Za-z0-9._-]{2,31}")                         # 自己起的；字母开头，免得和 9 位数字的设备 ID 撞
UNAME_OLD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")                  # 中转认得的（码境带过来的老用户名按这个放宽）
RESERVED = {"admin", "administrator", "root", "system", "official", "support", "coderland", "majing", "zuicat"}
ADJ = "happy lucky sunny sleepy brave gentle clever cozy merry jolly fluffy quiet witty nimble cheery mellow".split()      # 自动建的账号先叫 happypotato27 这样，用户可以改
NOUN = "potato panda otter mango kitten koala peach penguin pumpkin rabbit hedgehog dumpling walnut squirrel lemon cookie".split()
SESSION_TTL, UNAME_EVERY, FRESH = 180 * 86400, 30 * 86400, 600
CODE_TTL, CODE_RESEND, CODE_TRIES = 300, 60, 5
LOCK = threading.RLock()
PW_GATE = threading.BoundedSemaphore(4)                                     # scrypt 一次 16 MB，别让并发把内存吃光
CODES, PENDING, GRANTS, HITS, CL_CACHE = {}, {}, {}, {}, {}                 # 验证码、授权中、待领取、限频、码境核对缓存：都只在内存里
_DB = _KEY = None


class Bad(Exception):
    def __init__(self, error, code="bad_request", status=400, **extra):
        super().__init__(error)
        self.body, self.status = {"ok": False, "error": error, "code": code, **extra}, status


def log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 存储
def db():
    global _DB
    with LOCK:
        if _DB is None:
            os.makedirs(DATA, mode=0o700, exist_ok=True)
            _DB = sqlite3.connect(os.path.join(DATA, "account.db"), check_same_thread=False, isolation_level=None)
            _DB.row_factory = sqlite3.Row
            _DB.executescript("""
                PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, username TEXT NOT NULL, uname TEXT NOT NULL UNIQUE, uname_auto INTEGER NOT NULL DEFAULT 0,
                    uname_at INTEGER NOT NULL DEFAULT 0, name TEXT NOT NULL, bio TEXT NOT NULL DEFAULT '', avatar TEXT NOT NULL DEFAULT '', pw TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS links(kind TEXT NOT NULL, key TEXT NOT NULL, acct TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, label TEXT NOT NULL DEFAULT '',
                    at INTEGER NOT NULL, PRIMARY KEY(kind, key), UNIQUE(acct, kind));
                CREATE TABLE IF NOT EXISTS sessions(h TEXT PRIMARY KEY, acct TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, device TEXT NOT NULL DEFAULT '',
                    method TEXT NOT NULL, created INTEGER NOT NULL, seen INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS sessions_acct ON sessions(acct);""")
        return _DB


class tx:
    """写操作放在一个事务里；中途抛错就整个撤回。"""
    def __enter__(self):
        LOCK.acquire()
        try:
            c = db()
            c.execute("BEGIN IMMEDIATE")
            return c
        except BaseException:
            LOCK.release()
            raise

    def __exit__(self, et, *_):
        try:
            _DB.execute("ROLLBACK" if et else "COMMIT")
        finally:
            LOCK.release()


def one(sql, *a):
    with LOCK:
        return db().execute(sql, a).fetchone()


def digest(kind, value):
    """手机号、邮箱的带密钥摘要：同一个号码总是同一个值，拿到数据库也还原不出号码。"""
    global _KEY
    with LOCK:
        if _KEY is None:
            p = os.path.join(DATA, "digest.key")
            os.makedirs(DATA, mode=0o700, exist_ok=True)
            if not os.path.exists(p):
                fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(os.urandom(32))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(p + ".tmp", p)
            with open(p, "rb") as f:
                _KEY = f.read()
            if len(_KEY) != 32:
                raise RuntimeError("digest.key 损坏")
    return hmac.new(_KEY, ("%s:%s" % (kind, value)).encode(), hashlib.sha256).hexdigest()


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


# ---------------------------------------------------------------- 小工具
def limit(bucket, n, secs, text="操作太频繁，过一会儿再试。"):
    now = time.time()
    with LOCK:
        if len(HITS) > 20000:
            for k in [k for k, v in HITS.items() if not v or now - v[-1] > 86400]:
                HITS.pop(k, None)
        q = [t for t in HITS.get(bucket, ()) if now - t < secs]
        if len(q) >= n:
            raise Bad(text, "rate_limited", 429, retry_after=int(secs - (now - q[0])) + 1)
        HITS[bucket] = q + [now]


def text(v, n):
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(v or "")).split())[:n]


def norm(kind, v):
    v = str(v or "").strip()
    if kind == "phone":
        v = re.sub(r"[\s()-]", "", v)
        v = v[3:] if v.startswith("+86") else v
        if not re.fullmatch(r"1[3-9]\d{9}", v):
            raise Bad("手机号格式不对。")
        return v
    if kind == "email":
        v = v.lower()
        if len(v) > 120 or not re.fullmatch(r"[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+", v):
            raise Bad("邮箱格式不对。")
        return v
    raise Bad("不支持这种方式。")


def mask(kind, v):
    if kind == "phone":
        return v[:3] + "****" + v[-4:]
    a, b = v.rsplit("@", 1)
    return (a[:2] + "****" + a[-1:] if len(a) > 3 else a[:1] + "***") + "@" + b


def hash_pw(pw, salt=None):
    salt = salt or os.urandom(16)
    with PW_GATE:
        return "s1$%s$%s" % (salt.hex(), hashlib.scrypt(pw.encode(), salt=salt, n=1 << 14, r=8, p=1, dklen=32).hex())


def check_pw(pw, saved):
    parts = (saved or "s1$%s$" % ("00" * 16)).split("$")                    # 没有这个人也照样算一遍，免得看快慢就能猜出哪些用户名存在
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(parts[1])), saved or "-")


def valid_pw(pw):
    if not isinstance(pw, str) or not 8 <= len(pw) <= 128:
        raise Bad("密码要 8 位以上。", "bad_password")
    return pw


def valid_uname(u):
    u = str(u or "").strip()
    if not UNAME.fullmatch(u):
        raise Bad("用户名要 3–32 位，字母开头，只能用字母、数字、点、横线和下划线。", "bad_username")
    if u.lower() in RESERVED:
        raise Bad("这个用户名不能用。", "bad_username")
    return u


def fetch(url, data=None, headers=None, timeout=15, limit_bytes=1_500_000):
    with urlreq.urlopen(urlreq.Request(url, data=data, headers={"User-Agent": "MajingToolbox-account", "Accept": "application/json", **(headers or {})}), timeout=timeout) as r:
        return r.read(limit_bytes)


# ---------------------------------------------------------------- 账号
def free_uname(c, want="", known=False):
    """给自动建的账号找一个没人用的用户名：想要的那个能用就用它，不行加数字，再不行随机。known：码境上已经在用的名字，保留名单不拦（zuicat 本人就叫这个）。"""
    want = str(want or "")
    if UNAME_OLD.fullmatch(want) and (known or want.lower() not in RESERVED):
        for u in [want] + ["%s%d" % (want[:29], i) for i in range(2, 30)]:
            if not c.execute("SELECT 1 FROM accounts WHERE uname=?", (u.lower(),)).fetchone():
                return u, u != want
    while True:
        u = "%s%s%d" % (secrets.choice(ADJ), secrets.choice(NOUN), 10 + secrets.randbelow(990))
        if not c.execute("SELECT 1 FROM accounts WHERE uname=?", (u,)).fetchone():
            return u, True


def create(c, uname="", aid="", avatar="", pw="", exact=False, known=False):
    now = int(time.time())
    if exact:
        if c.execute("SELECT 1 FROM accounts WHERE uname=?", (uname.lower(),)).fetchone():
            raise Bad("这个用户名已经有人用了。", "taken", 409)
        auto = False
    else:
        uname, auto = free_uname(c, uname, known)
    if not aid or c.execute("SELECT 1 FROM accounts WHERE id=?", (aid,)).fetchone():
        aid = "tb" + secrets.token_hex(8)
    c.execute("INSERT INTO accounts(id,username,uname,uname_auto,uname_at,name,avatar,pw,created) VALUES(?,?,?,?,0,?,?,?,?)",
              (aid, uname, uname.lower(), int(auto), uname, avatar, pw, now))
    return aid


def owner(c, kind, key):
    r = c.execute("SELECT acct FROM links WHERE kind=? AND key=?", (kind, key)).fetchone()
    return r["acct"] if r else None


def link(c, acct, kind, key, label, replace=False):
    """把手机号 / 邮箱 / 第三方账号绑到 acct。已经是别人的就拒绝。"""
    who = owner(c, kind, key)
    if who == acct:
        c.execute("UPDATE links SET label=? WHERE kind=? AND key=?", (label, kind, key))
        return
    if who:
        raise Bad("这个%s已经绑在别的工具箱账号上了，用它直接登录就是那个账号。" % KINDS[kind], "taken", 409)
    cur = c.execute("SELECT 1 FROM links WHERE acct=? AND kind=?", (acct, kind)).fetchone()
    if cur and not replace:
        raise Bad("已经绑过一个%s了，先解绑再换。" % KINDS[kind], "bound", 409)
    c.execute("DELETE FROM links WHERE acct=? AND kind=?", (acct, kind))
    c.execute("INSERT INTO links VALUES(?,?,?,?,?)", (kind, key, acct, label, int(time.time())))


def new_session(c, acct, device, method):
    tok, now = "tb_" + secrets.token_urlsafe(32), int(time.time())
    c.execute("DELETE FROM sessions WHERE seen<?", (now - SESSION_TTL,))
    c.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?)", (sha(tok), acct, text(device, 60), method, now, now))
    return tok


def session(token):
    if not token or not token.startswith("tb_"):
        return None
    now = int(time.time())
    with LOCK:
        s = one("SELECT * FROM sessions WHERE h=?", sha(token))
        if not s or now - s["seen"] > SESSION_TTL:
            return None
        if now - s["seen"] > 3600:
            db().execute("UPDATE sessions SET seen=? WHERE h=?", (now, s["h"]))
        return s


def brief(acct):
    """昵称 2026-12-23 并进了用户名（用户要求）：display_name 只为兼容旧客户端、中转和同步，永远等于用户名。表里的 name 列不再读。"""
    a = one("SELECT * FROM accounts WHERE id=?", acct)
    return {"id": a["id"], "username": a["username"], "display_name": a["username"], "avatar_url": a["avatar"]}


def full(acct, s=None):
    with LOCK:
        a = one("SELECT * FROM accounts WHERE id=?", acct)
        links = {r["kind"]: r["label"] for r in db().execute("SELECT kind,label FROM links WHERE acct=?", (acct,))}
    wait = 0 if a["uname_auto"] else max(0, a["uname_at"] + UNAME_EVERY - int(time.time()))
    return {**brief(acct), "bio": a["bio"], "has_password": bool(a["pw"]), "need_old": bool(a["pw"]) and not fresh(s), "links": links, "username_wait": wait}


def fresh(s):
    """刚用验证码或第三方登录的十分钟内，改密码不用再输旧密码（忘了密码就靠这个找回）。"""
    return bool(s) and s["method"] != "password" and time.time() - s["created"] < FRESH


def signed_in(c, acct, body, method, **extra):
    return {"ok": True, "token": new_session(c, acct, body.get("device"), method), "_acct": acct, **extra}


# ---------------------------------------------------------------- 码境
def cl_user(token):
    """拿码境的令牌问它是谁。无效返回 None；连不上抛 Bad(503)。"""
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,512}", token or ""):
        return None
    h, now = sha(token), time.time()
    hit = CL_CACHE.get(h)
    if hit and hit[0] > now:
        return hit[1]
    try:
        u = json.loads(fetch(CL_URL + "/api/auth/me", headers={"Cookie": "%s=%s" % (COOKIE, token), "Origin": CL_PUBLIC}, timeout=8, limit_bytes=20_000_000)).get("user") or {}
    except HTTPError as e:
        if e.code in (401, 403):
            return None
        raise Bad("码境暂时连不上，过一会儿再试。", "upstream", 503)
    except (URLError, ValueError, OSError):
        raise Bad("码境暂时连不上，过一会儿再试。", "upstream", 503)
    if not u.get("id"):
        return None
    av = str(u.get("avatar_url") or "")
    out = {"id": str(u["id"]), "username": str(u.get("username") or ""), "name": str(u.get("display_name") or u.get("username") or ""), "avatar": CL_PUBLIC + av if av.startswith("/") else av}
    if len(CL_CACHE) > 500:
        CL_CACHE.clear()
    CL_CACHE[h] = (now + 60, out)
    return out


def cl_account(c, u):
    """码境用户对应的工具箱账号；没有就照码境的资料建一个（编号沿用码境的，老数据接得上）。返回 (账号编号, 是不是新建的)。"""
    acct = owner(c, "coderland", u["id"])
    if acct:
        return acct, False
    acct = create(c, u["username"], aid=u["id"], avatar=u["avatar"], known=True)
    link(c, acct, "coderland", u["id"], u["username"] or u["name"])
    log("码境用户转成工具箱账号", acct)
    return acct, True


def cl_contacts(token):
    """码境上验证过的手机号、邮箱（内部接口，要两边约定的密钥）。取不到就当没有，不耽误登录。"""
    if not CL_SECRET:
        return {}
    try:
        r = json.loads(fetch(CL_URL + "/api/internal/toolbox/contact", headers={"Cookie": "%s=%s" % (COOKIE, token), "X-Toolbox-Secret": CL_SECRET}, timeout=8))
    except (URLError, ValueError, OSError) as e:
        log("取码境联系方式失败", type(e).__name__)
        return {}
    out = {}
    for k in ("phone", "email"):
        try:
            out[k] = norm(k, r.get(k)) if r.get(k) else ""
        except Bad:
            pass
    return {k: v for k, v in out.items() if v}


def fill_from_cl(c, acct, u, contacts):
    """绑定码境后把头像、手机号、邮箱补过来：只补空的；号码已经在别的工具箱账号上就跳过，返回跳过了哪些。"""
    skipped = []
    if u["avatar"]:
        c.execute("UPDATE accounts SET avatar=? WHERE id=? AND (avatar='' OR avatar LIKE ?)", (u["avatar"], acct, CL_PUBLIC + "/%"))
    for k, v in contacts.items():
        if c.execute("SELECT 1 FROM links WHERE acct=? AND kind=?", (acct, k)).fetchone():
            continue
        try:
            link(c, acct, k, digest(k, v), mask(k, v))
        except Bad:
            skipped.append(k)
    return skipped


def resolve(token):
    """任意一种令牌 → 工具箱账号编号；无效返回 None。"""
    s = session(token)
    if s:
        return s["acct"]
    if not token or token.startswith("tb_"):
        return None
    u = cl_user(token)
    if not u:
        return None
    r = one("SELECT acct FROM links WHERE kind='coderland' AND key=?", u["id"])
    if r:
        return r["acct"]
    with tx() as c:
        return cl_account(c, u)[0]


def op_coderland(body, s):
    """用码境登录（s 为空）或绑定到当前账号。"""
    tok = str(body.get("token") or "")
    u = cl_user(tok)
    if not u:
        raise Bad("码境登录已过期，请重新授权。", "cl_expired", 403)       # 不用 401：那个只表示工具箱自己的登录失效
    contacts = cl_contacts(tok)
    with tx() as c:
        if s:
            link(c, s["acct"], "coderland", u["id"], u["username"] or u["name"])
            return {"ok": True, "_acct": s["acct"], "skipped": fill_from_cl(c, s["acct"], u, contacts)}
        acct, created = cl_account(c, u)
        return signed_in(c, acct, body, "coderland", created=created, skipped=fill_from_cl(c, acct, u, contacts))


# ---------------------------------------------------------------- 密码
def op_register(body, _):
    uname, pw = valid_uname(body.get("username")), valid_pw(body.get("password"))
    limit("reg", 60, 3600)
    limit("reg:" + dev(body), 6, 3600)
    h = hash_pw(pw)
    with tx() as c:
        acct = create(c, uname, pw=h, exact=True)
        return signed_in(c, acct, body, "password", created=True)


def op_login(body, _):
    """账号一栏填用户名、手机号、邮箱都行。"""
    who, pw = str(body.get("username") or "").strip(), str(body.get("password") or "")
    if not who or not pw:
        raise Bad("账号和密码都要填。")
    bucket = "pw:" + who.lower()[:120]
    limit(bucket, 10, 900, "密码错太多次了，过一会儿再试，或者用别的方式登录。")
    limit("pw", 600, 600)
    a = one("SELECT id,pw FROM accounts WHERE uname=?", who.lower())
    if not a:
        for k in ("phone", "email"):
            try:
                a = a or one("SELECT a.id,a.pw FROM links l JOIN accounts a ON a.id=l.acct WHERE l.kind=? AND l.key=?", k, digest(k, norm(k, who)))
            except Bad:
                pass
    if not check_pw(pw[:128], a["pw"] if a else ""):
        raise Bad("账号或密码不对。", "wrong", 403)
    HITS.pop(bucket, None)
    with tx() as c:
        return signed_in(c, a["id"], body, "password")


def op_password(body, s):
    new = valid_pw(body.get("password"))
    a = one("SELECT pw FROM accounts WHERE id=?", s["acct"])
    if a["pw"] and not fresh(s):
        limit("old:" + s["acct"], 8, 900, "旧密码错太多次了，过一会儿再试。")
        if not check_pw(str(body.get("old") or "")[:128], a["pw"]):
            raise Bad("旧密码不对。", "wrong", 403)
    h = hash_pw(new)
    with tx() as c:
        c.execute("UPDATE accounts SET pw=? WHERE id=?", (h, s["acct"]))
        if a["pw"]:
            c.execute("DELETE FROM sessions WHERE acct=? AND h<>?", (s["acct"], s["h"]))      # 改密码：别的设备都要重新登录
    return {"ok": True, "_acct": s["acct"]}


# ---------------------------------------------------------------- 验证码
def dev(body):
    return sha(str(body.get("device_id") or "?"))[:16]


def gateway(path, payload):
    """短信网关（同一台机器上的 phone-gateway，走 unix socket）。"""
    conn = http.client.HTTPConnection("localhost", timeout=15)
    try:
        conn.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.sock.settimeout(15)
        conn.sock.connect(PG_SOCK)
        conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json", "X-Gateway-Secret": PG_SECRET})
        return json.loads(conn.getresponse().read(65536))
    except (OSError, ValueError, AttributeError) as e:
        log("短信网关", type(e).__name__)
        raise Bad("短信暂时发不出去，过一会儿再试。", "upstream", 503)
    finally:
        conn.close()


PG_ERR = {"too_frequent": "刚发过一条，等一分钟再发。", "phone_daily_limit": "这个号码今天的短信次数用完了，明天再试。", "ip_limit": "短信发得太频繁，过一会儿再试。",
          "busy": "今天的短信额度用完了，换别的方式登录。", "too_many_attempts": "验证码错太多次了，等五分钟再试。"}


def send_mail(to, code):
    m = EmailMessage()
    m["From"] = formataddr(("码境工具箱", SMTP["sender"] or SMTP["username"]))
    m["To"], m["Subject"], m["Date"], m["Auto-Submitted"] = to, "码境工具箱验证码 " + code, formatdate(localtime=True), "auto-generated"
    m["Message-ID"] = make_msgid(domain=(SMTP["sender"] or SMTP["username"]).rsplit("@", 1)[-1])
    m.set_content("你的验证码是 %s，5 分钟内有效。\n\n不是你本人操作的话，不用理会这封邮件，也别把验证码告诉别人。\n\n码境工具箱" % code)
    with smtplib.SMTP_SSL(SMTP["host"], int(SMTP["port"] or 465), timeout=12) as s:
        s.login(SMTP["username"], SMTP["password"])
        s.send_message(m)


def op_code_send(body, _):
    kind = body.get("kind")
    v = norm(kind, body.get("target"))
    if not providers()[kind]:
        raise Bad("这种方式暂时用不了。", "unsupported", 503)
    key = (kind, digest(kind, v))
    with LOCK:
        last = CODES.get(key)
        if last and time.time() - last["sent"] < CODE_RESEND:
            raise Bad("刚发过，等一分钟再发。", "rate_limited", 429, retry_after=int(CODE_RESEND - (time.time() - last["sent"])) + 1)
        # 公网请求都经隧道进来，看不到真实来源，只能按号码、设备和总量限
        limit("send:%s:%s" % key, 6, 86400, "今天发得太多了，明天再试。")
        limit("send:" + dev(body), 10, 3600)
        limit("send:" + kind, 60, 3600)
        rec = CODES[key] = {"sent": time.time(), "tries": 0, "code": "%06d" % secrets.randbelow(1000000) if kind == "email" else ""}
        for k in [k for k, r in CODES.items() if time.time() - r["sent"] > CODE_TTL]:
            CODES.pop(k, None)
    try:
        if kind == "phone":
            r = gateway("/v1/send", {"phone": v, "ip": "tb-" + dev(body)})
            if not r.get("ok"):
                raise Bad(PG_ERR.get(r.get("error"), "短信没发出去，过一会儿再试。"), "rate_limited" if r.get("error") in PG_ERR else "upstream", 429 if r.get("error") in PG_ERR else 503)
        else:
            send_mail(v, rec["code"])
    except (OSError, smtplib.SMTPException) as e:
        CODES.pop(key, None)
        log("邮件没发出去", type(e).__name__)
        raise Bad("邮件没发出去，检查邮箱地址，或者过一会儿再试。", "upstream", 503)
    except Bad:
        CODES.pop(key, None)
        raise
    return {"ok": True, "expires_in": CODE_TTL, "resend_in": CODE_RESEND}


def verify(kind, v, code, body):
    """核对验证码；不对就抛错。用过即废。"""
    code, key = re.sub(r"\D", "", str(code or "")), (kind, digest(kind, v))
    with LOCK:
        rec = CODES.get(key)
        if not rec or time.time() - rec["sent"] > CODE_TTL:
            raise Bad("验证码过期了，重新发一次。", "code_expired")
        if rec["tries"] >= CODE_TRIES:
            raise Bad("验证码错太多次了，重新发一次。", "code_expired")
        rec["tries"] += 1
        left = CODE_TRIES - rec["tries"]
    if kind == "phone":
        r = gateway("/v1/check", {"phone": v, "code": code, "ip": "tb-" + dev(body)})
        if not r.get("ok"):
            raise Bad(PG_ERR.get(r.get("error"), "验证码暂时核对不了，过一会儿再试。"), "upstream", 503)
        good = r.get("verified") is True
    else:
        good = len(code) == 6 and hmac.compare_digest(code, rec["code"])
    if not good:
        raise Bad("验证码不对，还能试 %d 次。" % left if left else "验证码错太多次了，重新发一次。", "wrong")
    with LOCK:
        if CODES.get(key) is not rec:                       # 同一个码被两个请求同时拿来用：只认第一个
            raise Bad("验证码过期了，重新发一次。", "code_expired")
        CODES.pop(key)


def op_code_login(body, _):
    kind = body.get("kind")
    v = norm(kind, body.get("target"))
    verify(kind, v, body.get("code"), body)
    with tx() as c:
        acct = owner(c, kind, digest(kind, v))
        created = not acct
        if created:
            acct = create(c)
            link(c, acct, kind, digest(kind, v), mask(kind, v))
        return signed_in(c, acct, body, kind, created=created)


def op_bind(body, s):
    kind = body.get("kind")
    v = norm(kind, body.get("target"))
    verify(kind, v, body.get("code"), body)
    with tx() as c:
        link(c, s["acct"], kind, digest(kind, v), mask(kind, v), replace=True)
    return {"ok": True, "_acct": s["acct"]}


def op_unlink(body, s):
    kind = body.get("kind")
    if kind not in KINDS:
        raise Bad("没有这种绑定。")
    with tx() as c:
        n = c.execute("SELECT COUNT(*) FROM links WHERE acct=? AND kind<>?", (s["acct"], kind)).fetchone()[0]
        if not n and not c.execute("SELECT pw FROM accounts WHERE id=?", (s["acct"],)).fetchone()["pw"]:
            raise Bad("这是唯一的登录方式，先设个密码再解绑。", "last", 409)
        c.execute("DELETE FROM links WHERE acct=? AND kind=?", (s["acct"], kind))
    return {"ok": True, "_acct": s["acct"]}


# ---------------------------------------------------------------- GitHub / Google
# 授权结果交给「发起授权的那台电脑」：浏览器最后跳回 127.0.0.1 上工具箱自己开的端口，带一次性的 grant；
# 工具箱用手里的 ticket 加 grant 才换得到登录。别人把授权链接发给你、你点了同意，结果也只会落在你自己电脑上，骗不走账号。
def op_oauth_start(body, s):
    p = body.get("provider")
    if not providers().get(p) or p not in OAUTH:
        raise Bad("这种方式暂时用不了。", "unsupported", 503)
    try:
        port = int(body.get("port"))
    except (TypeError, ValueError):
        port = 0
    if not 1024 <= port <= 65535:
        raise Bad("参数不对。")
    limit("oauth", 300, 600)
    state, ticket, now = secrets.token_urlsafe(24), secrets.token_urlsafe(32), time.time()
    with LOCK:
        for d in (PENDING, GRANTS):
            for k in [k for k, r in d.items() if r["exp"] < now]:
                d.pop(k, None)
        PENDING[state] = {"provider": p, "port": port, "ticket": sha(ticket), "acct": s["acct"] if s else None, "exp": now + 600}
    q = {"client_id": OAUTH[p]["id"], "redirect_uri": "%s/oauth/%s" % (PUBLIC, p), "state": state, "response_type": "code"}
    if OAUTH[p]["scope"]:
        q["scope"] = OAUTH[p]["scope"]
    if p == "google":
        q["prompt"] = "select_account"
    return {"ok": True, "url": OAUTH[p]["auth"] + "?" + urlencode(q), "ticket": ticket, "expires_in": 600}


def oauth_identity(p, code):
    cfg = OAUTH[p]
    data = urlencode({"client_id": cfg["id"], "client_secret": cfg["secret"], "code": code, "redirect_uri": "%s/oauth/%s" % (PUBLIC, p), "grant_type": "authorization_code"}).encode()
    tok = json.loads(fetch(cfg["token"], data, timeout=25)).get("access_token")
    if not tok:
        raise ValueError("no access_token")
    u = json.loads(fetch(cfg["me"], headers={"Authorization": "Bearer " + tok}, timeout=20))
    if p == "github":
        return {"key": str(int(u["id"])), "label": str(u.get("login") or ""), "uname": str(u.get("login") or ""), "name": str(u.get("name") or u.get("login") or ""), "pic": str(u.get("avatar_url") or "")}
    mail = str(u.get("email") or "")
    return {"key": str(u["sub"]), "label": mask("email", mail) if "@" in mail else str(u.get("name") or ""), "uname": "", "name": str(u.get("name") or ""), "pic": str(u.get("picture") or "")}


def oauth_callback(p, q):
    """浏览器授权完回到这里。返回要跳去的本机地址；state 不认识返回 None。"""
    get = lambda k: (q.get(k) or [""])[0]
    with LOCK:
        rec = PENDING.get(get("state"))
        if not rec or rec["provider"] != p or rec["exp"] < time.time():
            return None
        PENDING.pop(get("state"))
    back = "http://127.0.0.1:%d/?" % rec["port"]
    if not get("code"):
        return back + "error=denied"
    try:
        who = oauth_identity(p, get("code"))
    except Exception as e:                                   # noqa: BLE001
        log("授权换身份失败", p, type(e).__name__, getattr(e, "code", ""))
        return back + "error=upstream"
    grant = secrets.token_urlsafe(32)
    with LOCK:
        GRANTS[sha(grant)] = {**rec, "who": who, "exp": time.time() + 120}
    return back + "grant=" + grant


def op_oauth_finish(body, s):
    with LOCK:
        g = GRANTS.pop(sha(str(body.get("grant") or "")), None)
    if not g or g["exp"] < time.time() or not hmac.compare_digest(g["ticket"], sha(str(body.get("ticket") or ""))):
        raise Bad("授权已过期，请重新来一次。", "expired")
    p, who = g["provider"], g["who"]
    if g["acct"] and (not s or s["acct"] != g["acct"]):
        raise Bad("登录的账号变了，请重新绑定。", "expired")
    if g["acct"]:
        with tx() as c:
            link(c, g["acct"], p, who["key"], who["label"])
        return {"ok": True, "_acct": g["acct"]}
    with tx() as c:
        acct = owner(c, p, who["key"])
        created = not acct
        if created:
            acct = create(c, who["uname"])
            link(c, acct, p, who["key"], who["label"])
        out = signed_in(c, acct, body, p, created=created)
    if created and who["pic"]:
        try:
            pic(acct, who["pic"])
        except Exception as e:                               # noqa: BLE001
            log("头像没取到", p, type(e).__name__)
    return out


# ---------------------------------------------------------------- 资料
def save_avatar(acct, raw):
    ext = "jpg" if raw[:3] == b"\xff\xd8\xff" else "png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else ""
    if not ext or len(raw) > 600_000:
        raise Bad("图片格式不对或太大。", "bad_image")
    d, stem = os.path.join(DATA, "avatars"), sha("avatar:" + acct)[:24]
    os.makedirs(d, mode=0o700, exist_ok=True)
    fn = "%s-%s.%s" % (stem, secrets.token_hex(4), ext)
    with open(os.path.join(d, fn), "wb") as f:
        f.write(raw)
    with LOCK:
        db().execute("UPDATE accounts SET avatar=? WHERE id=?", ("%s/avatar/%s" % (PUBLIC, fn), acct))
    for old in os.listdir(d):
        if old.startswith(stem + "-") and old != fn:
            try:
                os.remove(os.path.join(d, old))
            except OSError:
                pass


def pic(acct, url):
    """GitHub / Google 的头像存一份到这里（国内经常打不开那两家的图床）。只认这两家的域名。"""
    host = urlsplit(url).hostname or ""
    if urlsplit(url).scheme == "https" and (host.endswith(".githubusercontent.com") or host.endswith(".googleusercontent.com")):
        save_avatar(acct, fetch(url, timeout=8, limit_bytes=600_001))


def op_avatar(body, s):
    limit("avatar:" + s["acct"], 20, 3600)
    m = re.fullmatch(r"data:image/(?:jpeg|png);base64,([A-Za-z0-9+/=]+)", str(body.get("image") or ""))
    try:
        raw = base64.b64decode(m.group(1), validate=True) if m else b""
    except ValueError:
        raw = b""
    save_avatar(s["acct"], raw)
    return {"ok": True, "_acct": s["acct"]}


def op_profile(body, s):
    with tx() as c:
        a = c.execute("SELECT * FROM accounts WHERE id=?", (s["acct"],)).fetchone()
        if "name" in body:
            raise Bad("昵称已经并进用户名了，更新工具箱后改用户名就行。", "gone", 410)      # 2.1.19 还有昵称这一栏
        if "bio" in body:
            c.execute("UPDATE accounts SET bio=? WHERE id=?", (text(body["bio"], 240), a["id"]))
        if "username" in body and str(body["username"]).strip() != a["username"]:
            u, now = valid_uname(body["username"]), int(time.time())
            if not a["uname_auto"] and now - a["uname_at"] < UNAME_EVERY:
                raise Bad("用户名 30 天只能改一次，%d 天后再来。" % -(-(a["uname_at"] + UNAME_EVERY - now) // 86400), "too_soon", 409)
            if u.lower() != a["uname"] and c.execute("SELECT 1 FROM accounts WHERE uname=?", (u.lower(),)).fetchone():
                raise Bad("这个用户名已经有人用了。", "taken", 409)
            c.execute("UPDATE accounts SET username=?, uname=?, uname_auto=0, uname_at=? WHERE id=?", (u, u.lower(), now, a["id"]))
    return {"ok": True, "_acct": s["acct"]}


def op_logout(_, s):
    with LOCK:
        db().execute("DELETE FROM sessions WHERE h=?", (s["h"],))
    return {"ok": True}


def op_log(body, s):
    """工具箱「上传日志」（已打码的 gzip）。每个账号只留最近 40 份。看：zcat <DATA>/logs/<用户名-编号>/<文件>"""
    limit("log:" + s["acct"], 12, 3600, "上传太频繁，过一会儿再试。")
    try:
        gz = base64.b64decode(str(body.get("log_gz_b64") or ""), validate=True)
        d = zlib.decompressobj(31)
        out = d.decompress(gz, 12_000_001)
    except (ValueError, zlib.error):
        raise Bad("日志格式不对。")
    if not out or len(out) > 12_000_000:
        raise Bad("日志是空的或者太大。")
    safe = lambda v, n: re.sub(r"[^A-Za-z0-9._-]", "_", str(v or ""))[:n]
    u = brief(s["acct"])
    folder = os.path.join(DATA, "logs", "%s-%s" % (safe(u["username"], 32), safe(u["id"], 40)))
    os.makedirs(folder, mode=0o700, exist_ok=True)
    name = "%s-v%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), safe(body.get("version"), 24) or "unknown", secrets.token_hex(2))
    with open(os.path.join(folder, name + ".log.gz"), "wb") as f:
        f.write(gz)
    for old in sorted(os.listdir(folder))[:-40]:
        os.remove(os.path.join(folder, old))
    return {"ok": True, "id": name}


def providers():
    return {"phone": bool(PG_SECRET), "email": bool(SMTP["host"] and SMTP["username"] and SMTP["password"]), "coderland": True, **{k: bool(v["id"] and v["secret"]) for k, v in OAUTH.items()}}


# ---------------------------------------------------------------- HTTP
# 路径 -> (处理函数, 要不要登录：True 必须 / None 有就用 / False 不看)
ROUTES = {
    "/register": (op_register, False), "/login": (op_login, False), "/code/send": (op_code_send, False), "/code/login": (op_code_login, False),
    "/coderland": (op_coderland, None), "/oauth/start": (op_oauth_start, None), "/oauth/finish": (op_oauth_finish, None),
    "/bind": (op_bind, True), "/unlink": (op_unlink, True), "/password": (op_password, True), "/profile": (op_profile, True), "/avatar": (op_avatar, True),
    "/logout": (op_logout, True), "/log": (op_log, True),
}
PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>码境工具箱</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.7 system-ui,"Microsoft YaHei",sans-serif;background:#f5f6fa;color:#2b2d3a}p{padding:28px 36px;background:#fff;border-radius:16px;margin:24px}
@media(prefers-color-scheme:dark){body{background:#2e303d;color:#e6e6ef}p{background:#282a36}}</style><p>%s</p></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "toolbox-account", "", 30

    def log_message(self, *a):                               # 不记访问日志：地址里可能有授权码
        pass

    def reply(self, status, body, ctype="application/json; charset=utf-8", extra=()):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), *extra):
            if k == "Cache-Control" and any(e[0] == k for e in extra) and (k, v) not in extra:
                continue
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def bearer(self):
        a = self.headers.get("Authorization") or ""
        return a[7:].strip() if a.startswith("Bearer ") else ""

    def run(self, fn):
        try:
            fn()
        except Bad as e:
            self.reply(e.status, e.body)
        except (BrokenPipeError, ConnectionError, socket.timeout):
            self.close_connection = True
        except Exception as e:                               # noqa: BLE001
            log("出错", self.command, urlsplit(self.path).path, type(e).__name__, str(e)[:160])
            self.reply(500, {"ok": False, "error": "服务器出错了，过一会儿再试。", "code": "internal"})

    def do_GET(self):
        self.run(self._get)

    def _get(self):
        u = urlsplit(self.path)
        if u.path == "/api/auth/me":                         # 给 vaultsync、tb-relay 用，和码境网站的同名接口同一格式
            m = re.search(r"(?:^|;\s*)%s=([^;]+)" % COOKIE, self.headers.get("Cookie") or "")
            acct = resolve(self.bearer() or (m.group(1) if m else ""))
            return self.reply(200, {"user": brief(acct)}) if acct else self.reply(401, {"error": "未登录。"})
        if u.path == "/me":
            s = session(self.bearer())
            if not s:
                raise Bad("登录已过期，请重新登录。", "expired", 401)
            return self.reply(200, {"ok": True, "user": full(s["acct"], s)})
        if u.path == "/providers":
            return self.reply(200, {"ok": True, **providers()})
        if u.path == "/health":
            one("SELECT 1")
            return self.reply(200, {"ok": True})
        m = re.fullmatch(r"/avatar/([0-9a-f]{24}-[0-9a-f]{8}\.(jpg|png))", u.path)
        if m:
            try:
                with open(os.path.join(DATA, "avatars", m.group(1)), "rb") as f:
                    raw = f.read()
            except OSError:
                return self.reply(404, {"ok": False, "error": "没有这张图。"})
            return self.reply(200, raw, "image/jpeg" if m.group(2) == "jpg" else "image/png", (("Cache-Control", "public, max-age=31536000, immutable"),))
        m = re.fullmatch(r"/oauth/(github|google)", u.path)
        if m:
            to = oauth_callback(m.group(1), parse_qs(u.query))
            if to:
                return self.reply(302, b"", "text/plain", (("Location", to),))
            return self.reply(400, (PAGE.replace("%s", html.escape("授权已过期，请回到工具箱重新来一次。"))).encode(), "text/html; charset=utf-8")
        self.reply(404, {"ok": False, "error": "没有这个接口。", "code": "unsupported"})

    def do_POST(self):
        self.run(self._post)

    def _post(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= 1_000_000:
            self.close_connection = True
            raise Bad("请求太大。", status=413)
        raw = self.rfile.read(n)
        route = ROUTES.get(urlsplit(self.path).path)
        if not route:
            return self.reply(404, {"ok": False, "error": "没有这个接口。", "code": "unsupported"})
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise Bad("请求内容不对。")
        fn, need = route
        s = session(self.bearer()) if need is not False else None
        if not s and (need or self.bearer() and need is None):   # 带着失效的登录来绑定：不能当成“没登录”去新建账号
            raise Bad("登录已过期，请重新登录。", "expired", 401)
        out = fn(body, s)
        acct = out.pop("_acct", None)
        if acct:
            out["user"] = full(acct, session(out["token"]) if out.get("token") else s)
        self.reply(200, out)


class Server(ThreadingHTTPServer):
    daemon_threads, request_queue_size, allow_reuse_address = True, 64, os.name != "nt"


def seed(path):
    """上线前跑一次：把主机同步里已有的用户先建好，用户名就不会被新注册的人占走。
    只在一个账号都没有时才导：上线以后那份名单里也会有纯工具箱账号，再导就会给它们建出多余的账号。"""
    if one("SELECT 1 FROM accounts"):
        return print("已经有账号了，不用导")
    with open(path, encoding="utf-8") as f:
        idx = json.load(f)
    n = 0
    for r in (idx.values() if isinstance(idx, dict) else idx):
        if isinstance(r, dict) and r.get("uid") and r.get("username"):
            with tx() as c:
                n += cl_account(c, {"id": str(r["uid"]), "username": str(r["username"]), "name": str(r.get("name") or r["username"]), "avatar": str(r.get("avatar") or "")})[1]
    print("新建 %d 个，现在一共 %d 个" % (n, one("SELECT COUNT(*) FROM accounts")[0]))


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) == 3 and sys.argv[1] == "--seed":
        seed(sys.argv[2])
    else:
        db()
        addr = (E("LISTEN_HOST", "127.0.0.1"), int(E("LISTEN_PORT", "8796")))
        log("监听 %s:%d" % addr, "可用的登录方式", ",".join(k for k, v in providers().items() if v))
        Server(addr, Handler).serve_forever()
