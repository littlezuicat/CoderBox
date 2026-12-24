# -*- coding: utf-8 -*-
"""点了「开始共享」别人才能连，每个人各用一小时，到点真的断开（连接、命令、远程桌面密码、公钥）；密码用一次就换；自己账号的设备不受影响。
后半部分起一个真的本地 SSH 服务（只监听回环，不碰中转），用 paramiko 当对方。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="mjgrant_")
os.environ["APPDATA"] = TMP                                  # 必须在导入前：绝不能写到用户真实的设置和 authorized_keys
os.environ["CLAUDE_SSH_DIR"] = os.path.join(TMP, "ssh")
os.makedirs(os.environ["CLAUDE_SSH_DIR"])

import sftpstub  # noqa: E402,F401  （把 py 目录放进 sys.path）
import paramiko  # noqa: E402
from majing.core import devdisco, rdesk, sharetunnel, sshserver, sshshare  # noqa: E402
from majing.settings import settings  # noqa: E402

GUEST, ME = "u-guest", "u-me"
KEY = "ssh-ed25519 AAAAGUESTKEY"
AK = os.path.join(os.environ["CLAUDE_SSH_DIR"], "authorized_keys")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.stop_desk = mock.Mock()
        for p in (mock.patch.object(devdisco, "my_uid", lambda: ME), mock.patch.object(rdesk, "stop_host", self.stop_desk),
                  mock.patch.object(rdesk, "host_status", lambda: {}),
                  mock.patch.object(sharetunnel.ShareTunnel, "start", lambda *a, **k: None), mock.patch.object(sharetunnel.ShareTunnel, "stop", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        settings.set("share_lan_enabled", False)
        for f in (AK, sshserver._members_path()):
            if os.path.exists(f):
                os.remove(f)
        self.srv = sshserver.ShareServer()
        self.asked = []
        self.srv.on_ask = self.asked.append
        self.assertTrue(self.srv.start()["ok"])
        self.addCleanup(self.srv.stop)

    def approve(self):
        self.srv._pending["r"] = {"id": "r", "uid": GUEST, "username": "guest", "name": "G", "avatar": "", "since": 0, "expires": 0, "ev": mock.Mock(), "decision": None}
        return self.srv.respond("r", True)

    def user(self):
        return next((u for u in self.srv.info()["approved"] if u["uid"] == GUEST), None)


class Rules(Base):
    def test_off_until_opened(self):
        i = self.srv.info()
        self.assertTrue(i["on"])                               # 服务常开，给自己账号的设备用
        self.assertEqual((i["sharing"], i["temp_pw"]), (False, ""))
        self.assertFalse(self.srv._temp_pw_ok(""))
        i = self.srv.open_share()
        self.assertTrue(i["sharing"])
        self.assertRegex(i["temp_pw"], r"^\d{6}$")

    def test_opening_again_changes_nothing(self):
        self.assertEqual(self.srv.open_share()["temp_pw"], self.srv.open_share()["temp_pw"])

    def test_own_key_added_while_sharing_survives(self):
        self.srv.open_share()                                  # 共享可以开好几天，这期间用户自己加的公钥不能被当成临时的删掉
        with open(AK, "w") as f:
            f.write("ssh-ed25519 AAAAMYOWN me@pc\n")
        self.approve()
        self.srv.revoke(GUEST)
        self.srv.close_share()
        with open(AK) as f:
            self.assertIn("AAAAMYOWN", f.read())

    def test_keys_added_by_guests_go_when_the_last_one_leaves(self):
        self.srv.open_share()
        self.approve()
        with open(AK, "w") as f:
            f.write("ssh-ed25519 AAAASNEAKY x\n")
        self.srv.revoke(GUEST)
        self.assertFalse(os.path.exists(AK))
        self.assertTrue(self.srv.info()["sharing"])

    def test_new_password_next_time(self):
        a = self.srv.open_share()["temp_pw"]
        self.srv.close_share()
        self.assertNotEqual(a, self.srv.open_share()["temp_pw"])

    def test_desktop_password_changes_even_with_other_guests(self):
        self.srv.open_share()
        self.approve()
        self.srv._approved[GUEST]["desk"] = True
        self.srv.sessions[9] = {"uid": "u-other", "who": "other", "auth_mode": "permanent", "since": 0, "transport": mock.Mock(), "ip": "127.0.0.1", "kinds": {}}
        self.srv.revoke(GUEST)
        self.stop_desk.assert_called()

    def test_guest_without_desktop_does_not_stop_it(self):
        self.srv.open_share()
        self.approve()
        self.srv.revoke(GUEST)
        self.stop_desk.assert_not_called()

    def test_my_own_keys_survive(self):
        with open(AK, "w") as f:
            f.write("ssh-ed25519 AAAAMYOWN me@pc\n")             # 工具箱开着时用户自己加的
        self.srv.open_share()
        self.srv.close_share()
        self.srv.stop()
        with open(AK) as f:
            self.assertIn("AAAAMYOWN", f.read())

    def test_own_device_never_expires_but_not_after_account_change(self):
        self.srv._approve_locked(ME, "me", "me", "", mode="permanent")
        self.srv.open_share()
        self.srv.close_share()
        self.assertTrue(self.srv._grant(ME))
        with mock.patch.object(devdisco, "my_uid", lambda: "u-new"):
            self.assertIsNone(self.srv._grant(ME))

    def test_old_long_term_password_is_gone(self):
        p = os.path.join(TMP, "MajingToolbox", "share_unattended.json")
        with open(p, "w") as f:
            f.write("{}")
        sshserver.ShareServer()
        self.assertFalse(os.path.exists(p))


class Dial(Base):
    def dial(self, user="relay-chk", uid=GUEST, **meta):
        """像中转那样登录：密码 = 中转密钥 + 换行 + 中转核实过的身份。"""
        t = paramiko.Transport(("127.0.0.1", self.srv.port))
        self.addCleanup(t.close)
        t.start_client(timeout=10)
        t.auth_password(user, self.srv._relay_secret + "\n" + json.dumps({"uid": uid, "username": uid[2:], "name": uid, **meta}))
        return t

    def refused(self, *a, **k):
        with self.assertRaises(paramiko.AuthenticationException):
            self.dial(*a, **k)

    def run_cmd(self, t, cmd):
        ch = t.open_session(timeout=10)
        ch.settimeout(10)
        ch.exec_command(cmd)
        return ch.makefile().read().decode("utf-8", "replace")

    @staticmethod
    def table():
        """{进程号: 父进程号}"""
        if sys.platform == "win32":
            out = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process | % { \"$($_.ProcessId) $($_.ParentProcessId)\" }"], capture_output=True, text=True, timeout=30).stdout
        else:
            out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=30).stdout
        return {int(a): int(b) for a, b in (x.split() for x in out.splitlines() if len(x.split()) == 2)}

    def children(self, pid):
        return [a for a, b in self.table().items() if b == pid]

    def alive(self, pids):
        return set(pids) & set(self.table())

    def until(self, cond, secs=12):
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False


    def enter(self, uid=GUEST):
        """用眼下的密码连进来。"""
        t = self.dial("relay-ask", uid=uid, pw=self.srv._temp_pw)
        self.assertTrue(self.until(lambda: any(v.get("uid") == uid for v in self.srv.sessions.values())))
        return t

    def hour_is_up(self, uid=GUEST):
        self.srv._approved[uid]["until"] = time.time()         # 由后台每秒的检查来收


class Live(Dial):
    def test_closed_means_no_password_no_popup(self):
        self.refused("relay-ask")
        self.refused("relay-ask", pw="")
        self.refused("relay-ask", pw="abcdef")
        self.assertEqual(self.asked, [])
        self.dial(uid=ME)                                      # 自己的设备不用共享

    def wrong(self):
        return "%06d" % ((int(self.srv._temp_pw or 0) + 1) % 1000000)

    def test_guessing_one_account(self):
        pw = self.srv.open_share()["temp_pw"]
        for _ in range(4):
            self.refused("relay-ask", pw=self.wrong())
        self.dial("relay-ask", uid="u-typo", pw=pw)            # 别人不受影响
        self.refused("relay-ask", pw=self.wrong())
        self.refused("relay-ask", pw=self.srv._temp_pw)        # 错满 5 次，之后猜对也不行
        self.srv.close_share()
        self.dial("relay-ask", pw=self.srv.open_share()["temp_pw"])      # 重新共享才清零

    def test_guessing_with_many_accounts(self):
        pw = self.srv.open_share()["temp_pw"]
        guest = self.dial("relay-ask", pw=pw)
        for n in range(20):
            self.assertFalse(self.srv._auth_relay_ask(json.dumps({"uid": "u-%d" % n, "username": "a%d" % n, "pw": self.wrong()}), True, 900 + n))
        i = self.srv.info()
        self.assertEqual((i["sharing"], i["temp_pw"], i["pw_locked"]), (True, "", True))
        self.refused("relay-ask", uid="u-new", pw=pw)
        self.srv._new_pw()
        self.assertEqual(self.srv._temp_pw, "")
        self.assertTrue(guest.is_active())                     # 已经连着的不断
        self.srv.revoke(GUEST)
        self.assertEqual(self.srv.info()["temp_pw"], "")        # 踢人会换密码，但停用了就不能再发新的
        self.srv.close_share()
        self.assertFalse(self.srv.open_share()["pw_locked"])

    def test_each_password_works_once(self):
        a = self.srv.open_share()["temp_pw"]
        self.enter()
        b = self.srv.info()["temp_pw"]
        self.assertRegex(b, r"^\d{6}$")
        self.assertNotEqual(a, b)
        for n in range(12):                                    # 群里好几个人用了同一个旧密码：进不来，但不算试错
            self.refused("relay-ask", uid="u-late%d" % n, pw=a)
        self.assertEqual((self.srv._pw_bad_all, self.srv.info()["temp_pw"]), (0, b))
        self.enter("u-two")
        self.assertNotIn(self.srv.info()["temp_pw"], (a, b))

    def test_one_password_two_people_at_once(self):
        pw = self.srv.open_share()["temp_pw"]
        got = []
        ts = [threading.Thread(target=lambda n=n: got.append(self.srv._auth_relay_ask(json.dumps({"uid": "u-%d" % n, "username": "a%d" % n, "pw": pw}), True, 900 + n))) for n in range(8)]
        for x in ts:
            x.start()
        for x in ts:
            x.join()
        self.assertEqual(sorted(got), [False] * 7 + [True])

    def test_only_the_one_whose_hour_is_up_leaves(self):
        self.srv.open_share()
        t, t2 = self.enter(), self.enter("u-two")
        pw = self.srv._temp_pw
        self.hour_is_up()
        self.assertTrue(self.until(lambda: not t.is_active()))
        time.sleep(1.5)
        self.assertTrue(t2.is_active())
        self.assertEqual((self.srv.info()["sharing"], self.srv._temp_pw), (True, pw))      # 还在共享；没用过的密码可能正要给别人，不换
        self.refused()
        self.enter()                                           # 新密码能再用一小时
        self.assertGreater(self.srv._approved[GUEST]["until"], time.time() + 3500)

    def test_reconnecting_does_not_restart_the_hour_but_a_new_password_does(self):
        old = self.srv.open_share()["temp_pw"]
        self.enter()
        end = self.srv._approved[GUEST]["until"] = time.time() + 600
        self.dial()
        self.dial("relay-ask")
        self.dial("relay-ask", pw=old)
        self.assertEqual(self.srv._approved[GUEST]["until"], end)
        self.dial("relay-ask", pw=self.srv._temp_pw)
        self.assertGreater(self.srv._approved[GUEST]["until"], end + 2000)

    def test_renewed_at_the_last_moment(self):
        self.srv.open_share()
        t = self.enter()
        self.srv.revoke(GUEST, temp_only=True, expired=True)
        time.sleep(1.2)
        self.assertTrue(t.is_active())

    def test_everything_of_theirs_stops_when_the_hour_is_up(self):
        pw = self.srv.open_share()["temp_pw"]
        t, mine = self.enter(), self.dial(uid=ME)
        self.assertEqual(json.loads(self.run_cmd(t, "__MAJING_SHARE_MODE__"))["auth_mode"], "temp")
        self.assertIn("hi", self.run_cmd(t, "echo hi"))
        ch = t.open_session(timeout=10)
        ch.settimeout(10)
        # 60 秒才完的命令，由外层 shell 再带一个子进程；第一行输出出来才算真的跑起来了
        ch.exec_command("echo up& ping -n 60 127.0.0.1 & echo done" if sys.platform == "win32" else "echo up; sleep 60; echo done")
        self.assertIn(b"up", ch.recv(100))
        self.assertTrue(self.until(lambda: self.srv._procs.get(GUEST)))
        time.sleep(1)
        p = next(iter(self.srv._procs[GUEST]))
        self.assertIsNone(p.poll())                            # 到点之前一直在跑
        kids = self.children(p.pid)
        self.assertTrue(kids)
        self.hour_is_up()
        self.assertTrue(self.until(lambda: not t.is_active()))
        self.assertTrue(self.until(lambda: p.poll() is not None))
        self.assertTrue(self.until(lambda: not self.children(p.pid) and not self.alive(kids)))
        self.srv.close_share()
        self.assertTrue(mine.is_active())
        self.refused()
        self.refused("relay-ask", pw=pw)
        self.srv.open_share()                                  # 再开一次也不认上次的密码和授权
        self.refused()
        self.refused("relay-ask", pw=pw)

    def test_reconnect_within_the_hour(self):
        pw = self.srv.open_share()["temp_pw"]
        self.dial("relay-ask", pw=pw).close()
        self.assertTrue(self.until(lambda: not self.srv.sessions))
        self.dial("relay-ask")                                 # 掉线重连不用再要密码，也不弹窗
        self.dial()
        self.assertEqual(self.asked, [])

    def test_revoke_one(self):
        pw = self.srv.open_share()["temp_pw"]
        t, t2 = self.enter(), self.enter("u-two")
        now = self.srv._temp_pw
        self.srv.revoke(GUEST)
        self.assertTrue(self.until(lambda: not t.is_active()))
        self.refused("relay-ask", pw=pw)
        self.refused("relay-ask", pw=now)                      # 眼下这个他可能也看到了，一起换掉
        self.assertTrue(t2.is_active())

    def test_guest_key_does_not_stay_in_authorized_keys(self):
        with open(AK, "w") as f:
            f.write("ssh-ed25519 AAAAMYOWN me@pc\n")
        self.srv.open_share()
        self.approve()
        with open(AK, "a") as f:
            f.write(KEY + " guest\n")
        self.dial("relay-key+guest", key=KEY)
        with open(AK) as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAMYOWN me@pc\n")
        self.dial("relay-key+guest", key=KEY)                  # 共享期间照样免密
        self.srv.close_share()
        self.refused("relay-key+guest", key=KEY)


class Members(Dial):
    """加成长期成员的人：不用共享、不用密码也能连，重启还在，移除后马上断。"""

    def join(self):
        pw = self.srv.open_share()["temp_pw"]
        t = self.dial("relay-ask", pw=pw)
        self.assertTrue(self.until(lambda: self.srv.sessions))
        self.assertTrue(self.srv.add_member(GUEST)["ok"])
        return t, pw

    def test_only_people_who_got_in(self):
        self.assertFalse(self.srv.add_member(GUEST)["ok"])
        self.srv.open_share()
        self.assertFalse(self.srv.add_member(GUEST)["ok"])
        self.assertFalse(self.srv.add_member("")["ok"])
        self.assertFalse(self.srv.add_member(ME)["ok"])
        self.assertFalse(os.path.exists(sshserver._members_path()))

    def test_stays_when_the_hour_is_up(self):
        t, pw = self.join()
        t2 = self.enter("u-two")
        self.hour_is_up("u-two")
        self.assertTrue(self.until(lambda: not t2.is_active()))
        self.srv.close_share()
        time.sleep(1.5)
        self.assertTrue(t.is_active())
        self.assertIn("hi", self.run_cmd(t, "echo hi"))
        self.dial()                                            # 没在共享也能连，不弹窗
        self.dial("relay-ask")
        self.refused(uid="u-two")
        self.assertEqual(self.asked, [])
        self.assertTrue(self.user()["member"])

    def test_survives_restart_and_wrong_password(self):
        self.join()
        self.srv.stop()
        self.srv = sshserver.ShareServer()
        self.assertTrue(self.srv.start()["ok"])
        self.addCleanup(self.srv.stop)
        self.dial()
        self.dial("relay-ask", pw="000000")                    # 连接框里还填着旧密码也不挡
        self.srv.open_share()
        self.dial("relay-ask", pw="000000")
        self.assertEqual(self.srv._pw_bad_all, 0)

    def test_remove(self):
        t, _ = self.join()
        self.srv._approved[GUEST]["desk"] = True
        self.srv.close_share()
        self.stop_desk.assert_not_called()                     # 别人的共享到点，不动成员的桌面
        self.assertTrue(self.srv.revoke(GUEST)["ok"])
        self.stop_desk.assert_called()                         # 他拿到过桌面密码，要换
        self.assertTrue(self.until(lambda: not t.is_active()))
        self.refused()
        self.assertEqual(sshserver._load_members(), {})

    def test_remove_that_cannot_be_saved_is_reported(self):
        self.join()
        with mock.patch.object(sshserver, "_save_members", side_effect=OSError("满了")):
            self.assertFalse(self.srv.revoke(GUEST)["ok"])
        self.assertTrue(self.user())

    def test_leaving_or_closing_does_not_drop_membership(self):
        t, _ = self.join()
        self.run_cmd(t, "__MAJING_SHARE_DISCONNECT__ {}")
        self.srv.revoke(GUEST, temp_only=True)
        self.assertIn(GUEST, sshserver._load_members())

    def test_keys(self):
        with open(AK, "w") as f:
            f.write("ssh-ed25519 AAAAMYOWN me@pc\n")
        self.join()
        self.srv.close_share()
        self.dial("relay-key+guest", key=KEY)                  # 中转核实过是他账号的钥，不用写进文件
        with open(AK, "a") as f:
            f.write(KEY + " guest\n")                          # 旧版主控还是会往文件里写
        self.dial("relay-key+guest", key=KEY)
        with open(AK) as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAMYOWN me@pc\n")
        self.refused("relay-key+two", uid="u-two", key=KEY)

    def test_no_jumping_through(self):
        t, _ = self.join()
        with self.assertRaises(paramiko.ChannelException):
            t.open_channel("direct-tcpip", ("127.0.0.1", self.srv.port), ("127.0.0.1", 1), timeout=10)

    def test_time_left(self):
        from majing.core import sshconn
        self.srv.open_share()

        def ask(uid):
            t = self.dial("relay-ask", uid=uid, pw=self.srv._temp_pw)
            self.assertTrue(self.until(lambda: any(v.get("uid") == uid for v in self.srv.sessions.values())))
            c = mock.Mock(tb_no_limit=False)
            with mock.patch.object(sshconn, "_run", lambda _c, cmd, timeout=0: (0, self.run_cmd(t, cmd), "")):
                return sshconn.share_until(c, sharetunnel.CFG), sshconn.share_until(c, {"host": "10.0.0.1", "port": 22}), c
        r, lan, c = ask(GUEST)
        self.assertAlmostEqual(r["share_until"], time.time() + 3600, delta=8)
        self.assertEqual((lan, c.tb_no_limit), ({}, False))
        self.srv.add_member(GUEST)
        r, _, c = ask(GUEST)
        self.assertEqual((r, c.tb_no_limit), ({}, True))        # 成员不限时，之后也不再问
        self.assertEqual(ask(ME)[0], {})

    def watch(self, t, gen=None):
        """像主控那样等着“要换密码了”。返回 (通道, 收到的行, 换密码那一刻回话)。"""
        c = mock.Mock()
        c.get_transport = lambda: t
        got, end = [], threading.Event()
        with mock.patch.object(sshshare, "_live_conn", lambda a: c):
            th = threading.Thread(target=sshshare.desk_watch, args=("lab", self.srv._desk_gen if gen is None else gen, lambda: not end.is_set(),
                                                                    lambda: got.append(("swap", self.stop_desk.call_count)) or True, lambda: got.append(("ready", self.stop_desk.call_count))))
            th.start()
            time.sleep(0.5)
        self.addCleanup(end.set)
        return got, th

    def prep(self, t):
        with mock.patch.object(rdesk, "prepare_host", lambda **k: {"ok": True}):
            return json.loads(self.run_cmd(t, "__MAJING_RDESK_PREP__ {}"))

    def test_others_are_told_before_and_after_the_desktop_restarts(self):
        self.srv.open_share()
        t = self.enter()
        t2, mine = self.enter("u-two"), self.dial(uid=ME)
        for x in (t, t2, mine):
            self.assertEqual(self.prep(x)["desk_swap"], self.srv._desk_gen)
        (g1, _a), (g2, b), (g3, c) = self.watch(t), self.watch(t2), self.watch(mine)
        self.hour_is_up()
        self.assertTrue(self.until(lambda: not b.is_alive() and not c.is_alive()))
        self.assertEqual((g2, g3), ([("swap", 0), ("ready", 1)],) * 2)      # 先通知，再停，停完才叫回来
        self.assertEqual(g1, [])                               # 到点的那个人收不到
        self.assertTrue(t2.is_active() and mine.is_active())
        self.assertTrue(self.until(lambda: not t.is_active()))    # 这头隔一会儿才知道断了
        self.refused()                                         # 也连不回来，拿不到新密码
        self.assertTrue(self.until(lambda: not self.srv._desk_watch))

    def test_old_password_holders_do_not_restart_it_twice(self):
        t, _pw = self.join()
        t2 = self.enter("u-two")
        self.prep(t), self.prep(t2)
        self.srv.revoke(GUEST)
        self.srv.revoke("u-two")
        self.assertEqual(self.stop_desk.call_count, 1)
        t3 = self.enter("u-three")
        self.prep(t3)                                          # 换过之后又拿了新密码的，走时照样要停
        self.srv.revoke("u-three")
        self.assertEqual(self.stop_desk.call_count, 2)

    def test_missed_the_notice_while_offline(self):
        t, _pw = self.join()
        gen = self.prep(t)["desk_swap"]
        self.srv._swap_desk("u-x")
        got, th = self.watch(t, gen)
        self.assertTrue(self.until(lambda: not th.is_alive()))
        self.assertEqual([x[0] for x in got], ["swap", "ready"])

    def test_silent_watcher_does_not_hold_it_up(self):
        t, _pw = self.join()
        ch = t.open_session(timeout=10)
        ch.exec_command("__MAJING_DESK_WATCH__ %d" % self.srv._desk_gen)
        self.assertTrue(self.until(lambda: self.srv._desk_watch))
        t0 = time.time()
        self.srv._swap_desk("u-x")
        self.assertLess(time.time() - t0, 2)
        self.stop_desk.assert_called()

    def test_who_is_on_the_desktop(self):
        def prep(t):
            return json.loads(self.run_cmd(t, "__MAJING_RDESK_PREP__ {}"))
        t, pw = self.join()
        t2 = self.enter("u-two")
        with mock.patch.object(rdesk, "prepare_host", lambda **k: {"ok": True}), mock.patch.object(rdesk, "_host_alive", lambda: True), \
                mock.patch.object(rdesk, "_CM_PIDS", {1}):
            self.assertEqual(prep(t)["desk_users"], [])
            self.assertEqual(prep(t2)["desk_users"], [GUEST])
            self.assertEqual(set(self.srv.info()["desk_uids"]), {GUEST, "u-two"})
            t.open_session(timeout=10).exec_command("__MAJING_DESK_BYE__")
            self.assertTrue(self.until(lambda: self.srv.info()["desk_uids"] == ["u-two"]))
            t2.close()                                         # 没来得及说就断了
            self.srv._desk["u-two"]["ts"] -= 60
            self.assertTrue(self.until(lambda: self.srv.info()["desk_uids"] == []))


if __name__ == "__main__":
    unittest.main()
