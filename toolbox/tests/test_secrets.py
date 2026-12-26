# -*- coding: utf-8 -*-
"""密码不能明文落盘：主机密码加密存放、旧的明文迁走；日志里不出现密码、剪贴板和文件内容。"""
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing import log as mlog
from majing.core import sshconf
from majing.settings import settings

PW = "密Pa55-w0rd!"


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        p = mock.patch.object(sshconf, "_data_dir", lambda: self.d)
        p.start()
        self.addCleanup(p.stop)

    def _disk(self):
        return b"".join(open(os.path.join(self.d, n), "rb").read() for n in os.listdir(self.d))

    def test_round_trip_and_not_plain(self):
        self.assertEqual(sshconf._load_pw(), {})
        sshconf._store_pw({"a": PW, "b": ""})
        self.assertEqual(sshconf.get_password("a"), PW)
        if sys.platform == "win32":
            self.assertNotIn(PW.encode(), self._disk())
            self.assertNotIn(b"w0rd", self._disk())
            acl = subprocess.run(["icacls", sshconf._pw_path()], capture_output=True, text=True, errors="replace").stdout
            self.assertEqual(acl.count(":("), 1, "只有自己能读：" + acl)
        else:
            self.assertEqual(os.stat(sshconf._pw_path()).st_mode & 0o077, 0)

    def test_old_plain_file_moves_over(self):
        sshconf._store_pw({"a": "old", "keep": "k"})
        with open(sshconf._old_pw_path(), "w", encoding="utf-8") as f:
            json.dump({"a": PW, "c": "3"}, f)
        got = []
        ts = [threading.Thread(target=lambda: got.append(sshconf._load_pw())) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(got, [{"a": PW, "keep": "k", "c": "3"}] * 8, "几个线程同时读，谁也不能读到空的")
        self.assertFalse(os.path.exists(sshconf._old_pw_path()))
        self.assertEqual(sorted(os.listdir(self.d)), ["hosts_pw.bin"])

    def test_plain_stays_if_encrypt_fails(self):
        with open(sshconf._old_pw_path(), "w", encoding="utf-8") as f:
            json.dump({"a": PW}, f)
        with mock.patch.object(sshconf, "_protect", side_effect=OSError("x")):
            self.assertEqual(sshconf.get_password("a"), PW)
        self.assertTrue(os.path.exists(sshconf._old_pw_path()), "没加密成功就不能删")
        self.assertEqual(sshconf.get_password("a"), PW)
        self.assertFalse(os.path.exists(sshconf._old_pw_path()))

    def test_unreadable_file_is_kept(self):
        with open(sshconf._pw_path(), "wb") as f:
            f.write(b"W1broken")
        self.assertEqual(sshconf._load_pw(), {})
        sshconf._store_pw({"a": "1"})
        self.assertEqual(open(sshconf._pw_path() + ".bad", "rb").read(), b"W1broken")
        self.assertEqual(sshconf._load_pw(), {"a": "1"})


class FakeApi:
    def ssh_connect_share(self, code, alias="", password="", old_alias=""):
        return {"ok": True, "password": PW, "n": 1}

    def ssh_write_file(self, alias, path, text, encoding="utf-8"):
        return {"ok": True}

    def ssh_read_file(self, alias, path):
        return {"ok": True, "text": PW, "lines": [{"text": PW}], "size": 5}

    def clip_set(self, text):
        return True

    def settings_set(self, key, value):
        return True

    def ssh_save(self, h, old=None):
        return {"ok": False, "error": "没连上", "host": {"pw": PW}}


class LogTest(unittest.TestCase):
    def test_nothing_secret_is_logged(self):
        api, out = FakeApi(), []
        h = logging.Handler()
        h.emit = lambda r: out.append(r.getMessage())
        lg = logging.getLogger("majing.api")
        old = lg.level
        lg.addHandler(h)
        lg.setLevel(logging.DEBUG)
        try:
            mlog.wrap_api(api)
            api.ssh_connect_share("123456789", "zhang", PW)
            api.ssh_connect_share("123456789", password=PW)
            api.ssh_write_file("a", "/x/.env", PW)
            api.ssh_read_file("a", "/x/.env")
            api.clip_set(PW)
            api.settings_set("ai_token", PW)
            api.settings_set("theme", "dark")
            api.ssh_save({"alias": "a", "password": PW})
        finally:
            lg.removeHandler(h)
            lg.setLevel(old)
        text = "\n".join(out)
        self.assertEqual(len(out), 16)
        self.assertNotIn(PW, text)
        for keep in ('"123456789", "zhang", ***', "/x/.env", "（12字）", '"theme", "dark"', "没连上"):
            self.assertIn(keep.replace("12字", "%d字" % len(PW)), text)

    def test_old_logs_are_scrubbed_once(self):
        d = tempfile.mkdtemp()
        base, data = os.path.join(d, "app.log"), {}
        bad = '12-23 23:13:46.998 DEBUG [T] majing.api: → account_set_password("", "%s")\r\n' % PW
        good = '12-23 23:13:47.000 DEBUG [T] majing.api: → ssh_ls("a", "/")\r\n'
        ret = '12-23 23:13:48.000 DEBUG [T] majing.api: ← ssh_read_file 5 ms {"text": "%s"}\r\n' % PW
        for p in (base, base + ".2"):
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(bad + good + ret)
        with mock.patch.object(mlog, "log_path", lambda: base), mock.patch.object(settings, "get", lambda k, d=None: data.get(k, d)), mock.patch.object(settings, "set", data.__setitem__):
            mlog.scrub_old()
        for p in (base, base + ".2"):
            t = open(p, encoding="utf-8", newline="").read()
            self.assertNotIn(PW, t)
            self.assertIn(good, t)
            self.assertEqual(t.count("\n"), 3)
        self.assertTrue(data["log_scrubbed"])


if __name__ == "__main__":
    unittest.main()
