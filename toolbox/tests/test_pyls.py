"""代码分析后端（pyls.py）里不用连服务器就能测的部分：换算语义着色、过滤报错、精简补全、路径和地址互转。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py"))
from majing.core import pyls

T = {n: i for i, n in enumerate(pyls._TYPES)}


def tok(*rows):
    """绝对位置 (行, 列, 长, 分类, 修饰) → LSP 的相对五元组"""
    out, pl, pc = [], 0, 0
    for ln, c, n, t, m in rows:
        out += [ln - pl, c - pc if ln == pl else c, n, T[t], m]
        pl, pc = ln, c
    return out


class Pyls(unittest.TestCase):
    def test_sem_keeps_positions(self):
        # 中间的关键字去掉以后，后面的位置不能错
        d = tok((0, 0, 2, "keyword", 0), (0, 3, 4, "variable", 0), (0, 8, 5, "keyword", 0), (0, 14, 3, "class", 0), (2, 0, 1, "keyword", 0), (2, 5, 4, "function", 0))
        self.assertEqual(pyls.sem(d), [0, 3, 4, 2, 0, 0, 11, 3, 0, 0, 2, 5, 4, 1, 0])

    def test_sem_readonly(self):
        ro = pyls._RO
        self.assertEqual([x for x in pyls.sem(tok((0, 0, 4, "variable", ro), (0, 9, 4, "property", ro), (0, 20, 4, "property", 0), (0, 30, 3, "decorator", 0)))[3::5]], [3, 4, 2])

    def test_diags(self):
        r = {"start": {"line": 1, "character": 2}, "end": {"line": 1, "character": 5}}
        rows = [{"range": r, "severity": 1, "message": "名字没定义", "code": "reportUndefinedVariable"},
                {"range": r, "severity": 1, "message": "没有匹配的重载", "code": "reportCallIssue"},
                {"range": r, "severity": 4, "message": "没用到", "tags": [1]},
                {"range": r, "severity": 3, "message": "随便说说"}]
        self.assertEqual(pyls.diags(rows), [{"r": [1, 2, 1, 5], "s": 1, "m": "名字没定义", "c": "reportUndefinedVariable"}, {"r": [1, 2, 1, 5], "s": 4, "m": "没用到", "t": [1], "c": ""}])

    def test_uri(self):
        p = "/home/a b/桌面/100%/x.py"
        self.assertEqual(pyls.path_of(pyls.uri(p)), p)
        self.assertEqual(pyls.path_of("file:///c%3A/Users/a.py"), "/C:/Users/a.py")       # 分析器回的盘符是小写的

    def test_stamp_changes_after_install(self):
        with tempfile.TemporaryDirectory() as d:
            s = object.__new__(pyls.LocalSession)
            s.alias, s.roots, s.libs = "x", {"/p": "py"}, ((), [])
            s._libs = lambda py: [d, os.path.join(d, "not-yet")]
            a = s._stamp()
            self.assertFalse(s._changed(a, s._stamp()))
            info = os.path.join(d, "not-yet", "pkg-1.dist-info")
            os.makedirs(info)                                     # 装到一半：文件夹和元数据已经解压出来
            os.mkdir(os.path.join(d, "not-yet", "pkg"))
            open(os.path.join(info, "RECORD"), "w").close()
            half = s._stamp()
            self.assertFalse(s._changed(a, half))
            os.rmdir(os.path.join(d, "not-yet", "pkg"))           # 半截的包卸掉了
            self.assertTrue(s._changed(half, s._stamp()))
            open(os.path.join(info, "INSTALLER"), "w").close()    # pip 最后才写
            self.assertTrue(s._changed(a, s._stamp()))

    def test_local_root(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "proj", "pkg"))
            open(os.path.join(d, "proj", "requirements.txt"), "w").close()
            root, venv = pyls.local_root(pyls._editor(os.path.join(d, "proj", "pkg", "a.py")), "")
            self.assertEqual((os.path.normcase(pyls._fs(root)), venv), (os.path.normcase(os.path.join(d, "proj")), ""))

    def test_slim(self):
        self.assertEqual(pyls.slim({"label": "AdamW", "kind": 7, "sortText": "09"}), {"l": "AdamW", "k": 7, "s": "09"})


if __name__ == "__main__":
    unittest.main()
