# -*- coding: utf-8 -*-
"""「环境」：探测结果认得对；选了环境后新终端补的命令在真 shell 里管用；没选过就什么都不补。"""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import sshconf, sshenv

OUT = """SH=bash
BASE=/root/miniconda3
ENV=/root/miniconda3|/data/mc3|3.11.7-h955ad1f_0.json|
ENV=/root/miniconda3/envs/sr|/data/mc3/envs/sr|3.10.13-h955ad1f_0.json|2.1.0+cu118.dist-info
ENV=/root/miniconda3/envs/Dehaze|/data/mc3/envs/Dehaze|3.8.18-x.json|1.12.1-py3.8.egg-info
ENV=/data/mc3/envs/sr|/data/mc3/envs/sr|3.10.13-h955ad1f_0.json|2.1.0+cu118.dist-info
CUR=/data/mc3
PY=Python 3.10.12
TORCH=
DONE=1
"""


class ParseTest(unittest.TestCase):
    def test_linux(self):
        r = sshenv._parse(OUT)
        self.assertEqual([(e["name"], e["py"], e["torch"]) for e in r["envs"]],
                         [("系统环境", "3.10.12", ""), ("base", "3.11.7", ""), ("Dehaze", "3.8.18", "1.12.1"), ("sr", "3.10.13", "2.1.0")])
        self.assertEqual(r["default"], "/root/miniconda3")

    def test_no_gpu_no_conda(self):
        r = sshenv._parse("SH=zsh\nBASE=\nDONE=1\n")
        self.assertEqual([e["id"] for e in r["envs"]], ["system"])

    def test_project_env(self):
        r = sshenv._parse("BASE=C:\\mc\nENV=D:\\work\\sr\\.conda|d:\\work\\sr\\.conda|3.8.20-x.json|\nDONE=1", True, "cmd")
        self.assertEqual(r["envs"][1]["name"], "sr/.conda")

    def test_cut_off(self):
        # Windows 上 python 指向 Anaconda：没手动选过时默认就是它，不是那个空的“系统环境”
        r = sshenv._parse("BASE=C:\\ana\nENV=C:\\ana|c:\\ana|3.8.19-x.json|\nCUR=c:\\ana\nDONE=1", True, "cmd")
        self.assertEqual((r["default"], r["envs"][1]["exe"]), ("C:\\ana", "C:\\ana\\python.exe"))
        self.assertIsNone(sshenv._parse(OUT.replace("DONE=1", "")))


class PickTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        p = mock.patch.object(sshconf, "_host_meta_path", lambda: os.path.join(self.dir, "meta.json"))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)
        sshenv._SEEN["h"] = sshenv._parse(OUT)

    def test_pick(self):
        self.assertEqual(sshenv.enter_line("h"), "")
        self.assertTrue(sshenv.set_env("h", "/root/miniconda3/envs/sr")["ok"])
        self.assertIn("conda activate /root/miniconda3/envs/sr", sshenv.enter_line("h"))
        self.assertTrue(sshenv.set_env("h", "/root/miniconda3")["ok"])          # 选回默认 = 没选
        self.assertEqual(sshenv.enter_line("h"), "")
        self.assertFalse(sshenv.set_env("h", "/nope")["ok"])

    def test_meta_kept(self):
        """记环境不能把备注、置顶弄丢，反过来也一样。"""
        sshconf._save_host_meta({"remarks": {"h": "备注"}, "pinned": {"h": 5}})
        sshenv.set_env("h", "system")
        m = sshconf._load_host_meta()
        self.assertEqual((m["remarks"], m["pinned"], m["envs"]["h"]["id"]), ({"h": "备注"}, {"h": 5}, "system"))

    def test_odd_paths(self):
        sshenv._store("h", {"id": "/a b/it's", "base": "/a b", "sh": "bash"})
        self.assertIn("'/a b/it'\"'\"'s'", sshenv.enter_line("h"))
        sshenv._store("h", {"id": "/a\nrm -rf x", "base": "/a", "sh": "bash"})
        self.assertEqual(sshenv.enter_line("h"), "")
        sshenv._store("h", {"id": "C:\\e\\sr", "base": "C:\\mc", "sh": "cmd"})
        self.assertEqual(sshenv.enter_line("h"), '"C:\\mc\\Scripts\\activate.bat" "C:\\e\\sr" && cls')

    def test_switch(self):
        """开着的终端跟着换环境：不清屏；选回默认的也要敲；没读过环境就什么都不敲。"""
        self.assertEqual(sshenv.switch_line("h"), " . /root/miniconda3/etc/profile.d/conda.sh && conda activate /root/miniconda3")
        sshenv.set_env("h", "/root/miniconda3/envs/sr")
        self.assertEqual(sshenv.switch_line("h"), " . /root/miniconda3/etc/profile.d/conda.sh && conda activate /root/miniconda3/envs/sr")
        sshenv.set_env("h", "system")
        self.assertTrue(sshenv.switch_line("h").endswith('paste -sd: -)"'))
        for sh, end in (("cmd", '"C:\\e"'), ("powershell", "'C:\\e'"), ("fish", "activate 'C:\\e'")):
            sshenv._store("h", {"id": "C:\\e", "base": "C:\\mc", "sh": sh})
            self.assertTrue(sshenv.switch_line("h").endswith(end), sshenv.switch_line("h"))
        self.assertEqual(sshenv.switch_line("没读过"), "")

    def test_follow_only_idle(self):
        """敲过字的终端先查是不是停在提示符上，正在跑程序的绝不送字。"""
        from majing.core import sshterm
        sent = []
        with mock.patch.object(sshterm, "at_prompt", lambda t: t == "idle"), mock.patch.object(sshterm, "term_input", lambda t, d: sent.append((t, d)) or True):
            self.assertEqual(sshterm.term_follow_env("h", ["new"], ["busy", "idle"]), ["new", "idle"])
        self.assertEqual([t for t, _ in sent], ["new", "idle"])
        self.assertTrue(all(d.endswith("\r") and "clear" not in d for _, d in sent))

    def test_run_line(self):
        line = sshenv._run_line
        self.assertEqual(line("bash", "/mc/envs/sr/bin/python", "/cloud/sr", "/cloud/sr/tools/train.py"), "cd /cloud/sr && /mc/envs/sr/bin/python tools/train.py")
        self.assertEqual(line("zsh", "/usr/bin/python3", "/a b", "/a b/it's.py"), "cd '/a b' && /usr/bin/python3 'it'\"'\"'s.py'")
        self.assertEqual(line("bash", "/p", "/d", "/d/-x.py"), "cd /d && /p ./-x.py")
        self.assertEqual(line("bash", "/p", "/", "/x.py"), "cd / && /p x.py")
        self.assertEqual(line("cmd", "C:\\mc\\python.exe", "/D:/my proj", "/D:/my proj/a/b.py"), 'cd /d "D:\\my proj" && "C:\\mc\\python.exe" "a\\b.py"')
        self.assertEqual(line("cmd", "p", "/D:/a", "/D:/a/-x.py"), 'cd /d "D:\\a" && "p" ".\\-x.py"')
        self.assertEqual(line("cmd", "p", "/D:", "/D:/b.py"), 'cd /d "D:\\" && "p" "b.py"')
        self.assertEqual(line("powershell", "p", "/D:/o'k", "/D:/o'k/b.py"), "cd 'D:\\o''k'; & 'p' 'b.py'")

    def test_workdir(self):
        """跑在 git 仓库根目录；不在仓库里就是脚本自己的目录。"""
        import contextlib

        class Sftp:
            def stat(self, p):
                if p not in ("/cloud/sr/.git", "/C:/w/p/.git"):
                    raise FileNotFoundError(p)

        @contextlib.contextmanager
        def lease(alias):
            yield None, Sftp()
        with mock.patch.object(sshenv, "_lease", lease):
            for path, want in (("/cloud/sr/tools/a/t.py", "/cloud/sr"), ("/cloud/other/t.py", "/cloud/other"), ("/t.py", "/"), ("/C:/w/p/x/t.py", "/C:/w/p"), ("/C:/t.py", "/C:")):
                self.assertEqual(sshenv._workdir("h", path), want)

    def test_run_uses_pick(self):
        with mock.patch.object(sshenv, "_workdir", lambda a, p: "/w"):
            self.assertEqual(sshenv.run_line("h", "/w/t.py")["line"], "cd /w && /root/miniconda3/bin/python t.py")
            sshenv.set_env("h", "/root/miniconda3/envs/sr")
            self.assertEqual(sshenv.run_line("h", "/w/t.py")["line"], "cd /w && /root/miniconda3/envs/sr/bin/python t.py")
            sshenv.set_env("h", "system")
            self.assertIn("没有 Python", sshenv.run_line("h", "/w/t.py")["error"])          # OUT 里没给系统 Python 的路径

    def test_short_enough(self):
        import base64
        self.assertLess(len(base64.b64encode(sshenv._PS1.encode("utf-16-le"))) + 80, 8191)


if __name__ == "__main__":
    unittest.main()
