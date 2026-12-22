# -*- coding: utf-8 -*-
"""“共享本机 SSH”：在工具箱里开一个内置 SSH 服务，通过公网中转把本机共享给经你点击允许的码境用户（命令行、scp/sftp、VS Code/Claude 都行）。

- 被控端无需登录码境账号、无需共享密码：每台设备有固定 9 位用户 ID（若登录了码境账号，也同时支持用码境用户名连接）。
- 首次连接时弹窗显示主控方的码境用户名与头像，点击「允许」后放行并自动配置免密密钥，本次共享期间该用户无需再次授权。
- 关闭共享后自动删除写入 ~/.ssh/authorized_keys 的临时密钥；重新开启后需再次授权（开启「长期开启」时记住已授权用户及其密钥）。"""
import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import posixpath
import re
import secrets
import select
import socket
import stat as statmod
import subprocess
import sys
import threading
import time

import paramiko

from majing.core import sharetunnel
from majing.settings import settings

NOWIN = 0x08000000 if sys.platform == "win32" else 0
_ALPHA = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _gen_temp_pw(length=6):
    """生成易读的随机临时密码（避开 0/O/1/l/I）。"""
    return "".join(secrets.choice(_ALPHA) for _ in range(length))
log = logging.getLogger("majing.share")
_KEY_TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
              "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")


def _approved_path():
    return os.path.join(_data_dir(), "share_approved.json")


def _load_approved():
    """读取持久化的已授权用户（仅在开启「长期开启」时加载）。"""
    try:
        with open(_approved_path(), encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return {}
        out = {}
        for k, v in d.items():
            if not isinstance(v, dict):
                continue
            uid = str(v.get("uid") or k).strip()
            uname = str(v.get("username") or "").strip()
            if not uid or not uname:
                continue
            keys = [str(x).strip() for x in (v.get("keys") or []) if isinstance(x, str) and x.strip()]
            out[uid] = {
                "uid": uid, "username": uname, "name": str(v.get("name") or uname).strip(),
                "avatar": str(v.get("avatar") or "").strip(), "ts": float(v.get("ts") or 0),
                "keys": keys,
            }
        return out
    except FileNotFoundError:
        return {}
    except Exception as e:                                   # noqa: BLE001
        log.warning("读取已授权用户列表失败：%s", e)
        return {}


def _save_approved(data):
    p = _approved_path()
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError as e:
        log.warning("保存已授权用户列表失败：%s", e)


def _clear_approved_file():
    try:
        os.remove(_approved_path())
    except OSError:
        pass


def _unattended_path():
    return os.path.join(_data_dir(), "share_unattended.json")


def has_unattended_password():
    """本机是否设置了可选的无人值守密码。"""
    try:
        with open(_unattended_path(), encoding="utf-8") as f:
            d = json.load(f)
        return isinstance(d, dict) and bool(d.get("salt")) and bool(d.get("hash"))
    except Exception:                                        # noqa: BLE001
        return False


def get_unattended_password():
    """读取本机已保存的长期密码明文（用于「我是被控」小眼睛查看）；旧版仅存哈希时返回空串。"""
    try:
        with open(_unattended_path(), encoding="utf-8") as f:
            d = json.load(f)
        enc = str(d.get("enc") or "").strip() if isinstance(d, dict) else ""
        if not enc:
            return ""
        from majing.core import account
        return account._unprotect(base64.b64decode(enc)).decode("utf-8")
    except Exception:                                        # noqa: BLE001
        return ""


def set_unattended_password(pw):
    """设置或清除可选的长期密码（PBKDF2-HMAC-SHA256 哈希用于校验 + 本机 DPAPI/0600 加密副本供本机查看）。"""
    pw = str(pw or "").strip()
    p = _unattended_path()
    if not pw:
        try:
            os.remove(p)
        except OSError:
            pass
        return {"ok": True, "has_unattended_pw": False, "unattended_pw": ""}
    if len(pw) < 4:
        return {"ok": False, "error": "长期密码至少 4 位。"}
    if len(pw) > 64:
        return {"ok": False, "error": "长期密码最长 64 位。"}
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 200_000)
    enc = ""
    try:
        from majing.core import account
        enc = base64.b64encode(account._protect(pw.encode("utf-8"))).decode("ascii")
    except Exception as e:                                   # noqa: BLE001
        log.warning("加密保存长期密码查看副本失败：%s", e)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"salt": salt.hex(), "hash": dk.hex(), "enc": enc}, f)
    if sys.platform != "win32":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, p)
    return {"ok": True, "has_unattended_pw": True, "unattended_pw": pw}


def verify_unattended_password(pw):
    pw = str(pw or "").strip()
    if not pw:
        return False
    try:
        with open(_unattended_path(), encoding="utf-8") as f:
            d = json.load(f)
        salt = bytes.fromhex(str(d.get("salt") or ""))
        expect = bytes.fromhex(str(d.get("hash") or ""))
        if not salt or not expect:
            return False
        got = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(got, expect)
    except Exception:                                        # noqa: BLE001
        return False


def _auth_keys_path():
    d = os.environ.get("CLAUDE_SSH_DIR") or os.path.join(os.path.expanduser("~"), ".ssh")
    return os.path.join(d, "authorized_keys")


def _temp_keys_state_path():
    return os.path.join(_data_dir(), "share_temp_keys.json")


def _extract_key_blob(line):
    """从 authorized_keys 一行里提取 "<类型> <base64>"；注释/空行返回 None。"""
    s = (line or "").lstrip("\ufeff").strip()
    if not s or s.startswith("#"):
        return None
    parts = s.split()
    for i, tok in enumerate(parts):
        if tok in _KEY_TYPES and i + 1 < len(parts):
            return "%s %s" % (tok, parts[i + 1])
    return None


def _authorized_blobs():
    p = _auth_keys_path()
    out = set()
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                b = _extract_key_blob(line)
                if b:
                    out.add(b)
    except OSError:
        pass
    return out


def _snapshot_auth_keys():
    """开启共享时记录原有的 authorized_keys 快照，关闭/崩溃恢复时只删除共享期间新增的公钥，绝不动用户原有的密钥。"""
    p = _auth_keys_path()
    state = {"existed": os.path.exists(p), "base_blobs": sorted(_authorized_blobs())}
    sp = _temp_keys_state_path()
    tmp = sp + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, sp)
    except OSError as e:
        log.warning("保存共享密钥快照失败：%s", e)


def cleanup_temp_keys():
    """删除本次共享期间写入 authorized_keys 的临时公钥（保留开启共享前已有的公钥）。返回删除条数。"""
    sp = _temp_keys_state_path()
    if not os.path.exists(sp):
        return 0
    try:
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:                                        # noqa: BLE001
        st = None
    removed = 0
    if isinstance(st, dict):
        existed = bool(st.get("existed"))
        base = set(st.get("base_blobs") or [])
        ak = _auth_keys_path()
        if os.path.exists(ak):
            try:
                with open(ak, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                kept = []
                for line in lines:
                    b = _extract_key_blob(line)
                    if b is not None and b not in base:
                        removed += 1
                    else:
                        kept.append(line)
                if removed:
                    if not existed and not any(x.strip() for x in kept):
                        os.remove(ak)
                    else:
                        tmp = ak + ".tmp-share"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.writelines(kept)
                        os.replace(tmp, ak)
                    log.info("共享关闭：已自动删除 %d 把临时配置的 SSH 公钥", removed)
            except OSError as e:
                log.warning("清理共享临时公钥失败：%s", e)
    try:
        os.remove(sp)
    except OSError:
        pass
    return removed


def _remove_keys_from_auth_file(key_blobs):
    """撤销单个已授权用户时，从 authorized_keys 中删除该用户的临时公钥（不动开启共享前原有的公钥）。"""
    targets = {b.strip() for b in (key_blobs or []) if b and b.strip()}
    if not targets:
        return 0
    ak = _auth_keys_path()
    if not os.path.exists(ak):
        return 0
    base = set()
    existed = True
    try:
        with open(_temp_keys_state_path(), encoding="utf-8") as f:
            st = json.load(f)
        if isinstance(st, dict):
            existed = bool(st.get("existed"))
            base = set(st.get("base_blobs") or [])
    except Exception:                                        # noqa: BLE001
        pass
    removable = targets - base
    if not removable:
        return 0
    removed = 0
    try:
        with open(ak, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        kept = []
        for line in lines:
            b = _extract_key_blob(line)
            if b is not None and b in removable:
                removed += 1
            else:
                kept.append(line)
        if removed:
            if not existed and not any(x.strip() for x in kept):
                os.remove(ak)
            else:
                tmp = ak + ".tmp-share"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.writelines(kept)
                os.replace(tmp, ak)
    except OSError as e:
        log.warning("移除单个用户临时公钥失败：%s", e)
    return removed


def get_device_id():
    """获取（必要时自动生成）本机的固定 9 位数字用户 ID，设置页与共享页共用。"""
    return sharetunnel.device_id(_host_key())


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _host_key():
    """固定的主机密钥（别人第一次连时记住指纹，之后不会因为重开服务而报“指纹变了”）。"""
    path = os.path.join(_data_dir(), "share_host_ed25519")
    if not os.path.exists(path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        k = ed25519.Ed25519PrivateKey.generate()
        with open(path, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        from majing.core import sshhosts
        sshhosts._lock_down(path)
    return paramiko.PKey.from_path(path)


def local_ips():
    """这台电脑的 IPv4 地址（局域网 / VPN），主出口地址排第一。"""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(ai[4][0])
    except Exception:
        pass
    if sys.platform == "darwin":
        for iface in ("en0", "en1", "en2", "en3"):
            try:
                r = subprocess.run(["ipconfig", "getifaddr", iface], capture_output=True, text=True, timeout=1.5)
                ip = (r.stdout or "").strip()
                if ip:
                    ips.append(ip)
            except Exception:
                pass
    out = []
    for ip in ips:
        if ip.startswith(("127.", "169.254.", "0.", "198.18.", "198.19.")) or ip in out:      # 198.18/15 是 Clash 等工具的虚拟网卡，别人连不上
            continue
        out.append(ip)

    def rank(ip):                       # 常见局域网地址排前面，docker 之类的排最后
        a = ip.split(".")
        if ip.startswith("192.168."):
            return 0
        if a[0] == "10":
            return 1
        if a[0] == "172" and 16 <= int(a[1]) <= 31:
            return 3 if a[1] in ("17", "18") else 2
        return 4
    out.sort(key=rank)
    return out


def _win_path(p):
    """SFTP 虚拟路径 ↔ Windows 路径：/C:/Users/x ↔ C:\\Users\\x；根目录 / 列出所有盘符。"""
    p = posixpath.normpath("/" + p.lstrip("/")) if p else "/"
    m = re.match(r"^/([A-Za-z]):(/.*)?$", p)
    if m:
        return m.group(1) + ":" + (m.group(2) or "/")
    return None


class _Handle(paramiko.SFTPHandle):
    def stat(self):
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def chattr(self, attr):
        return paramiko.SFTP_OK


class _SFTP(paramiko.SFTPServerInterface):
    """整盘可读写的 SFTP（权限=当前用户）。Windows 上路径形如 /C:/Users/…。"""
    WIN = sys.platform == "win32"

    def __init__(self, server, *a, **k):
        super().__init__(server, *a, **k)

    def _real(self, path):
        if not self.WIN:
            return posixpath.normpath("/" + path.lstrip("/")) if path else "/"
        return _win_path(path)

    def canonicalize(self, path):
        if path in ("", "."):
            home = os.path.expanduser("~")
            return ("/" + home.replace("\\", "/")) if self.WIN else home
        return posixpath.normpath(path if path.startswith("/") else "/" + path)

    def list_folder(self, path):
        try:
            r = self._real(path)
            out = []
            if r is None:
                for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                    if os.path.exists(d + ":\\"):
                        a = paramiko.SFTPAttributes()
                        a.filename = d + ":"
                        a.st_mode = statmod.S_IFDIR | 0o755
                        a.st_size = 0
                        out.append(a)
                return out
            for fn in os.listdir(r):
                try:
                    a = paramiko.SFTPAttributes.from_stat(os.stat(os.path.join(r, fn)))
                except OSError:
                    continue
                a.filename = fn
                out.append(a)
            return out
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def stat(self, path):
        try:
            r = self._real(path)
            if r is None:
                a = paramiko.SFTPAttributes()
                a.st_mode = statmod.S_IFDIR | 0o755
                return a
            return paramiko.SFTPAttributes.from_stat(os.stat(r))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    lstat = stat

    def open(self, path, flags, attr):
        try:
            r = self._real(path)
            flags |= getattr(os, "O_BINARY", 0)
            fd = os.open(r, flags, 0o644)
        except (OSError, TypeError) as e:
            return paramiko.SFTPServer.convert_errno(getattr(e, "errno", 2) or 2)
        if flags & os.O_WRONLY:
            mode = "ab" if flags & os.O_APPEND else "wb"
        elif flags & os.O_RDWR:
            mode = "a+b" if flags & os.O_APPEND else "r+b"
        else:
            mode = "rb"
        f = os.fdopen(fd, mode)
        h = _Handle(flags)
        h.filename, h.readfile, h.writefile = r, f, f
        return h

    def mkdir(self, path, attr):
        return self._do(lambda r: os.mkdir(r))(path)

    def rmdir(self, path):
        return self._do(lambda r: os.rmdir(r))(path)

    def remove(self, path):
        return self._do(lambda r: os.remove(r))(path)

    def rename(self, old, new):
        try:
            os.replace(self._real(old), self._real(new))
            return paramiko.SFTP_OK
        except (OSError, TypeError) as e:
            return paramiko.SFTPServer.convert_errno(getattr(e, "errno", 1) or 1)

    def posix_rename(self, old, new):
        return self.rename(old, new)                 # os.replace 本来就会覆盖，和 posix-rename 扩展的语义一样

    def chattr(self, path, attr):
        return paramiko.SFTP_OK

    def _do(self, fn):
        def run(path):
            try:
                fn(self._real(path))
                return paramiko.SFTP_OK
            except (OSError, TypeError) as e:
                return paramiko.SFTPServer.convert_errno(getattr(e, "errno", 1) or 1)
        return run


class _Recode:
    """Windows 控制台程序按 OEM 代码页（中文系统是 GBK）输出；对外统一转成 UTF-8。已经是合法 UTF-8 的输出原样放行。"""

    def __init__(self, on):
        import codecs
        self.on, self.dec, self.oem = on, codecs.getincrementaldecoder("utf-8")("strict"), None
        self._codecs = codecs

    def conv(self, b):
        if not self.on:
            return b
        if self.oem is None:
            try:
                return self.dec.decode(b).encode("utf-8")
            except UnicodeDecodeError:
                try:
                    import ctypes
                    name = "cp%d" % ctypes.windll.kernel32.GetOEMCP()
                    self._codecs.lookup(name)
                except Exception:
                    name = "cp936"
                self.oem = self._codecs.getincrementaldecoder(name)("replace")
                self.oem_first = True
        return self.oem.decode(b).encode("utf-8")


class _Limiter:
    """同时服务的连接数上限：总数封顶 + 单个来源 IP 封顶。回环地址（127.0.0.1，经公网中转进来的访客都是这个来源）只计入总数，不受单 IP 限制。
    思路借自 LocalSend（Apache-2.0）packages/core/src/http/server/connection_limit.rs，这里是自己重写的 Python 版。"""

    def __init__(self, max_total, max_per_ip):
        self.max_total, self.max_per_ip = max_total, max_per_ip
        self.total = 0
        self.per_ip = {}
        self._lock = threading.Lock()

    def acquire(self, ip):
        loop = ip in ("127.0.0.1", "::1")
        with self._lock:
            if self.total >= self.max_total or (not loop and self.per_ip.get(ip, 0) >= self.max_per_ip):
                return False
            self.total += 1
            if not loop:
                self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
            return True

    def release(self, ip):
        loop = ip in ("127.0.0.1", "::1")
        with self._lock:
            self.total = max(0, self.total - 1)
            if not loop:
                n = self.per_ip.get(ip, 0) - 1
                if n > 0:
                    self.per_ip[ip] = n
                else:
                    self.per_ip.pop(ip, None)


_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_FAKEIP = ipaddress.ip_network("198.18.0.0/15")     # Clash / Mihomo 的 fake-IP：域名都被解析到这里再由代理转发，等于能去公网，不算内网


def _fwd_allowed(ip):
    """跳板只转发到内网：RFC1918、本机回环、链路本地、运营商级 NAT（100.64/10，Tailscale 等）、IPv6 ULA。"""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    if a.is_multicast or a.is_unspecified or a.is_reserved or (a.version == 4 and a in _FAKEIP):
        return False
    return a.is_private or a.is_loopback or a.is_link_local or (a.version == 4 and a in _CGNAT)


def _fwd_pump(t, chanid, sock):
    """等 paramiko 建好这条 direct-tcpip 通道（检查通过后才建），然后双向搬数据。"""
    ch = None
    for _ in range(100):
        ch = t._channels.get(chanid)
        if ch is not None or not t.is_active():
            break
        time.sleep(0.02)
    if ch is None:
        sock.close()
        return

    def up():                                    # 目标 → 通道
        try:
            while True:
                b = sock.recv(65536)
                if not b:
                    break
                ch.sendall(b)
        except Exception:                        # noqa: BLE001
            pass
        finally:
            try:
                ch.shutdown_write()
            except Exception:                    # noqa: BLE001
                pass
    th = threading.Thread(target=up, daemon=True, name="share-fwd-up")
    th.start()
    try:
        while True:                              # 通道 → 目标
            b = ch.recv(65536)
            if not b:
                break
            sock.sendall(b)
    except Exception:                            # noqa: BLE001
        pass
    try:
        sock.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    th.join(timeout=30)
    try:
        sock.close()
    except OSError:
        pass
    ch.close()


class _Iface(paramiko.ServerInterface):
    def __init__(self, srv, ip, sid, t=None):
        self.srv, self.ip, self.sid, self.t = srv, ip, sid, t
        self.size = {}

    def get_allowed_auths(self, username):
        return "publickey,password"

    def check_auth_publickey(self, username, key):
        return paramiko.AUTH_SUCCESSFUL if self.srv._auth_pubkey(self.ip, username, key, self.sid) else paramiko.AUTH_FAILED

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if self.srv._auth(self.ip, username, password, self.sid, self.t) else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        return self.srv._forward_open(self.sid, self.t, chanid, destination)

    def check_channel_pty_request(self, channel, term, width, height, pw, ph, modes):
        self.size[channel.chanid] = (width, height)
        return True

    def check_channel_window_change_request(self, channel, width, height, pw, ph):
        self.size[channel.chanid] = (width, height)
        self.srv._resize(channel, width, height)
        return True

    def check_channel_shell_request(self, channel):
        self.srv._tag(self.sid, "终端")
        threading.Thread(target=self.srv._shell, args=(channel, self.size.get(channel.chanid, (80, 24))), daemon=True).start()
        return True

    def check_channel_exec_request(self, channel, command):
        self.srv._tag(self.sid, "命令")
        threading.Thread(target=self.srv._exec, args=(channel, command.decode("utf-8", "replace"), self.sid), daemon=True).start()
        return True

    def check_channel_env_request(self, channel, name, value):
        return False

    def check_channel_subsystem_request(self, channel, name):
        self.srv._tag(self.sid, "SFTP" if name == "sftp" else name)
        return super().check_channel_subsystem_request(channel, name)


class ShareServer:
    MAX_FAILS = 5
    MAX_CONNECTIONS = 64                         # 同时服务的连接总数
    MAX_PER_IP = 8                               # 同一个来源最多同时几个（VS Code Remote-SSH、Termius 这类客户端一个人会开好几条）；回环地址（中转）只算总数
    LOCK_SECS = 600
    ASK_TIMEOUT = 60                             # 弹窗等待对方点击「允许」的超时秒数

    def __init__(self, on_change=None, on_ask=None):
        self.on_change = on_change or (lambda info: None)
        self.on_ask = on_ask or (lambda req: None)
        self._lock = threading.RLock()
        self.sock = None
        self.port = 0
        self.lan_sock = None        # 内网监听（0.0.0.0）：只接受同账号设备的公钥，给 BUU 校园网 / 同一路由器下的同账号设备直连
        self.lan_port = 0
        self.user = ""
        self.expires = 0            # 0 = 一直开到关闭工具箱
        self.started = 0
        self.sessions = {}          # sid -> {ip, since, transport, kinds, who, uid, name, avatar}
        self.log = []               # 最近的连接记录
        self._fails = {}            # ip -> (次数, 解锁时间)
        self._ptys = {}
        self._stop = threading.Event()
        self._hostkey = None
        self._sid = 0
        self._pend_kinds = {}
        self._pend_meta = {}
        self._approved = {}         # uid -> {uid, username, name, avatar, ts, keys: [...]}
        self._pending = {}          # req_id -> {id, uid, username, name, avatar, since, expires, ev, decision}
        self._relay_secret = ""
        self._temp_pw = _gen_temp_pw()
        self.device_code = ""
        self._limiter = _Limiter(self.MAX_CONNECTIONS, self.MAX_PER_IP)
        self.tunnel = sharetunnel.ShareTunnel(lambda: self._changed())      # 公网入口（反向隧道到 code.zuicat.cn，免登录用固定用户 ID 上线）
        cleanup_temp_keys()                                                 # 若上次异常退出残留共享期间配置的公钥，启动时立刻清掉
        _clear_approved_file()                                              # 每次重启工具箱需重新点击弹窗允许（或使用无人值守密码）

    # ------------------------------------------------------------ 状态
    @property
    def on(self):
        return self.sock is not None

    def device_id(self):
        with self._lock:
            if not self.device_code:
                try:
                    self._hostkey = self._hostkey or _host_key()
                    self.device_code = sharetunnel.device_id(self._hostkey)
                except Exception as e:                       # noqa: BLE001
                    log.warning("生成用户 ID 失败：%s", e)
            return self.device_code

    def _public_req(self, r):
        return {
            "id": r["id"], "uid": r["uid"], "username": r["username"],
            "name": r["name"], "avatar": r["avatar"],
            "since": r["since"], "expires": r["expires"],
        }

    def info(self):
        did = self.device_id()
        rd_info = {}
        try:
            from majing.core import rdesk
            rd_info = rdesk.host_status()
        except Exception:                                    # noqa: BLE001
            pass
        with self._lock:
            return {
                "on": self.on, "port": self.port, "lan_port": self.lan_port, "user": self.user,
                "device_id": did, "device_code": did,
                "enabled_pref": bool(settings.get("share_enabled", True)),
                "temp_pw": self._temp_pw,
                "has_unattended_pw": has_unattended_password(),
                "unattended_pw": get_unattended_password(),
                "rdesk": rd_info,
                "public": self.tunnel.public if self.on else None,
                "tunnel_error": self.tunnel.error if self.on else "",
                "tunnel_running": self.tunnel.running if self.on else False,
                "expires": self.expires, "started": self.started,
                "sessions": [{
                    "sid": k, "ip": v["ip"], "since": v["since"],
                    "kinds": list(v.get("kinds", {})), "who": v.get("who", ""),
                    "uid": v.get("uid", ""), "name": v.get("name", ""), "avatar": v.get("avatar", ""),
                    "self": self._is_self(v),   # 同账号自己的设备（后台取信息、反向直连），界面不当成“有人连上”
                } for k, v in self.sessions.items()],
                "approved": [{
                    "uid": v["uid"], "username": v["username"],
                    "name": v["name"], "avatar": v["avatar"], "ts": v["ts"],
                } for v in self._approved.values() if not self._same_account(v.get("uid", ""))],   # 自己账号的设备不用授权，不列出来
                "pending": [self._public_req(r) for r in self._pending.values()],
                "log": list(self.log[-8:]),
            }

    def set_unattended_password(self, pw):
        r = set_unattended_password(pw)
        if r.get("ok"):
            self._note("已设置长期密码" if r.get("has_unattended_pw") else "已清除长期密码")
            self._changed()
            return {"ok": True, **self.info()}
        return r

    def set_auto_start(self, on):
        """兼容旧接口：同步更新 share_enabled 开关。"""
        settings.set("share_enabled", bool(on))
        self._changed()
        return {"ok": True, **self.info()}

    def refresh_tunnel(self):
        """码境账号登录/解绑/改名后同步刷新中转登记的用户名别名。"""
        if self.on:
            self.tunnel.refresh()

    def _tag(self, sid, kind):
        """记下这条连接在干什么（终端/命令/SFTP），共享窗口里显示：一个客户端（VS Code、Termius…）会同时开好几条连接。"""
        with self._lock:
            v = self.sessions.get(sid)
            d = v.setdefault("kinds", {}) if v is not None else self._pend_kinds.setdefault(sid, {})        # 会话还没登记（认证刚过、请求就来了）先暂存
            d[kind] = d.get(kind, 0) + 1
        self._changed()

    def _changed(self):
        try:
            self.on_change(self.info())
        except Exception:
            pass

    def _note(self, text):
        self.log.append({"t": time.time(), "text": text})
        del self.log[:-30]

    def _approve_locked(self, uid, username, name, avatar, mode="temp"):
        prev = self._approved.get(uid) or {}
        prev_mode = prev.get("mode") or ""
        final_mode = "permanent" if (mode == "permanent" or prev_mode == "permanent") else (mode or "temp")
        self._approved[uid] = {
            "uid": uid, "username": username, "name": name or username,
            "avatar": avatar or prev.get("avatar") or "",
            "ts": prev.get("ts") or time.time(),
            "keys": list(prev.get("keys") or []),
            "mode": final_mode,
        }
        if settings.get("share_auto_start", False):
            _save_approved(self._approved)

    # ------------------------------------------------------------ 开关与授权管理
    def start(self, seconds=0):
        with self._lock:
            if self.on:
                return {"ok": False, "error": "已经开启了。"}
            cleanup_temp_keys()
            try:
                self._hostkey = self._hostkey or _host_key()
            except Exception as e:
                return {"ok": False, "error": "生成主机密钥失败：%s" % e}
            sock = None
            last = int(settings.get("share_port", 0) or 0)
            for port in ([last] if last else []) + [secrets.randbelow(40000) + 20000 for _ in range(30)]:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    if sys.platform != "win32":
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    s.bind(("127.0.0.1", port))                # 只在本机回环上监听：别人只能经公网中转进来，局域网里不能直连
                    s.listen(20)
                    sock = s
                    break
                except OSError:
                    s.close()
            if not sock:
                return {"ok": False, "error": "找不到可用的端口，请稍后重试。"}
            self.sock, self.port = sock, sock.getsockname()[1]
            settings.set("share_port", self.port)
            self._open_lan_listener()
            self.user = getpass.getuser()
            self._relay_secret = secrets.token_urlsafe(24)
            self._temp_pw = _gen_temp_pw()
            self.device_code = sharetunnel.device_id(self._hostkey)
            _snapshot_auth_keys()                              # 记下开启前的 authorized_keys 快照，关闭后自动删掉新增的密钥
            self._approved.clear()
            _clear_approved_file()
            self._pending.clear()
            self.started = time.time()
            self.expires = (time.time() + int(seconds)) if seconds else 0
            self._fails.clear()
            self.log.clear()
            self._stop.clear()
            self._note("已开启，用户 ID %s，端口 %d" % (self.device_code, self.port))
            threading.Thread(target=self._accept, args=(sock,), daemon=True).start()
            if self.lan_sock is not None:
                threading.Thread(target=self._accept, args=(self.lan_sock,), daemon=True).start()
            threading.Thread(target=self._timer, daemon=True).start()
            self.tunnel.start(self.port, self._hostkey, self._relay_secret)
        self._changed()
        return {"ok": True, **self.info()}

    def stop(self, why="已关闭"):
        with self._lock:
            if not self.on:
                cleanup_temp_keys()
                if not settings.get("share_auto_start", False):
                    self._approved.clear()
                    _clear_approved_file()
                return
            self._stop.set()
            for r in list(self._pending.values()):
                r["decision"] = False
                r["ev"].set()
            self._pending.clear()
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
            if self.lan_sock is not None:
                try:
                    self.lan_sock.close()
                except OSError:
                    pass
                self.lan_sock, self.lan_port = None, 0
            self.tunnel.stop()
            for v in list(self.sessions.values()):
                try:
                    v["transport"].close()
                except Exception:
                    pass
            self.sessions.clear()
            self._relay_secret = ""
            try:
                from majing.core import rdesk
                rdesk.stop_host()                              # 关闭共享时同时停止便携远程桌面并清空临时密码
            except Exception:                                  # noqa: BLE001
                pass
            removed = cleanup_temp_keys()                      # 关闭共享后总是清理写入 authorized_keys 的临时公钥
            self._approved.clear()
            _clear_approved_file()
            self._note(why + (("（已删除 %d 把临时密钥）" % removed) if removed else ""))
        self._changed()

    def respond(self, req_id, allow):
        """响应连接授权弹窗：允许或拒绝某条待处理的连接请求。"""
        with self._lock:
            req = self._pending.pop(str(req_id or ""), None)
            if not req:
                return {"ok": False, "error": "该授权请求已过期或已处理。"}
            req["decision"] = bool(allow)
            label = req["name"] or req["username"]
            if allow:
                self._approve_locked(req["uid"], req["username"], req["name"], req["avatar"], mode="temp")
                self._note("已允许码境用户 %s（%s）连接" % (label, req["username"]))
            else:
                self._note("已拒绝码境用户 %s 的连接请求" % label)
            req["ev"].set()
        self._changed()
        return {"ok": True, **self.info()}

    def revoke(self, uid, extra_keys=None):
        """取消某个用户的授权：断开其所有活跃会话、移出已授权列表，并删除其临时公钥。"""
        uid = str(uid or "").strip()
        extra = [str(k).strip() for k in (extra_keys or []) if isinstance(k, str) and str(k).strip()]
        with self._lock:
            ent = self._approved.pop(uid, None)
            _clear_approved_file()
            keys_to_remove = list((ent or {}).get("keys") or []) + extra
            if keys_to_remove:
                _remove_keys_from_auth_file(keys_to_remove)
            uname = (ent or {}).get("username") or ""
            closed_any = False
            for v in list(self.sessions.values()):
                if (uid and v.get("uid") == uid) or (uname and v.get("who") == uname):
                    closed_any = True
                    try:
                        v["transport"].close()
                    except Exception:
                        pass
            if ent or closed_any or keys_to_remove:
                other_remote = any(
                    not self._is_self(v) and v.get("uid") != uid and (not uname or v.get("who") != uname)
                    for v in self.sessions.values()
                )
                if not other_remote:
                    try:
                        from majing.core import rdesk
                        rdesk.stop_host()                      # 撤销授权时立刻断开并轮换远程桌面临时密码
                    except Exception:                          # noqa: BLE001
                        pass
                self._temp_pw = _gen_temp_pw()
                if ent:
                    self._note("已取消码境用户 %s 的授权" % (ent.get("name") or uname or uid))
                else:
                    self._note("临时会话已断开并清理临时密钥")
        self._changed()
        return {"ok": True, **self.info()}

    def reset_password(self):
        """手动刷新临时密码。"""
        with self._lock:
            self._temp_pw = _gen_temp_pw()
            self._note("已更新临时密码")
        self._changed()
        return {"ok": True, **self.info()}

    def kick(self, sid):
        v = self.sessions.get(sid)
        if v:
            try:
                v["transport"].close()
            except Exception:
                pass
        return True

    def _timer(self):
        while not self._stop.wait(1.0):
            if self.expires and time.time() >= self.expires:
                self.stop("开放时间到，已自动关闭")
                return

    # ------------------------------------------------------------ 连接
    def _accept(self, sock):
        sock.settimeout(0.3)                     # 不能无限阻塞在 accept 上：否则 Linux 上 close 之后端口还会保持监听
        while not self._stop.is_set():
            try:
                cl, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                # Windows 上对方在握手前强行断开（RST）也会让 accept 抛 OSError（ConnectionResetError），不能因此退出；只有真的关了才退
                if self._stop.is_set() or sock.fileno() == -1:
                    return
                time.sleep(0.05)
                continue
            if not self._limiter.acquire(addr[0]):          # 连接数超限：直接断开（思路借自 LocalSend 的 connection_limit：总数封顶 + 单个来源封顶）
                try:
                    cl.close()
                except OSError:
                    pass
                continue
            cl.settimeout(None)
            threading.Thread(target=self._serve_limited, args=(cl, addr[0]), daemon=True).start()

    def _serve_limited(self, cl, ip):
        try:
            self._serve(cl, ip)
        finally:
            self._limiter.release(ip)

    def _serve(self, cl, ip):
        with self._lock:
            self._sid += 1
            sid = self._sid
        t = paramiko.Transport(cl)
        try:
            t.add_server_key(self._hostkey)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTP)
            t.start_server(server=_Iface(self, ip, sid, t))
        except Exception:
            try:
                t.close()
            except Exception:
                pass
            return
        ok = False
        # 等认证通过（最多 75 秒，覆盖 60 秒弹窗授权等待），之后一直挂到连接结束
        for _ in range(750):
            if t.is_authenticated():
                ok = True
                break
            if not t.is_active():
                break
            time.sleep(0.1)
        if not ok:
            with self._lock:
                self._pend_meta.pop(sid, None)
                self._pend_kinds.pop(sid, None)
            t.close()
            return
        with self._lock:
            meta = self._pend_meta.pop(sid, {})
            self.sessions[sid] = {
                "ip": ip, "since": time.time(), "transport": t,
                "kinds": self._pend_kinds.pop(sid, {}),
                "who": meta.get("who", ""), "uid": meta.get("uid", ""),
                "name": meta.get("name", ""), "avatar": meta.get("avatar", ""),
                "self": bool(meta.get("self")),
                "auth_mode": meta.get("auth_mode") or ("permanent" if meta.get("self") else ""),
            }
            label = meta.get("name") or meta.get("who") or ip
            self._note("%s 已连接" % label)
        self._changed()
        while t.is_active() and not self._stop.is_set():
            time.sleep(0.5)
        t.close()
        with self._lock:
            ent = self.sessions.pop(sid, None)
            if ent:
                self._note("%s 已断开" % (ent.get("name") or ent.get("who") or ip))
                uid = ent.get("uid") or ""
                still_on = bool(uid) and any(v.get("uid") == uid for v in self.sessions.values())
                if not still_on and self.on and not self._stop.is_set():
                    self._temp_pw = _gen_temp_pw()             # 每次连接结束自动更新临时密码
        self._changed()

    def _open_lan_listener(self):
        """内网监听（0.0.0.0，端口尽量固定）：同账号设备在 BUU 校园网 / 同一路由器下直连用，只认同账号设备的公钥，不认密码。"""
        if settings.get("share_lan_enabled", True) is False:
            return
        last = int(settings.get("share_lan_port", 0) or 0)
        for port in ([last] if last else []) + [secrets.randbelow(40000) + 20000 for _ in range(30)]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if sys.platform != "win32":
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", port))
                s.listen(20)
            except OSError:
                s.close()
                continue
            self.lan_sock, self.lan_port = s, s.getsockname()[1]
            settings.set("share_lan_port", self.lan_port)
            return
        log.warning("同账号设备内网直连：找不到可用端口，只能走公网中转")

    def serve_socket(self, sock, ip):
        """把一条已经建好的 TCP（反向直连：本机主动连到了同账号设备）当成进站 SSH 连接来服务，鉴权规则同内网直连。"""
        if not self.on or not self._limiter.acquire(ip):
            try:
                sock.close()
            except OSError:
                pass
            return
        threading.Thread(target=self._serve_limited, args=(sock, ip), daemon=True).start()

    def _auth_pubkey(self, ip, username, key, sid):
        # 回环来源（公网中转进来的）一律不认公钥，只走中转核验的码境身份；内网直连 / 反向直连只认同账号设备的公钥
        if ip in ("127.0.0.1", "::1"):
            return False
        try:
            from majing.core import devdisco
            if not devdisco.trusted_key(key.get_base64()):
                return False
            uid = devdisco.my_uid()
        except Exception:                                   # noqa: BLE001
            return False
        with self._lock:
            if not self.on or self._stop.is_set():
                return False
            # 认得这把公钥就是自己账号的设备：直接标记 self。刚启动时本机还没拿到账号 uid（my_uid 为空），只靠 uid 比对会被当成“有人连上”
            self._pend_meta[sid] = {"uid": uid, "who": "同账号设备", "name": "同账号设备（内网 %s）" % ip, "avatar": "", "self": True, "auth_mode": "permanent"}
        return True

    def _is_self(self, meta):
        """这条会话是不是自己账号的设备：认证时账号已知就要和现在的账号一致；刚启动时还不知道账号（uid 空），认得公钥就算。"""
        uid = (meta or {}).get("uid") or ""
        if uid:
            return self._same_account(uid)
        return bool((meta or {}).get("self"))

    def _same_account(self, uid):
        try:
            from majing.core import devdisco
            me = devdisco.my_uid()
        except Exception:                                   # noqa: BLE001
            return False
        return bool(uid) and bool(me) and uid == me

    def _auth_relay_ask(self, body, ask, sid, transport=None):
        try:
            meta = json.loads(body)
        except Exception:                                   # noqa: BLE001
            return False
        if not isinstance(meta, dict):
            return False
        uid = str(meta.get("uid") or "").strip()
        uname = str(meta.get("username") or "").strip()[:32]
        name = str(meta.get("name") or uname).strip()[:64]
        avatar = str(meta.get("avatar") or "").strip()[:512]
        unattended_pw = str(meta.get("pw") or "").strip()
        if not uid or not uname:
            return False
        req_to_emit = None
        pw_authed = False
        with self._lock:
            if not self.on or self._stop.is_set():
                return False
            # 已授权过：若带了密码则校验长期密码升级，否则直接沿用已有授权模式放行
            if uid in self._approved:
                ent = self._approved[uid]
                if unattended_pw:
                    cur_temp = self._temp_pw
                    if has_unattended_password() and verify_unattended_password(unattended_pw):
                        ent["mode"] = "permanent"
                    elif not (cur_temp and hmac.compare_digest(unattended_pw.encode("utf-8"), cur_temp.encode("utf-8"))):
                        self._note("拒绝码境用户 %s：密码不正确" % (name or uname))
                        return False
                if name and ent.get("name") != name:
                    ent["name"] = name
                if avatar and ent.get("avatar") != avatar:
                    ent["avatar"] = avatar
                if uname and ent.get("username") != uname:
                    ent["username"] = uname
                amode = ent.get("mode") or ("permanent" if self._same_account(uid) else "temp")
                self._pend_meta[sid] = {"uid": uid, "who": uname, "name": ent["name"], "avatar": ent["avatar"], "auth_mode": amode}
                return True
            # 同一个码境账号的另一台设备（中转已核验身份）：直接放行，不弹窗
            if self._same_account(uid):
                self._approve_locked(uid, uname, name, avatar, mode="permanent")
                self._pend_meta[sid] = {"uid": uid, "who": uname, "name": name, "avatar": avatar, "auth_mode": "permanent"}
                self._note("同账号设备经公网中转连入")
                pw_authed = True
            # 若对方带了密码：匹配临时密码或长期密码直接授权放行（不弹窗）；密码错直接拒绝（不弹窗）
            elif unattended_pw:
                cur_temp = self._temp_pw
                if cur_temp and hmac.compare_digest(unattended_pw.encode("utf-8"), cur_temp.encode("utf-8")):
                    self._approve_locked(uid, uname, name, avatar, mode="temp")
                    self._pend_meta[sid] = {"uid": uid, "who": uname, "name": name, "avatar": avatar, "auth_mode": "temp"}
                    self._note("码境用户 %s 通过临时密码连入" % (name or uname))
                    pw_authed = True
                elif has_unattended_password() and verify_unattended_password(unattended_pw):
                    self._approve_locked(uid, uname, name, avatar, mode="permanent")
                    self._pend_meta[sid] = {"uid": uid, "who": uname, "name": name, "avatar": avatar, "auth_mode": "permanent"}
                    self._note("码境用户 %s 通过长期密码连入" % (name or uname))
                    pw_authed = True
                else:
                    self._note("拒绝码境用户 %s：密码不正确" % (name or uname))
                    return False
                # 密码直连通过：自动关闭该用户仍在等待的弹窗授权请求
                for rid in [k for k, r_old in list(self._pending.items()) if r_old.get("uid") == uid]:
                    r_old = self._pending.pop(rid, None)
                    if r_old is not None:
                        r_old["decision"] = False
                        r_old["ev"].set()
            elif not ask:
                return False
            else:
                # 同一用户已在等待确认：复用同一个弹窗事件，不重复弹
                existing = next((r for r in self._pending.values() if r["uid"] == uid), None)
                if existing is not None:
                    req = existing
                else:
                    now = time.time()
                    req = {
                        "id": secrets.token_hex(8), "uid": uid, "username": uname,
                        "name": name, "avatar": avatar, "since": now,
                        "expires": now + self.ASK_TIMEOUT, "ev": threading.Event(), "decision": None,
                    }
                    self._pending[req["id"]] = req
                    req_to_emit = self._public_req(req)
        if pw_authed:
            self._changed()
            return True
        if req_to_emit is not None:
            try:
                self.on_ask(req_to_emit)
            except Exception:                               # noqa: BLE001
                pass
            self._changed()
        deadline = time.time() + self.ASK_TIMEOUT
        peer_cancelled = False
        while not req["ev"].wait(0.3):
            if time.time() >= deadline:
                break
            if transport is not None and not transport.is_active():
                peer_cancelled = True
                break
        timed_out_changed = False
        with self._lock:
            if req["decision"] is None:
                if self._pending.pop(req["id"], None) is not None:
                    req["decision"] = False
                    req["ev"].set()
                    self._note("码境用户 %s 已取消连接申请" % (name or uname) if peer_cancelled else "等待码境用户 %s 授权超时" % (name or uname))
                    timed_out_changed = True
                ok = False
            else:
                ok = bool(req["decision"]) and self.on and not self._stop.is_set()
            if ok:
                self._pend_meta[sid] = {"uid": uid, "who": uname, "name": name, "avatar": avatar, "auth_mode": "temp"}
        if timed_out_changed:
            self._changed()
        return ok

    def _auth_relay_key(self, username, body, sid):
        uid = ""
        uname = username[10:][:32]
        name = uname
        avatar = ""
        kstr = ""
        s = (body or "").strip()
        if s.startswith("{"):
            try:
                meta = json.loads(s)
            except Exception:                               # noqa: BLE001
                return False
            if not isinstance(meta, dict):
                return False
            uid = str(meta.get("uid") or "").strip()
            uname = str(meta.get("username") or uname).strip()[:32]
            name = str(meta.get("name") or uname).strip()[:64]
            avatar = str(meta.get("avatar") or "").strip()[:512]
            kstr = str(meta.get("key") or "").strip()
        else:
            kstr = s
        if not kstr:
            return False
        with self._lock:
            if not self.on or self._stop.is_set():
                return False
            ent = self._approved.get(uid) if uid else None
            if ent is None and uname:
                ent = next((v for v in self._approved.values() if v.get("username", "").lower() == uname.lower()), None)
            if ent is None and self._same_account(uid):
                # 同账号设备用密钥经中转连入：只要这把公钥是同账号设备的（通用密钥三端同步），直接放行
                try:
                    from majing.core import devdisco
                    ok_key = devdisco.trusted_key(devdisco._blob_of(kstr))
                except Exception:                           # noqa: BLE001
                    ok_key = False
                if ok_key:
                    self._approve_locked(uid, uname, name, avatar, mode="permanent")
                    self._pend_meta[sid] = {"uid": uid, "who": uname, "name": name, "avatar": avatar, "auth_mode": "permanent"}
                    return True
            if ent is None:
                return False                                # 未经本机点击授权（或已关闭重开/被撤销）：拒绝密钥登录
            in_file = kstr in _authorized_blobs()
            in_saved = kstr in (ent.get("keys") or [])
            if not (in_file or in_saved):
                return False
            if in_file and not in_saved:
                ent.setdefault("keys", []).append(kstr)
                if settings.get("share_auto_start", False):
                    _save_approved(self._approved)          # 长期开启：记住该用户公钥，关闭清理 authorized_keys 后重开仍免密
            self._pend_meta[sid] = {
                "uid": ent["uid"], "who": ent["username"],
                "name": name or ent.get("name") or ent["username"],
                "avatar": avatar or ent.get("avatar") or "",
                "auth_mode": ent.get("mode") or ("permanent" if self._same_account(ent["uid"]) else "temp"),
            }
            return True

    def _auth(self, ip, username, password, sid, transport=None):
        if ip != "127.0.0.1":
            return False
        with self._lock:
            if not self.on or not self._relay_secret:
                return False
            secret = self._relay_secret
        sec, sep, body = (password or "").partition("\n")
        if not sep or not hmac.compare_digest(sec.encode(), secret.encode()):
            return False
        if username in ("relay-ask", "relay-chk"):
            return self._auth_relay_ask(body, ask=(username == "relay-ask"), sid=sid, transport=transport)
        if username.startswith("relay-key+"):
            return self._auth_relay_key(username, body, sid=sid)
        return False

    # ------------------------------------------------------------ 跳板转发（ssh -J / ProxyJump）
    def _forward_open(self, sid, t, chanid, dest):
        """别的设备把本机当跳板：只给同一个码境账号的设备开，只转发到内网/本机地址；
        「共享设备」连进来的别人（经授权的其他账号）一律拒绝，免得被拿来当跳板进你的内网。"""
        with self._lock:
            meta = self._pend_meta.get(sid) or self.sessions.get(sid) or {}
            uid = meta.get("uid") or ""
        if t is None or not self._is_self(meta):
            log.info("拒绝跳板转发：不是同账号设备（会话 %s）", sid)
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        try:
            host, port = str(dest[0]), int(dest[1])
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, ValueError, TypeError, IndexError) as e:
            log.info("跳板转发：解析 %s 失败：%s", dest, e)
            return paramiko.OPEN_FAILED_CONNECT_FAILED
        addrs = [ai for ai in infos if _fwd_allowed(ai[4][0])]
        if not addrs:
            log.info("拒绝跳板转发到 %s:%s：不是内网地址", host, port)
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        sock, err = None, None
        for fam, typ, proto, _c, sa in addrs[:4]:
            s = socket.socket(fam, typ, proto)
            s.settimeout(6)
            try:
                s.connect(sa)
                sock = s
                break
            except OSError as e:
                err = e
                s.close()
        if sock is None:
            log.info("跳板转发到 %s:%s 连不上：%s", host, port, err)
            return paramiko.OPEN_FAILED_CONNECT_FAILED
        sock.settimeout(None)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self._tag(sid, "跳板")
        log.info("跳板转发：会话 %s → %s:%s", sid, host, port)
        threading.Thread(target=_fwd_pump, args=(t, chanid, sock), daemon=True, name="share-fwd").start()
        return paramiko.OPEN_SUCCEEDED

    # ------------------------------------------------------------ 会话内容
    def _resize(self, ch, w, h):
        p = self._ptys.get(ch.chanid)
        if not p:
            return
        try:
            if sys.platform == "win32":
                p["proc"].setwinsize(h, w)
            else:
                import fcntl
                import struct
                import termios
                fcntl.ioctl(p["fd"], termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0))
        except Exception:
            pass

    def _shell(self, ch, size):
        w, h = size
        try:
            if sys.platform == "win32":
                self._shell_win(ch, w, h)
            else:
                self._shell_posix(ch, w, h)
        except Exception:
            pass
        finally:
            self._ptys.pop(ch.chanid, None)
            try:
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass

    def _shell_win(self, ch, w, h):
        from winpty import PtyProcess          # ConPTY：和本机终端一样的完整终端（方向键、vim 等都正常）
        proc = PtyProcess.spawn("cmd.exe", dimensions=(h, w), cwd=os.path.expanduser("~"))
        self._ptys[ch.chanid] = {"proc": proc}

        def pump():
            try:
                while proc.isalive():
                    d = proc.read(4096)
                    if d:
                        ch.send(d.encode("utf-8", "replace"))
            except Exception:
                pass
            try:
                ch.close()
            except Exception:
                pass
        threading.Thread(target=pump, daemon=True).start()
        try:
            while not ch.closed and proc.isalive():
                if ch.recv_ready():
                    proc.write(ch.recv(4096).decode("utf-8", "replace"))
                else:
                    time.sleep(0.02)
        finally:
            try:
                proc.terminate(force=True)
            except Exception:
                pass

    def _posix_env(self):
        env = dict(os.environ)
        env.setdefault("TERM", "xterm-256color")
        env.setdefault("LANG", "en_US.UTF-8")
        env.setdefault("LC_ALL", "en_US.UTF-8")
        if sys.platform == "darwin":
            extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
            cur = [x for x in env.get("PATH", "").split(":") if x]
            for p in extra:
                if p not in cur:
                    cur.append(p)
            env["PATH"] = ":".join(cur)
        return env

    def _shell_posix(self, ch, w, h):
        import fcntl
        import pty
        import struct
        import termios
        m, s = pty.openpty()
        fcntl.ioctl(m, termios.TIOCSWINSZ, struct.pack("HHHH", h, w, 0, 0))
        shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/sh")

        def _preexec():
            os.setsid()
            try:
                fcntl.ioctl(s, termios.TIOCSCTTY, 0)
            except OSError:
                pass

        p = subprocess.Popen(
            [shell, "-l"],
            stdin=s, stdout=s, stderr=s, close_fds=True,
            preexec_fn=_preexec, cwd=os.path.expanduser("~"), env=self._posix_env(),
        )
        os.close(s)
        self._ptys[ch.chanid] = {"fd": m}
        try:
            while p.poll() is None and not ch.closed:
                r, _, _ = select.select([m, ch], [], [], 0.1)
                if m in r:
                    d = os.read(m, 4096)
                    if not d:
                        break
                    ch.send(d)
                if ch.recv_ready():
                    os.write(m, ch.recv(4096))
        except OSError:
            pass
        finally:
            try:
                os.close(m)
            except OSError:
                pass
            try:
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=1.5)
            except Exception:
                try:
                    p.kill()
                    p.wait(timeout=1.0)
                except Exception:
                    pass

    def _session_auth_info(self, sid):
        with self._lock:
            meta = self.sessions.get(sid) or self._pend_meta.get(sid) or {}
            uid = str(meta.get("uid") or "").strip()
            ent = self._approved.get(uid) if uid else None
            is_self = self._is_self(meta)
            mode = str(meta.get("auth_mode") or (ent.get("mode") if ent else "") or ("permanent" if is_self else "temp"))
            return uid, mode, is_self

    def _exec(self, ch, cmd, sid=None):
        stripped = (cmd or "").strip()
        if stripped == "__MAJING_SHARE_MODE__":
            _uid, auth_mode, _is_self = self._session_auth_info(sid)
            try:
                ch.sendall((json.dumps({"ok": True, "auth_mode": auth_mode}, ensure_ascii=False) + "\n").encode("utf-8"))
                ch.shutdown_write()
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass
            return
        if stripped.startswith("__MAJING_SHARE_DISCONNECT__"):
            arg_str = stripped[len("__MAJING_SHARE_DISCONNECT__"):].strip()
            pub_blob = ""
            if arg_str.startswith("{"):
                try:
                    ao = json.loads(arg_str)
                    if isinstance(ao, dict):
                        pub_blob = _extract_key_blob(str(ao.get("pub") or "")) or str(ao.get("pub") or "").strip()
                except Exception:                            # noqa: BLE001
                    pass
            uid, auth_mode, is_self = self._session_auth_info(sid)
            do_revoke = bool(uid) and (not is_self) and auth_mode == "temp"
            try:
                ch.sendall((json.dumps({"ok": True, "revoked": do_revoke}, ensure_ascii=False) + "\n").encode("utf-8"))
                ch.shutdown_write()
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass
            if do_revoke:
                threading.Thread(target=self.revoke, args=(uid, [pub_blob] if pub_blob else None), daemon=True).start()
            return
        if stripped.startswith("__MAJING_RDESK_PREP__"):
            # 已授权主控请求远程桌面参数：按需启动隔离便携 RustDesk 宿主并返回一次性会话密码与网络信息（兼容 JSON 反向内网直连参数）
            _uid, auth_mode, _is_self = self._session_auth_info(sid)
            arg_str = stripped[len("__MAJING_RDESK_PREP__"):].strip()
            caller_ip, caller_lans, rev_port, rev_tok = "", [], 0, ""
            caller_name, caller_avatar = "", ""
            caller_mid, caller_chain, caller_rd_id, caller_hn = "", [], "", ""
            if arg_str.startswith("{"):
                try:
                    ao = json.loads(arg_str)
                    if isinstance(ao, dict):
                        caller_ip = str(ao.get("caller_ip") or "").strip()
                        caller_lans = ao.get("caller_lan_ips") or []
                        rev_port = int(ao.get("rev_port") or 0)
                        rev_tok = str(ao.get("rev_token") or "").strip()
                        caller_name = str(ao.get("caller_name") or "").strip()
                        caller_avatar = str(ao.get("caller_avatar") or "").strip()
                        caller_mid = str(ao.get("caller_machine_id") or "").strip()
                        caller_chain = ao.get("caller_chain") or []
                        caller_rd_id = str(ao.get("caller_rd_id") or "").strip()
                        caller_hn = str(ao.get("caller_hostname") or "").strip()
                except Exception:                            # noqa: BLE001
                    pass
            elif arg_str:
                caller_ip = arg_str.split()[0]
            try:
                from majing.core import rdesk
                res = rdesk.prepare_host(
                    caller_public_ip=caller_ip,
                    caller_lan_ips=caller_lans,
                    rev_port=rev_port,
                    rev_token=rev_tok,
                    caller_name=caller_name,
                    caller_avatar=caller_avatar,
                    caller_machine_id=caller_mid,
                    caller_chain=caller_chain,
                    caller_rd_id=caller_rd_id,
                    caller_hostname=caller_hn,
                )
                if isinstance(res, dict) and res.get("ok"):
                    res["auth_mode"] = auth_mode
            except Exception as e:                             # noqa: BLE001
                res = {"ok": False, "error": "启动远程桌面失败：%s" % e}
            try:
                ch.sendall((json.dumps(res, ensure_ascii=False) + "\n").encode("utf-8"))
                ch.shutdown_write()
                ch.send_exit_status(0 if res.get("ok") else 1)
                ch.close()
            except Exception:
                pass
            if res.get("ok"):
                self._changed()
            return
        recode = sys.platform == "win32" and not cmd.strip().lower().startswith(("scp ", "scp.exe", "rsync", "sftp-server"))   # scp/rsync 走二进制协议，不能转码
        pop_env = None
        if sys.platform == "win32":
            argv = "cmd.exe /C " + cmd          # 和 Windows 自带 OpenSSH 服务端一样：原样交给 cmd
        else:
            shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/sh")
            argv = [shell, "-c", cmd]
            pop_env = self._posix_env()
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN, cwd=os.path.expanduser("~"), env=pop_env)
        except OSError as e:
            ch.send_stderr(("无法运行：%s\n" % e).encode())
            ch.send_exit_status(127)
            ch.close()
            return

        def feed():                              # scp / 管道需要把通道里的数据写进进程的 stdin
            try:
                while True:
                    d = ch.recv(32768)
                    if not d:
                        break
                    p.stdin.write(d)
                    p.stdin.flush()
            except Exception:
                pass
            try:
                p.stdin.close()
            except Exception:
                pass

        rc_out, rc_err = _Recode(recode), _Recode(recode)

        def errs():
            try:
                for chunk in iter(lambda: p.stderr.read1(32768), b""):
                    ch.send_stderr(rc_err.conv(chunk))
            except Exception:
                pass
        threading.Thread(target=feed, daemon=True).start()
        te = threading.Thread(target=errs, daemon=True)
        te.start()
        try:
            for chunk in iter(lambda: p.stdout.read1(32768), b""):
                ch.sendall(rc_out.conv(chunk))
        except Exception:
            pass
        p.wait()
        te.join(2)
        try:                                      # 顺序和 OpenSSH 的 sshd 一致：数据 → EOF → 退出码 → 关闭
            ch.shutdown_write()
            ch.send_exit_status(p.returncode or 0)
            ch.close()
        except Exception:
            pass
