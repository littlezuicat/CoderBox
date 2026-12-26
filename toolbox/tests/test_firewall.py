# -*- coding: utf-8 -*-
"""防火墙放行：不确认就不安装；老用户拒绝就退出；没人理会、系统不让弹的不能把人关在外面。"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import sftpstub  # noqa: F401  （把 py 目录放进 sys.path）
from majing import firewall, installer
from majing.cli import setup
from majing.settings import settings

EXE = r"C:\Users\a\AppData\Local\Programs\ClaudeToolbox\ClaudeToolbox.exe"
ALLOW = "v2.33|Action=Allow|Active=TRUE|Dir=In|App=%s|Name=x|" % EXE.lower()


def ask_rule(proto, *profs, action="Allow"):
    """Windows 弹窗里点了以后留下的规则"""
    return "v2.10|Action=%s|Active=TRUE|Dir=In|Protocol=%d|%sApp=%s|Name=x|Desc=x|" % (action, proto, "".join("Profile=%s|" % p for p in profs), EXE)


@unittest.skipUnless(sys.platform == "win32", "路径按 Windows 规则比较")
class RuleTest(unittest.TestCase):
    def ok(self, *rules):
        return firewall.allowed(EXE, rules)

    def test_allowed(self):
        self.assertTrue(self.ok(ALLOW))
        self.assertTrue(self.ok(ask_rule(6, "Private", "Public"), ask_rule(17, "Private", "Public")))
        self.assertTrue(self.ok(*[ask_rule(p, f) for p in (6, 17) for f in ("Private", "Public")]))

    def test_not_allowed(self):
        self.assertFalse(self.ok())
        self.assertFalse(self.ok(ask_rule(6, "Public"), ask_rule(17, "Public")), "换到专用网络还会弹")
        self.assertFalse(self.ok(ask_rule(6, "Private", "Public")), "UDP 还会弹")
        self.assertFalse(self.ok(ALLOW, ask_rule(6, "Public", action="Block")), "阻止优先")
        for a, b in (("Active=TRUE", "Active=FALSE"), ("Dir=In", "Dir=Out"), ("ClaudeToolbox.exe".lower(), "other.exe"), ("|Name", "|LPort=22|Name")):
            self.assertFalse(self.ok(ALLOW.replace(a, b)), b)

    @unittest.skipUnless(sys.platform == "win32", "只有 Windows 有")
    def test_real_registry_and_paths(self):
        on, rules = firewall._read()
        self.assertGreater(len(rules), 20)
        self.assertFalse(firewall.allowed(r"C:\none\ClaudeToolbox.exe", rules))
        from majing.core import rdesk
        self.assertEqual(firewall.targets(EXE)[1], rdesk._unpacked_exe())
        r = firewall._rule(EXE)                                    # 真的系统接口，只建对象不加进去
        self.assertEqual((r.ApplicationName, r.Protocol, r.Direction, r.Action, r.Enabled), (EXE, 256, 1, 1, True))


DESK = r"C:\Users\a\AppData\Local\MajingToolbox\rustdesk_home\AppData\Local\rustdesk\rustdesk.exe"
DESK_ALLOW = "v2.33|Action=Allow|Active=TRUE|Dir=In|App=%s|Name=x|" % DESK
DESK_SHUT = "v2.33|Action=Block|Active=TRUE|Dir=In|Protocol=6|LPort=21118|App=%s|Name=x|" % DESK


@unittest.skipUnless(sys.platform == "win32", "路径按 Windows 规则比较")
class PlainPortTest(unittest.TestCase):
    """远程桌面的明文端口要挡住，又不能把放行误当成没放行。"""

    def test_closed(self):
        self.assertTrue(firewall.allowed(DESK, [DESK_ALLOW, DESK_SHUT]))
        self.assertTrue(firewall.closed(DESK, [DESK_ALLOW, DESK_SHUT]))
        for a, b in (("Block", "Allow"), ("Active=TRUE", "Active=FALSE"), ("LPort=21118", "LPort=22"), ("rustdesk.exe", "x.exe"), ("|Name", "|Profile=Public|Name"), ("|Name", "|RA4=1.2.3.4|Name")):
            self.assertFalse(firewall.closed(DESK, [DESK_ALLOW, DESK_SHUT.replace(a, b)]), b)

    def test_real_rule_object(self):
        r = firewall._shut(DESK)
        self.assertEqual((r.ApplicationName, r.Protocol, r.LocalPorts, r.Direction, r.Action, r.Enabled), (DESK, 6, "21118", 1, 0, True))


class Rule:
    def __init__(self, name, app, action=1, direction=1):
        self.Name, self.ApplicationName, self.Action, self.Direction = name, app, action, direction


class Rules(list):
    def Add(self, r):
        self.append(r)

    def Remove(self, name):                                        # 和系统一样：重名的删掉第一个
        del self[[r.Name for r in self].index(name)]


@unittest.skipUnless(sys.platform == "win32", "只有 Windows 有")
class AddTest(unittest.TestCase):
    def test_replaces_block_and_keeps_others(self):
        import win32com.client
        other = Rule("claudetoolbox.exe", r"D:\other\claudetoolbox.exe", action=0)
        mine = Rule("claudetoolbox.exe", EXE.lower(), action=1)
        rules = Rules([other, Rule("claudetoolbox.exe", EXE.lower(), action=0), mine, Rule("码境工具箱", EXE), Rule("没有程序的", None)])
        real = win32com.client.Dispatch
        with mock.patch.object(win32com.client, "Dispatch", lambda n: mock.Mock(Rules=rules) if n.endswith("Policy2") else real(n)):
            firewall.add([EXE])
        self.assertEqual([r.Name for r in rules], ["claudetoolbox.exe", "claudetoolbox.exe", "没有程序的", "码境工具箱"])
        self.assertIs(rules[0], other)
        self.assertIs(rules[1], mine)
        self.assertEqual(rules[-1].Action, 1)


    def test_desk_gets_both(self):
        import win32com.client
        rules = Rules([Rule("rustdesk.exe", DESK.lower(), action=0)])
        real = win32com.client.Dispatch
        with mock.patch.object(win32com.client, "Dispatch", lambda n: mock.Mock(Rules=rules) if n.endswith("Policy2") else real(n)):
            firewall.add([DESK])
            firewall.add([DESK])
        self.assertEqual([(r.Name, r.Action) for r in rules], [("码境工具箱远程桌面", 1), (firewall.DESK_RULE, 0)], "再加一次也不会越积越多")


@unittest.skipUnless(sys.platform == "win32", "路径按 Windows 规则比较")
class AskTest(unittest.TestCase):
    def setUp(self):
        self.rules, self.now, self.asked, self.data = [], 0.0, [], {}
        for obj, name, val in ((firewall.sys, "platform", "win32"), (firewall, "_read", lambda: (True, self.rules)), (firewall, "targets", lambda e: [e]), (firewall.time, "time", lambda: self.now),
                               (settings, "get", lambda k, d=None: self.data.get(k, d)), (settings, "set", self.data.__setitem__)):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)

    def answer(self, secs, ret, *rules):
        def run(argv):
            self.asked.append(argv)
            self.now += secs
            self.rules.extend(rules)
            return ret
        with mock.patch.object(setup, "run_admin", run):
            return firewall.ask(EXE)

    NO = {"ok": False, "cancelled": True}

    def test_yes_then_never_again(self):
        self.assertEqual(self.answer(5, {"ok": True, "code": 0}, ALLOW), "ok")
        self.assertEqual(self.asked, [["self", "firewall", EXE]])
        self.assertEqual(self.answer(5, self.NO), "ok")
        self.assertEqual(len(self.asked), 1, "放行过就不再弹")

    def test_no(self):
        self.assertEqual(self.answer(3, self.NO), "refused")
        self.assertTrue(firewall.need(EXE), "下次打开还要确认")

    def test_nobody_there(self):
        self.assertEqual(self.answer(120, self.NO), "timeout")
        self.assertTrue(firewall.need(EXE))

    def test_cannot_ask_or_cannot_add(self):
        for secs, ret in ((0.05, self.NO), (4, {"ok": False, "code": 1}), (0.1, {"ok": False, "error": "x"})):
            self.data.clear()
            self.assertEqual(self.answer(secs, ret), "failed")
            self.assertFalse(firewall.need(EXE), "加不上就别每次打开都拦着")

    def test_only_plain_port_left(self):
        """早就放行过的老用户：只多问一次，点“否”也照常能用，以后不再问。"""
        self.rules += [ALLOW, DESK_ALLOW]
        with mock.patch.object(firewall, "targets", lambda e: [e, DESK]):
            self.assertEqual(self.answer(120, self.NO), "ok")
            self.assertEqual(firewall.need(EXE), [DESK], "没人理会的下次再问")
            self.assertEqual(self.answer(3, self.NO), "ok")
            self.assertEqual(firewall.need(EXE), [])
            self.data.clear()
            self.assertEqual(self.answer(3, {"ok": True, "code": 0}, DESK_SHUT), "ok")
            self.assertEqual(firewall.need(EXE), [])
        self.assertEqual(self.asked[0], ["self", "firewall", DESK])

    def test_install_needs_confirm(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        to = os.path.join(d, "ClaudeToolbox")
        for res in ("refused", "timeout"):
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(firewall, "ask", lambda e: res):
                self.assertEqual(installer.install({"dir": to}, lambda *a: None), {"ok": False, "error": "没有管理员确认，没有安装。"})
            self.assertFalse(os.path.exists(to), "一个文件都不能留")


if __name__ == "__main__":
    unittest.main()
