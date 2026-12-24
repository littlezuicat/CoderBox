# -*- coding: utf-8 -*-
"""这台电脑的名字：随机的是四字中文，自动起的英文名换掉，自己起的不动。"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py"))
from majing.core import myname  # noqa: E402


class T(unittest.TestCase):
    def setUp(self):
        self.d = {}
        p = mock.patch.object(myname, "settings", mock.Mock(get=lambda k, *a: self.d.get(k), set=self.d.__setitem__))
        p.start()
        self.addCleanup(p.stop)

    def test_random_is_short_chinese_and_stays(self):
        n = myname.get()
        self.assertRegex(n, "^[\u4e00-\u9fff]{4}$")
        self.assertEqual([myname.get() for _ in range(5)], [n] * 5)
        for _ in range(300):
            self.assertRegex(myname.roll(), "^[\u4e00-\u9fff]{4}$")

    def test_old_random_english_is_replaced(self):
        for old in ("clevermaple42", "happypotato27", "sleepykitten316"):
            self.d["nickname"] = old
            self.assertRegex(myname.get(), "^[\u4e00-\u9fff]{4}$", old)

    def test_own_name_is_kept(self):
        for own in ("zuicat", "实验室 3 号机", "clevermaple", "myhappypotato27", "HappyPotato27", "快乐的土豆"):
            self.assertEqual(myname.put(own), own)
            self.assertEqual(myname.get(), own)


if __name__ == "__main__":
    unittest.main()
