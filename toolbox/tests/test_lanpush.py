# -*- coding: utf-8 -*-
"""局域网一键分享主机：同路由器网段校验（拒绝校园网 /17 和跨路由）、免绑定发现、加密直发自动保存、禁止开 shell。"""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import paramiko
import sftpstub  # noqa: F401
from majing.core import hostcheck, lanbind, myname, sharelan, sharetunnel, sshconf, sshserver, wallmon


class SameRouterTest(unittest.TestCase):
    def test_strict_same_router_subnet(self):
        home = [("192.168.1.10", 24)]
        campus = [("10.20.1.5", 17)]                          # 校园网 /17 大网段：必须拒绝
        self.assertTrue(lanbind.same_router("192.168.1.10", "192.168.1.25", subnets=home))
        self.assertFalse(lanbind.same_router("192.168.1.10", "192.168.2.25", subnets=home))      # 不同路由器子网
        self.assertFalse(lanbind.same_router("10.20.1.5", "10.20.1.6", subnets=campus))          # /17 校园网拒绝
        self.assertFalse(lanbind.same_router("198.18.0.1", "198.18.0.2", subnets=[("198.18.0.1", 24)]))   # Clash 虚拟网卡拒绝
        self.assertFalse(lanbind.same_router("172.17.0.1", "172.17.0.2", subnets=[("172.17.0.1", 24)]))   # Docker 拒绝
        self.assertFalse(lanbind.same_router("100.64.0.1", "100.64.0.2", subnets=[("100.64.0.1", 24)]))   # CGNAT 拒绝
        self.assertFalse(lanbind.same_router("8.8.8.8", "8.8.8.9", subnets=[("8.8.8.8", 24)]))            # 公网拒绝


class LanPushE2ETest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mjlanpush_")
        self.sender_ssh = os.path.join(self.d, "a_ssh")
        self.sender_data = os.path.join(self.d, "a_data")
        self.recv_ssh = os.path.join(self.d, "b_ssh")
        self.recv_data = os.path.join(self.d, "b_data")
        for p in (self.sender_ssh, self.sender_data, self.recv_ssh, self.recv_data):
            os.makedirs(p)
        # 挑一个空闲 UDP 端口当发现口，不干扰本机正在跑的工具箱
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(("127.0.0.1", 0))
        self.udp_port = probe.getsockname()[1]
        probe.close()

    def test_discover_push_auto_save_update_and_no_shell(self):
        key_a = paramiko.ECDSAKey.generate()
        key_b = paramiko.ECDSAKey.generate()
        id_a = sharetunnel.device_id(key_a)
        id_b = sharetunnel.device_id(key_b)
        received_events = []

        # 当前上下文先指到接收方 B，把 ShareServer 启在回环上
        cur_dirs = {"ssh": self.recv_ssh, "data": self.recv_data}
        patches = [
            mock.patch.object(sshconf, "ssh_dir", lambda: cur_dirs["ssh"]),
            mock.patch.object(sshconf, "_data_dir", lambda: cur_dirs["data"]),
            mock.patch.object(sharelan, "DISCOVER_PORT", self.udp_port),
            mock.patch.object(lanbind, "ALLOW_LOOPBACK", True),
            mock.patch.object(lanbind, "_extra_discover_targets", lambda: ["127.0.0.1"]),
            mock.patch.object(myname, "get", lambda: "实验室大屏"),
            mock.patch.object(hostcheck, "forget"),
            mock.patch.object(wallmon.wall, "forget"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        srv_b = sshserver.ShareServer(on_lan_hosts=lambda peer, s, u: received_events.append((peer, s, u)))
        srv_b._hostkey = key_b
        srv_b.device_code = id_b
        srv_b.on = True
        self.assertTrue(srv_b.lan.start(id_b, srv_b.serve_socket))
        self.addCleanup(srv_b.lan.stop)

        # 1. 发送方 A 发现同一路由器下的 B
        peers = lanbind.discover_peers(my_id=id_a, timeout=0.5)
        self.assertEqual(len(peers), 1)
        self.assertEqual((peers[0]["id"], peers[0]["name"]), (id_b, "实验室大屏"))

        # 2. 在发送方 A 里准备一台带密码和备注的主机，然后一键推送给 B
        cur_dirs.update(ssh=self.sender_ssh, data=self.sender_data)
        sshconf.save_host({
            "alias": "gpu-box",
            "host": "192.0.2.50",
            "port": 30013,
            "user": "root",
            "password": "pw-first",
            "remark": "4090机",
        })

        # 推送时发送方读 A 目录、接收方线程写 B 目录：用 export 完切换到 B 模拟两台独立机器
        orig_export = lanbind.hosttransfer._export

        def export_from_a(aliases):
            old_ssh, old_data = cur_dirs["ssh"], cur_dirs["data"]
            cur_dirs.update(ssh=self.sender_ssh, data=self.sender_data)
            try:
                return orig_export(aliases)
            finally:
                cur_dirs.update(ssh=old_ssh, data=old_data)

        cur_dirs.update(ssh=self.recv_ssh, data=self.recv_data)
        with mock.patch.object(lanbind.hosttransfer, "_export", side_effect=export_from_a):
            res = lanbind.push_hosts(id_b, ["gpu-box"], key_a, my_id=id_a, peer_hint=peers[0])
            self.assertTrue(res["ok"])
            self.assertEqual(res["saved"], ["gpu-box"])
            self.assertEqual(res["updated"], [])

            # B 自动收到并保存了主机与密码（无需确认）
            b_hosts = {h["alias"]: h for h in sshconf.list_hosts()}
            self.assertIn("gpu-box", b_hosts)
            self.assertEqual((b_hosts["gpu-box"]["host"], b_hosts["gpu-box"]["port"], b_hosts["gpu-box"]["remark"]), ("192.0.2.50", 30013, "4090机"))
            self.assertEqual(sshconf.get_password("gpu-box"), "pw-first")
            self.assertEqual(len(received_events), 1)

            # 3. 再次推送同一台主机（改了密码）：B 原地更新，不重复建 gpu-box-2
            cur_dirs.update(ssh=self.sender_ssh, data=self.sender_data)
            sshconf.save_host({"alias": "gpu-box", "host": "192.0.2.50", "port": 30013, "user": "root", "password": "pw-second"}, old_alias="gpu-box")
            cur_dirs.update(ssh=self.recv_ssh, data=self.recv_data)
            res2 = lanbind.push_hosts(id_b, ["gpu-box"], key_a, my_id=id_a, peer_hint=peers[0])
            self.assertEqual((res2["saved"], res2["updated"]), ([], ["gpu-box"]))
            self.assertEqual(len(sshconf.list_hosts()), 1)
            self.assertEqual(sshconf.get_password("gpu-box"), "pw-second")

            # 同一个备注、端口不同是另一台机器：先问，什么都不写；确认后两边都用“原名-端口”，旧的不动
            cur_dirs.update(ssh=self.sender_ssh, data=self.sender_data)
            sshconf.save_host({"alias": "gpu-box2", "host": "192.0.2.50", "port": 30014, "user": "root", "password": "pw-other", "remark": "4090机"})
            cur_dirs.update(ssh=self.recv_ssh, data=self.recv_data)
            ask = lanbind.push_hosts(id_b, ["gpu-box2"], key_a, my_id=id_a, peer_hint=peers[0])
            self.assertFalse(ask["ok"])
            self.assertEqual(ask["clash"], [{"alias": "gpu-box2", "name": "4090机", "to": "4090机-30014"}])
            self.assertEqual(len(sshconf.list_hosts()), 1)
            with mock.patch.object(lanbind.sshconf, "set_remark", wraps=None) as renamed:
                sent = lanbind.push_hosts(id_b, ["gpu-box2"], key_a, my_id=id_a, peer_hint=peers[0], rename={"gpu-box2": "4090机-30014"})
            self.assertEqual(sent["saved"], ["gpu-box2"])
            renamed.assert_any_call("gpu-box2", "4090机-30014")          # 发送方本机也跟着改
            b_hosts = {h["alias"]: h for h in sshconf.list_hosts()}
            self.assertEqual((b_hosts["gpu-box"]["remark"], b_hosts["gpu-box"]["port"]), ("4090机", 30013))
            self.assertEqual(b_hosts["gpu-box2"]["port"], 30014)
            self.assertEqual(sshconf.get_password("gpu-box"), "pw-second")

        # 4. 安全边界：用 USER_PUSH 登录后禁止打开任何 session/shell 通道
        with socket.create_connection(("127.0.0.1", srv_b.lan.port), timeout=4) as sock, paramiko.Transport(sock) as tr:
            tr.start_client(timeout=4)
            tr.auth_publickey(lanbind.USER_PUSH, key_a)
            with self.assertRaises(paramiko.ChannelException):
                tr.open_session(timeout=3)

    def _recv(self):
        """这台电脑当接收方：临时的 ssh 配置和数据目录。"""
        for p in (mock.patch.object(sshconf, "ssh_dir", lambda: self.recv_ssh), mock.patch.object(sshconf, "_data_dir", lambda: self.recv_data),
                  mock.patch.object(hostcheck, "forget"), mock.patch.object(wallmon.wall, "forget"), mock.patch.object(lanbind, "_RECV_AT", [])):
            p.start()
            self.addCleanup(p.stop)
        self.got = []

    def _push(self, *rows):
        raw = json.dumps([{"alias": a, "user": "root", "addrs": [{"host": h, "port": 22}], "password": pw, "remark": rm} for a, h, pw, rm in rows]).encode()
        return lanbind.receive_push("123456789", "同事", raw, on_received=lambda peer, s, u: self.got.append(peer))

    def test_undo_puts_everything_back(self):
        self._recv()
        sshconf.save_host({"alias": "mine", "host": "192.0.2.1", "user": "root", "password": "works"})
        sshconf.save_host({"alias": "nopw", "host": "192.0.2.2", "user": "root"})
        r = self._push(("x", "192.0.2.1", "stale", "别人的备注"), ("y", "192.0.2.2", "p2", ""), ("z", "192.0.2.3", "p3", ""))
        self.assertEqual((r["saved"], r["updated"], r["same"], r["failed"]), (["z"], ["mine", "nopw"], [], 0))
        self.assertEqual(sshconf.get_password("mine"), "stale")
        u = lanbind.undo_push(self.got[0]["undo"])
        self.assertEqual((sorted(u["undone"]), u["kept"]), (["mine", "nopw", "z"], []))
        hosts = {h["alias"]: h for h in sshconf.list_hosts()}
        self.assertEqual(sorted(hosts), ["mine", "nopw"])
        self.assertEqual((sshconf.get_password("mine"), hosts["mine"]["remark"], sshconf.get_password("nopw")), ("works", "", ""))
        with self.assertRaises(lanbind.LanPushError):          # 只能撤一次
            lanbind.undo_push(self.got[0]["undo"])

    def test_undo_leaves_what_the_user_changed(self):
        self._recv()
        sshconf.save_host({"alias": "mine", "host": "192.0.2.1", "user": "root", "password": "old"})
        self._push(("x", "192.0.2.1", "sent", ""), ("z", "192.0.2.3", "p3", ""))
        sshconf.save_host({"alias": "mine", "host": "192.0.2.1", "user": "root", "password": "typed"}, old_alias="mine")
        sshconf.save_host({"alias": "z", "host": "192.0.2.9", "user": "root"}, old_alias="z")
        self.assertEqual(sorted(lanbind.undo_push(self.got[0]["undo"])["kept"]), ["mine", "z"])
        self.assertEqual(sshconf.get_password("mine"), "typed")
        self.assertEqual(len(sshconf.list_hosts()), 2)

    def test_same_again_changes_nothing(self):
        self._recv()
        self._push(("z", "192.0.2.3", "p3", "备注"))
        r = self._push(("z", "192.0.2.3", "p3", "备注"))
        self.assertEqual((r["ok"], r["saved"], r["updated"], r["same"]), (True, [], [], ["z"]))
        self.assertEqual(len(self.got), 1, "没有变化就不用提示")

    def test_one_bad_host_does_not_stop_the_rest(self):
        self._recv()
        real = sshconf.save_host

        def save(h, old_alias=None):
            if h["alias"] == "bad":
                raise OSError("占用")
            return real(h, old_alias)
        with mock.patch.object(sshconf, "save_host", save):
            r = self._push(("a", "192.0.2.1", "", ""), ("bad", "192.0.2.2", "", ""), ("c", "192.0.2.3", "", ""))
            self.assertEqual((r["ok"], r["saved"], r["failed"]), (True, ["a", "c"], 1))
            self.assertFalse(self._push(("bad", "192.0.2.2", "", ""))["ok"])
        self.assertEqual(len(self.got), 1)

    def test_flood_is_stopped(self):
        self._recv()
        for i in range(lanbind._RECV_MAX):
            self.assertTrue(self._push(("h%d" % i, "192.0.2.3", "", ""))["ok"])
        self.assertFalse(self._push(("more", "192.0.2.4", "", ""))["ok"])
        self.assertEqual(len(sshconf.list_hosts()), 1)

    def test_stale_target_is_looked_up_again(self):
        """列表是几分钟前的：对方重启换了端口、口令也过期了，自动重新找到再发。"""
        lanbind.clear_seen()
        self.addCleanup(lanbind.clear_seen)
        old = {"id": "123456789", "name": "对方", "ip": "127.0.0.1", "port": 1, "token": "old"}
        tried = []

        def direct(t, *_a):
            tried.append(t["port"])
            if t["port"] == 1:
                raise ConnectionRefusedError()
            return {"ok": True, "saved": ["a"], "updated": []}      # 旧版对方不带 same / failed
        with mock.patch.object(lanbind, "ALLOW_LOOPBACK", True), mock.patch.object(lanbind.hosttransfer, "_export", return_value=b"[]"), \
                mock.patch.object(lanbind, "_push_direct", direct), mock.patch.object(lanbind, "_push_via_tunnel", side_effect=paramiko.AuthenticationException()), \
                mock.patch.object(lanbind, "discover_peers", return_value=[{**old, "port": 2}]) as look:
            r = lanbind.push_hosts("123456789", ["a"], None, peer_hint=old)
            self.assertEqual((tried, r["saved"], r["same"], r["failed"]), ([1, 2], ["a"], [], 0))
            look.return_value = []
            with self.assertRaisesRegex(lanbind.LanPushError, "不在线"):
                lanbind.push_hosts("123456789", ["a"], None, peer_hint=old)

    def test_silent_peer_times_out(self):
        class Tr:
            def __init__(self):
                self.shut = threading.Event()

            def __getattr__(self, k):
                return lambda *a, **kw: None

            def close(self):
                self.shut.set()

            def global_request(self, *a, **kw):
                self.shut.wait(10)
        with mock.patch.object(lanbind, "SEND_TIMEOUT", 0.2), mock.patch.object(sharetunnel, "device_id", return_value="123456789"):
            t0 = time.monotonic()
            with self.assertRaisesRegex(lanbind.LanPushError, "中断"):
                lanbind._send_over_transport(Tr(), "123456789", "u", None, b"[]")
            self.assertLess(time.monotonic() - t0, 5)

    def test_beacon_token_and_tunnel_fallback(self):
        key_a = paramiko.ECDSAKey.generate()
        key_b = paramiko.ECDSAKey.generate()
        id_a = sharetunnel.device_id(key_a)
        id_b = sharetunnel.device_id(key_b)
        cur_dirs = {"ssh": self.recv_ssh, "data": self.recv_data}
        patches = [
            mock.patch.object(sshconf, "ssh_dir", lambda: cur_dirs["ssh"]),
            mock.patch.object(sshconf, "_data_dir", lambda: cur_dirs["data"]),
            mock.patch.object(sharelan, "DISCOVER_PORT", self.udp_port),
            mock.patch.object(lanbind, "ALLOW_LOOPBACK", True),
            mock.patch.object(lanbind, "_extra_discover_targets", lambda: ["127.0.0.1"]),
            mock.patch.object(myname, "get", lambda: "worker大屏"),
            mock.patch.object(hostcheck, "forget"),
            mock.patch.object(wallmon.wall, "forget"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        lanbind.clear_seen()
        self.addCleanup(lanbind.clear_seen)

        # 口令校验：当前和上一时间片通过，错误口令拒绝
        tok = lanbind.beacon_token()
        self.assertTrue(lanbind.verify_beacon_token(tok))
        self.assertFalse(lanbind.verify_beacon_token("0" * 24))

        # 模拟防火墙拦截直连 TCP：通过 serve_channel（is_lan=False）走加密通道回退
        srv_b = sshserver.ShareServer()
        srv_b._hostkey = key_b
        srv_b.device_code = id_b
        srv_b.on = True

        # 1) 错误口令走中转通道必须被拒绝
        c1, s1 = socket.socketpair()
        srv_b.serve_channel(s1)
        try:
            with paramiko.Transport(c1) as tr:
                tr.start_client(timeout=4)
                with self.assertRaises(paramiko.AuthenticationException):
                    tr.auth_publickey(lanbind.USER_PUSH_TOKEN + ("f" * 24), key_a)
        finally:
            c1.close()

        # 2) 携带从 TTL=1 同路由器广播拿到的正确口令：经中转通道自动保存成功
        cur_dirs.update(ssh=self.sender_ssh, data=self.sender_data)
        sshconf.save_host({"alias": "fw-node", "host": "192.0.2.88", "port": 2222, "user": "root", "password": "p99"})
        payload = lanbind.hosttransfer._export(["fw-node"])
        cur_dirs.update(ssh=self.recv_ssh, data=self.recv_data)

        c2, s2 = socket.socketpair()
        srv_b.serve_channel(s2)
        try:
            with paramiko.Transport(c2) as tr:
                res = lanbind._send_over_transport(tr, id_b, lanbind.USER_PUSH_TOKEN + tok, key_a, payload)
                self.assertTrue(res["ok"])
                self.assertEqual(res["saved"], ["fw-node"])
                with self.assertRaises(paramiko.ChannelException):
                    tr.open_session(timeout=3)
        finally:
            c2.close()
        self.assertEqual(sshconf.get_password("fw-node"), "p99")


if __name__ == "__main__":
    unittest.main()
