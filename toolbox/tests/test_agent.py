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
from majing.core import sshagent, sshfs, sshfs_base, sshfs_edit, sshfs_list, sshfs_ops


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
        self.subs, self.chg, self.gone = [], [], []
        ch = Chan(b"Welcome to Ubuntu\n")                         # 登录脚本先打印的东西不能搅乱应答
        self.a = sshagent.Agent(mock.Mock(open_session=lambda timeout=0: ch), self.subs.append, lambda f, g: (self.chg.extend(f), self.gone.extend(g)))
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

    def test_move(self):
        d, j = self.d, os.path.join
        os.makedirs(j(d, "to"))
        open(j(d, "to", "a.py"), "w").close()
        h = self.a.call("mv", ps=[j(d, "a.py"), j(d, "没有"), j(d, "pkg")], d=j(d, "to"))[0]
        self.assertEqual([os.path.basename(b) for _a, b in h["pairs"]], ["a (2).py", "pkg"], "同名加序号；中间一个没成，后面的照移")
        self.assertEqual(h["err1"][:2], ["none", "没有"])
        self.assertEqual({k: sorted(x[0] for x in v) for k, v in h["dirs"].items()}, {d: ["big.bin", "to"], j(d, "to"): ["a (2).py", "a.py", "pkg"]})

    def test_watch(self):
        d, j = self.d, os.path.join
        self.a.call("ls", p=d)
        self.a.call("ls", p=j(d, "pkg", "sub"))
        self.a.call("watch", ds=[d, j(d, "pkg", "sub")], fs=[j(d, "a.py")])
        time.sleep(1.5)
        self.assertEqual((self.subs, self.chg, self.gone), ([], [], []), "没变化就不出声")
        open(j(d, "new.txt"), "w").close()
        os.rmdir(j(d, "pkg", "sub"))
        with open(j(d, "a.py"), "w") as f:
            f.write("x = 1234\n")
        for _ in range(60):
            if self.subs and self.chg and self.gone:
                break
            time.sleep(0.05)
        self.assertIn("new.txt", [x[0] for x in self.subs[0][d]])
        self.assertEqual(self.chg[0][0], j(d, "a.py"))
        self.assertEqual(self.gone, [j(d, "pkg", "sub")])

    def test_watch_deleted_file(self):
        d, j = self.d, os.path.join
        a, never = j(d, "a.py"), j(d, "没有这个文件夹", "LICENSE")
        self.a.call("watch", ds=[], fs=[a, never])
        for _ in range(80):
            if self.chg:
                break
            time.sleep(0.05)
        self.assertEqual(self.chg, [[never, 0, -1]], "本来就没有的也要说一声")
        self.chg.clear()
        os.remove(a)
        for _ in range(80):
            if self.chg:
                break
            time.sleep(0.05)
        self.assertEqual(self.chg, [[a, 0, -1]])
        time.sleep(1.3)
        self.assertEqual(len(self.chg), 1, "没了只报一次")
        self.chg.clear()
        with open(a, "w") as f:
            f.write("back\n")
        for _ in range(60):
            if self.chg:
                break
            time.sleep(0.05)
        self.assertEqual((self.chg[0][0], self.chg[0][2] > 0), (a, True), "又有了要说")

    def test_poll_deleted_file(self):
        from majing.core import fswatch
        e = {"name": "a.py", "mtime": 5, "size": 9}
        tree, got = {"/d": [e]}, []

        def ls(_alias, p):
            v = tree.get(p, "目录不存在。")
            return {"ok": True, "entries": v} if isinstance(v, list) else {"ok": False, "error": v}
        with mock.patch.object(fswatch, "_live", lambda a: 1), mock.patch.object(fswatch.sshfs, "fs_list", ls), \
                mock.patch.object(sshagent, "on_change", lambda _a, f, _g: got.append(f)), mock.patch.object(sshagent, "on_sub", None):
            def step(old):
                got.clear()
                return fswatch._poll("h", [], ["/d/a.py", "/x/b"], old), [x for f in got for x in f]
            old, out = step({})
            self.assertEqual(out, [["/x/b", 0, -1]])
            tree["/d"] = []
            old, out = step(old)
            self.assertEqual(out, [["/d/a.py", 0, -1]])
            tree["/d"] = "没有权限。"
            old, out = step(old)
            self.assertEqual(out, [], "读不到文件夹时不改口")
            tree["/d"] = [e]
            old, out = step(old)
            self.assertEqual(out, [["/d/a.py", 5, 9]])

    def test_move_picks_outer_folder_only(self):
        self.assertEqual(sshfs._tops(["/a/.git", "/a/.git/hooks", "/a/.git/hooks/x", "/a/.gitx", "/b"]), ["/a/.git", "/a/.gitx", "/b"])
        self.assertFalse(sshfs.fs_move_to("h", ["/a/b"], "/a/b/c")["ok"])

    def test_move_without_agent(self):
        import sftpstub as stub
        for n in ("s", "t"):
            os.makedirs(os.path.join(self.d, n))
        for n in ("s/x.tar.gz", "s/y", "t/x.tar.gz"):
            open(os.path.join(self.d, n), "w").close()
        r = stub.Remote(self.d)
        with mock.patch.object(sshfs_base, "_agent", lambda a: (None, None)), mock.patch.object(sshfs_base, "_lease", r.lease), \
                mock.patch.object(sshfs_base, "detect_os", lambda _c: "Linux"), \
                mock.patch.object(sshfs_list, "fs_list", lambda a, p: {"ok": True, "entries": sorted(os.listdir(r.real(p)))}):
            out = sshfs.fs_move_to("h", ["/s/x.tar.gz", "/s/y", "/s/gone"], "/t")
        self.assertEqual((out["ok"], out["pairs"]), (False, [["/s/x.tar.gz", "/t/x (2).tar.gz"], ["/s/y", "/t/y"]]))
        self.assertEqual(out["dirs"], {"/t": ["x (2).tar.gz", "x.tar.gz", "y"], "/s": []}, "移了一半也要把现在的样子带回去")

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
        with mock.patch.object(sshfs_base, "_session", fail), mock.patch.object(sshfs_edit, "_put_status", lambda *a: None):
            r = sshfs.fs_read_text("h", "/a.py")
        self.assertEqual((r["ok"], r["conn"], len(n)), (False, True, 1))


if __name__ == "__main__":
    unittest.main()
