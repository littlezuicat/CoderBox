# -*- coding: utf-8 -*-
"""远控时给对方的 Windows 装工具箱：真跑那段安装脚本，但只落在临时目录里，不碰本机装的工具箱、注册表里的安装记录和计划任务。"""
import base64
import hashlib
import http.server
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from cryptography.hazmat.primitives.asymmetric import ed25519
from majing.core import rdsetup, sshdesk, updater, updatesig

RT = "a" * 16


class Chan:
    """假的 SSH 通道：把命令交给本机 PowerShell 跑。"""
    def __init__(self, env):
        self.env, self.p, self.out, self.err, self.closed = env, None, b"", b"", False

    def settimeout(self, _):
        pass

    def exec_command(self, cmd):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, creationflags=0x08000000)

    def sendall(self, b):
        self.sent = b

    def shutdown_write(self):
        self.out, self.err = self.p.communicate(self.sent, timeout=100)

    def recv_ready(self):
        return bool(self.out)

    def recv_stderr_ready(self):
        return bool(self.err)

    def recv(self, n):
        r, self.out = self.out[:n], self.out[n:]
        return r

    def recv_stderr(self, n):
        r, self.err = self.err[:n], self.err[n:]
        return r

    def exit_status_ready(self):
        return True

    def close(self):
        self.closed = True


@unittest.skipUnless(sys.platform == "win32", "安装脚本是 PowerShell，只在 Windows 上测")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.web, self.home = os.path.join(self.d, "web"), os.path.join(self.d, "对方 home")
        os.makedirs(os.path.join(self.web, "payload"))
        os.makedirs(self.home)
        self.exe = os.urandom(150000)
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("payload.json", '{"version": "2.1.9", "runtime": "%s"}' % RT)
            f.writestr("py/main.py", "x" * 2000)
        self.zip = z.getvalue()
        for n, b in (("MajingToolbox.exe", self.exe), ("payload/payload-2.1.9.zip", self.zip)):
            with open(os.path.join(self.web, n), "wb") as f:
                f.write(b)
        web = self.web

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a):
                super().__init__(*a, directory=web)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.lis = socket.create_server(("127.0.0.1", 0))         # 冒充启动好的工具箱
        self.addCleanup(self.lis.close)
        key = ed25519.Ed25519PrivateKey.generate()
        sign = lambda *a: base64.b64encode(key.sign(updatesig.message(*a))).decode()   # noqa: E731
        sha = lambda b: hashlib.sha256(b).hexdigest()              # noqa: E731
        base = "http://127.0.0.1:%d/" % srv.server_address[1]
        self.info = updater.UpdateInfo("2.1.9", "MajingToolbox.exe", sha(self.exe), len(self.exe), "", base + "MajingToolbox.exe", "2.0.1",
                                       {"file": "payload-2.1.9.zip", "size": len(self.zip), "sha256": sha(self.zip), "runtime": RT, "url": base + "payload/payload-2.1.9.zip",
                                        "sig": sign("payload", "2.1.9", RT, len(self.zip), sha(self.zip))},
                                       RT, sign("exe", "2.0.1", RT, len(self.exe), sha(self.exe)))
        pub = base64.b64encode(key.public_key().public_bytes_raw()).decode()
        for p in (mock.patch.object(updatesig, "PUBKEY", pub), mock.patch.object(updater, "check", lambda cur: self.info),
                  mock.patch.object(rdsetup, "_WIN_SETUP_PS", self.sandbox(rdsetup._WIN_SETUP_PS))):
            p.start()
            self.addCleanup(p.stop)
        self.inst = os.path.join(self.home, "Programs", "ClaudeToolbox")
        self.prog = []

    def sandbox(self, ps):
        """计划任务、快捷方式、注册表换成假的：计划任务“启动”就是写好回环接口文件。"""
        fake = r"""
function schtasks.exe { if ($args -contains '/Run') { Add-Content (Join-Path $env:LOCALAPPDATA 'ran.txt') 'x'
  if (-not $env:MJ_NO_DESK) { [IO.File]::WriteAllText((Join-Path $env:LOCALAPPDATA 'MajingToolbox\rdesk_local.json'), '{"port": __PORT__, "token": "t", "hud": true}') } } }
function New-Object { if ($args -contains '-ComObject') { throw 'no com' } Microsoft.PowerShell.Utility\New-Object @args }
function Start-Sleep { }
""".replace("__PORT__", str(self.lis.getsockname()[1]))
        self.assertEqual(ps.count(r"HKCU:\Software"), 1)          # 注册表只经 $RegKey 这一处，换掉它就碰不到真的安装记录
        ps = ps.replace(r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeToolbox", r"HKCU:\Software\MajingToolboxTest\None\%d" % os.getpid())
        return fake + ps.replace("New-Item -Path $RegKey -Force", "throw 'no reg'")

    def run_it(self, **env):
        c = mock.Mock()
        c.get_transport.return_value.open_session.side_effect = lambda **_: Chan({**os.environ, "LOCALAPPDATA": self.home, "TEMP": self.d, "TMP": self.d, **env})
        return rdsetup.install_win(c, lambda p, t: self.prog.append((p, t)))

    def read(self, *p):
        with open(os.path.join(self.home, *p), "rb") as f:
            return f.read()

    def test_fresh_install_then_start_only(self):
        self.assertEqual(self.run_it(), {"ok": True})
        self.assertEqual(self.read("Programs", "ClaudeToolbox", "ClaudeToolbox.exe"), self.exe)
        self.assertIn(b'"2.1.9"', self.read("Programs", "ClaudeToolbox", "install.json"))
        self.assertTrue(self.read("MajingToolbox", "payload", "2.1.9", ".ok"))
        self.assertEqual(self.read("MajingToolbox", "payload", "2.1.9", "py", "main.py"), b"x" * 2000)
        self.assertIn("正在安装…", [t for _, t in self.prog])
        self.assertEqual([p for p, _ in self.prog], sorted(p for p, _ in self.prog))      # 进度只往前走
        shutil.rmtree(self.web)                                    # 装过了，再点一次只是启动，不再下载
        self.assertEqual(self.run_it(), {"ok": True})
        self.assertEqual(self.read("ran.txt").split(), [b"x", b"x"])

    def test_tampered_file_is_refused(self):
        with open(os.path.join(self.web, "MajingToolbox.exe"), "wb") as f:
            f.write(os.urandom(len(self.exe)))
        r = self.run_it()
        self.assertIn("校验失败", r["error"])
        self.assertFalse(os.path.exists(self.inst))

    def test_bad_signature_never_reaches_remote(self):
        self.info.exe_sig = ""
        with mock.patch.object(Chan, "exec_command", side_effect=AssertionError("不该连过去")):
            self.assertIn("签名", self.run_it()["error"])

    def test_download_fails_and_no_desktop(self):
        self.assertIn("没能在那台电脑的桌面上启动", self.run_it(MJ_NO_DESK="1")["error"])
        shutil.rmtree(self.inst)
        shutil.rmtree(self.web)
        self.assertIn("下载不了安装包", self.run_it()["error"])


class FlowTest(unittest.TestCase):
    def test_remote_probe_fits_in_cmd(self):
        """探测脚本走命令行，对方默认 shell 是 cmd 时最多 8191 个字符。"""
        import inspect
        import re
        src = inspect.getsource(sshdesk.open_remote_desktop)
        body = src[src.index("ps_rpc = (") + 9:src.index(") % want_ver") + 1]
        ps = eval(re.sub(r"\n\s*", "\n", body)) % "2.1.99"          # noqa: S307  源码里的一段纯字符串
        self.assertIn("toolbox_installed", ps)
        self.assertLess(len(base64.b64encode(ps.encode("utf-16-le"))) + 80, 8191)

    def test_after_install_opens_desktop(self):
        for opened, want in (({"ok": True, "alias": "win"}, True), ({"ok": False, "need_setup": True}, False)):
            with mock.patch.object(sshdesk, "exec_client"), mock.patch.object(sshdesk, "detect_os", return_value="Windows"), \
                    mock.patch.object(rdsetup, "install_win", return_value={"ok": True}), mock.patch.object(sshdesk, "open_remote_desktop", return_value=opened):
                r = sshdesk.setup_remote_desktop("win")
            self.assertEqual(r["ok"], want)
            self.assertNotIn("need_setup", r)


if __name__ == "__main__":
    unittest.main()
