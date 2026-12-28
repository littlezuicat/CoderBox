# -*- coding: utf-8 -*-
"""文件默认存到系统的“下载”文件夹：三个系统各自怎么找，设置里改过的优先。"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import api
from majing.settings import settings
from majing import installer


class DownloadDir(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        p = mock.patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)

    def on(self, platform, dirs=None):
        if dirs is not None:
            os.makedirs(os.path.join(self.home, ".config"), exist_ok=True)
            with open(os.path.join(self.home, ".config", "user-dirs.dirs"), "w", encoding="utf-8") as f:
                f.write(dirs)
        with mock.patch.object(sys, "platform", platform):
            return os.path.relpath(installer.downloads_dir(), self.home).replace("\\", "/")

    def test_mac_and_linux(self):
        self.assertEqual(self.on("darwin"), "Downloads")
        self.assertEqual(self.on("linux"), "Downloads")
        self.assertEqual(self.on("linux", '# 注释\nXDG_DESKTOP_DIR="$HOME/桌面"\nXDG_DOWNLOAD_DIR="$HOME/下载"\n'), "下载")
        self.assertEqual(self.on("linux", 'XDG_DOWNLOAD_DIR="$HOME/"\n'), "Downloads")

    @unittest.skipUnless(sys.platform == "win32", "Windows")
    def test_windows_asks_the_system(self):
        """用户把下载文件夹挪到别的盘也要跟着走：和注册表里记的一致。"""
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            want = winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
        self.assertEqual(os.path.normcase(installer.downloads_dir()), os.path.normcase(want))

    def test_setting_wins(self):
        a = api.Api.__new__(api.Api)
        d = os.path.join(self.home, "下载")
        with mock.patch.object(installer, "downloads_dir", lambda: d):
            with mock.patch.object(settings, "get", lambda k, v=None: ""):
                self.assertEqual(a.download_dir(), d)
                self.assertTrue(os.path.isdir(d))                       # 没有就建好
            mine = os.path.join(self.home, "mine")
            with mock.patch.object(settings, "get", lambda k, v=None: mine):
                self.assertEqual(a.download_dir(), mine)


if __name__ == "__main__":
    unittest.main()
