# -*- coding: utf-8 -*-
"""主机列表里的“本机”：进程里自己连自己。文件只动自己建的临时目录；进回收站的马上还原回来。"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "py"))
import paramiko  # noqa: E402

from majing.core import hostcheck, localhost, sshconn, sshfs, sshfs_ops, sshhosts, sshterm  # noqa: E402

ME = localhost.ALIAS
WIN = sys.platform == "win32"


def junction(link, target):
    subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True, stdout=subprocess.DEVNULL)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mj 本机 ")
        self.p = localhost.shown(os.path.realpath(self.d))

    def tearDown(self):
        shutil.rmtree(self.d, True)

    def put(self, rel, data=b"x"):
        f = os.path.join(self.d, *rel.split("/"))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as h:
            h.write(data)
        return f

    def names(self, rel=""):
        r = sshfs.fs_list(ME, self.p + ("/" + rel if rel else ""))
        self.assertTrue(r["ok"], r)
        return {e["name"]: e for e in r["entries"]}


class Connect(Base):
    def test_only_our_password_gets_in(self):
        """别的程序抢到套接字也没用：密码、公钥、键盘交互都进不来。"""
        for how in ("password", "none", "key"):
            import socket
            a, b = socket.socketpair()
            srv = localhost.sshserver._Transport(b)
            srv.add_server_key(localhost._host_key())
            srv.start_server(event=threading.Event(), server=localhost._Iface("right"))
            t = paramiko.Transport(a)
            t.start_client(timeout=10)
            try:
                with self.assertRaises(paramiko.SSHException):
                    if how == "password":
                        t.auth_password("local", "wrong", fallback=False)
                    elif how == "none":
                        t.auth_none("local")
                    else:
                        t.auth_publickey("local", paramiko.ECDSAKey.generate())
                self.assertFalse(t.is_authenticated())
            finally:
                t.close()
                srv.close()

    def test_not_in_ssh_config(self):
        """不碰 ssh 配置：列表里没有它，备注、置顶都动不了，也不写 known_hosts。"""
        c, via = sshhosts.connect(sshhosts._params(ME))
        c.close()
        self.assertEqual(via, "key")
        self.assertNotIn(ME, [h["alias"] for h in sshhosts.list_hosts()])
        self.assertRaises(ValueError, sshhosts.set_remark, ME, "x")
        self.assertRaises(ValueError, sshhosts.set_pinned, ME, True)
        self.assertFalse(os.path.exists(os.path.join(sshhosts.ssh_dir(), "known_hosts")))

    def test_check_never_connects(self):
        old, localhost.connect = localhost.connect, None
        try:
            r = hostcheck.check(ME, True)
        finally:
            localhost.connect = old
        self.assertTrue(r["ok"] and r["internal"])

    def test_command_and_os(self):
        c = sshhosts.exec_client(ME)
        self.assertEqual(sshconn.detect_os(c), localhost.OS_NAME)
        code, out, _ = sshconn._run(c, "echo 你好")
        self.assertEqual((code, out.strip()), (0, "你好"))
        self.assertEqual(sshconn._run(c, "exit 3")[0], 3)

    def test_closing_leaves_nothing_running(self):
        n = threading.active_count()
        for _ in range(3):
            localhost.connect().close()
        end = time.time() + 5
        while threading.active_count() > n and time.time() < end:
            time.sleep(0.05)
        self.assertLessEqual(threading.active_count(), n)


class Terminal(Base):
    def test_two_terminals(self):
        """汉字不乱码；一个终端改大小、关掉，不影响另一个。"""
        got, ev = {}, threading.Event()

        def data(i, s):
            got[i] = got.get(i, "") + s
        a = sshterm.term_open(ME, 100, 30, data, lambda *x: ev.set())
        b = sshterm.term_open(ME, 100, 30, data, lambda *x: None)
        self.assertTrue(a["ok"] and b["ok"], (a, b))

        def say(t, text):
            got[t] = ""
            sshterm.term_input(t, "echo 1%s2\r" % text if WIN else "echo 1%s2\n" % text)
            end = time.time() + 15
            while got[t].count("1%s2" % text) < 2 and time.time() < end:
                time.sleep(0.05)
            self.assertGreaterEqual(got[t].count("1%s2" % text), 2, got[t])
        try:
            say(a["id"], "汉字测试")
            say(b["id"], "第二个")
            self.assertEqual(len(localhost._RUN._ptys), 2)
            sshterm.term_resize(a["id"], 60, 20)
            sshterm.term_close(a["id"])
            self.assertTrue(ev.wait(10))
            end = time.time() + 5
            while len(localhost._RUN._ptys) > 1 and time.time() < end:
                time.sleep(0.05)
            self.assertEqual(len(localhost._RUN._ptys), 1)
            say(b["id"], "还在")
        finally:
            sshterm.term_close(a["id"])
            sshterm.term_close(b["id"])


class Files(Base):
    def test_save_and_conflict(self):
        r = sshfs.fs_write_text(ME, self.p + "/甲.txt", "一\n", base_rev="new")
        self.assertTrue(r["ok"], r)
        self.put("甲.txt", "别人改的".encode())
        r2 = sshfs.fs_write_text(ME, self.p + "/甲.txt", "二\n", base_rev=r["rev"])
        self.assertTrue(r2.get("conflict"), r2)
        self.assertEqual(sorted(os.listdir(self.d)), ["甲.txt"])

    def test_copy_and_move(self):
        self.put("a/b/1.txt", b"1")
        os.makedirs(os.path.join(self.d, "to"))
        r = sshfs.fs_copy(ME, self.p, ["a"], self.p + "/to")
        self.assertTrue(r["ok"], r)
        r = sshfs.fs_copy(ME, self.p, ["a"], self.p + "/to")
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "to"))), ["a", "a (2)"])
        r = sshfs.fs_move_to(ME, [self.p + "/a"], self.p + "/to")
        self.assertTrue(r["ok"], r)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "to"))), ["a", "a (2)", "a (3)"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "a")))

    def test_move_across_drives(self):
        """换盘 = 复制完整了再删原来的；复制到一半出错，原来的一个都不能少。"""
        self.put("a/1.txt", b"1")
        self.put("a/2.txt", b"2")
        src, dst = self.p + "/a", self.p + "/b"
        old, localhost._drive = localhost._drive, lambda p: "Z:" if p.endswith("b") else "C:"
        try:
            real_copy, shutil.copytree = shutil.copytree, lambda s, d, **k: (os.makedirs(d), (_ for _ in ()).throw(OSError("满了")))
            try:
                self.assertRaises(OSError, localhost.move, src, dst)
            finally:
                shutil.copytree = real_copy
            self.assertEqual(sorted(os.listdir(self.d)), ["a"])
            self.assertEqual(sorted(os.listdir(os.path.join(self.d, "a"))), ["1.txt", "2.txt"])
            localhost.move(src, dst)
            self.assertEqual(sorted(os.listdir(self.d)), ["b"])
            self.assertEqual(sorted(os.listdir(os.path.join(self.d, "b"))), ["1.txt", "2.txt"])
        finally:
            localhost._drive = old


@unittest.skipUnless(WIN, "只有 Windows 走这条路")
class Windows(Base):
    def test_delete_never_follows_junction(self):
        """删掉联接本身，指向的那边一个文件都不能少。"""
        self.put("真的/宝贝.txt")
        os.makedirs(os.path.join(self.d, "删"))
        junction(os.path.join(self.d, "删", "联接"), os.path.join(self.d, "真的"))
        e = self.names("删")["联接"]
        self.assertTrue(e.get("link") and e["dir"], e)
        self.assertEqual(list(self.names("删/联接")), ["宝贝.txt"])
        r = sshfs.fs_delete(ME, self.p, ["删"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(os.listdir(self.d), ["真的"])
        self.assertEqual(os.listdir(os.path.join(self.d, "真的")), ["宝贝.txt"])

    def test_move_across_drives_never_follows_junction(self):
        self.put("真的/宝贝.txt")
        os.makedirs(os.path.join(self.d, "删"))
        junction(os.path.join(self.d, "删", "联接"), os.path.join(self.d, "真的"))
        localhost._wipe(os.path.join(self.d, "删"))
        self.assertEqual(os.listdir(os.path.join(self.d, "真的")), ["宝贝.txt"])

    def test_delete_readonly(self):
        os.chmod(self.put("git/对象"), 0o444)
        r = sshfs.fs_delete(ME, self.p, ["git"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(os.listdir(self.d), [])

    def test_recycle_bin_round_trip(self):
        self.put("夹/里面.txt", b"123")
        self.put("单个.txt", b"456")
        if not localhost._bin_ok(os.path.splitdrive(self.d)[0]):
            self.skipTest("这个盘没有回收站")
        r = sshfs.fs_trash(ME, self.p, ["夹", "单个.txt"])
        self.assertTrue(r["ok"] and not r["big"], r)
        self.assertEqual(os.listdir(self.d), [])
        self.assertEqual(len(r["pairs"]), 2, r)
        self.assertTrue(all(localhost.in_bin(t) for _, t in r["pairs"]), r)
        b = sshfs.fs_restore(ME, r["pairs"])
        self.assertTrue(b["ok"], b)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(["夹", "单个.txt"]))
        with open(os.path.join(self.d, "夹", "里面.txt"), "rb") as f:
            self.assertEqual(f.read(), b"123")
        for _, t in r["pairs"]:
            d, n = os.path.split(localhost.real(t))
            self.assertFalse(os.path.exists(os.path.join(d, "$I" + n[2:])))

    def test_no_bin_asks_first(self):
        """没有回收站的盘、超过 100MB 的：什么都不删，交给界面问。"""
        self.put("a.txt")
        old, localhost._bin_ok = localhost._bin_ok, lambda d: False
        try:
            r = sshfs.fs_trash(ME, self.p, ["a.txt"])
        finally:
            localhost._bin_ok = old
        self.assertTrue(r["ok"] and r["big"] and r["nobin"], r)
        lim, sshfs_ops.TRASH_LIMIT = sshfs_ops.TRASH_LIMIT, 0
        try:
            self.assertTrue(sshfs.fs_trash(ME, self.p, ["a.txt"])["big"])
        finally:
            sshfs_ops.TRASH_LIMIT = lim
        self.assertEqual(os.listdir(self.d), ["a.txt"])

    def test_search(self):
        self.put("src/甲.py", "import os\nprint('你好 World')\n".encode())
        self.put("src/旧.txt", "你好，老编码\r\n".encode("gbk"))
        self.put("node_modules/x.py", "你好".encode())
        self.put("图.bin", b"\0\0" + "你好".encode())
        f = sshfs.fs_search_files(ME, self.p)
        self.assertEqual(sorted(f["files"]), sorted(["图.bin", "src/甲.py", "src/旧.txt"]))
        hits = lambda *a, **k: sorted((m["path"], m["line"], m["text"]) for m in sshfs.fs_search_text(ME, self.p, *a, **k)["matches"])
        self.assertEqual(hits("你好"), sorted([("src/甲.py", 2, "print('你好 World')"), ("src/旧.txt", 1, "你好，老编码")]))
        self.assertEqual(len(hits("world")), 1)
        self.assertEqual(hits("world", case=True), [])
        self.assertEqual(hits("Worl", word=True), [])
        self.assertEqual(len(hits(r"^import \w+$", regex=True)), 1)
        self.assertEqual(len(hits("你好", includes=["*.py"])), 1)
        self.assertEqual(len(hits("你好", excludes=["*.py"])), 1)
        r = sshfs.fs_search_text(ME, self.p, "(", regex=True)
        self.assertIn("正则", r["error"])


@unittest.skipUnless(sys.platform == "win32", "只有 Windows 有 DLL 搜索目录")
class OwnDllsTest(unittest.TestCase):
    def test_child_does_not_inherit(self):
        """打包后的程序设的 DLL 搜索目录不能传给终端里的程序，启动完自己的要还原。"""
        import ctypes
        import subprocess
        from majing.core import winopen
        k = ctypes.WinDLL("kernel32")
        ask = "import ctypes;print(ctypes.WinDLL('kernel32').GetDllDirectoryW(0,None))"
        run = lambda: int(subprocess.run([sys.executable, "-c", ask], capture_output=True, text=True).stdout)          # noqa: E731
        self.addCleanup(k.SetDllDirectoryW, None)
        k.SetDllDirectoryW("C:\\Windows\\Fonts")
        self.assertGreater(run(), 1)
        with winopen.own_dlls():
            self.assertLessEqual(run(), 1)
        self.assertGreater(k.GetDllDirectoryW(0, None), 1)


if __name__ == "__main__":
    unittest.main()
