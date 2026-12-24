# -*- coding: utf-8 -*-
"""认出过显卡的主机，偶发一次没查到不能马上改口说“没有 NVIDIA 显卡”。"""
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import expmon, gpumon, trainprog

OK = (0, "0, GPU-1, NVIDIA GeForce RTX 5050 Laptop GPU, 31, 445, 8151, 46\n", "")
FAIL = (1, "", "")


class NoGpuTest(unittest.TestCase):
    def play(self, *results):
        m = gpumon.Monitor()
        m.os["winpc"] = "windows"
        m._learn_os = mock.Mock()                            # 认系统另有测试（test_os_brief），这里只排练 nvidia-smi 的输出
        m._training_pool = mock.Mock()
        states = []
        with mock.patch.object(gpumon.sshhosts, "exec_client", lambda a: object()), \
                mock.patch.object(gpumon.sshhosts, "_run", mock.Mock(side_effect=results)):
            for _ in results:
                m.poll_one("winpc")
                states.append(m.samples["winpc"]["state"])
        return m, states

    def test_one_miss_keeps_gpu(self):
        m, states = self.play(OK, FAIL, OK, FAIL, FAIL, OK)
        self.assertEqual(states, ["ok"] * 6)
        self.assertFalse(m.nogpu)

    def test_really_gone(self):
        self.assertEqual(self.play(OK, FAIL, FAIL, FAIL)[1], ["ok", "ok", "ok", "nogpu"])

    def test_never_had_gpu(self):
        m, states = self.play(FAIL)
        self.assertEqual(states, ["nogpu"])
        self.assertIn("winpc", m.nogpu)


class SharedCardTest(unittest.TestCase):
    """一张卡上有几个训练就给几条，先启动的在前；认不出进度又不像训练的不占一行。"""

    def test_all_jobs_listed(self):
        def g(pid, start, gpus, cmd):
            return {"pid": pid, "start": start, "gpus": set(gpus), "cmd": cmd, "cwd": "/job", "user": "u"}
        reader = mock.Mock(untracked=set(), by_pid={11: {"name": "wb", "fraction": 0.3, "eta": 100}},
                           last_groups=[g(12, 60, [0], "python main.py --mode train --model_name late"), g(11, 50, [0], "python main.py --mode train"),
                                        g(13, 70, [1], "python assess.py"), g(14, 80, [1], "python train.py --out /runs/nafnet")])
        local = mock.Mock(by_pid={12: ([0], {"name": "late", "fraction": 0.2, "eta": 200})})
        m = gpumon.Monitor()
        gpus = [{"index": i, "uuid": "GPU-%d" % i} for i in (0, 1)]
        m.samples["h"] = {"t": 1, "state": "ok", "gpus": gpus}
        m._training["h"], m._local_prog["h"] = reader, local
        m._sample_training("h", object(), gpus)
        got = {u: [(x["name"], x["fraction"]) for x in items] for u, items in m.samples["h"]["training"].items()}
        self.assertEqual(got, {"GPU-0": [("wb", 0.3), ("late", 0.2)], "GPU-1": [("nafnet", None)]})
        self.assertEqual([x["pid"] for x in local.sample_linux.call_args[0][2]], [12, 13, 14])



class HelperTest(unittest.TestCase):
    """训练自己拉起来的后台进程也开着显卡，不能当成另一次训练（msh3 上 torch.compile 的编译进程就多出过一条）。"""
    PY = "/envs/esc/bin/python "
    LIB = "/envs/esc/lib/python3.10/site-packages/"

    def names(self, *procs):
        info = {"gpus": [{"index": 0, "uuid": "GPU-0", "mem_used": 12000}], "apps": {},
                "procs": [{"pid": pid, "ppid": ppid, "user": "u", "etimes": 100 - ppid, "cwd": "/job", "out1": "", "out2": "", "cvd": "0", "pcmd": "", "cmd": cmd}
                          for pid, ppid, cmd in procs]}
        return [g["pid"] for g in expmon.build_groups(info, 1000)]

    def test_compile_workers(self):
        w = self.PY + self.LIB + "torch/_inductor/compile_worker/__main__.py --workers=32 --parent=10 --read-fd=9 --write-fd=12"
        self.assertEqual(self.names((10, 1, self.PY + "esc/train.py -opt a.yaml"), (11, 10, w), (12, 11, w), (13, 10, self.PY + "esc/train.py -opt a.yaml")), [10])
        self.assertEqual(self.names((12, 1, w)), [])          # 训练已经没了，剩下的编译进程也不算
        self.assertTrue(trainprog._SKIP_WIN_CMD.search(r"python C:\env\Lib\site-packages\torch\_inductor\compile_worker\__main__.py --workers=8"))

    def test_leader_is_oldest(self):
        t = self.PY + "train.py"
        self.assertEqual(self.names((5, 90, t), (90, 1, t)), [90])

    def test_library_script(self):
        lib = self.PY + "-u " + self.LIB + "somelib/worker.py --fd 3"
        self.assertEqual(self.names((10, 1, self.PY + "train.py"), (11, 10, lib)), [10])
        self.assertEqual(self.names((11, 1, lib)), [11])      # 直接用库里的脚本训练，照算
        self.assertEqual(self.names((10, 1, self.PY + "queue.py"), (11, 10, self.PY + "train.py --out /runs/a"), (12, 10, self.PY + "train.py --out /runs/b")), [10, 11, 12])


if __name__ == "__main__":
    unittest.main()
