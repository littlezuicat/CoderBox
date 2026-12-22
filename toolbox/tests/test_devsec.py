# -*- coding: utf-8 -*-
"""设备安全的“服务可用性”：偶发断开要重试，连续失败才算不可访问；不拿官网首页当判断依据。"""
import unittest
from unittest import mock

import sftpstub  # noqa: F401
from majing.core import devsec


class AvailTest(unittest.TestCase):
    def run_avail(self, fails):
        """fails：{地址里的域名: 前几次失败}。返回 (结果, 请求过的地址)。"""
        left, seen = dict(fails), []

        def trace(url, timeout):
            host = url.split("/")[2]
            seen.append(host)
            if left.get(host, 0) > 0:
                left[host] -= 1
                raise OSError("EOF occurred in violation of protocol")
            return {"ip": "1.2.3.4", "loc": "tw", "ms": 100}

        with mock.patch.object(devsec, "_trace", trace), mock.patch.object(devsec, "_get", side_effect=OSError("离线")):
            return devsec.avail(), seen

    def test_retry_once(self):
        res, seen = self.run_avail({"api.anthropic.com": 1})
        self.assertEqual([s["ok"] for s in res["sites"]], [True, True])
        self.assertEqual(seen.count("api.anthropic.com"), 2)

    def test_really_down(self):
        res, _ = self.run_avail({"api.anthropic.com": 9})
        self.assertEqual([(s["name"], s["ok"]) for s in res["sites"]], [("claude.ai", True), ("api.anthropic.com", False)])
        self.assertIsNone(res["status"])

    def test_not_homepage(self):
        _, seen = self.run_avail({})
        self.assertNotIn("www.anthropic.com", seen)


if __name__ == "__main__":
    unittest.main()
