# -*- coding: utf-8 -*-
"""安装目录里的卸载程序：能打开卸载面板；工具箱还开着也删得掉；装在用户自己的文件夹里时不碰别的文件。全在临时目录里跑。"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing import installer, tray
from majing.cli import setup as cli_setup

if sys.platform == "win32":
    import pythoncom                                                          # 要赶在假装成打包版之前加载
    import win32com.client


def _gone(p, sec=12):
    end = time.time() + sec
    while time.time() < end:
        if not os.path.exists(p):
            return True
        time.sleep(0.1)
    return False


@unittest.skipUnless(sys.platform == "win32", "只有 Windows 有安装目录")
class UninstallTest(unittest.TestCase):
    def setUp(self):
        self.t = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t, True)
        self.addCleanup(os.chdir, os.getcwd())
        self.d = os.path.join(self.t, "装 这里", "ClaudeToolbox")
        self.exe = os.path.join(self.d, installer.EXE_NAME)
        os.makedirs(self.d)
        shutil.copyfile(os.path.join(os.environ["SystemRoot"], "System32", "PING.EXE"), self.exe)        # 顶替主程序：能一直跑着
        with open(os.path.join(self.d, "install.json"), "w") as f:
            f.write("{}")
        for p in (mock.patch.dict(os.environ, {"LOCALAPPDATA": os.path.join(self.t, "lad"), "APPDATA": os.path.join(self.t, "ad"), "CLAUDE_SSH_DIR": os.path.join(self.t, "ssh")}),
                  mock.patch.object(installer, "UNINSTALL_KEY", r"Software\MajingToolboxTest\None"),
                  mock.patch.object(installer, "desktop_dir", lambda: os.path.join(self.t, "desk")),
                  mock.patch.object(installer, "start_menu_dir", lambda: os.path.join(self.t, "menu")),
                  mock.patch.object(installer, "autostart_set", mock.Mock()), mock.patch.object(cli_setup, "uninstall", mock.Mock()),
                  mock.patch.object(sys, "executable", self.exe), mock.patch.object(sys, "frozen", True, create=True)):
            p.start()
            self.addCleanup(p.stop)

    def run_app(self):
        p = subprocess.Popen([self.exe, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=installer.NOWIN)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        return p

    def test_shortcut(self):
        installer.ensure_uninstaller()                                        # 早先装的，启动时补上
        lnk = os.path.join(self.d, installer.UNINSTALL_LNK)
        pythoncom.CoInitialize()
        s = win32com.client.Dispatch("WScript.Shell").CreateShortCut(lnk)
        self.assertEqual((s.TargetPath.lower(), s.Arguments), (self.exe.lower(), "--uninstall"))
        self.assertNotEqual(os.path.normcase(s.WorkingDirectory), os.path.normcase(self.d), "起始位置占着安装目录就删不掉")

    def test_uninstall_while_running(self):
        """工具箱还在托盘里跑：先关掉，整个文件夹删干净，更新下来的程序也删掉（不然重装又打开旧版），设置留着。"""
        installer.ensure_uninstaller()
        lad = os.path.join(self.t, "lad", "MajingToolbox")
        os.makedirs(os.path.join(lad, "payload", "2.0.276"))
        os.makedirs(os.path.join(self.t, "ad", "MajingToolbox"))
        p = self.run_app()
        from majing.core import sshconf
        cfg = os.path.join(sshconf.ssh_dir(), "config")
        self.assertTrue(cfg.startswith(self.t))
        with open(cfg, "w", encoding="utf-8") as f:
            f.write('Host a\n    User 123456789\n    IdentityFile ~/.ssh/k\n    ProxyCommand "C:/x/%s" ~/.ssh/k %%r %%h %%p\n' % sshconf.LINK_NAME)
        os.chdir(self.d)                                                      # 从安装目录里双击打开的
        self.assertTrue(installer.uninstall({}, lambda *_: None)["ok"])
        self.assertIsNotNone(p.poll())
        with open(cfg, encoding="utf-8") as f:
            self.assertIn("_dial@%h", f.read())                               # 转接程序删了，共享主机换回只用系统 ssh 的写法
        self.assertTrue(_gone(self.d))
        self.assertFalse(os.path.exists(os.path.join(lad, "payload")))
        self.assertTrue(os.path.exists(os.path.join(self.t, "ad", "MajingToolbox")))

    def test_keep_other_files(self):
        installer.ensure_uninstaller()
        mine = os.path.join(self.d, "我的论文.docx")
        with open(mine, "w") as f:
            f.write("x")
        self.assertTrue(installer.uninstall({}, lambda *_: None)["ok"])
        self.assertTrue(_gone(self.exe))
        time.sleep(0.3)
        self.assertEqual(os.listdir(self.d), ["我的论文.docx"])

    def test_ask_first(self):
        """新版听得懂“退出”：让它自己收尾，不硬关。"""
        p, asked = self.run_app(), threading.Event()
        t = tray.Tray(tray.instance_key(""), "t", "", lambda: None, lambda: (asked.set(), time.sleep(0.5), p.terminate()))
        with mock.patch.object(tray.Tray, "_add", lambda self: None), mock.patch.object(tray, "_tray", None):
            t.start()
            self.addCleanup(lambda: tray._u().PostMessageW(t.hwnd, 0x0010, 0, 0))
            t0 = time.time()
            installer.quit_running(self.exe)
        self.assertTrue(asked.is_set())
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(p.wait(1), 1)                                        # 1 = 它自己退的；硬关的是 0

    def test_leave_others_alone(self):
        other = os.path.join(self.t, "别的", installer.EXE_NAME)
        os.makedirs(os.path.dirname(other))
        shutil.copyfile(self.exe, other)
        p = subprocess.Popen([other, "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=installer.NOWIN)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        installer.quit_running(self.exe)
        self.assertIsNone(p.poll())


if __name__ == "__main__":
    unittest.main()
