# -*- coding: utf-8 -*-
"""点“立即更新”之后，不管后台在干什么、哪一步出错，界面都要收到结果，不能一直停在“更新中”。"""
import threading
import time
import types
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
import api
from majing.core import updater


class FlowTest(unittest.TestCase):
    def setUp(self):
        a = self.api = api.Api.__new__(api.Api)
        a._upd_lock, a._inst_lock = threading.Lock(), threading.Lock()
        a._inst_state, a._update_pending = {"state": "busy", "text": ""}, None
        a.events = []
        a._emit_hook = lambda t, d: a.events.append(d) if t == "update:state" else None
        a.busy_text = lambda share=False: ""
        self.info = types.SimpleNamespace(version="9.9.9", payload={"size": 1}, size=1, notes="")
        a._update_available = (self.info, "payload")
        self.relaunch = mock.Mock(side_effect=RuntimeError("测试里不真的重启"))
        self.download = mock.Mock(side_effect=lambda i, prog: prog(1, 1))
        for name, val in (("relaunch", self.relaunch), ("download_payload", self.download), ("exe_path", lambda: "x.exe"),
                          ("check", lambda cur: self.info), ("plan", lambda i, c: "payload")):
            p = mock.patch.object(updater, name, val)
            p.start()
            self.addCleanup(p.stop)

    def last(self):
        return self.api.events[-1]

    def test_click_while_checking(self):
        """用户遇到的：启动时的自动检查还没收尾就点了更新，原来会被悄悄丢掉。"""
        with self.api._upd_lock:
            self.api._update_install_once()
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.relaunch.call_count, 1)

    def test_check_does_not_overwrite_progress(self):
        go, inside = threading.Event(), threading.Event()
        self.download.side_effect = lambda i, prog: (prog(1, 2), inside.set(), go.wait(5))
        t = threading.Thread(target=self.api._update_install_once)
        t.start()
        inside.wait(5)
        self.api._update_check_run()                              # 点更新之前就开始的那次检查，这时才出结果
        self.assertEqual(self.last()["state"], "busy")
        self.api._update_check_once(True)
        self.api._update_install_once()                           # 再点一次：重报进度，不重复下载
        self.assertEqual((self.last()["state"], self.last()["pct"]), ("busy", 50))
        go.set()
        t.join(5)
        self.assertEqual(self.download.call_count, 1)

    def test_download_error_is_reported_and_retry_works(self):
        self.download.side_effect = IOError("断网")
        self.api._update_install_once()
        self.assertEqual(self.last()["state"], "err")
        self.download.side_effect = None
        self.api._update_install_once()
        self.assertEqual(self.relaunch.call_count, 1)

    def test_retry_after_failed_restart(self):
        """新版已经放好、只是重启没成功：再点就直接重启，不用再下载，也不能没反应。"""
        self.api._update_install_once()
        self.assertEqual(self.last()["state"], "err")
        self.api._update_install_once()
        self.assertEqual((self.download.call_count, self.relaunch.call_count), (1, 2))
        self.assertEqual(self.last()["state"], "err")

    def test_manual_check_waits_for_background_check(self):
        self.api._upd_lock.acquire()
        threading.Timer(0.3, self.api._upd_lock.release).start()
        t0 = time.time()
        self.api._update_check_once(True)
        self.assertGreater(time.time() - t0, 0.2)
        self.assertEqual(self.last()["state"], "available")


if __name__ == "__main__":
    unittest.main()
