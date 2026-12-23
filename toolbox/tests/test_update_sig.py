# -*- coding: utf-8 -*-
"""更新：只装签名对得上的包。服务器上的文件和校验值一起被换掉，也骗不过客户端。"""
import base64
import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

import sftpstub  # noqa: F401
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from majing.core import updater, updatesig

RT = "0123456789abcdef"
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "deploy", "server-publish.sh")
sha = lambda b: hashlib.sha256(b).hexdigest()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class UpdateTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.web, self.home = os.path.join(t.name, "web"), os.path.join(t.name, "home")
        os.makedirs(os.path.join(self.web, "payload"))
        self.key = Ed25519PrivateKey.generate()
        pub = base64.b64encode(self.key.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)).decode()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=self.web))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        for p in (mock.patch.object(updatesig, "PUBKEY", pub), mock.patch.object(updater, "BASE_URL", "http://127.0.0.1:%d/" % srv.server_port),
                  mock.patch.dict(os.environ, {"LOCALAPPDATA": self.home, "NO_PROXY": "*"}), mock.patch.object(updater, "runtime_id", lambda: RT)):
            p.start()
            self.addCleanup(p.stop)
        self.zip = os.path.join(t.name, "p.zip")
        self.make_zip("9.0.1")

    def make_zip(self, ver, extra=""):
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("payload.json", json.dumps({"version": ver, "runtime": RT}))
            z.writestr("py/a.py", "x = 1" + extra)
            z.writestr("pad.bin", b"\0" * 2000)             # 客户端不收小于 1000 字节的包

    def sign(self, kind, ver, data):
        return base64.b64encode(self.key.sign(updatesig.message(kind, ver, RT, len(data), sha(data)))).decode()

    def publish(self, ver="9.0.1", sig=None, exe_sig=None):
        with open(self.zip, "rb") as f:
            z = f.read()
        exe = b"MZ" + b"\0" * 200000
        for n, b in (("payload/payload-%s.zip" % ver, z), ("MajingToolbox.exe", exe)):
            with open(os.path.join(self.web, n), "wb") as f:
                f.write(b)
        d = {"version": ver, "exe": "MajingToolbox.exe", "size": len(exe), "sha256": sha(exe), "exe_version": ver, "runtime": RT,
             "exe_sig": self.sign("exe", ver, exe) if exe_sig is None else exe_sig, "notes": "",
             "payload": {"file": "payload-%s.zip" % ver, "size": len(z), "sha256": sha(z), "runtime": RT, "sig": self.sign("payload", ver, z) if sig is None else sig}}
        with open(os.path.join(self.web, "version.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)
        return z

    def installed(self):
        return os.path.isdir(os.path.join(self.home, "MajingToolbox", "payload", "9.0.1"))

    def test_signed_installs(self):
        self.publish()
        info = updater.check("1.0.0")
        self.assertEqual(updater.plan(info, "1.0.0"), "payload")
        updater.download_payload(info)
        self.assertTrue(self.installed())
        self.assertTrue(os.path.isfile(updater.download(info)))

    @unittest.skipUnless(sys.platform == "win32", "只有 Windows 上文件被占用时不能改名")
    def test_rename_waits_for_scanner(self):
        """刚解压的文件被别的程序占着（杀毒扫描）：等它放开再改名；一直不放才报错。"""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        src, dst = os.path.join(d, "a.tmp"), os.path.join(d, "a")
        os.mkdir(src)
        f = open(os.path.join(src, "x"), "w")
        with self.assertRaises(PermissionError):
            updater._replace(src, dst, wait=0.3)
        t = threading.Timer(0.8, f.close)
        t.start()
        updater._replace(src, dst)
        t.join()
        self.assertTrue(os.path.exists(os.path.join(dst, "x")))

    def test_flaky_network(self):
        """下载到一半断两次，第三次成功；404 不重试。"""
        self.publish()
        info, n, real = updater.check("1.0.0"), [], updater.requests.get

        def flaky(url, **k):
            n.append(url)
            r = real(url, **k)
            if len(n) < 3:
                r.iter_content = lambda size: iter([b"half"])
            return r
        with mock.patch.object(updater, "RETRY_WAIT", (0, 0)), mock.patch.object(updater.requests, "get", flaky):
            updater.download_payload(info)
            self.assertTrue(self.installed())
            self.assertEqual(len(n), 3)
            os.remove(os.path.join(self.web, "payload", "payload-9.0.1.zip"))
            with self.assertRaises(updater.requests.exceptions.HTTPError) as c:
                updater.download_payload(info)
        self.assertEqual(len(n), 4)
        self.assertIn("已经下架", updater.why(c.exception))

    def test_unsigned_refused(self):
        self.publish(sig="", exe_sig="")
        info = updater.check("1.0.0")
        for f in (updater.download_payload, updater.download):
            with self.assertRaisesRegex(updatesig.BadSignature, "没有签名"):
                f(info)
        self.assertFalse(self.installed())

    def test_server_swaps_file_and_hash(self):
        good = self.sign("payload", "9.0.1", self.publish())
        self.make_zip("9.0.1", "  # 恶意代码")
        self.publish(sig=good)                                # 文件、大小、SHA-256 全换成新的，只有签名换不了
        with self.assertRaisesRegex(updatesig.BadSignature, "签名不对"):
            updater.download_payload(updater.check("1.0.0"))
        self.assertFalse(self.installed())

    def test_old_package_cannot_pose_as_new(self):
        self.make_zip("9.0.0")
        old = self.sign("payload", "9.0.0", self.publish("9.0.0"))
        self.publish("9.0.1", sig=old)
        with self.assertRaises(updatesig.BadSignature):
            updater.download_payload(updater.check("1.0.0"))

    def test_exe_signature_is_not_a_payload_signature(self):
        z = self.publish()
        self.publish(sig=self.sign("exe", "9.0.1", z))
        with self.assertRaises(updatesig.BadSignature):
            updater.download_payload(updater.check("1.0.0"))

    def test_real_public_key_is_valid(self):
        mock.patch.stopall()
        from importlib import reload
        self.assertEqual(len(base64.b64decode(reload(updatesig).PUBKEY)), 32)

    @unittest.skipIf(sys.platform == "win32" and not os.environ.get("MSYSTEM"), "PowerShell 里的 bash 可能是 WSL")
    def test_publish_script(self):
        exe = b"MZ" + b"\0" * 16000000
        ep = os.path.join(os.path.dirname(self.zip), "t.exe")

        shim = os.path.join(os.path.dirname(self.zip), "bin")         # Git Bash 里没有 python3 这个名字
        os.makedirs(shim)
        with open(os.path.join(shim, "python3"), "w", encoding="utf-8", newline="\n") as f:
            f.write('#!/bin/sh\nexec "%s" "$@"\n' % sys.executable.replace("\\", "/"))
        os.chmod(os.path.join(shim, "python3"), 0o755)

        def run(ver, *args):
            psig, n = "", 0
            while not psig.startswith("/"):                   # 专挑 / 开头的签名（64 个里有 1 个）：Git Bash 会把它当路径改写，曾让这个测试偶尔失败
                self.make_zip(ver, "  # %d" % n)
                n += 1
                with open(self.zip, "rb") as f:
                    psig = self.sign("payload", ver, f.read())
            cmd = [shutil.which("bash"), SCRIPT.replace("\\", "/"), "--version", ver, "--payload", self.zip.replace("\\", "/"), "--payload-sig", psig, "--runtime", RT, "--notes", "说明", *args]
            r = subprocess.run(cmd, capture_output=True, env={**os.environ, "WEBROOT": self.web.replace("\\", "/"), "SUDO": "", "PYTHONUTF8": "1", "MSYS2_ARG_CONV_EXCL": ";".join([psig, *args[3:]]), "PATH": shim + os.pathsep + os.environ["PATH"]})
            return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
        with open(ep, "wb") as f:
            f.write(exe)
        code, out = run("9.0.1", "--exe", ep.replace("\\", "/"))
        self.assertNotEqual(code, 0, "整包没签名必须拒绝")
        code, out = run("9.0.1", "--exe", ep.replace("\\", "/"), "--exe-sig", self.sign("exe", "9.0.1", exe))
        self.assertEqual(code, 0, out)
        updater.download_payload(updater.check("1.0.0"))
        code, out = run("9.0.2")                              # 只发负载包：整包的签名要沿用
        self.assertEqual(code, 0, out)
        info = updater.check("9.0.0")
        self.assertEqual((info.version, info.exe_version), ("9.0.2", "9.0.1"))
        info.verify("exe")
        info.verify("payload")


if __name__ == "__main__":
    unittest.main()
