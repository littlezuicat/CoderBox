# -*- coding: utf-8 -*-
"""原版 RustDesk 窗口：设置写得对、窗口认得准；断网能重新接上，对方点断开就不再连回去。"""
import os
import shutil
import socket
import tempfile
import time
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import rdesk, rdesk_viewer as V


def _wait(fn, sec=4):
    end = time.time() + sec
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.02)
    return False


class PrefsTest(unittest.TestCase):
    def test_set_toml(self):
        t = "password = [\n    1,\n    2,\n]\nview_style = 'original'\n\n[options]\ncustom-fps = '30'\n\n[info]\nhostname = 'old'\n"
        t = V.set_toml(t, "", "view_style", "'adaptive'")
        t = V.set_toml(t, "", "image_quality", "'custom'")
        t = V.set_toml(t, "options", "custom-fps", "'60'")
        t = V.set_toml(t, "info", "hostname", "''")
        t = V.set_toml(t, "ui", "k", "'v'")
        self.assertEqual(t.count("view_style"), 1)
        self.assertLess(t.index("image_quality"), t.index("[options]"))       # 顶层的不能写进后面的段里
        self.assertIn("password = [\n    1,\n    2,\n]\n", t)                 # 别的设置原样留着
        self.assertIn("custom-fps = '60'", t)
        self.assertNotIn("old", t)
        self.assertTrue(t.endswith("[ui]\nk = 'v'\n"))
        t = V.set_toml(t, "", "password", "[3]")
        self.assertTrue("password = [3]\nview_style" in t, t)                 # 跨行的数组整段换掉
        self.assertNotIn("password", V.set_toml(t, "", "password", None))

    def test_prefs(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for name, target, lan, want in (("base64_MTI3LjAuMC4xOjUwMDA=", "127.0.0.1:5000", True, "'60'"), ("127.0.10.2", "127.0.10.2", True, "'60'"),
                                        ("123456789", "123456789/r", False, "'30'"), ("base64_MTIzNDU2Nzg5L3I=", "123456789/r", False, "'30'")):
            V.write_prefs(d, target, "实验'室", lan)
            with open(os.path.join(d, "peers", name + ".toml"), encoding="utf-8") as f:
                t = f.read()
            self.assertIn("custom-fps = " + want, t)
            self.assertIn("platform = 'Linux'", t)                            # 缺了会被客户端当成无效记录删掉
            self.assertIn("alias = '实验室'", t)                              # 引号去掉，不会把文件写坏
        with open(os.path.join(d, "RustDesk_local.toml"), encoding="utf-8") as f:
            self.assertIn("enable-confirm-closing-tabs = 'N'", f.read())


class ViewTest(unittest.TestCase):
    def test_pick(self):
        room = (2560, 1486)
        self.assertEqual(V.pick_view((1920, 1080), room), "original")
        self.assertEqual(V.pick_view(("3840", "2160"), room), "adaptive")
        self.assertEqual(V.pick_view((1920, 1080), (1920, 1012)), "adaptive")  # 一样大的屏，标签栏和任务栏一占就放不下
        self.assertEqual(V.pick_view(None, room), "original")
        self.assertEqual(V.pick_view((1920, 1080), None), "original")

    def test_written(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for view in ("adaptive", "original"):
            V.write_prefs(d, "127.0.10.2", "a", True, view)
            with open(os.path.join(d, "peers", "127.0.10.2.toml"), encoding="utf-8") as f:
                self.assertIn("view_style = '%s'" % view, f.read())

    def test_learn_size(self):
        info = 'x handle_peer_info :PeerInfo { username: "u", displays: [DisplayInfo { x: 0, y: -8, width: %d, height: %d, name: "D" }]\n'
        t = ("Session 127.0.10.2 start, x\n" + info % (1920, 1080) + "Session 127.0.10.3 start, x\n" + info % (3840, 2160)
             + "Session 127.0.10.4 start, x\n")
        self.assertEqual(V.size_in_log(t, "127.0.10.2"), (1920, 1080))
        self.assertEqual(V.size_in_log(t, "127.0.10.3"), (3840, 2160))
        self.assertIsNone(V.size_in_log(t, "127.0.10.4"))                     # 还没连上，不能拿别台的
        self.assertIsNone(V.size_in_log("Session 127.0.10.4 start, x\nSession 127.0.10.5 start, x\n" + info % (1, 1), "127.0.10.4"))
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.assertIsNone(V.known_size(d, "622"))
        V._learn_size(d, "622", (1920, 1080))
        V._learn_size(d, "worker", (3840, 2160))
        self.assertEqual((V.known_size(d, "622"), V.known_size(d, "worker")), ((1920, 1080), (3840, 2160)))


@unittest.skipUnless(os.name == "nt", "只有 Windows 有")
class TrayLockTest(unittest.TestCase):
    def test_hold(self):
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenMutexW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]

        def there():
            h = k.OpenMutexW(0x100000, False, "Local\\RustDesk_tray")
            if h:
                k.CloseHandle(h)
            return bool(h)
        if there():
            self.skipTest("本机已经有 RustDesk 托盘")
        self.addCleanup(rdesk._drop_tray_lock)
        rdesk._hold_tray_lock()
        self.assertTrue(there())
        rdesk._drop_tray_lock()
        self.assertFalse(there())


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.wins = []
        p = mock.patch.object(V, "_scan", lambda exe, fresh=False: list(self.wins))
        p.start()
        self.addCleanup(p.stop)
        V._CLAIMED.clear()

    def test_two_hosts(self):
        a, b = V.ViewerSession("x", "127.0.10.2", "worker"), V.ViewerSession("x", "127.0.10.3", "worker2")
        self.wins = [(1, 9, "worker2 - Remote Desktop - RustDesk")]
        self.assertIsNone(a.poll())
        self.assertEqual(a.hwnd, 0)                                           # worker 不能认走 worker2 的窗口
        self.assertIsNone(b.poll())
        self.assertEqual(b.hwnd, 1)
        self.wins.append((2, 9, "worker@pc - Remote Desktop - RustDesk"))
        a.poll()
        self.assertEqual(a.hwnd, 2)
        self.wins.pop(0)
        self.assertEqual(b.poll(), 0)
        self.assertIsNone(a.poll())

    def test_never_opened(self):
        s = V.ViewerSession("x", "1", "a")
        s.t0 -= V.START_GRACE + 1
        self.assertEqual(s.poll(), 1)


class _Viewer:
    def __init__(self):
        self.code, self.by_peer = None, False

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 0


class BridgeTest(unittest.TestCase):
    """本机的桥：左边是原版客户端，右边是对方连回来的那条。"""

    def setUp(self):
        self.b = rdesk.RevBridge()
        self.addCleanup(self.b.close)
        self.b.viewer = _Viewer()
        self.dials = 0
        self.far = []
        self.b.redial = self._dial

    def _dial(self):
        self.dials += 1
        s = socket.create_connection(("127.0.0.1", self.b.lan_port), 3)
        s.sendall(self.b.token.encode())
        self.addCleanup(s.close)
        self.far.append(s)

    def _client(self):
        host, _, port = self.b.target.partition(":")
        c = socket.create_connection((host, int(port or rdesk.DIRECT_PORT)), 3)
        c.settimeout(6)
        self.addCleanup(c.close)
        self.assertTrue(_wait(lambda: self.far, 4), "没去叫对方连回来")
        far = self.far[-1]
        far.settimeout(6)
        self.assertEqual(far.recv(1), b"\x01")
        far.sendall(b"hi")
        self.assertEqual(c.recv(2), b"hi")
        return c, far

    def test_silence_reconnects(self):
        with mock.patch.object(rdesk, "VIEWER_IDLE", 0.5):
            c, _far = self._client()
            self.assertEqual(c.recv(1), b"")                                  # 没动静：挂断客户端，它自己会重连
            self.assertIsNone(self.b.viewer.poll())
            self.assertFalse(self.b.closed)
            self.far.clear()
            time.sleep(1.1)
            self._client()                                                    # 再连上来，又让对方拨了一次
        self.assertEqual(self.dials, 2)

    def test_peer_hangup_closes(self):
        c, far = self._client()
        with mock.patch.object(rdesk, "SETTLED", 0.3):
            time.sleep(0.4)
            far.close()
            _wait(lambda: self.b.closed)
        self.assertTrue(_wait(lambda: self.b.viewer.poll() == 0))
        self.assertTrue(self.b.viewer.by_peer)
        self.assertTrue(self.b.closed)
        c.close()

    def test_user_close_is_not_peer(self):
        c, _far = self._client()
        c.close()
        time.sleep(0.4)
        self.assertFalse(self.b.viewer.by_peer)
        self.assertFalse(self.b.closed)


if __name__ == "__main__":
    unittest.main()
