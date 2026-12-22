# -*- coding: utf-8 -*-
"""密码输错时不能反复去登，改对后要马上连上。用真的 SSH 协议连本机的假服务器，它和 fail2ban 一样：错太多次就不理人。"""
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import sftpstub
import paramiko
from majing.core import sshconn, sshfs, sshhosts, sshpool, sshterm


class Server:
    def __init__(self, password="right", ban_after=99, delay=0.0):
        self.password, self.ban_after, self.delay = password, ban_after, delay
        self.fails = self.conns = 0
        self.keep = []
        self.root = tempfile.mkdtemp()
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        me = self

        class Auth(paramiko.ServerInterface):
            def check_auth_password(self, u, p):
                time.sleep(me.delay)
                if p == me.password:
                    return paramiko.AUTH_SUCCESSFUL
                me.fails += 1
                return paramiko.AUTH_FAILED

            def get_allowed_auths(self, u):
                return "password"

            def check_channel_request(self, kind, chanid):
                return paramiko.OPEN_SUCCEEDED

        while True:
            try:
                s, _ = self.sock.accept()
            except OSError:
                return
            self.conns += 1
            self.keep.append(s)
            if self.fails >= self.ban_after:
                continue                                         # 被挡住：连上了也不说话
            t = paramiko.Transport(s)
            t.add_server_key(sftpstub._KEY)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, sftpstub._iface(sftpstub.Remote(self.root), t))
            t.start_server(event=threading.Event(), server=Auth())
            self.keep.append(t)

    def close(self):
        self.sock.close()
        for x in self.keep:
            x.close()


class LoginTest(unittest.TestCase):
    def serve(self, **kw):
        s = Server(**kw)
        self.addCleanup(s.close)
        self.params = {"alias": "h", "host": "127.0.0.1", "port": s.port, "user": "u", "password": "wrong"}
        return s

    def setUp(self):
        kh = os.path.join(tempfile.mkdtemp(), "known_hosts")
        connect = sshconn.connect
        for name, val in (("_params", lambda a: dict(self.params)), ("_known_hosts", lambda: kh), ("_key_candidates", lambda p: []),
                          ("_put_status", lambda *a: None), ("connect", lambda p, timeout=2, **k: connect(p, 2, **k))):
            old = getattr(sshhosts, name)
            setattr(sshhosts, name, val)
            self.addCleanup(setattr, sshhosts, name, old)
        for d in (sshconn._REFUSED, sshconn._REFUSALS, sshconn._LOGIN_LOCKS, sshconn._GOOD, sshpool._POOL, sshpool._EXEC):
            d.clear()

    def test_wrong_password_logs_in_once(self):
        """打开一台密码不对的主机：文件栏、终端、检测同时来，也只真的登一次。"""
        s = self.serve(delay=0.3)
        out = {}
        jobs = {"ls": lambda: sshfs.fs_list("h"), "term": lambda: sshterm.term_open("h", 80, 24, None, None), "check": lambda: sshconn.check("h")}
        ths = [threading.Thread(target=lambda k=k, f=f: out.__setitem__(k, f())) for k, f in jobs.items()]
        [t.start() for t in ths]
        [t.join(20) for t in ths]
        self.assertEqual({k: v["ok"] for k, v in out.items()}, {"ls": False, "term": False, "check": False})
        self.assertTrue(all("认证失败" in v["error"] for v in out.values()), out)
        self.assertTrue(out["ls"]["stop"] and out["term"]["stop"])
        self.assertEqual(s.fails, 1)

    def test_right_password_works_at_once(self):
        s = self.serve()
        self.assertFalse(sshfs.fs_list("h")["ok"])
        self.params["password"] = "right"
        sshpool.host_changed("h")
        self.assertTrue(sshfs.fs_list("h")["ok"])
        self.assertEqual(s.fails, 1)

    def test_new_password_does_not_wait_for_old_attempt(self):
        """旧密码那次还没有结果（服务器故意拖着），改好密码后不用等它。"""
        s = self.serve(delay=3)
        old = threading.Thread(target=sshfs.fs_list, args=("h",))
        old.start()
        time.sleep(0.5)
        s.delay = 0
        self.params["password"] = "right"
        sshpool.host_changed("h")
        t0 = time.time()
        self.assertTrue(sshfs.fs_list("h")["ok"])
        self.assertLess(time.time() - t0, 1.5)
        old.join(10)
        self.assertTrue(sshfs.fs_list("h")["ok"], "旧的那次收尾不能弄坏新连接")

    def test_server_side_fix_is_noticed(self):
        """密码没改、是在服务器上改对的：过了间隔就会真的再试。"""
        s = self.serve()
        self.assertFalse(sshfs.fs_list("h")["ok"])
        s.password = "wrong"
        with mock.patch.object(sshconn, "REFUSED_GAP", 0):
            self.assertTrue(sshfs.fs_list("h")["ok"])

    def test_blocked_is_explained_and_fast(self):
        s = self.serve(ban_after=4)
        for i in range(4):
            self.params["password"] = "wrong%d" % i
            sshfs.fs_list("h")
        self.params["password"] = "right"
        n, t0 = s.conns, time.time()
        r = sshfs.fs_list("h")
        self.assertIn("挡住", r["error"])
        self.assertTrue(r["stop"])
        self.assertLess(time.time() - t0, 12)
        self.assertLessEqual(s.conns - n, 3)

    def test_parallel_after_success(self):
        """登录成功过的主机可以同时开多条，不排队。"""
        self.serve(password="wrong", delay=0.6)
        sshconn.connect(sshconn._params("h"))[0].close()
        t0 = time.time()
        ths = [threading.Thread(target=lambda: sshconn.connect(sshconn._params("h"))[0].close()) for _ in range(4)]
        [t.start() for t in ths]
        [t.join(20) for t in ths]
        self.assertLess(time.time() - t0, 1.8)


if __name__ == "__main__":
    unittest.main()
