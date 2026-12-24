# -*- coding: utf-8 -*-
"""走公网中转时，同一条连接上同时开几条通道（跑命令、列目录、开终端）都要成功；一条通道出错不能连累整条连接。"""
import importlib.util
import os
import socket
import threading
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import paramiko
from majing.core import sshconn, sshpool, sshserver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("tb_relay", os.path.join(ROOT, "deploy", "share-relay", "relay.py"))
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)
KEY = paramiko.ECDSAKey.generate()


class _Device(paramiko.ServerInterface):
    """被控端：每条命令慢 50 毫秒才答应。"""

    def check_auth_password(self, u, p):
        return paramiko.AUTH_SUCCESSFUL

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_exec_request(self, ch, cmd):
        time.sleep(0.05)

        def run():                                               # 命令立刻就做完：结果不能抢在“已接受”前面到
            ch.sendall(b"ok " + cmd)
            ch.send_exit_status(0)
            ch.close()
        ch.get_transport().after_reply(run)
        return True


class _Visitor(relay.Iface):
    up = None

    def get_allowed_auths(self, u):
        return "password"

    def check_auth_password(self, u, p):
        self.role, self.up_tr = "visitor", _Visitor.up
        return paramiko.AUTH_SUCCESSFUL


def _old_loop(iface, t):
    """2026-12-24 以前的中转：取出来的通道只留到下一条来为止。"""
    while t.is_active():
        chan = t.accept(1)
        if chan is None:
            continue


def _client(port):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect("127.0.0.1", port, "u", "p", allow_agent=False, look_for_keys=False, timeout=5)
    return c


class RelayTest(unittest.TestCase):
    def setUp(self):
        dev = socket.create_server(("127.0.0.1", 0))
        front = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(dev.close)
        self.addCleanup(front.close)
        self.kept = []

        def device():
            s, _ = dev.accept()
            t = sshserver._Transport(s)
            t.add_server_key(KEY)
            t.start_server(server=_Device())
            self.kept.append(t)
            while t.is_active():
                self.kept.append(t.accept(1))
        threading.Thread(target=device, daemon=True).start()
        up = _client(dev.getsockname()[1])
        self.addCleanup(up.close)
        _Visitor.up = up.get_transport()

        def serve():
            s, a = front.accept()
            relay.serve(s, a, KEY)
        for p in (mock.patch.object(relay, "Iface", _Visitor),):
            p.start()
            self.addCleanup(p.stop)
        threading.Thread(target=serve, daemon=True).start()
        self.port = front.getsockname()[1]

    def _many(self, c, n=8):
        out = [None] * n

        def ex(i):
            try:
                out[i] = c.exec_command("c%d" % i, timeout=10)[1].read().decode()
            except Exception as e:                               # noqa: BLE001
                out[i] = repr(e)
        ts = [threading.Thread(target=ex, args=(i,), daemon=True) for i in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(15)
        return out

    WANT = ["ok c%d" % i for i in range(8)]

    def test_new_relay(self):
        c = _client(self.port)
        self.addCleanup(c.close)
        self.assertEqual(self._many(c), self.WANT)

    def test_new_toolbox_on_old_relay(self):
        with mock.patch.object(relay, "_direct_loop", _old_loop):
            c = _client(self.port)
            self.addCleanup(c.close)
            sshconn._one_by_one(c.get_transport())
            self.assertEqual(self._many(c), self.WANT)

    def test_unused_channel_does_not_block(self):
        c = _client(self.port)
        self.addCleanup(c.close)
        t = c.get_transport()
        sshconn._one_by_one(t)
        t.open_session().close()                                 # 开了没用就关
        t0 = time.time()
        self.assertEqual(self._many(c, 1), self.WANT[:1])
        self.assertLess(time.time() - t0, 3)


class SoftDropTest(unittest.TestCase):
    def _drop(self, active, soft):
        c = mock.Mock()
        c.get_transport.return_value.is_active.return_value = active
        with mock.patch.dict(sshpool._EXEC, {"a": c}, clear=True), mock.patch.object(sshpool, "_retire") as retire:
            sshpool.drop_exec("a", soft=soft)
            self.assertNotIn("a", sshpool._EXEC)                 # 之后的操作都用新连接
        return c.close.called, retire.called

    def test_live_connection_is_retired(self):
        self.assertEqual(self._drop(True, True), (False, True))

    def test_dead_or_forced_is_closed(self):
        self.assertEqual(self._drop(False, True), (True, False))
        self.assertEqual(self._drop(True, False), (True, False))


if __name__ == "__main__":
    unittest.main()
