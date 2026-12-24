# -*- coding: utf-8 -*-
"""对方换桌面密码时，主控自己关旧窗口、重新打开。不开真窗口。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
import api as api_mod  # noqa: E402


class Win:
    def __init__(self, others=False, kick=None):
        self.code, self.on_kick, self.by_peer, self._others = None, kick, False, others

    def poll(self):
        return self.code

    def others(self):
        return [1] if self._others else []

    def terminate(self):
        self.code = 0

    def wait(self, timeout=None):
        return self.code


class Swap(unittest.TestCase):
    def setUp(self):
        self.a = api_mod.Api.__new__(api_mod.Api)
        self.a._desk_swap, self.sent = set(), []
        self.a._emit = lambda t, d: self.sent.append((t, d))
        self.a._thread = lambda fn, *x: None
        self.a.rdesk_open = mock.Mock(return_value={"ok": True})
        for p in (mock.patch.object(api_mod.rdesk, "close_embedded_client"), mock.patch.object(api_mod.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def test_reopens(self):
        w = Win()
        self.assertTrue(self.a._desk_leave("lab", w))
        self.assertEqual((w.code, self.a._desk_swap), (0, {"lab"}))
        self.assertEqual(self.a.rdesk_show("lab"), {"ok": True})       # 这时点桌面图标不会再开一个
        self.a._desk_back("lab", w, False)
        self.a.rdesk_open.assert_called_once_with("lab", False, True)
        self.assertEqual((self.a._desk_swap, [t for t, _ in self.sent]), (set(), ["rdesk:swap"]))

    def test_says_why_when_it_cannot(self):
        self.a.rdesk_open.return_value = {"ok": False, "error": "连不上"}
        w = Win()
        self.a._desk_leave("lab", w)
        self.a._desk_back("lab", w, False)
        self.assertEqual(self.a.rdesk_open.call_count, 3)
        self.assertEqual(self.sent[-1], ("rdesk:win-closed", {"alias": "lab", "error": "连不上"}))

    def test_closed_by_the_user(self):
        w = Win()
        w.code = 0
        self.assertFalse(self.a._desk_leave("lab", w))                 # 早就关了，不会又弹出来
        w = Win()
        self.a._desk_leave("lab", w)
        self.a.rdesk_close_window = lambda x: None
        self.a.rdesk_close("lab")                                      # 等的时候关掉的
        self.a._desk_back("lab", w, False)
        self.a.rdesk_open.assert_not_called()
        self.assertEqual(self.sent[-1], ("rdesk:win-closed", {"alias": "lab", "error": ""}))

    def test_shared_window(self):
        w = Win(others=True, kick=lambda: None)
        self.assertTrue(self.a._desk_leave("lab", w))
        w = Win(others=True)                                           # 不走桥的标签单独关不掉
        self.assertFalse(self.a._desk_leave("lab", w))
        self.assertEqual((w.code, self.sent[-1][1].get("stuck")), (None, True))


if __name__ == "__main__":
    unittest.main()
