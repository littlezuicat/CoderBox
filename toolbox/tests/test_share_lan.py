# -*- coding: utf-8 -*-
"""共享设备的局域网直连发现：模拟公网中转域名 DNS 彻底损坏、无外网时，同一路由器/局域网下仍能通过设备 ID 发现并直连。"""
import io
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="mjlan_")
os.environ["APPDATA"] = TMP
os.environ["CLAUDE_SSH_DIR"] = os.path.join(TMP, "ssh")
os.makedirs(os.environ["CLAUDE_SSH_DIR"])

import sftpstub  # noqa: E402,F401
import paramiko  # noqa: E402
from majing.core import rdesk, sharelan, sharetunnel, sshconf, sshconn, sshserver, sshshare  # noqa: E402


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def new_key():
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import ed25519
    pem = ed25519.Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()).decode()
    return paramiko.Ed25519Key.from_private_key(io.StringIO(pem))


def until(fn, secs=8):
    end = time.time() + secs
    while time.time() < end:
        r = fn()
        if r:
            return r
        time.sleep(0.03)
    raise AssertionError("等不到")


def free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class LanDirectTest(unittest.TestCase):
    def setUp(self):
        for f in os.listdir(os.environ["CLAUDE_SSH_DIR"]):
            os.remove(os.path.join(os.environ["CLAUDE_SSH_DIR"], f))
        for f in ("known_hosts", "share_members.json", "share_tunnel_known_hosts", "host_pool.json", "share_lan_cache.json"):
            p = os.path.join(sshconf._data_dir(), f)
            if os.path.exists(p):
                os.remove(p)
        sharelan.clear_cache()
        self.udp_port = free_udp_port()
        # 故意把公网中转指向不可解析的坏域名，模拟被控/主控 DNS 损坏且无外网
        for p in (
            mock.patch.dict(sharetunnel.CFG, {"host": "broken-dns.invalid", "port": 41764}),
            mock.patch.object(sharelan, "ENABLED", True),
            mock.patch.object(sharelan, "DISCOVER_PORT", self.udp_port),
            mock.patch.object(sharelan, "_extra_targets", lambda: ["127.0.0.1"]),
            mock.patch.object(rdesk, "stop_host", mock.Mock()),
            mock.patch.object(rdesk, "host_status", lambda: {}),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.asked = []
        self.srv = sshserver.ShareServer(on_ask=self.asked.append)
        self.assertTrue(self.srv.start()["ok"])
        self.addCleanup(self.srv.stop)
        self.id = self.srv.device_id()
        self.assertGreater(self.srv.lan.port, 0)
        self.addCleanup(sshshare.cancel_share_connect)

    def join(self, **k):
        return sshshare.connect_share(self.id, "lanlab", **k)

    def ping(self):
        c, via = sshconn.connect(sshconn._params("lanlab"), timeout=8)
        try:
            self.assertTrue(getattr(c, "tb_lan", False))
            self.assertTrue(c.tb_internal)
            self.assertIsNone(c.tb_outer)
            return via, sshconn._run(c, "echo hi")[1].strip()
        finally:
            c.close()

    def test_password_without_dns_or_relay(self):
        """DNS 彻底损坏、公网入口未连通时：仍可通过局域网直连发现 + 一次性密码连入并执行命令。"""
        self.assertIsNone(self.srv.tunnel.public)
        pw = self.srv.open_share()["temp_pw"]
        r = self.join(password=pw)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["share_mode"], "temp")
        self.assertEqual(self.ping(), ("key", "hi"))
        # 关掉共享后临时连接被拒
        self.srv.close_share()
        with self.assertRaises(sshconn.AuthError):
            self.ping()

    def test_popup_approve_and_cancel_over_lan(self):
        """局域网直连同样支持弹窗审批，且主控取消时被控端立即感知 TCP 关闭并撤掉弹窗。"""
        self.srv.open_share()
        out = []
        th = threading.Thread(target=lambda: out.append(self.join()))
        th.start()
        ask = until(lambda: self.asked and self.asked[0])
        self.srv.respond(ask["id"], True)
        th.join(10)
        self.assertTrue(out and out[0]["ok"], out)
        self.assertEqual(self.ping(), ("key", "hi"))

        # 撤销后重新申请并在弹窗阶段取消：被控端 pending 应立即清空
        self.srv.revoke(next(iter(self.srv._approved)))
        self.asked.clear()
        out2 = []
        th2 = threading.Thread(target=lambda: out2.append(self.join()))
        th2.start()
        until(lambda: self.asked and self.asked[0])
        sshshare.cancel_share_connect(self.id)
        th2.join(8)
        self.assertTrue(out2 and out2[0].get("cancelled"), out2)
        until(lambda: not self.srv.info()["pending"], secs=4)

    def test_member_survives_restart_with_new_ephemeral_port(self):
        """长期成员在被控重启、局域网随机 TCP 端口变化后，缓存失效自动重新发现并连上。"""
        pw = self.srv.open_share()["temp_pw"]
        self.assertTrue(self.join(password=pw)["ok"])
        self.assertTrue(self.srv.add_member(next(iter(self.srv._approved)))["ok"])
        self.srv.close_share()
        old_port = self.srv.lan.port
        self.srv.stop()
        self.assertTrue(self.srv.start()["ok"])
        new_port = self.srv.lan.port
        self.assertGreater(new_port, 0)
        # 即使缓存还记着旧端口，也能自动重探到新端口连上
        sharelan.remember(self.id, "127.0.0.1", old_port if old_port != new_port else 9)
        self.assertEqual(self.ping(), ("key", "hi"))

    def test_keeps_answering_after_asker_left(self):
        """问的人没等回话就关了（每次找到就关，补发的那次总会撞上）：以后还得应答。"""
        port = free_udp_port()
        with mock.patch.object(sharelan, "DISCOVER_PORT", port):
            srv = sharelan.LanShareServer()
            self.assertTrue(srv.start("123456789", lambda c, ip: c.close()))
            self.addCleanup(srv.stop)
            pkt = sharelan.MAGIC_REQ + json.dumps({"c": "123456789", "n": "x"}).encode()
            for _ in range(5):
                u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                u.sendto(pkt, ("127.0.0.1", port))
                u.close()
            time.sleep(0.5)
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.addCleanup(u.close)
            u.settimeout(2)
            u.sendto(pkt, ("127.0.0.1", port))
            self.assertTrue(u.recv(256).startswith(sharelan.MAGIC_RSP))

    def test_late_answer_does_not_hit_closed_port(self):
        """对方回话慢（旧版本 DNS 坏了会卡几秒）：先走的人要晚点关端口，不然旧版本的应答线程会停。"""
        port, seen = free_udp_port(), []
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(srv.close)
        srv.bind(("127.0.0.1", port))
        srv.settimeout(2)
        with mock.patch.object(sharelan, "DISCOVER_PORT", port), mock.patch.object(sharelan, "LINGER", 2.0):
            self.assertEqual(sharelan.discover("123456789", timeout=0.2, extra_targets=["127.0.0.1"]), [])
            while True:
                try:
                    _, addr = srv.recvfrom(512)
                except socket.timeout:                       # 收完了；端口要是已经关了，这里会是 10054
                    break
                seen.append(addr)
                srv.sendto(b"late", addr)
        self.assertTrue(seen)

    def test_own_ips_without_name_lookup(self):
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("查了 DNS")):
            self.assertTrue(sshserver.local_ips())

    def test_wrong_id_gets_no_reply_and_spoofed_hostkey_is_rejected(self):
        """查别的设备 ID 不会收到回复；局域网内冒充设备 ID 但主机密钥不对会被拒绝。"""
        self.assertEqual(sharelan.discover("999999999", timeout=0.25), [])

        # 起一个假 TCP 监听，用另一把主机密钥冒充目标设备 ID
        fake_key = new_key()
        fake_srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(fake_srv.close)
        fake_port = fake_srv.getsockname()[1]

        def fake_accept():
            try:
                cl, _ = fake_srv.accept()
                t = paramiko.Transport(cl)
                t.add_server_key(fake_key)
                t.start_server(server=paramiko.ServerInterface())
                time.sleep(1)
                t.close()
            except Exception:
                pass
        threading.Thread(target=fake_accept, daemon=True).start()

        # 把缓存指向假服务：客户端校对主机公钥推导出的设备 ID 不匹配，必须立刻拒绝
        sharelan.remember(self.id, "127.0.0.1", fake_port)
        r = self.join(password="123456")
        self.assertFalse(r["ok"])
        self.assertIn("对不上", r["error"])


if __name__ == "__main__":
    unittest.main()
