#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""码境工具箱「共享本机 SSH」的公网中转（跑在 code.zuicat.cn 背后的服务器上，只监听 127.0.0.1，由 SakuraFrp 的 TCP 隧道对外）。

分工（2026-12 起）：
  · 被控端（设备）不要求登录码境账号：以用户名 `_device` + 本机持久化 Ed25519 主机密钥做公钥认证上线，
    中转由公钥指纹推导出固定设备码（`d` + 8 位小写十六进制，如 `d8f3a2c1`，重启不变、不可冒充），
    `tcpip-forward` 时顺带把本次共享的内部随机 secret（`s:<secret>`）登记在中转上（兼容旧版密码凭证上线）。
  · 主控端（访客）必须登录码境账号：
    1) 首次用密码连：工具箱/CLI 把码境登录凭证和共享密码打包（`\\x00cl1\\x00<token>\\x00<password>`）发给中转；
       中转先拿凭证去 code.zuicat.cn/api/auth/me 真实核对主控身份（未登录/失效/裸原生 ssh 密码均拒绝），
       再经设备通道用共享密码登录被控端，并把核实后的真实码境用户名带给被控端。
    2) 配置密钥后免密连：主控先以 `_bindkey`（公钥签名认证后 exec `bind <token>`）把自己的 SSH 公钥绑定到码境账号
       （存 /var/lib/tb-relay/bound_keys.json）；此后无论工具箱、原生 ssh 还是 VS Code/Claude 用这把密钥连
       `<设备码>@code.zuicat.cn`，中转验完私钥签名并确认该公钥已绑定码境账号后，带 `secret + 公钥` 交给被控端核对
       authorized_keys，通过才放行。被控端关闭共享后会自动删除本次新增的公钥。

环境变量：LISTEN_HOST(127.0.0.1) LISTEN_PORT(22302) DATA_DIR(/var/lib/tb-relay) AUTH_ME_URL(https://code.zuicat.cn/api/auth/me)
"""
import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
from urllib import request as urlreq
from urllib.error import HTTPError, URLError

import paramiko

HOST = os.environ.get("LISTEN_HOST", "127.0.0.1")
PORT = int(os.environ.get("LISTEN_PORT", "22302"))
DATA = os.environ.get("DATA_DIR", "/var/lib/tb-relay")
AUTH = os.environ.get("AUTH_ME_URL", "https://code.zuicat.cn/api/auth/me")
COOKIE = "coderland_session"
TOKEN_PREFIX = "\x00cl1\x00"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
log = logging.getLogger("tb-relay")

DEVICES = {}                  # 设备码/用户名(小写) -> {"t": Transport, "since": 时间, "uid": 标识, "secret": 内部秘钥}
DLOCK = threading.Lock()
CACHE = {}                    # 凭证哈希 -> (过期时间, uid, username)
FAILS = {}                    # 目标设备码 -> (次数, 解锁时间)：同一个目标连错 8 次锁 5 分钟
BOUND_KEYS = {}               # "<key_type> <base64>" -> {"uid": uid, "username": uname, "ts": 时间}
KLOCK = threading.Lock()


def device_id_of(key):
    """由设备 SSH 公钥推导出的固定设备码（d + 8 位小写十六进制），客户端与中转公式一致。"""
    return "d" + hashlib.sha256(key.asbytes()).hexdigest()[:8]


def key_blob_str(key):
    return "%s %s" % (key.get_name(), key.get_base64())


def _keys_path():
    return os.path.join(DATA, "bound_keys.json")


def _load_bound_keys():
    global BOUND_KEYS
    try:
        with open(_keys_path(), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            BOUND_KEYS = d
    except FileNotFoundError:
        BOUND_KEYS = {}
    except Exception as e:                              # noqa: BLE001
        log.warning("读取 bound_keys.json 失败：%s", e)


def _save_bound_keys_locked():
    os.makedirs(DATA, exist_ok=True)
    p = _keys_path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(BOUND_KEYS, f, ensure_ascii=False)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def bind_key(key_str, uid, uname):
    with KLOCK:
        BOUND_KEYS[key_str] = {"uid": uid, "username": uname, "ts": int(time.time())}
        _save_bound_keys_locked()


def unbind_key(key_str):
    with KLOCK:
        if BOUND_KEYS.pop(key_str, None) is not None:
            _save_bound_keys_locked()


def lookup_bound_key(key_str):
    with KLOCK:
        v = BOUND_KEYS.get(key_str)
        return dict(v) if v else None


def who(token):
    """核对码境凭证，返回 (uid, username)；无效返回 None；码境连不上抛 RuntimeError。"""
    if not token:
        return None
    h = hashlib.sha256(token.encode()).hexdigest()
    hit = CACHE.get(h)
    if hit and hit[0] > time.time():
        return hit[1], hit[2]
    req = urlreq.Request(AUTH, headers={"Cookie": "%s=%s" % (COOKIE, token), "Accept": "application/json",
                                        "Origin": "https://code.zuicat.cn", "User-Agent": "MajingToolbox-share-relay"})
    try:
        with urlreq.urlopen(req, timeout=8) as r:
            u = (json.loads(r.read().decode("utf-8")).get("user") or {})
    except HTTPError as e:
        if e.code in (401, 403):
            return None
        raise RuntimeError("auth http %d" % e.code)
    except (URLError, ValueError, OSError):
        raise RuntimeError("auth unreachable")
    uname = str(u.get("username") or "").strip()
    uid = str(u.get("id") or uname)
    if not uname:
        return None
    if len(CACHE) > 500:
        CACHE.clear()
    CACHE[h] = (time.time() + 60, uid, uname)
    return uid, uname


def _host_key():
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, "host_ed25519")
    if not os.path.exists(path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        k = ed25519.Ed25519PrivateKey.generate()
        with open(path, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        os.chmod(path, 0o600)
    return paramiko.PKey.from_path(path)


def _pipe(src_recv, dst_send, on_eof=None):
    try:
        while True:
            d = src_recv(32768)
            if not d:
                break
            dst_send(d)
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        if on_eof:
            try:
                on_eof()
            except Exception:                           # noqa: BLE001
                pass


class Session:
    """一个访客 session 通道 ↔ 设备上对应的 session 通道。"""

    def __init__(self, chan, up_tr):
        self.chan, self.up_tr = chan, up_tr
        self.pty = None
        self.up = None
        self.started = False

    def open_up(self):
        self.up = self.up_tr.open_session(timeout=15)
        if self.pty:
            term, w, h, pw, ph = self.pty
            self.up.get_pty(term, w, h, pw, ph)

    def start(self, how):
        """how: 对上游通道做的启动动作（invoke_shell / exec_command / invoke_subsystem），然后开始双向搬运。"""
        how(self.up)
        self.started = True
        up, chan = self.up, self.chan
        threading.Thread(target=_pipe, args=(chan.recv, up.sendall, lambda: up.shutdown_write()), daemon=True).start()
        threading.Thread(target=_pipe, args=(up.recv_stderr, chan.sendall_stderr), daemon=True).start()

        def out():
            _pipe(up.recv, chan.sendall)
            try:
                code = up.recv_exit_status()
                chan.send_exit_status(code if code >= 0 else 0)
            except Exception:                           # noqa: BLE001
                pass
            for c in (chan, up):
                try:
                    c.close()
                except Exception:                       # noqa: BLE001
                    pass
        threading.Thread(target=out, daemon=True).start()


def _close_quiet(x):
    if x is not None:
        try:
            x.close()
        except Exception:                               # noqa: BLE001
            pass


class Iface(paramiko.ServerInterface):
    def __init__(self, addr):
        self.addr = addr
        self.transport = None
        self.role = None                                # "device" / "visitor" / "bindkey"
        self.cuser = ""                                 # 设备：设备码或旧版码境用户名
        self.uid = ""
        self.bind_key_str = ""                          # _bindkey/_unbindkey：经签名验证的客户端公钥
        self.up_tr = None                               # 访客：连到设备的上游 Transport
        self._pk_up_key = None                          # (dev_id, key_str)：复用探测阶段已建好的上游连接，避免 OpenSSH 两阶段探测重复建连
        self.sessions = {}                              # chanid -> Session
        self.direct = {}                                # chanid -> (目标主机, 端口)

    # ---- 认证
    def get_allowed_auths(self, username):
        u = (username or "").strip()
        if u in ("_bindkey", "_unbindkey"):
            return "publickey"
        return "publickey,password"

    def check_auth_publickey(self, username, key):
        username = (username or "").strip()
        try:
            if username == "_device":
                dev_id = device_id_of(key)
                self.role, self.cuser, self.uid = "device", dev_id, dev_id
                return paramiko.AUTH_SUCCESSFUL
            if username in ("_bindkey", "_unbindkey"):
                self.role = "bindkey"
                self.bind_key_str = key_blob_str(key)
                return paramiko.AUTH_SUCCESSFUL
            return self._auth_visitor_key(username.lower(), key)
        except Exception as e:                          # noqa: BLE001
            log.warning("公钥认证出错：%s: %s", type(e).__name__, e)
            return paramiko.AUTH_FAILED

    def check_auth_password(self, username, password):
        username = (username or "").strip()
        try:
            if username == "_device":
                return self._auth_device_legacy(password)
            if username in ("_bindkey", "_unbindkey"):
                return paramiko.AUTH_FAILED
            return self._auth_visitor_password(username.lower(), password)
        except Exception as e:                          # noqa: BLE001
            log.warning("密码认证出错：%s: %s", type(e).__name__, e)
            return paramiko.AUTH_FAILED

    def _auth_device_legacy(self, token):
        """兼容旧版工具箱被控端（用码境登录凭证上线），升级后自动切到公钥无账号上线。"""
        r = who(token)
        if not r:
            time.sleep(1)
            return paramiko.AUTH_FAILED
        if not NAME_RE.match(r[1]):
            log.info("拒绝旧版设备：用户名不是英文 %r", r[1])
            return paramiko.AUTH_FAILED
        self.role, self.cuser, self.uid = "device", r[1].lower(), r[0]
        return paramiko.AUTH_SUCCESSFUL

    def _fail_limited(self, target):
        n, until = FAILS.get(target, (0, 0))
        return n >= 8 and until > time.time()

    def _note_fail(self, target):
        n, until = FAILS.get(target, (0, 0))
        FAILS[target] = (n + 1 if until > time.time() or n < 8 else 1, time.time() + 300)
        time.sleep(1)

    def _auth_visitor_password(self, user, password):
        """主控端密码连接：必须携带码境登录凭证（\\x00cl1\\x00<token>\\x00<share_pw>），由中转核实身份后才转发密码给被控端。"""
        dev_id = user.partition("+")[0]
        if self._fail_limited(dev_id):
            time.sleep(1)
            return paramiko.AUTH_FAILED
        if not password or not password.startswith(TOKEN_PREFIX):
            log.info("拒绝未登录密码访客 -> %s", dev_id)
            self._note_fail(dev_id)
            return paramiko.AUTH_FAILED
        rest = password[len(TOKEN_PREFIX):]
        token, sep, share_pw = rest.partition("\x00")
        if not sep or not token or not share_pw:
            self._note_fail(dev_id)
            return paramiko.AUTH_FAILED
        r = who(token)
        if not r:
            log.info("拒绝无效码境凭证访客 -> %s", dev_id)
            self._note_fail(dev_id)
            return paramiko.AUTH_FAILED
        visitor_name = r[1]
        with DLOCK:
            dev = DEVICES.get(dev_id)
        tr = dev["t"] if dev else None
        ok = False
        up = None
        if tr is not None and tr.is_active():
            try:
                ch = tr.open_forwarded_tcpip_channel(("127.0.0.1", 0), ("127.0.0.1", 0))
                up = paramiko.Transport(ch)
                up.start_client(timeout=12)
                up.auth_password("relay+" + visitor_name, share_pw)
                _close_quiet(self.up_tr)
                self.up_tr = up
                self._pk_up_key = None
                ok = True
            except paramiko.AuthenticationException:
                pass
            except Exception as e:                      # noqa: BLE001
                log.info("访客 %s 连设备 %s 失败：%s: %s", visitor_name, dev_id, type(e).__name__, e)
        if not ok:
            _close_quiet(up)
            self._note_fail(dev_id)
            return paramiko.AUTH_FAILED
        FAILS.pop(dev_id, None)
        self.role = "visitor"
        log.info("访客密码登录 %s ← 码境用户 %s", dev_id, visitor_name)
        return paramiko.AUTH_SUCCESSFUL

    def _auth_visitor_key(self, user, key):
        """主控端公钥连接：要求公钥已绑定码境账号（bound_keys.json），且被控端接受该公钥（在本次共享的 authorized_keys 中）。"""
        dev_id = user.partition("+")[0]
        if self._fail_limited(dev_id):
            time.sleep(1)
            return paramiko.AUTH_FAILED
        kstr = key_blob_str(key)
        bound = lookup_bound_key(kstr)
        if not bound or not bound.get("username"):
            log.info("拒绝未绑定码境账号的公钥 -> %s", dev_id)
            return paramiko.AUTH_FAILED
        # OpenSSH 先发无签名探测（PK_OK），再发带签名正式请求：两次会连续进这里，复用第一次建好的上游连接，避免重复连被控端
        if self._pk_up_key == (dev_id, kstr) and self.up_tr is not None and self.up_tr.is_active():
            self.role = "visitor"
            return paramiko.AUTH_SUCCESSFUL
        visitor_name = bound["username"]
        with DLOCK:
            dev = DEVICES.get(dev_id)
        tr = dev["t"] if dev else None
        secret = dev.get("secret", "") if dev else ""
        if tr is None or not tr.is_active() or not secret:
            return paramiko.AUTH_FAILED
        ok = False
        up = None
        try:
            ch = tr.open_forwarded_tcpip_channel(("127.0.0.1", 0), ("127.0.0.1", 0))
            up = paramiko.Transport(ch)
            up.start_client(timeout=12)
            up.auth_password("relay-key+" + visitor_name, secret + "\n" + kstr)
            _close_quiet(self.up_tr)
            self.up_tr = up
            self._pk_up_key = (dev_id, kstr)
            ok = True
        except paramiko.AuthenticationException:
            pass
        except Exception as e:                          # noqa: BLE001
            log.info("访客密钥 %s 连设备 %s 失败：%s: %s", visitor_name, dev_id, type(e).__name__, e)
        if not ok:
            _close_quiet(up)
            return paramiko.AUTH_FAILED
        FAILS.pop(dev_id, None)
        self.role = "visitor"
        log.info("访客密钥通过预检 %s ← 码境用户 %s", dev_id, visitor_name)
        return paramiko.AUTH_SUCCESSFUL

    # ---- 设备：tcpip-forward（登记设备码 + 内部秘钥；通道由中转主动开）
    def check_port_forward_request(self, address, port):
        if self.role != "device" or not self.transport.is_authenticated():
            return False
        secret = address[2:] if isinstance(address, str) and address.startswith("s:") else ""
        t = self.transport
        with DLOCK:
            old = DEVICES.get(self.cuser)
            DEVICES[self.cuser] = {"t": t, "since": time.time(), "uid": self.uid, "secret": secret}
        log.info("设备上线：%s（共 %d 台%s）", self.cuser, len(DEVICES), "，支持密钥" if secret else "")
        if old and old["t"] is not t:
            _close_quiet(old["t"])                      # 同一个设备码只留最新的一条连接
        return port or 22301

    def cancel_port_forward_request(self, address, port):
        pass

    # ---- 通道（Paramiko 保证认证成功后才调用；仍检查 is_authenticated 兜底）
    def check_channel_request(self, kind, chanid):
        if not self.transport.is_authenticated():
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        if self.role in ("visitor", "bindkey") and kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        if self.role != "visitor" or not self.transport.is_authenticated():
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        self.direct[chanid] = destination
        return paramiko.OPEN_SUCCEEDED

    def _sess(self, channel):
        s = self.sessions.get(channel.get_id())
        if s is None:
            s = self.sessions[channel.get_id()] = Session(channel, self.up_tr)
        return s

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        if self.role != "visitor":
            return False
        self._sess(channel).pty = (term.decode() if isinstance(term, bytes) else term, width, height, pixelwidth, pixelheight)
        return True

    def check_channel_window_change_request(self, channel, width, height, pixelwidth, pixelheight):
        s = self.sessions.get(channel.get_id())
        if s and s.up:
            try:
                s.up.resize_pty(width, height, pixelwidth, pixelheight)
            except Exception:                           # noqa: BLE001
                pass
        return True

    def check_channel_env_request(self, channel, name, value):
        return False

    def _go(self, channel, how):
        if self.role != "visitor" or self.up_tr is None:
            return False
        s = self._sess(channel)
        try:
            s.open_up()
            s.start(how)
            return True
        except Exception as e:                          # noqa: BLE001
            log.info("开会话失败：%s: %s", type(e).__name__, e)
            return False

    def check_channel_shell_request(self, channel):
        return self._go(channel, lambda up: up.invoke_shell())

    def check_channel_exec_request(self, channel, command):
        cmd = command.decode("utf-8", "replace") if isinstance(command, bytes) else command
        if self.role == "bindkey":
            threading.Thread(target=self._handle_bindkey, args=(channel, cmd), daemon=True).start()
            return True
        return self._go(channel, lambda up: up.exec_command(cmd))

    def check_channel_subsystem_request(self, channel, name):
        return self._go(channel, lambda up: up.invoke_subsystem(name))

    def _handle_bindkey(self, channel, cmd):
        """处理已通过私钥签名验证的公钥绑定/解绑命令：bind <coderland_token> | unbind。"""
        try:
            parts = cmd.strip().split(None, 1)
            op = parts[0] if parts else ""
            if op == "bind" and len(parts) == 2:
                r = who(parts[1].strip())
                if not r:
                    channel.sendall_stderr(b"ERR invalid_token\n")
                    channel.send_exit_status(1)
                else:
                    bind_key(self.bind_key_str, r[0], r[1])
                    log.info("公钥已绑定到码境用户：%s", r[1])
                    channel.sendall(("OK %s\n" % r[1]).encode("utf-8"))
                    channel.send_exit_status(0)
            elif op == "unbind":
                unbind_key(self.bind_key_str)
                log.info("公钥已解除绑定")
                channel.sendall(b"OK\n")
                channel.send_exit_status(0)
            else:
                channel.sendall_stderr(b"ERR bad_command\n")
                channel.send_exit_status(2)
        except Exception as e:                          # noqa: BLE001
            log.warning("bindkey 失败：%s: %s", type(e).__name__, e)
            try:
                channel.sendall_stderr(("ERR %s\n" % e).encode("utf-8", "replace"))
                channel.send_exit_status(1)
            except Exception:                           # noqa: BLE001
                pass
        finally:
            _close_quiet(channel)


def _direct_loop(iface, t):
    """访客开的 direct-tcpip 通道（ssh -L / -J）：经设备原样转发。"""
    while t.is_active() and iface.up_tr is not None and iface.up_tr.is_active():        # 设备那头断了（被踢、重置密码），访客这条也一起断
        chan = t.accept(1)
        if chan is None:
            continue
        dest = iface.direct.pop(chan.get_id(), None)
        if dest is None:
            continue                                    # session 通道在 check_channel_*_request 里自己处理

        def run(chan=chan, dest=dest):
            try:
                up = iface.up_tr.open_channel("direct-tcpip", dest, ("127.0.0.1", 0))
            except Exception:                           # noqa: BLE001
                chan.close()
                return
            threading.Thread(target=_pipe, args=(chan.recv, up.sendall, lambda: up.shutdown_write()), daemon=True).start()
            _pipe(up.recv, chan.sendall, lambda: (chan.close(), up.close()))
        threading.Thread(target=run, daemon=True).start()


def serve(cl, addr, hostkey):
    t = paramiko.Transport(cl)
    t.add_server_key(hostkey)
    t.set_keepalive(20)
    iface = Iface(addr)
    iface.transport = t
    try:
        t.start_server(server=iface)
        for _ in range(300):                            # 等真正通过认证（最多 30 秒；注意公钥认证会先于验签调 check_auth_publickey，所以必须看 is_authenticated）
            if t.is_authenticated() or not t.is_active():
                break
            time.sleep(0.1)
        if not t.is_authenticated():
            return
        if iface.role == "device":
            while t.is_active():
                time.sleep(1)
            with DLOCK:
                if DEVICES.get(iface.cuser, {}).get("t") is t:
                    DEVICES.pop(iface.cuser, None)
            log.info("设备下线：%s", iface.cuser)
        elif iface.role == "bindkey":
            deadline = time.time() + 15
            while t.is_active() and time.time() < deadline:
                time.sleep(0.2)
        else:
            _direct_loop(iface, t)
    except Exception as e:                              # noqa: BLE001
        log.info("连接处理出错：%s: %s", type(e).__name__, e)
    finally:
        # 无论怎么结束（含验签失败、认证后立刻断开），通往设备的上游连接和访客连接都要关掉，绝不泄漏
        _close_quiet(iface.up_tr)
        _close_quiet(t)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    _load_bound_keys()
    hostkey = _host_key()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((HOST, PORT))
    s.listen(100)
    log.info("中转已启动 %s:%d（已加载 %d 把绑定公钥）", HOST, PORT, len(BOUND_KEYS))
    while True:
        cl, addr = s.accept()
        threading.Thread(target=serve, args=(cl, addr, hostkey), daemon=True).start()


if __name__ == "__main__":
    main()
