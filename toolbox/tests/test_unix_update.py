# -*- coding: utf-8 -*-
"""Mac / Linux 的更新：清单过期也能查到新安装包；Linux 打包的编号要和 Windows 一样，才能装同一个更新包。"""
import os
import sys
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import updater

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import build_payload                                         # noqa: E402
import mac_manifest                                          # noqa: E402

SHA = "a" * 64


def rel(ver, archs=("arm64", "x86_64"), **k):
    return {"tag_name": "v" + ver, "assets": [
        {"name": "CoderBox-%s-macos-%s.dmg" % (ver, a), "state": "uploaded", "size": 99_000_000, "digest": "sha256:" + SHA} for a in archs], **k}


def manifest(ver):
    return {"version": ver, "assets": {a: {"size": 99_000_000, "sha256": SHA} for a in ("arm64", "x86_64")}}


class MacReleaseTest(unittest.TestCase):
    def ask(self, cur, listed, github):
        """listed / github：返回的 JSON，或者 None = 连不上。"""
        def get(url, **k):
            body = listed if url.endswith("macos.json") else github
            if body is None:
                raise updater.requests.ConnectionError("连不上")
            return mock.Mock(json=lambda: body, raise_for_status=lambda: None)
        with mock.patch.object(updater.requests, "get", get):
            return (updater.mac_release(cur, "arm64") or {}).get("version")

    def test_stale_manifest(self):
        self.assertEqual(self.ask("2.0.240", manifest("2.0.158"), [rel("2.1.19"), rel("2.0.240")]), "2.1.19")

    def test_manifest_first(self):
        self.assertEqual(self.ask("2.0.240", manifest("2.1.19"), None), "2.1.19")

    def test_github_down(self):
        self.assertIsNone(self.ask("2.1.19", manifest("2.1.19"), None))
        with self.assertRaises(updater.requests.RequestException):
            self.ask("2.1.19", None, None)

    def test_up_to_date(self):
        self.assertIsNone(self.ask("2.1.19", manifest("2.1.19"), [rel("2.1.19")]))


class ManifestTest(unittest.TestCase):
    def test_newest_needs_both_archs(self):
        got = mac_manifest.newest([rel("2.1.18", ()), rel("2.1.20", ("arm64",)), rel("2.1.9"), rel("2.1.19"), rel("2.2.0", prerelease=True)])
        self.assertEqual((got["version"], sorted(got["assets"])), ("2.1.19", ["arm64", "x86_64"]))
        self.assertIsNone(mac_manifest.newest([]))


class RuntimeTest(unittest.TestCase):
    def test_linux_shares_windows_runtime(self):
        def rt(platform, version):
            with mock.patch.object(build_payload.sys, "platform", platform), mock.patch.object(build_payload.sys, "version_info", version):
                return build_payload.runtime_id(["os"])
        win = rt("win32", (3, 11, 9))
        self.assertEqual(rt("linux", (3, 12, 3)), win)
        self.assertEqual(rt("darwin", (3, 11, 9)), win)
        self.assertNotEqual(rt("win32", (3, 12, 3)), win)


class SlowLookupTest(unittest.TestCase):
    """Mac 上按名字查自己的地址会卡几十秒：开窗口、查本机地址、退出都不能走到那里。"""

    def test_window_server_does_not_look_up(self):
        import http.server
        import socket
        import main
        slow = mock.Mock(side_effect=AssertionError("又去反查本机名了"))
        with mock.patch.object(socket, "getfqdn", slow), mock.patch.object(main.sys, "platform", "darwin"):
            main.skip_local_name_lookup()
            srv = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
            srv.server_close()
        self.assertEqual(srv.server_name, "localhost")

    def test_local_ips_on_mac(self):
        from majing.core import sshserver
        text = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en7: flags=8863<UP> mtu 1500
\tinet6 fe80::1%en7 prefixlen 64
\tinet 192.168.3.8 netmask 0xffffff00 broadcast 192.168.3.255
utun4: flags=8051<UP> mtu 1380
\tinet 10.8.0.2 --> 10.8.0.1 netmask 0xffffffff
"""
        with mock.patch.object(sshserver.sys, "platform", "darwin"), mock.patch.object(sshserver.socket, "socket", side_effect=OSError), \
                mock.patch.object(sshserver.socket, "getaddrinfo", side_effect=AssertionError("不该查名字")), \
                mock.patch.object(sshserver.subprocess, "run", return_value=mock.Mock(stdout=text)):
            self.assertEqual(sshserver.local_ips(), ["192.168.3.8", "10.8.0.2"])


if __name__ == "__main__":
    unittest.main()
