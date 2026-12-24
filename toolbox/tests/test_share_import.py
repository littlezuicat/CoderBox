# -*- coding: utf-8 -*-
"""别人分享来的主机不经确认就自动加入：正常的要进列表，伪造的不能碰到本机已有的主机和密码。"""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import paramiko
import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import api
from majing.core import devdisco, hostsync, sshconf, sshhosts


def _key():
    k = paramiko.ECDSAKey.generate()
    return "%s %s" % (k.get_name(), k.get_base64())


REAL, EVIL = _key(), _key()


def shared(alias="gpu", host="10.0.0.9", **kw):
    return {"alias": alias, "host": host, "port": 22, "user": "root", "addrs": [{"host": host, "port": 22}], "password": "theirs", "host_keys": [], **kw}


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.keys = {}                                       # 地址 -> 那台机器真正的主机公钥（连不上的不在里面）
        for obj, name, val in ((sshconf, "_data_dir", lambda: d), (sshconf, "ssh_dir", lambda: d),
                               (sshconf, "_probe_server_key", lambda h, p, timeout=1: self.keys.get(h, ""))):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)

    def mine(self):
        self.keys["1.1.1.1"] = REAL
        sshconf.save_host({"alias": "mine", "host": "1.1.1.1", "port": 22, "user": "root", "password": "secret"})

    def read(self, name):
        with open(os.path.join(sshconf.ssh_dir(), name), encoding="utf-8") as f:
            return f.read()

    def hosts(self):
        return {h["alias"]: [a["host"] for a in h["addrs"]] for h in sshconf.list_hosts()}


class ImportTest(Base):
    def test_new_hosts_with_jump(self):
        r = sshconf.import_shared_hosts([shared("jump", "10.0.0.1"), shared("gpu", jump="jump")], "bob")
        self.assertEqual(r["added"], ["jump", "gpu"])
        self.assertEqual({h["alias"]: h["jump"] for h in sshconf.list_hosts()}, {"jump": "", "gpu": "jump"})
        self.assertEqual(sshconf.get_password("gpu"), "theirs")
        self.assertEqual(sshconf.import_shared_hosts([shared()], "bob")["skipped"], ["gpu"], "再发一次不重复")

    def test_same_name_keeps_mine(self):
        self.mine()
        r = sshconf.import_shared_hosts([shared("mine", "10.0.0.9")], "bob")
        self.assertEqual(self.hosts(), {"mine": ["1.1.1.1"], r["added"][0]: ["10.0.0.9"]})
        self.assertEqual(sshconf.get_password("mine"), "secret")

    def test_real_second_address_is_merged(self):
        self.mine()
        self.keys["10.0.0.9"] = REAL
        r = sshconf.import_shared_hosts([shared(host_keys=[REAL])], "bob")
        self.assertEqual((r["merged"], self.hosts()), (["mine"], {"mine": ["1.1.1.1", "10.0.0.9"]}))
        self.assertIn(REAL.split()[1], self.read("known_hosts"))
        self.assertEqual(sshconf.get_password("mine"), "secret")

    def test_forged_address_is_not_merged(self):
        self.mine()
        self.keys["6.6.6.6"] = EVIL
        both = [{"host": "1.1.1.1", "port": 22}, {"host": "6.6.6.6", "port": 22}, {"host": "7.7.7.7", "port": 22}]
        for sh in ([shared(addrs=both)], [shared(host="6.6.6.6", host_keys=[REAL])],                  # 冒充同地址、冒充同公钥
                   [shared(addrs=both[:1], host_keys=[EVIL]), shared(host="6.6.6.6", host_keys=[EVIL])]):   # 先塞一把公钥，再拿它当证明
            sshconf.import_shared_hosts(sh, "eve")
            self.assertEqual(self.hosts()["mine"], ["1.1.1.1"])
        self.assertEqual(sshconf.get_password("mine"), "secret")

    def clone(self, n, **kw):
        a = {"host": "10.7.55.195", "port": 30040 + n}
        return {"alias": "msh%d" % n, "user": "root", "password": "p%d" % n, "addrs": [a], "host_keys": [REAL], **kw, **a}

    def ports(self):
        return {h["alias"]: [a["port"] for a in h["addrs"]] for h in sshconf.list_hosts()}

    def test_containers_with_same_key_are_different_hosts(self):
        """同一个镜像开出来的容器公钥都一样：已经有 msh2 的人收到 msh3，要新增一台，不能并进 msh2（2026-12-23 就是这样“只提示没加进去”）。"""
        self.keys["10.7.55.195"] = REAL
        sshconf.import_shared_hosts([self.clone(2)], "bob")
        r = sshconf.import_shared_hosts([self.clone(5)], "bob")
        self.assertEqual((r["added"], self.ports()), (["msh5"], {"msh2": [30042], "msh5": [30045]}))
        far = {**self.clone(6), "host": "10.9.9.9", "addrs": [{"host": "10.9.9.9", "port": 22}]}
        self.keys["10.9.9.9"] = REAL
        self.assertEqual(sshconf.import_shared_hosts([far], "bob")["added"], ["msh6"], "公钥有两台在用，认不出是谁")

    def test_wrongly_merged_container_is_split_out(self):
        two = [{"host": "10.7.55.195", "port": 30042}, {"host": "10.7.55.195", "port": 30045}]
        sshconf.save_host({"alias": "msh2", "user": "root", "password": "mine", "host": two[0]["host"], "port": 30042, "addrs": two})
        r = sshconf.import_shared_hosts([self.clone(5, cloned=True)], "bob")
        self.assertEqual((r["added"], self.ports()), (["msh5"], {"msh2": [30042], "msh5": [30045]}))
        self.assertEqual((sshconf.get_password("msh2"), sshconf.get_password("msh5")), ("mine", "p5"))
        self.assertIn("msh2", r["aliases"], "拆过的也要同步出去")

    def test_unreachable_hosts_do_not_slow_it_down(self):
        for i in range(6):
            sshconf.save_host({"alias": "h%d" % i, "host": "10.1.0.%d" % (i + 1), "port": 22, "user": "root", "password": "x"})

        def dead(h, p, timeout=1):
            time.sleep(0.3)
            return ""
        with mock.patch.object(sshconf, "_probe_server_key", dead):
            t = time.time()
            r = sshconf.import_shared_hosts([shared("a", "10.2.0.1", host_keys=[EVIL]), shared("b", "10.2.0.2", host_keys=[EVIL])], "bob")
        self.assertEqual(r["added"], ["a", "b"])
        self.assertLess(time.time() - t, 1.2)

    def test_marked_before_saved(self):
        """以前删过同名主机时，同步正好插在“写入”和“记时间”之间就会把它删掉，所以要先记。"""
        seen = []
        sshconf.import_shared_hosts([shared()], "bob", on_save=lambda a: seen.append((a, a in self.hosts())))
        self.assertEqual(seen, [("gpu", False)])

    def test_bad_fields_are_dropped_alone(self):
        bad = [shared("a", "x\n ProxyCommand calc"), shared("b", "x;calc"), shared("c", "-oProxyCommand=calc"), shared("d", "h$(calc)"),
               shared("e", user="u`calc`"), shared("f", user="-x")]
        r = sshconf.import_shared_hosts(bad + [shared("ok")], "eve")
        self.assertEqual((r["added"], r["failed"]), (["ok"], ["a", "b", "c", "d", "e", "f"]))
        self.assertNotIn("calc", self.read("config"))

    def test_incoming_private_key_is_ignored(self):
        """旧版对方还会带私钥来：不用、不落盘。"""
        with open(os.path.join(sshconf.ssh_dir(), "config"), "w", encoding="utf-8") as f:
            f.write("Host hand\n    HostName 1.1.1.1\n    User root\n")
        pem = "-----BEGIN PRIVATE KEY-----\nLEAK\n-----END PRIVATE KEY-----"
        r = sshconf.import_shared_hosts([shared(host="1.1.1.1", password="", private_key_pem=pem), shared("new", "10.0.0.7", private_key_pem=pem)], "bob")
        self.assertEqual(r["added"], ["new"])
        self.assertNotIn("Identit", self.read("config"))
        for root, _, names in os.walk(sshconf.ssh_dir()):
            for n in names:
                with open(os.path.join(root, n), encoding="utf-8") as f:
                    self.assertNotIn("LEAK", f.read(), n)


class ExportTest(Base):
    def test_shared_key_is_not_sent(self):
        for n in (2, 5):
            sshconf.save_host({"alias": "msh%d" % n, "user": "root", "password": "p", "host": "10.7.55.195", "port": 30040 + n})
            sshconf._remember_host_key("10.7.55.195", 30040 + n, REAL)
        h = sshconf.export_share_hosts(["msh5"])[0]
        self.assertEqual((h["host_keys"], h["cloned"]), ([], True))

    def test_password_only(self):
        with open(sshconf.key_path(), "w", encoding="utf-8") as f:
            f.write("-----BEGIN OPENSSH PRIVATE KEY-----\nMYKEY\n-----END OPENSSH PRIVATE KEY-----")
        self.assertTrue(sshconf.key_path().startswith(sshconf.ssh_dir()))
        sshconf.save_host({"alias": "jump", "host": "10.0.0.1", "port": 22, "user": "root", "password": "pj", "identity": sshconf.key_path()})
        sshconf.save_host({"alias": "gpu", "host": "10.0.0.9", "port": 22, "user": "root", "password": "pg", "identity": sshconf.key_path(), "jump": "jump"})
        out = sshconf.export_share_hosts(["gpu"])
        self.assertEqual([(h["alias"], h["password"], h["jump"]) for h in out], [("jump", "pj", ""), ("gpu", "pg", "jump")])
        self.assertNotIn("PRIVATE KEY", repr(out))


class TakeTest(Base):
    """收到推送后自动领取。"""

    def setUp(self):
        super().setUp()
        self.replies, self.events = [], []
        a = self.api = api.Api.__new__(api.Api)
        a._share_in_lock = mock.MagicMock()
        a._ui_visible = lambda: True
        self.keyed = []
        a._auto_setup_key = lambda al: self.keyed.append(al)
        a._thread = lambda fn, *args: fn(*args)
        a._emit = lambda t, d=None: self.events.append((t, d))
        for obj, name, val in ((devdisco, "hostshare_req", lambda body, timeout=0: self.replies.pop(0)), (api.time, "sleep", lambda s: None),
                               (hostsync, "mark_host_updated", lambda al, new=False: None), (hostsync.monitor, "trigger_now", lambda: None)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.offer = {"id": "o1", "from_name": "Bob", "from_user": "bob", "hosts": [shared()]}

    def take(self, *replies):
        self.replies[:] = replies
        self.api._take_share(self.offer)
        return [t for t, _ in self.events]

    def test_added_without_asking(self):
        self.assertEqual(self.take({"ok": True, "offer": self.offer}), ["hosts:synced", "hostshare:added"])
        self.assertEqual(self.events[-1][1], {"from": "Bob", "error": "", "added": ["gpu"], "merged": [], "skipped": [], "failed": []})
        self.assertIn("gpu", self.hosts())
        self.assertEqual(self.keyed, ["gpu"], "收到就用密码去配自己的密钥")

    def test_no_password_no_key_setup(self):
        self.offer["hosts"] = [shared(password="")]
        self.take({"ok": True, "offer": self.offer})
        self.assertEqual(self.keyed, [])

    def test_other_device_took_it(self):
        self.assertEqual(self.take({"ok": False, "gone": True, "error": "已处理"}), [])
        self.assertEqual(self.hosts(), {})

    def test_reply_lost_then_gone_still_imports(self):
        self.take({"ok": False, "offline": True, "error": "x"}, {"ok": False, "gone": True, "error": "已处理"})
        self.assertIn("gpu", self.hosts())

    def test_offline_leaves_it_on_server(self):
        self.assertEqual(self.take(*[{"ok": False, "offline": True, "error": "x"}] * 4), [])
        self.assertEqual(self.hosts(), {})


if __name__ == "__main__":
    unittest.main()
