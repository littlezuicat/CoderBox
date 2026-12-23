# -*- coding: utf-8 -*-
"""主机检测的节奏：连不上要退避，密码不对要停，有长连接就不新建。"""
import sys
import threading
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import hostcheck, sshhosts


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def time(self):
        return self.t


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.clock, self.calls = Clock(), 0
        self.result = {"ok": False, "error": "连接 1.2.3.4:22 超时"}
        self.params = {"host": "1.2.3.4", "port": 22, "user": "u", "password": "a", "addrs": [{"host": "1.2.3.4", "port": 22}]}
        self.ips = ["10.0.0.2"]
        self.live = None

        def check(alias):
            self.calls += 1
            return dict(self.result)
        for obj, name, val in ((hostcheck, "time", self.clock), (sshhosts, "check", check), (sshhosts, "_params", lambda a: dict(self.params)),
                               (sshhosts, "_put_status", lambda *a: None), (hostcheck, "_live", lambda a: self.live), (sshhosts, "_alive", lambda c: True),
                               (hostcheck.socket, "gethostbyname_ex", lambda h: (h, [], list(self.ips)))):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        hostcheck._ST.clear()
        hostcheck._NET.update(ips=None, t=0.0)

    def rounds(self, seconds):
        """像界面那样每 45 秒问一次，返回这段时间真的连了几次。"""
        n = self.calls
        end = self.clock.t + seconds
        while self.clock.t < end:
            hostcheck.check("h", auto=True)
            self.clock.t += 45
        return self.calls - n

    def test_offline_backs_off(self):
        self.assertLessEqual(self.rounds(7200), 14)              # 原来 160 次
        self.assertGreaterEqual(self.calls, 6, "也不能一直不试")

    def test_wrong_password_stops_until_changed(self):
        self.result = {"ok": False, "error": "认证失败：密码或密钥不对。"}
        self.assertEqual(self.rounds(7200), 1)
        self.params["password"] = "b"
        self.assertEqual(self.rounds(450), 1)

    def test_manual_always_checks_and_resets(self):
        self.rounds(3600)
        n = self.calls
        self.result = {"ok": True, "via": "key", "ms": 5}
        self.assertTrue(hostcheck.check("h")["ok"])
        self.assertEqual(self.calls, n + 1)

    def test_live_connection_is_reused(self):
        self.live = mock.Mock(tb_via="key", tb_internal=True, tb_addr={"host": "1.2.3.4", "port": 22})
        self.assertEqual(self.rounds(3600), 0)
        self.assertTrue(hostcheck.check("h", auto=True)["ok"])

    def test_live_moves_to_lan(self):
        """长连接走着中转、内网又通了：要把长连接换过去；经别的主机借道的内网不算公网，不用反复测。"""
        self.params["addrs"] = [{"host": "10.0.0.9", "port": 22, "via": "w"}, {"host": "1.2.3.4", "port": 22}]
        self.live = mock.Mock(tb_via="share", tb_internal=False, tb_addr={"host": "1.2.3.4", "port": 22})
        self.result = {"ok": True, "via": "key", "ms": 5, "addr": self.params["addrs"][0]}
        moved = threading.Event()

        def to_lan(a):
            self.live = mock.Mock(tb_via="key", tb_internal=False, tb_addr=self.params["addrs"][0])
            moved.set()
        with mock.patch.object(sshhosts, "far", lambda a: self.live.tb_addr["host"] == "1.2.3.4"), mock.patch.object(sshhosts, "to_lan", to_lan):
            hostcheck.check("h", auto=True)
            self.assertTrue(moved.wait(2))
            self.assertEqual(self.rounds(3600), 0)

    def test_live_over_wan_rechecks_for_lan(self):
        self.params["addrs"].append({"host": "192.168.1.5", "port": 22})
        self.live = mock.Mock(tb_via="key", tb_internal=False, tb_addr={"host": "1.2.3.4", "port": 22})
        self.result = {"ok": True, "via": "key", "ms": 5}
        self.assertIn(self.rounds(3600), range(8, 14))

    def test_network_change_retries_at_once(self):
        self.rounds(3600)
        n = self.calls
        self.ips = ["192.168.1.9"]
        hostcheck.check("h", auto=True)
        self.assertEqual(self.calls, n + 1)

    def test_ok_without_live_is_not_hammered(self):
        self.result = {"ok": True, "via": "share", "ms": 5}
        self.assertLessEqual(self.rounds(3600), 21)


class LogTest(unittest.TestCase):
    def test_paramiko_noise(self):
        import logging
        from majing.log import _QuietParamiko
        f = _QuietParamiko()
        lines = ["Exception (client): Error reading SSH protocol banner", "Traceback (most recent call last):", '  File "x.py", line 1, in run', "EOFError", "",
                 "During handling of the above exception, another exception occurred:", "paramiko.ssh_exception.SSHException: Error reading SSH protocol banner"]
        kept = [m for m in lines * 50 if f.filter(logging.LogRecord("paramiko.transport", logging.ERROR, "", 0, m, None, None))]
        self.assertEqual(kept, lines[:1])
        self.assertTrue(f.filter(logging.LogRecord("majing.ssh", logging.ERROR, "", 0, "Traceback x", None, None)))


if __name__ == "__main__":
    sys.exit(unittest.main())
