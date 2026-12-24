# -*- coding: utf-8 -*-
"""公网中转防攻击：别人撞出同一个设备 ID 也顶不掉原来的电脑；占着连接不登录、反复失败的人挤不掉别人。"""
import importlib.util
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("tb_relay_guard", os.path.join(ROOT, "deploy", "share-relay", "relay.py"))
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)
KEY = paramiko.ECDSAKey.generate()
V2 = b"\r\n\r\n\x00\r\nQUIT\n"


def v2(ip, cmd=0x21):
    six = ":" in ip
    a = socket.inet_pton(socket.AF_INET6 if six else socket.AF_INET, ip)
    body = a + a + struct.pack("!HH", 1, 2)
    return V2 + struct.pack("!BBH", cmd, 0x21 if six else 0x11, len(body)) + body


class Conn:
    def __init__(self, ip="", busy=0):
        self.ip, self.busy, self.closed = ip, busy, False

    def close(self):
        self.closed = True


class DialLimitTest(unittest.TestCase):
    def setUp(self):
        relay.DIALS.clear()

    def test_refused_dial_uses_up_nobodys_share(self):
        self.assertEqual([relay._allow({"a": 2, "dev": 9}) for _ in range(5)], [True, True, False, False, False])
        self.assertEqual(len(relay.DIALS["dev"]), 2)
        self.assertTrue(relay._allow({"b": 2, "dev": 9}))
        for ts in relay.DIALS.values():                          # 过一分钟又能拨
            ts[:] = [x - 61 for x in ts]
        self.assertTrue(relay._allow({"a": 2, "dev": 9}))

    def dial(self, ip, uid, dev="123456789"):
        i = relay.Iface(ip)
        i.uid = uid
        t = mock.Mock()
        with mock.patch.dict(relay.DEVICES, {dev: {"t": t, "ver": 2}}):
            return i._dial(dev) is t.open_channel.return_value

    def test_ip_total_across_devices(self):
        ok = sum(self.dial("6.6.6.6", "k%d" % n, "%09d" % (n % 10)) for n in range(relay.DIAL_IP + 50))
        self.assertEqual(ok, relay.DIAL_IP)
        self.assertTrue(self.dial("5.5.5.5", "me", "000000001"))

    def test_unknown_ip_is_not_one_family(self):
        ok = sum(self.dial("", "k%d" % n) for n in range(relay.DIAL_IP + 50))
        self.assertEqual(ok, relay.DIAL_IP + 50)
        self.assertFalse(any(k[0] in ("ip", "ipdev") for k in relay.DIALS))


class GateTest(unittest.TestCase):
    def setUp(self):
        self.g = relay.Gate()
        self.g.TOTAL, self.g.PRE, self.g.IP_TOTAL, self.g.IP_PRE, self.g.BAD = 10, 6, 5, 3, 4

    def test_one_ip_cannot_take_everything(self):
        cs = [Conn("1.1.1.1") for _ in range(4)]
        self.assertEqual([self.g.enter(c) for c in cs], [True, True, True, False])
        self.assertTrue(self.g.enter(Conn("2.2.2.2")))
        for c in cs[:3]:
            self.g.authed(c)
        more = [Conn("1.1.1.1") for _ in range(3)]
        self.assertEqual([self.g.enter(c) for c in more], [True, True, False])      # 登录了的也算在单个 IP 的总数里
        self.g.leave(cs[3], False)                                                  # 没放进来的，走时不能多扣
        self.assertEqual(self.g.ips["1.1.1.1"][0], 5)
        for c in cs[:3] + more[:2]:
            self.g.leave(c, True)
        self.assertNotIn("1.1.1.1", self.g.ips)

    def test_idle_ones_make_room_but_not_those_waiting_for_a_click(self):
        waiting = Conn(busy=1)
        idle = [Conn() for _ in range(5)]
        for c in [waiting] + idle:
            self.assertTrue(self.g.enter(c))
        self.assertTrue(self.g.enter(Conn()))
        self.assertEqual((waiting.closed, [c.closed for c in idle]), (False, [True] + [False] * 4))

    def test_banned_after_many_failures(self):
        def fail(ok=False):
            c = Conn("9.9.9.9")
            r = self.g.enter(c)
            self.g.leave(c, ok)
            return r
        for _ in range(10):
            fail(ok=True)                                        # 登录成功的不算
        self.assertEqual([fail() for _ in range(5)], [True] * 4 + [False])
        self.assertTrue(self.g.enter(Conn("8.8.8.8")))
        self.g.bans["9.9.9.9"] = time.time() - 1
        self.assertTrue(self.g.enter(Conn("9.9.9.9")))

    def test_unknown_ip_is_never_banned(self):
        for _ in range(20):
            c = Conn()
            self.assertTrue(self.g.enter(c))
            self.g.leave(c, False)


class ProxyTest(unittest.TestCase):
    def read(self, data):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        a.sendall(data)
        a.shutdown(socket.SHUT_WR)
        return relay.read_proxy(b), b.recv(100)

    def test_real_ip(self):
        ssh = b"SSH-2.0-x\r\n"
        self.assertEqual(self.read(b"PROXY TCP4 1.2.3.4 5.6.7.8 11 22\r\n" + ssh), ("1.2.3.4", ssh))
        self.assertEqual(self.read(v2("1.2.3.4") + ssh), ("1.2.3.4", ssh))
        self.assertEqual(self.read(v2("::ffff:1.2.3.4") + ssh), ("1.2.3.4", ssh))
        self.assertEqual(self.read(v2("2001:db8:1:2:3::4"))[0], self.read(v2("2001:db8:1:2:ffff::9"))[0])      # 同一家的 IPv6
        self.assertEqual(self.read(v2("1.2.3.4", 0x20))[0], "")

    def test_forged_second_header_is_not_used(self):
        self.assertEqual(self.read(v2("1.2.3.4") + b"PROXY TCP4 6.6.6.6 5.6.7.8 11 22\r\n")[0], "1.2.3.4")

    def test_garbage(self):
        for x in (b"SSH-2.0-OpenSSH_9.9\r\n", b"", b"PROXY " + b"x" * 300, V2 + b"\x21\x31\xff\xff", b"PROXY TCP4 zz 1.1.1.1 1 2\r\n"):
            with self.assertRaises(Exception):
                self.read(x)


class Live(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for p in (mock.patch.object(relay, "DATA", self.tmp), mock.patch.object(relay, "PINS", relay.KeyPins()), mock.patch.object(relay, "GATE", relay.Gate()),
                  mock.patch.object(relay, "device_id_of", lambda k: "123456789"), mock.patch.object(relay, "DEVICES", {}),
                  mock.patch.object(relay, "who", lambda tok: ("u9", tok, tok, ""))):      # 撞出同一个 ID；凭证就当用户名用
            p.start()
            self.addCleanup(p.stop)
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)
        self.port = srv.getsockname()[1]

        def loop():
            while True:
                try:
                    s, a = srv.accept()
                except OSError:
                    return
                threading.Thread(target=relay.serve, args=(s, a, KEY), daemon=True).start()
        threading.Thread(target=loop, daemon=True).start()

    def device(self, key, tok="", ver=2):
        t = paramiko.Transport(("127.0.0.1", self.port))
        self.addCleanup(t.close)
        t.start_client(timeout=10)
        t.auth_publickey("_device", key)
        body = {"v": 2} if ver == 2 else {"s": "secret", "t": tok}
        t.request_port_forward("j:" + json.dumps(body), 0, handler=lambda *a: None)
        return t

    def test_same_id_other_key_is_refused(self):
        mine, thief = paramiko.ECDSAKey.generate(), paramiko.ECDSAKey.generate()
        t = self.device(mine)
        who = relay.DEVICES["123456789"]["t"]
        with self.assertLogs("tb-relay", "WARNING"), self.assertRaises(paramiko.SSHException):
            self.device(thief)
        self.assertTrue(t.is_active())
        self.assertIs(relay.DEVICES["123456789"]["t"], who)
        t.close()
        relay.DEVICES.clear()
        relay.PINS = relay.KeyPins()                             # 中转重启、原来那台不在线，也不行
        relay.PINS.load()
        with self.assertLogs("tb-relay", "WARNING"), self.assertRaises(paramiko.SSHException):
            self.device(thief)
        self.device(mine)
        self.assertIn("123456789", relay.DEVICES)

    def test_name_that_looks_like_an_id_is_not_an_alias(self):
        with mock.patch.object(relay, "REJECT_LEGACY", False):
            for name in ("987654321", "dabcdef01", "DABCDEF01"):
                self.device(KEY, name, ver=1)
                self.assertNotIn(name.lower(), relay.DEVICES)
            self.device(KEY, "xiaoming", ver=1)
            self.assertIn("xiaoming", relay.DEVICES)

    def test_legacy_client_rejected_with_upgrade_banner(self):
        with mock.patch.object(relay, "REJECT_LEGACY", True):
            # 1) 旧版密码访客被拒，且收到提示升级的 banner
            t = paramiko.Transport(("127.0.0.1", self.port))
            self.addCleanup(t.close)
            t.start_client(timeout=10)
            with self.assertRaises(paramiko.AuthenticationException):
                t.auth_password("123456789", "oldpass")
            banner = t.get_banner()
            self.assertIsNotNone(banner)
            self.assertIn("自动更新", banner.decode("utf-8", "ignore"))
            self.assertIn("zuicat.cn/download", banner.decode("utf-8", "ignore"))
            # 2) 旧版 _bindkey 公钥绑定被拒且收到 banner
            t2 = paramiko.Transport(("127.0.0.1", self.port))
            self.addCleanup(t2.close)
            t2.start_client(timeout=10)
            with self.assertRaises(paramiko.AuthenticationException):
                t2.auth_publickey("_bindkey", KEY)
            self.assertIn("自动更新", (t2.get_banner() or b"").decode("utf-8", "ignore"))
            # 3) 旧版 v1 被控端 port-forward 上线被拒
            with self.assertRaises(paramiko.SSHException):
                self.device(KEY, "legacy", ver=1)
            # 4) 新版 v2 被控端照常上线
            self.device(KEY, ver=2)
            self.assertIn("123456789", relay.DEVICES)

    def test_idle_connection_is_closed(self):
        with mock.patch.object(relay, "IDLE_NEW", 0.5):
            t = paramiko.Transport(("127.0.0.1", self.port))
            self.addCleanup(t.close)
            t.start_client(timeout=10)
            end = time.time() + 5
            while t.is_active() and time.time() < end:
                time.sleep(0.05)
            self.assertFalse(t.is_active())
        time.sleep(0.3)
        self.assertEqual((len(relay.GATE.conns), len(relay.GATE.pre)), (0, 0))


class PinFile(unittest.TestCase):
    def test_first_line_wins_and_unreadable_file_stops_it(self):
        with mock.patch.object(relay, "DATA", tempfile.mkdtemp()):
            p = relay.KeyPins()
            p.load()
            self.assertTrue(p.ok("1", "a" * 64))
            with open(p.path(), "a") as f:
                f.write("1 %s\nbroken" % ("b" * 64))
            p.load()
            self.assertEqual((p.ok("1", "a" * 64), p.ok("1", "b" * 64)), (True, False))
            self.assertTrue(p.ok("3", "d" * 64))
            p.load()
            self.assertTrue(p.ok("3", "d" * 64))
            self.assertFalse(p.ok("3", "e" * 64))
            p.MAX = 1
            self.assertEqual((p.ok("2", "c" * 64), p.ok("1", "a" * 64)), (False, True))      # 满了：新的不收，老的照常
            os.remove(p.path())
            os.mkdir(p.path())
            with self.assertRaises(OSError):
                p.load()


if __name__ == "__main__":
    unittest.main()
