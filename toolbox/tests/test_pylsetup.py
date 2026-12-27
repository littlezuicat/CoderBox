"""自动装代码分析组件（pylsetup.py）：脚本在真 shell 里跑、分块推送能接着传、装不了的分得清、不乱删。不连服务器、不联网。"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py"))
from majing.core import pylsetup as P

SH = next((p for p in (r"C:\Program Files\Git\bin\bash.exe", shutil.which("sh") or "") if p and os.path.isfile(p)), None)
ME = "ab12cd34"


def wheel(rows):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in rows.items():
            z.writestr(n, d)
    return b.getvalue()


LS = wheel({"basedpyright/langserver.index.js": "x", "basedpyright/dist/a.js.map": "x" * 99, "basedpyright/langserver.py": "x", "basedpyright/dist/typeshed-fallback/os.pyi": "x", "x.dist-info/METADATA": "x"})
NODE = wheel({"nodejs_wheel/bin/node": "#!/bin/sh\necho v24\n", "nodejs_wheel/lib/big": "x"})


class Plan(unittest.TestCase):
    def test_plan(self):
        self.assertEqual(P.plan(["x86_64", "2.31", "5000", "python3"]), (P._NODE["x86_64"], "python3"))
        self.assertEqual(P.plan(["arm64", "2.39", "5000", "unzip"])[0], P._NODE["aarch64"])
        for bad in (["armv7l", "2.31", "5000", "python3"], ["x86_64", "2.17", "5000", "python3"], ["x86_64", "", "5000", "python3"], ["x86_64", "2.31", "5000", ""], []):
            self.assertRaises(P.Never, P.plan, bad)
        self.assertRaises(OSError, P.plan, ["x86_64", "2.31", "300", "python3"])          # 空间不够以后可能会够，不算永远装不了
        self.assertEqual(P.plan(["arm64", "", "5000", "unzip", "Darwin", "14.5"])[0], P._NODE["mac-arm64"])
        self.assertRaises(P.Never, P.plan, ["arm64", "", "5000", "unzip", "Darwin", "12.7"])

    def test_fill(self):
        for v in ("", "../x", "a b", "a;b", "$HOME", ".hid", "a/b", "a\n"):
            self.assertRaises(ValueError, P._fill, "@NAME@", NAME=v)
        self.assertRaises(ValueError, P._fill, "@NAME@ @SHA@", NAME="a")

    def test_version_matches(self):
        self.assertIn(P.VER, P._name(P._LS))


class Auto(unittest.TestCase):
    def setUp(self):
        self.keep, P._ST, self.n = P.install, {}, []
        self.addCleanup(lambda: setattr(P, "install", self.keep))

    def run_with(self, fn, n=2, **kw):
        P.install = lambda a: (self.n.append(a), fn())[1]
        for _ in range(n):
            P.auto("h", **kw)
        return len(self.n)

    def test_ok_once(self):
        self.assertEqual(self.run_with(lambda: False), 1)
        self.assertEqual(self.run_with(lambda: False, 1, again=True), 2)                   # 组件不见了要能重装

    def test_never_and_retry(self):
        def never():
            raise P.Never("x")

        def fail():
            raise OSError("x")
        self.assertEqual(self.run_with(never), 1)
        P.forget("h")
        self.assertEqual(self.run_with(fail), 2)
        P._ST["h"]["t"] -= P.RETRY + 1
        self.assertEqual(self.run_with(fail, 1), 3)

    def test_ready_only_when_new(self):
        got = []
        P.on_ready = got.append
        self.addCleanup(lambda: setattr(P, "on_ready", None))
        self.run_with(lambda: False, 1)
        P._ST.clear()
        self.run_with(lambda: True, 1)
        self.assertEqual(got, ["h"])

    def test_same_host_not_twice(self):
        go, inside = threading.Event(), threading.Event()
        P.install = lambda a: (self.n.append(a), inside.set(), go.wait(5), False)[-1]
        t = threading.Thread(target=P.auto, args=("h",))
        t.start()
        inside.wait(5)
        P.auto("h")
        go.set()
        t.join()
        self.assertEqual(len(self.n), 1)


@unittest.skipUnless(SH, "没有 sh")
class Shell(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.base = os.path.join(self.home, ".cache", "majing")

    def sh(self, script, *a, data=b"", home=None):
        env = {**os.environ, "HOME": (self.home if home is None else home).replace("\\", "/")}
        r = subprocess.run([SH, "-c", script, "sh", *a], input=data, capture_output=True, env=env, cwd=self.home, timeout=60)
        self.err = r.stderr.decode("utf-8", "replace")
        return r.stdout.decode("utf-8", "replace")

    def unpack(self, node=NODE):
        os.makedirs(os.path.join(self.base, "dl"), exist_ok=True)
        for n, d in (("ls.whl", LS), ("node.whl", node)):
            with open(os.path.join(self.base, "dl", n), "wb") as f:
                f.write(d)
        return self.sh(P._fill(P._UNPACK, VER=P.VER, ME=ME, LS="ls.whl", NODE="node.whl", TOOL="unzip" if os.name == "nt" else "python3"))

    def test_unpack(self):
        os.makedirs(os.path.join(self.base, "pyls-0.0.1"))                                 # 别的版本、别的文件都不许动
        os.makedirs(os.path.join(self.base, "pyls-%s" % P.VER, "half"))                    # 上次坏在半路的
        self.assertIn("MJDONE", self.unpack(), self.err)
        self.assertEqual(sorted(os.listdir(self.base)), ["pyls-0.0.1", "pyls-" + P.VER])
        d = os.path.join(self.base, "pyls-" + P.VER)
        self.assertTrue(os.path.isfile(os.path.join(d, "basedpyright", "dist", "typeshed-fallback", "os.pyi")))
        self.assertFalse(os.path.exists(os.path.join(d, "nodejs_wheel")))
        self.assertIn("MJHAVE", self.sh(P._fill(P._PROBE, VER=P.VER)))

    def test_unpack_bad_node(self):
        out = self.unpack(wheel({"nodejs_wheel/bin/node": "#!/bin/sh\necho no GLIBC >&2\nexit 1\n"}))
        self.assertIn("MJBAD\tno GLIBC", out)
        self.assertNotIn("MJDONE", out)
        self.assertEqual(os.listdir(self.base), ["dl"])                                    # 不留半成品

    def test_no_home_touches_nothing(self):
        with open(os.path.join(self.home, "mine"), "w") as f:
            f.write("x")
        self.assertNotIn("MJDONE", self.sh(P._fill(P._UNPACK, VER=P.VER, ME=ME, LS="a", NODE="b", TOOL="unzip"), home=self.home + "/none"))
        self.assertEqual(os.listdir(self.home), ["mine"])

    def push(self, data, sha=None, drop=()):
        p = os.path.join(self.home, "src.whl")
        with open(p, "wb") as f:
            f.write(data)
        item = ("x/a.whl", len(data), sha or hashlib.sha256(data).hexdigest())
        calls = []

        def run(c, cmd, b, timeout=0):
            calls.append(len(b))
            if len(calls) in drop:
                raise OSError("断了")
            return 0, self.sh(cmd[1], data=b), ""
        keep = P._run_stdin, P._local, P._sh, P.CHUNK
        P._run_stdin, P._local, P._sh, P.CHUNK = run, lambda i: p, lambda s: ("sh", s), 1000
        try:
            P._push(None, item, lambda s: P._fill(s, **{k: v for k, v in {"NAME": "a.whl", "SHA": item[2], "PART": "a.part"}.items() if "@%s@" % k in s}))
        finally:
            P._run_stdin, P._local, P._sh, P.CHUNK = keep
        return calls

    def test_push_resume(self):
        data = os.urandom(3500)
        self.assertRaises(OSError, self.push, data, drop=(4,))                             # 传了两块断开
        self.assertEqual(self.push(data), [0, 1000, 500, 0])                               # 接着传剩下的
        with open(os.path.join(self.base, "dl", "a.whl"), "rb") as f:
            self.assertEqual(f.read(), data)

    def test_push_bad_sum(self):
        self.assertRaises(OSError, self.push, b"x" * 1500, sha="0" * 64)
        self.assertEqual(os.path.getsize(os.path.join(self.base, "dl", "a.part")), 0)      # 坏的清空，下次从头来

    def test_fetch(self):
        src = os.path.join(self.home, "src.bin")
        with open(src, "wb") as f:
            f.write(b"hello")
        s = P._fill(P._FETCH, NAME="a.whl", PART="a.part", SHA=hashlib.sha256(b"hello").hexdigest())
        good = "file:///" + src.replace("\\", "/").lstrip("/")
        self.assertIn("MJGOT", self.sh(s, good + ".none", good))
        self.assertIn("MJGOT", self.sh(s))                                                 # 已经有了就不下
        bad = P._fill(P._FETCH, NAME="b.whl", PART="b.part", SHA="0" * 64)
        self.assertNotIn("MJGOT", self.sh(bad, good))


if __name__ == "__main__":
    unittest.main()
