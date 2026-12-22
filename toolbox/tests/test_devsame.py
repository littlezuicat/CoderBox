# -*- coding: utf-8 -*-
"""同一台电脑换了网络（网线换 WiFi）：认得出是手动加的那台，只留一条，地址跟着换；认不准的绝不动。"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

import paramiko
import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import devdisco, devsame, hostsync, sshconf, sshhosts, sshpool


def _key():
    k = paramiko.ECDSAKey.generate()
    return "%s %s" % (k.get_name(), k.get_base64())


MINE, OTHER = _key(), _key()
DEV, OLD, NEW = "552321102", "192.168.1.101", "10.90.93.31"


class MoveTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.direct, self.jumped = {}, {}                    # 直连 / 经跳板时，哪个地址上能拿到哪把主机公钥
        self.inside, self.who = MINE, "desktop-x\\lenovo"    # 从设备通道进去看到的
        self.synced, self.asked = [], 0

        def via(c, host, port):
            if c == "PC":
                self.asked += 1
                return self.inside if (host, port) == ("127.0.0.1", 22) else ""
            return self.jumped.get(host, "")
        for obj, name, val in (
                (sshconf, "_data_dir", lambda: d), (sshconf, "ssh_dir", lambda: d), (devdisco, "_data_dir", lambda: d), (hostsync, "_load_meta", lambda: {}),
                (hostsync, "mark_host_updated", lambda a: self.synced.append("+" + a)), (hostsync, "mark_host_deleted", lambda a: self.synced.append("-" + a)),
                (sshconf, "_probe_server_key", lambda h, p, timeout=1: self.direct.get(h, "")), (devsame, "_key_via", via),
                (sshpool, "exec_client", lambda a: a if a == "worker" else "PC"), (sshhosts, "_run", lambda c, cmd, timeout=0: (0, self.who + "\r\n", "")),
                (sshhosts, "_trust_openssh_known_host", lambda *a: None), (sshhosts, "ensure_key", lambda *a: None), (devsame, "_NEXT", {}), (sshpool, "_POOL", {})):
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


if __name__ == "__main__":
    unittest.main()
