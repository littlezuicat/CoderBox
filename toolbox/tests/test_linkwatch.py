# -*- coding: utf-8 -*-
"""断网后老连接看起来还活着（Clash 虚拟网卡在本机替对方应答 TCP）：要自己发现、自己断开，正常的和忙着的不能误关。"""
import socket
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import paramiko
from majing.core import devdisco, linkwatch, sshconn, sshserver

KEY = paramiko.ECDSAKey.generate()


class Srv(paramiko.ServerInterface):
    def check_auth_password(self, u, p):
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, u):
        return "password"


class Net:
    """中间的网：freeze 之后两边都还能写，但什么都到不了对面。"""

    def __init__(self, mute=False):
        self.frozen, self.srv = False, socket.create_server(("127.0.0.1", 0))
        self.a = socket.create_connection(self.srv.getsockname())
        mid1, _ = self.srv.accept()
        far = socket.create_server(("127.0.0.1", 0))
        mid2 = socket.create_connection(far.getsockname())
        b, _ = far.accept()
        far.close()
        for x, y in ((mid1, mid2), (mid2, mid1)):
            threading.Thread(target=self.pipe, args=(x, y), daemon=True).start()
        self.server = paramiko.Transport(b)
        self.server.add_server_key(KEY)
        if mute:                                             # 不理会这类问话的服务器
            self.server._handler_table = {**self.server._handler_table, paramiko.common.MSG_GLOBAL_REQUEST: lambda *_: None}
        threading.Thread(target=self.server.start_server, kwargs={"server": Srv()}, daemon=True).start()
        self.t = paramiko.Transport(self.a)
        self.t.connect(username="u", password="p")

    def pipe(self, x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                if not self.frozen:
                    y.sendall(d)
        except OSError:
            pass

    def close(self):
        for t in (self.t, self.server):
            t.close()
        self.srv.close()


class LinkWatchTest(unittest.TestCase):
    def setUp(self):
        for n, v in (("TICK", 0.05), ("IDLE", 1.0), ("WAIT", 0.2), ("GRACE", 0.6), ("_ANSWERS", set()), ("_FRESH", {})):
            p = mock.patch.object(linkwatch, n, v)
            p.start()
            self.addCleanup(p.stop)

    def net(self, **kw):
        n = Net(**kw)
        self.addCleanup(n.close)
        return n

    def dies(self, t, secs):
        t0 = time.time()
        while t.is_active() and time.time() - t0 < secs:
            time.sleep(0.02)
        return not t.is_active()

    def test_idle_link_stays(self):
        n = self.net()
        linkwatch.watch(n.t, "a:1", 0.6)
        self.assertFalse(self.dies(n.t, 3))

    def test_dead_link_is_closed(self):
        n = self.net()
        linkwatch.watch(n.t, "a:1", 0.6)
        time.sleep(0.4)
        n.frozen = True
        self.assertTrue(self.dies(n.t, 4))

    def test_server_that_never_answers_is_left_alone(self):
        n = self.net(mute=True)
        linkwatch.watch(n.t, "a:1", 0.4)
        self.assertFalse(self.dies(n.t, 3))

    def test_terminal_waits_longer_unless_a_new_link_got_through(self):
        n, m = self.net(), self.net()
        linkwatch.watch(n.t, "a:1", 60)
        time.sleep(0.4)
        n.frozen = True
        self.assertFalse(self.dies(n.t, 2.5), "网络抖一下，终端不能断")
        linkwatch.watch(m.t, "a:1", 60)
        self.assertTrue(self.dies(n.t, 5), "同一地址新开的通了，老的还没回音，就是死了")
        self.assertTrue(m.t.is_active())

    def test_alive(self):
        n = self.net()
        self.assertTrue(linkwatch.alive(n.t))
        n.frozen = True
        self.assertFalse(linkwatch.alive(n.t, 0.5))


class LimiterTest(unittest.TestCase):
    def test_logged_in_links_do_not_use_up_the_source(self):
        m = sshserver._Limiter(64, 8)
        for _ in range(20):                                  # 自己的设备开了二十个终端
            self.assertTrue(m.acquire("10.0.0.2"))
            m.settle("10.0.0.2")
        for _ in range(8):                                   # 没登录的仍然最多 8 条
            self.assertTrue(m.acquire("10.0.0.2"))
        self.assertFalse(m.acquire("10.0.0.2"))
        for _ in range(20):
            m.release("10.0.0.2", True)
        for _ in range(8):
            m.release("10.0.0.2")
        self.assertEqual((m.total, m.per_ip), (0, {}))


class InnerTest(unittest.TestCase):
    """内网地址到不了：第一次等过了，同一个网络里别每开一个终端都再等。"""

    def setUp(self):
        self.tried, self.up, self.ips = [], {"pub.example"}, ["10.1.1.1"]

        def one(p, *a, **k):
            self.tried.append(p["host"])
            if p["host"] not in self.up:
                raise ConnectionError("x")
            return mock.Mock(tb_jump=None), "key"
        for o, n, v in ((sshconn, "_connect_one", one), (sshconn, "_INNER_BAD", {}), (devdisco, "_my_lan_ips", lambda: list(self.ips))):
            p = mock.patch.object(o, n, v)
            p.start()
            self.addCleanup(p.stop)
        self.p = {"host": "192.168.1.5", "port": 22, "addrs": [{"host": "192.168.1.5", "port": 22}, {"host": "pub.example", "port": 22}]}

    def go(self):
        self.tried.clear()
        sshconn.connect(self.p)
        return list(self.tried)

    def test_skips_until_network_changes(self):
        self.assertEqual(self.go(), ["192.168.1.5", "pub.example"])
        self.assertEqual(self.go(), ["pub.example"])
        self.ips = ["192.168.1.9"]                           # 换到家里的网
        self.up.add("192.168.1.5")
        self.assertEqual(self.go(), ["192.168.1.5"])

    def test_public_down_still_tries_inner(self):
        self.go()
        self.up = {"192.168.1.5"}
        self.assertEqual(self.go(), ["pub.example", "192.168.1.5"])


class MonitorTest(unittest.TestCase):
    def test_one_round(self):
        """上报循环真的转一圈：设备要写进主机列表（少一行 import 就整段白跑，2.1.15 到 2.1.22 都是这样）。"""
        m, synced, errs = devdisco.Monitor(), threading.Event(), []
        m.device_id = lambda: "1"
        rep = [{"ok": True, "user": "u", "peers": [{"device_id": "2", "name": "B", "lan_ips": ["10.0.0.2"], "lan_port": 5}]}]

        def report(*a):
            if not rep:
                raise SystemExit
            return rep.pop()
        m._report = report
        with mock.patch.object(devdisco.time, "sleep", lambda s: None), mock.patch.object(devdisco.account, "token", lambda: "t"), \
                mock.patch.object(devdisco, "hostshare_req", lambda *a, **k: {}), mock.patch.object(devdisco, "_my_lan_ips", lambda: []), \
                mock.patch.object(devdisco, "_sync_hosts", lambda peers, merged, tok: synced.set() or True), mock.patch.object(devdisco, "use_account", lambda uid: False), \
                mock.patch.object(devdisco.log, "exception", lambda *a: errs.append(a)), mock.patch("majing.core.hostsync.hidden_devices", lambda: set()):
            with self.assertRaises(SystemExit):
                m._loop()
        self.assertEqual(errs, [])
        self.assertTrue(synced.is_set())


if __name__ == "__main__":
    unittest.main()
