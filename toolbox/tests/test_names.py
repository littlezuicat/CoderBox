# -*- coding: utf-8 -*-
"""查“用了没定义的名字”：少写一行 import 时离线测试都能过，一点到那个功能才报错（2.1.16 的远控就是这么坏的）。"""
import ast
import builtins
import os
import unittest

PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py")
OK = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__path__", "__spec__", "WindowsError"}


def bound(tree):
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            out.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, ast.alias):
            out.add((n.asname or n.name).split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            out.update(n.names)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            out.add(n.name)
    return out


class NamesTest(unittest.TestCase):
    def test_all(self):
        trees = {}
        for d, _, fs in os.walk(PY):
            for f in fs:
                if f.endswith(".py"):
                    p = os.path.join(d, f)
                    with open(p, encoding="utf-8-sig") as h:
                        trees[os.path.normcase(os.path.abspath(p))] = ast.parse(h.read(), p)

        def star(path, node):                                # from .x import * 带进来的名字
            base = os.path.dirname(path)
            for _ in range(max(0, node.level - 1)):
                base = os.path.dirname(base)
            mod = (node.module or "").split(".")
            root = base if node.level else os.path.normcase(os.path.abspath(PY))
            t = os.path.join(root, *mod)
            return next((q for q in (t + ".py", os.path.join(t, "__init__.py")) if q in trees), None)

        def names(path, seen=()):
            got = bound(trees[path])
            for n in ast.walk(trees[path]):
                if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
                    q = star(path, n)
                    if q and q not in seen:
                        got |= names(q, seen + (path,))
            return got

        bad = []
        for p, t in trees.items():
            have = names(p) | OK
            bad += ["%s:%d %s" % (os.path.relpath(p, PY), n.lineno, n.id) for n in ast.walk(t)
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in have]
        self.assertEqual(bad, [], "这些名字没有定义")


if __name__ == "__main__":
    unittest.main()
