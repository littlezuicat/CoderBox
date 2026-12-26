# -*- coding: utf-8 -*-
"""让别人连这台电脑：经公网中转把一条端到端加密的 SSH 交给这里（终端、命令、文件、远程桌面准备）。协议在 sharelink.py。

- 每台设备有固定 9 位设备 ID；没有账号，认人靠对方电脑的公钥（uid = 公钥的哈希）。
- **连进来就能开终端，等于坐在这台电脑前**，所以能一直连的只有在这台电脑上一个个加的成员。
- 别人平时一律连不进来：要在界面上点「开始共享」（open_share），才有密码、才会弹窗询问；开到点结束或退出工具箱为止。每个人从连上起各算一小时（GUEST_SECS），密码用掉一次就换。
  没有长期密码，也没有“一直允许”。共享状态只在内存里，退出就清空；只有更新重启会接着共享、接着算（_resume）。
- 共享结束或撤销某个人时：断开他的全部连接、结束他跑着的命令、停掉远程桌面并换密码。
- 本机不监听任何端口：连接都是从中转那条通道里进来的。"""
import hmac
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

from majing.core import hosttransfer, linkwatch, sharelan, sharelink, sharetunnel
from majing.settings import settings

NOWIN = 0x08000000 if sys.platform == "win32" else 0


def _gen_temp_pw():
    """6 位数字，好念好输。只有一百万种，全靠 ShareServer.join_pw_done 限制试错次数，别单独拿去用。"""
    return "%06d" % secrets.randbelow(1000000)


log = logging.getLogger("majing.share")
_KEY_TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
              "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")


RESUME_SECS = 300             # 更新重启最多隔这么久还接着共享


def _approved_path():
    return os.path.join(_data_dir(), "share_approved.json")


def _clear_approved_file():
    """删掉旧版存在硬盘上的已授权名单（现在授权只在内存里）。"""
    try:
        os.remove(_approved_path())
    except OSError:
        pass


def _members_path():
    return os.path.join(_data_dir(), "share_members.json")


def _load_members():
    """长期成员 {uid: {uid, name, ts}}：在这台电脑上点过「加为成员」的人，一直能连，直到被移除。
    2.1 及以前按账号记的（uid 不是公钥哈希）认不出是哪台电脑，不再算。"""
    try:
        with open(_members_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): v for k, v in d.items() if str(k).startswith("k:") and isinstance(v, dict) and v.get("name")}
    except FileNotFoundError:
        return {}
    except Exception as e:                                   # noqa: BLE001
        log.warning("成员名单读不出来，这次当作没有成员：%s", e)
        return {}


def _save_members(d):
    p = _members_path()
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def _resume_path():
    return os.path.join(_data_dir(), "share_resume.json")


def _take_resume():
    """更新重启前存下的共享状态，读一次就删。隔太久才启动的不算：不能过了半天一打开就悄悄在共享。"""
    try:
        with open(_resume_path(), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        d = None
    try:
        os.remove(_resume_path())
    except OSError as e:                                     # 删不掉就不用：不然下次启动又会恢复一遍
        log.warning("共享状态文件删不掉，这次不恢复共享：%s", e)
        return None
    try:
        return d if 0 <= time.time() - float(d["t"]) <= RESUME_SECS else None
    except (TypeError, KeyError, ValueError):
        return None


def _drop_unattended_password():
    """旧版的长期密码（知道就能一直连进来）已经取消，把留在硬盘上的那份删掉。"""
    try:
        os.remove(os.path.join(_data_dir(), "share_unattended.json"))
        log.info("长期密码已取消，已删除旧版保存的长期密码")
    except OSError:
        pass


def _kill_tree(p):
    """结束一条命令和它带起来的子进程。"""
    if p.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=8, creationflags=NOWIN)
        else:
            os.killpg(p.pid, 9)                              # 别人的命令用 start_new_session 启动，进程组号就是它的 pid
    except Exception:                                        # noqa: BLE001
        pass
    try:
        p.kill()
    except OSError:
        pass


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
    """开始共享时记录原有的 authorized_keys 快照，结束/崩溃恢复时只删除共享期间新增的公钥，绝不动用户原有的密钥。
    只在有临时的人在的时候记（见 _approve_locked）：一直记着的话，用户自己平时加的公钥会被一起删掉。"""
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


def _win_ips():
    """直接读网卡。按主机名查（getaddrinfo）在 DNS 坏了的电脑上会卡好几秒，局域网里找它的人早就不等了。"""
    import ctypes
    f, n = ctypes.WinDLL("iphlpapi").GetIpAddrTable, ctypes.c_ulong(0)
    f(None, ctypes.byref(n), 0)
    n.value += 1024                                          # 两次调用之间可能多出一块网卡
    b = ctypes.create_string_buffer(n.value)
    if f(b, ctypes.byref(n), 0):
        return []
    raw = b.raw
    return [socket.inet_ntoa(raw[4 + 24 * i:8 + 24 * i]) for i in range(int.from_bytes(raw[:4], "little"))]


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
    if sys.platform == "darwin":
        # Mac 上按主机名查自己的地址（getaddrinfo）经常要卡几十秒，更新后旧程序因此退不掉；直接读网卡
        try:
            r = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True, timeout=3)
            ips += re.findall(r"^\s+inet (\d+\.\d+\.\d+\.\d+)", r.stdout or "", re.M)
        except Exception:
            pass
    elif sys.platform.startswith("linux"):
        # Linux 在 DNS 损坏时 getaddrinfo(hostname) 可能卡数秒；优先直接读内核网卡地址
        try:
            r = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=2)
            ips += re.findall(r"\binet (\d+\.\d+\.\d+\.\d+)/", r.stdout or "")
        except Exception:
            pass
        if not ips:
            try:
                for ai in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                    ips.append(ai[4][0])
            except Exception:
                pass
    else:
        try:
            ips += _win_ips()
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
        p = posixpath.normpath(path if path.startswith("/") else "/" + path)
        try:                                         # 保存文件前会来问真实路径：不说出链接指向哪，保存就会把链接本身换成普通文件
            r = self._real(p)
            if r and os.path.islink(r):
                t = os.path.realpath(r)
                if not self.WIN:
                    return t
                if re.match(r"^[A-Za-z]:[\\/]", t):
                    return "/" + t.replace("\\", "/")
        except OSError:
            pass
        return p

    def _lattr(self, r):
        """不跟随链接的信息。Windows 的目录联接（junction）也算链接：当成普通文件夹的话，删它会把指向的那边删空。"""
        st = os.lstat(r)
        a = paramiko.SFTPAttributes.from_stat(st)
        if getattr(st, "st_reparse_tag", 0) == 0xA0000003:                # IO_REPARSE_TAG_MOUNT_POINT
            a.st_mode = statmod.S_IFLNK | 0o777
        return a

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
                    a = self._lattr(os.path.join(r, fn))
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

    def lstat(self, path):
        try:
            r = self._real(path)
            return self.stat(path) if r is None else self._lattr(r)
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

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
        return self._do(self._unlink)(path)

    def _unlink(self, r):
        try:
            os.remove(r)
        except PermissionError:
            st = os.lstat(r)
            if not self.WIN or st.st_mode & statmod.S_IWRITE:
                raise
            os.chmod(r, statmod.S_IWRITE)            # 只读文件在 Windows 上删不掉（.git 里的对象都是只读的）
            try:
                os.remove(r)
            except OSError:
                os.chmod(r, statmod.S_IREAD)
                raise

    def rename(self, old, new):
        try:
            os.replace(self._real(old), self._real(new))
            return paramiko.SFTP_OK
        except (OSError, TypeError) as e:
            return paramiko.SFTPServer.convert_errno(getattr(e, "errno", 1) or 1)

    def posix_rename(self, old, new):
        return self.rename(old, new)                 # os.replace 本来就会覆盖，和 posix-rename 扩展的语义一样

    def chattr(self, path, attr):
        f = getattr(attr, "_flags", 0)

        def go(r):
            if not self.WIN:                         # 以前一律回“好了”却什么都没做，Mac 上保存脚本会丢掉可执行权限
                if f & attr.FLAG_UIDGID:
                    os.chown(r, attr.st_uid, attr.st_gid)
                if f & attr.FLAG_PERMISSIONS:
                    os.chmod(r, statmod.S_IMODE(attr.st_mode))
            if f & attr.FLAG_AMTIME:
                os.utime(r, (attr.st_atime, attr.st_mtime))
        return self._do(go)(path)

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

    def settle(self, ip):
        """登录成功了：不再算这个来源的名额，只算总数。单个来源的上限是防没登录的连接来占坑；自己的设备开几个终端就能超过它，
        经同一台主机借道的几台电脑来源还是同一个。"""
        self._leave(ip)

    def release(self, ip, settled=False):
        with self._lock:
            self.total = max(0, self.total - 1)
        if not settled:
            self._leave(ip)

    def _leave(self, ip):
        with self._lock:
            if ip not in ("127.0.0.1", "::1"):
                n = self.per_ip.get(ip, 0) - 1
                if n > 0:
                    self.per_ip[ip] = n
                else:
                    self.per_ip.pop(ip, None)


class SessionIface(paramiko.ServerInterface):
    """登录以后的部分：终端、命令、文件。怎么算登录成功由子类定（paramiko 默认全部拒绝）。srv 是 Runner。"""

    def __init__(self, srv, sid=None):
        self.srv, self.sid = srv, sid
        self.size = {}

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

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
        channel.get_transport().after_reply(lambda: self.srv._exec(channel, command.decode("utf-8", "replace"), self.sid))
        return True

    def check_channel_env_request(self, channel, name, value):
        return False

    def check_channel_subsystem_request(self, channel, name):
        self.srv._tag(self.sid, "SFTP" if name == "sftp" else name)
        return super().check_channel_subsystem_request(channel, name)


class _Iface(SessionIface):
    def __init__(self, srv, ip, sid, t=None, pickup_only=False):
        super().__init__(srv, sid)
        self.pickup_only = pickup_only
        self.ip, self.t = ip, t
        self.join = None
        self.pickup = False
        self._payload = b""

    def get_allowed_auths(self, username):
        return "keyboard-interactive" if self.pickup_only else "publickey,keyboard-interactive"

    def check_global_request(self, kind, msg):
        if not self.pickup or kind != hosttransfer.REQUEST or not self._payload:
            return False
        part, self._payload = self._payload[:hosttransfer.CHUNK], self._payload[hosttransfer.CHUNK:]
        return bool(self._payload), part

    def check_auth_publickey(self, username, key):
        if self.pickup_only or username == hosttransfer.USER:
            return paramiko.AUTH_FAILED
        # 验签之前就会问到这里；每条能登录成功的路都会在成功前重写 _pend_meta，拿别人的公钥来问一句不会留下别人的身份
        return paramiko.AUTH_SUCCESSFUL if self.srv.key_login(key, self.sid) else paramiko.AUTH_FAILED

    def check_auth_interactive(self, username, submethods):
        self.join = None
        if self.pickup_only and username == hosttransfer.USER and self.srv.on:
            target = hosttransfer.Pickup(self.srv.transfers)
        elif not self.pickup_only and username == sharelink.USER:
            target = self.srv
        else:
            return paramiko.AUTH_FAILED
        self.join = sharelink.ServerJoin(target, self.t, self.srv._hostkey)
        return self.join.begin()

    def check_auth_interactive_response(self, responses):
        if not self.join:
            return paramiko.AUTH_FAILED
        result = self.join.answer(responses)
        if result == paramiko.AUTH_SUCCESSFUL and isinstance(self.join.srv, hosttransfer.Pickup):
            self.pickup = True
            self._payload = self.join.srv.data
            self.join = None
        return result

    def check_channel_request(self, kind, chanid):
        if self.pickup:
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
        return super().check_channel_request(kind, chanid)


class _Transport(paramiko.Transport):
    """先把“命令已接受”发出去，再开始干活。命令太快的话，结果和关通道会抢在前面到，对方就报 Channel closed（2026-12-24 抓到）。"""

    def after_reply(self, fn):
        """只在处理请求的回调里用：等这个请求的答复发出去后，另起线程跑 fn。"""
        todo = [fn]

        def go():
            try:
                f = todo.pop()
            except IndexError:
                return
            threading.Thread(target=f, daemon=True).start()
        self._tb_next = go
        t = threading.Timer(0.5, go)                         # 对方没要答复的话，不会有“发出去”这一步
        t.daemon = True
        t.start()

    def _send_user_message(self, data):
        super()._send_user_message(data)
        if threading.current_thread() is self:
            go = self.__dict__.pop("_tb_next", None)
            if go:
                go()


class Runner:
    """真正干活的：开终端、跑命令。共享给别人的（ShareServer）和本机自己用的（localhost.py）共用。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._procs = {}            # uid -> 正在跑的命令，授权结束时一起结束
        self._ptys = {}             # id(通道) -> 终端

    def _tag(self, sid, kind):
        pass

    def _win_env(self):
        return None                 # None = 原样继承

    def _resize(self, ch, w, h):
        p = self._ptys.get(id(ch))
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
            self._ptys.pop(id(ch), None)
            try:
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass

    def _shell_win(self, ch, w, h):
        from winpty import PtyProcess          # ConPTY：和本机终端一样的完整终端（方向键、vim 等都正常）
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")("replace")          # 一个汉字可能分在两个包里到
        proc = PtyProcess.spawn("cmd.exe", dimensions=(h, w), cwd=os.path.expanduser("~"), env=self._win_env())
        self._ptys[id(ch)] = {"proc": proc}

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
        ch.settimeout(0.5)
        try:
            while not ch.closed and proc.isalive():
                try:
                    d = ch.recv(4096)
                except socket.timeout:
                    continue
                if not d:
                    break
                txt = dec.decode(d)
                if txt:
                    proc.write(txt)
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
        self._ptys[id(ch)] = {"fd": m}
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

    def _exec(self, ch, cmd, sid=None):
        self._run_cmd(ch, cmd, "")

    def _run_cmd(self, ch, cmd, uid):
        recode = sys.platform == "win32" and not cmd.strip().lower().startswith(("scp ", "scp.exe", "rsync", "sftp-server"))   # scp/rsync 走二进制协议，不能转码
        pop_env = self._win_env()
        if sys.platform == "win32":
            argv = "cmd.exe /C " + cmd          # 和 Windows 自带 OpenSSH 服务端一样：原样交给 cmd
        else:
            shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/sh")
            argv = [shell, "-c", cmd]
            pop_env = self._posix_env()
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN, cwd=os.path.expanduser("~"), env=pop_env,
                                 start_new_session=sys.platform != "win32")
        except OSError as e:
            ch.send_stderr(("无法运行：%s\n" % e).encode())
            ch.send_exit_status(127)
            ch.close()
            return
        with self._lock:
            self._procs.setdefault(uid, set()).add(p)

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
        except Exception:                         # 对方不等了：不接着读的话，管道一满命令就永远停在那里
            try:
                p.stdout.close()
            except Exception:
                pass
        p.wait()
        with self._lock:
            self._procs.get(uid, set()).discard(p)
        te.join(2)
        try:                                      # 顺序和 OpenSSH 的 sshd 一致：数据 → EOF → 退出码 → 关闭
            ch.shutdown_write()
            ch.send_exit_status(p.returncode or 0)
            ch.close()
        except Exception:
            pass


class ShareServer(Runner):
    MAX_CONNECTIONS = 64                         # 同时服务的连接总数
    MAX_PER_IP = 8                               # 同一个来源最多同时几个（VS Code Remote-SSH、Termius 这类客户端一个人会开好几条）；回环地址（中转）只算总数
    MAX_ASKS = 3                                 # 最多同时有几个人的弹窗在等
    ASK_TIMEOUT = 60                             # 弹窗等待对方点击「允许」的超时秒数
    PW_TRIES = 5                                 # 一次共享里，同一台电脑最多输错几次密码
    PW_TRIES_ALL = 20                            # 所有人加起来最多错几次，到了就停用密码（换着公钥猜也没用），只能点「允许」
    GUEST_SECS = 3600                            # 每个人连上后能用多久，到点只断他自己。由这边断，不靠对方自觉

    def __init__(self, on_change=None, on_ask=None):
        super().__init__()
        self.on_change = on_change or (lambda info: None)
        self.on_ask = on_ask or (lambda req: None)
        self.on = False
        self.started = 0
        self.sessions = {}          # sid -> {since, transport, kinds, uid, name, auth_mode}
        self.log = []               # 最近的连接记录
        self._stop = threading.Event()
        self._hostkey = None
        self._sid = 0
        self._pend_kinds = {}
        self._pend_meta = {}
        self._approved = {}         # uid -> {uid, name, ts, mode, desk, until}，见 _approve_locked
        self._pending = {}          # req_id -> {id, uid, name, code, since, expires, ev, decision}
        self._desk = {}             # uid -> {name, ts}：打开了远程桌面的人，见 _desk_now
        self._desk_watch = {}       # 通道 -> (uid, 收到回话的事件)：开着桌面的主控在这上面等“要换密码了”，见 _swap_desk
        self._desk_gen = int(time.time() * 1000)      # 桌面密码的编号，换一次加一；重启后也不会和以前的重
        self._swap_lock = threading.Lock()
        self._desk_seen = ()
        self._temp_pw = ""          # 只在共享期间有
        self._pw_used = set()       # 这次共享里已经用掉的密码：再输只说不行，不算试错（几个人看到同一个密码很常见）
        self._pw_bad = {}           # uid -> 这次共享里输错了几次
        self._pw_bad_all = 0
        self.share_on = False       # 有没有点「开始共享」；没开时别人连不进来
        self.device_code = ""
        self.transfers = hosttransfer.Transfers()
        self._limiter = _Limiter(self.MAX_CONNECTIONS, self.MAX_PER_IP)
        self.tunnel = sharetunnel.ShareTunnel(lambda: self._changed())      # 公网入口（反向隧道到 code.zuicat.cn，用固定设备 ID 上线）
        self.lan = sharelan.LanShareServer()                                # 局域网直连监听（同路由器下摆脱外网与 DNS 直接连）
        cleanup_temp_keys()                                                 # 若上次异常退出残留共享期间配置的公钥，启动时立刻清掉
        _clear_approved_file()
        _drop_unattended_password()

    # ------------------------------------------------------------ 状态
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
            "id": r["id"], "uid": r["uid"], "name": r["name"],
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
        desk = self._desk_now()
        with self._lock:
            return {
                "on": self.on, "device_id": did,
                "temp_pw": self._temp_pw,
                "pw_locked": self._sharing() and self._pw_bad_all >= self.PW_TRIES_ALL,
                "sharing": self._sharing(),
                "rdesk": rd_info,
                "public": self.tunnel.public if self.on else None,
                "lan_port": self.lan.port if self.on else 0,
                "tunnel_error": self.tunnel.error if self.on else "",
                "tunnel_running": self.tunnel.running if self.on else False,
                "started": self.started,
                "sessions": [{
                    "sid": k, "since": v["since"], "kinds": list(v.get("kinds", {})),
                    "uid": v.get("uid", ""), "name": v.get("name", ""), "member": v.get("auth_mode") == "member",
                } for k, v in self.sessions.items()],
                "approved": [{"uid": v["uid"], "name": v["name"], "ts": v["ts"], "member": v.get("mode") == "member"} for v in self._approved.values()],
                "pending": [self._public_req(r) for r in self._pending.values()],
                "desk_uids": list(desk),
                "log": list(self.log[-8:]),
            }

    # ------------------------------------------------------------ 共享给别人（用户主动开关）
    def _sharing(self):
        return self.share_on

    def open_share(self):
        """「开始共享」：生成密码，别人可以凭密码或经弹窗允许连进来，直到点「结束共享」或退出工具箱（更新重启会接着共享）。已经在共享就什么都不变。"""
        with self._lock:
            if not self.on:
                return {"ok": False, "error": "连接服务还没启动好，请稍后再试。"}
            if not self._sharing():
                self._pw_bad, self._pw_bad_all, self._pw_used = {}, 0, set()
                self._new_pw()
                self.share_on = True
                self._note("开始共享")
        self._changed()
        return {"ok": True, **self.info()}

    def close_share(self, why="已停止共享"):
        """结束共享：密码作废，临时连进来的人全部断开；成员不受影响。"""
        with self._lock:
            self.share_on = False
            self._temp_pw = ""
            for r in self._pending.values():
                r["decision"] = False
                r["ev"].set()
            self._pending.clear()
            gone = {u for u, v in self._approved.items() if v.get("mode") == "temp"}
            gone |= {v.get("uid") or "" for v in self.sessions.values() if v.get("auth_mode") == "temp"}
        for u in gone:
            self.revoke(u, why=why, temp_only=True)
        with self._lock:
            self._note(why)
        self._changed()
        return {"ok": True, **self.info()}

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

    def _approve_locked(self, uid, name):
        """放行一个人，从现在起一小时。长期成员见 add_member。"""
        prev = self._approved.get(uid) or {}
        if not self._temps():
            cleanup_temp_keys()
            _snapshot_auth_keys()
        self._approved[uid] = {
            "uid": uid, "name": name, "ts": time.time(), "mode": "temp", "until": time.time() + self.GUEST_SECS,
            "desk": bool(prev.get("desk")),                    # 拿到过远程桌面密码：结束时必须停掉远程桌面换密码
        }

    def _temps(self):
        return [v for v in self._approved.values() if v.get("mode") == "temp"]

    def _new_pw(self):
        """换一个没用过的密码；试错太多、已经停用的不再发新的。"""
        if self._pw_bad_all >= self.PW_TRIES_ALL:
            self._temp_pw = ""
            return
        if self._temp_pw:
            self._pw_used.add(self._temp_pw)
        while not self._temp_pw or self._temp_pw in self._pw_used:
            self._temp_pw = _gen_temp_pw()

    def _grant(self, uid):
        """这个人现在有效的授权；没有、一小时到了、共享已结束就返回 None。"""
        ent = self._approved.get(uid) if uid else None
        if ent is None:
            return None
        if ent["mode"] == "member":
            return ent
        return ent if self._sharing() and time.time() < ent["until"] else None

    def _sweep(self):
        """每秒一次：谁的一小时到了就断开谁；没有授权却还连着的别人（认证完正好赶上撤销）断开。"""
        now = time.time()
        with self._lock:
            over = [v["uid"] for v in self._temps() if now >= v["until"]]
        for u in over:
            self.revoke(u, why="满一小时，已断开", temp_only=True, expired=True)
        with self._lock:
            stray = [v["transport"] for v in self.sessions.values() if v.get("auth_mode") in ("temp", "member") and not self._grant(v.get("uid") or "")]
        for t in stray:
            try:
                t.close()
            except Exception:                                  # noqa: BLE001
                pass
        desk = tuple(self._desk_now())
        if desk != self._desk_seen:
            self._desk_seen = desk
            self._changed()

    # ------------------------------------------------------------ 长期成员（实验室多人共用一台电脑）
    def _store_members(self):
        """把内存里的成员写回文件（调用方已持锁）。写不进去就抛 OSError。"""
        _save_members({u: {k: v.get(k) for k in ("uid", "name", "ts")} for u, v in self._approved.items() if v.get("mode") == "member"})

    def add_member(self, uid):
        """把这次共享里已经允许的人留成长期成员：以后不用密码、不用有人点允许，直到被移除。只能从已经连上过的人里选，认的是他那台电脑的公钥。"""
        uid = str(uid or "").strip()
        with self._lock:
            ent = self._grant(uid)
            if ent is None:
                return {"ok": False, "error": "对方的连接已经结束，请对方重新连一次再加。"}
            if ent["mode"] != "member":
                ent.update(mode="member", ts=time.time())
                try:
                    self._store_members()
                except OSError as e:
                    ent["mode"] = "temp"
                    return {"ok": False, "error": "成员名单保存失败：%s" % e}
                for v in self.sessions.values():
                    if v.get("uid") == uid:
                        v["auth_mode"] = "member"              # 已经连着的那几条也跟着变，到点不断
                self._note("%s 已加为成员" % (ent.get("name") or uid))
            if not self._temps():
                cleanup_temp_keys()
        self._changed()
        return {"ok": True, **self.info()}

    # ------------------------------------------------------------ 谁在用桌面
    def _desk_now(self):
        """正在用远程桌面的人 {uid: name}。对方关桌面时会来说一声；没来得及说的，看他还有没有连着、桌面还有没有人用。"""
        with self._lock:
            if not self._desk:
                return {}
        try:
            from majing.core import rdesk
            alive, cm = rdesk._host_alive(), bool(rdesk._CM_PIDS) or sys.platform != "win32"
        except Exception:                                      # noqa: BLE001
            alive, cm = False, False
        now = time.time()
        with self._lock:
            live = {v.get("uid") for v in self.sessions.values()}
            for u, d in list(self._desk.items()):
                if now - d["ts"] > 25 and (not alive or not cm or u not in live):      # 刚点开的给它一点时间连上
                    self._desk.pop(u, None)
            return {u: d["name"] for u, d in self._desk.items()}

    def _swap_desk(self, uid):
        """收回 uid 手里的桌面密码：只能重启桌面。先跟别的在用桌面的人说一声，换好了再叫他们回来（他们凭自己的授权拿新密码）。"""
        from majing.core import rdesk
        with self._swap_lock:
            with self._lock:
                self._desk_gen += 1
                chans = [(c, ev) for c, (u, ev) in self._desk_watch.items() if u != uid]
                had = [v for v in self._approved.values() if v.get("desk")]
                for v in had:
                    v["desk"] = False                          # 他们手里的密码马上也作废了，轮到他们到点时不用再停一次
            told = []
            for c, ev in chans:
                ev.clear()
                try:
                    c.sendall(b"swap\n")
                    told.append((c, ev))
                except Exception:                              # noqa: BLE001
                    pass
            end = time.time() + 1.2                            # 等他们先收好窗口，免得当成“对方断开了”；不回话的不等
            for _c, ev in told:
                ev.wait(max(0.0, end - time.time()))
            try:
                rdesk.stop_host()
            except Exception:                                  # noqa: BLE001
                log.exception("换桌面密码时停止远程桌面失败")
                with self._lock:
                    for v in had:
                        v["desk"] = True
            for c, _ev in told:
                try:
                    c.sendall(b"ready\n")
                except Exception:                              # noqa: BLE001
                    pass

    def _watch_desk(self, ch, uid, gen):
        """主控开着桌面期间一直占着这条通道。编号对不上：断网那会儿换过密码，补一次通知。"""
        ev = threading.Event()
        with self._lock:
            self._desk_watch[ch] = (uid, ev)
            late = gen != self._desk_gen
        try:
            if late:
                ch.sendall(b"swap\n")
                with self._swap_lock:                          # 正在换的话等它换完
                    pass
                ch.sendall(b"ready\n")
            while ch.recv(64):
                ev.set()
        except Exception:                                      # noqa: BLE001
            pass
        finally:
            ev.set()
            with self._lock:
                self._desk_watch.pop(ch, None)
            try:
                ch.close()
            except Exception:                                  # noqa: BLE001
                pass

    # ------------------------------------------------------------ 开关与授权管理
    def start(self):
        with self._lock:
            if self.on:
                return {"ok": False, "error": "已经开启了。"}
            cleanup_temp_keys()
            try:
                self._hostkey = self._hostkey or _host_key()
            except Exception as e:
                return {"ok": False, "error": "生成主机密钥失败：%s" % e}
            self.device_code = sharetunnel.device_id(self._hostkey)
            self._temp_pw, self.share_on = "", False
            self._approved.clear()
            for u, v in _load_members().items():
                self._approved[u] = {"uid": u, "name": v["name"], "ts": v.get("ts") or 0, "mode": "member", "desk": False}
            self._pending.clear()
            self._desk.clear()
            self.started = time.time()
            self.log.clear()
            self._resume(_take_resume())
            self._stop.clear()
            self.on = True
            self._note("已开启，设备 ID %s" % self.device_code)
            threading.Thread(target=self._timer, daemon=True).start()
            self.lan.start(self.device_code, self.serve_socket)
            self.tunnel.start(self._hostkey, self.serve_channel)
        self._changed()
        return {"ok": True, **self.info()}

    def _resume(self, d):
        """更新重启后接着共享：每个人没用完的时间照旧，到点照样作废。密码换新的；试错停用的还是停用。"""
        if not d:
            return
        try:
            now, bad = time.time(), {str(k): int(v) for k, v in d["bad"].items()}
            bad_all = int(d["bad_all"])
            temps = [{"uid": str(v["uid"]), "name": str(v["name"]), "ts": float(v["ts"]), "mode": "temp", "until": min(float(v["until"]), now + self.GUEST_SECS), "desk": False} for v in d["temps"]]
        except (TypeError, KeyError, ValueError, AttributeError) as e:
            log.warning("更新前的共享状态读不懂，不恢复：%r", e)
            return
        temps = [v for v in temps if v["uid"].startswith("k:") and v["until"] > now and v["uid"] not in self._approved]
        if temps:
            _snapshot_auth_keys()
        self._approved.update((v["uid"], v) for v in temps)
        self._pw_bad, self._pw_bad_all, self._pw_used = bad, bad_all, set()
        self._new_pw()
        self.share_on = True
        log.info("更新重启，接着共享：%d 个人的时间没用完", len(temps))

    def _save_resume(self):
        try:
            d = {"t": time.time(), "bad": self._pw_bad, "bad_all": self._pw_bad_all, "temps": [{k: v[k] for k in ("uid", "name", "ts", "until")} for v in self._temps()]}
            with open(_resume_path() + ".tmp", "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(_resume_path() + ".tmp", _resume_path())
        except OSError as e:
            log.warning("共享状态没存下来，重启后要重新开始共享：%s", e)

    def stop(self, why="已关闭", keep=False):
        """keep：更新重启，正在共享的话存一下，新程序起来接着算（见 _resume）。平常退出不存。"""
        with self._lock:
            if not self.on:
                cleanup_temp_keys()
                self._approved.clear()
                return
            if keep and self._sharing():
                self._save_resume()
            self._stop.set()
            self._temp_pw, self.share_on = "", False
            for r in list(self._pending.values()):
                r["decision"] = False
                r["ev"].set()
            self._pending.clear()
            self.on = False
            self.transfers.expire(clear=True)
            self.lan.stop()
            self.tunnel.stop()
            for v in list(self.sessions.values()):
                try:
                    v["transport"].close()
                except Exception:
                    pass
            self.sessions.clear()
            try:
                from majing.core import rdesk
                rdesk.stop_host()                              # 关闭共享时同时停止便携远程桌面并清空密码
            except Exception:                                  # noqa: BLE001
                pass
            removed = cleanup_temp_keys()                      # 关闭共享后总是清理写入 authorized_keys 的临时公钥
            self._approved.clear()
            procs, self._procs = [p for ps in self._procs.values() for p in ps], {}
            self._note(why + (("（已删除 %d 把临时密钥）" % removed) if removed else ""))
        for p in procs:
            _kill_tree(p)
        self._changed()

    def respond(self, req_id, allow):
        """响应连接授权弹窗：允许（从现在起一小时）或拒绝某条待处理的连接请求。"""
        with self._lock:
            req = self._pending.pop(str(req_id or ""), None)
            if not req:
                return {"ok": False, "error": "该授权请求已过期或已处理。"}
            req["decision"] = bool(allow)
            label = req["name"]
            if allow:
                self._approve_locked(req["uid"], req["name"])
                self._note("已允许 %s 连接" % label)
            else:
                self._note("已拒绝 %s 的连接请求" % label)
            req["ev"].set()
        self._changed()
        return {"ok": True, **self.info()}

    def revoke(self, uid, why="已取消授权", temp_only=False, expired=False):
        """结束某个用户的授权：断开其所有连接、结束他跑着的命令；他用过远程桌面就停掉并换密码。成员同时从名单里去掉。
        temp_only：到点、结束共享、对方自己断开时用，只收临时的授权——刚好在这一刻被加成成员的不能跟着没了。
        expired：因为到点来收的。刚好在这一刻又续上的不收；密码也不换，现在那个可能正要给别人。"""
        uid = str(uid or "").strip()
        with self._lock:
            now_ent = self._approved.get(uid) or {}
            if (temp_only and now_ent.get("mode") == "member") or (expired and time.time() < (now_ent.get("until") or 0)):
                return {"ok": True, **self.info()}
            ent = self._approved.pop(uid, None)
            if ent and ent.get("mode") == "member":
                try:
                    self._store_members()
                except OSError as e:
                    self._approved[uid] = ent                  # 名单没改成的话，重启后他又能连：不能说成已移除
                    return {"ok": False, "error": "没能移除，成员名单保存失败：%s" % e}
            self._desk.pop(uid, None)
            closed_any = False
            for v in list(self.sessions.values()):
                if uid and v.get("uid") == uid:
                    closed_any = True
                    try:
                        v["transport"].close()
                    except Exception:
                        pass
            procs = self._procs.pop(uid, None) or []
            # 远程桌面的密码所有人共用：他拿到过就必须停掉换新的，否则他还能直接连回来；别人会自动重连
            stop_desk = bool(ent and ent.get("desk")) or (ent is None and closed_any)
            if ent or closed_any:
                if self._sharing() and not expired:
                    self._new_pw()                             # 特意请出去的：现在的密码他可能也看到了
                self._note("%s：%s" % ((ent or {}).get("name") or "临时会话", why))
            if ent and ent.get("mode") == "temp" and not self._temps():
                cleanup_temp_keys()
        for p in list(procs):
            _kill_tree(p)
        if stop_desk:
            self._swap_desk(uid)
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
            try:
                self.transfers.expire()
                self._sweep()
            except Exception:                                  # noqa: BLE001
                log.exception("检查授权是否到期时出错")

    # ------------------------------------------------------------ 连接
    def serve_channel(self, chan, pickup_only=False):
        """中转递来一条通道：里面是对方电脑直接跟本机协商的 SSH。超过连接数上限就直接关掉。"""
        if not self.on or not self._limiter.acquire("127.0.0.1"):
            chan.close()
            return
        threading.Thread(target=self._serve_limited, args=(chan, "127.0.0.1", pickup_only), daemon=True).start()

    def serve_socket(self, sock, ip):
        """局域网直连进来的 TCP 套接字：走同一套端到端加密 SSH 与授权流程，超过连接数上限直接关掉。"""
        if not self.on or not self._limiter.acquire(ip):
            try:
                sock.close()
            except OSError:
                pass
            return
        threading.Thread(target=self._serve_limited, args=(sock, ip), daemon=True).start()

    def _serve_limited(self, cl, ip, pickup_only=False):
        settled = []

        def settle():
            self._limiter.settle(ip)
            settled.append(1)
        try:
            self._serve(cl, ip, settle, pickup_only)
        finally:
            self._limiter.release(ip, bool(settled))

    def _serve(self, cl, ip, settle, pickup_only=False):
        with self._lock:
            self._sid += 1
            sid = self._sid
        t = _Transport(cl)
        try:
            t.add_server_key(self._hostkey)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTP)
            t.tb_sid = sid
            iface = _Iface(self, ip, sid, t, pickup_only)
            t.start_server(server=iface)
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
        if iface.pickup:
            with self._lock:
                self._pend_meta.pop(sid, None)
            deadline = time.monotonic() + 30
            while t.is_active() and time.monotonic() < deadline and not self._stop.wait(0.1):
                pass
            t.close()
            return
        settle()
        with self._lock:
            meta = self._pend_meta.pop(sid, {})
            self.sessions[sid] = {
                "since": time.time(), "transport": t, "kinds": self._pend_kinds.pop(sid, {}),
                "uid": meta.get("uid", ""), "name": meta.get("name", ""), "auth_mode": meta.get("auth_mode") or "temp",
            }
            label = meta.get("name") or "未命名"
            self._note("%s 已连接" % label)
        self._changed()
        linkwatch.watch(t, "连进来的 %s" % label, linkwatch.GRACE_TERM)
        while t.is_active() and not self._stop.is_set():
            time.sleep(0.5)
        t.close()
        with self._lock:
            ent = self.sessions.pop(sid, None)
            if ent:
                self._note("%s 已断开" % (ent.get("name") or "未命名"))
        self._changed()

    # ------------------------------------------------------------ 认人（sharelink.ServerJoin 和公钥登录会来问）
    def key_login(self, key, sid):
        """已经放行过的电脑再连：认公钥就行。sharelink 的加入流程以外，这是唯一能登录的路（VS Code、原生 ssh 也走这里）。"""
        with self._lock:
            ent = self._grant(sharelink.uid_of(key)) if self.on and not self._stop.is_set() else None
            if ent is None:
                return False
            self._pend_meta[sid] = {"uid": ent["uid"], "name": ent["name"], "auth_mode": ent["mode"]}
            return True

    def join_known(self, who):
        with self._lock:
            return self.on and self._grant(who["uid"]) is not None

    def join_enter(self, who, t):
        """加入流程走完、马上要放进来了：以这一刻的授权为准（等的时候可能刚好到点或结束了共享）。"""
        with self._lock:
            ent = self._grant(who["uid"]) if self.on and not self._stop.is_set() else None
            if ent is None:
                return False
            self._pend_meta[t.tb_sid] = {"uid": ent["uid"], "name": ent["name"], "auth_mode": ent["mode"]}
        self._changed()
        return True

    def join_pw(self, who):
        """拿来核对的密码；没在共享、试错太多就是空的（对方看到的都是“密码不对”）。"""
        with self._lock:
            ok = self.on and self._sharing() and self._pw_bad.get(who["uid"], 0) < self.PW_TRIES and self._pw_bad_all < self.PW_TRIES_ALL
            return self._temp_pw if ok else ""

    def join_pw_done(self, who, pw, ok):
        """密码核对的结果。对了就放行一小时并马上换新密码，一个密码只能进来一次；错了记次数。
        公钥可以随便造，按人算的次数挡不住换着钥猜，真正的防线是合计 PW_TRIES_ALL 次。"""
        uid, name = who["uid"], who["name"]
        with self._lock:
            if not pw or not self.on or not self._sharing():
                return False
            if ok:
                if pw != self._temp_pw:                        # 核对的这一会儿，别人先用掉了
                    self._note("拒绝 %s：密码已经用过了" % name)
                    return False
                self._pw_bad.pop(uid, None)
                self._new_pw()
                if (self._grant(uid) or {}).get("mode") != "member":
                    self._approve_locked(uid, name)
                self._note("%s 用密码连入" % name)
                self._drop_asks(uid)
                return True
            self._pw_bad[uid] = self._pw_bad.get(uid, 0) + 1
            self._pw_bad_all += 1
            self._note("拒绝 %s：密码不正确" % name)
            if self._pw_bad_all >= self.PW_TRIES_ALL:
                self._temp_pw = ""
                log.warning("共享密码被试错 %d 次，这次共享停用密码", self._pw_bad_all)
                threading.Thread(target=self._changed, daemon=True).start()      # 界面马上显示已停用；这里还拿着锁，放到外面通知
            return False

    def _drop_asks(self, uid):
        """收掉这个人还在等的弹窗（调用方已持锁）。"""
        for rid in [k for k, r in self._pending.items() if r["uid"] == uid]:
            r = self._pending.pop(rid)
            r["decision"] = False
            r["ev"].set()

    def join_ask(self, who, t):
        """弹窗问要不要放行，等到有人点、超时或对方走了。"""
        uid, name = who["uid"], who["name"]
        with self._lock:
            if not self.on or not self._sharing():
                self._note("已拦下 %s：没有在共享" % name)
                return False
            self._drop_asks(uid)                               # 重新连的，旧弹窗作废
            if len(self._pending) >= self.MAX_ASKS:            # 公钥可以随便造，不能让人刷屏
                return False
            now = time.time()
            req = {"id": secrets.token_hex(8), "uid": uid, "name": name, "since": now, "expires": now + self.ASK_TIMEOUT,
                   "ev": threading.Event(), "decision": None}
            self._pending[req["id"]] = req
            pub = self._public_req(req)
        try:
            self.on_ask(pub)
        except Exception:                                      # noqa: BLE001
            pass
        self._changed()
        gone = False
        while not req["ev"].wait(0.3) and time.time() < req["expires"]:
            # 这里占着这条连接的收发线程，对方关了连接它自己发现不了，要看外面那条通道/套接字
            if not t.is_active() or sharelan.sock_eof(t.sock):
                gone = True
                break
        with self._lock:
            if req["decision"] is None:
                self._pending.pop(req["id"], None)
                req["decision"] = False
                self._note("%s 已取消连接申请" % name if gone else "等待允许 %s 超时" % name)
            ok = bool(req["decision"])
        self._changed()
        return ok

    # ------------------------------------------------------------ 会话内容
    def _session_auth_info(self, sid):
        with self._lock:
            meta = self.sessions.get(sid) or self._pend_meta.get(sid) or {}
            uid = str(meta.get("uid") or "").strip()
            ent = self._approved.get(uid) if uid else None
            return uid, str(meta.get("auth_mode") or (ent or {}).get("mode") or "temp")

    def _exec(self, ch, cmd, sid=None):
        stripped = (cmd or "").strip()
        if stripped == "__MAJING_SHARE_MODE__":
            _uid, auth_mode = self._session_auth_info(sid)
            try:
                d = {"ok": True, "auth_mode": auth_mode}
                if auth_mode == "temp":
                    d["left"] = max(0, int(((self._approved.get(_uid) or {}).get("until") or 0) - time.time()))      # 给剩余秒数，不给时刻：两台电脑的钟不一定一样
                ch.sendall((json.dumps(d, ensure_ascii=False) + "\n").encode("utf-8"))
                ch.shutdown_write()
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass
            return
        if stripped == "__MAJING_DESK_BYE__":                  # 对方关掉了远程桌面窗口
            uid, _m = self._session_auth_info(sid)
            with self._lock:
                gone = self._desk.pop(uid, None)
            try:
                ch.send_exit_status(0)
                ch.close()
            except Exception:                                  # noqa: BLE001
                pass
            if gone:
                self._changed()
            return
        if stripped.startswith("__MAJING_DESK_WATCH__"):
            gen = stripped[len("__MAJING_DESK_WATCH__"):].strip()
            return self._watch_desk(ch, self._session_auth_info(sid)[0], int(gen) if gen.isdigit() else 0)
        if stripped.startswith("__MAJING_SHARE_DISCONNECT__"):
            uid, auth_mode = self._session_auth_info(sid)
            do_revoke = bool(uid) and auth_mode == "temp"
            try:
                ch.sendall((json.dumps({"ok": True, "revoked": do_revoke}, ensure_ascii=False) + "\n").encode("utf-8"))
                ch.shutdown_write()
                ch.send_exit_status(0)
                ch.close()
            except Exception:
                pass
            if do_revoke:
                threading.Thread(target=self.revoke, args=(uid,), kwargs={"temp_only": True}, daemon=True).start()
            return
        if stripped.startswith("__MAJING_RDESK_PREP__"):
            # 已授权主控请求远程桌面参数：按需启动隔离便携 RustDesk 宿主并返回一次性会话密码与网络信息（兼容 JSON 反向内网直连参数）
            uid, auth_mode = self._session_auth_info(sid)
            with self._lock:
                if uid in self._approved:
                    self._approved[uid]["desk"] = True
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
                gen = self._desk_gen                           # 在拿密码之前记：拿的时候正好在换，他来等通知时编号对不上，会补通知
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
                    with self._lock:
                        ent = self._approved.get(uid)
                        if ent:
                            ent["desk"] = True                 # 再记一遍：准备的时候可能正好被 _swap_desk 清掉
                    if not ent:                # 准备的几秒里授权正好结束了
                        self._swap_desk(uid)
                        res = {"ok": False, "error": "对方的共享已经结束，请让对方重新开始共享。"}
                    else:
                        res["desk_swap"] = gen
                        res["desk_users"] = [n for u, n in self._desk_now().items() if u != uid]
                        with self._lock:
                            meta = self.sessions.get(sid) or {}
                            who = (self._approved.get(uid) or {}).get("name")
                            if uid:
                                self._desk[uid] = {"name": who or meta.get("name") or "未命名", "ts": time.time()}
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
        self._run_cmd(ch, cmd, self._session_auth_info(sid)[0])
