# -*- coding: utf-8 -*-
"""服务器端只读小助手：真的起一个 Python 跑那段代码，核对应答、并发、读不到时的结果，以及断了以后不会卡住调用方。"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （顺带把 py 目录加进搜索路径）
from majing.core import sshagent, sshfs


def shut(f):
    try:
        f.close()
    except OSError:                                              # 进程已经没了，管道里还有没送出去的
        pass


class Chan:
    """把子进程的标准输入输出当成 SSH 通道用。"""

    def __init__(self, noise=b""):
        self.noise = noise

    def exec_command(self, _cmd):
        self.p = subprocess.Popen([sys.executable, "-u", "-c", sshagent.REMOTE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def settimeout(self, _t):
        pass

    def recv(self, n):
        if self.noise:
            b, self.noise = self.noise, b""
            return b
        return self.p.stdout.read1(n)

    def sendall(self, b):
        self.p.stdin.write(b)
        self.p.stdin.flush()

    def close(self):
        self.p.kill()


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.dir.cleanup)
        d = self.d = self.dir.name
        os.makedirs(os.path.join(d, "pkg", "sub"))
        for n, t in (("a.py", "x = 1\n"), ("pkg/__init__.py", ""), ("pkg/m.py", "y = 2\n"), ("big.bin", "z" * 3_000_000)):
            with open(os.path.join(d, n), "w", newline="") as f:
                f.write(t)
        self.subs = []
        ch = Chan(b"Welcome to Ubuntu\n")                         # 登录脚本先打印的东西不能搅乱应答
        self.a = sshagent.Agent(mock.Mock(open_session=lambda timeout=0: ch), self.subs.append)
        self.addCleanup(lambda: (ch.p.kill(), ch.p.wait(), shut(ch.p.stdin), shut(ch.p.stdout)))
        self.ch = ch
        self.assertTrue(self.a.ready.wait(10))

    def test_ls_and_children(self):
        r = sshagent.entries(self.a.call("ls", p=self.d, deep=True)[0]["e"])
        self.assertEqual([(e["name"], e["dir"]) for e in r], [("pkg", True), ("a.py", False), ("big.bin", False)])
        for _ in range(100):
            if self.subs:
                break
            time.sleep(0.02)
        self.assertEqual(sorted(x[0] for x in self.subs[0][os.path.join(self.d, "pkg")]), ["__init__.py", "m.py", "sub"])

    def test_read(self):
        h, body = self.a.call("read", p=os.path.join(self.d, "a.py"), max=sshagent.READ_LIMIT)
        self.assertEqual((h["size"], body), (6, b"x = 1\n"))
        self.assertEqual(self.a.call("read", p=os.path.join(self.d, "big.bin"), max=sshagent.READ_LIMIT)[0]["err"], "big")
        self.assertEqual(self.a.call("read", p=os.path.join(self.d, "no"), max=9)[0]["err"], "none")
        self.assertEqual(self.a.call("ls", p=os.path.join(self.d, "no"))[0]["err"], "none")

    def test_find(self):
        f = lambda *parts: self.a.call("find", roots=[self.d + "/x", self.d], parts=list(parts))[0]["path"]
        self.assertTrue(f("pkg", "m").endswith("m.py"))
        self.assertTrue(f("pkg").endswith("__init__.py"))
        self.assertIsNone(f("pkg", "nope"))

    def test_many_at_once(self):
        out = {}

        def one(i):
            p = os.path.join(self.d, "f%d.txt" % i)
            with open(p, "w") as f:
                f.write("n%d" % i)
            out[i] = self.a.call("read", p=p, max=100)[1]
        ts = [threading.Thread(target=one, args=(i,)) for i in range(40)]
        [t.start() for t in ts]
        [t.join(20) for t in ts]
        self.assertEqual(out, {i: b"n%d" % i for i in range(40)})

    def test_death_does_not_hang(self):
        self.ch.p.kill()
        self.ch.p.wait(5)
        t = time.time()
        self.assertIsNone(self.a.call("ls", p=self.d))
        self.assertLess(time.time() - t, 5)
        self.assertTrue(self.a.dead)

    def test_no_second_login_when_unreachable(self):
        n = []

        def fail(_a):
            n.append(1)
            raise ConnectionError("连不上")
        with mock.patch.object(sshfs, "_session", fail), mock.patch.object(sshfs, "_put_status", lambda *a: None):
            r = sshfs.fs_read_text("h", "/a.py")
        self.assertEqual((r["ok"], r["conn"], len(n)), (False, True, 1))


if __name__ == "__main__":
    unittest.main()
