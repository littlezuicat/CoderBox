# -*- coding: utf-8 -*-
"""远程桌面：准备对方的远控组件、内网直连/反向桥、打开会话。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import getpass
import hashlib
import json
import logging
import os
import re
import secrets
import shlex
import socket
import subprocess
import sys
import threading
import time
import zlib

from majing.core import lanpath, linkwatch, myname
from majing.core.sshconf import _LOCK, list_hosts
from majing.core.sshconn import _run, _run_stdin, _win_cmd, detect_os, is_share_relay
from majing.core.sshpool import _EXEC, _POOL, _drop, _link_lost, drop_exec, err_text, exec_client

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


# 每台 Linux 主机这次运行里一直用同一个随机密码：它的 RustDesk 每次远控结束都重启，新下发的密码还没落盘就会被旧的盖掉，
# 每次都换的话，关了马上再开会报“密码错误”
_LINUX_PW = {}


_LINUX_SUDO = "S=''; [ \"$(id -u)\" = 0 ] || ! sudo -n true 2>/dev/null || S='sudo -n'; "


def _linux_rd_up():
    """对方的 RustDesk 没在跑就替他启动（主机重启过、开机自启被关掉时就是这样），起不来回 RD_STOPPED。
    只 start 不 enable：开机要不要自启是对方自己的设置。"""
    return (
        "if ! pgrep -f '[r]ustdesk --(service|server)' >/dev/null 2>&1; then "
        + _LINUX_SUDO +
        "$S systemctl --no-ask-password start rustdesk >/dev/null 2>&1 && "
        "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do pgrep -f '[r]ustdesk --server' >/dev/null 2>&1 && break; sleep 0.5; done; "
        "pgrep -f '[r]ustdesk --(service|server)' >/dev/null 2>&1 || { echo RD_STOPPED; exit 0; }; sleep 1; fi; "
    )


def _linux_set_pw(pw):
    """下发会话密码的命令。RustDesk 正在重启时设不进去，但退出码照样是 0，只能看它有没有说 Done。
    密码从标准输入交给 sudo 里面的 sh：直接写在 sudo 后面会被记进对方的系统日志。"""
    return (
        "PWOK=0; " + _LINUX_SUDO +
        "for i in 1 2 3 4 5; do O=$(echo %s | $S sh -c 'read -r P; rustdesk --password \"$P\"' 2>&1); "
        "case \"$O\" in *Done*) PWOK=1; break;; *rivilege*) break;; esac; sleep 0.4; done; "
    ) % pw


_ID_FIX = {}             # alias -> (对方报的旧 ID, 实际在用的 ID)


def _live_rd_id(c, alias, d):
    """对方报的 ID 刚被中控说“不在线”：旧版本工具箱会一直报换掉之前的 ID，直接去问它正在跑的被控程序。"""
    from majing.core import rdesk
    rid = str(d.get("rd_id") or "")
    if time.time() - rdesk._CORE_OFFLINE.get(alias, 0) < 120:
        rdesk._CORE_OFFLINE.pop(alias, None)
        home = "MajingRdeskAgent\\rd_home" if d.get("agent") else "MajingToolbox\\rustdesk_home"
        ps = ("$h=Join-Path $env:LOCALAPPDATA '%s'; $env:USERPROFILE=$h; $env:APPDATA=\"$h\\AppData\\Roaming\"; $env:LOCALAPPDATA=\"$h\\AppData\\Local\"; "
              "& \"$h\\AppData\\Local\\rustdesk\\rustdesk.exe\" --get-id | Out-String") % home
        try:
            _rc, out, _e = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps.encode("utf-16-le")).decode("ascii"), timeout=15)
            m = re.search(r"^\s*(\d{6,})\s*$", out or "", re.M)
            if m and m.group(1) != rid:
                log.warning("%s 报的远程桌面 ID %s 已经换成 %s", alias, rid, m.group(1))
                _ID_FIX[alias] = (rid, m.group(1))
        except Exception as e:                               # noqa: BLE001
            log.info("核对 %s 的远程桌面 ID 没成：%s", alias, e)
    old, new = _ID_FIX.get(alias) or ("", "")
    return new if new and old == rid else rid


_CALLER_AVATAR_CACHE = {"ts": 0.0, "url": "", "b64": "", "size": 0}
_WIN_AGENT_CACHE = {}  # alias -> {"port": int, "token": str, "ver": str, "hud": bool, "ts": float}


def warmup_remote_desktop():
    """后台静默预热网络路由、公网 IP、账号昵称与圆形头像缓存，让首次点击远程桌面零冷启动耗时。"""
    try:
        from majing.core import rdesk
        rdesk.resolve_server_ip()
        rdesk.network_probe()
        rdesk.detect_public_ip()
    except Exception:                                        # noqa: BLE001
        pass
    try:
        _name, av = _local_caller_identity()
        if av:
            _local_caller_avatar_rgb(av)
    except Exception:                                        # noqa: BLE001
        pass


def _http_post_via_ssh_tunnel(c, port, token, body_bytes, path="/prep", timeout=55.0):
    """经 Paramiko SSH direct-tcpip 隧道直连远端 127.0.0.1:<port> 轻量远控组件（零 PowerShell / cmd 进程启动）。"""
    tr = c.get_transport()
    if not tr or not tr.is_active():
        return None
    chan = None
    try:
        chan = tr.open_channel("direct-tcpip", ("127.0.0.1", int(port)), ("127.0.0.1", 0), timeout=4.0)
        chan.settimeout(timeout)
        hdr = (
            "POST %s HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "X-Majing-Token: %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n\r\n"
        ) % (path, int(port), token, len(body_bytes))
        chan.sendall(hdr.encode("ascii") + body_bytes)
        chunks = []
        while True:
            d = chan.recv(16384)
            if not d:
                break
            chunks.append(d)
        raw = b"".join(chunks)
        if b"\r\n\r\n" not in raw:
            return None
        head, body = raw.split(b"\r\n\r\n", 1)
        first = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
        if " 200 " not in first:
            return None
        obj = json.loads(body.decode("utf-8", "replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:                                        # noqa: BLE001
        return None
    finally:
        if chan is not None:
            try:
                chan.close()
            except Exception:                                # noqa: BLE001
                pass


def _try_win_agent_fast_prep(c, alias, body_bytes, want_ver):
    """Windows OpenSSH 极速通道：优先复用缓存的 (port, token) 走 direct-tcpip 直连 /prep；
    未命中时用极轻量 cmd.exe 一次读取 agent.json / rdesk_local.json 后走 direct-tcpip，完全跳过 ~1.5-2.5 秒的远端 PowerShell 冷启动。"""
    def _ver_ok(ver, hud_ok):
        if ver and (ver == want_ver or not want_ver):
            return True
        return bool(hud_ok and not ver)

    ent = _WIN_AGENT_CACHE.get(alias)
    if ent and _ver_ok(ent.get("ver") or "", ent.get("hud")):
        res = _http_post_via_ssh_tunnel(c, ent["port"], ent["token"], body_bytes, timeout=25.0)
        if isinstance(res, dict) and (res.get("ok") or res.get("loopback")):
            return res
        _WIN_AGENT_CACHE.pop(alias, None)

    cmd = (
        'echo ===AJ=== & '
        'if exist "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json" (type "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json") & '
        'echo. & echo ===TP=== & '
        'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json" (type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json")'
    )
    try:
        rc, out, _ = _run(c, cmd, timeout=8)
    except Exception:                                        # noqa: BLE001
        return None
    txt = out or ""
    sections = []
    if "===AJ===" in txt and "===TP===" in txt:
        p1 = txt.split("===AJ===", 1)[1]
        aj_part, tp_part = p1.split("===TP===", 1)
        sections = [aj_part.strip(), tp_part.strip()]
    else:
        sections = [txt.strip()]

    for sec in sections:
        m = re.search(r"\{.*\}", sec, re.S)
        if not m:
            continue
        try:
            j = json.loads(m.group(0))
        except Exception:                                    # noqa: BLE001
            continue
        if not isinstance(j, dict):
            continue
        port = int(j.get("port") or 0)
        tok = str(j.get("token") or "").strip()
        ver = str(j.get("version") or "").strip()
        hud_ok = bool(j.get("hud") is True)
        if not (port > 0 and tok and _ver_ok(ver, hud_ok)):
            continue
        res = _http_post_via_ssh_tunnel(c, port, tok, body_bytes, timeout=25.0)
        if isinstance(res, dict) and res.get("loopback"):
            return res
        if isinstance(res, dict) and res.get("ok"):
            _WIN_AGENT_CACHE[alias] = {"port": port, "token": tok, "ver": ver, "hud": hud_ok, "ts": time.time()}
            return res
    return None


def _check_remote_loopback_file(c, os_name, my_ident):
    """快速读取远端主机的 rdesk_outbound.json，判断远端主机当前是否正在远程控制本机（防止经过独立 Agent 或 OpenSSH 绕过回环拦截）。"""
    from majing.core import rdesk
    try:
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            cmd = (
                'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json" ('
                'type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_outbound.json"'
                ')'
            )
            _rc, out, _er = _run(c, cmd, timeout=4)
        elif os_name == "Darwin":
            cmd = 'P="$HOME/Library/Application Support/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        else:
            cmd = 'P="$HOME/.local/share/MajingToolbox/rdesk_outbound.json"; [ -f "$P" ] && cat "$P"'
            _rc, out, _er = _run(c, cmd, timeout=4)
        raw = (out or "").strip()
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        doc = json.loads(m.group(0))
        return rdesk.check_remote_outbound_doc(doc, my_ident=my_ident)
    except Exception:                                        # noqa: BLE001
        return None


def _write_remote_win_incoming(c, my_ident, chain):
    """给走独立 Agent 的 Windows 被控端同步写入 rdesk_incoming.json（用于被控端打开工具箱时立刻识别上游控制链）。"""
    try:
        payload = json.dumps({
            "chain": list(chain or []),
            "lan_ips": list(my_ident.get("lan_ips") or []),
            "rd_ids": [my_ident["rd_id"]] if my_ident.get("rd_id") else [],
            "hostnames": [my_ident["hostname"]] if my_ident.get("hostname") else [],
            "ts": time.time(),
        }, separators=(",", ":"))
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        ps = (
            "$d = Join-Path $env:LOCALAPPDATA 'MajingToolbox'; "
            "New-Item -ItemType Directory -Force -Path $d | Out-Null; "
            "$b = [System.Convert]::FromBase64String('%s'); "
            "[IO.File]::WriteAllBytes((Join-Path $d 'rdesk_incoming.json'), $b)"
        ) % b64
        enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, timeout=6)
    except Exception:                                        # noqa: BLE001
        pass


def _local_caller_identity():
    """本机显示给别人看的名字，供被控端右下角控制悬浮栏展示。返回 (名字, 头像)，头像现在总是空的（用首字母）。"""
    return myname.get(), ""


def _launch_linux_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 Linux X11 桌面后台拉起码境控制悬浮栏并隐藏 RustDesk 原生 --cm 弹窗（零额外安装包、不阻塞连接启动）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = _local_caller_avatar_rgb(caller_avatar)
        payload = json.dumps({
            "ver": rdesk_hud.LINUX_HUD_VER,
            "info": {
                "name": str(caller_name or "码境用户").strip() or "码境用户",
                "avatar_rgb": av_b64,
                "avatar_size": av_sz,
                "brand_logo_png": rdesk_hud.brand_logo_png_b64(),
                "ts": time.time(),
            },
            "script": rdesk_hud.LINUX_HUD_SCRIPT,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        boot = (
            "import json,os,signal,subprocess,sys; "
            "d=json.loads(sys.stdin.read()); "
            "cd=os.path.join(os.path.expanduser('~'),'.cache'); os.makedirs(cd,exist_ok=True); "
            "ip=os.path.join(cd,'majing_rdesk_hud.json'); sp=os.path.join(cd,'majing_rdesk_hud.py'); pp=os.path.join(cd,'majing_rdesk_hud.pid'); "
            "tp=ip+'.tmp'; open(tp,'w',encoding='utf-8').write(json.dumps(d['info'],ensure_ascii=False)); os.replace(tp,ip); "
            "tag='# MAJING_LINUX_HUD_VER='+str(d['ver']); "
            "need_write=(not os.path.isfile(sp)) or (tag not in open(sp,encoding='utf-8',errors='ignore').read(256)); "
            "need_write and open(sp,'w',encoding='utf-8').write(d['script']); "
            "alive=False\n"
            "if os.path.isfile(pp) and not need_write:\n"
            "  try:\n"
            "    pid=int(open(pp).read().strip()); os.kill(pid,0); alive=True\n"
            "  except Exception: pass\n"
            "if not alive:\n"
            "  subprocess.Popen(['python3',sp],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\n"
        )
        _run_stdin(c, "python3 -c " + shlex.quote(boot), payload, timeout=10)
    except Exception:                                        # noqa: BLE001
        pass


def _launch_mac_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 macOS 图形会话后台拉起码境原生 Cocoa 悬浮控制栏并隐藏 RustDesk 原生 --cm 弹窗（纯系统自带 sh + base64 + osascript，无需 Xcode/Python）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = _local_caller_avatar_rgb(caller_avatar)
        bmp_b64 = ""
        if av_b64 and av_sz > 0:
            try:
                bmp = rdesk_hud.rgb_to_bmp_bytes(base64.b64decode(av_b64), av_sz)
                if bmp:
                    bmp_b64 = base64.b64encode(bmp).decode("ascii")
            except Exception:                                # noqa: BLE001
                bmp_b64 = ""
        brand_b64 = rdesk_hud.brand_logo_png_b64()
        info_b64 = base64.b64encode(json.dumps({
            "name": str(caller_name or "码境用户").strip() or "码境用户",
            "ts": time.time(),
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")
        script_b64 = base64.b64encode(rdesk_hud.MAC_HUD_SCRIPT.encode("utf-8")).decode("ascii")
        tag = "// MAJING_MAC_HUD_VER=" + str(rdesk_hud.MAC_HUD_VER)
        sh = (
            "set -e; "
            "CD=\"$HOME/.cache\"; /bin/mkdir -p \"$CD\"; "
            "IP=\"$CD/majing_rdesk_hud.json\"; BP=\"$CD/majing_rdesk_hud.bmp\"; BRP=\"$CD/majing_rdesk_brand.png\"; SP=\"$CD/majing_rdesk_hud.js\"; PP=\"$CD/majing_rdesk_hud.pid\"; "
            "printf '%s' %s | /usr/bin/base64 -D > \"$IP.tmp\" && /bin/mv -f \"$IP.tmp\" \"$IP\"; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BP.tmp\" && /bin/mv -f \"$BP.tmp\" \"$BP\"; fi; "
            "if [ -n %s ]; then printf '%s' %s | /usr/bin/base64 -D > \"$BRP.tmp\" && /bin/mv -f \"$BRP.tmp\" \"$BRP\"; fi; "
            "NEED=1; if [ -f \"$SP\" ] && /usr/bin/grep -qF %s \"$SP\" 2>/dev/null; then NEED=0; fi; "
            "if [ \"$NEED\" = \"1\" ]; then printf '%s' %s | /usr/bin/base64 -D > \"$SP.tmp\" && /bin/mv -f \"$SP.tmp\" \"$SP\"; fi; "
            "ALIVE=0; if [ \"$NEED\" = \"0\" ] && [ -f \"$PP\" ]; then PID=$(/bin/cat \"$PP\" 2>/dev/null || true); [ -n \"$PID\" ] && /bin/kill -0 \"$PID\" 2>/dev/null && ALIVE=1; fi; "
            "if [ \"$ALIVE\" = \"0\" ]; then "
            "  UIDN=$(/usr/bin/id -u); "
            "  if /bin/launchctl print \"gui/$UIDN\" >/dev/null 2>&1; then "
            "    /usr/bin/nohup /bin/launchctl asuser \"$UIDN\" /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  else "
            "    /usr/bin/nohup /usr/bin/osascript -l JavaScript \"$SP\" </dev/null >/dev/null 2>&1 & "
            "  fi; "
            "fi"
        ) % (
            shlex.quote(info_b64),
            shlex.quote(bmp_b64), shlex.quote(bmp_b64),
            shlex.quote(brand_b64), shlex.quote(brand_b64),
            shlex.quote(tag),
            shlex.quote(script_b64),
        )
        _run_stdin(c, "/bin/sh -s", sh.encode("utf-8"), timeout=10)
    except Exception:                                        # noqa: BLE001
        pass


def _local_caller_avatar_rgb(avatar_url, size=0):
    """预先在本机下载并渲染圆形抗锯齿头像（默认 128×128 RGB24，约 48 KB，被控端按自己的缩放下采样才清晰），
    随 /prep 直接发给远端轻量组件，即使远端断网也能显示真实头像。"""
    url = str(avatar_url or "").strip()
    if not url:
        return "", 0
    from majing.core import rdesk_hud
    size = int(size or rdesk_hud.AVATAR_SEND_SIZE)
    now = time.time()
    if (_CALLER_AVATAR_CACHE["url"] == url and _CALLER_AVATAR_CACHE.get("want") == size
            and now - _CALLER_AVATAR_CACHE["ts"] < 1800.0):
        return _CALLER_AVATAR_CACHE["b64"], _CALLER_AVATAR_CACHE["size"]
    try:
        from majing.core import rdesk_hud
        raw = rdesk_hud.fetch_avatar_bytes(url)
        if raw:
            rgb = rdesk_hud.build_circle_rgb(raw, size=size)
            if rgb:
                b64 = base64.b64encode(rgb).decode("ascii")
                _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": b64, "size": size, "want": size})
                return b64, size
    except Exception:                                        # noqa: BLE001
        pass
    _CALLER_AVATAR_CACHE.update({"ts": now, "url": url, "b64": "", "size": 0, "want": size})
    return "", 0


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(262144)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def _win_to_sftp_path(sftp, win_path):
    p = str(win_path).replace("\\", "/")
    home = ""
    try:
        home = sftp.normalize(".") or ""
    except Exception:                                        # noqa: BLE001
        pass
    if home.startswith("/") and len(p) >= 2 and p[1] == ":" and not p.startswith("/"):
        return "/" + p
    return p


def _sftp_put_fast(sftp, local_path, remote_path, on_chunk=None):
    """高速管道化 SFTP 上传（128 KB 块 + set_pipelined，局域网实测 40–100 MB/s）。"""
    total = os.path.getsize(local_path)
    sent = 0
    last_t = 0.0
    with open(local_path, "rb") as src, sftp.open(remote_path, "wb") as dst:
        dst.set_pipelined(True)
        while True:
            buf = src.read(131072)
            if not buf:
                break
            dst.write(buf)
            sent += len(buf)
            now = time.time()
            if on_chunk and (now - last_t >= 0.25 or sent >= total):
                last_t = now
                on_chunk(sent, total)
    got = sftp.stat(remote_path).st_size or 0
    if got != sent:                                          # 管道写入时服务器报错（磁盘满）不会抛异常，要自己核对
        raise OSError("只传过去 %d / %d 字节，对方磁盘可能满了。" % (got, sent))


def _deploy_win_agent(c, alias, emit):
    """在远程 Windows 主机上部署/静默热更新「码境轻量远控组件」（majing_rdesk_core.exe --agent + 隔离远控内核），
    无需安装完整 75 MB 码境工具箱，全离线 SFTP 推送并复用已有远控内核缓存，启动后自动在右下角展示码境控制浮窗。"""
    from majing.core import rdesk

    core_local = rdesk.embedded_core_exe()
    if not core_local or not os.path.isfile(core_local):
        return {"ok": False, "error": "本机未找到码境轻量远控核心（majing_rdesk_core.exe）"}
    rd_local = rdesk.bundled_installer()
    core_sha = _file_sha256(core_local)
    rd_sha = _file_sha256(rd_local) if (rd_local and os.path.isfile(rd_local)) else ""

    emit(6, "正在检查 %s 远控组件状态…" % alias)
    ps_probe = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
        "New-Item -ItemType Directory -Force -Path $dir | Out-Null; "
        "$core = Join-Path $dir 'majing_rdesk_core.exe'; "
        "$coreSha = ''; if (Test-Path $core) { try { $coreSha = (Get-FileHash $core -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "$rdHomeExe = Join-Path $dir 'rd_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$rdHomeVer = Join-Path $dir 'rd_home\\.rdesk_ver'; "
        "$hasUnpacked = (Test-Path $rdHomeExe) -and (Test-Path $rdHomeVer) -and ((Get-Content $rdHomeVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5'); "
        "$tbRdExe = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$tbRdVer = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\.rdesk_ver'; "
        "$hasTbCache = (Test-Path $tbRdExe) -and (( -not (Test-Path $tbRdVer) ) -or ((Get-Content $tbRdVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5')); "
        "$rdInst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
        "$rdInstSha = ''; if (Test-Path $rdInst) { try { $rdInstSha = (Get-FileHash $rdInst -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "@{ dir = $dir; core_sha = $coreSha; has_unpacked = $hasUnpacked; has_tb_cache = $hasTbCache; rd_inst_sha = $rdInstSha } | ConvertTo-Json -Compress"
    )
    enc_p = base64.b64encode(ps_probe.encode("utf-16-le")).decode("ascii")
    _rc, out_p, err_p = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc_p, timeout=20)
    m_p = re.search(r"\{.*\}", (out_p or "").strip(), re.S)
    if not m_p:
        return {"ok": False, "error": "检查远端目录失败：%s" % ((err_p or out_p or "无响应").strip()[:160])}
    try:
        st = json.loads(m_p.group(0))
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "error": "解析远端状态失败：%s" % e}

    rem_dir = str(st.get("dir") or "").strip()
    if not rem_dir:
        return {"ok": False, "error": "无法获取远端用户目录"}
    need_core = (str(st.get("core_sha") or "").lower() != core_sha)
    has_unpacked = bool(st.get("has_unpacked"))
    has_tb_cache = bool(st.get("has_tb_cache"))
    need_rd_upload = (not has_unpacked) and (not has_tb_cache) and (not rd_sha or str(st.get("rd_inst_sha") or "").lower() != rd_sha)

    if need_rd_upload and (not rd_local or not os.path.isfile(rd_local)):
        return {"ok": False, "error": "本机未找到内置远控内核（%s）" % rdesk.RUSTDESK_BIN_NAME}

    if need_core or need_rd_upload:
        try:
            sftp = c.open_sftp()
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "无法通过 SFTP 传输远控组件：%s" % e}
        try:
            if need_core:
                # 若旧版代理正在运行，先优雅退出以免锁定 exe 文件
                ps_stop_old = (
                    "$aj = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\agent.json'; "
                    "if (Test-Path $aj) { try { $j = Get-Content $aj -Raw | ConvertFrom-Json; "
                    "Invoke-RestMethod -Uri ('http://127.0.0.1:' + $j.port + '/shutdown') -Method Post -Headers @{ 'X-Majing-Token' = $j.token } -TimeoutSec 2 | Out-Null } catch {} }; "
                    "Get-Process -Name 'majing_rdesk_core' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; "
                    "Start-Sleep -Milliseconds 300"
                )
                _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_stop_old.encode("utf-16-le")).decode("ascii"), timeout=10)

                p_end = 38 if need_rd_upload else 72
                emit(12, "正在部署码境轻量远控核心…")
                core_part_win = rem_dir + "\\majing_rdesk_core.exe.part"
                core_part_sftp = _win_to_sftp_path(sftp, core_part_win)

                def _cb_core(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(12 + (p_end - 12) * frac)
                    emit(pct, "正在传输码境轻量远控核心（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, core_local, core_part_sftp, on_chunk=_cb_core)
                ps_mv_core = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'majing_rdesk_core.exe.part') (Join-Path $dir 'majing_rdesk_core.exe')"
                )
                rc_mv, _, err_mv = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_core.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv != 0:
                    return {"ok": False, "error": "替换远端远控核心失败：%s" % (err_mv.strip()[:160] or rc_mv)}

            if need_rd_upload:
                emit(40, "正在推送隔离远控内核（离线可用）…")
                rd_part_win = rem_dir + "\\rustdesk-1.5.5-x86_64.exe.part"
                rd_part_sftp = _win_to_sftp_path(sftp, rd_part_win)

                def _cb_rd(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(40 + 38 * frac)
                    emit(pct, "正在推送隔离远控内核（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, rd_local, rd_part_sftp, on_chunk=_cb_rd)
                ps_mv_rd = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe.part') (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe')"
                )
                rc_mv2, _, err_mv2 = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_rd.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv2 != 0:
                    return {"ok": False, "error": "保存远控内核失败：%s" % (err_mv2.strip()[:160] or rc_mv2)}
            elif not has_unpacked and has_tb_cache:
                emit(75, "检测到远端已有远控内核缓存，零传输直接复用…")
        finally:
            try:
                sftp.close()
            except Exception:                                # noqa: BLE001
                pass

    # 若 rd_home 尚未解压，直接本地复用缓存或自解压到隔离目录（一次完成，后续秒连）
    if not has_unpacked:
        emit(80, "正在初始化隔离远控环境…")
        ps_unpack = (
            "$ErrorActionPreference = 'Stop'; "
            "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
            "$rdHome = Join-Path $dir 'rd_home'; "
            "$rdDstDir = Join-Path $rdHome 'AppData\\Local\\rustdesk'; "
            "$rdDstExe = Join-Path $rdDstDir 'rustdesk.exe'; "
            "$marker = Join-Path $rdHome '.rdesk_ver'; "
            "$tbSrcDir = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk'; "
            "New-Item -ItemType Directory -Force -Path (Join-Path $rdHome 'AppData\\Roaming\\RustDesk\\config') | Out-Null; "
            "New-Item -ItemType Directory -Force -Path $rdDstDir | Out-Null; "
            "if (Test-Path (Join-Path $tbSrcDir 'rustdesk.exe')) { "
            "  Copy-Item -Path (Join-Path $tbSrcDir '*') -Destination $rdDstDir -Recurse -Force "
            "} else { "
            "  $inst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
            "  $env:USERPROFILE = $rdHome; $env:APPDATA = Join-Path $rdHome 'AppData\\Roaming'; $env:LOCALAPPDATA = Join-Path $rdHome 'AppData\\Local'; "
            "  & $inst --get-id *> $null; "
            "  if (-not (Test-Path $rdDstExe)) { Copy-Item -Force $inst $rdDstExe } "
            "} "
            "[IO.File]::WriteAllText($marker, '1.5.5', [Text.Encoding]::ASCII)"
        )
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_unpack.encode("utf-16-le")).decode("ascii"), timeout=50)

    # 通过一次性 InteractiveToken 计划任务 + UTF-16LE VBS 静默启动 --agent（0 黑窗闪烁、不留桌面快捷方式）
    emit(88, "正在目标桌面会话启动码境轻量远控组件…")
    ps_launch = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'
$exe = Join-Path $dir 'majing_rdesk_core.exe'
$vbs = Join-Path $dir 'launch_agent.vbs'
$aj  = Join-Path $dir 'agent.json'
Remove-Item $aj -Force -ErrorAction SilentlyContinue
$q = [char]34
$vbsBody = 'CreateObject(' + $q + 'WScript.Shell' + $q + ').Run ' + $q + $q + $q + $exe + $q + $q + ' --agent' + $q + ', 0, False'
[IO.File]::WriteAllText($vbs, $vbsBody, [Text.Encoding]::Unicode)
$taskName = 'MajingRdeskAgentLaunch'
$escVbs = [System.Security.SecurityElement]::Escape($vbs)
$escDir = [System.Security.SecurityElement]::Escape($dir)
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowStartOnDemand>true</AllowStartOnDemand>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//B //Nologo "$escVbs"</Arguments>
      <WorkingDirectory>$escDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
$xmlFile = Join-Path $env:TEMP 'mj_agent_launch.xml'
[IO.File]::WriteAllText($xmlFile, $xml, [Text.Encoding]::Unicode)
schtasks.exe /Create /TN $taskName /XML $xmlFile /F | Out-Null
schtasks.exe /Run /TN $taskName | Out-Null
Start-Sleep -Milliseconds 400
schtasks.exe /Delete /TN $taskName /F | Out-Null
Remove-Item $xmlFile -Force -ErrorAction SilentlyContinue

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 350
  if (Test-Path $aj) {
    try {
      $j = Get-Content $aj -Raw | ConvertFrom-Json
      if ($j.port -and $j.token) {
        $tc = New-Object System.Net.Sockets.TcpClient
        $ar = $tc.BeginConnect('127.0.0.1', [int]$j.port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(350, $false)) {
          $tc.EndConnect($ar); $tc.Close(); $ready = $true; break
        }
        $tc.Close()
      }
    } catch {}
  }
}
if ($ready) { Write-Output 'AGENT_OK' } else { Write-Output 'AGENT_TIMEOUT' }
"""
    rc_l, out_l, err_l = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_launch.encode("utf-16-le")).decode("ascii"), timeout=30)
    if "AGENT_OK" not in (out_l or ""):
        return {
            "ok": False,
            "error": "组件已部署，但目标主机当前没有已登录的交互桌面会话（或启动超时），请在对方电脑登录后重试。" + ((" (%s)" % err_l.strip()[:120]) if err_l.strip() else ""),
        }
    emit(94, "码境轻量远控组件已就绪")
    _WIN_AGENT_CACHE.pop(alias, None)
    return {"ok": True}


def open_remote_desktop(alias, force_relay=False, on_progress=None, _allow_auto_wake=True, reconnect=False, _again=True):
    """通过已连接/已授权的 SSH 主机一键拉起内置远程桌面：
    · 自动尝试双向内网直连（含跨路由器反向内网桥，60+ Mbps / 2-3ms，0 消耗 jing 带宽），不通时无缝回退公网 P2P / jing 中转。
    · 若对端是运行码境工具箱共享通道的电脑：直接触发 __MAJING_RDESK_PREP__ 拿到隔离 ID + 临时会话密码 + 内网/公网 IP，零二次密码直连。
    · 若对端是经 Windows OpenSSH 连入的局域网 Windows 主机（如 622）：通过运行在桌面会话（Session 1）的码境工具箱本地回环桥拉起便携宿主。
    · 若对端是装有 RustDesk 的 Linux 主机（如 worker）：自动读取其 RustDesk ID + 局域网/公网 IP 并经 SSH 注入一次性随机密码拉起内置客户端。
    """
    from majing.core import rdesk, sshserver

    def _prog(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    def _run_ticked(fn, start_pct, max_pct, first_msg, wait_msg):
        """执行可能较慢的对端初始化步骤（如首次连接解压 RustDesk 15~30 秒），每 2 秒平滑推进进度并展示等待提示。"""
        _prog(start_pct, first_msg)
        done = threading.Event()
        t0 = time.time()

        def _tick():
            cur = start_pct
            while not done.wait(2.0):
                el = int(time.time() - t0)
                if cur < max_pct:
                    cur = min(max_pct, cur + max(1, (max_pct - cur) // 5))
                if el >= 3:
                    _prog(cur, "%s（已等待 %d 秒）…" % (wait_msg, el))
                else:
                    _prog(cur, first_msg)

        threading.Thread(target=_tick, daemon=True).start()
        try:
            return fn()
        finally:
            done.set()

    _prog(8, "正在准备本机网络通道…")
    my_ident = rdesk.local_identity()
    my_chain = rdesk.outgoing_control_chain()
    # 0) 发起远控前本地预检：禁止远程桌面控制本机自己，或反控正在控制本机桌面的上游主机（SSH 仍完全不受影响）
    try:
        _hobj = next((x for x in list_hosts() if x["alias"] == alias), None)
        _pre_addrs = (_hobj.get("addrs") or [{"host": _hobj.get("host"), "port": _hobj.get("port")}]) if _hobj else []
        _pre_addrs = [a for a in _pre_addrs if not rdesk.forwarded_loopback(a, _hobj.get("jump"))]
        _pre_meta = {}
        try:
            if _hobj and is_share_relay(_hobj.get("host"), _hobj.get("port")):
                _pre_meta["machine_id"] = _hobj.get("user") or ""
        except Exception:                                    # noqa: BLE001
            pass
        _lb_pre = rdesk.check_outbound_loopback(target_addrs=_pre_addrs, target_meta=_pre_meta)
        if _lb_pre is not None:
            return _lb_pre
    except Exception:                                        # noqa: BLE001
        pass
    # 公网 IP 优先读内存缓存，冷启动时放到后台并行探测，避免拖慢内网直连启动
    my_pub = rdesk._PUB_CACHE.get("ip") or ""
    if not my_pub or (time.time() - rdesk._PUB_CACHE.get("ts", 0.0)) >= 300.0:
        threading.Thread(target=rdesk.detect_public_ip, daemon=True).start()
    my_lan_ips = [ip for ip in sshserver.local_ips() if not ip.startswith(("127.", "169.254.", "198.18.", "198.19."))][:4]
    bridge = None
    used_bridge = False
    if not force_relay and my_lan_ips:
        try:
            bridge = rdesk.start_rev_bridge()
        except Exception:                                    # noqa: BLE001
            bridge = None

    try:
        caller_name, caller_avatar = _local_caller_identity()
        c = None
        code, out, err = -1, "", ""
        is_openssh = False
        for attempt in range(2):
            try:
                _prog(16, "正在通过 SSH 连接 %s…" % alias)
                if reconnect and attempt == 0:
                    # 掉线重连时先探测复用连接是否仍存活，避免半开死连接卡死重连周期
                    with _LOCK:
                        _cur_c = (_POOL.get(alias) or (None,))[0] or _EXEC.get(alias)
                    if _cur_c is not None:
                        try:
                            _tr = _cur_c.get_transport()
                            if not linkwatch.alive(_tr):     # 要等到回音才算；只管发的话，开着代理时死连接也发得出去
                                raise EOFError("ssh transport inactive")
                        except Exception:                    # noqa: BLE001
                            drop_exec(alias)
                            _drop(alias)
                            _WIN_AGENT_CACHE.pop(alias, None)
                c = exec_client(alias)
                tr = c.get_transport()
                rver = str(getattr(tr, "remote_version", "") or "").lower() if tr else ""
                is_openssh = ("openssh" in rver) or ("dropbear" in rver)
                if not is_openssh:
                    my_pub = rdesk._PUB_CACHE.get("ip") or my_pub
                    prep_arg = json.dumps({
                        "caller_ip": my_pub,
                        "caller_lan_ips": my_lan_ips if bridge else [],
                        "rev_port": bridge.lan_port if bridge else 0,
                        "rev_token": bridge.token if bridge else "",
                        "caller_name": caller_name,
                        "caller_avatar": caller_avatar,
                        "caller_machine_id": my_ident["machine_id"],
                        "caller_chain": my_chain,
                        "caller_rd_id": my_ident["rd_id"],
                        "caller_hostname": my_ident["hostname"],
                    }, separators=(",", ":"))
                    cmd = "__MAJING_RDESK_PREP__ " + prep_arg
                    code, out, err = _run_ticked(
                        lambda: _run(c, cmd, timeout=(18 if reconnect else 55)),
                        24, 64,
                        "正在通知 %s 启动远程桌面…" % alias,
                        "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
                    )
                break
            except Exception as e:                           # noqa: BLE001
                drop_exec(alias)
                _drop(alias)
                _WIN_AGENT_CACHE.pop(alias, None)
                if attempt == 1:
                    return {"ok": False, "error": "连不上主机“%s”：%s" % (alias, e)}

        # 1) 优先走码境工具箱内置协议（被控端 ShareServer._exec 直接拦截）
        raw = (out or "").strip()
        if raw.startswith("{"):
            try:
                d = json.loads(raw)
            except Exception:                                # noqa: BLE001
                d = None
            if isinstance(d, dict):
                if not d.get("ok"):
                    return {"ok": False, **({"loopback": True} if d.get("loopback") else {}), "error": d.get("error") or "对端远程桌面未能就绪。"}
                _lb_post = rdesk.check_outbound_loopback(target_meta=d)
                if _lb_post is not None:
                    return _lb_post
                rev_target, rev_peer = "", ""
                if bridge and d.get("rev_started"):
                    _prog(70, "正在探测内网直连 / P2P 通道…")
                if bridge and _lan_way(alias, bridge, d.get("lan_ips"), d.get("enc_port"), 1.5 if d.get("rev_started") else 0.3):
                    rev_target, rev_peer = bridge.target, bridge.peer_ip
                r = rdesk.connect_peer(
                    d.get("rd_id", "") if rev_target else _live_rd_id(c, alias, d),
                    d.get("rd_pw", ""),
                    lan_ips=d.get("lan_ips") or [],
                    public_ip=d.get("public_ip") or "",
                    force_relay=bool(force_relay),
                    rev_target=rev_target,
                    rev_peer_ip=rev_peer,
                    on_progress=_prog,
                    session_key=alias,
                    target_meta={"alias": alias, "machine_id": d.get("machine_id") or "", "rd_id": d.get("rd_id") or "", "lan_ips": d.get("lan_ips") or [], "public_ip": d.get("public_ip") or "", "hostname": d.get("hostname") or ""},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                    _keep_bridge(alias, bridge, lambda c2: _run(c2, cmd, timeout=20), d.get("lan_ips"), d.get("enc_port"))
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                share_mode = str(d.get("auth_mode") or "")
                if bridge and not d.get("enc_port") and any(rdesk.near(a, b) for a in my_lan_ips for b in d.get("lan_ips") or []):
                    r["note"] = "对方的工具箱是旧版，内网那条路不加密，这次改走公网；对方更新后会恢复内网速度。"
                return {**r, "alias": alias, "kind": "toolbox", "desk_users": d.get("desk_users") or [], "desk_swap": int(d.get("desk_swap") or 0), **({"share_mode": share_mode, "temp_share": (share_mode == "temp")} if share_mode else {})}

        # 2) Windows OpenSSH 主机（兼容 cmd.exe / PowerShell / Git Bash）：
        #    优先走码境轻量远控组件（MajingRdeskAgent）或已带浮窗的最新完整工具箱；
        #    先经 SSH direct-tcpip 直连本地回环口（零 PowerShell 冷启动，~0.2s），不通或未安装时回落 PowerShell 检测并自动唤醒/热更新。
        os_name = detect_os(c)
        _lb_rem = _check_remote_loopback_file(c, os_name, my_ident)
        if _lb_rem is not None:
            return _lb_rem
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            av_rgb_b64, av_rgb_sz = _local_caller_avatar_rgb(caller_avatar)
            srv_ip_now = rdesk.resolve_server_ip()
            my_pub = rdesk._PUB_CACHE.get("ip") or my_pub
            body_json = json.dumps({
                "caller_ip": my_pub,
                "caller_lan_ips": my_lan_ips if bridge else [],
                "rev_port": bridge.lan_port if bridge else 0,
                "rev_token": bridge.token if bridge else "",
                "caller_name": caller_name,
                "caller_avatar": caller_avatar,
                "caller_avatar_rgb": av_rgb_b64,
                "caller_avatar_size": av_rgb_sz,
                "caller_machine_id": my_ident["machine_id"],
                "caller_chain": my_chain,
                "caller_rd_id": my_ident["rd_id"],
                "caller_hostname": my_ident["hostname"],
                "server_ip": srv_ip_now,
                "server_key": rdesk.SERVER_KEY,
            }, separators=(",", ":"))
            body_bytes = body_json.encode("utf-8")
            want_ver = rdesk.AGENT_VERSION if sys.platform == "win32" else ""      # Mac / Linux 主控没法给它换新，旧的也用（内网加密由 PowerShell 那份补上）
            dw = _run_ticked(
                lambda: _try_win_agent_fast_prep(c, alias, body_bytes, want_ver),
                32, 62,
                "正在通知 %s 启动远程桌面…" % alias,
                "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
            )
            if dw is None:
                ps_rpc = (
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "$bodyStr = [Console]::In.ReadToEnd(); "
                    "$bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($bodyStr); "
                    "$wantVer = '%s'; "
                    "$aj = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\agent.json'; "
                    "if (Test-Path $aj) { "
                    "  try { "
                    "    $j = Get-Content $aj -Raw | ConvertFrom-Json; "
                    "    if (([string]$j.version -eq $wantVer -or -not $wantVer) -and $j.port -and $j.token) { "
                    "      $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $j.port + '/prep') -Method Post "
                    "        -Headers @{ 'X-Majing-Token' = $j.token } -ContentType 'application/json; charset=utf-8' -Body $bodyBytes -TimeoutSec 55; "
                    "      $r | ConvertTo-Json -Compress; exit 0 "
                    "    } "
                    "  } catch {} "
                    "} "
                    "$tp = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rdesk_local.json'; "
                    "if (Test-Path $tp) { "
                    "  try { "
                    "    $tj = Get-Content $tp -Raw | ConvertFrom-Json; "
                    "    if ($tj.hud -eq $true -and $tj.port -and $tj.token) { "
                    "      $r = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $tj.port + '/prep') -Method Post "
                    "        -Headers @{ 'X-Majing-Token' = $tj.token } -ContentType 'application/json; charset=utf-8' -Body $bodyBytes -TimeoutSec 55; "
                    "      $r | ConvertTo-Json -Compress; exit 0 "
                    "    } "
                    "  } catch {} "
                    "} "
                    "$agExe = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\majing_rdesk_core.exe'; "
                    "$hasAg = Test-Path $agExe; "
                    "$tb = Join-Path $env:LOCALAPPDATA 'Programs\\ClaudeToolbox'; "
                    "try { $loc = (Get-ItemProperty 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\ClaudeToolbox' -ErrorAction Stop).InstallLocation; if ($loc) { $tb = $loc } } catch {} "
                    "$hasTb = Test-Path (Join-Path $tb 'ClaudeToolbox.exe'); "
                    "@{ ok = $false; need_setup = $true; agent_installed = $hasAg; toolbox_installed = $hasTb } | ConvertTo-Json -Compress"
                ) % want_ver
                enc = base64.b64encode(ps_rpc.encode("utf-16-le")).decode("ascii")
                _cr, out_r, _er = _run_ticked(
                    lambda: _run_stdin(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, body_bytes, timeout=(18 if reconnect else 62)),
                    36, 64,
                    "正在 %s 上检查并启动远程桌面…" % alias,
                    "正在 %s 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
                )
                raw_r = (out_r or "").strip()
                m_json = re.search(r"\{.*\}", raw_r, re.S)
                if m_json:
                    try:
                        dw = json.loads(m_json.group(0))
                    except Exception:                        # noqa: BLE001
                        dw = None
            if isinstance(dw, dict) and dw.get("loopback"):
                return {"ok": False, "loopback": True, "error": dw.get("error") or "不允许回环远程桌面控制（SSH 仍可正常使用）"}
            if isinstance(dw, dict) and dw.get("ok"):
                _lb_w = rdesk.check_outbound_loopback(target_meta=dw)
                if _lb_w is not None:
                    return _lb_w
                if dw.get("agent"):
                    threading.Thread(target=_write_remote_win_incoming, args=(c, my_ident, my_chain), daemon=True).start()
                lan_list = dw.get("lan_ips") or []
                if isinstance(lan_list, str):
                    lan_list = [lan_list]
                dport = int(dw.get("direct_port") or rdesk.DIRECT_PORT)
                rev_target, rev_peer = "", ""
                if bridge:
                    if dw.get("rev_started"):
                        _prog(70, "正在探测内网直连 / P2P 通道…")
                    else:
                        _prog(68, "正在建立内网直连桥接通道…")
                        _spawn_win_rev_fallback(c, my_lan_ips, bridge.lan_port, bridge.token, dport)
                    if _lan_way(alias, bridge, lan_list, dw.get("enc_port"), 1.5 if dw.get("rev_started") else 6.0):
                        rev_target, rev_peer = bridge.target, bridge.peer_ip
                r = rdesk.connect_peer(
                    dw.get("rd_id", "") if rev_target else _live_rd_id(c, alias, dw),
                    dw.get("rd_pw", ""),
                    lan_ips=lan_list,
                    public_ip=dw.get("public_ip") or "",
                    force_relay=bool(force_relay),
                    rev_target=rev_target,
                    rev_peer_ip=rev_peer,
                    on_progress=_prog,
                    session_key=alias,
                    target_meta={"alias": alias, "machine_id": dw.get("machine_id") or "", "rd_id": dw.get("rd_id") or "", "lan_ips": lan_list, "public_ip": dw.get("public_ip") or "", "hostname": dw.get("hostname") or ""},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                    _keep_bridge(alias, bridge, lambda c2: ((_try_win_agent_fast_prep(c2, alias, body_bytes, want_ver) or {}).get("rev_started")
                                                                  or _spawn_win_rev_fallback(c2, my_lan_ips, bridge.lan_port, bridge.token, dport)), lan_list, dw.get("enc_port"))
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "majing-agent" if dw.get("agent") else (dw.get("kind") or "toolbox-win-ssh")}
            if isinstance(dw, dict) and dw.get("need_setup"):
                # 以前装过轻量组件、只是没在运行或要更新：静默处理完直接连。组件只有 Windows 版工具箱里带着，Mac / Linux 主控走安装工具箱
                if dw.get("agent_installed") and _allow_auto_wake and sys.platform == "win32" and rdesk.embedded_core_exe():
                    dep = _deploy_win_agent(c, alias, lambda p, t: _prog(int(35 + p * 0.45), t))
                    if not dep.get("ok"):
                        return dep
                    if bridge is not None:
                        bridge.close()
                        bridge = None
                    return open_remote_desktop(alias, force_relay=force_relay, on_progress=on_progress, _allow_auto_wake=False)
                return {
                    "ok": False,
                    "need_setup": True,
                    "alias": alias,
                    "platform": "windows",
                    "installed": bool(dw.get("toolbox_installed")),
                    "error": "“%s”需要安装码境工具箱才能远控。" % alias,
                }
            return {"ok": False, "error": "未能连接“%s”的远控组件，请确认对方已登录 Windows 桌面。" % alias}

        # 2b) macOS OpenSSH 主机：优先经桌面会话的码境工具箱回环桥拉起便携宿主，否则回退独立 RustDesk.app
        if os_name == "Darwin":
            srv_ip = rdesk.resolve_server_ip()
            av_rgb_b64, av_rgb_sz = _local_caller_avatar_rgb(caller_avatar)
            body_json = json.dumps({
                "caller_ip": my_pub,
                "caller_lan_ips": my_lan_ips if bridge else [],
                "rev_port": bridge.lan_port if bridge else 0,
                "rev_token": bridge.token if bridge else "",
                "caller_name": caller_name,
                "caller_avatar": caller_avatar,
                "caller_avatar_rgb": av_rgb_b64,
                "caller_avatar_size": av_rgb_sz,
                "caller_machine_id": my_ident["machine_id"],
                "caller_chain": my_chain,
                "caller_rd_id": my_ident["rd_id"],
                "caller_hostname": my_ident["hostname"],
            }, separators=(",", ":"))
            mac_rpc_cmd = (
                "P=\"$HOME/Library/Application Support/MajingToolbox/rdesk_local.json\"; "
                "if [ -f \"$P\" ]; then "
                "  PORT=$(/usr/bin/sed -En 's/.*\"port\"[[:space:]]*:[[:space:]]*([0-9]+).*/\\1/p' \"$P\"); "
                "  TOK=$(/usr/bin/sed -En 's/.*\"token\"[[:space:]]*:[[:space:]]*\"([A-Za-z0-9_-]+)\".*/\\1/p' \"$P\"); "
                "  if [ -n \"$PORT\" ] && [ -n \"$TOK\" ]; then "
                "    curl -fsS --max-time 55 -X POST \"http://127.0.0.1:${PORT}/prep\" "
                "      -H \"X-Majing-Token: ${TOK}\" -H 'Content-Type: application/json' "
                "      -d %s 2>/dev/null && exit 0; "
                "  fi; "
                "fi; "
                "RD=''; "
                "for cand in '/Applications/RustDesk.app/Contents/MacOS/RustDesk' "
                "  \"$HOME/.local/share/MajingToolbox/rustdesk_home/RustDesk.app/Contents/MacOS/RustDesk\" "
                "  \"$HOME/Library/Application Support/MajingToolbox/rustdesk_home/RustDesk.app/Contents/MacOS/RustDesk\"; do "
                "  [ -x \"$cand\" ] && RD=\"$cand\" && break; "
                "done; "
                "if [ -n \"$RD\" ]; then "
                "  RDID=$(\"$RD\" --get-id 2>/dev/null | tr -dc '0-9'); "
                "  PUB=$(curl -fsS --max-time 2 http://%s:%d/myip 2>/dev/null || true); "
                "  LANS=$(for i in en0 en1 en2 en3; do ipconfig getifaddr $i 2>/dev/null; done | tr '\\n' ' '); "
                "  echo \"MAC_RDID=$RDID PUB=$PUB LANS=$LANS\"; "
                "else echo 'NO_MAC_RDESK'; fi"
            ) % (shlex.quote(body_json), srv_ip, rdesk.RELAY_PORT)
            _cm, out_m, _em = _run_ticked(
                lambda: _run(c, mac_rpc_cmd, timeout=62),
                32, 64,
                "正在 %s (macOS) 上检查并启动远程桌面…" % alias,
                "正在 %s (macOS) 上初始化远程桌面（首次连接需解压组件，请稍候）" % alias,
            )
            raw_m = (out_m or "").strip()
            if raw_m.startswith("{"):
                try:
                    dm = json.loads(raw_m)
                except Exception:                            # noqa: BLE001
                    dm = None
                if isinstance(dm, dict) and dm.get("loopback"):
                    return {"ok": False, "loopback": True, "error": dm.get("error") or "不允许回环远程桌面控制（SSH 仍可正常使用）"}
                if isinstance(dm, dict) and dm.get("ok"):
                    _lb_m = rdesk.check_outbound_loopback(target_meta=dm)
                    if _lb_m is not None:
                        return _lb_m
                    permissions = dm.get("mac_perms") or {}
                    if not permissions.get("screen", True) or not permissions.get("accessibility", True):
                        return {"ok": False, "error": "请在远端 Mac 的「系统设置 → 隐私与安全性」为远程桌面启用屏幕录制和辅助功能，再重试。"}
                    # 若远端 Mac 工具箱尚未内置 macOS 悬浮控制栏，后台异步注入原生 Cocoa 悬浮栏并隐藏 RustDesk 原生 --cm 弹窗
                    if not dm.get("mac_hud"):
                        threading.Thread(target=_launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_list = dm.get("lan_ips") or []
                    rev_target, rev_peer = "", ""
                    if bridge:
                        _prog(70, "正在探测内网直连 / P2P 通道…")
                        if _lan_way(alias, bridge, dm.get("lan_ips"), dm.get("enc_port"), 1.5 if dm.get("rev_started") else 0.3):
                            rev_target, rev_peer = bridge.target, bridge.peer_ip
                    r = rdesk.connect_peer(
                        dm.get("rd_id", ""),
                        dm.get("rd_pw", ""),
                        lan_ips=lan_list,
                        public_ip=dm.get("public_ip") or "",
                        force_relay=bool(force_relay),
                        rev_target=rev_target,
                        rev_peer_ip=rev_peer,
                        on_progress=_prog,
                        session_key=alias,
                        target_meta={"alias": alias, "machine_id": dm.get("machine_id") or "", "rd_id": dm.get("rd_id") or "", "lan_ips": lan_list, "public_ip": dm.get("public_ip") or "", "hostname": dm.get("hostname") or ""},
                    )
                    if r.get("ok") and rev_target and r.get("target") == rev_target:
                        used_bridge = True
                        _keep_bridge(alias, bridge, lambda c2: _run(c2, mac_rpc_cmd, timeout=20), lan_list, dm.get("enc_port"))
                    if not r.get("ok"):
                        return r
                    _prog(100, "远程桌面已启动")
                    return {**r, "alias": alias, "kind": "toolbox-mac-ssh"}
                if isinstance(dm, dict) and dm.get("error"):
                    return {"ok": False, "error": dm.get("error")}
            if "MAC_RDID=" in raw_m:
                m_id = re.search(r"MAC_RDID=(\d{6,})", raw_m)
                m_pub = re.search(r"PUB=(\d+\.\d+\.\d+\.\d+)", raw_m)
                m_lans = re.search(r"LANS=(.*)$", raw_m)
                if m_id:
                    rd_id = m_id.group(1)
                    pub_ip = m_pub.group(1) if m_pub else ""
                    threading.Thread(target=_launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_ips = [tok for tok in (m_lans.group(1).split() if m_lans else [])
                               if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18."))]
                    rev_target, rev_peer = "", ""
                    if bridge and my_lan_ips:
                        eport = _enc_port()
                        rev_cmd = _posix_rev(my_lan_ips, bridge, eport)
                        try:
                            _run_sec(c, rev_cmd, bridge, 5)
                            if _lan_way(alias, bridge, lan_ips, eport):
                                rev_target, rev_peer = bridge.target, bridge.peer_ip
                        except Exception:                    # noqa: BLE001
                            pass
                    _lb_m2 = rdesk.check_outbound_loopback(target_meta={"rd_id": rd_id, "lan_ips": lan_ips})
                    if _lb_m2 is not None:
                        return _lb_m2
                    r = rdesk.connect_peer(
                        rd_id, "", lan_ips=lan_ips, public_ip=pub_ip,
                        force_relay=bool(force_relay), rev_target=rev_target, rev_peer_ip=rev_peer,
                        on_progress=_prog, session_key=alias,
                        target_meta={"alias": alias, "rd_id": rd_id, "lan_ips": lan_ips, "public_ip": pub_ip},
                    )
                    if r.get("ok") and rev_target and r.get("target") == rev_target:
                        used_bridge = True
                        _keep_bridge(alias, bridge, lambda c2: _run_sec(c2, rev_cmd, bridge, 5), lan_ips, eport)
                    if not r.get("ok"):
                        return r
                    _prog(100, "远程桌面已启动")
                    return {**r, "alias": alias, "kind": "mac-rustdesk"}
            _, installed, _ = _run(c, _MAC_APP_FIND, timeout=6)
            return {"ok": False, "need_setup": True, "installed": bool(installed.strip()), "platform": "darwin"}

        # 3) 对端是 Linux SSH 主机：单次 SSH 合并检测图形桌面 + 读取 ID + 注入会话密码 + 拉起反向内网桥（省去多轮往返）
        if not rdesk.available():
            return {"ok": False, "error": "本机未找到内置远程桌面组件"}
        _prog(35, "正在检测 %s 的图形桌面并建立连接…" % alias)
        srv_ip = rdesk.resolve_server_ip()
        sess_pw = _LINUX_PW.setdefault(alias, secrets.token_urlsafe(14).replace("-", "a").replace("_", "b"))
        rev_snippet, eport = "", _enc_port()
        if bridge and my_lan_ips:
            rev_snippet = _posix_rev(my_lan_ips, bridge, eport)
        probe_cmd = (
            "DESK=0; if [ -S /tmp/.X11-unix/X0 ] || [ -S /tmp/.X11-unix/X1 ] || ls /run/user/*/wayland-* >/dev/null 2>&1 "
            "|| pgrep -x 'Xorg|Xwayland|gnome-shell|plasmashell|xfce4-session|cinnamon|mate-session|lxqt-session|lxsession|sway|hyprland|gdm3|gdm|sddm|lightdm' >/dev/null 2>&1; then DESK=1; fi; "
            "if [ \"$DESK\" = \"0\" ]; then echo 'NO_DESKTOP'; exit 0; fi; "
            "if ! command -v rustdesk >/dev/null 2>&1; then echo 'NO_RUSTDESK'; exit 0; fi; "
            "%s"
            "%s"
            "RDID=''; for cf in \"$HOME/.config/rustdesk/RustDesk.toml\" /root/.config/rustdesk/RustDesk.toml; do "
            "  if [ -r \"$cf\" ]; then RDID=$(sed -En \"s/^[[:space:]]*id[[:space:]]*=[[:space:]]*['\\\"]?([0-9]{6,}).*/\\1/p\" \"$cf\" | head -n1); [ -n \"$RDID\" ] && break; fi; "
            "done; "
            "[ -z \"$RDID\" ] && RDID=$(rustdesk --get-id 2>/dev/null | tr -dc '0-9'); "
            "LANS=$(hostname -I 2>/dev/null || true); "
            "%s"
            "PUB=$(curl -fsS --max-time 0.7 http://%s:%d/myip 2>/dev/null || true); "
            "echo \"RDID=$RDID PUB=$PUB PWOK=$PWOK LANS=$LANS\""
        ) % (_linux_rd_up(), rev_snippet, _linux_set_pw(sess_pw), srv_ip, rdesk.RELAY_PORT)
        _c2, out2, _e2 = _run_sec(c, probe_cmd, bridge, 22)          # 可能要先启动对方的 RustDesk
        s2 = (out2 or "").strip()
        if "RD_STOPPED" in s2:
            return {"ok": False, "error": "对方的 RustDesk 没在运行，自动启动失败（需要免密 sudo）。"}
        if "NO_DESKTOP" in s2:
            return {"ok": False, "no_desktop": True, "error": "未检测到远程桌面"}
        if "NO_RUSTDESK" in s2:
            return {"ok": False, "error": "检测到图形桌面环境，但对方尚未安装 RustDesk"}
        if "RDID=" in s2:
            m_id = re.search(r"RDID=(\d{6,})", s2)
            m_pub = re.search(r"PUB=(\d+\.\d+\.\d+\.\d+)", s2)
            m_pwok = re.search(r"PWOK=(\d)", s2)
            m_lans = re.search(r"LANS=(.*)$", s2)
            if m_id:
                rd_id = m_id.group(1)
                pub_ip = m_pub.group(1) if m_pub else ""
                rd_pw = sess_pw if (m_pwok and m_pwok.group(1) == "1") else ""
                # 异步拉起远端 Linux 码境悬浮控制栏并隐藏 RustDesk 原生 --cm 弹窗（零额外连接延迟）
                threading.Thread(target=_launch_linux_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                lan_ips = []
                if m_lans:
                    for tok in m_lans.group(1).split():
                        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18.", "172.17.")):
                            lan_ips.append(tok)
                rev_target, rev_peer = "", ""
                if bridge:
                    _prog(70, "正在探测内网直连 / P2P 通道…")
                    if _lan_way(alias, bridge, lan_ips, eport):
                        rev_target, rev_peer = bridge.target, bridge.peer_ip
                _lb_l = rdesk.check_outbound_loopback(target_meta={"rd_id": rd_id, "lan_ips": lan_ips})
                if _lb_l is not None:
                    return _lb_l
                r = rdesk.connect_peer(
                    rd_id, rd_pw, lan_ips=lan_ips, public_ip=pub_ip,
                    force_relay=bool(force_relay), rev_target=rev_target, rev_peer_ip=rev_peer,
                    on_progress=_prog, session_key=alias,
                    target_meta={"alias": alias, "rd_id": rd_id, "lan_ips": lan_ips, "public_ip": pub_ip},
                )
                if r.get("ok") and rev_target and r.get("target") == rev_target:
                    used_bridge = True
                    _keep_bridge(alias, bridge, lambda c2: _run_sec(c2, _linux_set_pw(sess_pw) + rev_snippet, bridge, 10), lan_ips, eport)
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "linux"}
        return {"ok": False, "error": "未能读取对端 RustDesk ID，请确认 RustDesk 服务正在运行"}
    except Exception as e:                                   # noqa: BLE001
        drop_exec(alias)
        _drop(alias)
        _WIN_AGENT_CACHE.pop(alias, None)
        if _again and _link_lost(e):                         # 开到一半 SSH 断了：换一条连接从头再来，只一次
            log.info("打开 %s 的远程桌面时连接断了（%r），重来一次", alias, e)
            return open_remote_desktop(alias, force_relay, on_progress, _allow_auto_wake, reconnect, False)
        return {"ok": False, "error": "连接主机“%s”失败：%s" % (alias, err_text(e))}
    finally:
        if bridge is not None and not used_bridge:
            bridge.close()


_MAC_APP_FIND = """
for app in "$HOME/Applications/MajingToolbox.app" /Applications/MajingToolbox.app; do
    if [ -x "$app/Contents/MacOS/MajingToolbox" ]; then
        printf '%s\\n' "$app"
        break
    fi
done
"""
_MAC_INSTALL = """
set -eu
umask 077
dest="$HOME/Applications/MajingToolbox.app"
mkdir -p "$HOME/Applications"
stage=$(/usr/bin/mktemp -d "$HOME/Applications/.coderbox-install.XXXXXXXX")
mounted=
cleanup() {
    if [ -n "$mounted" ]; then
        /usr/bin/hdiutil detach "$stage/mount" -quiet || return
    fi
    /bin/rm -f "$stage/setup.dmg"
    /bin/rmdir "$stage/mount" "$stage" 2>/dev/null || true
}
trap cleanup EXIT
/usr/bin/curl --proto '=https' -fLsS --connect-timeout 15 --max-time 220 -o "$stage/setup.dmg" "$1"
printf '%s  %s\\n' "$2" "$stage/setup.dmg" | /usr/bin/shasum -a 256 -c - >&2
mkdir "$stage/mount"
/usr/bin/hdiutil attach "$stage/setup.dmg" -readonly -nobrowse -quiet -mountpoint "$stage/mount"
mounted=yes
app="$stage/mount/MajingToolbox.app"
test -x "$app/Contents/MacOS/MajingToolbox"
/usr/bin/ditto "$app" "$stage/MajingToolbox.app"
if [ ! -e "$dest" ]; then
    /bin/mv "$stage/MajingToolbox.app" "$dest"
fi
test -x "$dest/Contents/MacOS/MajingToolbox"
"""


def _setup_remote_mac(c, alias, emit):
    from majing.core import updater

    try:
        emit(12, "正在检查远端 Mac 的桌面会话…")
        rc, out, err = _run(c, '/bin/launchctl print "gui/$(/usr/bin/id -u)" >/dev/null', timeout=8)
        if rc:
            return {"ok": False, "error": "请先在远端 Mac 登录同一个 macOS 用户的图形桌面。"}
        _, app, _ = _run(c, _MAC_APP_FIND, timeout=8)
        app = app.strip()
        if not app:
            rc, arch, err = _run(c, "/usr/bin/uname -m", timeout=8)
            if rc or arch.strip() not in ("arm64", "x86_64"):
                return {"ok": False, "error": "无法识别远端 Mac 的架构。"}
            release = updater.mac_release(arch=arch.strip())
            if not release:
                return {"ok": False, "error": "当前架构的 macOS 安装包尚未发布。"}
            emit(30, "正在远端 Mac 下载并校验安装包…")
            cmd = "/bin/bash -c %s coderbox-install %s %s" % (
                shlex.quote(_MAC_INSTALL), shlex.quote(release["url"]), shlex.quote(release["sha256"]))
            rc, out, err = _run(c, cmd, timeout=300)
            if rc:
                return {"ok": False, "error": "远端 Mac 安装失败：" + (err.strip()[-260:] or str(rc))}
            _, app, _ = _run(c, _MAC_APP_FIND, timeout=8)
            app = app.strip()
        if not app:
            return {"ok": False, "error": "远端 Mac 安装后未找到工具箱。"}
        emit(85, "正在远端桌面会话启动工具箱…")
        cmd = '/bin/launchctl asuser "$(/usr/bin/id -u)" /usr/bin/open -gj -a %s --args --autostart' % shlex.quote(app)
        rc, out, err = _run(c, cmd, timeout=15)
        if rc:
            return {"ok": False, "error": "无法在远端桌面启动工具箱：" + (err.strip()[-200:] or str(rc))}
        cmd = 'test -s "$HOME/Library/Application Support/MajingToolbox/rdesk_local.json"'
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            rc, _, _ = _run(c, cmd, timeout=5)
            if not rc:
                emit(96, "工具箱已就绪，正在打开远程桌面…")
                result = open_remote_desktop(alias)
                if not result.get("need_setup"):
                    return result
            time.sleep(0.7)
        return {"ok": False, "error": "远端工具箱未就绪。请在远端 Mac 检查是否有首次启动的系统确认。"}
    except Exception as exc:
        return {"ok": False, "error": "远端 Mac 安装或启动失败：%s" % exc}


def setup_remote_desktop(alias, on_progress=None):
    """给对方电脑（Windows / macOS）装好或启动码境工具箱，然后打开远程桌面。"""
    def emit(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    emit(2, "正在连接远端主机…")
    try:
        c = exec_client(alias)
        remote_os = detect_os(c)
    except Exception as e:
        drop_exec(alias)
        return {"ok": False, "error": "连不上主机“%s”：%s" % (alias, e)}

    if remote_os == "Darwin":
        return _setup_remote_mac(c, alias, emit)
    if remote_os != "Windows" and not remote_os.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
        return {"ok": False, "error": "只能给 Windows 和 Mac 自动安装工具箱。"}

    from majing.core import rdsetup
    r = rdsetup.install_win(c, emit)
    if not r.get("ok"):
        return r
    _WIN_AGENT_CACHE.pop(alias, None)
    emit(96, "工具箱装好了，正在打开远程桌面…")
    r = open_remote_desktop(alias, _allow_auto_wake=False)
    return {"ok": False, "error": "工具箱装好了，但还连不上它，过一会儿再试。"} if r.get("need_setup") else r
