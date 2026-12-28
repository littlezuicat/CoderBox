# -*- coding: utf-8 -*-
"""共享连接的端到端加密：真的中转程序 + 真的被控服务 + 真的主控代码，都在本机回环上跑。
重点看中转作恶时会怎样：冒充对方、抄公钥、直接说登录成功，都不能让主控把东西交出去，也不能让它进被控。"""
import importlib.util
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="mje2e_")
os.environ["APPDATA"] = TMP                                  # 必须在导入前：绝不能写到用户真实的设置和 ~/.ssh
os.environ["CLAUDE_SSH_DIR"] = os.path.join(TMP, "ssh")
os.environ["DATA_DIR"] = os.path.join(TMP, "relay")
os.environ["AUTH_ME_URL"] = "http://127.0.0.1:9/none"
os.makedirs(os.environ["CLAUDE_SSH_DIR"])
os.makedirs(os.environ["DATA_DIR"])

import sftpstub  # noqa: E402,F401
import paramiko  # noqa: E402
from majing.core import hosttransfer, rdesk, sharelan, sharelink, sharetunnel, sshconf, sshconn, sshhosts, sshserver, sshshare  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("tb_relay_e2e", os.path.join(ROOT, "deploy", "share-relay", "relay.py"))
relay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(relay)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


def new_key():
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import ed25519
    import io
    pem = ed25519.Ed25519PrivateKey.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()).decode()
    return paramiko.Ed25519Key.from_private_key(io.StringIO(pem))


def until(fn, secs=8):
    end = time.time() + secs
    while time.time() < end:
        r = fn()
        if r:
            return r
        time.sleep(0.03)
    raise AssertionError("等不到")


def tunnel(ip, port):
    """假的公网隧道：和线上一样，在每条连接最前面写上来源 IP 再转给中转。返回新端口。"""
    ls = socket.create_server(("127.0.0.1", 0))
    a = socket.inet_aton(ip)
    head = b"\r\n\r\n\x00\r\nQUIT\n\x21\x11\x00\x0c" + a + a + b"\x00\x01\x00\x02"

    def pipe(x, y):
        try:
            while True:
                d = x.recv(65536)
                if not d:
                    break
                y.sendall(d)
        except OSError:
            pass
        for s in (x, y):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def loop():
        while True:
            try:
                c, _ = ls.accept()
            except OSError:
                return
            u = socket.create_connection(("127.0.0.1", port), 5)
            u.sendall(head)
            for x, y in ((c, u), (u, c)):
                threading.Thread(target=pipe, args=(x, y), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return ls


class Base(unittest.TestCase):
    IP = ""                                                      # 被控和主控从哪个 IP 来；空的就是中转不知道 IP

    def setUp(self):
        for f in os.listdir(os.environ["CLAUDE_SSH_DIR"]):
            os.remove(os.path.join(os.environ["CLAUDE_SSH_DIR"], f))
        for f in ("known_hosts", "share_members.json", "share_tunnel_known_hosts", "host_pool.json"):
            p = os.path.join(sshconf._data_dir(), f)
            if os.path.exists(p):
                os.remove(p)
        relay.DEVICES.clear()
        relay.DIALS.clear()
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(20)
        self.addCleanup(ls.close)
        hk = new_key()

        def loop():
            while True:
                try:
                    c, a = ls.accept()
                except OSError:
                    return
                threading.Thread(target=relay.serve, args=(c, a, hk), daemon=True).start()
        threading.Thread(target=loop, daemon=True).start()
        self.port = port = ls.getsockname()[1]
        if self.IP:
            tun = tunnel(self.IP, port)
            self.addCleanup(tun.close)
            port = tun.getsockname()[1]
        for p in (mock.patch.dict(sharetunnel.CFG, {"host": "127.0.0.1", "port": port}), mock.patch.object(relay, "PROXY", bool(self.IP)),
                  mock.patch.object(sharelan, "ENABLED", False),
                  mock.patch.object(rdesk, "stop_host", mock.Mock()), mock.patch.object(rdesk, "host_status", lambda: {})):
            p.start()
            self.addCleanup(p.stop)
        self.asked = []
        self.srv = sshserver.ShareServer(on_ask=self.asked.append)
        self.assertTrue(self.srv.start()["ok"])
        self.addCleanup(self.srv.stop)
        self.id = self.srv.device_id()
        until(lambda: self.srv.tunnel.public)
        self.addCleanup(sshshare.cancel_share_connect)

    def join(self, **k):
        return sshshare.connect_share(self.id, "lab", **k)

    def ping(self):
        c, via = sshconn.connect(sshconn._params("lab"), timeout=8)
        try:
            return via, sshconn._run(c, "echo hi")[1].strip()
        finally:
            c.close()


class TransferLogging(unittest.TestCase):
    def test_code_is_not_logged_or_exported(self):
        from majing import log
        from majing.core import logsave

        class FakeApi:
            def host_share_preview(self, code):
                return {"ok": True, "code": code}

        api = FakeApi()
        log.wrap_api(api)
        code = "MJ1-" + "a" * 43
        with self.assertNoLogs("majing.api", level="DEBUG"):
            self.assertEqual(api.host_share_preview(code)["code"], code)
            self.assertEqual(api.host_share_preview("78ABC23D")["code"], "78ABC23D")
        self.assertNotIn(code, logsave.scrub("领取 " + code))


class HostTransfer(Base):
    def offer(self, aliases):
        return self.srv.transfers.create(self.srv.tunnel, aliases)

    def test_roundtrip(self):
        sshconf.save_host({"alias": "jump", "host": "192.0.2.1", "user": "demo", "password": "fake-pass",
                           "identity": "~/.ssh/test-key", "remark": "入口"})
        sshconf.save_host({"alias": "gpu", "addrs": [{"host": "192.0.2.2", "port": 2222},
                           {"host": "gpu.example.org", "port": 22, "via": "jump"}], "jump": "jump",
                           "user": "demo", "identity": "~/.ssh/target-key", "password": "gpu-pass"})
        data = hosttransfer._export(["gpu"])
        self.assertEqual(data, hosttransfer._export(["jump", "gpu"]))
        for field in (b"fake-pass", b"jump", b"via", b"192.0.2.1", b"test-key", b"target-key"):
            self.assertNotIn(field, data)
        x = self.offer(["gpu"])
        inbox = hosttransfer.Transfers()
        view = inbox.preview(x["code"].lower())
        self.assertNotIn("gpu-pass", str(view))
        self.assertEqual([h["has_password"] for h in view["hosts"]], [True])
        self.assertEqual(self.srv.transfers.status(x["id"]), "claimed")
        with self.assertRaises(hosttransfer.TransferError):
            inbox.preview(x["code"])
        self.assertFalse(self.srv.share_on or self.srv.sessions or self.asked)
        self.assertEqual(len(sshconf.list_hosts()), 2)
        self.assertEqual(inbox.accept(view["id"])["saved"], ["gpu-2"])
        rows = {h["alias"]: h for h in sshconf.list_hosts()}
        self.assertEqual(rows["gpu-2"]["jump"], "")
        self.assertTrue(all("via" not in a for a in rows["gpu-2"]["addrs"]))
        self.assertEqual(len(rows["gpu-2"]["addrs"]), 2)
        self.assertEqual(rows["gpu-2"]["identity"], "")
        self.assertEqual(sshconf.get_password("gpu-2"), "gpu-pass")
        self.assertEqual(rows["gpu"]["jump"], "jump")
        self.assertEqual(rows["jump"]["identity"], "~/.ssh/test-key")
        with self.assertRaises(hosttransfer.TransferError):
            inbox.accept(view["id"])

    def test_pickup_has_no_session(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        x = self.offer(["box"])
        with socket.create_connection(("127.0.0.1", self.port), 5) as sock, paramiko.Transport(sock) as outer:
            outer.start_client(timeout=5)
            outer.auth_publickey("_dial", new_key())
            chan = outer.open_channel("direct-tcpip", ("hosts:" + x["code"][:3], 1), ("127.0.0.1", 0), timeout=5)
            with paramiko.Transport(chan) as inner:
                inner.start_client(timeout=5)
                hosttransfer._authenticate(inner, x["code"])
                with self.assertRaises(paramiko.ChannelException):
                    inner.open_session(timeout=3)
                self.assertFalse(self.srv.sessions or self.srv.share_on or self.srv._approved)
                self.assertIsNotNone(inner.global_request(hosttransfer.REQUEST))
                self.assertIsNone(inner.global_request(hosttransfer.REQUEST))

    def test_expire_cancel_and_generation(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        tx = self.srv.transfers
        x = self.offer(["box"])
        ticket, _ = tx.challenge()
        tx.discard(x["id"])
        self.assertIsNone(tx.claim(ticket, True))
        x = self.offer(["box"])
        self.assertIsNone(tx.claim(ticket, True))
        self.assertEqual(tx.status(x["id"]), "active")
        tx._out["until"] = time.monotonic() - 1
        self.assertIsNone(tx.claim(x["id"], True))
        tx.expire()
        self.assertIsNone(tx._out)
        until(lambda: x["code"][:3] not in relay.OFFERS)
        for bad in ("", "234567", "ABCDEF", "0000", "A2345", "K7M2R8Q5", "ＡB1234", 1234, "MJ1-invalid"):
            with self.assertRaisesRegex(hosttransfer.TransferError, "6 位"):
                tx.preview(bad)

    def test_six_chars_and_limit(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        tx = self.srv.transfers
        x = self.offer(["box"])
        code = x["code"]
        self.assertNotIn("device", x)
        self.assertRegex(code, r"^(?=.*[A-Z])(?=.*[2-9])[A-Z2-9]{6}$")
        self.assertEqual(x["seconds"], 3600)
        self.assertGreater(relay.OFFERS[code[:3]][2] - time.monotonic(), 3500)         # 中转也按一小时留着
        self.assertIn(code[:3], relay.OFFERS)
        self.assertNotIn(code, str(relay.OFFERS))
        wrong = code[:3] + ("A2B" if code[3:] != "A2B" else "A2C")
        for i in range(3):
            with self.assertRaises(hosttransfer.TransferError):
                tx.preview(wrong)
            self.assertEqual(tx.status(x["id"]), "active" if i < 2 else "locked")
        with self.assertRaises(hosttransfer.TransferError):
            tx.preview(code)
        self.assertFalse(self.srv.share_on or self.srv.sessions or self.asked)

    def test_reject_unverified_reply(self):
        t = mock.Mock()
        with self.assertRaises(hosttransfer.TransferError):
            hosttransfer._authenticate(t, "A23BCD78")

    def test_close_route_and_expire(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        tx = self.srv.transfers
        x = self.offer(["box"])
        route = x["code"][:3]
        tx.discard(x["id"])
        until(lambda: route not in relay.OFFERS)
        with self.assertRaises(hosttransfer.TransferError):
            tx.preview(x["code"])
        x = self.offer(["box"])
        route = x["code"][:3]
        with relay.DLOCK:
            dev, chan, _ = relay.OFFERS[route]
            relay.OFFERS[route] = (dev, chan, time.monotonic() - 1)
        until(lambda: tx.status(x["id"]) == "lost")          # 离到期还早就断了
        self.assertNotIn(route, relay.OFFERS)
        self.assertTrue(self.srv.tunnel.public)

    def test_jump_chain_and_address_route(self):
        hosts = [{"alias": "edge", "jump": "", "addrs": []},
                 {"alias": "middle", "jump": "edge", "addrs": []},
                 {"alias": "final", "jump": "", "addrs": [{"via": "middle"}]}]
        self.assertEqual(hosttransfer._targets(hosts, ["edge", "final"]), ["final"])
        self.assertEqual(hosttransfer._targets(hosts, ["middle", "final", "edge"]), ["final"])
        self.assertEqual(hosttransfer._targets(hosts, ["edge"]), ["edge"])

    def test_concurrent_claim_only_once(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        tx = self.srv.transfers
        self.offer(["box"])
        pickups = [hosttransfer.Pickup(tx) for _ in range(2)]
        for p in pickups:
            self.assertFalse(p.join_known({}) or p.join_ask({}, None))
            self.assertTrue(p.join_pw({}))
        self.assertTrue(pickups[0].join_pw_done({}, None, True))
        self.assertFalse(pickups[1].join_pw_done({}, None, True))
        self.assertFalse(pickups[1].join_enter({}, None))

    def test_chunked_and_cancel_preview(self):
        names = ["lab%d" % n for n in range(5)]
        for name in names:
            sshconf.save_host({"alias": name, "host": "example.org", "user": "a", "password": "x" * 6000})
        x = self.offer(names)
        rx = hosttransfer.Transfers()
        view = rx.preview(x["code"])
        self.assertEqual(len(view["hosts"]), 5)
        rx.discard(view["id"])
        with self.assertRaises(hosttransfer.TransferError):
            rx.accept(view["id"])

    def test_fields_and_conflict(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        row = json.loads(hosttransfer._export(["box"]))[0]
        for change in ({"identity": "file"}, {"jump": "unselected"}, {"jump": "box"},
                       {"alias": "-bad"}, {"user": "a\nb"}, {"addrs": [{"host": "a b", "port": 22}]}):
            with self.assertRaises(hosttransfer.TransferError):
                hosttransfer._clean([{**row, **change}])
        view = self.srv.transfers.preview(self.offer(["box"])["code"])
        sshconf.save_host({"alias": "box-2", "host": "other.example.org", "user": "owner"})
        r = self.srv.transfers.accept(view["id"])                # 名字被占了：换个名字再给用户看一遍，不作废
        self.assertFalse(r["ok"])
        self.assertEqual([h["alias"] for h in r["hosts"]], ["box-3"])
        self.assertEqual(sshconn._params("box-2")["host"], "other.example.org")
        self.assertEqual(self.srv.transfers.accept(view["id"])["saved"], ["box-3"])

    def test_status_reasons(self):
        sshconf.save_host({"alias": "box", "host": "192.0.2.3", "user": "demo"})
        tx = self.srv.transfers
        x = self.offer(["box"])
        tx._out["until"] = time.monotonic() - 1
        self.assertEqual(tx.status(x["id"]), "expired")
        tx.expire()
        self.assertEqual(tx.status(x["id"]), "expired")
        x = self.offer(["box"])
        hosttransfer.Transfers().preview(x["code"][:3] + " " + x["code"][3:])
        tx._out["until"] = time.monotonic() - 1
        self.assertEqual(tx.status(x["id"]), "claimed")
        tx.expire()
        self.assertEqual(tx.status(x["id"]), "claimed")         # 领走以后过了时间也还是“已领取”
        x = self.offer(["box"])
        tx.expire(clear=True)
        self.assertEqual(tx.status(x["id"]), "lost")

    def test_pick_some_and_same(self):
        for name, host in (("a", "192.0.2.1"), ("b", "192.0.2.2"), ("c", "192.0.2.3")):
            sshconf.save_host({"alias": name, "host": host, "user": "demo", "password": "p-" + name})
        x = self.offer(["a", "b", "c"])
        sshhosts.delete_host("b")
        sshconf.save_host({"alias": "c", "host": "192.0.2.3", "user": "other"}, "c")
        rx = hosttransfer.Transfers()
        view = rx.preview(x["code"])
        self.assertEqual({h["source"]: h["same"] for h in view["hosts"]}, {"a": "a", "b": "", "c": ""})      # 用户不同不算同一台
        for bad in ([], ["没有"], "b"):
            with self.assertRaises(hosttransfer.TransferError):
                rx.accept(view["id"], bad)
        self.assertEqual(rx.accept(view["id"], ["b"])["saved"], ["b"])
        self.assertEqual(sorted(h["alias"] for h in sshconf.list_hosts()), ["a", "b", "c"])
        self.assertEqual(sshconf.get_password("b"), "p-b")

    def test_failed_write_keeps_the_rest(self):
        names = ["a", "b", "c"]
        for n in names:
            sshconf.save_host({"alias": n, "host": n + ".example.org", "user": "demo", "password": "p-" + n})
        x = self.offer(names)
        for n in names:
            sshhosts.delete_host(n)
        rx = hosttransfer.Transfers()
        view = rx.preview(x["code"])
        real = sshconf.save_host

        def broken(h, *a):
            if h["alias"] == "b":
                raise OSError("只读")
            return real(h, *a)
        with mock.patch.object(sshconf, "save_host", broken):
            r = rx.accept(view["id"])
        self.assertEqual((r["ok"], r["saved"], [h["source"] for h in r["hosts"]]), (False, ["a"], ["b", "c"]))
        self.assertNotIn("p-b", str(r))
        self.assertEqual(rx.accept(view["id"])["saved"], ["b", "c"])
        self.assertEqual(sshconf.get_password("c"), "p-c")


class Flood(Base):
    """陌生人只知道设备 ID：换着公钥猛拨，不能让正常的人连不进来。"""
    IP = "10.1.1.1"

    def setUp(self):
        super().setUp()
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        self.assertTrue(self.srv.add_member(next(iter(self.srv._approved)))["ok"])
        self.srv.close_share()

    def flood(self, ip, keys, each):
        """从 ip 用 keys 把新公钥各拨 each 次就挂断，返回拨成几次。"""
        tun, n = tunnel(ip, self.port), 0
        self.addCleanup(tun.close)
        for _ in range(keys):
            t = paramiko.Transport(socket.create_connection(tun.getsockname(), 5))
            self.addCleanup(t.close)
            t.start_client(timeout=8)
            t.auth_publickey("_dial", new_key())
            for _ in range(each):
                try:
                    t.open_channel("direct-tcpip", (self.id, 1), ("127.0.0.1", 0), timeout=8).close()
                    n += 1
                except paramiko.ChannelException as e:
                    # 4 是“太频繁”。2 是过了限流、设备连接数满了马上挂断：中转有时来得及看到接通，有时来不及，都算拨过一次
                    self.assertIn(e.code, (2, 4))
                    n += e.code == 2
        return n

    def test_one_ip_cannot_lock_others_out(self):
        self.assertEqual(self.flood("6.6.6.6", 6, 50), relay.DIAL_IP_DEV)      # 换公钥绕不过去
        self.assertEqual(self.ping(), ("key", "hi"))
        self.assertEqual(self.flood("7.7.7.7", 1, 70), relay.DIAL_KEY)         # 同一把公钥还是有自己的上限
        self.assertEqual(self.ping(), ("key", "hi"))


class Works(Base):
    def test_password(self):
        pw = self.srv.open_share()["temp_pw"]
        r = self.join(password=pw)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["share_mode"], "temp")
        self.assertNotEqual(self.srv.info()["temp_pw"], pw)      # 用掉就换
        self.assertEqual(self.ping(), ("key", "hi"))
        self.assertFalse(self.join(password=pw)["ok"])           # 旧密码不能再用
        self.srv.close_share()
        with self.assertRaises(sshconn.AuthError):
            self.ping()

    def test_popup(self):
        self.srv.open_share()
        out = []
        th = threading.Thread(target=lambda: out.append(self.join()))
        th.start()
        ask = until(lambda: self.asked and self.asked[0])
        self.assertNotIn("code", ask)
        self.assertFalse(out)
        self.srv.respond(ask["id"], True)
        th.join(10)
        self.assertTrue(out[0]["ok"], out)
        self.assertEqual(self.ping(), ("key", "hi"))

    def test_refused_and_cancelled(self):
        self.srv.open_share()
        out = []
        th = threading.Thread(target=lambda: out.append(self.join()))
        th.start()
        self.srv.respond(until(lambda: self.asked and self.asked[0])["id"], False)
        th.join(10)
        self.assertFalse(out[0]["ok"])
        self.assertIsNone(sshconn._pinned(self.id))              # 没放行就不记
        th = threading.Thread(target=lambda: out.append(self.join()))
        th.start()
        until(lambda: len(self.asked) == 2)
        sshshare.cancel_share_connect(self.id)
        th.join(10)
        self.assertTrue(out[1]["cancelled"])
        until(lambda: not self.srv.info()["pending"])            # 对方走了，这边的弹窗跟着收

    def test_not_sharing(self):
        self.assertFalse(self.join(password="123456")["ok"])
        self.assertFalse(self.join()["ok"])
        self.assertEqual(self.asked, [])
        self.assertEqual(self.srv._pw_bad_all, 0)

    def test_member_comes_back_after_restart(self):
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        uid = self.srv.info()["approved"][0]["uid"]
        self.assertTrue(self.srv.add_member(uid)["ok"])
        self.srv.stop()
        self.srv.start()
        until(lambda: self.srv.tunnel.public and self.id in relay.DEVICES)
        self.assertEqual(self.ping(), ("key", "hi"))
        self.assertTrue(self.srv.revoke(uid)["ok"])
        with self.assertRaises(sshconn.AuthError):
            self.ping()

    def test_files_and_many_at_once(self):
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        c, _ = sshconn.connect(sshconn._params("lab"), timeout=8)
        self.addCleanup(c.close)
        data = os.urandom(3_000_000)
        sftp = c.open_sftp()
        home = sftp.normalize(".")
        path = home.rsplit("/", 1)[0] + "/x"                      # 只为确认路径可用；真正写在临时目录里
        self.assertTrue(path)
        p = "/" + TMP.replace("\\", "/") + "/up.bin" if sys.platform == "win32" else TMP + "/up.bin"
        with sftp.open(p, "wb") as f:
            f.write(data)
        with sftp.open(p, "rb") as f:
            self.assertEqual(f.read(), data)
        got = []
        ts = [threading.Thread(target=lambda i=i: got.append(sshconn._run(c, "echo n%d" % i)[1].strip())) for i in range(12)]
        [t.start() for t in ts]
        [t.join(20) for t in ts]
        self.assertEqual(sorted(got), sorted("n%d" % i for i in range(12)))

    def test_plain_ssh_config(self):
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        with open(os.path.join(os.environ["CLAUDE_SSH_DIR"], "config"), encoding="utf-8") as f:
            cfg = f.read()
        self.assertIn("ProxyCommand ssh -q -i ~/.ssh/claude_toolbox_ed25519 -p %p", cfg)
        self.assertIn("-W %r:1 _dial@%h", cfg)
        self.assertIn("HostKeyAlias tb-" + self.id, cfg)
        with open(os.path.join(os.environ["CLAUDE_SSH_DIR"], "known_hosts"), encoding="utf-8") as f:
            self.assertIn("tb-" + self.id + " ssh-ed25519 ", f.read())
        sshhosts.save_host({"alias": "lab", "host": "10.0.0.9", "port": 22, "user": "me"}, "lab")      # 改成普通主机，两行要去掉
        with open(os.path.join(os.environ["CLAUDE_SSH_DIR"], "config"), encoding="utf-8") as f:
            self.assertNotIn("Proxy", f.read())

    def test_unknown_device(self):
        with mock.patch.object(sharetunnel, "device_id", lambda k: "123456789"):
            self.assertIn("不在线", sshshare.connect_share("123456789", "x", password="1")["error"])


class Guessing(Base):
    def test_locks(self):
        self.srv.open_share()
        real = self.srv._temp_pw
        bad = "000000" if real != "000000" else "111111"
        for _ in range(5):
            self.assertFalse(self.join(password=bad)["ok"])
        self.assertFalse(self.join(password=real)["ok"])         # 这台电脑错太多了，对的也不行
        self.assertEqual(self.srv._pw_bad_all, 5)
        me = {"uid": "", "name": "x"}
        for i in range(15):                                       # 换着公钥猜，合计 20 次就停
            me = {"uid": "k:%d" % i, "name": "x"}
            self.assertFalse(self.srv.join_pw_done(me, self.srv.join_pw(me), False))
        self.assertTrue(self.srv.info()["pw_locked"])
        self.assertEqual(self.srv.info()["temp_pw"], "")


class EvilRelay(Base):
    """中转不老实：把主控接到自己开的假设备上，或者自己去连真设备。"""

    def fake(self, iface):
        """让中转把所有拨号都接到这个假的 SSH 服务上。"""
        key = new_key()

        def dial(_self, target):
            a, b = socket.socketpair()
            t = paramiko.Transport(b)
            t.add_server_key(key)
            iface.t, iface.key = t, key
            t.start_server(event=threading.Event(), server=iface)
            self.addCleanup(t.close)

            class Ch:                                             # 像通道一样用的 socket
                recv, sendall, close = a.recv, a.sendall, a.close
            return Ch()
        p = mock.patch.object(relay.Iface, "_dial", dial)
        p.start()
        self.addCleanup(p.stop)
        return key

    class Yes(paramiko.ServerInterface):
        """来者不拒的假设备。"""
        def get_allowed_auths(self, u):
            return "publickey,keyboard-interactive"

        def check_auth_publickey(self, u, k):
            return paramiko.AUTH_SUCCESSFUL

        def check_auth_interactive(self, u, s):
            return paramiko.AUTH_SUCCESSFUL

        def check_channel_request(self, *a):
            raise AssertionError("主控居然开始用了")

    def test_wrong_machine_id(self):
        self.fake(self.Yes())
        r = self.join(password="123456")
        self.assertIn("对不上", r["error"])

    def same_id(self):
        """9 位 ID 可以靠算力撞出来：假设它撞出来了。"""
        p = mock.patch.object(sharetunnel, "device_id", lambda k: self.id)
        p.start()
        self.addCleanup(p.stop)

    def test_just_says_yes(self):
        self.fake(self.Yes())
        self.same_id()
        r = self.join(password="123456")                         # 没填密码的那条路发现不了，是用户接受的
        self.assertFalse(r["ok"])
        self.assertIn("身份核对", r["error"])
        self.assertIsNone(sshconn._pinned(self.id))

    def test_known_device_replaced(self):
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        self.fake(self.Yes())
        self.same_id()
        with self.assertRaisesRegex(sshconn.AuthError, "对不上"):
            self.ping()
        self.assertIn("对不上", self.join(password="123456")["error"])

    def test_passing_messages_between_two_sessions(self):
        """最像样的攻击：对主控装成设备、对设备装成主控，把核对的消息原样来回递。"""
        pw = self.srv.open_share()["temp_pw"]
        real_serve = self.srv.serve_channel
        evil, seen, test = new_key(), [], self

        class Mid(paramiko.ServerInterface):
            def get_allowed_auths(self, u):
                return "keyboard-interactive"

            def check_auth_interactive(self, u, s):
                a, b = socket.socketpair()
                real_serve(_Sock(b))
                self.up = up = paramiko.Transport(a)
                up.start_client(timeout=5)
                self.q, self.r, self.ev, self.ev2 = None, None, threading.Event(), threading.Event()

                def handler(title, ins, prompts):
                    self.q = prompts[0][0]
                    self.ev.set()
                    self.ev2.wait(5)
                    self.ev2.clear()
                    return [self.r]

                def run():
                    try:
                        up.auth_interactive(sharelink.USER, handler)
                        seen.append("进去了")
                    except Exception:                             # noqa: BLE001
                        seen.append("被拒")
                    self.q = None
                    self.ev.set()
                threading.Thread(target=run, daemon=True).start()
                return self.nxt()

            def nxt(self):
                self.ev.wait(5)
                self.ev.clear()
                return paramiko.InteractiveQuery("", "", (self.q, False)) if self.q else paramiko.AUTH_FAILED

            def check_auth_interactive_response(self, res):
                self.r = res[0]
                self.ev2.set()
                return self.nxt()
        self.fake(Mid())
        self.same_id()
        self.assertFalse(self.join(password=pw)["ok"])
        until(lambda: seen)
        self.assertEqual(seen, ["被拒"])                          # 签名绑着会话编号，递过去也不认
        self.assertEqual(self.srv.info()["temp_pw"], pw)
        self.assertEqual(self.srv.info()["approved"], [])

    def test_borrowed_public_key(self):
        """知道成员的公钥（公钥不是秘密）也冒充不了他。"""
        self.assertTrue(self.join(password=self.srv.open_share()["temp_pw"])["ok"])
        self.srv.add_member(self.srv.info()["approved"][0]["uid"])
        pub = paramiko.Ed25519Key(data=sshconn._load_key(sshconf.key_path()).asbytes())
        mine = new_key()

        class Stolen(sharelink.ClientJoin):
            def _answer(self, d):
                out = super()._answer(d)
                if self._step == 1:
                    out["key"] = "%s %s" % (pub.get_name(), pub.get_base64())
                return out
        a, b = socket.socketpair()
        self.srv.serve_channel(_Sock(b))
        t = paramiko.Transport(a)
        self.addCleanup(t.close)
        t.start_client(timeout=5)
        with self.assertRaises(paramiko.SSHException):
            t.auth_interactive(sharelink.USER, Stolen(t, mine, "x", pinned=True))

    def test_old_ways_in_are_shut(self):
        a, b = socket.socketpair()
        self.srv.serve_channel(_Sock(b))
        t = paramiko.Transport(a)
        self.addCleanup(t.close)
        t.start_client(timeout=5)
        for u in ("relay-ask", "relay-chk", "relay-key+me"):
            with self.assertRaises(paramiko.SSHException):
                t.auth_password(u, "\n{\"uid\": \"1\", \"username\": \"me\"}")
        with self.assertRaises(paramiko.SSHException):
            t.auth_publickey("x", new_key())


class _Sock:
    """socket 加上 serve_channel 要的那点东西。"""

    def __init__(self, s):
        self._s, self.closed = s, False

    def __getattr__(self, n):
        return getattr(self._s, n)

    def close(self):
        self.closed = True
        self._s.close()


class Math(unittest.TestCase):
    def test_pake(self):
        a, b = sharelink.Pake("123456", b"sid", b"ctx"), sharelink.Pake("123456", b"sid", b"ctx")
        self.assertEqual(a.keys(b.y, True), b.keys(a.y, False))
        for other in (sharelink.Pake("123457", b"sid", b"ctx"), sharelink.Pake("123456", b"sid2", b"ctx"), sharelink.Pake("123456", b"sid", b"ctx2")):
            x, y = a.keys(other.y, True), other.keys(a.y, False)
            self.assertNotEqual(x[0], y[0])
            self.assertNotEqual(x[1], y[1])
        for bad in (0, 1, sharelink.P - 1, sharelink.P, sharelink.P + 1, -1):
            with self.assertRaises(sharelink.Refused):
                a.keys(bad, True)

    def test_name(self):
        self.assertEqual(sharelink.clean_name(" 小明\u202egnp\n"), "小明gnp")
        self.assertEqual(sharelink.clean_name("\u200b"), "未命名")


if __name__ == "__main__":
    unittest.main()
