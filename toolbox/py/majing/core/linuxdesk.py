# -*- coding: utf-8 -*-
"""无桌面 Linux 主机的内置真图形桌面（虚拟 X11/TigerVNC + 轻量窗口管理器 + 本地 WS↔SSH 隧道桥，前端 noVNC 原生内嵌）。

设计要点：
  · 仅使用 Python 标准库 + 现有 Paramiko SSH 通道，不引入任何新第三方依赖（保持 runtime.txt 不变）。
  · 远端 VNC 严格仅监听 127.0.0.1:<5920-5989> 并启用随机 8 位 VncAuth 密码，绝不暴露公网端口；
    本机 WebSocket 桥同样仅绑定 127.0.0.1 随机端口 + 随机 32 字符 Token。
  · 若远端已存在活跃的虚拟桌面会话，秒级复用；若缺少组件且有 root / 免密 sudo，自动安装最轻量桌面栈
    （TigerVNC + Openbox + tint2 任务栏 + pcmanfm 文件管理器 + xterm + 中文字体）。
  · 同时支持动态分辨率调整（noVNC resizeSession / TigerVNC AcceptSetDesktopSize）和真实 X11 GUI 程序运行
    （Chrome、Matplotlib、PyCharm、Qt/Tk 等均可直接显示在工具箱内嵌画布中）。
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shlex
import socket
import struct
import threading
import time

log = logging.getLogger("majing.linuxdesk")

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_LOCK = threading.RLock()
_SESSIONS = {}  # alias -> VncSession


# ------------------------------------------------------------------ 纯标准库 RFC 6455 二进制 WebSocket 工具
def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return b""
        buf.extend(chunk)
    return bytes(buf)


def _ws_read_frame(sock):
    """读取一个完整的 RFC 6455 WebSocket 帧，返回 (opcode, payload) 或 (None, None) 表示断开。"""
    hdr = _recv_exact(sock, 2)
    if len(hdr) < 2:
        return None, None
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        ext = _recv_exact(sock, 2)
        if len(ext) < 2:
            return None, None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = _recv_exact(sock, 8)
        if len(ext) < 8:
            return None, None
        length = struct.unpack("!Q", ext)[0]
    if length > 32 * 1024 * 1024:
        return None, None
    mask = _recv_exact(sock, 4) if masked else b""
    if masked and len(mask) < 4:
        return None, None
    data = _recv_exact(sock, length) if length else b""
    if len(data) < length:
        return None, None
    if masked and length:
        # 用 int XOR 比逐字节循环快一个数量级，但保持纯标准库零依赖
        arr = bytearray(data)
        m0, m1, m2, m3 = mask[0], mask[1], mask[2], mask[3]
        for i in range(0, length - 3, 4):
            arr[i] ^= m0
            arr[i + 1] ^= m1
            arr[i + 2] ^= m2
            arr[i + 3] ^= m3
        rem = length & 3
        if rem:
            base = length - rem
            for j in range(rem):
                arr[base + j] ^= mask[j]
        data = bytes(arr)
    return opcode, data


def _ws_pack_frame(opcode, payload=b""):
    n = len(payload)
    first = 0x80 | (opcode & 0x0F)
    if n < 126:
        hdr = struct.pack("!BB", first, n)
    elif n < 65536:
        hdr = struct.pack("!BBH", first, 126, n)
    else:
        hdr = struct.pack("!BBQ", first, 127, n)
    return hdr + payload


def _ws_handshake(conn, expect_token):
    conn.settimeout(8.0)
    raw = b""
    while b"\r\n\r\n" not in raw and len(raw) < 16384:
        chunk = conn.recv(4096)
        if not chunk:
            return False
        raw += chunk
    if b"\r\n\r\n" not in raw:
        return False
    head = raw.split(b"\r\n\r\n", 1)[0].decode("iso-8859-1", "replace")
    lines = head.split("\r\n")
    if not lines:
        return False
    parts = lines[0].split()
    if len(parts) < 2 or parts[0].upper() != "GET":
        return False
    m_tok = re.search(r"(?:[?&])token=([A-Za-z0-9_-]+)", parts[1])
    tok = m_tok.group(1) if m_tok else ""
    if not tok or tok != expect_token:
        try:
            conn.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass
        return False
    hdrs = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    ws_key = hdrs.get("sec-websocket-key", "")
    if not ws_key:
        return False
    accept = base64.b64encode(hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    proto_hdr = ""
    req_protos = [p.strip() for p in hdrs.get("sec-websocket-protocol", "").split(",") if p.strip()]
    if "binary" in req_protos:
        proto_hdr = "Sec-WebSocket-Protocol: binary\r\n"
    elif req_protos:
        proto_hdr = "Sec-WebSocket-Protocol: %s\r\n" % req_protos[0]
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Accept: %s\r\n"
        "%s"
        "\r\n"
    ) % (accept, proto_hdr)
    conn.sendall(resp.encode("ascii"))
    conn.settimeout(None)
    return True


class VncWsBridge:
    """本机 127.0.0.1 WebSocket ↔ Paramiko SSH direct-tcpip 双向二进制转发器。"""

    def __init__(self, alias, remote_port):
        self.alias = alias
        self.remote_port = int(remote_port)
        self.token = secrets.token_urlsafe(24)
        self.closed = False
        self._conns = set()
        self._lock = threading.Lock()

        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.srv.settimeout(1.0)
        self.local_port = self.srv.getsockname()[1]
        self.ws_url = "ws://127.0.0.1:%d/vnc?token=%s" % (self.local_port, self.token)

        threading.Thread(target=self._accept_loop, daemon=True, name="vncws-%s" % alias).start()

    def _open_ssh_channel(self):
        from majing.core import sshhosts
        last_err = None
        for attempt in range(2):
            try:
                client = sshhosts.exec_client(self.alias)
                tr = client.get_transport()
                if tr is None or not tr.is_active():
                    raise RuntimeError("SSH 传输通道未就绪")
                return tr.open_channel("direct-tcpip", ("127.0.0.1", self.remote_port), ("127.0.0.1", 0), timeout=10)
            except Exception as e:                           # noqa: BLE001
                last_err = e
                sshhosts.drop_exec(self.alias)
        raise RuntimeError("建立 SSH VNC 隧道失败：%s" % last_err)

    def _accept_loop(self):
        while not self.closed:
            try:
                conn, _addr = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn):
        chan = None
        send_lock = threading.Lock()
        with self._lock:
            self._conns.add(conn)
        try:
            if not _ws_handshake(conn, self.token):
                return
            chan = self._open_ssh_channel()
            stop_ev = threading.Event()

            def _ssh_to_ws():
                try:
                    while not stop_ev.is_set() and not self.closed:
                        data = chan.recv(65536)
                        if not data:
                            break
                        frame = _ws_pack_frame(0x2, data)
                        with send_lock:
                            conn.sendall(frame)
                except OSError:
                    pass
                finally:
                    stop_ev.set()
                    try:
                        with send_lock:
                            conn.sendall(_ws_pack_frame(0x8))
                    except OSError:
                        pass
                    try:
                        conn.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

            t = threading.Thread(target=_ssh_to_ws, daemon=True)
            t.start()

            while not stop_ev.is_set() and not self.closed:
                opcode, payload = _ws_read_frame(conn)
                if opcode is None:
                    break
                if opcode in (0x1, 0x2, 0x0):
                    if payload:
                        chan.sendall(payload)
                elif opcode == 0x8:
                    break
                elif opcode == 0x9:
                    with send_lock:
                        conn.sendall(_ws_pack_frame(0xA, payload or b""))
            stop_ev.set()
            t.join(timeout=1.0)
        except Exception as e:                               # noqa: BLE001
            log.info("VNC WS 桥连接结束 (%s): %s", self.alias, e)
        finally:
            with self._lock:
                self._conns.discard(conn)
            for s in (chan, conn):
                if s is not None:
                    try:
                        s.close()
                    except Exception:                        # noqa: BLE001
                        pass

    def close(self):
        self.closed = True
        try:
            self.srv.close()
        except OSError:
            pass
        with self._lock:
            conns = list(self._conns)
            self._conns.clear()
        for c in conns:
            try:
                c.close()
            except OSError:
                pass


# ------------------------------------------------------------------ 断网借用本机网络：SSH 反向 HTTP/CONNECT 代理
def _pipe_pair(a, b):
    def _pump(src, dst):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except Exception:                                # noqa: BLE001
                pass

    t1 = threading.Thread(target=_pump, args=(a, b), daemon=True)
    t2 = threading.Thread(target=_pump, args=(b, a), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()


class _ReverseHttpProxyLoan:
    """当远端无桌面 Linux 10 秒内无法联网时，通过现有 SSH 连接建立临时反向 HTTP/HTTPS 代理，
    把本机网络暂时借给远端装包，安装完成立刻撤销端口转发。"""

    def __init__(self, client):
        self.client = client
        self.transport = client.get_transport()
        self.remote_port = 0
        self.closed = False
        self._socks = set()
        self._lock = threading.Lock()

    def start(self):
        if self.transport is None or not self.transport.is_active():
            raise RuntimeError("SSH 传输通道未就绪")
        port = self.transport.request_port_forward("127.0.0.1", 0, handler=self._on_channel)
        self.remote_port = int(port or 0)
        if self.remote_port <= 0:
            raise RuntimeError("远端 sshd 拒绝了反向端口转发")
        log.info("已建立临时借网反向代理：remote 127.0.0.1:%d -> local", self.remote_port)
        return self.remote_port

    def _on_channel(self, chan, _origin, _server):
        if self.closed:
            try:
                chan.close()
            except Exception:                                # noqa: BLE001
                pass
            return
        threading.Thread(target=self._handle, args=(chan,), daemon=True).start()

    def _handle(self, chan):
        upstream = None
        with self._lock:
            self._socks.add(chan)
        try:
            chan.settimeout(15.0)
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 32768:
                chunk = chan.recv(4096)
                if not chunk:
                    return
                buf += chunk
            if b"\r\n\r\n" not in buf:
                return
            head_raw, rest = buf.split(b"\r\n\r\n", 1)
            lines = head_raw.decode("iso-8859-1", "replace").split("\r\n")
            parts = lines[0].split()
            if len(parts) < 3:
                return
            method, target, version = parts[0].upper(), parts[1], parts[2]
            if method == "CONNECT":
                hp = target.rsplit(":", 1)
                host = hp[0].strip("[]")
                port = int(hp[1]) if len(hp) == 2 and hp[1].isdigit() else 443
                upstream = socket.create_connection((host, port), timeout=15)
                with self._lock:
                    self._socks.add(upstream)
                chan.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                chan.settimeout(None)
                upstream.settimeout(None)
                if rest:
                    upstream.sendall(rest)
                _pipe_pair(chan, upstream)
            else:
                m = re.match(r"^http://([^/]+)(/.*)?$", target, re.I)
                if m:
                    hostport = m.group(1)
                    path = m.group(2) or "/"
                else:
                    hostport = ""
                    path = target
                    for ln in lines[1:]:
                        if ln.lower().startswith("host:"):
                            hostport = ln.split(":", 1)[1].strip()
                            break
                if not hostport:
                    return
                hp = hostport.rsplit(":", 1)
                host = hp[0].strip("[]")
                port = int(hp[1]) if len(hp) == 2 and hp[1].isdigit() else 80

                def _fetch_http(dst_host, dst_port, hdr_host):
                    u = socket.create_connection((dst_host, dst_port), timeout=12)
                    with self._lock:
                        self._socks.add(u)
                    out_hdrs = ["%s %s %s" % (method, path, version)]
                    for ln in lines[1:]:
                        low = ln.lower()
                        if low.startswith(("proxy-connection:", "connection:", "host:")):
                            continue
                        out_hdrs.append(ln)
                    out_hdrs.append("Host: " + hdr_host)
                    out_hdrs.append("Connection: close")
                    req_bytes = ("\r\n".join(out_hdrs) + "\r\n\r\n").encode("iso-8859-1") + rest
                    u.sendall(req_bytes)
                    u.settimeout(25.0)
                    first = u.recv(65536)
                    return u, first

                # 透明加速国外官方源（archive.ubuntu.com / security.ubuntu.com / deb.debian.org -> mirrors.aliyun.com），
                # 不改服务器 sources.list，且非 200/206/304 时自动无感回退原站。
                mirror_host = ""
                if method in ("GET", "HEAD") and port == 80:
                    hl = host.lower()
                    if (hl in ("archive.ubuntu.com", "security.ubuntu.com", "cn.archive.ubuntu.com", "us.archive.ubuntu.com") and path.startswith("/ubuntu/")) \
                            or (hl in ("deb.debian.org", "security.debian.org") and path.startswith("/debian/")):
                        mirror_host = "mirrors.aliyun.com"

                first = b""
                if mirror_host:
                    try:
                        u_m, first_m = _fetch_http(mirror_host, 80, mirror_host)
                        status_line = first_m.split(b"\r\n", 1)[0]
                        if b" 200 " in status_line or b" 206 " in status_line or b" 304 " in status_line:
                            upstream, first = u_m, first_m
                        else:
                            with self._lock:
                                self._socks.discard(u_m)
                            try:
                                u_m.close()
                            except OSError:
                                pass
                    except Exception:                        # noqa: BLE001
                        pass

                if upstream is None:
                    upstream, first = _fetch_http(host, port, hostport)

                # 普通 HTTP 请求用 Connection: close，直接单向把响应流转发回 chan 后立即关闭，
                # 避免 apt HTTP/1.1 长连接/管线在双向 _pipe_pair 的 chan->upstream 方向死等半关闭。
                if first:
                    chan.sendall(first)
                    while True:
                        data = upstream.recv(65536)
                        if not data:
                            break
                        chan.sendall(data)
        except Exception:                                    # noqa: BLE001
            try:
                chan.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            except Exception:                                # noqa: BLE001
                pass
        finally:
            with self._lock:
                self._socks.discard(chan)
                if upstream is not None:
                    self._socks.discard(upstream)
            for s in (upstream, chan):
                if s is not None:
                    try:
                        s.close()
                    except Exception:                        # noqa: BLE001
                        pass

    def close(self):
        self.closed = True
        if self.remote_port > 0 and self.transport is not None:
            try:
                self.transport.cancel_port_forward("127.0.0.1", self.remote_port)
            except Exception:                                # noqa: BLE001
                pass
            self.remote_port = 0
        with self._lock:
            socks = list(self._socks)
            self._socks.clear()
        for s in socks:
            try:
                s.close()
            except Exception:                                # noqa: BLE001
                pass


# ------------------------------------------------------------------ 远端 Linux 虚拟图形桌面管理脚本
# 10 秒联网探测：检查远端已配置的软件源能否直接连上
_CHECK_NET_SH = r"""
python3 -c '
import glob, re, socket, sys
hosts = []
for p in ["/etc/apt/sources.list"] + glob.glob("/etc/apt/sources.list.d/*.list") + glob.glob("/etc/apt/sources.list.d/*.sources"):
    try:
        txt = open(p, errors="ignore").read()
        for ln in txt.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            for m in re.finditer(r"https?://([A-Za-z0-9._-]+)(?::(\d+))?", ln):
                h = m.group(1)
                port = int(m.group(2) or (443 if m.group(0).startswith("https") else 80))
                if (h, port) not in hosts:
                    hosts.append((h, port))
    except Exception:
        pass
if not hosts:
    hosts = [("mirrors.aliyun.com", 80), ("archive.ubuntu.com", 80), ("deb.debian.org", 80)]
for h, port in hosts[:2]:
    try:
        s = socket.create_connection((h, port), timeout=1.5)
        s.close()
        print("NET_OK=1")
        sys.exit(0)
    except Exception:
        pass
print("NET_OK=0")
' 2>/dev/null || echo "NET_OK=0"
"""

# 探测是否已有活跃物理/系统图形桌面（用于决定走 RustDesk 还是走虚拟 X11/VNC 桌面）
_CHECK_ACTIVE_DESKTOP_SH = r"""
DIR="$HOME/.cache/majing-desk"
MJ_ALIVE=0
if [ -f "$DIR/session.env" ]; then
  . "$DIR/session.env" 2>/dev/null || true
  if [ -n "${MJ_PID:-}" ] && kill -0 "$MJ_PID" 2>/dev/null; then
    MJ_ALIVE=1
  fi
fi
HAS_RD=0
command -v rustdesk >/dev/null 2>&1 && HAS_RD=1
HAS_DE=0
if [ "$MJ_ALIVE" = "0" ]; then
  if pgrep -x 'Xorg|Xwayland|gnome-shell|plasmashell|xfce4-session|mate-session|cinnamon|lxsession|sway|Hyprland|kwin_wayland|mutter' >/dev/null 2>&1; then
    HAS_DE=1
  elif ls /tmp/.X11-unix/X[0-9] >/dev/null 2>&1; then
    HAS_DE=1
  fi
fi
echo "HAS_RD=$HAS_RD HAS_DE=$HAS_DE MJ_ALIVE=$MJ_ALIVE"
"""

# 远端探测现有码境虚拟桌面 & 可用组件 & 包管理器权限
_PROBE_VNC_SH = r"""
DIR="$HOME/.cache/majing-desk"
ALIVE=0
SESS_PORT=""
SESS_DISP=""
SESS_PW=""
SESS_WM=""
if [ -f "$DIR/session.env" ]; then
  . "$DIR/session.env" 2>/dev/null || true
  if [ -n "${MJ_PID:-}" ] && kill -0 "$MJ_PID" 2>/dev/null && [ -n "${MJ_PORT:-}" ]; then
    if python3 -c "import socket,sys;s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),1);s.close()" "$MJ_PORT" 2>/dev/null || (command -v ss >/dev/null 2>&1 && ss -ltn | grep -q ":${MJ_PORT} "); then
      ALIVE=1
      SESS_PORT="$MJ_PORT"
      SESS_DISP="${MJ_DISP:-}"
      SESS_PW="${MJ_PW:-}"
      SESS_WM="${MJ_WM:-}"
    fi
  fi
fi
VNC_BIN=""
for b in Xtigervnc Xvnc x11vnc; do
  if command -v "$b" >/dev/null 2>&1; then VNC_BIN="$b"; break; fi
done
HAS_XVFB=0
command -v Xvfb >/dev/null 2>&1 && HAS_XVFB=1
WM_BIN=""
for w in startxfce4 xfce4-session openbox-session openbox fluxbox icewm-session icewm mate-session lxsession jwm twm; do
  if command -v "$w" >/dev/null 2>&1; then WM_BIN="$w"; break; fi
done
PKG=""
for p in apt-get dnf yum pacman; do
  if command -v "$p" >/dev/null 2>&1; then PKG="$p"; break; fi
done
CAN_SUDO=0
if [ "$(id -u)" = "0" ]; then CAN_SUDO=2
elif sudo -n true 2>/dev/null; then CAN_SUDO=1; fi
echo "ALIVE=$ALIVE PORT=$SESS_PORT DISP=$SESS_DISP PW=$SESS_PW WM=$SESS_WM VNC=$VNC_BIN XVFB=$HAS_XVFB WMBIN=$WM_BIN PKG=$PKG SUDO=$CAN_SUDO"
"""

# 自动安装最轻量真 Linux 图形桌面栈（root 或免密 sudo；支持通过 MJ_PROXY 临时借用本机网络）
_INSTALL_VNC_SH = r"""
set -e
SUDO=""
if [ "$(id -u)" != "0" ]; then SUDO="sudo -n"; fi
PROXY_ENV=""
APT_PROXY_OPTS=""
if [ -n "${MJ_PROXY:-}" ]; then
  export http_proxy="$MJ_PROXY" https_proxy="$MJ_PROXY" HTTP_PROXY="$MJ_PROXY" HTTPS_PROXY="$MJ_PROXY"
  PROXY_ENV="env http_proxy=$MJ_PROXY https_proxy=$MJ_PROXY HTTP_PROXY=$MJ_PROXY HTTPS_PROXY=$MJ_PROXY"
  APT_PROXY_OPTS="-o Acquire::http::Proxy=$MJ_PROXY -o Acquire::https::Proxy=$MJ_PROXY -o Acquire::http::Pipeline-Depth=0"
fi
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  APT_LOCK_OPT="-o DPkg::Lock::Timeout=60"
  $SUDO $PROXY_ENV apt-get $APT_LOCK_OPT $APT_PROXY_OPTS update -qq
  # 优先装最轻量真桌面栈：TigerVNC + Openbox + tint2 任务栏 + xterm + dbus-x11（避免拉取几十 MB GTK 图标主题）
  $SUDO $PROXY_ENV apt-get $APT_LOCK_OPT $APT_PROXY_OPTS install -y --no-install-recommends \
    tigervnc-standalone-server openbox tint2 xterm dbus-x11 x11-xserver-utils xfonts-base \
    || $SUDO $PROXY_ENV apt-get $APT_LOCK_OPT $APT_PROXY_OPTS install -y --no-install-recommends xvfb x11vnc openbox xterm dbus-x11 x11-xserver-utils
  # 顺手补中文字体（可选，失败不影响启动）
  $SUDO $PROXY_ENV apt-get $APT_LOCK_OPT $APT_PROXY_OPTS install -y --no-install-recommends fonts-wqy-zenhei >/dev/null 2>&1 || true
elif command -v dnf >/dev/null 2>&1; then
  $SUDO $PROXY_ENV dnf install -y tigervnc-server-minimal openbox xterm dbus-x11 xorg-x11-server-utils || \
    $SUDO $PROXY_ENV dnf install -y xorg-x11-server-Xvfb x11vnc openbox xterm dbus-x11
elif command -v yum >/dev/null 2>&1; then
  $SUDO $PROXY_ENV yum install -y tigervnc-server-minimal openbox xterm dbus-x11 || \
    $SUDO $PROXY_ENV yum install -y xorg-x11-server-Xvfb x11vnc openbox xterm dbus-x11
elif command -v pacman >/dev/null 2>&1; then
  $SUDO $PROXY_ENV pacman -Sy --noconfirm --needed tigervnc openbox tint2 xterm pcmanfm
else
  echo "UNSUPPORTED_PKG"
  exit 1
fi
echo "INSTALL_OK"
"""

# 远端启动轻量真 X11/VNC 桌面（纯 127.0.0.1 + VncAuth 随机密码 + 自动挑空闲 Display :20..:89）
_START_VNC_SH_TMPL = r"""
set -e
DIR="$HOME/.cache/majing-desk"
mkdir -p "$DIR"
chmod 700 "$DIR"

# 清理残留失效会话
if [ -f "$DIR/session.env" ]; then
  . "$DIR/session.env" 2>/dev/null || true
  [ -n "${MJ_PID:-}" ] && kill "$MJ_PID" 2>/dev/null || true
  [ -n "${MJ_WM_PID:-}" ] && kill "$MJ_WM_PID" 2>/dev/null || true
  [ -n "${MJ_XVFB_PID:-}" ] && kill "$MJ_XVFB_PID" 2>/dev/null || true
fi

PW=%(pw)s
W=%(w)d
H=%(h)d

# 挑一个空闲的 Display (:20..:89 -> 端口 5920..5989)
DISP=""
PORT=""
for n in $(seq 20 89); do
  p=$((5900 + n))
  if [ ! -e "/tmp/.X${n}-lock" ] && [ ! -e "/tmp/.X11-unix/X${n}" ]; then
    if ! python3 -c "import socket,sys;s=socket.socket();s.bind(('127.0.0.1',int(sys.argv[1])));s.close()" "$p" 2>/dev/null; then
      continue
    fi
    DISP=":$n"
    PORT="$p"
    break
  fi
done
if [ -z "$DISP" ]; then
  echo "ERR=NO_FREE_DISPLAY"
  exit 1
fi

# 生成标准 VncAuth 密码文件（优先 vncpasswd / tigervncpasswd / x11vnc）
PWF="$DIR/passwd"
rm -f "$PWF"
AUTH_OK=0
if command -v tigervncpasswd >/dev/null 2>&1; then
  printf '%%s\n' "$PW" | tigervncpasswd -f > "$PWF" && AUTH_OK=1
elif command -v vncpasswd >/dev/null 2>&1; then
  printf '%%s\n' "$PW" | vncpasswd -f > "$PWF" && AUTH_OK=1
elif command -v x11vnc >/dev/null 2>&1; then
  x11vnc -storepasswd "$PW" "$PWF" >/dev/null 2>&1 && AUTH_OK=1
fi
[ "$AUTH_OK" = "1" ] && chmod 600 "$PWF"

# 准备干净的 Openbox 右键菜单（若用户尚无自定义配置，则写入 ~/.config/openbox/menu.xml）
if command -v openbox >/dev/null 2>&1 && [ ! -f "$HOME/.config/openbox/menu.xml" ]; then
  mkdir -p "$HOME/.config/openbox"
  cat > "$HOME/.config/openbox/menu.xml" <<'EOF_MENU'
<?xml version="1.0" encoding="UTF-8"?>
<openbox_menu xmlns="http://openbox.org/3.4/menu">
  <menu id="root-menu" label="码境 Linux 桌面">
    <item label="终端 (Terminal)"><action name="Execute"><command>sh -c 'command -v xfce4-terminal >/dev/null && exec xfce4-terminal || command -v lxterminal >/dev/null && exec lxterminal || exec xterm -fa Monospace -fs 11 -bg "#1e222a" -fg "#e6edf3"'</command></action></item>
    <item label="文件管理器"><action name="Execute"><command>sh -c 'command -v pcmanfm >/dev/null && exec pcmanfm || command -v thunar >/dev/null && exec thunar || exec xterm'</command></action></item>
    <item label="浏览器"><action name="Execute"><command>sh -c 'for b in google-chrome chromium chromium-browser firefox; do command -v $b >/dev/null && exec $b --no-sandbox; done; exec xterm -e "echo 未检测到浏览器，可安装 chromium 或 firefox; read"'</command></action></item>
    <separator />
    <item label="重新加载配置"><action name="Reconfigure" /></item>
  </menu>
</openbox_menu>
EOF_MENU
fi

VNC_PID=""
XVFB_PID=""
BACKEND=""
if command -v Xtigervnc >/dev/null 2>&1; then
  BACKEND="Xtigervnc"
  if [ "$AUTH_OK" = "1" ]; then
    nohup Xtigervnc "$DISP" -geometry "${W}x${H}" -depth 24 -localhost -rfbport "$PORT" -SecurityTypes VncAuth -rfbauth "$PWF" -AlwaysShared -AcceptSetDesktopSize=1 -desktop "MajingLinux" </dev/null >"$DIR/vnc.log" 2>&1 &
  else
    nohup Xtigervnc "$DISP" -geometry "${W}x${H}" -depth 24 -localhost -rfbport "$PORT" -SecurityTypes None -AlwaysShared -AcceptSetDesktopSize=1 -desktop "MajingLinux" </dev/null >"$DIR/vnc.log" 2>&1 &
  fi
  VNC_PID=$!
elif command -v Xvnc >/dev/null 2>&1; then
  BACKEND="Xvnc"
  if [ "$AUTH_OK" = "1" ]; then
    nohup Xvnc "$DISP" -geometry "${W}x${H}" -depth 24 -localhost -rfbport "$PORT" -SecurityTypes VncAuth -rfbauth "$PWF" -AlwaysShared </dev/null >"$DIR/vnc.log" 2>&1 &
  else
    nohup Xvnc "$DISP" -geometry "${W}x${H}" -depth 24 -localhost -rfbport "$PORT" -SecurityTypes None -AlwaysShared </dev/null >"$DIR/vnc.log" 2>&1 &
  fi
  VNC_PID=$!
elif command -v Xvfb >/dev/null 2>&1 && command -v x11vnc >/dev/null 2>&1; then
  BACKEND="x11vnc"
  nohup Xvfb "$DISP" -screen 0 "${W}x${H}x24" +extension RANDR </dev/null >"$DIR/xvfb.log" 2>&1 &
  XVFB_PID=$!
  sleep 0.6
  if [ "$AUTH_OK" = "1" ]; then
    nohup x11vnc -display "$DISP" -localhost -rfbport "$PORT" -rfbauth "$PWF" -forever -shared -noxdamage -noxfixes </dev/null >"$DIR/vnc.log" 2>&1 &
  else
    nohup x11vnc -display "$DISP" -localhost -rfbport "$PORT" -nopw -forever -shared -noxdamage -noxfixes </dev/null >"$DIR/vnc.log" 2>&1 &
  fi
  VNC_PID=$!
else
  echo "ERR=NO_VNC_SERVER"
  exit 1
fi

# 等待 VNC 端口监听就绪（最多 6 秒）
READY=0
for i in $(seq 1 30); do
  if ! kill -0 "$VNC_PID" 2>/dev/null; then break; fi
  if python3 -c "import socket,sys;s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),0.3);s.close()" "$PORT" 2>/dev/null; then
    READY=1
    break
  fi
  sleep 0.2
done
if [ "$READY" != "1" ]; then
  echo "ERR=VNC_START_FAILED"
  tail -n 20 "$DIR/vnc.log" 2>/dev/null || true
  exit 1
fi

# 启动窗口管理器 / 轻量桌面环境
export DISPLAY="$DISP"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp/runtime-$(id -u)}"
mkdir -p "$XDG_RUNTIME_DIR" 2>/dev/null || true
chmod 700 "$XDG_RUNTIME_DIR" 2>/dev/null || true

# 设一个舒适的深蓝灰桌面底色，避免纯黑或刺眼灰格
command -v xsetroot >/dev/null 2>&1 && xsetroot -solid "#1e293b" 2>/dev/null || true

WM_USED=""
WM_CMD=""
if command -v startxfce4 >/dev/null 2>&1; then
  WM_USED="xfce4"
  WM_CMD="startxfce4"
elif command -v xfce4-session >/dev/null 2>&1; then
  WM_USED="xfce4"
  WM_CMD="xfce4-session"
elif command -v openbox >/dev/null 2>&1; then
  WM_USED="openbox"
  WM_CMD="openbox --config-file $DIR/openbox/rc.xml"
  # 使用默认 rc.xml 但加载我们的右键菜单，启动 tint2 任务栏 + 欢迎终端
  cat > "$DIR/start_wm.sh" <<EOF_WM
#!/bin/sh
export DISPLAY="$DISP"
command -v xsetroot >/dev/null 2>&1 && xsetroot -solid "#1e293b" 2>/dev/null || true
openbox &
OBPID=\$!
sleep 0.4
command -v tint2 >/dev/null 2>&1 && tint2 >/dev/null 2>&1 &
if command -v xfce4-terminal >/dev/null 2>&1; then
  xfce4-terminal >/dev/null 2>&1 &
elif command -v lxterminal >/dev/null 2>&1; then
  lxterminal >/dev/null 2>&1 &
elif command -v xterm >/dev/null 2>&1; then
  xterm -fa Monospace -fs 11 -bg "#1e222a" -fg "#e6edf3" -title "Linux 桌面终端 (DISPLAY=$DISP)" >/dev/null 2>&1 &
fi
wait \$OBPID
EOF_WM
  chmod +x "$DIR/start_wm.sh"
  WM_CMD="$DIR/start_wm.sh"
elif command -v fluxbox >/dev/null 2>&1; then
  WM_USED="fluxbox"; WM_CMD="fluxbox"
elif command -v icewm-session >/dev/null 2>&1; then
  WM_USED="icewm"; WM_CMD="icewm-session"
elif command -v mate-session >/dev/null 2>&1; then
  WM_USED="mate"; WM_CMD="mate-session"
elif command -v lxsession >/dev/null 2>&1; then
  WM_USED="lxde"; WM_CMD="lxsession"
elif command -v twm >/dev/null 2>&1; then
  WM_USED="twm"; WM_CMD="twm"
fi

WM_PID=""
if [ -n "$WM_CMD" ]; then
  if command -v dbus-run-session >/dev/null 2>&1; then
    nohup dbus-run-session -- sh -c "$WM_CMD" </dev/null >"$DIR/wm.log" 2>&1 &
  elif command -v dbus-launch >/dev/null 2>&1; then
    nohup dbus-launch --exit-with-session sh -c "$WM_CMD" </dev/null >"$DIR/wm.log" 2>&1 &
  else
    nohup sh -c "$WM_CMD" </dev/null >"$DIR/wm.log" 2>&1 &
  fi
  WM_PID=$!
fi

REAL_PW=""
[ "$AUTH_OK" = "1" ] && REAL_PW="$PW"
cat > "$DIR/session.env" <<EOF_ENV
MJ_PID=$VNC_PID
MJ_XVFB_PID=$XVFB_PID
MJ_WM_PID=$WM_PID
MJ_DISP=$DISP
MJ_PORT=$PORT
MJ_PW=$REAL_PW
MJ_WM=$WM_USED
MJ_BACKEND=$BACKEND
EOF_ENV
chmod 600 "$DIR/session.env"
echo "export DISPLAY=$DISP" > "$DIR/display.env"

echo "STARTED=1 PORT=$PORT DISP=$DISP PW=$REAL_PW WM=$WM_USED BACKEND=$BACKEND"
"""

_STOP_VNC_SH = r"""
DIR="$HOME/.cache/majing-desk"
if [ -f "$DIR/session.env" ]; then
  . "$DIR/session.env" 2>/dev/null || true
  [ -n "${MJ_WM_PID:-}" ] && kill "$MJ_WM_PID" 2>/dev/null || true
  [ -n "${MJ_PID:-}" ] && kill "$MJ_PID" 2>/dev/null || true
  [ -n "${MJ_XVFB_PID:-}" ] && kill "$MJ_XVFB_PID" 2>/dev/null || true
  rm -f "$DIR/session.env" "$DIR/passwd"
fi
echo "STOPPED=1"
"""


def _parse_kv(text):
    out = {}
    for m in re.finditer(r"([A-Z_]+)=([^\s]*)", text or ""):
        out[m.group(1)] = m.group(2)
    return out


def check_linux_desktop(c, run_fn):
    """检测 Linux 主机是否装有 RustDesk、是否有活跃物理/系统桌面、或已有码境虚拟桌面。"""
    _, out, _ = run_fn(c, _CHECK_ACTIVE_DESKTOP_SH, timeout=8)
    kv = _parse_kv(out)
    return {
        "has_rustdesk": kv.get("HAS_RD") == "1",
        "has_desktop": kv.get("HAS_DE") == "1",
        "mj_alive": kv.get("MJ_ALIVE") == "1",
    }


def open_linux_desktop(alias, c, run_fn, on_progress=None, width=1440, height=900):
    """在无桌面 Linux 主机上拉起/复用轻量真图形桌面，并建立本机 WS↔SSH 隧道供内嵌 noVNC 渲染。"""
    def _prog(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    _prog(35, "未检测到桌面，正在 %s 上准备轻量 Linux 图形桌面…" % alias)
    _, out, _ = run_fn(c, _PROBE_VNC_SH, timeout=12)
    kv = _parse_kv(out)

    port = 0
    disp = ""
    pw = ""
    wm = ""

    if kv.get("ALIVE") == "1" and kv.get("PORT", "").isdigit():
        port = int(kv["PORT"])
        disp = kv.get("DISP") or ":20"
        pw = kv.get("PW") or ""
        wm = kv.get("WM") or "desktop"
        _prog(78, "检测到已运行的图形桌面（%s），正在建立加密隧道…" % disp)
    else:
        vnc_bin = kv.get("VNC") or ""
        has_xvfb = kv.get("XVFB") == "1"
        wm_bin = kv.get("WMBIN") or ""
        need_install = (not vnc_bin) or (vnc_bin == "x11vnc" and not has_xvfb) or (not wm_bin)
        if need_install:
            can_sudo = kv.get("SUDO") in ("1", "2")
            pkg = kv.get("PKG") or ""
            if not can_sudo or not pkg:
                return {
                    "ok": False,
                    "error": (
                        "主机“%s”没有图形桌面且缺少免密安装权限。"
                        "请先在终端安装轻量桌面组件后再点远程桌面：\n"
                        "sudo apt-get update && sudo apt-get install -y tigervnc-standalone-server openbox tint2 xterm pcmanfm"
                    ) % alias,
                }
            _prog(42, "正在快速探测 %s 联网状态（无网自动借用本机网络）…" % alias)
            net_ok = False
            try:
                _rc_n, out_n, _ = run_fn(c, _CHECK_NET_SH, timeout=4)
                net_ok = _parse_kv(out_n).get("NET_OK") == "1"
            except Exception:                                # noqa: BLE001
                net_ok = False

            def _install_with_borrowed_net():
                loan = _ReverseHttpProxyLoan(c)
                try:
                    rport = loan.start()
                    _prog(50, "%s 无法直连外网，正在临时借用本机网络安装轻量图形桌面…" % alias)
                    cmd = "MJ_PROXY=%s\nexport MJ_PROXY\n%s" % (shlex.quote("http://127.0.0.1:%d" % rport), _INSTALL_VNC_SH)
                    return run_fn(c, cmd, timeout=300)
                finally:
                    loan.close()

            if net_ok:
                _prog(48, "首次为 %s 自动安装轻量 Linux 图形桌面（TigerVNC + Openbox），约 30~90 秒…" % alias)
                rc_i, out_i, err_i = run_fn(c, _INSTALL_VNC_SH, timeout=240)
                if rc_i != 0 or "INSTALL_OK" not in (out_i or ""):
                    # 直连软件源中途失败时，再借用本机网络兜底重试一次
                    try:
                        rc_i, out_i, err_i = _install_with_borrowed_net()
                    except Exception as e:                   # noqa: BLE001
                        err_i = "%s；借网重试也失败：%s" % (err_i or "", e)
            else:
                try:
                    rc_i, out_i, err_i = _install_with_borrowed_net()
                except Exception as e:                       # noqa: BLE001
                    return {"ok": False, "error": "%s 无法联网且建立临时借网隧道失败：%s" % (alias, e)}

            if rc_i != 0 or "INSTALL_OK" not in (out_i or ""):
                tail = ((err_i or out_i or "").strip().splitlines() or [""])[-1][:180]
                return {"ok": False, "error": "自动安装 Linux 图形桌面组件失败：%s" % (tail or "请检查网络或软件源")}

        _prog(70, "正在 %s 上启动虚拟 X11 图形桌面…" % alias)
        # VncAuth 规范密码长度最多 8 位，使用纯字母数字避免 shell 转义问题
        pw_gen = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))
        start_sh = _START_VNC_SH_TMPL % {
            "pw": shlex.quote(pw_gen),
            "w": max(800, min(int(width or 1440), 3840)),
            "h": max(600, min(int(height or 900), 2160)),
        }
        rc_s, out_s, err_s = run_fn(c, start_sh, timeout=25)
        sv = _parse_kv(out_s)
        if rc_s != 0 or sv.get("STARTED") != "1" or not sv.get("PORT", "").isdigit():
            detail = sv.get("ERR") or ((err_s or out_s or "").strip().splitlines() or ["启动失败"])[-1][:180]
            return {"ok": False, "error": "启动 Linux 虚拟图形桌面失败：%s" % detail}
        port = int(sv["PORT"])
        disp = sv.get("DISP") or ":20"
        pw = sv.get("PW") or ""
        wm = sv.get("WM") or "desktop"

    _prog(88, "正在建立本机 SSH 加密桌面隧道…")
    with _LOCK:
        old = _SESSIONS.pop(alias, None)
        if old is not None:
            old.close()
        bridge = VncWsBridge(alias, port)
        _SESSIONS[alias] = bridge

    _prog(100, "Linux 图形桌面已就绪")
    return {
        "ok": True,
        "alias": alias,
        "kind": "linux-vnc",
        "embed": True,
        "proto": "vnc",
        "ws_url": bridge.ws_url,
        "password": pw,
        "display": disp,
        "wm": wm,
        "mode": "ssh-tunnel",
    }


def close_desktop(alias, stop_remote=False):
    """关闭本机 WS↔SSH 桥；可选停止远端虚拟桌面释放服务器内存。"""
    with _LOCK:
        bridge = _SESSIONS.pop(alias, None)
    if bridge is not None:
        bridge.close()
    if stop_remote:
        try:
            from majing.core import sshhosts
            c = sshhosts.exec_client(alias)
            sshhosts._run(c, _STOP_VNC_SH, timeout=10)
        except Exception:                                    # noqa: BLE001
            pass
    return {"ok": True}


def close_all():
    with _LOCK:
        items = list(_SESSIONS.values())
        _SESSIONS.clear()
    for b in items:
        try:
            b.close()
        except Exception:                                    # noqa: BLE001
            pass
