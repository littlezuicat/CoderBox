# -*- coding: utf-8 -*-
"""后端模块开头的 import 不许绕成圈（A 引 B、B 又引 A）：绕了圈，谁先被导入就可能报错。共用的东西放到 *_base 里。"""
import ast
import glob
import os
import unittest

PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py")


def graph():
    mods = {}
    for p in glob.glob(os.path.join(PY, "majing", "**", "*.py"), recursive=True):
        name = os.path.relpath(p, PY)[:-3].replace(os.sep, ".")
        mods[name[:-9] if name.endswith(".__init__") else name] = p
    g = {}
    for m, p in mods.items():
        with open(p, encoding="utf-8") as f:
            body = ast.parse(f.read()).body
        pkg = (m if p.endswith("__init__.py") else m.rpartition(".")[0]).split(".")
        to = set()
        for n in body:
            if isinstance(n, ast.Import):
                to |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                base = ".".join((pkg[:len(pkg) - n.level + 1] if n.level else []) + ([n.module] if n.module else []))
                subs = {base + "." + a.name for a in n.names}
                to |= {s if s in mods else base for s in subs}
        g[m] = sorted((to & set(mods)) - {m})
    return g


def find_cycle(g):
    done, path = set(), []

    def go(m):
        if m in path:
            return path[path.index(m):] + [m]
        if m in done:
            return None
        path.append(m)
        for x in g[m]:
            c = go(x)
            if c:
                return c
        path.pop()
        done.add(m)
        return None
    return next((c for c in map(go, sorted(g)) if c), None)


class CycleTest(unittest.TestCase):
    def test_no_cycle(self):
        g = graph()
        self.assertIn("majing.core.sshfs_base", g["majing.core.sshfs_ops"], "没扫到模块，检查本身失效了")
        c = find_cycle(g)
        self.assertIsNone(c, "绕圈了：" + " → ".join(c or []))

    def test_checker_finds_a_cycle(self):
        self.assertEqual(find_cycle({"a": ["b"], "b": ["c"], "c": ["a"]}), ["a", "b", "c", "a"])


if __name__ == "__main__":
    unittest.main()
