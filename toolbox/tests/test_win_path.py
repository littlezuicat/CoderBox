# -*- coding: utf-8 -*-
"""Windows 主机登录进去 PATH 残缺时，系统命令也要能用；PATH 正常的一个字都不改。"""
import io
import os
import subprocess
import sys
import types
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import sshconn, winopen

FULL = r"C:\Tools;C:\Windows\system32\;C:\Windows"


class Client:
    """像共享服务那样用 cmd.exe /C 跑命令，PATH 由测试指定。"""

    def __init__(self, path, lose_err=False):
        self.env = {**os.environ, "PATH": path}
        self.lines, self.lose_err = [], lose_err

    def get_transport(self):
        return self

    def exec_command(self, line, timeout=None):
        self.lines.append(line)
        p = subprocess.run("cmd.exe /D /C " + line, capture_output=True, env=self.env, timeout=30)
        out = io.BytesIO(p.stdout)
        out.channel = types.SimpleNamespace(recv_exit_status=lambda: p.returncode)
        return None, out, io.BytesIO(b"" if self.lose_err else p.stderr)


@unittest.skipUnless(sys.platform == "win32", "要真的 cmd.exe")
class RemoteTest(unittest.TestCase):
    CMD = 'powershell -NoProfile -Command "exit 7"'

    def test_broken_path_is_fixed_once(self):
        c = Client(r"D:\conda\condabin;")
        self.assertEqual(sshconn._run(c, self.CMD, 20)[0], 7)
        self.assertEqual(len(c.lines), 2)
        self.assertEqual(sshconn._run(c, self.CMD, 20)[0], 7)
        self.assertEqual(len(c.lines), 3, "记住了就直接补，不用每次先失败一遍")

    def test_normal_path_is_untouched(self):
        c = Client(os.environ["PATH"])
        self.assertEqual(sshconn._run(c, self.CMD, 20)[0], 7)
        self.assertEqual([x for x in c.lines if not x.startswith("echo")], [self.CMD], "命令本身不能重跑")
        n = len(c.lines)
        sshconn._run(c, self.CMD, 20)
        self.assertEqual(len(c.lines), n + 1, "PATH 是好的就只问一次")

    def test_broken_path_when_stderr_is_lost(self):
        """winpc 遇到的：经中转时报错文字偶尔会丢，不能因此当成没有这个命令。"""
        for path in (r"D:\conda\condabin;", ""):
            c = Client(path, lose_err=True)
            self.assertEqual(sshconn._run(c, self.CMD, 20)[0], 7)
            self.assertTrue(c.tb_bad_path)

    def test_tool_really_missing(self):
        with mock.patch.object(sshconn, "_WIN_TOOLS", ("no-such-tool",)):
            c = Client("")
            self.assertNotEqual(sshconn._run(c, "no-such-tool -x", 20)[0], 0)
            self.assertFalse(getattr(c, "tb_bad_path", False))


class RepairTest(unittest.TestCase):
    def fix(self, path):
        env = {"SystemRoot": r"C:\Windows", **({} if path is None else {"PATH": path})}
        with mock.patch.object(winopen, "_reg_path", lambda user: r"C:\Users\u\bin" if user else FULL):
            return winopen.repair_path(env), env.get("PATH")

    def test_empty_and_partial(self):
        for p in (None, "", r"D:\conda\condabin;"):
            changed, got = self.fix(p)
            parts = [x.rstrip("\\").lower() for x in got.split(";")]
            self.assertTrue(changed)
            self.assertEqual(len(parts), len(set(parts)), "不能重复")
            for want in (r"c:\tools", r"c:\windows\system32", r"c:\windows\system32\windowspowershell\v1.0", r"c:\users\u\bin"):
                self.assertIn(want, parts)
        self.assertTrue(got.endswith(r"D:\conda\condabin"), "原来有的要留着")

    def test_good_path_untouched(self):
        self.assertEqual(self.fix(FULL), (False, FULL))


if __name__ == "__main__":
    unittest.main()
