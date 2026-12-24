# -*- coding: utf-8 -*-
"""Mac 全屏：点绿色按钮进出也要认得，全屏时摘掉透明工具栏（不然系统把它盖在顶栏上），退出再挂回去。"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
import api as api_mod                                        # noqa: E402


class Win:
    def __init__(self):
        self.full, self.tb, self.behavior = False, "工具栏", None

    def styleMask(self):
        return (1 << 14) if self.full else 0

    def toolbar(self):
        return self.tb

    def setToolbar_(self, tb):
        self.tb = tb

    def setCollectionBehavior_(self, b):
        self.behavior = b


class Center:
    def __init__(self):
        self.obs = {}

    def addObserverForName_object_queue_usingBlock_(self, name, _obj, _q, fn):
        self.obs[name] = fn
        return name

    def post(self, *names):
        for n in names:
            self.obs["NSWindow%sFullScreenNotification" % n](None)


class MacFullscreen(unittest.TestCase):
    def setUp(self):
        self.win, self.center = Win(), Center()
        self.api = api_mod.Api.__new__(api_mod.Api)
        self.api._mac_tb = "工具栏"
        self.api._window = types.SimpleNamespace(native=self.win)
        self.api._mac_run_on_ui = lambda fn: fn()
        nc = types.SimpleNamespace(defaultCenter=lambda: self.center)
        with mock.patch.dict(sys.modules, {"Foundation": types.SimpleNamespace(NSNotificationCenter=nc)}):
            self.api._mac_watch_fullscreen(self.win)

        def toggle(_s):
            self.win.full = not self.win.full
            self.center.post(*(("WillEnter", "DidEnter") if self.win.full else ("WillExit", "DidExit")))
        self.win.toggleFullScreen_ = toggle

    def test_green_button(self):
        for _ in range(3):
            self.win.toggleFullScreen_(None)
            self.assertTrue(self.api.win_fs())
            self.assertIsNone(self.win.tb)
            self.win.toggleFullScreen_(None)
            self.assertFalse(self.api.win_fs())
            self.assertEqual(self.win.tb, "工具栏")

    def test_mixed_with_own_button(self):
        with mock.patch.object(api_mod.sys, "platform", "darwin"):
            self.win.toggleFullScreen_(None)                 # 绿色按钮进
            self.assertFalse(self.api.win_fullscreen(False))  # 界面上的按钮退
            self.assertFalse(self.win.full)
            self.assertTrue(self.api.win_fullscreen(True))
            self.assertTrue(self.win.full)
            self.assertEqual(self.win.behavior, 1 << 7)      # 绿色按钮以后还能进全屏

    def test_glass_off_keeps_toolbar_off(self):
        self.api._mac_tb, self.win.tb = None, None
        self.win.toggleFullScreen_(None)
        self.win.toggleFullScreen_(None)
        self.assertIsNone(self.win.tb)


if __name__ == "__main__":
    unittest.main()
