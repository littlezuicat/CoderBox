# -*- coding: utf-8 -*-
"""内网远控的加密：在两头之间放一个录音的转发器，录到的字节里不能有口令和画面；冒充的、口令不对的、没加密的都接不上。"""
import base64
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import rdesk, rdesk_base, rdesk_bridge, rdesk_client, rdesk_guard, rdesk_net, rdesk_viewer, revpeer, sshdesk, sshdesk_way

SCREEN = b"SECRET-SCREEN-PIXELS-" * 400
KEYS = b"SECRET-KEYSTROKES-" * 20


class Tap:
    """转发器：把经过的每个字节都记下来，相当于在内网里抓包。"""

    def __init__(self, to):
        self.to, self.seen = to, bytearray()
        self.ls = socket.create_server(("127.0.0.1", 0))
        self.port = self.ls.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                a, _ = self.ls.accept()
                b = socket.create_connection(("127.0.0.1", self.to))
            except OSError:
                return
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pipe, args=(x, y), daemon=True).start()

    def _pipe(self, x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                self.seen += d
                y.sendall(d)
        except OSError:
            pass
        for s in (x, y):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _desk():
    """假的桌面端口：先说画面，再把收到的按键原样说回来。"""
    ls = socket.create_server(("127.0.0.1", 0))

    def one(s):
        try:
            s.sendall(SCREEN)
            while True:
                d = s.recv(65536)
                if not d:
                    return
                s.sendall(d)
        except OSError:
            pass

    def run():
        while True:
            try:
                s, _ = ls.accept()
            except OSError:
                return
            threading.Thread(target=one, args=(s,), daemon=True).start()
    threading.Thread(target=run, daemon=True).start()
    return ls


class CryptTest(unittest.TestCase):
    def setUp(self):
        self.b = rdesk.RevBridge()
        self.desk = _desk()
        self.dp = self.desk.getsockname()[1]
        self.addCleanup(self.b.close)
        self.addCleanup(self.desk.close)

    def _viewer(self):
        host, _, port = self.b.target.partition(":")
        c = socket.create_connection((host, int(port or rdesk.DIRECT_PORT)), 5)
        self.addCleanup(c.close)
        c.settimeout(8)
        return c

    def _talk(self):
        c = self._viewer()
        self._read(c, SCREEN)
        c.sendall(KEYS)
        self._read(c, KEYS)
        return c

    def _read(self, c, want):
        got = b""
        while len(got) < len(want):
            d = c.recv(65536)
            self.assertTrue(d, "半路断了")
            got += d
        self.assertEqual(got, want)

    def _clean(self, seen):
        self.assertGreater(len(seen), len(SCREEN))
        for secret in (b"SECRET", self.b.token[:32].encode(), b"KEYSTROKES"):
            self.assertNotIn(secret, bytes(seen))

    def _tap(self, to):
        t = Tap(to)
        self.addCleanup(t.ls.close)
        return t

    def _back(self, start, wait=8):
        """对方连回来：经过录音的转发器，两条都要通（第二条是补的备用）。"""
        t = self._tap(self.b.lan_port)
        start(t.port)
        self.assertTrue(self.b.wait_ready(wait), "没连回来")
        self._talk()
        self._talk()
        self._clean(t.seen)

    def _proc(self, argv, **kw):
        p = subprocess.Popen(argv, **kw)
        self.addCleanup(p.wait, 5)
        self.addCleanup(p.kill)
        return p

    def test_toolbox_peer(self):
        with mock.patch.object(rdesk_bridge, "lan_dialable", side_effect=lambda ips, port: ips):
            self._back(lambda port: self.assertTrue(rdesk.start_rev_connector(["127.0.0.1"], port, self.b.token, self.dp)))

    def test_linux_peer(self):
        def start(port):
            with open(revpeer.__file__, encoding="utf-8") as f:
                self._proc([sys.executable, "-c", f.read(), "127.0.0.1", str(port), str(self.dp), "12", "0", "mjrd-t"], env={**os.environ, "MJ_SEC": self.b.token})
        self._back(start)

    @unittest.skipUnless(sys.platform == "win32", "只有 Windows")
    def test_powershell_peer(self):
        ps = (sshdesk._WIN_REV_CS_PS.replace("__IPS__", "'127.0.0.1'").replace("__IDLE__", "12000").replace("__TOK__", self.b.token).replace("__DPORT__", str(self.dp)))

        def start(port):
            code = ps.replace("__PORT__", str(port))
            p = self._proc(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            "$b=[Console]::In.ReadToEnd(); iex ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b)))"],
                           stdin=subprocess.PIPE, creationflags=0x08000000)
            p.stdin.write(base64.b64encode(code.encode("utf-8")))
            p.stdin.close()
        self._back(start, 25)

    @unittest.skipUnless(sys.platform == "win32" and rdesk.embedded_core_exe(), "没有自带的核心")
    def test_agent_peer(self):
        exe = rdesk.embedded_core_exe()
        self._back(lambda port: self._proc([exe, "--rev-demo", "127.0.0.1", str(port), str(self.dp)], env={**os.environ, "MJ_SEC": self.b.token}, creationflags=0x08000000))

    def test_agent_version_matches(self):
        """两边写的版本号要一样，不然主控会没完没了地给对方“更新”组件。"""
        exe = rdesk.embedded_core_exe()
        if not (sys.platform == "win32" and exe):
            self.skipTest("没有自带的核心")
        out = subprocess.run([exe, "--agent-version"], capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout.strip()
        self.assertEqual(out, rdesk.AGENT_VERSION)

    def test_dial_in(self):
        """对方连不回来：我们（或借道的主机）拨它的加密入口。"""
        with mock.patch.object(rdesk_base, "DIRECT_PORT", self.dp):
            port = rdesk.open_enc_port(self.b.token)
        self.addCleanup(rdesk.close_enc_port)
        t = self._tap(port)
        with mock.patch.object(sshdesk_way, "list_hosts", return_value=[{"alias": "a"}]), mock.patch.object(sshdesk_way.lanpath, "helpers", return_value=[]), \
                mock.patch.object(rdesk, "lan_dialable", return_value=["127.0.0.1"]):
            self.assertTrue(sshdesk._desk_via("a", self.b, ["127.0.0.1"], t.port))
        self._talk()
        self._clean(t.seen)

    def test_stranger_cannot_dial_in(self):
        """不知道证书的人拨进来，碰不到桌面端口。"""
        with mock.patch.object(rdesk_base, "DIRECT_PORT", self.dp):
            port = rdesk.open_enc_port(self.b.token)
        self.addCleanup(rdesk.close_enc_port)
        other = rdesk.RevBridge()
        self.addCleanup(other.close)
        self.assertIsNone(other.secure(socket.create_connection(("127.0.0.1", port), 3)))
        rdesk.close_enc_port()                               # 关掉共享，入口一起关
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), 1).close()

    def test_man_in_the_middle_gets_no_token(self):
        fake = rdesk.RevBridge()                             # 冒充主控：证书是它自己的
        self.addCleanup(fake.close)
        got = []
        with mock.patch.object(rdesk_bridge, "_recv_exact", side_effect=lambda s, n: got.append(s.recv(n)) or b""):
            self.assertIsNone(revpeer.dial("127.0.0.1", fake.lan_port, self.b.token, 3))
            time.sleep(0.3)
        self.assertFalse(any(got), "口令交给了冒充的主控")

    def test_bad_token_and_plain_are_refused(self):
        wrong = "0" * 32 + self.b.token[32:]
        s = revpeer.dial("127.0.0.1", self.b.lan_port, wrong, 3)
        self.assertEqual(s.recv(1), b"")
        s.close()
        p = socket.create_connection(("127.0.0.1", self.b.lan_port), 3)      # 旧版那样直接报口令
        self.addCleanup(p.close)
        p.sendall(self.b.token[:32].encode())
        p.settimeout(8)
        try:
            self.assertNotIn(b"\x01", p.recv(64)[:1])
        except OSError:
            pass
        self.assertFalse(self.b.wait_ready(0.2))

    def test_secret_is_not_on_command_line(self):
        cmd = sshdesk._posix_rev(["10.0.0.2"], self.b, 20001)
        self.assertNotIn(self.b.token[:32], cmd)
        with mock.patch.object(sshdesk_way, "_run_stdin") as r:
            sshdesk._run_sec(None, cmd, self.b, 5)
        self.assertNotIn(self.b.token[:32], r.call_args[0][1])
        self.assertIn(self.b.token.encode(), r.call_args[0][2])


class NoPlainTest(unittest.TestCase):
    def test_old_peer_does_not_answer_new_token(self):
        """旧版被控只认 32 位口令：长度变了它就不来连，不会把口令明文发到内网里。"""
        b = rdesk.RevBridge()
        self.addCleanup(b.close)
        self.assertEqual(len(b.token), revpeer.SEC)

    def test_old_viewer_gets_no_plain_path(self):
        """旧版主控只给 32 位口令：不连它，也不告诉它内网地址（它会明文直连 21118）。"""
        ls = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(ls.close)
        port, old = ls.getsockname()[1], "a" * 32
        with mock.patch.object(rdesk_bridge, "lan_dialable", side_effect=lambda ips, p: ips):
            self.assertFalse(rdesk.start_rev_connector(["127.0.0.1"], port, old))
        self.assertEqual(rdesk.open_enc_port(old), 0)
        exe = rdesk.embedded_core_exe()
        if sys.platform == "win32" and exe:
            p = subprocess.Popen([exe, "--rev-demo", "127.0.0.1", str(port), "5"], env={**os.environ, "MJ_SEC": old}, creationflags=0x08000000)
            self.addCleanup(p.wait, 5)
            self.addCleanup(p.kill)
        ls.settimeout(1.5)
        with self.assertRaises(socket.timeout):
            ls.accept()

    def test_never_direct_by_ip(self):
        """没有加密的桥，就按设备 ID 连，不许按 IP 连对方的 21118。"""
        with mock.patch.object(rdesk_guard, "is_being_controlled", return_value=False), mock.patch.object(rdesk_viewer, "enabled", return_value=False), \
                mock.patch.object(rdesk_base, "embedded_core_exe", return_value="core"), mock.patch.object(rdesk_net, "resolve_server_ip", return_value="1.2.3.4"), \
                mock.patch.object(rdesk_net, "network_probe", return_value={"server_bypassed": True, "tun_active": False, "tun_ifs": []}), \
                mock.patch.object(rdesk_client, "close_embedded_client"), mock.patch.object(rdesk_client.subprocess, "Popen", side_effect=RuntimeError) as run:
            with self.assertRaises(RuntimeError):
                rdesk.connect_peer("123456789", "pw", lan_ips=["10.0.0.5"])
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--target") + 1], "123456789")

    def test_near(self):
        self.assertTrue(rdesk.near("10.20.1.2", "10.12.3.4"))
        self.assertTrue(rdesk.near("192.168.1.2", "192.168.1.9"))
        self.assertFalse(rdesk.near("10.1.1.1", "192.168.1.1"))


if __name__ == "__main__":
    unittest.main()
