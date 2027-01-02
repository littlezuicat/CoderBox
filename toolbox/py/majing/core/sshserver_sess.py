# -*- coding: utf-8 -*-
"""一条连进来的 SSH 会话：文件、限速、终端和命令。"""
import logging
import os
import posixpath
import re
import select
import socket
import stat as statmod
import subprocess
import sys
import threading
import paramiko

from majing.core import hosttransfer, lanbind, sharelink, sharetunnel, winopen

log = logging.getLogger("majing.share")


NOWIN = 0x08000000 if sys.platform == "win32" else 0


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
        r = _win_path(path)
        if r is None and posixpath.normpath("/" + (path or "").lstrip("/")) != "/":
            raise FileNotFoundError(2, "没有这个路径")             # 只有 / 是列盘符的那一层。都答“有”的话，对方找不重名的名字会一直找下去
        return r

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
        return self._mv(old, new, False)

    def _mv(self, old, new, over):
        try:
            a, b = self._real(old), self._real(new)
            if not over and os.path.lexists(b) and os.path.normcase(a) != os.path.normcase(b):
                return paramiko.SFTP_FAILURE         # 和 OpenSSH 一样：普通改名不盖掉已有的
            os.replace(a, b)
            return paramiko.SFTP_OK
        except (OSError, TypeError) as e:
            return paramiko.SFTPServer.convert_errno(getattr(e, "errno", 1) or 1)

    def posix_rename(self, old, new):
        return self._mv(old, new, True)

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
    def __init__(self, srv, ip, sid, t=None, pickup_only=False, is_lan=False):
        super().__init__(srv, sid)
        self.pickup_only = pickup_only
        self.is_lan = is_lan
        self.ip, self.t = ip, t
        self.join = None
        self.pickup = False
        self.lan_push = False
        self._push_sender = ""
        self._push_buf = bytearray()
        self._payload = b""

    def get_allowed_auths(self, username):
        return "keyboard-interactive" if self.pickup_only else "publickey,keyboard-interactive"

    def check_global_request(self, kind, msg):
        if kind == sharelink.REQ_NAME:
            if self.lan_push or self.pickup:                 # 这两种连接没核对过是不是放行过的人
                return False
            try:
                return self.srv.renamed(self.sid, msg.get_string().decode("utf-8", "replace"))
            except Exception as e:                           # noqa: BLE001
                log.warning("更新对方名字失败：%s", e)
                return False
        if self.lan_push and kind == lanbind.REQ_CHECK:
            import json
            return (json.dumps(lanbind.check_names(msg.get_string()), ensure_ascii=False).encode("utf-8"),)
        if self.lan_push and kind == lanbind.REQ_PUSH:
            try:
                more = msg.get_boolean()
                sender_name = msg.get_string().decode("utf-8", "replace")
                chunk = msg.get_string()
            except Exception:                                # noqa: BLE001
                return False
            if not (0 < len(chunk) <= hosttransfer.CHUNK) or len(self._push_buf) + len(chunk) > hosttransfer.MAX_BYTES:
                self._push_buf.clear()
                return False
            self._push_buf.extend(chunk)
            if more:
                return True
            raw = bytes(self._push_buf)
            self._push_buf.clear()
            import json
            res = lanbind.receive_push(self._push_sender, sender_name, raw, on_received=getattr(self.srv, "on_lan_hosts", None))
            return (json.dumps(res, ensure_ascii=False).encode("utf-8"),)
        if not self.pickup or kind != hosttransfer.REQUEST or not self._payload:
            return False
        part, self._payload = self._payload[:hosttransfer.CHUNK], self._payload[hosttransfer.CHUNK:]
        return bool(self._payload), part

    def check_auth_publickey(self, username, key):
        if self.pickup_only or username == hosttransfer.USER:
            return paramiko.AUTH_FAILED
        if username == lanbind.USER_PUSH:
            if not self.is_lan or not self.srv.on or self.t is None or self.t.sock is None:
                return paramiko.AUTH_FAILED
            try:
                local_ip = self.t.sock.getsockname()[0]
                cid = sharetunnel.device_id(key)
            except Exception:                                # noqa: BLE001
                return paramiko.AUTH_FAILED
            if not lanbind.same_router(local_ip, self.ip):
                return paramiko.AUTH_FAILED
            self.lan_push = True
            self._push_sender = cid
            return paramiko.AUTH_SUCCESSFUL
        if username.startswith(lanbind.USER_PUSH_TOKEN):
            if not self.srv.on:
                return paramiko.AUTH_FAILED
            tok = username[len(lanbind.USER_PUSH_TOKEN):]
            try:
                cid = sharetunnel.device_id(key)
            except Exception:                                # noqa: BLE001
                return paramiko.AUTH_FAILED
            if not lanbind.verify_beacon_token(tok):
                return paramiko.AUTH_FAILED
            self.lan_push = True
            self._push_sender = cid
            return paramiko.AUTH_SUCCESSFUL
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
        if self.pickup or self.lan_push:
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
        return winopen.clean_env()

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
        env = self._win_env()
        with winopen.own_dlls():
            proc = PtyProcess.spawn("cmd.exe", dimensions=(h, w), cwd=os.path.expanduser("~"), env=env)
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
        pop_env = self._win_env() if sys.platform == "win32" else None
        if sys.platform == "win32":
            argv = "cmd.exe /C " + cmd          # 和 Windows 自带 OpenSSH 服务端一样：原样交给 cmd
        else:
            shell = os.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/sh")
            argv = [shell, "-c", cmd]
            pop_env = self._posix_env()
        try:
            with winopen.own_dlls():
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
