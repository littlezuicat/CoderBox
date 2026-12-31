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


class NewNames(unittest.TestCase):
    def test_new_name(self):
        from majing.core.sshfs_base import _new_name
        for n in ("a:b", "con", "NUL.txt", "点.", "x ", "a?"):
            self.assertTrue(_new_name("/C:/x", n), n)
            self.assertFalse(_new_name("/home/x", n), n)
        for n in ("", "..", "a/b", "a\nb", "长" * 90):
            self.assertTrue(_new_name("/home/x", n), n)
        self.assertFalse(_new_name("/C:/x", "控制台 con.txt"))

    def test_clash(self):
        """换到 Windows 上会撞名的加序号，文件夹里的跟着文件夹走。"""
        from majing.core.xfer import _Names
        f = _Names()
        got = [f(x) for x in ("A.txt", "Dir", "Dir/x", "a.txt", "dir", "dir/x", "q:", "q?", "aux/b")]
        self.assertEqual(got, ["A.txt", "Dir", "Dir/x", "a (2).txt", "dir (2)", "dir (2)/x", "q_", "q_ (2)", "_aux/b"])
        self.assertEqual(f("dir/x"), "dir (2)/x")

    def test_case_only(self):
        from majing.core.sshfs_ops import _case_only

        class Sftp:
            def __init__(self, *n): self.n = n
            def listdir(self, _d): return self.n
        self.assertTrue(_case_only(Sftp("B.txt"), "/d/B.txt", "/d/b.txt"))
        self.assertFalse(_case_only(Sftp("B.txt", "b.txt"), "/d/B.txt", "/d/b.txt"))         # Linux 上是两个文件
        self.assertFalse(_case_only(Sftp("B.txt"), "/d/B.txt", "/e/b.txt"))


class InDrive(unittest.TestCase):
    def test_only_inside_a_drive(self):
        """整个盘、盘符外面的路径不许删。只用假连接测。"""
        from unittest import mock
        with mock.patch.object(sshfs_base, "detect_os", lambda _c: "Windows"), mock.patch.object(sshfs_ops, "detect_os", lambda _c: "Windows"):
            for p in ("/", "/C:", "/C:/", "/C://", "/C:/x/..", "/C:/../D:", "/tmp/x", "/tmp/x/C:/y", "C:/x"):
                sftp = mock.Mock()
                with self.assertRaises(ValueError, msg=p):
                    sshfs_ops._rm_many(sftp, None, [p])
                self.assertEqual(sftp.mock_calls, [], p)     # 一个请求都没发出去
            sshfs_base._in_drive(None, ["/C:/x", "/d:/a/b", "/C:/x/../y"])
        with mock.patch.object(sshfs_base, "detect_os", lambda _c: "Linux"):
            sshfs_base._in_drive(None, ["/tmp/x"])


class MoveFar(unittest.TestCase):
    """改名失败时：换了盘让对方自己搬，同一个盘就说被占用。"""
    def go(self, os_, src, dst, code=0, err=""):
        from unittest import mock
        sftp, ran = mock.Mock(), []
        sftp.rename.side_effect = IOError("Failure")
        with mock.patch.object(sshfs_ops, "detect_os", lambda _c: os_), mock.patch.object(sshfs_base, "_lexists", lambda _s, p: p == src), \
                mock.patch.object(sshfs_ops, "_run_long", lambda _c, cmd: (ran.append(cmd), (code, "", err))[1]):
            try:
                sshfs_ops._mv(sftp, None, src, dst)
            except ValueError as e:
                return ran, str(e)
        return ran, ""

    def test_it(self):
        self.assertEqual(self.go("Linux", "/a/x y", "/b/x"), (["mv -- '/a/x y' /b/x"], ""))
        ran, e = self.go("Windows", "/D:/x", "/C:/x")
        self.assertTrue(ran[0].startswith("powershell") and not e)
        ran, e = self.go("Windows", "/D:/x", "/d:/y")
        self.assertTrue(not ran and "占用" in e)
        self.assertIn("没删干净", self.go("Windows", "/D:/x", "/C:/x", 4)[1])
        self.assertIn("磁盘满", self.go("Linux", "/a/x", "/b/x", 1, "No space left on device")[1])


if __name__ == "__main__":
    unittest.main()
