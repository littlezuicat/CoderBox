# -*- coding: utf-8 -*-
"""主机的删除和换跳板：后台正在读配置时也要删得掉；同名的几段一起删；跳板不在列表里时也能换成别的。"""
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py"))
from majing.core import sshconf, sshhosts, sshpool  # noqa: E402


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.dict(os.environ, {"APPDATA": self.d, "CLAUDE_SSH_DIR": self.d})
        p.start()
        self.addCleanup(p.stop)

    def write(self, s):
        with open(os.path.join(self.d, "config"), "w", encoding="utf-8") as f:
            f.write(s)

    def names(self):
        return [h["alias"] for h in sshconf.list_hosts()]

    def test_delete_all_while_reading(self):
        stop, bad = threading.Event(), []

        def rd():
            while not stop.is_set():
                try:
                    sshconf.list_hosts()
                except Exception as e:                       # noqa: BLE001
                    bad.append(e)
                stop.wait(0.001)
        ts = [threading.Thread(target=rd) for _ in range(4)]
        [t.start() for t in ts]
        try:
            for _ in range(5):
                self.write("".join("Host h%d\n    HostName 10.0.0.%d\n\n" % (i, i) for i in range(12)))
                for i in range(12):
                    sshpool.delete_host("h%d" % i)
                self.assertEqual(self.names(), [])
        finally:
            stop.set()
            [t.join() for t in ts]
        self.assertEqual(bad, [])

    def test_delete_duplicate_blocks(self):
        self.write("Host a\n    HostName 10.0.0.1\n\n%s\nHost b\n    HostName 10.0.0.2\n\n%s\nHost a\n    HostName 10.0.0.3\n" % (sshconf.MARK, sshconf.MARK))
        sshpool.delete_host("a")
        self.assertEqual(self.names(), ["b"])

    def test_change_missing_jump(self):
        self.write("Host m\n    HostName 10.0.0.1\n    ProxyJump gone\n\nHost j\n    HostName 10.0.0.2\n")
        h = {"alias": "m", "addrs": [{"host": "10.0.0.1", "port": 22}], "user": "root"}
        self.assertEqual(sshconf.save_host({**h, "jump": "gone", "keep_jump": True}, "m")["jump"], "gone")
        self.assertEqual(sshconf.save_host({**h, "jump": "j"}, "m")["jump"], "j")
        self.write("Host m\n    HostName 10.0.0.1\n    ProxyJump gone\n")
        self.assertEqual(sshconf.save_host({**h, "jump": ""}, "m")["jump"], "")

    def test_batch_reports_failure(self):
        import api
        a = api.Api.__new__(api.Api)
        self.write("Host a\n    HostName 10.0.0.1\n\nHost b\n    HostName 10.0.0.2\n")
        real = sshpool.delete_host

        def fake(x):
            if x == "a":
                raise PermissionError(13, "x")
            return real(x)
        with mock.patch.object(sshhosts, "delete_host", fake), mock.patch("logging.Logger.exception"):
            r = a.ssh_delete_batch(["a", "b"])
        self.assertEqual((r["ok"], r["deleted"], r["failed"]), (False, ["b"], ["a"]))
        self.assertIn("占用", r["error"])


if __name__ == "__main__":
    unittest.main()
