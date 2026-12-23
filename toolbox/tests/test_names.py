# -*- coding: utf-8 -*-
"""查“用了没定义的名字”：少写一行 import 时离线测试都能过，一点到那个功能才报错（2.1.16 的远控就是这么坏的）。
按作用域查：别的函数里 import 过不算（devdisco 的上报循环就是这样漏掉的，同账号设备换了网一直不更新）。"""
import ast
import builtins
import os
import symtable
import unittest

PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py")
OK = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__path__", "__spec__", "WindowsError"}


def undefined(src, path, star=lambda node: set()):
    top = symtable.symtable(src, path, "exec")
    have = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()} | OK
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
            have |= star(n)

    def tables(t):
        yield t
        for c in t.get_children():
            yield from tables(c)
    for t in tables(top):
        have |= {s.get_name() for s in t.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return ["%s（%s，%d 行起）" % (s.get_name(), t.get_name(), t.get_lineno()) for t in tables(top) for s in t.get_symbols()
            if s.is_referenced() and (s.is_global() or t is top) and s.get_name() not in have]


class NamesTest(unittest.TestCase):
    def test_scope(self):
        self.assertTrue(undefined("def a():\n    import os\ndef b():\n    os.x\n", "x"))
        self.assertEqual(undefined("def a():\n    global g\n    g = 1\ndef b():\n    return [g for _ in 'x']\n", "x"), [])

    def test_all(self):
        def star(node):                                      # from x import * 带进来的名字
            import importlib
            m = importlib.import_module(("." * node.level) + (node.module or ""), "majing.core" if node.level else None)
            return set(dir(m))
        bad = []
        for d, _, fs in os.walk(PY):
            for f in fs:
                if f.endswith(".py"):
                    p = os.path.join(d, f)
                    with open(p, encoding="utf-8-sig") as h:
                        bad += ["%s: %s" % (os.path.relpath(p, PY), x) for x in undefined(h.read(), p, star)]
        self.assertEqual(bad, [], "这些名字没有定义")


if __name__ == "__main__":
    unittest.main()
