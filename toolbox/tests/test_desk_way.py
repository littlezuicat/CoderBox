# -*- coding: utf-8 -*-
"""远程桌面选路：对方换了 ID 认得出；连不回本机时借内网里的主机转；上次的码率下次接着用。"""
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import devsame, rdesk, sshdesk


class IdTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for k, v in (("_HOST_ID", ""), ("_HOST_ID_ENC", "")):
            p = mock.patch.object(rdesk, k, v)
            p.start()
            self.addCleanup(p.stop)

    def _toml(self, s):
        with open(os.path.join(self.d, "RustDesk.toml"), "w", encoding="utf-8") as f:
            f.write(s)

    def test_id_follows_rustdesk(self):
        """RustDesk 自己换了 ID（中控说重复了），配置文件一变就要重新问，不能一直报旧的。"""
        now = ["536107258"]
        run = mock.Mock(side_effect=lambda *a, **k: mock.Mock(stdout=now[0] + "\n"))
        with mock.patch.object(rdesk, "_cfg_dir", return_value=self.d), mock.patch.object(rdesk, "ensure_binary", return_value="x"), \
                mock.patch.object(rdesk.subprocess, "run", run):
            self._toml("enc_id = '00aaa'\n")
            self.assertEqual(rdesk.get_rd_id(), "536107258")
            self.assertEqual(rdesk.get_rd_id(), "536107258")
            self.assertEqual(run.call_count, 1)              # 没变就不再起进程
            now[0] = "1297313846"
            self._toml("enc_id = '00bbb'\n")
            self.assertEqual(rdesk.get_rd_id(), "1297313846")

    def test_ask_running_host_when_offline(self):
        """对方是旧版本、一直报旧 ID：中控说不在线之后去问它正在跑的程序，之后都用问到的。"""
        d = {"rd_id": "536107258"}
        with mock.patch.dict(sshdesk._ID_FIX, clear=True), mock.patch.dict(rdesk._CORE_OFFLINE, clear=True), \
                mock.patch.object(sshdesk, "_run", return_value=(0, "1297313846\r\n", "")) as run:
            self.assertEqual(sshdesk._live_rd_id(None, "a", d), "536107258")
            run.assert_not_called()                          # 平时不多问
            rdesk._CORE_OFFLINE["a"] = time.time()
            self.assertEqual(sshdesk._live_rd_id(None, "a", d), "1297313846")
            self.assertEqual(sshdesk._live_rd_id(None, "a", d), "1297313846")
            self.assertEqual(run.call_count, 1)
            self.assertEqual(sshdesk._live_rd_id(None, "a", {"rd_id": "777777777"}), "777777777")   # 它又换了，不用旧结论


class LanWayTest(unittest.TestCase):
    """两条内网路一起走：不再先干等 1.5 秒。"""

    def _go(self, borrow, back=None):
        b = rdesk.RevBridge()
        self.addCleanup(b.close)
        if back is not None:
            threading.Timer(back, b.ready_ev.set).start()
        t = time.time()
        with mock.patch.object(sshdesk, "_desk_via", side_effect=lambda *a: borrow(b)) as via:
            r = sshdesk._lan_way("a", b, ["10.1.1.1"], 21118)
        return r, time.time() - t, via.called

    def test_borrow_starts_early(self):
        r, took, _ = self._go(lambda b: b.ready_ev.set())
        self.assertTrue(r)
        self.assertLess(took, 0.8)

    def test_direct_answer_needs_no_helper(self):
        r, took, called = self._go(lambda b: None, back=0.05)
        self.assertEqual((r, called), (True, False))

    def test_slow_direct_still_counts(self):
        self.assertTrue(self._go(lambda b: False, back=0.9)[0])

    def test_no_way(self):
        r, took, _ = self._go(lambda b: False)
        self.assertFalse(r)
        self.assertLess(took, 2.2)


class DeadControllerTest(unittest.TestCase):
    """主控没了又没说一声（崩溃、换网），而且接收窗口还满着：对方那头要自己断开，别占着 RustDesk。"""

    def _run(self, start):
        lan, desk = socket.create_server(("127.0.0.1", 0)), socket.create_server(("127.0.0.1", 0))
        self.addCleanup(lan.close)
        self.addCleanup(desk.close)
        start(lan.getsockname()[1], desk.getsockname()[1])
        lan.settimeout(8)
        desk.settimeout(8)
        me, _ = lan.accept()
        self.addCleanup(me.close)
        got = b""
        while len(got) < 32:
            got += me.recv(32 - len(got))
        me.sendall(b"\x01")
        d, _ = desk.accept()
        d.settimeout(0.5)
        end = time.time() + 1.5                              # 有心跳就一直连着（超过一次超时的时间）
        while time.time() < end:
            me.sendall(b"hb")
            self.assertEqual(d.recv(2), b"hb")
            time.sleep(0.2)
        d.settimeout(6)
        t = time.time()
        with self.assertRaises(OSError):                     # 之后主控不读也不发；RustDesk 一直往外发，堵满后应当很快出错
            while time.time() - t < 6:
                d.sendall(b"v" * 65536)
        self.assertLess(time.time() - t, 4)

    def test_linux_helper(self):
        def start(lan, desk):
            p = subprocess.Popen([sys.executable, "-c", sshdesk._LINUX_REV_PY, "127.0.0.1", str(lan), "t" * 32, str(desk), "1", "mjrd-test"])
            self.addCleanup(p.wait, 5)
            self.addCleanup(p.kill)
        self._run(start)


class ViaTest(unittest.TestCase):
    def setUp(self):
        for d in (sshdesk._VIA, sshdesk._NO_VIA):
            p = mock.patch.dict(d, clear=True)
            p.start()
            self.addCleanup(p.stop)
        self.bridge = mock.Mock(closed=False, ready_ev=threading.Event())
        self.tried = []

    def _go(self, hosts, helpers, ok, ips=("10.90.93.31", "192.168.1.101")):
        def dial(c, via, ip, port, mark=True, idle=0):
            self.tried.append((via, ip))
            self.assertGreater(idle, 5)                      # 主控没了要自己断开
            self.assertFalse(mark)                           # 失败不能连累 SSH 的借道
            return mock.Mock() if (via, ip) in ok else None
        with mock.patch.object(sshdesk, "list_hosts", return_value=hosts), mock.patch.object(sshdesk, "exec_client"), \
                mock.patch.object(devsame, "_helpers", return_value=helpers), mock.patch.object(devsame, "dial_back", side_effect=dial):
            return sshdesk._desk_via("a", self.bridge, ips, 21118)

    def test_borrow_helper(self):
        self.assertTrue(self._go([{"alias": "a"}], ["w"], {("w", "10.90.93.31")}))
        self.bridge.put_ready.assert_called_once()
        self.assertEqual(self.tried, [("w", "10.90.93.31")])  # 192.168.x 到处都有，不借不相干的主机去连

    def test_own_jump_may_use_private_ip(self):
        self.assertTrue(self._go([{"alias": "a", "jump": "j"}], [], {("j", "192.168.1.101")}))

    def test_fail_is_remembered(self):
        self.assertFalse(self._go([{"alias": "a"}], ["w"], set()))
        self.tried.clear()
        self.assertFalse(self._go([{"alias": "a"}], ["w"], set()))
        self.assertEqual(self.tried, [])


class BridgeTest(unittest.TestCase):
    def test_ready_socket_is_used_as_is(self):
        """借来的连接已经直通对方桌面端口，前面不能再插控制字节。"""
        b = rdesk.RevBridge()
        self.addCleanup(b.close)
        near, far = socket.socketpair()
        self.addCleanup(far.close)
        b.put_ready(near, "10.0.0.9")
        self.assertTrue(b.wait_ready(0.1))
        host = b.target if b.target.startswith("127.0.10.") else "127.0.0.1"
        c = socket.create_connection((host, b.loc_sock.getsockname()[1]), 3)
        self.addCleanup(c.close)
        far.settimeout(3)
        c.settimeout(3)
        far.sendall(b"hello")
        self.assertEqual(c.recv(16), b"hello")
        c.sendall(b"hi")
        self.assertEqual(far.recv(16), b"hi")


class CoreLogTest(unittest.TestCase):
    def test_core_log_feeds_next_open(self):
        proc = mock.Mock(stderr=io.BytesIO("rate -> 8033 kbps (rtt 391 ms, rx 10711 kbps)\nconnect failed: 目标远程桌面未在线\n".encode("utf-8")))
        proc.wait.return_value = 0
        proc.poll.return_value = 0
        with mock.patch.dict(rdesk._LAST_RATE, clear=True), mock.patch.dict(rdesk._CORE_OFFLINE, clear=True):
            before = set(threading.enumerate())
            rdesk._watch_core("a", proc, "lan")
            for t in set(threading.enumerate()) - before:
                t.join(3)
            self.assertEqual(rdesk._LAST_RATE, {("a", "lan"): 8033})
            self.assertIn("a", rdesk._CORE_OFFLINE)


if __name__ == "__main__":
    unittest.main()
