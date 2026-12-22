# -*- coding: utf-8 -*-
"""认出过显卡的主机，偶发一次没查到不能马上改口说“没有 NVIDIA 显卡”。"""
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import gpumon

OK = (0, "0, GPU-1, NVIDIA GeForce RTX 5050 Laptop GPU, 31, 445, 8151, 46\n", "")
FAIL = (1, "", "")


class NoGpuTest(unittest.TestCase):
    def play(self, *results):
        m = gpumon.Monitor()
        m.os["winpc"] = "windows"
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


if __name__ == "__main__":
    unittest.main()
