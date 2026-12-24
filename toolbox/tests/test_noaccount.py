# -*- coding: utf-8 -*-
"""老版本升上来去掉账号：普通主机一台不少，靠账号才连得上的设备收走，改走设备通道的换回原来的连法。"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import noaccount, sshconf, sshhosts


class Upgrade(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = mock.patch.dict(os.environ, {"APPDATA": d, "CLAUDE_SSH_DIR": os.path.join(d, "ssh")})
        p.start()
        self.addCleanup(p.stop)
        os.makedirs(os.environ["CLAUDE_SSH_DIR"])
        self.d, self.cfg = sshconf._data_dir(), os.path.join(os.environ["CLAUDE_SSH_DIR"], "config")
        self.name = {}
        for q in (mock.patch.object(noaccount.settings, "set", self.name.__setitem__), mock.patch.object(noaccount.requests, "post")):
            q.start()
            self.addCleanup(q.stop)

    def put(self, name, data):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def old(self):
        relay = {"host": "code.zuicat.cn", "port": 41764}
        sshhosts.save_host({"alias": "gpu", "host": "10.0.0.5", "port": 22, "user": "root", "password": "pw"})
        for a, dev in (("office", "111111111"), ("lab", "222222222")):
            sshhosts.save_host({"alias": a, "host": relay["host"], "port": relay["port"], "user": dev, "addrs": [{"host": dev + ".rev.majing", "port": 1}, relay]})
        self.put("devdisco.json", {"moved": {"222222222": {"alias": "lab", "cloud": "lab", "host": "10.0.0.7", "port": 2222, "user": "me", "jump": "gone", "identity": "",
                                                          "addrs": [{"host": "10.0.0.7", "port": 2222}]}}})
        self.put("hostsync_meta.json", {"acct": "u1"})
        with open(os.path.join(self.d, "account.bin"), "wb") as f:
            f.write(b"P0tb_token")

    def test_upgrade(self):
        self.old()
        with open(self.cfg, encoding="utf-8") as f:
            before = f.read()
        me = mock.Mock()
        me.json.return_value = {"ok": True, "user": {"username": "zhang"}}
        with mock.patch.object(noaccount.requests, "get", return_value=me):
            self.assertTrue(noaccount.run())
        hs = {h["alias"]: h for h in sshhosts.list_hosts()}
        self.assertEqual(set(hs), {"gpu", "lab"})
        self.assertEqual((hs["lab"]["host"], hs["lab"]["port"], hs["lab"]["user"], hs["lab"]["jump"]), ("10.0.0.7", 2222, "me", ""))
        self.assertEqual(sshhosts.get_password("gpu"), "pw")
        self.assertEqual(self.name, {"nickname": "zhang"})
        left = os.listdir(self.d)
        self.assertFalse(set(noaccount.FILES) & set(left))
        bak = next(x for x in left if x.startswith("backup-account-"))
        with open(os.path.join(self.d, bak, "config"), encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(noaccount.run())                        # 只做一次

    def test_offline_still_signs_out(self):
        self.old()
        with mock.patch.object(noaccount.requests, "get", side_effect=noaccount.requests.ConnectionError()):
            noaccount.run()
        self.assertFalse(os.path.exists(os.path.join(self.d, "account.bin")))

    def test_never_signed_in(self):
        sshhosts.save_host({"alias": "gpu", "host": "10.0.0.5", "port": 22, "user": "root"})
        self.assertFalse(noaccount.run())
        self.assertFalse([x for x in os.listdir(self.d) if x.startswith("backup")])


if __name__ == "__main__":
    unittest.main()
