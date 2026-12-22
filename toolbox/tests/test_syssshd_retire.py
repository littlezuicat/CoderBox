# -*- coding: utf-8 -*-
"""旧版开过“系统 SSH”的电脑更新后自动撤干净：不停系统原有的 sshd、管理员确认只弹一次、映射删不掉下次再试。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py"))
from majing.core import syssshd  # noqa: E402


class Settings(dict):
    def set(self, k, v):
        self[k] = v


class Retire(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.set = Settings(sys_sshd=True)
        self.keys = os.path.join(self.dir.name, "authorized_keys")
        with open(self.keys, "w", encoding="utf-8") as f:
            f.write("ssh-ed25519 AAAA mine\nssh-ed25519 BBBB majing-devdisco\n")
        self.up = mock.Mock(return_value={"ok": True})
        self.drop = mock.Mock(return_value=True)
        for name, val in (("_data_dir", lambda: self.dir.name), ("_settings", lambda: self.set), ("_user_keys_file", lambda: self.keys),
                          ("_win_elevated", self.up), ("_drop_mapping", self.drop)):
            p = mock.patch.object(syssshd, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(syssshd.sys, "platform", "win32")
        p.start()
        self.addCleanup(p.stop)

    def test_existing_sshd_is_not_stopped(self):
        syssshd._save({"fresh": False, "admin": True, "ext_port": 1, "map_ip": "10.0.0.2"})
        syssshd.retire("123")
        self.assertFalse(self.set["sys_sshd"])
        self.assertFalse(self.up.call_args[0][0]["fresh"])
        with open(self.keys, encoding="utf-8") as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAA mine\n")
        self.assertEqual(syssshd._load(), {})

    def test_asks_once_and_retries_mapping(self):
        syssshd._save({"fresh": True, "admin": False, "ext_port": 1, "map_ip": "10.0.0.2"})
        self.up.return_value = {"ok": False, "cancelled": True}
        self.drop.return_value = False
        syssshd.retire("123")
        syssshd.retire("123")
        self.assertEqual(self.up.call_count, 1)
        self.assertEqual(self.drop.call_count, 2)
        self.drop.return_value = True
        syssshd.retire("123")
        self.assertEqual(syssshd._load(), {})

    def test_never_enabled_does_nothing(self):
        self.set["sys_sshd"] = False
        syssshd.retire("123")
        self.up.assert_not_called()
        self.drop.assert_not_called()
        with open(self.keys, encoding="utf-8") as f:
            self.assertIn("majing-devdisco", f.read())


if __name__ == "__main__":
    unittest.main()
