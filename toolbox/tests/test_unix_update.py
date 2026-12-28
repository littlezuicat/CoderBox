# -*- coding: utf-8 -*-
"""Mac / Linux 的更新：Mac 只从官网下；Linux 打包的编号要和 Windows 一样，才能装同一个更新包。"""
import os
import sys
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import updater

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import build_payload                                         # noqa: E402
import site_packages                                         # noqa: E402

SHA = "a" * 64


def rel(ver, archs=("arm64", "x86_64"), **k):
    return {"tag_name": "v" + ver, "assets": [
        {"name": "CoderBox-%s-macos-%s.dmg" % (ver, a), "state": "uploaded", "size": 99_000_000, "digest": "sha256:" + SHA} for a in archs], **k}


def linux(ver):
    return {"version": ver, "assets": {k: {"size": 99_000_000, "sha256": SHA} for k in ("deb", "AppImage")}}


def manifest(ver):
    return {"version": ver, "assets": {a: {"size": 99_000_000, "sha256": SHA} for a in ("arm64", "x86_64")}}


class PackageTest(unittest.TestCase):
    def ask(self, cur, listed, linux_=False):
        """listed：官网清单，None = 连不上。除了官网，问别处就算错。"""
        def get(url, **k):
            self.assertEqual(url, updater.BASE_URL + ("linux.json" if linux_ else "macos.json"))
            if listed is None:
                raise updater.requests.ConnectionError("连不上")
            return mock.Mock(json=lambda: listed, raise_for_status=lambda: None)
        with mock.patch.object(updater.requests, "get", get), mock.patch.object(updater.platform, "machine", lambda: "x86_64"):
            return updater.linux_release(cur) if linux_ else updater.mac_release(cur, "arm64")

    def test_from_our_site(self):
        for got, name in ((self.ask("2.0.240", manifest("2.1.19")), "macos-arm64.dmg"), (self.ask("2.0.240", linux("2.1.19"), True), "linux-x86_64.deb")):
            self.assertEqual(got["version"], "2.1.19")
            self.assertEqual(got["url"], updater.BASE_URL + "CoderBox-2.1.19-" + name)
            self.assertNotIn("github", got["url"] + got["release_url"])

    def test_up_to_date(self):
        self.assertIsNone(self.ask("2.1.19", manifest("2.1.19")))
        self.assertIsNone(self.ask("2.1.20", linux("2.1.19"), True))

    def test_down_or_broken(self):
        with self.assertRaises(updater.requests.RequestException):
            self.ask("2.1.19", None)
        with self.assertRaises(ValueError):
            self.ask("2.1.19", {"version": "2.2.0", "assets": {}})


class ManifestTest(unittest.TestCase):
    def test_newest_needs_every_package(self):
        mac = site_packages.KINDS["macos.json"]
        got = site_packages.newest([rel("2.1.18", ()), rel("2.1.20", ("arm64",)), rel("2.1.9"), rel("2.1.19"), rel("2.2.0", prerelease=True)], mac)
        self.assertEqual((got["version"], sorted(got["assets"])), ("2.1.19", ["arm64", "x86_64"]))
        self.assertIsNone(site_packages.newest([], mac))
        self.assertIsNone(site_packages.newest([rel("2.1.19")], site_packages.KINDS["linux.json"]))

    def test_names_match_updater(self):
        """放到官网的文件名要和程序去下的一样。"""
        for key, name in site_packages.KINDS["macos.json"].items():
            with mock.patch.object(updater.requests, "get", return_value=mock.Mock(json=lambda: manifest("9.9.9"))):
                self.assertEqual(updater.mac_release("0", key)["url"], site_packages.SITE + name % "9.9.9")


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
        from majing.core import sshserver, sshserver_net
        text = """lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\tinet 127.0.0.1 netmask 0xff000000
en7: flags=8863<UP> mtu 1500
\tinet6 fe80::1%en7 prefixlen 64
\tinet 192.168.3.8 netmask 0xffffff00 broadcast 192.168.3.255
utun4: flags=8051<UP> mtu 1380
\tinet 10.8.0.2 --> 10.8.0.1 netmask 0xffffffff
"""
        with mock.patch.object(sshserver_net.sys, "platform", "darwin"), mock.patch.object(sshserver_net.socket, "socket", side_effect=OSError), \
                mock.patch.object(sshserver_net.socket, "getaddrinfo", side_effect=AssertionError("不该查名字")), \
                mock.patch.object(sshserver_net.subprocess, "run", return_value=mock.Mock(stdout=text)):
            self.assertEqual(sshserver.local_ips(), ["192.168.3.8", "10.8.0.2"])


if __name__ == "__main__":
    unittest.main()
