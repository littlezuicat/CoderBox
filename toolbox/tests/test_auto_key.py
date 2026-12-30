# -*- coding: utf-8 -*-
"""配过通用密钥的主机换了机器（新机器上没有公钥）：用密码连上后要自动补配；用户自己的私钥不碰。"""
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import sftpstub
import paramiko
from majing.apis import hosts as hosts_api
from majing.core import sshconf, sshconn, sshhosts, sshkeys


class Machine:
    """一台假服务器：认密码 pw，公钥只认写进 authorized 里的。"""

    def __init__(self):
        self.authorized, self.conns, self.keep = set(), 0, []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        me = self

        class Auth(paramiko.ServerInterface):
            def check_auth_password(self, u, p):
                return paramiko.AUTH_SUCCESSFUL if p == "pw" else paramiko.AUTH_FAILED

            def check_auth_publickey(self, u, key):
                return paramiko.AUTH_SUCCESSFUL if key.get_base64() in me.authorized else paramiko.AUTH_FAILED

            def get_allowed_auths(self, u):
                return "publickey,password"

            def check_channel_request(self, kind, chanid):
                return paramiko.OPEN_SUCCEEDED

        while True:
            try:
                s, _ = self.sock.accept()
            except OSError:
                return
            self.conns += 1
            t = paramiko.Transport(s)
            t.add_server_key(sftpstub._KEY)
            t.start_server(event=threading.Event(), server=Auth())
            self.keep += [s, t]

    def close(self):
        self.sock.close()
        for x in self.keep:
            x.close()


class AutoKey(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        # 写进配置的是 ~/.ssh/通用密钥，所以家目录也要一起换掉
        p = mock.patch.dict(os.environ, {"HOME": d, "USERPROFILE": d, "CLAUDE_SSH_DIR": os.path.join(d, ".ssh"), "APPDATA": os.path.join(d, "data")})
        p.start()
        self.addCleanup(p.stop)
        for name, val in (("detect_os", lambda c: "Linux"), ("_install_pub", self.install)):
            q = mock.patch.object(sshkeys, name, val)
            q.start()
            self.addCleanup(q.stop)
        self.api = hosts_api.HostsApi.__new__(hosts_api.HostsApi)
        self.api._key_auto, self.api._key_lock, self.events = {}, threading.Lock(), []
        self.api._emit = lambda t, d: self.events.append(t)
        self.api._thread = lambda f, *a: f(*a)
        self.machine = self.serve()

    def serve(self):
        m = Machine()
        self.addCleanup(m.close)
        return m

    def install(self, c, pub, os_name):
        self.machine.authorized.add(pub.split()[1])

    def save(self, **kw):
        sshconf.save_host({"alias": "gpu", "host": "127.0.0.1", "port": self.machine.port, "user": "u", "password": "pw", **kw},
                          "gpu" if sshconf.list_hosts() else None)

    def connect(self):
        """和界面一样：连一次，把实际用的认证方式交给自动配钥。"""
        c, via = sshconn.connect(sshconn._params("gpu"), timeout=5)
        c.close()
        self.api._maybe_auto_key("gpu", via)
        return via

    def test_new_machine_gets_the_key_again(self):
        self.save()
        self.assertEqual(self.connect(), "password")
        ident = sshconf.list_hosts()[0]["identity"]
        self.assertTrue(sshconf.list_hosts()[0]["common_key"])
        self.assertEqual(self.connect(), "key")
        old, self.machine = self.machine, self.serve()                    # 换了端口后面的那台机器
        self.save(identity=ident)
        self.assertEqual(self.connect(), "password")
        self.assertEqual(self.connect(), "key")
        self.assertEqual(sshconf.list_hosts()[0]["identity"], ident)
        self.assertTrue(old.authorized and self.machine.authorized)

    def test_no_repeat_while_old_connection_still_says_password(self):
        self.save()
        self.connect()
        n = self.machine.conns
        for _ in range(3):
            self.api._maybe_auto_key("gpu", "password")
            self.api._maybe_auto_key("gpu", "key")
        self.assertEqual(self.machine.conns, n)

    def test_own_key_is_left_alone(self):
        own = os.path.join(sshconf.ssh_dir(), "mine")
        os.makedirs(sshconf.ssh_dir(), exist_ok=True)
        paramiko.RSAKey.generate(2048).write_private_key_file(own)
        self.save(identity=own)
        self.assertEqual(self.connect(), "password")
        self.assertEqual(self.machine.conns, 1)
        self.assertFalse(self.machine.authorized)
        self.assertEqual(sshhosts.setup_key_for("gpu"), {"ok": True, "key_added": False})


if __name__ == "__main__":
    unittest.main()
