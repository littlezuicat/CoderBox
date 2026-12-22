# -*- coding: utf-8 -*-
"""命令行版的 ssh 命令解析：和前端用同一组例子。"""
import json
import os
import unittest

import sftpstub  # noqa: F401
from majing.cli.c_hosts import parse_ssh_cmd


class ParseTest(unittest.TestCase):
    def test_same_cases_as_web(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ssh_cmds.json"), encoding="utf-8") as f:
            for cmd, want in json.load(f):
                self.assertEqual(parse_ssh_cmd(cmd), want, cmd)


if __name__ == "__main__":
    unittest.main()
