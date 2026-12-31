# -*- coding: utf-8 -*-
"""算力平台插件引擎（.coderland）：包校验、导入卸载、加密凭据、同步主机与释放保留记录。"""
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import hostcheck, plugins, sshconf, wallmon


MANIFEST = {
    "schema": 1,
    "id": "demo-gpu",
    "name": "示例算力平台",
    "version": "1.0.0",
    "category": "gpu",
    "description": "测试用算力插件",
    "fields": [
        {"key": "username", "label": "账号", "type": "text", "required": True},
        {"key": "password", "label": "密码", "type": "password", "required": True},
    ],
}

PLUGIN_PY = r'''
import json, os

def _state_file(creds):
    return os.environ["TEST_PLUGIN_STATE"]

def login(creds):
    if creds.get("password") != "secret-123":
        raise ValueError("账号或密码不对")
    return {"token": "tok-1"}

def list_instances(creds, session):
    with open(_state_file(creds), "r", encoding="utf-8") as f:
        rows = json.load(f)
    return rows, {"token": session.get("token", "tok-1") + "+"}
'''


def _make_pkg(path, manifest=None, py_src=PLUGIN_PY, wrap="", extra=None):
    with zipfile.ZipFile(path, "w") as z:
        pre = (wrap + "/") if wrap else ""
        if manifest is not None:
            z.writestr(pre + "manifest.json", json.dumps(manifest, ensure_ascii=False))
        if py_src is not None:
            z.writestr(pre + "plugin.py", py_src)
        for k, v in (extra or {}).items():
            z.writestr(k, v)


class PluginsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mjplug_")
        self.ssh = os.path.join(self.d, "ssh")
        self.data = os.path.join(self.d, "data")
        self.state = os.path.join(self.d, "instances.json")
        os.makedirs(self.ssh)
        os.makedirs(self.data)
        self._write_instances([])
        patches = [
            mock.patch.object(sshconf, "ssh_dir", lambda: self.ssh),
            mock.patch.object(sshconf, "_data_dir", lambda: self.data),
            mock.patch.dict(os.environ, {"TEST_PLUGIN_STATE": self.state}),
            mock.patch.object(hostcheck, "forget"),
            mock.patch.object(wallmon.wall, "forget"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _write_instances(self, rows):
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)

    def test_market_and_default_mine(self):
        got = plugins.list_all()
        self.assertTrue(any(x["id"] == "featurize" for x in got["mine"]))
        cats = {x["category"] for x in got["market"]}
        self.assertEqual(cats, {"gpu", "cloud"})

    def test_import_validation(self):
        bad_ext = os.path.join(self.d, "a.zip")
        _make_pkg(bad_ext, MANIFEST)
        with self.assertRaisesRegex(ValueError, r"\.coderland"):
            plugins.import_package(bad_ext)

        bad_zip = os.path.join(self.d, "slip.coderland")
        _make_pkg(bad_zip, MANIFEST, extra={"../evil.txt": "x"})
        with self.assertRaisesRegex(ValueError, "非法路径"):
            plugins.import_package(bad_zip)

        no_fn = os.path.join(self.d, "nofn.coderland")
        _make_pkg(no_fn, MANIFEST, py_src="x = 1\n")
        with self.assertRaisesRegex(ValueError, "login"):
            plugins.import_package(no_fn)

        wrapped = os.path.join(self.d, "wrapped.coderland")
        _make_pkg(wrapped, MANIFEST, wrap="demo-gpu")
        info = plugins.import_package(wrapped)
        self.assertEqual(info["id"], "demo-gpu")
        self.assertTrue(info["ready"])

    def test_login_sync_update_release_and_remove(self):
        pkg = os.path.join(self.d, "demo.coderland")
        _make_pkg(pkg, MANIFEST)
        plugins.import_package(pkg)

        # 密码错：不能保存凭据
        with self.assertRaisesRegex(ValueError, "密码不对"):
            plugins.login("demo-gpu", {"username": "13800138000", "password": "wrong"})

        # 登录并同步 1 台运行中实例
        self._write_instances([
            {"id": "inst-1", "name": "node-a", "running": True, "host": "192.0.2.10", "port": 30013, "user": "root", "password": "pw1"}
        ])
        r = plugins.login("demo-gpu", {"username": "13800138000", "password": "secret-123"})
        self.assertTrue(r["ok"])
        self.assertEqual((r["added"], r["running"], r["changed_aliases"]), (1, 1, ["node-a"]))

        # 凭据必须加密存储，不能明文出现
        raw_auth = open(plugins._auth_path(), "rb").read()
        if sys.platform == "win32":
            self.assertNotIn(b"secret-123", raw_auth)

        hosts = {h["alias"]: h for h in sshconf.list_hosts()}
        self.assertIn("node-a", hosts)
        self.assertEqual((hosts["node-a"]["host"], hosts["node-a"]["port"], hosts["node-a"]["provider"], hosts["node-a"]["released_at"]),
                         ("192.0.2.10", 30013, "demo-gpu", 0))
        self.assertEqual(sshconf.get_password("node-a"), "pw1")

        # 实例重启后端口和密码变了：原地更新同一主机
        self._write_instances([
            {"id": "inst-1", "name": "node-a", "running": True, "host": "192.0.2.11", "port": 30099, "user": "root", "password": "pw2"}
        ])
        r2 = plugins.sync("demo-gpu")
        self.assertEqual((r2["added"], r2["updated"], r2["changed_aliases"]), (0, 1, ["node-a"]))
        hosts = {h["alias"]: h for h in sshconf.list_hosts()}
        self.assertEqual((hosts["node-a"]["host"], hosts["node-a"]["port"]), ("192.0.2.11", 30099))
        self.assertEqual(sshconf.get_password("node-a"), "pw2")

        # 实例释放（从列表消失）：保留主机记录，打上 released_at 且后续同步不覆盖原释放时间
        self._write_instances([])
        r3 = plugins.sync("demo-gpu")
        self.assertEqual(r3["released"], 1)
        t_rel = sshconf.list_hosts()[0]["released_at"]
        self.assertGreater(t_rel, 0)
        time.sleep(0.05)
        plugins.sync("demo-gpu")
        self.assertEqual(sshconf.list_hosts()[0]["released_at"], t_rel)

        # 重新开机恢复运行：清零 released_at
        self._write_instances([
            {"id": "inst-1", "name": "node-a", "running": True, "host": "192.0.2.11", "port": 30099, "user": "root", "password": "pw2"}
        ])
        plugins.sync("demo-gpu")
        self.assertEqual(sshconf.list_hosts()[0]["released_at"], 0)

        # 卸载插件后：插件和凭据清空，但已同步的主机记录保留
        plugins.remove_plugin("demo-gpu")
        self.assertFalse(any(x["id"] == "demo-gpu" for x in plugins.list_all()["mine"]))
        self.assertTrue(any(h["alias"] == "node-a" for h in sshconf.list_hosts()))


if __name__ == "__main__":
    unittest.main()
