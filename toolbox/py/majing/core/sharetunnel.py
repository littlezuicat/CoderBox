# -*- coding: utf-8 -*-
"""“共享本机 SSH”的公网入口：被控端不再要求登录码境账号，用本机持久化 SSH 主机密钥做公钥认证连到公网中转（code.zuicat.cn:41764）。

- 设备码由本机主机密钥（share_host_ed25519）的 SHA-256 指纹推导（如 d8f3a2c1），重启不变、他人无法冒充/顶号。
- 主控端（访客）必须登录码境账号：中转核实主控身份后才把连接转过来，且支持配置免密密钥；被控端关闭共享后自动删除临时密钥。
- 本机只往外连，不需要路由器开端口；关闭共享（或关闭工具箱）连接即断，设备即从中转下线。
"""
import hashlib
import logging
import os
import re
import socket
import threading
import time

import paramiko

log = logging.getLogger("majing.share")

CFG = {
    "host": os.environ.get("MAJING_RELAY_HOST") or "code.zuicat.cn",
    "port": int(os.environ.get("MAJING_RELAY_PORT") or 41764),     # SakuraFrp TCP 隧道 tb_share_ssh（节点 46）→ 服务器 127.0.0.1:22301 的中转程序
}

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def device_id(pkey):
    """由设备持久化 SSH 主机密钥推导出的固定设备码（d + 8 位小写十六进制），和中转侧公式一致。"""
    return "d" + hashlib.sha256(pkey.asbytes()).hexdigest()[:8]


def _dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "MajingToolbox")


def available():
    """被控端不再要求登录码境账号，只要有网络即可尝试开启公网入口。"""
    return True


def precheck():
    """被控端开启共享前不再要求登录码境账号。保留函数以兼容旧调用。"""
    return None


def _pipe(src, dst):
    try:
        while True:
            d = src.recv(32768)
            if not d:
                break
            dst.sendall(d)
    except Exception:                                # noqa: BLE001
        pass
    finally:
        for x in (src, dst):
            try:
                x.close()
            except Exception:                        # noqa: BLE001
                pass


class ShareTunnel:
    """后台线程：用本机主机密钥连上公网中转、登记固定设备码与本次内部秘钥、断了自动重连。"""

    def __init__(self, on_change=None):
        self.on_change = on_change or (lambda: None)
        self.public = None
        self.error = ""
        self._stop = threading.Event()
        self._thread = None
        self._client = None
        self._local = 0
        self._hostkey = None
        self._secret = ""
        self._code = ""
        self._gen = 0

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, local_port, hostkey, secret=""):
        if self.running:
            self.stop()
        self._gen += 1
        gen = self._gen
        self._local = int(local_port)
        self._hostkey = hostkey
        self._secret = secret or ""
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

    def _handler(self, chan, origin, server):
        def run():
            try:
                s = socket.create_connection(("127.0.0.1", self._local), timeout=5)
            except OSError as e:
                log.info("隧道来的连接转给本机 SSH 失败：%s", e)
                try:
                    chan.close()
                except Exception:                    # noqa: BLE001
                    pass
                return
            s.settimeout(None)
            threading.Thread(target=_pipe, args=(chan, s), daemon=True).start()
            _pipe(s, chan)
        threading.Thread(target=run, daemon=True).start()

    def _loop(self, gen, stop_ev):
        delay = 3
        while not stop_ev.is_set() and gen == self._gen:
            c = paramiko.SSHClient()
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
                tr.set_keepalive(20)
                bind_addr = ("s:" + self._secret) if self._secret else ""
                tr.request_port_forward(bind_addr, 0, handler=self._handler)   # 登记固定设备码与本次内部秘钥
                log.info("共享设备已上线：%s@%s:%s → 本机 127.0.0.1:%s", self._code, host, port, self._local)
                self._set({"host": host, "port": port, "user": self._code, "code": self._code}, "", gen)
                delay = 3
                while not stop_ev.is_set() and gen == self._gen and tr.is_active():
                    time.sleep(0.2)
            except Exception as e:                   # noqa: BLE001
                if stop_ev.is_set() or gen != self._gen:
                    break
                log.warning("公网入口没连上：%s: %s", type(e).__name__, e)
                if isinstance(e, paramiko.AuthenticationException):
                    msg = "公网中转拒绝了设备认证（请更新工具箱或稍后重试）"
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
            if self.public:
                self._set(None, "公网入口断开了，正在重连…", gen)
            if stop_ev.wait(delay):
                break
            delay = min(delay * 2, 30)
