# -*- coding: utf-8 -*-
"""外面的 ssh（VS Code、终端）连共享设备：配置怎么换、换回，转接程序能不能从局域网搬对字节。"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import sharelan, sharetunnel, sshconf

EXE = os.path.join(os.path.dirname(os.path.abspath(sshconf.__file__)), "..", "bin", sshconf.LINK_NAME)


@unittest.skipUnless(sys.platform == "win32", "只有 Windows 有")
class LinkTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mj link ")          # 路径带空格
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "ssh"))
        env = {"APPDATA": self.d, "LOCALAPPDATA": self.d, "CLAUDE_SSH_DIR": os.path.join(self.d, "ssh")}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(sshconf, "_LINK", "")):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = os.path.join(self.d, "ssh", "config")

    def text(self):
        with open(self.cfg, encoding="utf-8") as f:
            return f.read()

    def save(self, alias):
        sshconf.save_host({"alias": alias, "user": "123456789", "identity": "~/.ssh/k", "addrs": [
            {"host": sharetunnel.CFG["host"], "port": sharetunnel.CFG["port"]}]})

    def test_switch_and_back(self):
        mine = "Host other\n    HostName 1.2.3.4\n    ProxyCommand nc %h %p\n\n"
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write(mine)
        self.save("a")
        before = self.text()
        self.assertIn("_dial@%h", before)
        sshconf.setup_link()
        self.assertTrue(self.text().startswith(mine))         # 用户自己写的不动
        self.assertNotIn("_dial@%h", self.text())
        self.save("b")
        self.assertEqual(self.text().count(sshconf.LINK_NAME), 2)
        got = subprocess.run(["ssh", "-F", self.cfg, "-G", "a"], capture_output=True, text=True).stdout
        self.assertIn('%s/MajingToolbox/ssh/%s" ~/.ssh/k %%r %%h %%p' % (self.d.replace("\\", "/"), sshconf.LINK_NAME), got)
        t = os.path.getmtime(self.cfg)
        sshconf.setup_link()                                  # 没变化就不重写
        self.assertEqual(os.path.getmtime(self.cfg), t)
        sshconf.drop_link()
        self.assertTrue(self.text().startswith(before))

    def test_replaced_while_running(self):
        sshconf.setup_link()
        exe = sshconf._LINK
        other = os.path.join(self.d, "new.exe")
        with open(EXE, "rb") as f, open(other, "wb") as g:
            g.write(f.read() + b"x")
        with open(exe, "rb"):
            pass
        env = {**os.environ, "MAJING_LAN_DISCOVER_PORT": "9", "PATH": self.d}
        p = subprocess.Popen([exe, "k", "123456789", "x", "1"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        sshconf.setup_link(other)
        self.assertEqual(os.path.getsize(exe), os.path.getsize(other))
        p.communicate(timeout=15)

    def _run(self, known, lose=0):
        """假的共享设备：先说 SSH-，然后把收到的原样送回。"""
        lis = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(lis.close)
        port = lis.getsockname()[1]
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(udp.close)
        udp.bind(("0.0.0.0", 0))

        lost = []

        def answer():
            while True:
                try:
                    d, a = udp.recvfrom(512)
                except ConnectionResetError:
                    continue
                except OSError:
                    return
                if len(lost) < lose:
                    lost.append(d)
                    continue
                q = json.loads(d[len(sharelan.MAGIC_REQ):])
                udp.sendto(sharelan.MAGIC_RSP + json.dumps({"c": q["c"], "n": q["n"], "p": port, "ips": ["127.0.0.1"]}).encode(), a)

        def echo():
            while True:
                try:
                    c, _ = lis.accept()
                except OSError:
                    return
                c.sendall(b"SSH-2.0-x\r\n")
                while True:
                    d = c.recv(65536)
                    if not d:
                        break
                    c.sendall(d)
                c.close()
        for f in (answer, echo) if not known else (echo,):
            threading.Thread(target=f, daemon=True).start()
        if known:
            sharelan._note_addr("987654321", "10.0.0.9", 5)
            sharelan._note_addr("123456789", "127.0.0.1", port)
        data = os.urandom(3 << 20)
        env = {**os.environ, "MAJING_LAN_DISCOVER_PORT": str(udp.getsockname()[1])}
        r = subprocess.run([EXE, "k", "123456789", "127.0.0.1", "1"], input=data, capture_output=True, env=env, timeout=30)
        self.assertEqual(hashlib.sha256(r.stdout).digest(), hashlib.sha256(b"SSH-2.0-x\r\n" + data).digest())

    def test_found_by_asking(self):
        self._run(False)

    def test_lost_packets(self):
        self._run(False, lose=6)                              # WiFi 丢了头几个包：会再问

    def test_last_known_address(self):
        self._run(True)


if __name__ == "__main__":
    unittest.main()
