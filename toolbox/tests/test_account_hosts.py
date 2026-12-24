# -*- coding: utf-8 -*-
"""主机跟着账号走：两个账号不混、重名都留、没登录时的删除不外传；退出时删什么、留什么。
假云端按账号分开存，几台“电脑”各用各的临时目录，走真的合并、导出和写 ssh config。"""
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import account, devdisco, hostsync as hs, signout, sshhosts, sshkeys

KEY = base64.b64encode(b"k" * 32).decode()


class PC:
    def __init__(self, root, name):
        self.dir = os.path.join(root, name)
        self.token = None
        os.makedirs(os.path.join(self.dir, "ssh"))


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cloud, self.puts, self.offline = {}, 0, False
        self.revoked, self.unreachable = [], set()
        p = mock.patch.dict(os.environ, {"APPDATA": self.root})
        p.start()
        self.addCleanup(p.stop)
        self.pc = None
        self.home = PC(self.root, "home")
        self.at(self.home)
        for obj, name, val in ((hs, "_req", self.req), (account, "token", lambda: self.pc.token), (account, "unbind", self.unbind),
                               (sshkeys, "revoke_key", self.revoke), (devdisco, "is_self_host", lambda h: False),
                               (devdisco.monitor, "bye", lambda: None), (hs.monitor, "schedule", lambda *a: None), (hs.monitor, "trigger_now", lambda: None)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)

    def at(self, pc):
        """换到另一台电脑上。"""
        self.pc = pc
        os.environ.update({"APPDATA": pc.dir, "CLAUDE_SSH_DIR": os.path.join(pc.dir, "ssh"), "USERPROFILE": pc.dir, "HOME": pc.dir})
        self.assertTrue(sshhosts.key_path().startswith(self.root))          # 绝不能碰到用户真实的密钥

    def req(self, method, body=None, token=None):
        if self.offline:
            raise hs.HostSyncError("连不上同步服务器，请检查网络。")
        c = self.cloud.setdefault(token, {"rev": 0, "blob": None})
        if method == "GET":
            return 200, {"user": token, "sync_key": KEY, "exists": bool(c["rev"]), "rev": c["rev"], "blob": c["blob"]}
        if body["base_rev"] != c["rev"]:
            return 409, {}
        self.puts += 1
        self.cloud[token] = {"rev": c["rev"] + 1, "blob": body["blob"]}
        return 200, {"user": token, "rev": c["rev"] + 1}

    def unbind(self, ua):
        self.pc.token = None
        return {"ok": True, "status": {"bound": False}}

    def revoke(self, p):
        if p["alias"] in self.unreachable:
            raise ConnectionError("连不上")
        self.revoked.append(p["alias"])

    def make_key(self):
        for end, text in (("", "PRIV"), (".pub", "ssh-ed25519 AAAA me\n")):
            with open(sshhosts.key_path() + end, "w") as f:
                f.write(text)

    def put(self, alias, ip, **kw):
        """相当于界面里新建或编辑一台主机。"""
        new = alias not in self.hosts()
        sshhosts.save_host({"alias": alias, "host": ip, "port": 22, "user": "root", "password": "pw-" + alias, **kw})
        hs.mark_host_updated(alias, new=new)

    def rm(self, alias):
        sshhosts.delete_host(alias)
        hs.mark_host_deleted(alias)

    def login(self, who):
        self.pc.token = who
        self.sync()

    def sync(self):
        self.assertTrue(hs._sync_once()["ok"])

    def out(self, wipe=False):
        return signout.leave("t", wipe)

    def hosts(self):
        return {h["alias"]: h["host"] for h in sshhosts.list_hosts()}

    def in_cloud(self, who):
        c = self.cloud.get(who)
        return {h["alias"]: h["host"] for h in hs.unseal(b"k" * 32, c["blob"])["hosts"]} if c and c["rev"] else {}

    def groups(self):
        hosts = sshhosts.list_hosts()
        hs.annotate(hosts)
        return sorted(h["alias"] for h in hosts if h["synced"]), sorted(h["alias"] for h in hosts if not h["synced"])

    def ask(self):
        return [h["alias"] for h in hs.pending()]


class Login(Base):
    def test_ask_before_uploading(self):
        self.put("a", "1.1.1.1")
        self.login("A")
        self.assertEqual((self.ask(), self.in_cloud("A"), self.groups()), (["a"], {}, ([], ["a"])))
        hs.choose(["a"], True)
        self.sync()
        self.assertEqual((self.ask(), self.in_cloud("A"), self.groups()), ([], {"a": "1.1.1.1"}, (["a"], [])))

    def test_keep_local_is_remembered(self):
        self.put("a", "1.1.1.1")
        self.login("A")
        hs.choose(["a"], False)
        self.put("a", "1.1.1.9")                             # 改了它也还是只在本机
        self.sync()
        self.assertEqual((self.ask(), self.in_cloud("A")), ([], {}))
        self.out()
        self.put("b", "2.2.2.2")                             # 没登录时新加的才再问
        self.login("A")
        self.assertEqual(self.ask(), ["b"])

    def test_new_while_logged_in_goes_up(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        with open(os.path.join(self.pc.dir, "ssh", "config"), "a") as f:      # VS Code 里加的也算
            f.write("\nHost byhand\n    HostName 3.3.3.3\n    User root\n")
        self.sync()
        self.assertEqual((self.ask(), self.in_cloud("A")), ([], {"a": "1.1.1.1", "byhand": "3.3.3.3"}))

    def test_new_right_after_login(self):
        """刚登录、第一次同步还没跑完就新建和修改：新建的算账号的，原来就有的仍然要问。"""
        self.put("old", "1.1.1.1")
        self.pc.token = "A"
        self.put("new", "2.2.2.2")
        self.put("old", "1.1.1.2")
        self.sync()
        self.assertEqual((self.ask(), self.in_cloud("A")), (["old"], {"new": "2.2.2.2"}))

    def test_same_machine_links_without_asking(self):
        self.login("A")
        self.put("a", "1.1.1.1", remark="我的")
        self.sync()
        other = PC(self.root, "other")
        self.at(other)
        self.put("a", "1.1.1.1", remark="别人的")
        puts = self.puts
        self.login("A")
        self.sync()
        self.assertEqual((self.ask(), self.groups()), ([], (["a"], [])))
        self.assertEqual(self.puts, puts)                    # 两边内容不同也不互相盖，更不来回上传
        self.assertEqual(sshhosts.list_hosts()[0]["remark"], "别人的")
        r = self.out(True)
        self.assertEqual((self.hosts(), r["left"], self.revoked), ({"a": "1.1.1.1"}, [], []))

    def test_upgrade(self):
        """老版本升上来：登录着的主机都算这个账号的，不问；没登录的算本机的。"""
        self.pc.token = "A"
        sshhosts.save_host({"alias": "a", "host": "1.1.1.1", "port": 22, "user": "root"})
        hs._save_state({"user": "A", "rev": 0})
        hs._save_meta({"updated": {"a": 5}, "deleted": {"gone": 9}})
        self.sync()
        self.assertEqual((self.ask(), self.groups()), ([], (["a"], [])))
        self.assertEqual(hs.unseal(b"k" * 32, self.cloud["A"]["blob"])["deleted"], {"gone": 9})
        pc = PC(self.root, "pc2")
        self.at(pc)
        sshhosts.save_host({"alias": "a", "host": "7.7.7.7", "port": 22, "user": "root"})
        hs._save_meta({"updated": {"a": 5}, "deleted": {"gone": 9, "a": 99999999999}})
        self.login("B")
        self.assertEqual((self.ask(), self.in_cloud("B"), self.hosts()), (["a"], {}, {"a": "7.7.7.7"}))


class TwoAccounts(Base):
    def test_not_mixed(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.put("gone", "9.9.9.9")
        self.sync()
        self.rm("gone")
        self.sync()
        self.out(False)
        self.assertEqual((self.hosts(), self.groups()), ({"a": "1.1.1.1"}, ([], ["a"])))
        self.cloud["B"] = {"rev": 1, "blob": hs.seal(b"k" * 32, {"schema": hs.SCHEMA, "deleted": {}, "hosts": [
            {"alias": "gone", "host": "5.5.5.5", "port": 22, "user": "root", "updated_at": 5}]})}
        self.login("B")
        self.assertEqual(self.ask(), ["a"])
        hs.choose(["a"], False)
        self.sync()
        self.assertEqual(self.in_cloud("B"), {"gone": "5.5.5.5"})     # A 的主机没进来，A 删过 gone 也不影响 B
        self.assertEqual(self.groups(), (["gone"], ["a"]))
        r = self.out(True)
        self.assertEqual((self.hosts(), r["left"]), ({"a": "1.1.1.1"}, []))
        self.login("A")                                      # 又登录回来：不问，接着同步
        self.assertEqual((self.ask(), self.groups()), ([], (["a"], [])))

    def test_switch_without_logout(self):
        """登录过期后直接换了个账号登录。"""
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.pc.token = None
        self.assertEqual(self.groups(), (["a"], []))         # 过期不算退出
        self.rm("a")
        self.put("a2", "1.1.1.2")
        self.login("B")
        self.assertEqual((self.ask(), self.in_cloud("B")), (["a2"], {}))
        self.login("A")
        self.assertEqual(self.in_cloud("A"), {"a2": "1.1.1.2"})

    def test_deleted_before_first_sync(self):
        """登录了但还没同步上就删了一台：是自己账号的才删云端，别的账号留下的不算。"""
        self.login("A")
        self.put("a", "1.1.1.1")
        self.put("b", "1.1.1.2")
        self.sync()
        self.out(False)
        self.pc.token = "B"
        self.rm("a")
        self.sync()
        self.out(False)
        self.pc.token = "A"
        self.rm("b")
        self.sync()
        self.assertEqual((self.in_cloud("A"), self.hosts()), ({"a": "1.1.1.1"}, {"a": "1.1.1.1"}))


class SameName(Base):
    def two(self):
        self.login("A")
        self.put("server1", "1.1.1.1")
        self.put("behind", "10.0.0.5", jump="server1")
        self.sync()
        self.at(PC(self.root, "pc2"))
        self.put("server1", "2.2.2.2")
        self.login("A")

    def test_both_kept(self):
        self.two()
        self.assertEqual(self.hosts(), {"server1": "2.2.2.2", "server1-2": "1.1.1.1", "behind": "10.0.0.5"})
        self.assertEqual(next(h["jump"] for h in sshhosts.list_hosts() if h["alias"] == "behind"), "server1-2")
        self.assertEqual(self.ask(), ["server1"])
        n = self.puts
        for _ in range(3):
            self.sync()
        self.assertEqual((self.in_cloud("A"), self.puts), ({"server1": "1.1.1.1", "behind": "10.0.0.5"}, n))      # 改名只在这台电脑上
        self.put("server1-2", "1.1.1.7")                     # 在这台上改它，改的是云端那台 server1
        self.sync()
        self.assertEqual(self.in_cloud("A")["server1"], "1.1.1.7")

    def test_then_upload(self):
        self.two()
        hs.choose(["server1"], True)
        self.sync()
        got = self.in_cloud("A")
        self.assertEqual(sorted(got.values()), ["1.1.1.1", "10.0.0.5", "2.2.2.2"])
        self.assertEqual(got["server1"], "1.1.1.1")
        self.at(self.home)
        self.sync()
        self.assertEqual(self.hosts(), got)

    def test_created_on_two_devices(self):
        """两台都登录着，各自新建了同名的不同机器。"""
        pc2 = PC(self.root, "pc2")
        self.login("A")
        self.at(pc2)
        self.login("A")
        self.put("x", "2.2.2.2")
        self.at(self.home)
        self.put("x", "1.1.1.1")
        self.sync()
        self.at(pc2)
        self.sync()
        self.assertEqual(sorted(self.hosts().values()), ["1.1.1.1", "2.2.2.2"])
        self.assertEqual(self.hosts()["x"], "2.2.2.2")
        self.at(self.home)
        self.sync()
        self.assertEqual((self.hosts()["x"], sorted(self.hosts().values())), ("1.1.1.1", ["1.1.1.1", "2.2.2.2"]))

    def test_edit_address_is_not_a_conflict(self):
        pc2 = PC(self.root, "pc2")
        self.login("A")
        self.put("x", "1.1.1.1")
        self.sync()
        self.at(pc2)
        self.login("A")
        self.put("x", "1.1.1.2")
        self.sync()
        self.at(self.home)
        self.sync()
        self.assertEqual(self.hosts(), {"x": "1.1.1.2"})

    def test_edited_elsewhere_while_logged_out(self):
        pc2 = PC(self.root, "pc2")
        self.login("A")
        self.put("x", "1.1.1.1")
        self.sync()
        self.out(False)
        self.at(pc2)
        self.login("A")
        self.put("x", "1.1.1.2")
        self.sync()
        self.at(self.home)
        self.login("A")
        self.assertEqual((self.hosts(), self.ask()), ({"x": "1.1.1.2"}, []))

    def test_rename(self):
        self.login("A")
        self.put("x", "1.1.1.1")
        self.sync()
        sshhosts.save_host({"alias": "y", "host": "1.1.1.1", "port": 22, "user": "root"}, "x")
        hs.mark_host_renamed("x", "y")
        self.sync()
        self.assertEqual((self.in_cloud("A"), self.groups()), ({"y": "1.1.1.1"}, (["y"], [])))


class Delete(Base):
    def test_logged_out_delete_is_local(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.out(False)
        self.rm("a")
        self.assertEqual(self.hosts(), {})
        self.login("A")
        self.assertEqual((self.hosts(), self.in_cloud("A")), ({"a": "1.1.1.1"}, {"a": "1.1.1.1"}))

    def test_logged_in_delete_goes_everywhere(self):
        pc2 = PC(self.root, "pc2")
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.at(pc2)
        self.put("mine", "3.3.3.3")
        self.login("A")
        hs.choose(["mine"], False)
        self.rm("a")
        self.sync()
        self.at(self.home)
        self.sync()
        self.assertEqual((self.hosts(), self.in_cloud("A")), ({}, {}))

    def test_cloud_delete_spares_local_namesake(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.rm("a")
        self.sync()
        self.at(PC(self.root, "pc2"))
        self.put("a", "2.2.2.2")
        self.login("A")
        hs.choose(["a"], False)
        self.sync()
        self.assertEqual(self.hosts(), {"a": "2.2.2.2"})

    def test_recreate_after_delete(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.rm("a")
        self.put("a", "2.2.2.2")
        self.sync()
        self.assertEqual((self.hosts(), self.in_cloud("A")), ({"a": "2.2.2.2"}, {"a": "2.2.2.2"}))


class SignOut(Base):
    def friend(self):
        """借别人的电脑登录：他自己有一台 his，和我账号里都有的 both。"""
        self.login("A")
        for a, ip in (("worker", "1.1.1.1"), ("msh2", "1.1.1.2"), ("both", "1.1.1.3")):
            self.put(a, ip)
        self.sync()
        self.at(PC(self.root, "friend"))
        self.put("his", "8.8.8.8")
        self.put("both", "1.1.1.3")
        self.login("A")
        hs.choose(["his"], False)

    def test_summary(self):
        self.friend()
        self.assertEqual(sorted(x["alias"] for x in signout.summary()), ["msh2", "worker"])

    def test_wipe(self):
        self.friend()
        for a in ("worker", "both"):
            sshhosts.set_identity(a, sshhosts.key_path())
        self.make_key()
        r = self.out(True)
        self.assertEqual((self.hosts(), r["left"], r["keys"]), ({"his": "8.8.8.8", "both": "1.1.1.3"}, [], []))
        self.assertEqual(self.revoked, ["worker"])           # 本机原来就有的那台，密钥不撤
        self.assertNotIn("worker", sshhosts._load_pw())
        self.assertEqual(sorted(self.in_cloud("A")), ["both", "msh2", "worker"])
        self.login("A")
        self.assertEqual(sorted(self.hosts()), ["both", "his", "msh2", "worker"])
        self.assertEqual(self.ask(), [])

    def test_keep(self):
        self.friend()
        self.out(False)
        self.assertEqual((sorted(self.hosts()), self.groups()[0], self.revoked), (["both", "his", "msh2", "worker"], [], []))

    def test_key_not_revoked_is_reported(self):
        self.friend()
        sshhosts.set_identity("worker", sshhosts.key_path())
        self.make_key()
        self.unreachable = {"worker"}
        self.assertEqual(self.out(True)["keys"], ["worker"])
        self.assertNotIn("worker", self.hosts())

    def test_unsaved_is_not_deleted(self):
        self.login("A")
        self.put("a", "1.1.1.1")
        self.sync()
        self.put("b", "2.2.2.2")
        self.offline = True
        r = self.out(True)
        self.assertEqual((self.hosts(), r["left"]), ({"b": "2.2.2.2"}, ["b"]))
        self.offline = False
        self.login("A")
        self.assertEqual((sorted(self.in_cloud("A")), self.ask()), (["a", "b"], []))

    def test_saves_first_when_online(self):
        self.login("A")
        self.put("b", "2.2.2.2")
        r = self.out(True)
        self.assertEqual((self.hosts(), r["left"], self.in_cloud("A")), ({}, [], {"b": "2.2.2.2"}))

    def test_jump_still_needed(self):
        self.friend()
        self.put("his", "8.8.8.8", jump="worker")
        r = self.out(True)
        self.assertEqual((sorted(self.hosts()), r["jumps"]), (["both", "his", "worker"], ["worker"]))

    def test_own_devices_go_away(self):
        """同账号设备跟着账号走；暂时改走设备通道的手动主机要换回原来的设置，而不是当设备删掉。"""
        self.login("A")
        self.put("622", "192.168.1.9")
        self.sync()
        old = next(h for h in sshhosts.list_hosts())
        sshhosts.save_host({"alias": "622", "host": "111.rev.majing", "port": 1, "user": "111"}, "622")
        sshhosts.save_host({"alias": "laptop", "host": "222.rev.majing", "port": 1, "user": "222"})
        devdisco._save_state({"known": ["111", "222"], "hidden": ["333"], "same": {"622": "111"}, "uid": "A",
                              "moved": {"111": {"alias": "622", "cloud": "622", "keys": [], **{k: old[k] for k in ("host", "port", "user", "jump", "identity", "addrs")}}}})
        self.sync()
        self.assertEqual(self.in_cloud("A"), {"622": "192.168.1.9"})
        self.out(False)
        self.assertEqual(self.hosts(), {"622": "192.168.1.9"})
        st = devdisco._load_state()
        self.assertEqual((st["known"], st["hidden"], st.get("same")), ([], [], {}))
        devdisco.use_account("B")
        self.assertEqual(devdisco._load_state()["hidden"], [])
        devdisco.use_account("A")
        self.assertEqual(devdisco._load_state()["hidden"], ["333"])

    def test_own_devices_come_back(self):
        """退出又登录同一个账号，在线的设备和上次一模一样，也要重新加回列表。"""
        class Stop(BaseException):
            pass
        toks, seen = ["t1", "t1", "t2", "t2"], []
        m = type(devdisco.monitor)()
        m._share = mock.Mock(device_id=lambda: "me")
        cur = [None]

        def report(tok, dev, wait):
            if not toks:
                raise Stop
            cur[0] = toks.pop(0)
            return {"ok": True, "user": "A", "peers": [{"device_id": "111", "name": "laptop"}]}
        with mock.patch.object(m, "_report", report), mock.patch.object(devdisco.time, "sleep", lambda s: None), \
                mock.patch.object(account, "token", lambda: toks[0] if toks else "t2"), mock.patch.object(devdisco, "hostshare_req", lambda *a, **k: {}), \
                mock.patch.object(devdisco, "_my_lan_ips", lambda: []), mock.patch.object(devdisco, "use_account", lambda u: False), \
                mock.patch.object(devdisco, "_sync_hosts", lambda peers, merged, tok=None: seen.append(tok)):
            self.assertRaises(Stop, m._loop)
        self.assertEqual(seen, ["t1", "t2"])


class Revoke(unittest.TestCase):
    """从服务器的 authorized_keys 里只去掉本机那一行。"""
    OTHER, MINE = "ssh-ed25519 AAAAother you@x", "ssh-ed25519 AAAAmine claude-toolbox@pc"

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_unix(self):
        r = sftpstub.Remote(self.d)
        os.makedirs(r.real("/home/u/.ssh"))
        f = r.real("/home/u/.ssh/authorized_keys")
        with open(f, "wb") as h:
            h.write(("# 注释\n%s\n%s\n%s" % (self.OTHER, self.MINE, self.OTHER)).encode())
        t, sftp = r.client()
        self.addCleanup(t.close)
        c = mock.Mock(open_sftp=lambda: sftp)
        with mock.patch.object(sshkeys, "_run", lambda c, cmd, t=0: (0, "AKF:/home/u/.ssh/authorized_keys\n", "")):
            sshkeys._remove_pub(c, "AAAAmine", "Linux")
        with open(f, "rb") as h:
            self.assertEqual(h.read().decode(), "# 注释\n%s\n%s" % (self.OTHER, self.OTHER))

    @unittest.skipUnless(sys.platform == "win32", "Windows")
    def test_windows(self):
        os.makedirs(os.path.join(self.d, ".ssh"))
        f = os.path.join(self.d, ".ssh", "authorized_keys")
        for left in ([self.OTHER], []):
            with open(f, "w", newline="") as h:
                h.write("\r\n".join(left + [self.MINE]) + "\r\n")

            def run(c, cmd, t=0):
                r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", env={**os.environ, "USERPROFILE": self.d}, timeout=60)
                return r.returncode, r.stdout, r.stderr
            with mock.patch.object(sshkeys, "_run", run):
                sshkeys._remove_pub(None, "AAAAmine", "Windows")
            with open(f) as h:
                self.assertEqual(h.read().split("\n")[:-1], left)
            self.assertEqual(os.listdir(os.path.dirname(f)), ["authorized_keys"])

    def test_needs_password_login(self):
        """只能用密钥登录的服务器不撤：撤了自己也进不去。"""
        with self.assertRaises(ConnectionError):
            sshkeys.revoke_key({"alias": "a", "password": ""})


if __name__ == "__main__":
    unittest.main()
