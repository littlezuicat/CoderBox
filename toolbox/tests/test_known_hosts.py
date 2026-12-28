# -*- coding: utf-8 -*-
"""连接成功后把指纹补进系统的 known_hosts：只在没有任何记录时追加。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

import paramiko

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))

from majing.core import sharetunnel, sshconn  # noqa: E402


class TrustKnownHost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = paramiko.ECDSAKey.generate()
        cls.b = paramiko.ECDSAKey.generate()
        cls.rsa = paramiko.RSAKey.generate(1024)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        p = mock.patch.dict(os.environ, {"CLAUDE_SSH_DIR": self.d})
        p.start()
        self.addCleanup(p.stop)
        self.kh = os.path.join(self.d, "known_hosts")

    def lines(self):
        if not os.path.exists(self.kh):
            return []
        with open(self.kh, encoding="utf-8") as f:
            return f.read().splitlines()

    def put(self, text):
        with open(self.kh, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_adds_once_and_openssh_format(self):
        sshconn._trust_openssh_known_host("Gpu.Example.org", 30028, self.a)
        sshconn._trust_openssh_known_host("gpu.example.org", 30028, self.a)
        sshconn._trust_openssh_known_host("10.0.0.2", 22, self.a)
        got = self.lines()
        self.assertEqual(len(got), 2)
        self.assertTrue(got[0].startswith("[gpu.example.org]:30028 ecdsa-sha2-nistp256 "))
        self.assertTrue(got[1].startswith("10.0.0.2 ecdsa-sha2-nistp256 "))

    def test_never_adds_beside_an_old_record(self):
        old = "[h]:30028 %s %s" % (self.a.get_name(), self.a.get_base64())        # 结尾没有换行
        for key in (self.b, self.rsa):
            self.put(old)
            sshconn._trust_openssh_known_host("h", 30028, key)
            self.assertEqual(self.lines(), [old])
        sshconn._trust_openssh_known_host("h", 22, self.b)                        # 端口不同是另一台
        self.assertEqual(self.lines()[0], old)
        self.assertEqual(len(self.lines()), 2)

    def test_hashed_and_marked_records_count(self):
        hashed = "%s %s %s\n" % (paramiko.HostKeys.hash_host("[h]:2222"), self.a.get_name(), self.a.get_base64())
        marked = "@revoked x,[h]:2222 %s %s\n" % (self.a.get_name(), self.a.get_base64())
        for old in (hashed, marked):
            self.put(old)
            sshconn._trust_openssh_known_host("h", 2222, self.b)
            self.assertEqual(self.lines(), old.splitlines())

    def test_skips_loopback_and_relay(self):
        for host in ("127.0.0.1", "localhost", "::1"):
            sshconn._trust_openssh_known_host(host, 50022, self.a)
        sshconn._trust_openssh_known_host(sharetunnel.CFG["host"], int(sharetunnel.CFG["port"]), self.a)
        self.assertEqual(self.lines(), [])


if __name__ == "__main__":
    unittest.main()
