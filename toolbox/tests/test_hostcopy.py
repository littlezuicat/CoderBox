# -*- coding: utf-8 -*-
"""跨主机复制：内容要一字不差，不盖掉已有的，失败和取消不留半截文件，源主机不变。两头都是假 SFTP 服务器（没有命令行，走逐个文件那条路）。"""
import os
import tempfile
import unittest
from unittest import mock

import paramiko

from sftpstub import Remote
from majing.core import hostcopy, sshfs, sshhosts, xfer


class Client:
    """给 xfer 用的连接：能开 SFTP、能关，跑不了命令（和 Windows 主机一样）。"""

    def __init__(self, remote):
        self.r, self.links = remote, []
        self.t, first = remote.client()
        self.links.append(first)

    def get_transport(self):
        return self.t

    def open_sftp(self):
        return paramiko.SFTPClient.from_transport(self.t)

    def close(self):
        self.t.close()


class HostCopyTest(unittest.TestCase):
    def setUp(self):
        self.hosts = {}
        for h in ("a", "b"):
            d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            self.addCleanup(d.cleanup)
            self.hosts[h] = Remote(d.name)
            os.mkdir(os.path.join(d.name, "w"))
        for obj, name, val in ((sshhosts, "_lease", lambda alias: self.hosts[alias].lease(alias)), (sshfs, "_agent", lambda a: (None, None)),
                               (xfer, "_connect_best", lambda alias: Client(self.hosts[alias])), (xfer.time, "sleep", lambda s: None)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.big = os.urandom(3 << 20)
        self.put("a", "w/proj/train.py", b"print(1)\n")
        self.put("a", "w/proj/ckpt/best.pt", self.big)
        self.put("a", "w/proj/空.txt", b"")
        os.mkdir(self.hosts["a"].real("/w/proj/empty"))
        self.before = self.tree("a")

    def put(self, h, rel, data):
        p = self.hosts[h].real("/" + rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def tree(self, h):
        out = {}
        root = self.hosts[h].root
        for dp, dns, fns in os.walk(root):
            for n in dns:
                out[os.path.relpath(os.path.join(dp, n), root).replace(os.sep, "/")] = None
            for n in fns:
                with open(os.path.join(dp, n), "rb") as f:
                    out[os.path.relpath(os.path.join(dp, n), root).replace(os.sep, "/")] = f.read()
        return out

    def copy(self, *paths, dest="/w", cancelled=lambda: False, emit=lambda d: None):
        return hostcopy.copy("a", [{"path": p} for p in paths], "b", dest, emit, cancelled)

    def test_folder(self):
        seen = []
        r = self.copy("/w/proj", emit=seen.append)
        self.assertEqual((r["ok"], r["count"], r["created"]), (True, 3, ["/w/proj"]), r)
        self.assertEqual(self.tree("b"), self.before)
        self.assertEqual(self.tree("a"), self.before)
        self.assertEqual((seen[-1]["sent"], seen[-1]["total"]), (len(self.big) + 9,) * 2)

    def test_never_overwrites(self):
        self.put("b", "w/proj/mine.txt", b"keep")
        self.put("b", "w/train.py", b"keep")
        r = self.copy("/w/proj")
        r2 = self.copy("/w/proj/train.py")
        self.assertEqual((r["created"], r2["created"]), (["/w/proj (2)"], ["/w/train (2).py"]))
        t = self.tree("b")
        self.assertEqual((t["w/proj/mine.txt"], t["w/train.py"], t["w/train (2).py"]), (b"keep", b"keep", b"print(1)\n"))

    def test_same_name_from_two_folders(self):
        self.put("a", "w/other/train.py", b"other")
        r = self.copy("/w/proj/train.py", "/w/other/train.py")
        self.assertTrue(r["ok"], r)
        t = self.tree("b")
        self.assertEqual({t["w/train.py"], t["w/train (2).py"]}, {b"print(1)\n", b"other"})

    def test_disk_full(self):
        self.hosts["b"].disk_left = 1 << 20
        r = self.copy("/w/proj")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], hostcopy.FULL)
        self.assertEqual(r["created"], ["/w/proj"])
        t = self.tree("b")
        self.assertNotIn("w/proj/ckpt/best.pt", t)
        self.assertFalse([p for p in t if p.endswith(xfer.PART)], "没写完的临时文件要删掉")
        self.assertEqual(self.tree("a"), self.before)

    def test_reconnects(self):
        self.hosts["b"].cut_after = 1 << 20
        r = self.copy("/w/proj")
        self.assertTrue(r["ok"], r)
        self.assertEqual({k: v for k, v in self.tree("b").items() if not k.endswith(xfer.PART)}, self.before)

    def test_cancel(self):
        sent = []
        r = self.copy("/w/proj/ckpt/best.pt", emit=lambda d: sent.append(d["sent"]), cancelled=lambda: True)
        self.assertTrue(r.get("cancelled"), r)
        self.assertFalse([p for p in self.tree("b") if p.endswith(xfer.PART)])

    def test_bad_names_from_server(self):
        with mock.patch.object(xfer, "_remote_tree", lambda *a: [("../../etc/x", False, 1, 0)]):
            r = self.copy("/w/proj")
        self.assertIn("名字不合法", r["error"])
        self.assertEqual(self.tree("b"), {"w": None})

    def test_gone_and_bad_args(self):
        self.assertIn("已经不在了", self.copy("/w/nope")["error"])
        self.assertFalse(hostcopy.copy("a", [{"path": "/w/proj"}], "a", "/w", lambda d: None, lambda: False)["ok"])
        self.assertFalse(self.copy("/w/proj", dest="")["ok"])


if __name__ == "__main__":
    unittest.main()
