# -*- coding: utf-8 -*-
"""工具箱这边的账号模块：连一个真起的账号服务，走登录、老凭证自动换新、浏览器授权跳回本机端口、退出。"""
import os
import tempfile
import threading
import unittest
from unittest import mock
from urllib import request as urlreq
from urllib.parse import parse_qs, urlsplit

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import test_account_server as T
from majing.core import account as ac

UA = "9.9"
ALICE = list(T.CL)[0]


class Client(T.Base):
    def setUp(self):
        super().setUp()
        self.box, self.dropped = tempfile.TemporaryDirectory(), []
        self.addCleanup(self.box.cleanup)
        p = mock.patch("majing.core.sshhosts.unbind_relay_key")      # 退出登录会通知中转：不拦住就会真的连线上，把本机公钥解绑（2026-12-23 出过）
        p.start()
        self.addCleanup(p.stop)
        for name, val in (("API", self.url), ("_path", lambda: os.path.join(self.box.name, "account.bin")), ("_drop_cl", self.dropped.append),
                          ("_me", lambda: {"device": "pc", "device_id": "d1"}), ("guest_name", lambda: "快乐的土豆")):
            p = mock.patch.object(ac, name, val)
            p.start()
            self.addCleanup(p.stop)

    def test_password_flow(self):
        self.assertEqual(ac.status(UA), {"bound": False, "name": "快乐的土豆"})
        self.assertEqual(ac.register(UA, "x", "password1")["code"], "bad_username")
        self.assertEqual(ac.register(UA, "carol", "password1")["status"], {"bound": True, "name": "carol", "username": "carol", "avatar": ""})
        d = ac.set_username(UA, "carol2")
        self.assertEqual((d["name"], d["has_password"], d["links"]), ("carol2", True, {}))
        self.assertEqual(ac.unbind(UA)["status"]["bound"], False)
        self.assertIsNone(ac.token())
        self.assertEqual(ac.detail(UA)["code"], "unbound")
        self.assertTrue(ac.login(UA, "carol2", "password1")["ok"])

    def test_old_token_is_swapped_once(self):
        ac._save(ALICE)
        self.assertEqual(ac.status(UA)["username"], "alice")
        self.assertTrue(ac.token().startswith("tb_"))
        self.assertEqual(self.dropped, [ALICE])
        self.assertEqual(self.good("/api/auth/me", cookie=ac.token())["user"]["id"], "u1")

    def test_old_token_expired_or_offline(self):
        ac._save("legacy-token-nobody-9")
        self.assertTrue(ac.status(UA)["expired"])
        self.assertIsNone(ac.token())
        ac._save(ALICE)
        self.down = True
        self.assertEqual(ac.status(UA), {"bound": True, "offline": True})
        self.assertEqual(ac.token(), ALICE)                  # 码境连不上：凭证留着，下次再换

    def test_kicked_out_keeps_other_process_token(self):
        ac.register(UA, "carol", "password1")
        old = ac.token()
        self.good("/logout", {}, tok=old)
        real = ac._http

        def swap(method, path, ua, body=None, tok=None, timeout=20):
            r = real(method, path, ua, body, tok, timeout)
            ac._save("tb_from_cli")                          # 就在这时命令行那边重新登录了
            return r
        with mock.patch.object(ac, "_http", swap):
            self.assertTrue(ac.status(UA)["expired"])
        self.assertEqual(ac.token(), "tb_from_cli")

    def browser(self, url, **q):
        """假装用户在浏览器里点了同意：GitHub 跳回服务，服务再跳回本机端口。"""
        state = parse_qs(urlsplit(url).query)["state"][0]
        r, _ = self.call("/oauth/github?" + "&".join("%s=%s" % kv for kv in {"state": state, **(q or {"code": "c"})}.items()), raw=True)
        with urlreq.urlopen(r.headers["Location"], timeout=10) as p:
            return p.read().decode()

    def oauth(self, bind=False, **q):
        rec, page = ac.oauth_start(UA, "github", bind), []
        self.assertTrue(rec["ok"], rec)
        t = threading.Thread(target=lambda: page.append(self.browser(rec["url"], **q)))
        t.start()
        r = ac.oauth_wait(rec, UA, lambda: True)
        t.join()
        return r, page[0]

    def test_github_login_then_bind(self):
        r, page = self.oauth()
        self.assertEqual((r["state"], r["status"]["username"]), ("ok", "octo"))
        self.assertIn("登录好了", page)
        ac.unbind(UA)
        ac.register(UA, "carol", "password1")
        r, _ = self.oauth(True)
        self.assertEqual((r["state"], "别的工具箱账号" in r["error"]), ("error", True))
        self.assertEqual(ac.status(UA)["username"], "carol")

    def test_github_denied_and_cancel(self):
        self.assertEqual(self.oauth(error="access_denied")[0]["state"], "denied")
        self.assertEqual(ac.oauth_wait(ac.oauth_start(UA, "github"), UA, lambda: False)["state"], "cancel")

    def test_server_gone(self):
        with mock.patch.object(ac, "API", "http://127.0.0.1:9"):
            self.assertEqual(ac.login(UA, "a", "b")["code"], "network")


class ApiGlue(Client):
    """接口层：登录后要通知界面、让同步和中转换上新账号；浏览器授权的结果走事件。"""
    def setUp(self):
        super().setUp()
        import api
        self.a = object.__new__(api.Api)
        self.events, self.entered = [], threading.Event()
        self.got = threading.Event()
        self.a._emit = lambda t, d=None: (self.events.append((t, d)), self.got.set())
        self.a._thread = lambda fn, *x: threading.Thread(target=fn, args=x, daemon=True).start()
        self.a._share = mock.Mock(on=True, sessions=[])
        self.a._acct_entered = self.entered.set
        self.pages = []
        self.a.open_url = lambda u: threading.Thread(target=lambda: self.pages.append(self.browser(u)), daemon=True).start()

    def test_signin_and_rename(self):
        self.a.account_register("carol", "password1")
        t, d = self.events[-1]
        self.assertEqual((t, d["state"], d["status"]["username"], d["entered"]), ("account:event", "ok", "carol", True))
        self.assertTrue(self.entered.wait(5))
        self.a.account_set_username("carol2")
        self.assertEqual(self.events[-1][1]["status"], {"bound": True, "name": "carol2", "username": "carol2", "avatar": ""})
        self.a._share.refresh_tunnel.assert_called_once()
        self.assertFalse(self.a.account_signin("carol2", "nope-nope")["ok"])
        self.assertEqual(len(self.events), 2)

    def test_web_login(self):
        self.assertTrue(self.a.account_web("github")["ok"])
        self.assertTrue(self.got.wait(10))
        self.assertEqual(self.events[0][1]["status"]["username"], "octo")

    def test_web_bind(self):
        self.a.account_register("carol", "password1")
        self.got.clear()
        self.assertTrue(self.a.account_web("github", True)["ok"])
        self.assertTrue(self.got.wait(10))
        self.assertEqual((self.events[-1][1]["entered"], self.a.account_detail()["links"]), (False, {"github": "octo"}))


class GuestName(unittest.TestCase):
    def test_fixed_until_changed(self):
        from majing.settings import Settings
        with tempfile.TemporaryDirectory() as d, mock.patch("majing.settings._path", lambda: os.path.join(d, "s.json")):
            with mock.patch("majing.settings.settings", Settings()) as s:
                s.data = {}
                n = ac.guest_name()
                self.assertRegex(n, r"^[a-z]{6,20}[1-9][0-9]{1,2}$")
                self.assertEqual(ac.guest_name(), n)
                self.assertEqual(ac.set_guest_name("  小  明 "), "小 明")
                self.assertEqual(ac.set_guest_name(""), "小 明")
                s.data["nickname"] = "贪睡的松饼"                       # 以前随机起的中文名，换成英文并记住
                n = ac.guest_name()
                self.assertTrue(n.isascii() and ac.guest_name() == n, n)
                s.data["nickname"] = "小明的土豆"                       # 自己起的不动
                self.assertEqual(ac.guest_name(), "小明的土豆")


del T.Password, T.Codes, T.Coderland, T.OAuth, T.Misc      # 只借它的假服务器，用例在那边已经跑过

if __name__ == "__main__":
    unittest.main()
