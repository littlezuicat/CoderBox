"""压缩、解压时的重名编号。"""
import os
import stat
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
from majing.core import sshfs as F, sshfs_base, sshfs_ops  # noqa: E402


class Sftp:
    def __init__(self, dirs=(), files=()):
        self.m = {**{d: stat.S_IFDIR for d in dirs}, **{f: stat.S_IFREG for f in files}}

    def stat(self, p):
        if p not in self.m:
            raise IOError(2, "没有")
        return types.SimpleNamespace(st_mode=self.m[p])
    lstat = stat


class T(unittest.TestCase):
    def test_unique(self):
        self.assertEqual(F._unique_remote(Sftp(), "/d/a.txt"), "/d/a.txt")
        self.assertEqual(F._unique_remote(Sftp(files=["/d/a.txt", "/d/a (2).txt"]), "/d/a.txt"), "/d/a (3).txt")
        # 文件夹名里的点不是扩展名
        self.assertEqual(F._unique_remote(Sftp(dirs=["/d/数据 v1.5"]), "/d/数据 v1.5"), "/d/数据 v1.5 (2)")
        self.assertEqual(F._unique_remote(Sftp(files=["/d/v1.5"]), "/d/v1.5", True), "/d/v1.5 (2)")
        self.assertEqual(F._unique_remote(Sftp(files=["/d/a.tar.gz"]), "/d/a.tar.gz"), "/d/a (2).tar.gz")
        self.assertEqual(F._unique_remote(Sftp(files=["/d/.tar"]), "/d/.tar"), "/d/.tar (2)")

    def test_spread(self):
        class S(Sftp):
            def listdir_attr(self, d):
                return [types.SimpleNamespace(filename=p.rsplit("/", 1)[1], st_mode=m) for p, m in self.m.items()]
        s = S(files=["/d/a.txt", "/d/b (2).txt"], dirs=["/d/v1.5"])
        # 和已有的、和这一批里刚定下的都不能重
        want = ["/d/a (2).txt", "/d/a (2) (2).txt", "/d/v1.5 (2)", "/d/c"]
        for quick in (True, False):
            self.assertEqual(sshfs_base._spread(s, "/d", ["a.txt", "a (2).txt", "v1.5", "c"], quick), want)

    def test_old_names(self):
        bad = sshfs_base._bad_old
        self.assertFalse(bad("/tmp", "a\\b.txt"))                # Windows 压缩包在 Linux 上解出来的，得能删
        for parent, n in (("/C:/x", "a\\b.txt"), ("/C:/x", ".."), ("/tmp", ".."), ("/tmp", ""), ("/tmp", "a/b")):
            self.assertTrue(bad(parent, n), (parent, n))

    def test_chunks(self):
        rows = [("x" * 100,)] * 10
        parts = list(sshfs_ops._chunks(rows, 300))
        self.assertEqual(sum(map(len, parts)), 10)
        self.assertTrue(all(len(p) == 2 for p in parts))
        self.assertEqual(len(list(sshfs_ops._chunks([("x" * 900,)], 300))), 1)


if __name__ == "__main__":
    unittest.main()
