"""Linux 顶栏只用于主窗，GTK 的窗口操作都应在 UI 线程执行。"""
import os
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py"))
from majing.linuxframe import LinuxFrame, resize_edge


class LinuxFrameTests(unittest.TestCase):
    def test_edges(self):
        self.assertEqual(resize_edge(3, 3, 900, 600), "NORTH_WEST")
        self.assertEqual(resize_edge(897, 596, 900, 600), "SOUTH_EAST")
        self.assertEqual(resize_edge(510, 598, 900, 600), "SOUTH")
        self.assertEqual(resize_edge(897, 15, 900, 600), "EAST")
        self.assertEqual(resize_edge(500, 23, 900, 600), "")

    def test_commands(self):
        frame = LinuxFrame(Mock())
        self.assertFalse(frame.command("close"))
        frame.ready = True
        frame._glib = Mock()
        frame._glib.idle_add.side_effect = lambda fn: self.assertFalse(fn())
        w = frame.window.native
        w.is_maximized.return_value = False
        frame.command("toggle")
        w.maximize.assert_called_once()
        w.is_maximized.return_value = True
        frame.command("toggle")
        w.unmaximize.assert_called_once()
        frame._press = (35, 40, 123)
        frame.command("drag")
        frame.command("drag")
        w.begin_move_drag.assert_called_once_with(1, 35, 40, 123)
        frame.command("min")
        w.iconify.assert_called_once()
        frame.command("close")
        w.close.assert_called_once()
        w.destroy.assert_not_called()
