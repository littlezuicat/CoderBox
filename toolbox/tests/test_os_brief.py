# -*- coding: utf-8 -*-
"""主机卡片上的操作系统短名字：各系统的真实输出格式认得对，认不出就不显示，采样时每条连接只认一次。"""
import os
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import gpumon, sshconf, sshsys


def brief(kind, out):
    with mock.patch.object(sshsys, "detect_os", lambda c: kind), mock.patch.object(sshsys, "_run", lambda c, cmd, t: (0, out, "")):
        return sshsys.os_brief(object())


def win(product, build):
    return "\r\nHKEY_LOCAL_MACHINE\\SOFTWARE\\...\\CurrentVersion\r\n    ProductName    REG_SZ    %s\r\n    CurrentBuildNumber    REG_SZ    %s\r\n" % (product, build)


class OsBriefTest(unittest.TestCase):
    def test_linux(self):
        for name, ver, want in (("Ubuntu", "22.04", "Ubuntu 22.04"), ("Debian GNU/Linux", "12", "Debian 12"),
                                ("CentOS Linux", "7", "CentOS 7"), ("Arch Linux", "", "Arch"), ("", "", "Linux")):
            self.assertEqual(brief("Linux", "N=%s\nV=%s\nM=\n" % (name, ver)), {"family": "linux", "name": want})

    def test_windows(self):
        self.assertEqual(brief("Windows", win("Windows 10 Pro", 26300))["name"], "Windows 11")
        self.assertEqual(brief("Windows", win("Windows 10 Home China", 19045))["name"], "Windows 10")
        self.assertEqual(brief("MINGW64_NT-10.0", win("Windows Server 2012 R2 Standard", 9600))["name"], "Windows Server 2012 R2")

    def test_mac(self):
        self.assertEqual(brief("Darwin", "N=\nV=\nM=15.2\n"), {"family": "macos", "name": "macOS 15.2"})

    def test_unknown(self):
        self.assertIsNone(brief("Windows", "access denied"))
        self.assertIsNone(brief("Linux", ""))


class LearnTest(unittest.TestCase):
    def test_once_per_connection_and_saved(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sshconf, "_os_path", lambda: os.path.join(d, "os.json")):
            m, sent, info = gpumon.Monitor(), [], {"family": "linux", "name": "Ubuntu 22.04"}
            m.emit = lambda t, x=None: sent.append((t, x))
            read = mock.Mock(return_value=info)
            a, b = object(), object()
            with mock.patch.object(gpumon.sshhosts, "os_brief", read):
                for c in (a, a, b):
                    m._learn_os("lab", c)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(sent, [("hosts:os", {"alias": "lab", "os": info})])       # 没变就不再通知
            self.assertEqual(sshconf.load_os(), {"lab": info})


if __name__ == "__main__":
    unittest.main()
