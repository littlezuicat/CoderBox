# -*- coding: utf-8 -*-
"""测试用的假 SFTP 服务器：真的走 paramiko 协议，只是两头用 socketpair 接在同一个进程里，可以按需要制造磁盘满、断线、没有某个扩展。"""
import atexit
import contextlib
import logging
import os
import shutil
import socket
import sys
import tempfile
import threading

# 没自己指定的，一律用临时的 ssh 目录：漏一次就会改到用户真实的 ~/.ssh/config（2026-12-24 出过，卸载测试改的）
if not os.environ.get("CLAUDE_SSH_DIR"):
    _D = tempfile.mkdtemp(prefix="mjtest_ssh_")
    os.environ["CLAUDE_SSH_DIR"] = _D
    atexit.register(shutil.rmtree, _D, True)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
import paramiko  # noqa: E402
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface  # noqa: E402

logging.getLogger("paramiko").setLevel(logging.CRITICAL)
_KEY = paramiko.ECDSAKey.generate()


class Remote:
    """一台假主机：root 是它的根目录。disk_left 剩余字节（None 不限）；cut_after 写到多少字节就断线（只断一次）。"""

    def __init__(self, root):
        self.root = root
        self.disk_left = None
        self.cut_after = None
        self.posix_rename = True
        self.rename_ok = True
        self.can_create = True
        self.chmods, self.connects, self.server = [], 0, None

    def real(self, p):
        return os.path.join(self.root, p.lstrip("/").replace("/", os.sep))

    def client(self):
        a, b = socket.socketpair()
        srv = paramiko.Transport(a)
        srv.add_server_key(_KEY)
        srv.set_subsystem_handler("sftp", SFTPServer, _iface(self, srv))
        srv.start_server(event=threading.Event(), server=_Auth())
        self.server = srv
        self.connects += 1
        c = paramiko.Transport(b)
        c.connect(username="u", password="p")
        return c, paramiko.SFTPClient.from_transport(c)

    @contextlib.contextmanager
    def lease(self, alias):
        c, sftp = self.client()
        try:
            yield c, sftp
        finally:
            c.close()


class _Auth(paramiko.ServerInterface):
    def check_auth_password(self, u, p):
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, u):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED


def _iface(r, srv):
    cut = []                             # 这条连接断过没有：断开后还排着队的写请求不能把下一条连接的断线用掉

    def err(e):
        return SFTPServer.convert_errno(e.errno or 1)

    class Handle(SFTPHandle):
        def write(self, off, data):
            if cut:
                return paramiko.SFTP_FAILURE
            if r.cut_after is not None and off + len(data) > r.cut_after:
                r.cut_after = None
                cut.append(1)
                srv.close()
                return paramiko.SFTP_FAILURE
            if r.disk_left is not None:
                if len(data) > r.disk_left:
                    return paramiko.SFTP_FAILURE
                r.disk_left -= len(data)
            self.writefile.seek(off)
            self.writefile.write(data)
            self.writefile.flush()
            return paramiko.SFTP_OK

    class Iface(SFTPServerInterface):
        def stat(self, p):
            try:
                return SFTPAttributes.from_stat(os.stat(r.real(p)))
            except OSError as e:
                return err(e)
        lstat = stat

        def list_folder(self, p):
            out = []
            for n in os.listdir(r.real(p)):
                a = SFTPAttributes.from_stat(os.stat(os.path.join(r.real(p), n)))
                a.filename = n
                out.append(a)
            return out

        def open(self, p, flags, attr):
            f = r.real(p)
            if not os.path.exists(f) and (flags & os.O_CREAT) and not r.can_create:
                return paramiko.SFTP_PERMISSION_DENIED
            try:
                fo = open(f, "wb" if flags & os.O_TRUNC else "rb")
            except OSError as e:
                return err(e)
            h = Handle(flags)
            h.readfile = h.writefile = fo
            return h

        def mkdir(self, p, attr):
            try:
                os.mkdir(r.real(p))
                return paramiko.SFTP_OK
            except FileExistsError:                               # OpenSSH 也只回一句 Failure
                return paramiko.SFTP_FAILURE
            except OSError as e:
                return err(e)

        def remove(self, p):
            try:
                os.remove(r.real(p))
                return paramiko.SFTP_OK
            except OSError as e:
                return err(e)

        def _mv(self, a, b):
            if not r.rename_ok:
                return paramiko.SFTP_FAILURE
            try:
                os.replace(r.real(a), r.real(b))
                return paramiko.SFTP_OK
            except OSError as e:
                return err(e)

        def posix_rename(self, a, b):
            return self._mv(a, b) if r.posix_rename else paramiko.SFTP_OP_UNSUPPORTED

        def rename(self, a, b):
            return paramiko.SFTP_FAILURE if os.path.exists(r.real(b)) else self._mv(a, b)

        def chattr(self, p, attr):
            r.chmods.append((p, attr.st_mode))
            return paramiko.SFTP_OK
    return Iface
