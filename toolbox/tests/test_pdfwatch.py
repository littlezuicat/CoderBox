# -*- coding: utf-8 -*-
"""划词自动修复：选中的文件夹里已有的、新来的都修，原件进回收站；不该改的、占用中的不能弄坏。"""
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

import pymupdf

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import pdfagent, pdffix, pdfrecycle, pdfwatch
from majing.settings import settings


PAPER = (("A Study of Selectable Text", "Abstract", "hello selectable text 划词"), ("Method", "References", "[1] A. Author. A title. 2026."))


def make_pdf(path, signed=False, password="", pages=PAPER, size=(595, 842)):
    """默认做一篇像论文的 PDF：两页竖版，有摘要和参考文献。"""
    doc = pymupdf.open()
    font = pymupdf.Font("cjk").buffer
    for lines in pages:
        page = doc.new_page(width=size[0], height=size[1])
        page.insert_font(fontname="F0", fontbuffer=font)
        for i, text in enumerate(lines):
            page.insert_text((72, 100 + 30 * i), text, fontname="F0", fontsize=14)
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


@unittest.skipUnless(os.name == "nt", "Windows")
class PdfWatch(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dir = os.path.join(self.root, "下载")
        self.bin = pdfrecycle.Recycle(os.path.join(self.dir, "回收站"))      # 故意放在被盯的文件夹里：里面的原件不能被修
        self.state = os.path.join(self.root, "state.json")
        os.makedirs(os.path.join(self.dir, "sub"))

    def path(self, *names):
        return os.path.join(self.dir, *names)

    def watcher(self):
        w = pdfwatch.Watcher(lambda: self.bin, self.state)
        w.set_dirs([self.dir])
        return w

    def run_once(self, w, now=1000.0):
        """看两遍（中间隔过“写完了”的时间），把排上的都修掉，返回处理过的文件名。"""
        before = [r["path"] for r in w.recent]
        for t in (now, now + pdfwatch.SETTLE + 1):
            w.scan(t)
            while w.work():
                pass
        return [r["name"] for r in w.recent if r["path"] not in before]

    def test_files_already_there_are_fixed_too(self):
        make_pdf(self.path("old.pdf"))
        make_pdf(self.path("sub", "deep.pdf"))
        w = self.watcher()
        self.assertEqual(sorted(self.run_once(w)), ["deep.pdf", "old.pdf"])
        self.assertTrue(pdffix.inspect_pdf(self.path("old.pdf"))["fixed"])
        self.assertEqual(self.run_once(self.watcher(), 2000), [])      # 重启后不重看

    def test_new_file_is_swapped_and_backed_up(self):
        w = self.watcher()
        make_pdf(self.path("sub", "new.pdf"))
        os.utime(self.path("sub", "new.pdf"), (1_600_000_000, 1_600_000_000))
        orig = read(self.path("sub", "new.pdf"))
        w.scan(1000)
        self.assertEqual(w.queued(), ["new.pdf"])                      # 完整的 PDF 第一眼就占住，不用等
        self.assertTrue(w.work())
        self.assertFalse(w.work())
        self.assertTrue(pdffix.inspect_pdf(self.path("sub", "new.pdf"))["fixed"])
        (item,) = self.bin.items()
        self.assertEqual((item["name"], item["size"]), ("new.pdf", len(orig)))
        self.assertEqual(read(os.path.join(self.bin.folder, item["id"] + ".pdf")), orig)
        self.assertEqual(int(os.path.getmtime(self.path("sub", "new.pdf"))), 1_600_000_000)
        self.assertEqual((w.fixed, w.recent[0]["result"]), (1, "fixed"))
        self.assertEqual(self.run_once(w, 2000), [])                   # 换过的和回收站里的都不会再处理
        self.assertEqual(os.listdir(os.path.join(self.bin.folder, ".work")), [])
        self.assertEqual(sorted(os.listdir(self.path("sub"))), ["new.pdf"])

    def test_opening_waits_and_gets_the_fixed_file(self):
        w = self.watcher()
        make_pdf(self.path("a.pdf"))
        make_pdf(self.path("b.pdf"))
        orig = read(self.path("b.pdf"))
        w.scan(1000)
        self.assertEqual(len(w.queued()), 2)
        got = []
        t = threading.Thread(target=lambda: got.append(read(self.path("b.pdf"))), daemon=True)      # 像 WPS 那样来开
        t.start()
        time.sleep(1)
        self.assertEqual(got, [])                                      # 停在“打开”上，没有报错
        self.assertTrue(w.work())
        self.assertEqual(w.recent[0]["name"], "b.pdf")                 # 有人等的先修
        t.join(10)
        self.assertEqual(got, [read(self.path("b.pdf"))])              # 放开后读到的是修好的
        self.assertNotEqual(got[0], orig)
        w.close()

    def test_half_written_file_is_left_to_finish(self):
        w = self.watcher()
        make_pdf(self.path("whole.pdf"))
        data = read(self.path("whole.pdf"))
        os.remove(self.path("whole.pdf"))
        with open(self.path("part.pdf"), "wb") as f:
            f.write(data[:len(data) // 2])
            f.flush()
            w.scan(1000)
            self.assertEqual((w.queued(), w.problem), ([], ""))        # 还在写：不占、不吭声
        w.scan(1001)
        self.assertEqual(w.queued(), [])                               # 写的人走了，但结尾不对，再等等
        with open(self.path("part.pdf"), "ab") as f:
            f.write(data[len(data) // 2:])
        w.scan(1002)
        self.assertEqual(w.queued(), ["part.pdf"])
        w.close()
        self.assertEqual(read(self.path("part.pdf")), data)

    def test_signed_paper_is_fixed(self):
        w = self.watcher()
        make_pdf(self.path("signed.pdf"), signed=True)
        make_pdf(self.path("receipt.pdf"), signed=True, pages=(("电子发票", "金额 100.00"),))
        before = read(self.path("receipt.pdf"))
        self.run_once(w)
        self.assertTrue(pdffix.inspect_pdf(self.path("signed.pdf"))["fixed"])
        self.assertEqual(read(self.path("receipt.pdf")), before)

    def test_encrypted_and_damaged_stay(self):
        w = self.watcher()
        make_pdf(self.path("locked.pdf"), password="1")
        with open(self.path("junk.pdf"), "wb") as f:
            f.write(b"not a pdf")
        before = {n: read(self.path(n)) for n in ("locked.pdf", "junk.pdf")}
        self.assertEqual(sorted(self.run_once(w)), sorted(before))
        self.assertEqual({n: read(self.path(n)) for n in before}, before)
        self.assertEqual(w.fixed, 0)
        self.assertEqual(self.bin.items(), [])
        self.assertEqual(self.run_once(w, 2000), [])

    def test_restore_brings_back_the_original_and_stays(self):
        w = self.watcher()
        make_pdf(self.path("a.pdf"))
        orig = read(self.path("a.pdf"))
        self.run_once(w)
        fixed = read(self.path("a.pdf"))
        self.assertEqual(self.bin.restore(self.bin.items()[0]["id"]), "")
        self.assertEqual((read(self.path("a.pdf")), self.bin.items()), (orig, []))
        self.run_once(w, 2000)                                         # 找回来的不能又被改掉
        self.assertEqual(read(self.path("a.pdf")), orig)
        self.assertEqual((w.recent[0]["result"], w.recent[0]["note"]), ("skipped", "从回收站找回的，不再改"))
        make_pdf(self.path("copy.pdf"))                                # 别的位置照修
        self.run_once(w, 3000)
        self.assertTrue(pdffix.inspect_pdf(self.path("copy.pdf"))["fixed"])
        self.assertNotEqual(fixed, orig)

    def test_restore_keeps_what_was_changed_after_fixing(self):
        w = self.watcher()
        make_pdf(self.path("a.pdf"))
        self.run_once(w)
        with open(self.path("a.pdf"), "ab") as f:                      # 修完又批注过
            f.write(b"% notes")
        noted = read(self.path("a.pdf"))
        first = self.bin.items()[0]["id"]
        self.assertEqual(self.bin.restore(first), "")
        (saved,) = self.bin.items()                                    # 批注过的那版进了回收站
        self.assertEqual(read(os.path.join(self.bin.folder, saved["id"] + ".pdf")), noted)

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_restore_while_open_changes_nothing(self):
        w = self.watcher()
        make_pdf(self.path("a.pdf"))
        self.run_once(w)
        fixed, item = read(self.path("a.pdf")), self.bin.items()[0]["id"]
        with open(self.path("a.pdf"), "rb"):
            self.assertIn("关掉再找回", self.bin.restore(item))
        self.assertEqual((read(self.path("a.pdf")), [x["id"] for x in self.bin.items()]), (fixed, [item]))
        self.assertEqual(sorted(os.listdir(self.dir)), sorted(["a.pdf", "sub", "回收站"]))
        self.bin.delete(item)
        self.assertEqual(self.bin.items(), [])
        self.assertRaises(ValueError, self.bin.delete, "..\\x")

    def test_only_papers_are_changed(self):
        w = self.watcher()
        others = {
            "invoice.pdf": {"pages": (("电子发票", "金额 100.00"),)},
            "resume.pdf": {"pages": (("个人简历", "教育经历"), ("项目经历", "References available on request"))},
            "slides.pdf": {"size": (842, 595)},
            "manual.pdf": {"pages": (("User manual", "see the references in the abstract section"), ("Index", "References"))},
        }
        for name, kw in others.items():
            make_pdf(self.path(name), **kw)
        make_pdf(self.path("arxiv.pdf"), pages=(("arXiv:2401.01234v2 [cs.CV]", "A BSTRACT"), ("Method", "text")))
        chinese = ("本文研究划词修复的方法和实现细节",) * 6
        make_pdf(self.path("cn.pdf"), pages=(("摘  要", "Abstract: a study") + chinese, chinese + ("References", "[1] A. Author.")))
        others["cn.pdf"] = None                                       # 中文论文带英文摘要和 References，也不改
        make_pdf(self.path("doi.pdf"), pages=(("https://doi.org/10.1038/s41586-026-00001-1", "text"), ("7. References", "[1]")))
        before = {n: read(self.path(n)) for n in others}
        self.run_once(w)
        notes = {n: "不像论文" for n in others}
        notes.update({"cn.pdf": "不是英文论文", "invoice.pdf": "不是英文论文", "resume.pdf": "不是英文论文"})
        self.assertEqual({n: read(self.path(n)) for n in before}, before)
        results = {r["name"]: (r["result"], r["note"]) for r in w.recent}
        self.assertEqual({n: results[n] for n in others}, {n: ("skipped", notes[n]) for n in others})
        self.assertEqual({n: results[n][0] for n in ("arxiv.pdf", "doi.pdf")}, {"arxiv.pdf": "fixed", "doi.pdf": "fixed"})

    def test_write_failure_puts_the_original_back(self):
        w = self.watcher()
        make_pdf(self.path("full.pdf"))
        orig = read(self.path("full.pdf"))
        real = pdfwatch.Hold.write

        def disk_full(hold, data, mtime_ns):
            if data != orig:
                real(hold, data[:100], mtime_ns)
                raise OSError("磁盘满")
            real(hold, data, mtime_ns)
        with mock.patch.object(pdfwatch.Hold, "write", disk_full):
            w.scan(1000)
            w.work()
        self.assertEqual(read(self.path("full.pdf")), orig)
        self.assertEqual(self.bin.items(), [])                         # 没换成就不往回收站留
        self.assertIn("full.pdf", w.problem)
        self.run_once(w, 3e9)                                          # 过一会儿再试
        self.assertEqual((w.fixed, w.problem), (1, ""))

    def test_already_open_file_waits_without_fixing(self):
        w = self.watcher()
        make_pdf(self.path("open.pdf"))
        orig = read(self.path("open.pdf"))
        with open(self.path("open.pdf"), "rb"):                        # 像 WPS 那样开着
            with mock.patch.object(pdffix, "fix_pdf", side_effect=AssertionError("开着的时候不该修")):
                self.assertEqual(self.run_once(w), [])
            self.assertEqual((w.opened(), w.problem), (["open.pdf"], ""))    # 开着不算出错
        self.assertEqual(read(self.path("open.pdf")), orig)
        self.assertEqual(self.run_once(w, 3e9), ["open.pdf"])
        self.assertEqual((w.fixed, w.opened()), (1, []))

    def test_read_only_file_is_fixed_and_becomes_writable(self):
        make_pdf(self.path("ro.pdf"))
        original = read(self.path("ro.pdf"))
        os.chmod(self.path("ro.pdf"), stat.S_IREAD)
        self.addCleanup(lambda: os.chmod(self.path("ro.pdf"), stat.S_IWRITE))
        self.run_once(self.watcher())
        self.assertTrue(pdffix.inspect_pdf(self.path("ro.pdf"))["fixed"])
        self.assertTrue(os.stat(self.path("ro.pdf")).st_mode & stat.S_IWRITE)
        os.chmod(self.path("ro.pdf"), stat.S_IREAD)                    # 找回时目标是只读的也换得进去
        self.assertEqual(self.bin.restore(self.bin.items()[0]["id"]), "")
        self.assertEqual(read(self.path("ro.pdf")), original)
        self.assertFalse(os.stat(self.path("ro.pdf")).st_mode & stat.S_IWRITE)

    def test_gives_up_on_a_file_it_cannot_write(self):
        make_pdf(self.path("locked.pdf"))
        w = self.watcher()
        with mock.patch.object(pdfwatch, "Hold", side_effect=PermissionError()):
            for i in range(20):
                w.scan(1000 + i * 10)
        self.assertEqual((w.recent[0]["result"], w.recent[0]["note"], len(w.recent), w.problem), ("failed", "没有写入权限", 1, ""))

    def test_reinstall_does_not_fix_twice_and_dropped_folder_is_released(self):
        make_pdf(self.path("a.pdf"))
        self.run_once(self.watcher())
        fixed = read(self.path("a.pdf"))
        os.remove(self.state)                                          # 卸载时记录一起删掉
        w = self.watcher()
        self.run_once(w, 2000)
        self.assertEqual((read(self.path("a.pdf")), w.recent, w.skipped, len(self.bin.items())), (fixed, [], 0, 1))   # 修过的不再报一遍
        make_pdf(self.path("b.pdf"))
        w.scan(3000)
        self.assertEqual(w.queued(), ["b.pdf"])
        w.set_dirs([])                                                 # 文件夹去掉了：马上放开
        self.assertEqual(w.queued(), [])
        self.assertTrue(read(self.path("b.pdf")))

    def test_folder_gone_for_a_while(self):
        make_pdf(self.path("old.pdf"))
        w = self.watcher()
        self.run_once(w)
        os.rename(self.dir, self.dir + "_away")
        w.scan(10)
        os.rename(self.dir + "_away", self.dir)
        self.assertEqual(self.run_once(w, 2000), [])                   # 盘拔了又插回来，处理过的不重看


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
        self.wait(lambda: pdfagent.status().get("fixed") == 2)        # 原来就在的和新来的都修
        self.assertTrue(self.fixed("new.pdf"))
        self.assertTrue(self.fixed("old.pdf"))
        self.assertEqual(pdfagent.uninstall(), "")
        self.assertFalse(pdfagent.running())
        self.assertFalse(settings.get("pdf_watch"))
        make_pdf(os.path.join(self.dir, "after.pdf"))
        time.sleep(8)
        self.assertFalse(self.fixed("after.pdf"))
        self.assertEqual(sorted(x["name"] for x in pdfagent.recycle().items()), ["new.pdf", "old.pdf"])   # 卸载了原件还在
        self.assertEqual(sorted(os.listdir(self.dir)), ["after.pdf", "new.pdf", "old.pdf"])  # 下载文件夹里不多出东西


if __name__ == "__main__":
    unittest.main()
