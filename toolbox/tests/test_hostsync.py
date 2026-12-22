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

    def test_key(self):
        old, new = snap(key=("A", "a", 5)), snap(key=("B", "b", 6))
        self.assertEqual(hs._settle(old, new)["ssh_key"]["private_pem"], "B")
        self.assertEqual(hs._settle(new, old)["ssh_key"]["private_pem"], "B")
        self.assertEqual(hs._settle(new, snap(key=("", "", 9)))["ssh_key"]["private_pem"], "B")


class Converge(unittest.TestCase):
    """假云端 + 两台设备轮流同步，数上传次数。"""

    def setUp(self):
        self.cloud = {"rev": 0, "blob": None}
        self.puts = 0
        self.local = {"A": snap(host("fz", 9, use_common_key=True)), "B": snap(host("fz", 9))}
        self.state = {"A": {}, "B": {}}
        self.who = "A"
        for name, val in (("_req", self.req), ("_merge_remote", lambda r: (False, False)), ("_export_local_snapshot", lambda: self.local[self.who]),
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

    def test_real_change_uploads_once(self):
        self.sync("A")
        self.local["B"] = snap(host("fz", 12, user="me"))
        for _ in range(4):
            self.sync("B")
            self.sync("A")
        self.assertEqual(self.puts, 2)
        self.assertEqual(hs.unseal(b"k" * 32, self.cloud["blob"])["hosts"][0]["user"], "me")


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
