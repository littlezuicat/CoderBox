# -*- coding: utf-8 -*-
"""主控和对方之间走哪条路：内网直连、反向桥、借道、SSH 转发。"""
import base64
import logging
import secrets
import shlex
import socket
import threading
import time
import zlib

from majing.core import lanpath
from majing.core.sshconf import list_hosts
from majing.core.sshconn import _run_stdin, _win_cmd
from majing.core.sshpool import drop_exec, exec_client


log = logging.getLogger("majing.rdesk")
# 主控每秒都有心跳过来，这么久一个字节都没有就是没了（崩溃、换网）。不断开的话，对方的 RustDesk 每拍一帧都要等这条死连接 3 秒，
# 新连上的那条跟着只有两三帧（2026-12-23 在 worker 上抓到：主控没了 13 分钟，这边还占着）
REV_IDLE = 12
DIRECT_PORT = 21118                       # 对方 RustDesk 的直连端口（明文），只在对方那台电脑里面连
# 这次运行的工具箱的标记：重连时对方那边先清掉自己上次留下的
_REV_TAG = "mjrd-" + secrets.token_hex(8)


def _posix_rev(lan_ips, bridge, port):
    """在 Linux / Mac 上后台拉起接管道的小程序（revpeer.py 原样送过去）。口令从标准输入第一行读，不放命令行：同一台机器上的别人看得到。"""
    from majing.core import revpeer
    with open(revpeer.__file__, encoding="utf-8") as f:
        b64 = base64.b64encode(zlib.compress(f.read().encode("utf-8"), 9)).decode("ascii")
    return (
        "if command -v python3 >/dev/null 2>&1; then "
        "MJ_SEC=\"$MJS\" nohup python3 -c \"import base64,zlib;exec(zlib.decompress(base64.b64decode('%s')))\" %s %d %d %d %d %s </dev/null >/dev/null 2>&1 & "
        "fi; "
    ) % (b64, shlex.quote(",".join(lan_ips)), bridge.lan_port, DIRECT_PORT, REV_IDLE, port, _REV_TAG)


def _enc_port():
    """Linux 上那个小程序的加密入口开在哪：它在后台跑，没法把端口报回来，由我们挑（避开系统临时端口的主要区段）。"""
    return 20000 + secrets.randbelow(12000)


def _run_sec(c, cmd, bridge, timeout):
    """跑一段 sh，口令经标准输入交给它（变量 MJS）。"""
    return _run_stdin(c, "sh -c " + shlex.quote("IFS= read -r MJS; " + cmd), ((bridge.token if bridge else "") + "\n").encode("ascii"), timeout=timeout)


_WIN_REV_CS_PS = r"""
$code = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
public static class MjRev {
  class Link { public TcpClient C; public Stream S; }
  static Link Conn(string host, int port, byte[] tok, string pin, int ms) {
    var tc = new TcpClient();
    var ar = tc.BeginConnect(host, port, null, null);
    if (!ar.AsyncWaitHandle.WaitOne(ms, false)) { tc.Close(); return null; }
    try { tc.EndConnect(ar); } catch { tc.Close(); return null; }
    tc.NoDelay = true; tc.SendBufferSize = 524288; tc.ReceiveBufferSize = 524288;
    try {
      var ssl = new SslStream(tc.GetStream(), false, (o, cert, chain, err) => {
        if (cert == null) return false;
        using (var h = SHA256.Create())
          return BitConverter.ToString(h.ComputeHash(cert.GetRawCertData())).Replace("-", "").ToLowerInvariant() == pin;
      });
      ssl.ReadTimeout = 4000; ssl.WriteTimeout = 4000;
      ssl.AuthenticateAsClient("majing", null, SslProtocols.Tls12, false);
      ssl.Write(tok, 0, tok.Length); ssl.Flush();
      return new Link { C = tc, S = ssl };
    } catch { tc.Close(); return null; }
  }
  static void Copy(Stream x, Stream y) {
    var buf = new byte[65536]; int n;
    while ((n = x.Read(buf, 0, buf.Length)) > 0) { y.Write(buf, 0, n); y.Flush(); }
  }
  static void Pipe(TcpClient a, Stream sa, TcpClient b, ManualResetEvent done) {
    var sb = b.GetStream();
    var t1 = new Thread(() => {
      try { Copy(sa, sb); } catch {}
      try { b.Client.Shutdown(SocketShutdown.Both); } catch {}
    }) { IsBackground = true };
    var t2 = new Thread(() => {
      try { Copy(sb, sa); } catch {}
      try { a.Client.Shutdown(SocketShutdown.Both); } catch {}
    }) { IsBackground = true };
    t1.Start(); t2.Start();
    new Thread(() => {
      t1.Join(); t2.Join();
      try { a.Close(); } catch {}
      try { b.Close(); } catch {}
      done.Set();
    }) { IsBackground = false }.Start();
  }
  public static void Run(string[] ips, int port, string tokStr, int dp) {
    var tok = Encoding.ASCII.GetBytes(tokStr.Substring(0, 32)); var pin = tokStr.Substring(32);
    string hit = null; Link cur = null;
    foreach (var ip in ips) { cur = Conn(ip, port, tok, pin, 1000); if (cur != null) { hit = ip; break; } }
    if (cur == null) return;
    var waits = new List<ManualResetEvent>();
    while (cur != null) {
      try {
        var rs = cur.S; rs.ReadTimeout = 95000;
        int b = rs.ReadByte();
        if (b != 1) { cur.C.Close(); break; }
        rs.ReadTimeout = __IDLE__; rs.WriteTimeout = __IDLE__;
        var rt = cur; cur = null;
        var lt = new TcpClient(); lt.Connect("127.0.0.1", dp);
        lt.NoDelay = true; lt.SendBufferSize = 524288; lt.ReceiveBufferSize = 524288;
        var ev = new ManualResetEvent(false); waits.Add(ev);
        Pipe(rt.C, rt.S, lt, ev);
        cur = Conn(hit, port, tok, pin, 1500);
      } catch { try { if (cur != null) cur.C.Close(); } catch {} break; }
    }
    foreach (var ev in waits) { ev.WaitOne(); }
  }
}
'@
Add-Type -TypeDefinition $code
[MjRev]::Run(@(__IPS__), __PORT__, '__TOK__', __DPORT__)
"""


def _spawn_win_rev_fallback(c, lan_ips, rev_port, rev_tok, direct_port):
    """兼容尚未重启更新到 v2.0.136 的旧版 Windows 工具箱 / 独立版 RustDesk：经后台 SSH 通道直接运行反向内网直连器。"""
    ips_ps = ",".join("'%s'" % ip.replace("'", "") for ip in lan_ips)
    inner = (
        _WIN_REV_CS_PS
        .replace("__IPS__", ips_ps)
        .replace("__PORT__", str(int(rev_port)))
        .replace("__IDLE__", str(REV_IDLE * 1000))
        .replace("__TOK__", rev_tok.replace("'", ""))
        .replace("__DPORT__", str(int(direct_port)))
    )
    script_b64 = base64.b64encode(inner.encode("utf-8-sig")).decode("ascii") + "\n"
    loader = (
        "$b = [Console]::In.ReadToEnd().Trim(); "
        "$f = Join-Path $env:TEMP ('mj_rev_' + $PID + '.ps1'); "
        "[IO.File]::WriteAllBytes($f, [Convert]::FromBase64String($b)); "
        "try { & $f } finally { Remove-Item $f -Force -ErrorAction SilentlyContinue }"
    )
    l_enc = base64.b64encode(loader.encode("utf-16-le")).decode("ascii")

    def _bg():
        chan = None
        try:
            chan = c.get_transport().open_session()
            chan.exec_command(_win_cmd(c, "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + l_enc))
            chan.sendall(script_b64.encode("ascii"))
            chan.shutdown_write()
            while not chan.exit_status_ready():
                while chan.recv_ready():
                    chan.recv(4096)
                while chan.recv_stderr_ready():
                    chan.recv_stderr(4096)
                time.sleep(0.2)
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            if chan is not None:
                try:
                    chan.close()
                except Exception:                            # noqa: BLE001
                    pass

    threading.Thread(target=_bg, daemon=True).start()


_VIA = {}                # alias -> (借道主机, 对方地址)：上次成功的那条先试
_NO_VIA = {}             # alias -> 什么时候再试：借不到的别每次都等


def _maybe_helpers(alias, h, ips):
    """不相干、但可能在同一内网里的主机。192.168.x 到处都有，借它们会连到别人那台；同一内网中的 10.x 地址可区分设备。"""
    return [(v, ip) for v in lanpath.helpers(alias, h.get("jump") or "")[:4] for ip in ips if ip.startswith("10.")]


def _desk_via(alias, bridge, lan_ips, port):
    """对方没能连回本机（部分 WiFi 常把同一网段的设备互相隔开）：我们拨对方的加密入口 port，拨不到就借一台两头都够得着的主机转过去，比公网快几十倍。
    先试 SSH 正在借的那台、它自己设的跳板，再试别的可能在同一内网里的主机。借道的主机看到的只是密文。"""
    from majing.core import rdesk
    if not port:
        return False
    h = next((x for x in list_hosts() if x["alias"] == alias), None) or {}
    ways = [_VIA[alias]] if alias in _VIA else []
    ways += [(a["via"], a["host"]) for a in h.get("addrs") or [] if a.get("via")]
    ips = [ip for ip in lan_ips or [] if ip and not ip.startswith(("127.", "169.254.", "198.18.", "198.19.", "172.17."))][:3]
    if h.get("jump"):
        ways += [(h["jump"], ip) for ip in ips]
    straight = [("", ip) for ip in rdesk.lan_dialable(ips, port)]
    if ways or time.time() >= _NO_VIA.get(alias, 0):
        ways += _maybe_helpers(alias, h, ips)
    ways = straight + list(dict.fromkeys(w for w in ways if w[0]))[:6]
    if not ways:
        return False
    got, lock, ev, left = [], threading.Lock(), threading.Event(), [len(ways)]

    def _try(via, ip):
        s = None
        try:
            s = lanpath.dial_back(exec_client(via), via, ip, int(port), idle=REV_IDLE) if via else socket.create_connection((ip, int(port)), 1.5)
            s = bridge.secure(s) if s is not None else None
        except Exception as e:                               # noqa: BLE001
            log.info("远程桌面%s到 %s 没成：%s", "借 %s " % via if via else "直接拨", alias, e)
        with lock:
            left[0] -= 1
            if bridge.ready_ev.is_set():                     # 对方自己连回来了（更近），或者别的已经借成
                ev.set()
            elif s is not None and not got and not bridge.closed and not ev.is_set():
                got.append((via, ip))
                bridge.add(s, ip)
                s = None
                ev.set()
            elif left[0] <= 0:
                ev.set()
        if s is not None:
            s.close()

    for w in ways:
        threading.Thread(target=_try, args=w, daemon=True).start()
    ev.wait(6)
    with lock:
        ev.set()
        if got:
            _VIA[alias] = got[0]
            log.info("远程桌面%s从内网加密连到 %s（%s:%s）", "借 %s " % got[0][0] if got[0][0] else "", alias, got[0][1], port)
            return True
    if bridge.ready_ev.is_set():
        return True
    _VIA.pop(alias, None)
    _NO_VIA[alias] = time.time() + 120
    return False


def _ssh_way(alias, bridge):
    """最后一招：SSH 本来就是从内网连着的（对方是系统自带的 sshd），在它里面转发到对方的桌面端口，同样是加密的。"""
    c = exec_client(alias)
    if not getattr(c, "tb_internal", False) or bridge.ready_ev.is_set():
        return False
    try:
        ch = c.get_transport().open_channel("direct-tcpip", ("127.0.0.1", DIRECT_PORT), ("127.0.0.1", 0), timeout=4)
    except Exception as e:                                   # noqa: BLE001
        log.info("%s 不让从 SSH 里转发桌面端口：%s", alias, e)
        return False
    bridge.put_ready(ch, getattr(c, "tb_ip", "") or "")
    log.info("远程桌面从 SSH 里转发到 %s", alias)
    return True


def _keep_bridge(alias, bridge, again, lan_ips, port):
    """画面开在原版窗口里：它掉线会自己重连，这时让对方也重新连回来（对方那头的备用连接只留一分半）。"""
    from majing.core import rdesk
    s = rdesk.viewer_session(alias)

    def redial():
        for i in range(2):
            try:
                again(exec_client(alias))
                break
            except Exception as e:                           # noqa: BLE001
                log.info("重新接 %s 的桌面，第 %d 次没成：%s", alias, i + 1, e)
                drop_exec(alias)                             # 断网后留下的旧连接，换一条再试
        _lan_way(alias, bridge, lan_ips, port)
    bridge.redial = redial
    if s is not None:
        bridge.watch(s)


def _lan_way(alias, bridge, lan_ips, port, wait=1.5):
    """内网的路，全都加密：等对方连回来；0.3 秒还没到就同时去拨对方、借别的主机转，谁先通用谁（以前先干等 1.5 秒，622 每次都白等）。
    port 是对方的加密入口，没有就是 0。"""
    if bridge.wait_ready(0.3):
        return True
    done = threading.Event()

    def _borrow():
        try:
            _desk_via(alias, bridge, lan_ips, port) or _ssh_way(alias, bridge)
        except Exception as e:                               # noqa: BLE001
            log.info("到 %s 的内网没走通：%s", alias, e)
        finally:
            done.set()
    threading.Thread(target=_borrow, daemon=True).start()
    end = time.time() + wait - 0.3
    while time.time() < end or not done.is_set():
        if bridge.wait_ready(0.05):
            return True
    return bridge.wait_ready(0)
