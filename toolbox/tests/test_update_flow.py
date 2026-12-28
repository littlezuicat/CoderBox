# -*- coding: utf-8 -*-
"""点“立即更新”之后，不管后台在干什么、哪一步出错，界面都要收到结果，不能一直停在“更新中”。"""
import os
import sys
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

    def test_new_release_reaches_running_clients(self):
        """一直开着的工具箱：发了新版就提示，不弹窗；没变化不重复查；没查成下一轮再来。"""
        a, got = self.api, []
        a._upd_tag, a._upd_full_t = "", 0.0
        a._emit_hook = lambda t, d: got.append((t, d["state"]))
        tag, chk = mock.Mock(return_value="v1"), mock.Mock(return_value=None)
        with mock.patch.object(updater, "feed_tag", tag), mock.patch.object(updater, "check", chk), mock.patch.object(sys, "platform", "win32"):
            a._update_watch()
            a._update_watch()
            self.assertEqual((chk.call_count, got), (1, [("update:state", "ok")]))
            tag.return_value, chk.side_effect = "v2", IOError("版本文件正写到一半")
            a._update_watch()
            chk.side_effect, chk.return_value = None, self.info
            with a._inst_lock:                                    # 正在装更新
                a._update_watch()
            del got[:]
            a._update_watch()
            a._update_watch()
            self.assertEqual(got, [("update:state", "available")])
            tag.side_effect = IOError("断网")
            a._update_watch()
            self.assertEqual(len(got), 1)

    def test_feed_tag_uses_not_modified(self):
        import http.server
        hits = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                same = self.headers.get("If-None-Match") == '"e1"'
                hits.append(same)
                self.send_response(304 if same else 200)
                self.send_header("ETag", '"e1"')
                self.send_header("Content-Length", "0" if same else "2")
                self.end_headers()
                if not same:
                    self.wfile.write(b"{}")

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.object(updater, "BASE_URL", "http://127.0.0.1:%d/" % srv.server_port), mock.patch.dict("os.environ", {"NO_PROXY": "127.0.0.1"}):
            self.assertEqual(updater.feed_tag(updater.feed_tag()), '"e1"')
        self.assertEqual(hits, [False, True])

    def test_restart_does_not_wait_for_stuck_cleanup(self):
        """收尾有一步卡住：到点照样退出，不然新旧两个工具箱一起开着。"""
        self.relaunch.side_effect = None
        stuck = threading.Event()
        self.addCleanup(stuck.set)
        self.api._shutdown, self.api.QUIT_WAIT = lambda: stuck.wait(30), 0.2
        with mock.patch.object(os, "_exit", side_effect=SystemExit) as ex:
            with self.assertRaises(SystemExit):
                self.api._update_restart()
        ex.assert_called_once_with(0)

    def test_download_error_is_reported_and_retry_works(self):
        self.download.side_effect = IOError("断网")
        self.api._update_install_once()
        self.assertEqual(self.last()["state"], "err")
        self.download.side_effect = None
        self.api._update_install_once()
        self.assertEqual(self.relaunch.call_count, 1)

    def test_installs_latest_not_remembered(self):
        """winpc 遇到的：提示的是 2.0.281，点的时候那个包已经从服务器清掉了。要装点击这一刻最新的。"""
        old = types.SimpleNamespace(version="9.9.1", payload={"size": 1}, size=1, notes="")
        self.api._update_available = (old, "payload")
        self.api._update_install_once()
        self.assertIs(self.download.call_args[0][0], self.info)

    def test_no_network_says_so(self):
        err = updater.requests.exceptions.ConnectionError("x")
        with mock.patch.object(updater, "RETRY_WAIT", (0, 0)), mock.patch.object(updater, "check", mock.Mock(side_effect=err)) as c:
            self.api._update_install_once()
        self.assertEqual((c.call_count, self.download.call_count, self.last()["state"]), (3, 0, "err"))
        self.assertIn("连不上更新服务器", self.last()["text"])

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

    def test_min_version_triggers_forced_prompt_on_auto_check(self):
        """线上设置了 min_version 且当前版本低于它：连启动自动检查也会直接弹不可关闭的强制更新窗（含 Mac/Linux 热更新）。"""
        got = []
        self.api._emit_hook = lambda t, d: got.append((t, d))
        self.info.min_version = "9.9.0"
        self.info.min_message = "求求你升个级吧"
        for plat in ("win32", "darwin", "linux"):
            del got[:]
            with mock.patch.object(sys, "platform", plat):
                self.api._update_check_run(manual=False)
            prompts = [d for t, d in got if t == "update:prompt"]
            self.assertEqual(len(prompts), 1, plat)
            self.assertTrue(prompts[0]["force"], plat)
            self.assertEqual(prompts[0]["force_message"], "求求你升个级吧", plat)


if __name__ == "__main__":
    unittest.main()
