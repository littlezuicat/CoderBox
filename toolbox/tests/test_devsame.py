# -*- coding: utf-8 -*-
"""同一台电脑换了网络（网线换 WiFi）：认得出是手动加的那台，只留一条，地址跟着换；认不准的绝不动。"""
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import paramiko
import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import majing
from majing.core import devdisco, devsame, hostsync, sharetunnel, sshconf, sshconn, sshhosts, sshpool


def _key():
    k = paramiko.ECDSAKey.generate()
    return "%s %s" % (k.get_name(), k.get_base64())


MINE, OTHER, BOX = _key(), _key(), _key()              # 系统 sshd 的公钥、别的机器的、工具箱内置 SSH 的
DEV = sharetunnel.device_id(paramiko.hostkeys.HostKeyEntry.from_line("x " + BOX).key)
OLD, NEW = "192.168.1.101", "10.90.93.31"


class MoveTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.direct, self.jumped = {}, {}                    # 直连 / 经跳板时，哪个地址上能拿到哪把主机公钥
        self.inside, self.who = MINE, "desktop-x\\lenovo"    # 从设备通道进去看到的
        self.synced, self.asked = [], 0
        self.box = {}                                        # (经哪台, 地址) -> 工具箱内置 SSH 端口上拿到的公钥；"" 是直连

        def via(c, host, port):
            if c == "PC":
                self.asked += 1
                return self.inside if (host, port) == ("127.0.0.1", 22) else ""
            return self.box.get((c, host), "") if port == 45519 else self.jumped.get(host, "")

        def probe(host, port, timeout=1):
            return self.box.get(("", host), "") if port == 45519 else self.direct.get(host, "")
        for obj, name, val in (
                (sshconf, "_data_dir", lambda: d), (sshconf, "ssh_dir", lambda: d), (devdisco, "_data_dir", lambda: d), (hostsync, "_load_meta", lambda: {}),
                (hostsync, "mark_host_updated", lambda a: self.synced.append("+" + a)), (hostsync, "mark_host_deleted", lambda a: self.synced.append("-" + a)),
                (hostsync, "mark_host_renamed", lambda a, b: self.synced.append("-" + a)),
                (sshconf, "_probe_server_key", probe), (devsame, "_key_via", via),
                (sshpool, "exec_client", lambda a: a if a == "worker" else "PC"), (sshhosts, "_run", lambda c, cmd, timeout=0: (0, self.who + "\r\n", "")),
                (sshhosts, "_trust_openssh_known_host", lambda *a: None), (sshhosts, "ensure_key", lambda *a: None), (devsame, "_NEXT", {}), (devsame, "_ROUTE", {}), (devdisco, "_my_lan_ips", lambda: ["10.90.50.245"]),
                (sshpool, "_POOL", {})):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        sshconf.save_host({"alias": "worker", "host": "1.2.3.4", "port": 22, "user": "root"})
        sshconf.save_host({"alias": "622", "host": OLD, "port": 22, "user": "lenovo", "jump": "worker", "remark": "实验室", "password": "pw"})
        sshconf._remember_host_key(OLD, 22, MINE)

    def sync(self, *ips):
        merged = []
        devdisco._sync_hosts([{"device_id": DEV, "name": "DESKTOP-X", "lan_ips": list(ips), "lan_port": 45519}], merged)
        return merged

    def host(self, alias="622"):
        return next((h for h in sshconf.list_hosts() if h["alias"] == alias), None)

    def names(self):
        return sorted(h["alias"] for h in sshconf.list_hosts())

    def test_new_address_unreachable_uses_device_channel_then_comes_back(self):
        self.assertEqual(self.sync(NEW), [{"from": "DESKTOP-X", "to": "622"}])
        h = self.host()
        self.assertEqual((self.names(), h["auto"], h["jump"], h["remark"]), (["622", "worker"], True, "", "实验室"))
        self.assertIn(NEW, [a["host"] for a in h["addrs"]])
        self.assertEqual((self.synced, devsame.moved_aliases()), ([], {"622"}), "暂时走设备通道不上云")
        self.sync("10.90.93.77")                             # WiFi 又换了地址：还是这一条，跟着更新
        self.assertEqual(self.names(), ["622", "worker"])
        self.assertIn("10.90.93.77", [a["host"] for a in self.host()["addrs"]])
        self.jumped[OLD] = MINE                              # 插回网线
        self.sync(OLD)
        h = self.host()
        self.assertEqual((self.names(), h["auto"], h["host"], h["user"], h["jump"], h["remark"]), (["622", "worker"], False, OLD, "lenovo", "worker", "实验室"))
        self.assertEqual((sshconf.get_password("622"), devsame.moved_aliases(), devdisco._load_state()["hidden"]), ("pw", set(), []))
        self.jumped.clear()                                  # 再拔掉：照样认得
        self.sync(NEW)
        self.assertEqual((self.names(), self.host()["auto"]), (["622", "worker"], True))

    def test_new_address_reachable_replaces_old(self):
        for jumped, want in ((False, ""), (True, "worker")):
            with self.subTest(jumped=jumped):
                (self.jumped if jumped else self.direct)[NEW] = MINE
                sshconf.save_host({"alias": "622", "host": OLD, "port": 22, "user": "lenovo", "jump": "worker"})
                self.sync(NEW)
                h = self.host()
                self.assertEqual((self.names(), [a["host"] for a in h["addrs"]], h["user"], h["jump"]), (["622", "worker"], [NEW], "lenovo", want))
                self.assertIn("+622", self.synced)
                self.assertEqual(devdisco._load_state()["hidden"], [])

    def way(self):
        h = self.host()
        return h["host"], h["port"], h["jump"], {a["host"]: sshconf._at({"jump": h["jump"]}, a)["jump"] for a in h["addrs"]}

    def test_isolated_wifi_goes_through_worker(self):
        self.box["worker", NEW] = BOX                        # 两台都在部分 WiFi，互相不通，worker 够得着
        self.sync(NEW)
        host, port, jump, each = self.way()
        self.assertEqual((host, port, jump), (NEW, 45519, "worker"), "系统的 ssh 也走这条")
        self.assertEqual(each, {NEW: "worker", "code.zuicat.cn": "", DEV + ".rev.majing": ""}, "只有这一个地址借道")
        self.assertEqual(sshconn.ordered_addrs(self.host())[0]["host"], NEW)
        self.sync(NEW)
        self.assertEqual(self.way()[2], "worker")
        self.box.clear()                                     # 换到够不着的地方：回到公网中转
        self.sync("10.99.0.1")
        self.assertEqual((self.way()[0], self.way()[2]), ("code.zuicat.cn", ""))

    def test_direct_beats_helper(self):
        self.box.update({("worker", NEW): BOX, ("", NEW): BOX})
        self.sync(NEW)
        self.assertEqual(self.way()[:3], (NEW, 45519, ""))

    def test_wrong_box_is_not_a_route(self):
        self.box["worker", NEW] = OTHER
        self.sync(NEW)
        self.assertEqual((self.way()[0], self.way()[2]), ("code.zuicat.cn", ""))

    def test_not_the_same_machine(self):
        for inside, who in ((OTHER, "lenovo"), (MINE, "someone")):      # 主机公钥不同；同一台但登录的是另一个用户
            with self.subTest(who=who):
                devsame._NEXT.clear()
                self.inside, self.who = inside, who
                self.assertEqual(self.sync(NEW), [])
                self.assertEqual((self.names(), self.host()["host"]), (["622", "DESKTOP-X", "worker"], OLD))
        n = self.asked
        self.sync(NEW)
        self.assertEqual(self.asked, n, "问过不是的不反复问")

    def test_fake_new_address_is_ignored(self):
        self.direct[NEW] = OTHER                             # 新地址上是别的机器
        self.sync(NEW)
        self.assertTrue(self.host()["auto"])

    def test_old_address_still_works(self):
        self.jumped[OLD] = MINE
        self.assertEqual(self.sync(NEW), [])
        self.assertEqual((self.host()["host"], "DESKTOP-X" in self.names()), (OLD, True))

    def test_open_window_is_not_pulled_away(self):
        with mock.patch.object(devsame, "_T0", 0):
            sshpool._POOL["DESKTOP-X"] = ()
            self.assertEqual(self.sync(NEW), [])
            sshpool._POOL.clear()
            devsame._NEXT.clear()
            self.assertEqual(len(self.sync(NEW)), 1)

    def test_rename_and_delete_while_moved(self):
        self.sync(NEW)
        sshconf.save_host({**self.host(), "alias": "lab", "keep_jump": True}, "622")
        self.jumped[OLD] = MINE
        self.sync(OLD)
        self.assertEqual((self.names(), self.synced), (["lab", "worker"], ["-622", "+lab"]))
        self.jumped.clear()
        self.sync(NEW)
        self.synced.clear()
        hostsync.mark_device_deleted(DEV)
        self.assertEqual(self.synced, ["-@dev:" + DEV, "-lab"])
        sshhosts.delete_host("lab")
        self.sync(NEW)
        self.assertEqual((self.names(), devsame.moved_aliases()), (["worker"], set()))

    def test_cloud_copy_does_not_overwrite(self):
        self.sync(NEW)
        remote = {"hosts": [{"alias": "622", "host": OLD, "port": 22, "user": "lenovo", "updated_at": 9999999999}]}
        with mock.patch.object(hostsync, "_save_meta", lambda m: None):
            hostsync._merge_remote(remote)
        self.assertTrue(self.host()["auto"])


class DialBackTest(unittest.TestCase):
    """借道的主机真的跑那段程序（在本机起子进程代替），两头真的走 TCP。"""

    def setUp(self):
        self.procs, self.ips = [], ["127.0.0.1"]
        for obj, name, val in ((devdisco, "_my_lan_ips", lambda: self.ips), (devsame, "_NO_BACK", {})):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.srv.close)

    def get_transport(self):
        return None

    def exec_command(self, cmd, timeout=0):
        a = shlex.split(cmd.split(" </dev/null")[0])
        self.assertEqual(a[:3], ["exec", "python3", "-c"])
        self.procs.append(subprocess.Popen([sys.executable] + a[2:], stderr=subprocess.DEVNULL))

    def test_bridge_carries_data_and_exits(self):
        got = []

        def far():
            c, _ = self.srv.accept()
            while True:
                d = c.recv(65536)
                if not d:
                    break
                got.append(len(d))
                c.sendall(d)
            c.close()
        threading.Thread(target=far, daemon=True).start()
        s = devsame.dial_back(self, "worker", *self.srv.getsockname())
        data, back = os.urandom(3_000_000), bytearray()
        threading.Thread(target=s.sendall, args=(data,), daemon=True).start()
        s.settimeout(10)
        while len(back) < len(data):
            back += s.recv(65536)
        self.assertTrue(bytes(back) == data)
        s.close()
        self.assertEqual(self.procs[0].wait(10), 0, "断开后那边的程序要自己退出")

    def test_cannot_reach_us_falls_back_and_remembers(self):
        with mock.patch.object(devdisco, "wait_back", side_effect=ConnectionError("x")), mock.patch.object(devsame.linkwatch, "alive", lambda t: False):
            self.assertIsNone(devsame.dial_back(self, "worker", *self.srv.getsockname()))
            self.assertEqual(devsame._NO_BACK, {}, "是到 worker 的连接自己断了：不能记成连不回来")
        with mock.patch.object(devdisco, "wait_back", side_effect=ConnectionError("x")), mock.patch.object(devsame.linkwatch, "alive", lambda t: True):
            self.assertIsNone(devsame.dial_back(self, "worker", *self.srv.getsockname()))
        n = len(self.procs)
        self.assertIsNone(devsame.dial_back(self, "worker", *self.srv.getsockname()))
        self.assertEqual(len(self.procs), n, "刚失败过就不再等")
        for p in self.procs:
            p.kill()
            p.wait()

    def test_cli_never_listens(self):
        """命令行进程不许开对外端口，Windows 会弹防火墙提示。"""
        with mock.patch.object(majing, "IN_CLI", True), mock.patch.object(socket.socket, "listen", side_effect=AssertionError("开了端口")):
            self.assertIsNone(devsame.dial_back(self, "worker", *self.srv.getsockname()))
            self.assertRaises(ConnectionError, devdisco.open_rev, "x")
        self.assertEqual((self.procs, devsame._NO_BACK), ([], {}))


if __name__ == "__main__":
    unittest.main()
