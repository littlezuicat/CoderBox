# -*- coding: utf-8 -*-
"""远程保存：任何失败都不能让服务器上的原文件变空、变短或者乱码。"""
import os
import tempfile
import unittest
from unittest import mock

from sftpstub import Remote
from majing.core import sshfs, sshfs_base, sshhosts

OLD, NEW = "x = 1\n" * 20000, "y = 22\n" * 20000


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.dir.cleanup)
        self.r = Remote(self.dir.name)
        home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(home.cleanup)
        for name, val in (("_lease", self.r.lease), ("_drop", lambda *a, **k: None), ("_put_status", lambda *a: None), ("_data_dir", lambda: home.name)):
            p = mock.patch.object(sshhosts, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(sshfs_base, "_agent", lambda a: (None, None))          # 这里只测 SFTP 那条路
        p.start()
        self.addCleanup(p.stop)
        self.home = home.name
        self.put(OLD)

    def put(self, text, name="a.py", enc="utf-8"):
        with open(os.path.join(self.dir.name, name), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode(enc))

    def get(self, name="a.py"):
        with open(os.path.join(self.dir.name, name), "rb") as f:
            return f.read().decode("utf-8")

    def rev(self):
        return sshhosts.fs_read_text("h", "/a.py")["rev"]

    def save(self, text=NEW, rev=None, enc="utf-8"):
        return sshhosts.fs_write_text("h", "/a.py", text, enc, rev)

    def files(self):
        return sorted(os.listdir(self.dir.name))

    def test_normal(self):
        r = self.save(rev=self.rev())
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.get(), self.files()), (NEW, ["a.py"]))
        self.assertEqual(r["rev"], self.rev())
        self.assertTrue(self.save("z", r["rev"])["ok"], "拿上次保存返回的版本号可以接着保存")

    def test_mkdir_twice_says_exists(self):
        self.assertTrue(sshfs.fs_mkdir("h", "/", "新")["ok"])
        r = sshfs.fs_mkdir("h", "/", "新")
        self.assertFalse(r["ok"])
        self.assertIn("同名", r["error"])

    def test_disk_full_keeps_old(self):
        self.r.disk_left = 40000
        r = self.save()
        self.assertFalse(r["ok"])
        self.assertIn("磁盘", r["error"])
        self.assertEqual((self.get(), self.files()), (OLD, ["a.py"]))

    def test_disconnect_retries_and_never_truncates(self):
        self.r.cut_after = 40000
        r = self.save(rev=self.rev())
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.get(), NEW)

    def test_disconnect_twice_keeps_old(self):
        real = self.r.lease

        def always_cut(alias):
            self.r.cut_after = 40000
            return real(alias)
        with mock.patch.object(sshhosts, "_lease", always_cut):
            self.assertFalse(self.save()["ok"])
        self.assertEqual(self.get(), OLD)

    def test_conflict(self):
        rev = self.rev()
        self.put("别人改的")
        r = self.save(rev=rev)
        self.assertTrue(r.get("conflict"), r)
        self.assertEqual(self.get(), "别人改的")
        self.assertTrue(self.save(rev=None)["ok"], "明确选择覆盖时可以覆盖")

    def test_touch_only_is_not_conflict(self):
        rev = self.rev()
        os.utime(os.path.join(self.dir.name, "a.py"), (1, 1))
        self.assertTrue(self.save(rev=rev)["ok"])

    def test_deleted_is_conflict(self):
        rev = self.rev()
        os.remove(os.path.join(self.dir.name, "a.py"))
        self.assertTrue(self.save(rev=rev).get("conflict"))
        self.assertEqual(self.files(), [])

    def test_already_saved_is_not_conflict(self):
        rev = self.rev()
        self.put(NEW)
        self.assertTrue(self.save(rev=rev)["ok"])

    def test_new_refuses_existing(self):
        self.assertTrue(self.save("", "new").get("conflict"))
        self.assertEqual(self.get(), OLD)
        self.assertTrue(sshhosts.fs_write_text("h", "/b.py", "", "utf-8", "new")["ok"])
        self.assertEqual(self.files(), ["a.py", "b.py"])

    def test_unencodable_is_refused(self):
        self.put(b"caf\xe9 \xff\xff")
        r = sshhosts.fs_read_text("h", "/a.py")
        self.assertEqual(r["encoding"], "latin-1")
        w = self.save(r["text"] + "你好", r["rev"], "latin-1")
        self.assertTrue(w.get("unencodable"), w)
        with open(os.path.join(self.dir.name, "a.py"), "rb") as f:
            self.assertEqual(f.read(), b"caf\xe9 \xff\xff")

    def test_broken_bom_roundtrip(self):
        raw = b"\xef\xbb\xbfabc\xff"
        self.put(raw)
        r = sshhosts.fs_read_text("h", "/a.py")
        self.assertTrue(self.save(r["text"], r["rev"], r["encoding"])["ok"])
        with open(os.path.join(self.dir.name, "a.py"), "rb") as f:
            self.assertEqual(f.read(), raw)

    def test_no_posix_rename_falls_back_inplace(self):
        self.r.posix_rename = False
        self.assertTrue(self.save()["ok"])
        self.assertEqual((self.get(), self.files()), (NEW, ["a.py"]))

    def test_readonly_dir_falls_back_inplace(self):
        self.r.can_create = False
        self.assertTrue(self.save()["ok"])
        self.assertEqual(self.get(), NEW)

    def test_inplace_disk_full_restores_old(self):
        self.r.can_create = False
        self.r.disk_left = 40000
        real, n = sshhosts._put_verified, []

        def refill(sftp, path, data):                 # 第二次写（写回旧内容）时磁盘已经有空间：原文件自己腾出来的
            if n:
                self.r.disk_left = None
            n.append(1)
            return real(sftp, path, data)
        with mock.patch.object(sshhosts, "_put_verified", refill):
            self.assertFalse(self.save()["ok"])
        self.assertEqual(self.get(), OLD)

    def test_inplace_restore_fails_keeps_local_backup(self):
        self.r.can_create = False
        self.r.disk_left = 0
        r = self.save()
        self.assertIn("备份", r["error"])
        d = os.path.join(self.home, "save-backup")
        with open(os.path.join(d, os.listdir(d)[0]), encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), OLD)

    def test_write_bytes_disk_full(self):
        self.r.disk_left = 0
        self.assertFalse(sshhosts.fs_write_bytes("h", "/a.py", "YWJj")["ok"])
        self.assertEqual(self.get(), OLD)

    def test_tmp_hidden_in_listing(self):
        self.put("x", ".a.py.mj-0011aabb.tmp")
        self.assertEqual([e["name"] for e in sshhosts.fs_list("h", "/")["entries"]], ["a.py"])

    def test_big_listing(self):
        for i in range(230):                                     # 服务器一次只给一批，连着发几个“继续读”不能漏、不能重
            self.put("x", "f%03d.txt" % i)
        self.assertEqual([e["name"] for e in sshhosts.fs_list("h", "/")["entries"]], ["a.py"] + ["f%03d.txt" % i for i in range(230)])

    def test_missing_dir(self):
        self.assertFalse(sshhosts.fs_list("h", "/没有")["ok"])


if __name__ == "__main__":
    unittest.main()
