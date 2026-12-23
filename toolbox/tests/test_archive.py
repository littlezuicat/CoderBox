"""压缩、解压时的重名编号。"""
import os
import stat
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
from majing.core import sshfs as F  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
