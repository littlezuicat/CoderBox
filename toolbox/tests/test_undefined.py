# -*- coding: utf-8 -*-
"""补 test_names.py 查不到的一种：名字只在别的函数里导入过，这个函数里没有（设备发现就因此一直失败重试、空转吃 CPU）。按编译后的作用域查。"""
import builtins
import dis
import glob
import os
import types
import unittest

PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py")


def codes(c):
    yield c
    for k in c.co_consts:
        if isinstance(k, types.CodeType):
            yield from codes(k)


class Names(unittest.TestCase):
    def test_defined(self):
        bad, n = [], 0
        for p in glob.glob(os.path.join(PY, "**", "*.py"), recursive=True):
            with open(p, encoding="utf-8") as f:
                src = f.read()
            n += 1
            if "import *" not in src:
                bad += check(src, os.path.relpath(p, PY))
        self.assertGreater(n, 50)
        self.assertEqual(sorted(set(bad)), [])

    def test_catches(self):
        self.assertTrue(check("def f():\n    import a\ndef g():\n    return a.b\n", "x"))


def check(src, name):
    allc = list(codes(compile(src, name, "exec")))
    known = set(dir(builtins)) | {"__file__", "__builtins__", "__path__", "WindowsError"}
    for c in allc:
        known |= {i.argval for i in dis.get_instructions(c) if i.opname == "STORE_GLOBAL" or (c is allc[0] and i.opname == "STORE_NAME")}
    return ["%s:%s 用到没定义的 %s" % (name, c.co_firstlineno, i.argval)
            for c in allc for i in dis.get_instructions(c) if i.opname == "LOAD_GLOBAL" and i.argval not in known]


if __name__ == "__main__":
    unittest.main()
