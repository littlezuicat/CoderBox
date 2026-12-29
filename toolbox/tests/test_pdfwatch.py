# -*- coding: utf-8 -*-
"""新 PDF 自动划词修复：原来就有的不动，新来的备份后原地换掉，签名 / 加密 / 占用中的不能弄坏。"""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import pymupdf

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import pdfagent, pdffix, pdfwatch
from majing.settings import settings


def make_pdf(path, signed=False, password=""):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontbuffer=pymupdf.Font("cjk").buffer)
    page.insert_text((72, 100), "hello selectable text 划词", fontname="F0", fontsize=14)
    if signed:
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</Fields[]/SigFlags 3>>")
    if password:
        doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw=password)
    else:
        doc.save(path)
    doc.close()


def read(path):
    with open(path, "rb") as f:
        return f.read()


class PdfWatch(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, "下载")
        self.backup = os.path.join(self.dir, pdfwatch.BACKUP_NAME)     # 备份就放在被盯的文件夹里，不能把备份也修了
        self.state = os.path.join(self.root, "state.json")
        os.makedirs(os.path.join(self.dir, "sub"))

    def path(self, *names):
        return os.path.join(self.dir, *names)

    def watcher(self):
        w = pdfwatch.Watcher(lambda: self.backup, self.state)
        w.set_dirs([self.dir])
        return w

    def run_once(self, w, now=1000.0):
        self.assertEqual(w.scan(now), [])                              # 第一次看到：还不知道写完没有
        ready = w.scan(now + pdfwatch.SETTLE + 1)
        for item in ready:
            w.handle(*item)
        return ready

    def test_new_file_is_swapped_and_backed_up(self):
        make_pdf(self.path("old.pdf"))
        old = read(self.path("old.pdf"))
        w = self.watcher()
        make_pdf(self.path("sub", "new.pdf"))
        os.utime(self.path("sub", "new.pdf"), (1_600_000_000, 1_600_000_000))
        orig = read(self.path("sub", "new.pdf"))
        self.assertEqual(len(self.run_once(w)), 1)
        self.assertEqual(read(self.path("old.pdf")), old)
        self.assertTrue(pdffix.inspect_pdf(self.path("sub", "new.pdf"))["fixed"])
        self.assertEqual(read(os.path.join(self.backup, "new.pdf")), orig)
        self.assertEqual(int(os.path.getmtime(self.path("sub", "new.pdf"))), 1_600_000_000)
        self.assertEqual(w.fixed, 1)
        self.assertEqual(self.run_once(w, 2000), [])                   # 换过的和备份都不会再处理
        self.assertEqual(os.listdir(os.path.join(self.backup, ".work")), [])
        self.assertEqual(sorted(os.listdir(self.path("sub"))), ["new.pdf"])

    def test_signed_encrypted_and_damaged_stay(self):
        w = self.watcher()
        make_pdf(self.path("signed.pdf"), signed=True)
        make_pdf(self.path("locked.pdf"), password="1")
        with open(self.path("junk.pdf"), "wb") as f:
            f.write(b"not a pdf")
        before = {n: read(self.path(n)) for n in ("signed.pdf", "locked.pdf", "junk.pdf")}
        self.run_once(w)
        self.assertEqual({n: read(self.path(n)) for n in before}, before)
        self.assertEqual(w.fixed, 0)
        self.assertFalse([n for n in os.listdir(self.backup) if n.endswith(".pdf")] if os.path.isdir(self.backup) else [])
        self.assertEqual(self.run_once(w, 2000), [])

    def test_file_in_use_keeps_original_and_retries(self):
        w = self.watcher()
        make_pdf(self.path("busy.pdf"))
        orig = read(self.path("busy.pdf"))
        real = os.replace

        def busy(src, dst):
            if os.path.basename(dst) == "busy.pdf":
                raise PermissionError(13, "占用")
            real(src, dst)
        with mock.patch.object(pdfwatch.os, "replace", busy):
            self.run_once(w)
        self.assertEqual(read(self.path("busy.pdf")), orig)
        self.assertEqual(sorted(os.listdir(self.dir)), sorted(["busy.pdf", "sub", pdfwatch.BACKUP_NAME]))
        self.assertEqual(os.listdir(self.backup), [".work"])           # 没换成就不留备份
        self.assertIn("busy.pdf", w.problem)
        w._hold.clear()
        for item in w.scan(3000):                                     # 早就写完了的，解除占用后马上换
            w.handle(*item)
        self.assertEqual(w.fixed, 1)
        self.assertEqual(w.problem, "")

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_open_file_waits_without_fixing(self):
        w = self.watcher()
        make_pdf(self.path("open.pdf"))
        orig = read(self.path("open.pdf"))
        with open(self.path("open.pdf"), "rb"):                        # 像 WPS 那样开着
            with mock.patch.object(pdffix, "fix_pdf", side_effect=AssertionError("开着的时候不该修")):
                self.run_once(w)
            self.assertIn("关掉后自动换上", w.problem)
        self.assertEqual(read(self.path("open.pdf")), orig)
        w._hold.clear()
        for item in w.scan(3000):
            w.handle(*item)
        self.assertEqual((w.fixed, w.problem), (1, ""))

    def test_restart_catches_up_and_uninstall_forgets(self):
        make_pdf(self.path("old.pdf"))
        self.watcher()
        make_pdf(self.path("while_closed.pdf"))                        # 工具箱没开时到的
        w = self.watcher()
        self.assertEqual([os.path.basename(p) for _k, p, _s in self.run_once(w)], ["while_closed.pdf"])
        os.remove(self.state)                                          # 卸载时记录一起删掉
        make_pdf(self.path("while_off.pdf"))
        self.assertEqual(self.run_once(self.watcher(), 5000), [])

    def test_folder_gone_for_a_while(self):
        make_pdf(self.path("old.pdf"))
        w = self.watcher()
        os.rename(self.dir, self.dir + "_away")
        w.scan(10)
        os.rename(self.dir + "_away", self.dir)
        self.assertEqual(self.run_once(w), [])                         # 盘拔了又插回来，老文件还是老文件


@unittest.skipUnless(os.name == "nt", "Windows")
class Component(unittest.TestCase):
    """真的起后台进程：装上 → 放进文件就修 → 卸载后进程走掉、不再修。"""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        p = mock.patch.dict(os.environ, {"APPDATA": os.path.join(self.root, "ad"), "LOCALAPPDATA": os.path.join(self.root, "lad")})
        p.start()
        self.addCleanup(p.stop)
        self.dir = os.path.join(self.root, "下载")
        os.makedirs(self.dir)
        settings.data.clear()
        settings.set("download_dir", self.dir)
        self.addCleanup(pdfagent.stop)

    def wait(self, what, limit=40):
        end = time.time() + limit
        while not what():
            self.assertLess(time.time(), end, "等超时了")
            time.sleep(0.3)

    def fixed(self, name):
        return pdffix.inspect_pdf(os.path.join(self.dir, name)).get("fixed")

    def test_install_fix_uninstall(self):
        make_pdf(os.path.join(self.dir, "old.pdf"))
        self.assertEqual(pdfagent.install(), "")
        self.assertTrue(pdfagent.running())
        make_pdf(os.path.join(self.dir, "new.pdf"))
        self.wait(lambda: pdfagent.status().get("fixed") == 1)
        self.assertTrue(self.fixed("new.pdf"))
        self.assertFalse(self.fixed("old.pdf"))
        self.assertEqual(pdfagent.uninstall(), "")
        self.assertFalse(pdfagent.running())
        self.assertFalse(settings.get("pdf_watch"))
        make_pdf(os.path.join(self.dir, "after.pdf"))
        time.sleep(8)
        self.assertFalse(self.fixed("after.pdf"))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, pdfwatch.BACKUP_NAME, "new.pdf")))


if __name__ == "__main__":
    unittest.main()
