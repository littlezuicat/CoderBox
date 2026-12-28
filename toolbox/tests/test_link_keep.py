# -*- coding: utf-8 -*-
"""共用的长连接：没权限、不存在不能把它关了（环境、曲线、显卡采样都在用）；真断了只关断掉的那条，并且自己重连再试一次。"""
import threading
import contextlib
import errno
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （顺带把 py 目录加进搜索路径）
import paramiko
from majing.core import sshenv, sshfs, sshfs_base, sshfs_list, sshpool, wandbcurves


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True

    def get_transport(self):
        return None if self.closed else mock.Mock(is_active=lambda: True)


class LinkKeepTest(unittest.TestCase):
    def setUp(self):
        self.c = FakeClient()
        sshpool._POOL["h"] = (self.c, None)
        self.addCleanup(sshpool._POOL.clear)
        self.addCleanup(sshpool._EXEC.clear)

    def ls(self, *errors):
        errs, sftp = list(errors), mock.Mock()

        def listdir(_p):
            if errs:
                e = errs.pop(0)
                if e:
                    raise e
            return []
        sftp.normalize = lambda p: p

        @contextlib.contextmanager
        def lease(_a):
            if "h" not in sshpool._POOL:
                sshpool._POOL["h"] = (FakeClient(), None)
            yield sshpool._POOL["h"][0], sftp
        with mock.patch.object(sshfs_base, "_agent", lambda a: (sshpool._POOL[a][0], None)), mock.patch.object(sshfs_list, "_listdir", lambda _s, p: listdir(p)), mock.patch.object(sshfs_list, "_lease", lease), mock.patch.object(sshfs_list, "_put_status", lambda *a: None):
            return sshfs.fs_list("h", "/x")

    def test_refusal_keeps_link(self):
        for e, text in ((OSError(errno.EACCES, "Permission denied"), "没有权限打开这个目录。"), (OSError(errno.ENOENT, "No such file"), "目录不存在。"), (OSError("Failure"), "读取目录失败：Failure")):
            self.assertEqual(self.ls(e)["error"], text)
            self.assertFalse(self.c.closed, text)
            self.assertIs(sshpool._POOL["h"][0], self.c)

    def test_lost_link_reconnects(self):
        for e in (EOFError(), paramiko.SSHException("Server connection dropped: "), OSError("Socket is closed"), ConnectionResetError(10054, "reset")):
            old, put = sshpool._POOL["h"][0], []
            with mock.patch.object(sshpool, "_retire", lambda c, _s=None: put.append(c)):
                self.assertTrue(self.ls(e)["ok"], repr(e))
            self.assertIsNot(sshpool._POOL["h"][0], old, "要换一条新连接再试")
            self.assertEqual(put, [old], "连接本身还活着：等别的操作做完再关，不能当场掐断")
            self.assertFalse(old.closed)

    def test_retire_waits_for_work(self):
        """换下来的旧连接：还有通道在用就不能关，常开的 SFTP 通道（哪怕已经被回收）不能抵掉它。"""
        from unittest import mock
        from majing.core import sshpool
        ch = lambda closed=False: mock.Mock(closed=closed)      # noqa: E731
        base, busy, free = ch(), ch(), ch()
        t = mock.Mock(_channels={1: busy, 2: free})              # base 已经被回收，不在表里
        c = mock.Mock(_tb_agent=None)
        c.__dict__.update(_tb_free=[mock.Mock(sock=free)])
        c.get_transport.return_value = t
        n, shut = [0], threading.Event()

        def sleep(_):
            n[0] += 1
            if n[0] == 3:
                self.assertFalse(shut.is_set(), "还在用就给关了")
                busy.closed = True
        with mock.patch.object(sshpool.time, "sleep", sleep), mock.patch.object(sshpool, "_close_quiet", lambda x: shut.set()), \
                mock.patch("majing.core.sshagent.of", lambda x: None):
            sshpool._retire(c, mock.Mock(sock=base))
            self.assertTrue(shut.wait(3))
        self.assertGreaterEqual(n[0], 3)

    def test_drop_only_the_dead_one(self):
        sshpool._drop("h", FakeClient())                          # 别的线程已经换上新连接了
        self.assertFalse(self.c.closed)
        sshpool._drop("h", self.c)
        self.assertTrue(self.c.closed)

    def test_steady(self):
        runs = []

        def fn(errs):
            runs.append(1)
            if errs:
                raise errs.pop(0)
            return "ok"
        self.assertEqual(sshpool.steady("h", lambda e=[EOFError()]: fn(e)), "ok")
        self.assertEqual(len(runs), 2)
        for e in (ConnectionError("连不上"), FileNotFoundError("没有"), ValueError("x"), TimeoutError()):                # 不是断线：不重来
            runs.clear()
            with self.assertRaises(type(e)):
                sshpool.steady("h", lambda e=e: fn([e]))
            self.assertEqual(len(runs), 1)

    def test_readable_error(self):
        dead = FakeClient()
        dead.close()
        for call in (lambda: sshenv.env_info("h"), lambda: wandbcurves.list_runs("h", "/x")):
            with mock.patch.object(sshenv, "exec_client", lambda a: dead), mock.patch.object(wandbcurves.sshhosts, "exec_client", lambda a: dead), \
                    mock.patch.object(sshenv, "detect_os", lambda c: "Linux"), mock.patch.object(wandbcurves.sshhosts, "detect_os", lambda c: "Linux"):
                self.assertEqual(call(), {"ok": False, "error": "连接断开了，请再试一次"})


if __name__ == "__main__":
    unittest.main()
