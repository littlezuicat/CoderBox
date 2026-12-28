# -*- coding: utf-8 -*-
"""远程桌面：准备对方的远控组件、内网直连/反向桥、打开会话。
对外统一从 majing.core.sshhosts 引用。

这个文件放总流程（open_remote_desktop、setup_remote_desktop）；走哪条路在 sshdesk_way，各系统的准备在 sshdesk_win / sshdesk_linux / sshdesk_mac，
来者身份在 sshdesk_caller。"""
import base64
import json
import logging
import re
import secrets
import shlex
import sys
import threading
import time

from . import sshdesk_caller, sshdesk_linux, sshdesk_mac, sshdesk_way, sshdesk_win
from majing.core import linkwatch
from majing.core.sshconf import _LOCK, list_hosts
from majing.core.sshconn import _run, _run_stdin, detect_os, is_share_relay
from majing.core.sshpool import _EXEC, _POOL, _drop, _link_lost, drop_exec, err_text, exec_client
from .sshdesk_way import _NO_VIA, _VIA, _WIN_REV_CS_PS, _desk_via, _lan_way, _posix_rev, _run_sec, _spawn_win_rev_fallback  # noqa: F401
from .sshdesk_linux import _launch_linux_rdesk_hud, _linux_rd_up, _linux_set_pw  # noqa: F401
from .sshdesk_win import (  # noqa: F401
    _WIN_AGENT_CACHE, _deploy_win_agent, _file_sha256, _http_post_via_ssh_tunnel, _sftp_put_fast, _try_win_agent_fast_prep, _win_to_sftp_path,
)
from .sshdesk_mac import _MAC_APP_FIND, _MAC_INSTALL, _launch_mac_rdesk_hud  # noqa: F401
from .sshdesk_caller import (  # noqa: F401
    _CALLER_AVATAR_CACHE, _check_remote_loopback_file, _local_caller_avatar_rgb, _local_caller_identity, _write_remote_win_incoming,
)


log = logging.getLogger("majing.rdesk")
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
        _name, av = sshdesk_caller._local_caller_identity()
        if av:
            sshdesk_caller._local_caller_avatar_rgb(av)
    except Exception:                                        # noqa: BLE001
        pass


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
        caller_name, caller_avatar = sshdesk_caller._local_caller_identity()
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
                            sshdesk_win._WIN_AGENT_CACHE.pop(alias, None)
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
                sshdesk_win._WIN_AGENT_CACHE.pop(alias, None)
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
                if bridge and sshdesk_way._lan_way(alias, bridge, d.get("lan_ips"), d.get("enc_port"), 1.5 if d.get("rev_started") else 0.3):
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
                    sshdesk_way._keep_bridge(alias, bridge, lambda c2: _run(c2, cmd, timeout=20), d.get("lan_ips"), d.get("enc_port"))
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
        _lb_rem = sshdesk_caller._check_remote_loopback_file(c, os_name, my_ident)
        if _lb_rem is not None:
            return _lb_rem
        if os_name == "Windows" or os_name.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            av_rgb_b64, av_rgb_sz = sshdesk_caller._local_caller_avatar_rgb(caller_avatar)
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
                lambda: sshdesk_win._try_win_agent_fast_prep(c, alias, body_bytes, want_ver),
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
                    threading.Thread(target=sshdesk_caller._write_remote_win_incoming, args=(c, my_ident, my_chain), daemon=True).start()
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
                        sshdesk_way._spawn_win_rev_fallback(c, my_lan_ips, bridge.lan_port, bridge.token, dport)
                    if sshdesk_way._lan_way(alias, bridge, lan_list, dw.get("enc_port"), 1.5 if dw.get("rev_started") else 6.0):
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
                    sshdesk_way._keep_bridge(alias, bridge, lambda c2: ((sshdesk_win._try_win_agent_fast_prep(c2, alias, body_bytes, want_ver) or {}).get("rev_started")
                                                                  or sshdesk_way._spawn_win_rev_fallback(c2, my_lan_ips, bridge.lan_port, bridge.token, dport)), lan_list, dw.get("enc_port"))
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "majing-agent" if dw.get("agent") else (dw.get("kind") or "toolbox-win-ssh")}
            if isinstance(dw, dict) and dw.get("need_setup"):
                # 以前装过轻量组件、只是没在运行或要更新：静默处理完直接连。组件只有 Windows 版工具箱里带着，Mac / Linux 主控走安装工具箱
                if dw.get("agent_installed") and _allow_auto_wake and sys.platform == "win32" and rdesk.embedded_core_exe():
                    dep = sshdesk_win._deploy_win_agent(c, alias, lambda p, t: _prog(int(35 + p * 0.45), t))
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
            av_rgb_b64, av_rgb_sz = sshdesk_caller._local_caller_avatar_rgb(caller_avatar)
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
                        threading.Thread(target=sshdesk_mac._launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_list = dm.get("lan_ips") or []
                    rev_target, rev_peer = "", ""
                    if bridge:
                        _prog(70, "正在探测内网直连 / P2P 通道…")
                        if sshdesk_way._lan_way(alias, bridge, dm.get("lan_ips"), dm.get("enc_port"), 1.5 if dm.get("rev_started") else 0.3):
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
                        sshdesk_way._keep_bridge(alias, bridge, lambda c2: _run(c2, mac_rpc_cmd, timeout=20), lan_list, dm.get("enc_port"))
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
                    threading.Thread(target=sshdesk_mac._launch_mac_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                    lan_ips = [tok for tok in (m_lans.group(1).split() if m_lans else [])
                               if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18."))]
                    rev_target, rev_peer = "", ""
                    if bridge and my_lan_ips:
                        eport = sshdesk_way._enc_port()
                        rev_cmd = sshdesk_way._posix_rev(my_lan_ips, bridge, eport)
                        try:
                            sshdesk_way._run_sec(c, rev_cmd, bridge, 5)
                            if sshdesk_way._lan_way(alias, bridge, lan_ips, eport):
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
                        sshdesk_way._keep_bridge(alias, bridge, lambda c2: sshdesk_way._run_sec(c2, rev_cmd, bridge, 5), lan_ips, eport)
                    if not r.get("ok"):
                        return r
                    _prog(100, "远程桌面已启动")
                    return {**r, "alias": alias, "kind": "mac-rustdesk"}
            _, installed, _ = _run(c, sshdesk_mac._MAC_APP_FIND, timeout=6)
            return {"ok": False, "need_setup": True, "installed": bool(installed.strip()), "platform": "darwin"}

        # 3) 对端是 Linux SSH 主机：单次 SSH 合并检测图形桌面 + 读取 ID + 注入会话密码 + 拉起反向内网桥（省去多轮往返）
        if not rdesk.available():
            return {"ok": False, "error": "本机未找到内置远程桌面组件"}
        _prog(35, "正在检测 %s 的图形桌面并建立连接…" % alias)
        srv_ip = rdesk.resolve_server_ip()
        sess_pw = sshdesk_linux._LINUX_PW.setdefault(alias, secrets.token_urlsafe(14).replace("-", "a").replace("_", "b"))
        rev_snippet, eport = "", sshdesk_way._enc_port()
        if bridge and my_lan_ips:
            rev_snippet = sshdesk_way._posix_rev(my_lan_ips, bridge, eport)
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
        ) % (sshdesk_linux._linux_rd_up(), rev_snippet, sshdesk_linux._linux_set_pw(sess_pw), srv_ip, rdesk.RELAY_PORT)
        _c2, out2, _e2 = sshdesk_way._run_sec(c, probe_cmd, bridge, 22)          # 可能要先启动对方的 RustDesk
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
                threading.Thread(target=sshdesk_linux._launch_linux_rdesk_hud, args=(c, caller_name, caller_avatar), daemon=True).start()
                lan_ips = []
                if m_lans:
                    for tok in m_lans.group(1).split():
                        if re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", tok) and not tok.startswith(("127.", "169.254.", "198.18.", "172.17.")):
                            lan_ips.append(tok)
                rev_target, rev_peer = "", ""
                if bridge:
                    _prog(70, "正在探测内网直连 / P2P 通道…")
                    if sshdesk_way._lan_way(alias, bridge, lan_ips, eport):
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
                    sshdesk_way._keep_bridge(alias, bridge, lambda c2: sshdesk_way._run_sec(c2, sshdesk_linux._linux_set_pw(sess_pw) + rev_snippet, bridge, 10), lan_ips, eport)
                if not r.get("ok"):
                    return r
                _prog(100, "远程桌面已启动")
                return {**r, "alias": alias, "kind": "linux"}
        return {"ok": False, "error": "未能读取对端 RustDesk ID，请确认 RustDesk 服务正在运行"}
    except Exception as e:                                   # noqa: BLE001
        drop_exec(alias)
        _drop(alias)
        sshdesk_win._WIN_AGENT_CACHE.pop(alias, None)
        if _again and _link_lost(e):                         # 开到一半 SSH 断了：换一条连接从头再来，只一次
            log.info("打开 %s 的远程桌面时连接断了（%r），重来一次", alias, e)
            return open_remote_desktop(alias, force_relay, on_progress, _allow_auto_wake, reconnect, False)
        return {"ok": False, "error": "连接主机“%s”失败：%s" % (alias, err_text(e))}
    finally:
        if bridge is not None and not used_bridge:
            bridge.close()


def _setup_remote_mac(c, alias, emit):
    from majing.core import updater

    try:
        emit(12, "正在检查远端 Mac 的桌面会话…")
        rc, out, err = _run(c, '/bin/launchctl print "gui/$(/usr/bin/id -u)" >/dev/null', timeout=8)
        if rc:
            return {"ok": False, "error": "请先在远端 Mac 登录同一个 macOS 用户的图形桌面。"}
        _, app, _ = _run(c, sshdesk_mac._MAC_APP_FIND, timeout=8)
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
                shlex.quote(sshdesk_mac._MAC_INSTALL), shlex.quote(release["url"]), shlex.quote(release["sha256"]))
            rc, out, err = _run(c, cmd, timeout=300)
            if rc:
                return {"ok": False, "error": "远端 Mac 安装失败：" + (err.strip()[-260:] or str(rc))}
            _, app, _ = _run(c, sshdesk_mac._MAC_APP_FIND, timeout=8)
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
    sshdesk_win._WIN_AGENT_CACHE.pop(alias, None)
    emit(96, "工具箱装好了，正在打开远程桌面…")
    r = open_remote_desktop(alias, _allow_auto_wake=False)
    return {"ok": False, "error": "工具箱装好了，但还连不上它，过一会儿再试。"} if r.get("need_setup") else r
