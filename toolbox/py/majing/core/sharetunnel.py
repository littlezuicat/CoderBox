# -*- coding: utf-8 -*-
"""共享设备的公网入口：用本机持久化的 SSH 主机密钥做公钥认证，连到公网中转（code.zuicat.cn:41764）等别人来。

- 设备 ID 由本机主机密钥（share_host_ed25519）的 SHA-256 推导（9 位固定数字，如 482910374），重启不变。
- 中转把来访者的通道原样递过来，里面是对方电脑直接跟本机协商的 SSH（sharelink.py），中转看不到内容。
- 本机只往外连，不需要路由器开端口；关闭工具箱连接即断，设备即从中转下线。
"""
import hashlib
import json
import logging
import os
import re
import threading
import time

import paramiko

from majing.core import linkwatch

log = logging.getLogger("majing.share")

CFG = {
    "host": os.environ.get("MAJING_RELAY_HOST") or "code.zuicat.cn",
    "port": int(os.environ.get("MAJING_RELAY_PORT") or 41764),     # 公网 TCP 隧道，通到服务器上的中转程序
}

SHORT_LIFE = 30              # 上线不到这么久就断，算“刚上线就被顶掉”
ID_RE = re.compile(r"^[1-9]\d{8}$")


def device_id(pkey):
    """由设备持久化 SSH 主机密钥推导出的固定 9 位数字用户 ID（100000000–999999999），和中转侧公式一致。"""
    return id_from_digest(hashlib.sha256(pkey.asbytes()).digest())


def id_from_digest(digest):
    n = int.from_bytes(digest[:8], "big")
    return str(100_000_000 + (n % 900_000_000))


def _dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "MajingToolbox")


class ShareTunnel:
    """后台线程：用本机主机密钥连上公网中转、登记设备 ID、断了自动重连。"""

    def __init__(self, on_change=None):
        self.on_change = on_change or (lambda: None)
        self.public = None
        self.error = ""
        self._stop = threading.Event()
        self._thread = None
        self._client = None
        self._serve = None
        self._hostkey = None
        self._code = ""
        self._gen = 0

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, hostkey, serve):
        """serve(chan)：来了一个连接。"""
        if self.running:
            self.stop()
        self._gen += 1
        gen = self._gen
        self._serve = serve
        self._hostkey = hostkey
        self._code = device_id(hostkey)
        self._stop = threading.Event()
        self.error = ""
        self._thread = threading.Thread(target=self._loop, args=(gen, self._stop), daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._gen += 1
        self._stop.set()
        c = self._client
        if c is not None:
            try:
                c.close()
            except Exception:                        # noqa: BLE001
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(3)
        self._thread = None
        self._set(None, "")

    def _set(self, public, error, gen=None):
        if gen is not None and gen != self._gen:
            return
        if public != self.public or error != self.error:
            self.public, self.error = public, error
            try:
                self.on_change()
            except Exception:                        # noqa: BLE001
                pass

    def open_host_offer(self):
        # 登记与共享设备共用已认证的隧道，不重连，也不与 linkwatch 共用 global_request。
        client = self._client
        tr = client and client.get_transport()
        if not self.public or not tr or not tr.is_authenticated():
            raise OSError("尚未连上中转")
        return tr.open_channel("host-offer-v1@majing", timeout=8)

    def _handler(self, chan, origin, server):
        if server[1] == 2:
            self._serve(chan, pickup_only=True)
        else:
            self._serve(chan)

    def _loop(self, gen, stop_ev):
        delay, short = 3, 0                          # short：连着几次刚上线就断
        while not stop_ev.is_set() and gen == self._gen:
            c, up = paramiko.SSHClient(), 0
            kh = os.path.join(_dir(), "share_tunnel_known_hosts")
            if os.path.exists(kh):
                try:
                    c.load_host_keys(kh)
                except Exception:                    # noqa: BLE001
                    pass
            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())        # 第一次见到中转的指纹记住，之后变了就拒绝
            self._client = c
            try:
                host, port = CFG["host"], int(CFG["port"])
                c.connect(host, port=port, username="_device", pkey=self._hostkey, timeout=12,
                          banner_timeout=12, auth_timeout=12, allow_agent=False, look_for_keys=False)
                try:
                    c.save_host_keys(kh)
                except Exception:                    # noqa: BLE001
                    pass
                tr = c.get_transport()
                tr.request_port_forward("j:" + json.dumps({"v": 2}), 0, handler=self._handler)      # v2：通道原样转过来
                linkwatch.watch(tr, "共享通道")                                  # 放在登记之后：登记也是一问一答，回音会串
                log.info("共享设备已上线：%s@%s:%s", self._code, host, port)
                self._set({"host": host, "port": port, "code": self._code}, "", gen)
                up = time.monotonic()
                while not stop_ev.is_set() and gen == self._gen and tr.is_active():
                    time.sleep(0.2)
            except Exception as e:                   # noqa: BLE001
                if stop_ev.is_set() or gen != self._gen:
                    break
                log.warning("公网入口没连上：%s: %s", type(e).__name__, e)
                if isinstance(e, paramiko.AuthenticationException):
                    msg = "当前工具箱版本过旧，请前往官网更新到最新版（这次更新之后就自带自动更新啦～）"
                else:
                    msg = "公网入口没连上（%s）" % e
                self._set(None, msg, gen)
            finally:
                try:
                    c.close()
                except Exception:                    # noqa: BLE001
                    pass
            if stop_ev.is_set() or gen != self._gen:
                break
            if up:
                lived = time.monotonic() - up
                short = short + 1 if lived < SHORT_LIFE else 0
                # 中转上同一个设备 ID 只留最新的一条。两个工具箱用着同一个 ID（旧进程没退干净、整盘克隆的电脑）时会互相顶掉，
                # 都固定 3 秒就重连的话能这样闹一整夜（2026-12-30 真出过，14 小时重连了 5900 次），所以越等越久
                delay = 3 if short < 3 else min(3 * 2 ** (short - 1), 120)
                log.info("公网入口断开了（在线 %.0f 秒），%d 秒后重连", lived, delay)
            if self.public:
                self._set(None, "公网入口断开了，正在重连…" if short < 3 else "公网入口一连上就断，可能有另一个码境工具箱在用同一个设备 ID", gen)
            if stop_ev.wait(delay * (0.8 + os.urandom(1)[0] / 640)):        # 错开一点，免得两边同时醒来又撞上
                break
            delay = min(delay * 2, 30) if not up else 3
