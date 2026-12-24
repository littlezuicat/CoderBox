# -*- coding: utf-8 -*-
"""看日志：只取末尾、接着读新增的、文件被重写时从头来，汉字不会被截成乱码。"""
import os
import tempfile
import unittest
from unittest import mock

from sftpstub import Remote
from majing.core import sshhosts


class TailTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.dir.cleanup)
        r = Remote(self.dir.name)
        for name, val in (("_lease", r.lease), ("_drop", lambda *a, **k: None), ("_put_status", lambda *a: None)):
            p = mock.patch.object(sshhosts, name, val)
            p.start()
            self.addCleanup(p.stop)

    def put(self, data, mode="wb"):
        with open(os.path.join(self.dir.name, "t.log"), mode) as f:
            f.write(data)

    def tail(self, offset=None):
        r = sshhosts.fs_tail("h", "/t.log", offset)
        self.assertTrue(r["ok"], r)
        return r

    def test_follow(self):
        self.put(b"epoch 1\n")
        r = self.tail()
        self.assertEqual((r["text"], r["fresh"], r["cut"]), ("epoch 1\n", True, False))
        self.assertEqual(self.tail(r["offset"])["text"], "")
        self.put(b"epoch 2\n", "ab")
        n = self.tail(r["offset"])
        self.assertEqual((n["text"], n["fresh"]), ("epoch 2\n", False))
        self.put(b"new\n")
        self.assertEqual((self.tail(n["offset"])["text"], self.tail(n["offset"])["fresh"]), ("new\n", True))

    def test_big_file_only_tail(self):
        self.put(b"".join(b"line %07d\n" % i for i in range(200000)))
        r = self.tail()
        self.assertTrue(r["cut"])
        self.assertLessEqual(len(r["text"]), 262144)
        self.assertTrue(r["text"].startswith("line "))
        self.assertTrue(r["text"].endswith("line 0199999\n"))

    def test_half_written_char(self):
        word = "损失".encode()
        self.put(word[:4])
        r = self.tail()
        self.assertEqual(r["text"], "损")
        self.put(word[4:], "ab")
        self.assertEqual(self.tail(r["offset"])["text"], "失")

    def test_gbk(self):
        self.put("训练完成\n".encode("gb18030"))
        self.assertEqual(self.tail()["text"], "训练完成\n")

    def test_missing(self):
        self.assertFalse(sshhosts.fs_tail("h", "/none.log")["ok"])


if __name__ == "__main__":
    unittest.main()
