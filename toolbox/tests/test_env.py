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
V conda=24.1.2-py311h06a4308_0.json
ENV=/root/miniconda3|/data/mc3|3.11.7-h955ad1f_0.json|
ENV=/root/miniconda3/envs/sr|/data/mc3/envs/sr|3.10.13-h955ad1f_0.json|2.1.0+cu118.dist-info
ENV=/root/miniconda3/envs/Dehaze|/data/mc3/envs/Dehaze|3.8.18-x.json|1.12.1-py3.8.egg-info
ENV=/data/mc3/envs/sr|/data/mc3/envs/sr|3.10.13-h955ad1f_0.json|2.1.0+cu118.dist-info
CUR=/data/mc3
V driver=535.129.03
V cuda=11.8, V11.8.89
V gcc=11.4.0
V git=git version 2.34.1
V tmux=tmux 3.2a
V node=v20.11.0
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
        t = {x["id"]: (x["on"], x["ver"]) for x in r["tools"]}
        self.assertEqual((t["driver"], t["cuda"], t["conda"], t["tmux"], t["git"], t["node"]),
                         ((True, "535.129.03"), (True, "11.8"), (True, "24.1.2"), (True, "3.2a"), (True, "2.34.1"), (True, "20.11.0")))
        self.assertEqual(t["docker"], (False, ""))

    def test_no_gpu_no_conda(self):
        r = sshenv._parse("SH=zsh\nBASE=\nDONE=1\n")
        self.assertEqual([e["id"] for e in r["envs"]], ["system"])
        self.assertFalse({"driver", "cuda"} & {t["id"] for t in r["tools"]})
        self.assertNotIn("tmux", [t["id"] for t in sshenv._parse("BASE=\nDONE=1", True, "cmd")["tools"]])

    def test_project_env(self):
        r = sshenv._parse("BASE=C:\\mc\nENV=D:\\work\\sr\\.conda|d:\\work\\sr\\.conda|3.8.20-x.json|\nDONE=1", True, "cmd")
        self.assertEqual(r["envs"][1]["name"], "sr/.conda")

    def test_cut_off(self):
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

    def test_short_enough(self):
        import base64
        self.assertLess(len(base64.b64encode(sshenv._PS1.encode("utf-16-le"))) + 80, 8191)


if __name__ == "__main__":
    unittest.main()
