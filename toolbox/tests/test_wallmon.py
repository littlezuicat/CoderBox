# -*- coding: utf-8 -*-
"""监控页的采样：报数怎么解析、两次相减怎么算，断了怎么退避，没人看了要收干净。"""
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import wallmon

GPU = "G=0, GPU-1, NVIDIA GeForce RTX 4090, 31, 445, 24564, 46"


class ParseTest(unittest.TestCase):
    def test_linux(self):
        a = wallmon.parse(["T=100.0", "C=1000000000", "M=16000 4000", "P= eth0 eth1", "N=lo 9 9", "N=eth0 1000 500", "N=bond0 1000 500", "N=docker0 7 7", GPU], 5)
        b = wallmon.parse(["T=102.0", "C=5000000000", "M=16000 4000", "P= eth0 eth1", "N=lo 999 999", "N=eth0 5000 700", "N=eth1 90000 1", "N=bond0 5000 700"], 9)
        self.assertEqual((a["mem"], sorted(a["nics"]), a["gpus"][0]["mem_total"]), ([4000, 16000], ["eth0"], 24564))
        self.assertEqual(wallmon.rates(a, b, 4), (50.0, [2000, 100]))          # 绑定口、回环不重复算；新插上的 eth1 这次不算

    def test_container_nic(self):
        r = wallmon.parse(["P=", "N=lo 9 9", "N=eth0 10 20", "N=veth12 5 5"], 1)
        self.assertEqual(r["nics"], {"eth0": (10, 20)})

    def test_windows(self):
        a = wallmon.parse(["I=1000 2000", "M=16000 4000", "T=10.5", "W=p {A} 100 100", "W=v {B} 100 100"], 0)
        b = wallmon.parse(["I=1750 3000", "M=16000 4000", "T=11.5", "W=p {A} 600 50", "W=v {B} 9999 9999"], 0)
        self.assertEqual(wallmon.rates(a, b, 8), (25.0, [500, 0]))             # 只有代理的虚拟网卡时才算它；计数清零按 0

    def test_mac(self):
        a, b = wallmon.parse(["N=en0 0 0", "M=16 8", "U=12.5"], 1), wallmon.parse(["N=en0 30 60", "M=16 8", "U=20"], 4)
        self.assertEqual(wallmon.rates(a, b, 8), (20.0, [10, 20]))

    def test_windows_command_fits(self):
        self.assertLess(len(wallmon.command("Windows")), 8000)                 # cmd.exe 一行最多 8191 个字符


class WallTest(unittest.TestCase):
    def play(self, once):
        w = wallmon.Wall()
        with mock.patch.object(wallmon, "GAP", 0), mock.patch.object(wallmon, "IDLE", 0.3), mock.patch.object(wallmon._Host, "_once", once), \
                mock.patch.object(wallmon.sshhosts, "drop_exec"):
            yield w

    def left(self):
        end = time.time() + 3
        while time.time() < end and any(t.name == "wall-x" for t in threading.enumerate()):
            time.sleep(0.02)
        return [t for t in threading.enumerate() if t.name == "wall-x"]

    def test_backoff_and_since(self):
        calls = []

        def once(h):
            calls.append(1)
            raise ConnectionError("超时")
        for w in self.play(once):
            for _ in range(8):
                got = w.tick(["x"])
                time.sleep(0.03)
            self.assertEqual(len(calls), 2)                                    # 马上再试一次，之后就等着
            self.assertEqual(got["x"]["state"], "error")
            self.assertLessEqual(got["x"]["since"], got["x"]["t"])
            w.stop()
            self.assertEqual(self.left(), [])

    def test_idle_quits(self):
        for w in self.play(lambda h: w.put(h.alias, {"state": "ok"})):
            w.tick(["x"])
            time.sleep(0.1)
            self.assertEqual(w.tick(["x"])["x"]["state"], "ok")
            self.assertEqual(self.left(), [])                                  # 没人要数了，自己退出
            self.assertEqual((w.hosts, w.samples), ({}, {}))

    def test_forget_resets_backoff_and_ignores_stale(self):
        fail = [True]

        def once(h):
            if fail[0]:
                raise ConnectionError("超时")
            h.wall.put(h.alias, {"state": "ok", "cpu": 12.0}, who=h)
        for w in self.play(once):
            for _ in range(8):
                got = w.tick(["x"])
                time.sleep(0.03)
            self.assertEqual(got["x"]["state"], "error")
            old = w.hosts["x"]
            fail[0] = False
            w.forget("x")
            self.assertNotIn("x", w.samples)
            for _ in range(10):
                got = w.tick(["x"])
                if got.get("x", {}).get("state") == "ok":
                    break
                time.sleep(0.03)
            self.assertEqual(got.get("x", {}).get("state"), "ok")
            w.put("x", {"state": "error", "error": "旧线程报错"}, who=old)      # 已经被替换掉的旧线程不能把新结果覆盖掉
            self.assertEqual(w.samples["x"]["state"], "ok")
            w.stop()
            self.assertEqual(self.left(), [])


@unittest.skipUnless(sys.platform.startswith("linux"), "只在 Linux 上真跑")
class LinuxScriptTest(unittest.TestCase):
    def test_run(self):
        p = subprocess.run(["sh", "-c", wallmon._LINUX], input=b"\n\n", capture_output=True, timeout=30)
        self.assertEqual(p.stdout.count(b"END"), 2)


if __name__ == "__main__":
    unittest.main()
