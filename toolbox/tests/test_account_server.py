# -*- coding: utf-8 -*-
"""账号服务：注册登录、验证码、一对一绑定、码境老用户自动转、GitHub 授权流程。码境 / 短信 / 邮件 / GitHub 全是假的，真的起一个 HTTP 服务来测。"""
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib import request as urlreq
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("account_server", os.path.join(HERE, "..", "deploy", "account", "account_server.py"))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)

CL = {"legacy-token-alice-0001": {"id": "u1", "username": "alice", "display_name": "爱丽丝", "avatar_url": "/a/1.png"},
      "legacy-token-bob-000002": {"id": "u2", "username": "bob", "display_name": "鲍勃", "avatar_url": ""}}
CONTACT = {"legacy-token-alice-0001": {"phone": "13800000001", "email": "alice@example.com"}, "legacy-token-bob-000002": {"phone": "13800000001", "email": ""}}


class NoRedirect(urlreq.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.mails, self.down = [], False
        A.DATA, A._DB, A._KEY = self.dir, None, None
        for d in (A.CODES, A.PENDING, A.GRANTS, A.HITS, A.CL_CACHE):
            d.clear()
        oauth = {k: {**v, "id": "cid", "secret": "sec"} for k, v in A.OAUTH.items()}
        for name, val in (("fetch", self.fetch), ("gateway", self.gateway), ("send_mail", lambda to, code: self.mails.append((to, code))), ("PG_SECRET", "x"), ("CL_SECRET", "y"),
                          ("SMTP", dict.fromkeys(A.SMTP, "x")), ("OAUTH", oauth), ("log", lambda *a: None)):
            p = mock.patch.object(A, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.srv = A.Server(("127.0.0.1", 0), A.Handler)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.addCleanup(self.stop)

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        A._DB and A._DB.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def fetch(self, url, data=None, headers=None, **_):
        if url.startswith(A.CL_URL):
            if self.down:
                raise OSError("down")
            tok = headers["Cookie"].split("=", 1)[1]
            if tok not in CL:
                raise HTTPError(url, 401, "", {}, None)
            return json.dumps({"user": CL[tok]} if url.endswith("/me") else CONTACT[tok]).encode()
        if "access_token" in url:
            return b'{"access_token":"gh"}'
        if url.endswith("api.github.com/user"):
            return json.dumps({"id": 77, "login": "octo", "name": "Octo", "avatar_url": "https://avatars.githubusercontent.com/u/77"}).encode()
        return b"\xff\xd8\xff123"

    def gateway(self, path, p):
        return {"ok": True, "verified": p.get("code") == "123456"}

    def call(self, path, body=None, tok="", cookie="", raw=False):
        h = {"Content-Type": "application/json"}
        if tok:
            h["Authorization"] = "Bearer " + tok
        if cookie:
            h["Cookie"] = "a=1; coderland_session=" + cookie
        req = urlreq.Request(self.url + path, data=None if body is None else json.dumps(body).encode(), headers=h)
        try:
            r = urlreq.build_opener(NoRedirect).open(req, timeout=10)
        except HTTPError as e:
            r = e
        with r:
            data = r.read()
            return (r, data) if raw else (r.status if hasattr(r, "status") else r.code, json.loads(data))

    def good(self, *a, **kw):
        s, j = self.call(*a, **kw)
        self.assertEqual(s, 200, j)
        return j

    def reg(self, u="carol", pw="password1"):
        return self.good("/register", {"username": u, "password": pw, "name": "快乐的土豆"})

    def by_code(self, kind, target, code=None, path="/code/login", tok=""):
        A.CODES.clear()
        self.good("/code/send", {"kind": kind, "target": target})
        return self.call(path, {"kind": kind, "target": target, "code": code or (self.mails[-1][1] if kind == "email" else "123456"), "name": "随机名"}, tok=tok)


class Password(Base):
    def test_register_login_logout(self):
        r = self.reg()
        self.assertEqual((r["user"]["username"], r["user"]["display_name"], r["user"]["has_password"]), ("carol", "carol", True))
        self.assertEqual(self.call("/register", {"username": "CAROL", "password": "password1"})[1]["code"], "taken")
        self.assertEqual(self.call("/login", {"username": "carol", "password": "nope-nope"})[1]["code"], "wrong")
        self.assertEqual(self.call("/login", {"username": "ghost", "password": "nope-nope"})[1]["error"], self.call("/login", {"username": "carol", "password": "nope"})[1]["error"])
        t = self.good("/login", {"username": "Carol", "password": "password1"})["token"]
        self.assertEqual(self.good("/api/auth/me", cookie=t)["user"]["username"], "carol")
        self.good("/logout", {}, tok=t)
        self.assertEqual(self.call("/me", tok=t)[0], 401)
        self.assertEqual(self.call("/api/auth/me", cookie=t)[0], 401)
        self.good("/me", tok=r["token"])

    def test_bad_names(self):
        for u in ("ab", "123456789", "_dev", "a b c", "admin", "中文名", "x" * 33):
            self.assertEqual(self.call("/register", {"username": u, "password": "password1"})[1]["code"], "bad_username", u)
        self.assertEqual(self.call("/register", {"username": "okname", "password": "short"})[1]["code"], "bad_password")

    def test_brute_force_stops(self):
        self.reg()
        codes = [self.call("/login", {"username": "carol", "password": "bad-guess"})[1]["code"] for _ in range(11)]
        self.assertEqual(codes[-1], "rate_limited")
        self.assertEqual(self.call("/login", {"username": "carol", "password": "password1"})[0], 429)

    def test_change_password_signs_out_others(self):
        a, b = self.reg()["token"], self.good("/login", {"username": "carol", "password": "password1"})["token"]
        self.assertEqual(self.call("/password", {"old": "wrong-one", "password": "newpassword"}, tok=a)[1]["code"], "wrong")
        self.good("/password", {"old": "password1", "password": "newpassword"}, tok=a)
        self.assertEqual((self.call("/me", tok=a)[0], self.call("/me", tok=b)[0]), (200, 401))

    def test_nickname_is_gone(self):
        a = self.reg()["token"]
        self.assertEqual(self.call("/profile", {"name": "小明"}, tok=a)[1]["code"], "gone")
        self.good("/profile", {"username": "carol2"}, tok=a)
        self.assertEqual(self.good("/api/auth/me", cookie=a)["user"]["display_name"], "carol2")
        for w in A.ADJ:                                     # 自动起的名字要过得了自己的规则
            for n in A.NOUN:
                A.valid_uname(w + n + "999")

    def test_username_rename(self):
        a = self.reg()["token"]
        self.good("/profile", {"username": "carol2"}, tok=a)
        self.good("/profile", {"username": "carol3"}, tok=a)            # 想改几次改几次（2026-12-24 用户要求去掉 30 天限制）
        self.assertEqual(self.good("/me", tok=a)["user"]["username"], "carol3")
        self.reg("carol")                                               # 让出来的名字别人能用
        self.assertEqual(self.call("/profile", {"username": "carol"}, tok=a)[1]["code"], "taken")


class Codes(Base):
    def test_phone_auto_register_then_login(self):
        s, a = self.by_code("phone", "+86 138-0000-0009")
        self.assertTrue(s == 200 and a["created"])
        self.assertEqual((a["user"]["display_name"], a["user"]["links"]["phone"]), (a["user"]["username"], "138****0009"))
        self.assertRegex(a["user"]["username"], r"^[a-z]{6,20}\d{2,3}$")
        b = self.by_code("phone", "13800000009")[1]
        self.assertEqual((b["created"], b["user"]["id"]), (False, a["user"]["id"]))

    def test_email_code_wrong_and_single_use(self):
        self.good("/code/send", {"kind": "email", "target": "Me@Example.com"})
        to, code = self.mails[0]
        self.assertEqual(to, "me@example.com")
        self.assertEqual(self.call("/code/send", {"kind": "email", "target": "me@example.com"})[0], 429)
        body = {"kind": "email", "target": "me@example.com"}
        self.assertEqual(self.call("/code/login", {**body, "code": "000000" if code != "000000" else "111111"})[1]["code"], "wrong")
        self.good("/code/login", {**body, "code": code})
        self.assertEqual(self.call("/code/login", {**body, "code": code})[1]["code"], "code_expired")

    def test_email_guess_limit(self):
        self.good("/code/send", {"kind": "email", "target": "me@example.com"})
        code = self.mails[0][1]
        for i in range(5):
            self.call("/code/login", {"kind": "email", "target": "me@example.com", "code": "x"})
        self.assertEqual(self.call("/code/login", {"kind": "email", "target": "me@example.com", "code": code})[1]["code"], "code_expired")

    def test_bind_taken_and_password_by_phone(self):
        a, b = self.reg("carol"), self.reg("dave")
        self.assertEqual(self.by_code("phone", "13800000009", path="/bind", tok=a["token"])[0], 200)
        self.assertEqual(self.by_code("phone", "13800000009", path="/bind", tok=b["token"])[1]["code"], "taken")
        self.good("/login", {"username": "13800000009", "password": "password1"})
        t = self.by_code("phone", "13800000009")[1]          # 忘了密码：验证码登录后十分钟内不用旧密码
        self.assertFalse(t["user"]["need_old"])
        self.good("/password", {"password": "brand-new-pw"}, tok=t["token"])
        self.good("/login", {"username": "carol", "password": "brand-new-pw"})

    def test_cannot_remove_last_way_in(self):
        t = self.by_code("email", "me@example.com")[1]["token"]
        self.assertEqual(self.call("/unlink", {"kind": "email"}, tok=t)[1]["code"], "last")
        self.good("/password", {"password": "password1"}, tok=t)
        self.assertEqual(self.good("/unlink", {"kind": "email"}, tok=t)["user"]["links"], {})


class Coderland(Base):
    ALICE, BOB = CL

    def test_old_client_keeps_working(self):
        """老版本拿码境令牌来：编号沿用码境的，同步数据接得上；换成新令牌后还是同一个人。"""
        u = self.good("/api/auth/me", cookie=self.ALICE)["user"]
        self.assertEqual(u, {"id": "u1", "username": "alice", "display_name": "alice", "avatar_url": "https://code.zuicat.cn/a/1.png"})
        r = self.good("/coderland", {"token": self.ALICE})
        self.assertEqual((r["user"]["id"], r["created"], r["skipped"]), ("u1", False, []))
        self.assertEqual(r["user"]["links"], {"coderland": "alice", "phone": "138****0001", "email": "al****e@example.com"})
        self.assertEqual(self.good("/api/auth/me", cookie=r["token"])["user"], u)
        self.assertEqual(self.call("/api/auth/me", cookie="legacy-token-nobody-9")[0], 401)
        self.assertEqual(self.call("/me", tok=self.ALICE)[0], 401)

    def test_reserved_name_kept_for_coderland_user(self):
        with mock.patch.dict(CL[self.BOB], username="zuicat"):
            self.assertEqual(self.good("/api/auth/me", cookie=self.BOB)["user"]["username"], "zuicat")

    def test_contact_conflict_is_skipped(self):
        self.good("/coderland", {"token": self.ALICE})
        self.assertEqual(self.good("/coderland", {"token": self.BOB})["skipped"], ["phone"])

    def test_one_to_one(self):
        a, b = self.reg("carol"), self.reg("dave")
        r = self.good("/coderland", {"token": self.ALICE}, tok=a["token"])
        self.assertEqual((r["user"]["links"]["phone"], r["user"]["display_name"]), ("138****0001", "carol"))
        self.assertEqual(self.call("/coderland", {"token": self.ALICE}, tok=b["token"])[1]["code"], "taken")
        self.assertEqual(self.call("/coderland", {"token": self.BOB}, tok=a["token"])[1]["code"], "bound")
        self.assertEqual(self.good("/coderland", {"token": self.ALICE})["user"]["id"], a["user"]["id"])
        self.assertEqual(self.good("/api/auth/me", cookie=self.ALICE)["user"]["id"], a["user"]["id"])

    def test_bind_keeps_own_phone(self):
        a = self.reg("carol")
        self.by_code("phone", "13900000000", path="/bind", tok=a["token"])
        self.assertEqual(self.good("/coderland", {"token": self.ALICE}, tok=a["token"])["user"]["links"]["phone"], "139****0000")

    def test_stale_login_does_not_create_account(self):
        self.assertEqual(self.call("/coderland", {"token": self.ALICE}, tok="tb_stale")[0], 401)
        self.assertEqual(A.one("SELECT COUNT(*) FROM accounts")[0], 0)

    def test_unlink_then_login_is_new_account(self):
        r = self.good("/coderland", {"token": self.ALICE})
        self.good("/unlink", {"kind": "coderland"}, tok=r["token"])
        n = self.good("/coderland", {"token": self.ALICE})
        self.assertNotEqual(n["user"]["id"], "u1")
        self.assertEqual(n["user"]["username"], "alice2")

    def test_down_is_not_logged_out(self):
        self.down = True
        self.assertEqual(self.call("/api/auth/me", cookie=self.ALICE)[0], 503)

    def test_seed_holds_username(self):
        p = os.path.join(self.dir, "idx.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"u1": {"uid": "u1", "username": "alice", "name": "爱丽丝"}}, f)
        with mock.patch("builtins.print"):
            A.seed(p), A.seed(p)
        self.assertEqual(self.call("/register", {"username": "alice", "password": "password1"})[1]["code"], "taken")
        self.assertEqual(self.good("/coderland", {"token": self.ALICE})["user"]["id"], "u1")


class OAuth(Base):
    def go(self, tok="", **q):
        s = self.good("/oauth/start", {"provider": "github", "port": 50000}, tok=tok)
        state = parse_qs(urlsplit(s["url"]).query)["state"][0]
        r, _ = self.call("/oauth/github?" + "&".join("%s=%s" % kv for kv in {"code": "c", "state": state, **q}.items()), raw=True)
        return s["ticket"], r.headers.get("Location") or "", state

    def test_login(self):
        ticket, loc, state = self.go()
        self.assertTrue(loc.startswith("http://127.0.0.1:50000/?grant="))
        grant = loc.split("grant=")[1]
        r = self.good("/oauth/finish", {"ticket": ticket, "grant": grant})
        self.assertEqual((r["user"]["username"], r["user"]["links"], r["created"]), ("octo", {"github": "octo"}, True))
        self.assertEqual(self.call("/oauth/finish", {"ticket": ticket, "grant": grant})[1]["code"], "expired")
        self.assertEqual(self.call("/oauth/github?code=c&state=" + state, raw=True)[0].code, 400)
        me = self.good("/me", tok=r["token"])["user"]["avatar_url"]
        img, data = self.call(me[len(A.PUBLIC):], raw=True)
        self.assertEqual((data, img.headers["Content-Type"], img.headers.get_all("Cache-Control")), (b"\xff\xd8\xff123", "image/jpeg", ["public, max-age=31536000, immutable"]))

    def test_grant_needs_ticket(self):
        _, loc, _ = self.go()
        self.assertEqual(self.call("/oauth/finish", {"ticket": "other", "grant": loc.split("grant=")[1]})[1]["code"], "expired")

    def test_bind(self):
        a, b = self.reg("carol"), self.reg("dave")
        ticket, loc, _ = self.go(tok=a["token"])
        body = {"ticket": ticket, "grant": loc.split("grant=")[1]}
        self.assertEqual(self.good("/oauth/finish", body, tok=a["token"])["user"]["links"], {"github": "octo"})
        ticket, loc, _ = self.go(tok=b["token"])
        self.assertEqual(self.call("/oauth/finish", {"ticket": ticket, "grant": loc.split("grant=")[1]}, tok=b["token"])[1]["code"], "taken")

    def test_denied(self):
        s = self.good("/oauth/start", {"provider": "github", "port": 50000})
        state = parse_qs(urlsplit(s["url"]).query)["state"][0]
        self.assertTrue(self.call("/oauth/github?error=access_denied&state=" + state, raw=True)[0].headers["Location"].endswith("error=denied"))


class Misc(Base):
    def test_avatar_and_log(self):
        import base64
        import gzip
        t = self.reg()["token"]
        self.assertEqual(self.call("/avatar", {"image": "data:image/jpeg;base64," + base64.b64encode(b"<svg>").decode()}, tok=t)[1]["code"], "bad_image")
        u = self.good("/avatar", {"image": "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xffabc").decode()}, tok=t)["user"]
        self.assertTrue(u["avatar_url"].startswith(A.PUBLIC + "/avatar/"))
        self.assertTrue(self.good("/log", {"version": "9.9", "log_gz_b64": base64.b64encode(gzip.compress(b"hi")).decode()}, tok=t)["id"])
        self.assertEqual(self.call("/log", {"log_gz_b64": "aGk="}, tok=t)[0], 400)

    def test_no_plain_numbers_on_disk(self):
        self.by_code("phone", "13800000009")
        A.db().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(os.path.join(self.dir, "account.db"), "rb") as f:
            self.assertNotIn(b"13800000009", f.read())

    def test_concurrent_register(self):
        got = []
        ts = [threading.Thread(target=lambda: got.append(self.call("/register", {"username": "same", "password": "password1"})[0])) for _ in range(5)]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual(sorted(got), [200, 409, 409, 409, 409])


if __name__ == "__main__":
    unittest.main()
