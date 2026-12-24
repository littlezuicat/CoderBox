# -*- coding: utf-8 -*-
"""Mac 被控悬浮窗里不依赖 AppKit 的部分：认进程、点在哪、计时。"""
import unittest

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing.core import brand_vec, rdesk_hud_mac as m

OURS = "/Users/a b/.local/share/MajingToolbox/rustdesk_home/RustDesk.app/Contents/MacOS/RustDesk"


class MacHudTest(unittest.TestCase):
    def test_only_our_processes(self):
        ps = "\n".join(["  12 %s --server" % OURS, " 340 %s --cm" % OURS, "  55 /Applications/RustDesk.app/Contents/MacOS/RustDesk --cm",
                        "  56 /Applications/RustDesk.app/Contents/MacOS/RustDesk --server", "  60 grep MajingToolbox/rustdesk_home/ --cm x", ""])
        self.assertEqual(m.our_pids(ps), [340])
        self.assertEqual(m.our_pids(ps, "--server"), [12])

    def test_hit(self):
        self.assertEqual([m.hit(249, 62, False), m.hit(266, 21, False), m.hit(100, 60, False), m.hit(5, 5, True)], ["disc", "fold", "", "ear"])

    def test_elapsed(self):
        self.assertEqual([m.fmt_elapsed(5), m.fmt_elapsed(65), m.fmt_elapsed(3661), m.fmt_elapsed(-3)], ["00:05", "01:05", "1:01:01", "00:00"])

    def test_logo(self):
        self.assertTrue(all(len(p) >= 6 and len(p) % 2 == 0 for _c, polys in brand_vec.SHAPES for p in polys))


if __name__ == "__main__":
    unittest.main()
