# -*- coding: utf-8 -*-
"""登录 shell 是 zsh 的机器（Mac 默认）：脚本不能直接交给它跑；Linux 的转换组件不能下成 Windows 的。"""
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py"))
from majing.core import ffsetup, sshenv, sshfs, sshfs_search


class ShellTest(unittest.TestCase):
    def run_search(self, fn, *a, ret=(0, "./a.py\n", "")):
        seen = []
        with mock.patch.object(sshfs_search, "exec_client", lambda *_: None), mock.patch.object(sshfs_search, "detect_os", lambda *_: "Linux"), mock.patch.object(sshfs_search, "_run_long", lambda c, cmd, *x, **k: seen.append(cmd) or ret):
            r = fn("h", "/w", *a)
        return seen[0], r

    def test_search_runs_in_sh(self):
        cmd, r = self.run_search(sshfs.fs_search_files)
        self.assertTrue(cmd.startswith("sh -c "), cmd[:40])
        self.assertEqual(r["files"], ["a.py"])
        self.assertTrue(self.run_search(sshfs.fs_search_text, "x")[0].startswith("sh -c "))

    def test_search_failure_is_shown(self):
        r = self.run_search(sshfs.fs_search_files, ret=(127, "", "not found"))[1]
        self.assertFalse(r["ok"])
        self.assertIn("not found", r["error"])

    def test_case_inside_substitution_has_open_paren(self):
        """Mac 的 sh 是 bash 3.2：$( ) 里的 case 模式不写左括号会报语法错。"""
        for name, text in vars(sshenv).items():
            if isinstance(text, str) and "case " in text:
                for body in re.findall(r"\$\([^\n]*case [^\n]*esac", text):
                    self.assertRegex(body, r" in \(", name)

    def test_bsdtar_listing(self):
        rows = sshfs._tar_rows("drwxr-xr-x  0 me  staff       0 Dec 24 01:06 sub/\n-rw-r--r--  0 me  staff      22 Dec 24 01:06 sub/中文 名字.txt\n")
        self.assertEqual(rows, [["sub/", 0, True], ["sub/中文 名字.txt", 22, False]])


class FfmpegTest(unittest.TestCase):
    def asked(self, plat, machine):
        class Stop(Exception):
            pass
        urls = []

        def get(url, **k):
            urls.append(url)
            raise Stop()
        with mock.patch.object(ffsetup.sys, "platform", plat), mock.patch.object(ffsetup.platform, "machine", lambda: machine), \
                mock.patch.object(ffsetup.requests, "get", get), mock.patch.object(ffsetup.os, "makedirs"), \
                mock.patch.object(ffsetup.tempfile, "TemporaryDirectory", mock.MagicMock()), mock.patch.object(ffsetup.os, "mkdir"):
            try:
                ffsetup.download()
            except Stop:
                pass
        return urls[0]

    def test_urls(self):
        for plat, m, want in (("darwin", "arm64", "ffmpeg-mac-6.1.1/ffmpeg-darwin-arm64.gz"), ("linux", "x86_64", "ffmpeg-linux-6.1.1/ffmpeg-linux-x64.gz")):
            self.assertEqual(self.asked(plat, m), "https://www.zuicat.cn/toolbox/" + want)

    def test_unknown_cpu(self):
        with self.assertRaises((OSError, IndexError)):
            self.asked("linux", "riscv64")


if __name__ == "__main__":
    unittest.main()
