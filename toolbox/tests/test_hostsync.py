# -*- coding: utf-8 -*-
"""主机同步要能收敛：两台设备对同一台主机各执一词时，不能无限互相上传；真的改动仍要传过去。"""
import base64
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import hostsync as hs

KEY = base64.b64encode(b"k" * 32).decode()


def host(alias, ts, **kw):
    return {"alias": alias, "host": "10.0.0.1", "port": 22, "user": "root", "updated_at": ts, "use_common_key": False, **kw}


def snap(*hosts, deleted=None, key=("PRIV", "ssh-ed25519 AAA", 5)):
    return {"schema": hs.SCHEMA, "hosts": list(hosts), "deleted": deleted or {}, "ssh_key": dict(zip(("private_pem", "public_ssh", "updated_at"), key))}


class Settle(unittest.TestCase):
    def test_tie_keeps_remote(self):
        a, b = snap(host("fz", 9, use_common_key=True)), snap(host("fz", 9))
        self.assertEqual(hs._canonical_hash(hs._settle(a, b)), hs._canonical_hash(b))
        self.assertEqual(hs._canonical_hash(hs._settle(b, a)), hs._canonical_hash(a))

    def test_newer_local_wins(self):
        got = hs._settle(snap(host("fz", 10, user="me")), snap(host("fz", 9)))
        self.assertEqual(got["hosts"][0]["user"], "me")

    def test_delete_and_new(self):
        got = hs._settle(snap(host("new", 3), deleted={"old": 20}), snap(host("old", 9), host("other", 9)))
        self.assertEqual([h["alias"] for h in got["hosts"]], ["new", "other"])
        self.assertEqual(got["deleted"], {"old": 20})

    def test_private_keys_never_go_up(self):
        got = hs._settle(snap(host("fz", 9)), snap(host("fz", 9, shared_key_pem="PEM"), host("only_remote", 3, shared_key_pem="PEM")))
        self.assertFalse(hs._has_keys(got))
        self.assertEqual(len(got["hosts"]), 2)

    def test_key_differences_are_not_changes(self):
        a = snap(host("fz", 9, use_common_key=True), key=("A", "a", 5))
        b = snap(host("fz", 9, shared_key_pem="PEM"), key=("", "", 0))
        self.assertEqual(hs._canonical_hash(a), hs._canonical_hash(b))


class Converge(unittest.TestCase):
    """假云端 + 两台设备轮流同步，数上传次数。"""

    def setUp(self):
        d = tempfile.mkdtemp()                                             # 同步时会写归属记录，别写到用户真实的目录里
        self.addCleanup(shutil.rmtree, d, True)
        p = mock.patch.dict(os.environ, {"APPDATA": d, "CLAUDE_SSH_DIR": d})
        p.start()
        self.addCleanup(p.stop)
        self.cloud = {"rev": 0, "blob": None}
        self.puts = 0
        self.local = {"A": snap(host("fz", 9, use_common_key=True)), "B": snap(host("fz", 9))}
        self.state = {"A": {}, "B": {}}
        self.who = "A"
        for name, val in (("_req", self.req), ("_merge_remote", lambda r: False), ("_export_local_snapshot", lambda: self.local[self.who]),
                          ("_load_state", lambda: dict(self.state[self.who])), ("_save_state", lambda st: self.state.__setitem__(self.who, st))):
            p = mock.patch.object(hs, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(hs.account, "token", lambda: "t")
        p.start()
        self.addCleanup(p.stop)

    def req(self, method, body=None, token=None):
        if method == "GET":
            return 200, {"user": "u", "sync_key": KEY, "exists": bool(self.cloud["rev"]), "rev": self.cloud["rev"], "blob": self.cloud["blob"]}
        self.puts += 1
        self.cloud = {"rev": self.cloud["rev"] + 1, "blob": body["blob"]}
        return 200, {"user": "u", "rev": self.cloud["rev"]}

    def sync(self, who):
        self.who = who
        self.assertTrue(hs._sync_once()["ok"])

    def test_no_ping_pong(self):
        for _ in range(6):
            self.sync("A")
            self.sync("B")
        self.assertEqual(self.puts, 1)

    def test_strip_keys_but_do_not_fight_old_versions(self):
        """旧版会把私钥再传上来：新版一天只清一次，不和它来回。"""
        k = b"k" * 32
        old = snap(host("fz", 9), host("other", 9, shared_key_pem="PEM"), key=("PRIV", "ssh-ed25519 AAA", 5))
        self.local = {"A": snap(host("fz", 9)), "B": snap(host("fz", 9))}
        self.cloud = {"rev": 7, "blob": hs.seal(k, old)}
        self.sync("A")
        self.assertEqual(self.puts, 1)
        got = hs.unseal(k, self.cloud["blob"])
        self.assertFalse(hs._has_keys(got))
        self.assertEqual([h["alias"] for h in got["hosts"]], ["fz", "other"])
        for _ in range(4):
            self.cloud = {"rev": self.cloud["rev"] + 1, "blob": hs.seal(k, old)}      # 旧版又传了上来
            self.sync("A")
        self.assertEqual(self.puts, 1)
        self.state["A"]["stripped"] -= hs.STRIP_GAP + 1
        self.sync("A")
        self.assertEqual(self.puts, 2)

    def test_real_change_uploads_once(self):
        self.sync("A")
        self.local["B"] = snap(host("fz", 12, user="me"))
        for _ in range(4):
            self.sync("B")
            self.sync("A")
        self.assertEqual(self.puts, 2)
        self.assertEqual(hs.unseal(b"k" * 32, self.cloud["blob"])["hosts"][0]["user"], "me")


class Merge(unittest.TestCase):
    """真的写一遍 ssh config（临时目录）：密码要落地，密钥文件一个字节都不许动。"""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        env = {"APPDATA": self.d, "CLAUDE_SSH_DIR": os.path.join(self.d, "ssh"), "USERPROFILE": self.d, "HOME": self.d}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        os.makedirs(env["CLAUDE_SSH_DIR"])
        self.assertTrue(hs.sshhosts.key_path().startswith(self.d))         # 绝不能碰到用户真实的密钥

    def hosts(self):
        return {h["alias"]: h for h in hs.sshhosts.list_hosts()}

    def test_new_computer_gets_password_not_key(self):
        r = snap(host("a", 9, password="p1", use_common_key=True, shared_key_pem="PEM"), key=("PRIV", "ssh-ed25519 AAA", 99))
        self.assertTrue(hs._merge_remote(r))
        self.assertEqual(hs.sshhosts._load_pw(), {"a": "p1"})
        self.assertFalse(self.hosts()["a"]["common_key"])                  # 还没配：连上后由 _auto_setup_key 来
        self.assertFalse(os.path.exists(hs.sshhosts.key_path()))
        self.assertEqual(self.hosts()["a"]["identity"], "")

    def test_existing_key_untouched_and_binding_kept(self):
        kp = hs.sshhosts.key_path()
        for p, t in ((kp, "MINE"), (kp + ".pub", "ssh-ed25519 MINE me")):
            with open(p, "w") as f:
                f.write(t)
        hs.sshhosts.save_host({"alias": "a", "host": "10.0.0.1", "port": 22, "user": "root", "identity": kp, "password": "old"})
        hs._save_state({"user": "u"})
        hs._save_meta({"updated": {"a": 5}, "deleted": {}})
        self.assertTrue(hs._merge_remote(snap(host("a", 9, password="new"), key=("PRIV", "ssh-ed25519 AAA", 2 ** 31))))
        self.assertTrue(self.hosts()["a"]["common_key"])
        self.assertEqual(hs.sshhosts._load_pw(), {"a": "new"})
        with open(kp) as f:
            self.assertEqual(f.read(), "MINE")
        self.assertFalse(hs._has_keys(hs._export_local_snapshot()))


class Replace(unittest.TestCase):
    def test_waits_for_reader(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        dst = os.path.join(d, "s.json")
        for p, t in ((dst, "old"), (dst + ".tmp", "new")):
            with open(p, "w") as f:
                f.write(t)
        f = open(dst)
        threading.Timer(0.2, f.close).start()
        hs._replace(dst + ".tmp", dst)
        with open(dst) as g:
            self.assertEqual(g.read(), "new")


if __name__ == "__main__":
    unittest.main()
