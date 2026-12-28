# -*- coding: utf-8 -*-
"""主控端：打开、关闭远程桌面，盯着协议核心和原版窗口。"""
import json
import logging
import os
import subprocess
import sys
import threading
import time

from . import rdesk_base, rdesk_guard, rdesk_host, rdesk_net, rdesk_setup, rdesk_viewer


log = logging.getLogger("majing.rdesk")
_LAST_RATE = {}        # (session_key, 连接方式) -> 上次稳定下来的码率 kbps：下次从这里开始，不用再堵一回
_CORE_OFFLINE = {}     # session_key -> 时间：中控说对方的 ID 不在线
_NO_CLIP = {}      # session_key -> 时间：上次断在接收对方的大图片上，短时间内重连先不同步剪贴板
_EMBED_PROCS = {}  # session_key -> subprocess.Popen (自编译无头 RustDesk 协议核心)


def _watch_core(skey, proc, mode=""):
    """把核心的日志接进工具箱日志，会话结束时留下原因；不读的话管道写满会把核心卡住。"""
    def _run():
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if line == "BULK_IN_DEAD":
                    _NO_CLIP[skey] = time.time()
                    line = "断在对方复制的大图片上，接下来 10 分钟内重连不同步剪贴板"
                if line.startswith("rate -> "):
                    _LAST_RATE[(skey, mode)] = int(line.split()[2])
                if line.startswith("connect failed:") and "未在线" in line:
                    _CORE_OFFLINE[skey] = time.time()
                if line:
                    log.info("[核心 %s] %s", skey, line[:400])
        except (OSError, ValueError):
            pass
        log.info("[核心 %s] 已退出 code=%s", skey, proc.wait())
    threading.Thread(target=_run, daemon=True).start()


def close_embedded_client(session_key):
    """关闭指定主机的自编译无头 RustDesk 协议进程。"""
    skey = str(session_key or "")
    with rdesk_base._LOCK:
        p = _EMBED_PROCS.pop(skey, None)
        rdesk_guard._ACTIVE_OUTBOUND.pop(skey, None)
    rdesk_guard._sync_outbound_file()
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=1.5)
        except Exception:                                    # noqa: BLE001
            try:
                p.kill()
            except Exception:                                # noqa: BLE001
                pass
    return {"ok": True}


def viewer_session(session_key):
    """这台主机开着的原版远控窗口；没开就是 None。"""
    with rdesk_base._LOCK:
        p = _EMBED_PROCS.get(str(session_key or ""))
    return p if isinstance(p, rdesk_viewer.ViewerSession) and p.poll() is None else None


def close_all_embedded():
    with rdesk_base._LOCK:
        keys = list(_EMBED_PROCS.keys())
    for k in keys:
        close_embedded_client(k)


def connect_peer(rd_id, rd_pw, lan_ips=None, public_ip="", force_relay=False, auto_bypass=True, rev_target="", rev_peer_ip="", on_progress=None, session_key="", target_meta=None):
    """主控端一键连接目标远程桌面：
    优先使用自编译无头 RustDesk 1.5.5 协议核心（majing_rdesk_core）直出 WebView2 内嵌画布，零外部弹窗；
    通道优先级：内网加密桥 → 绕 TUN 公网 P2P 打洞 → 兜底 jing 中转。
    """
    if sys.platform not in ("win32", "darwin") and not sys.platform.startswith("linux"):
        return {"ok": False, "error": "内置远程桌面客户端目前仅支持 Windows、macOS 与 Linux"}
    if rdesk_guard.is_being_controlled():
        return {"ok": False, "loopback": True, "error": "本机当前正被远程桌面控制，暂不允许远控其他主机（SSH 仍可正常使用）"}
    rd_id = str(rd_id or "").strip()
    rd_pw = str(rd_pw or "")
    if not rd_id and not rev_target:
        return {"ok": False, "error": "缺少目标远程桌面 ID"}

    def _emit(pct, text):
        if on_progress:
            try:
                on_progress(int(pct), str(text))
            except Exception:                                # noqa: BLE001
                pass

    native = rdesk_viewer.enabled() and bool(rdesk_base.bundled_installer() or os.path.isfile(rdesk_base._unpacked_exe()))
    core_exe = "" if native else rdesk_base.embedded_core_exe()
    if core_exe:
        _emit(78, "正在检测本机网络环境…")
    else:
        if not rdesk_setup.is_unpacked():
            _emit(76, "首次连接正在解压本机远程桌面组件（约 10 秒）…")
        else:
            _emit(78, "正在检测本机网络环境…")
        exe = rdesk_setup.ensure_binary()
    srv = rdesk_net.resolve_server_ip()
    if not core_exe:
        rdesk_setup.write_config(server_ip=srv)
    probe = rdesk_net.network_probe()

    mode = "relay" if force_relay else "p2p"
    target = ("%s/r" % rd_id) if force_relay else rd_id
    bypassed = probe["server_bypassed"]
    peer_ip = ""

    # 1) 内网：只走加密的桥。没有桥就按设备 ID 连（RustDesk 自己加密）；不再按 IP 直连 21118，那条是明文
    if not force_relay and rev_target:
        target = rev_target
        mode = "lan"
        peer_ip = rev_peer_ip or ""

    # 2) 非内网直连且本机开了 Clash/Mihomo TUN：自动请求管理员热修复绕过 TUN（让 P2P 打洞成功）
    if mode != "lan" and not force_relay and auto_bypass and probe["tun_active"]:
        need_ip = public_ip if (public_ip and rdesk_base.IPV4_RE.match(public_ip) and not rdesk_net._ip_is_bypassed(public_ip, probe["tun_ifs"])) else ""
        if (not probe["server_bypassed"]) or need_ip:
            _emit(88, "正在配置代理 TUN 绕过以加速 P2P 直连…")
        br = rdesk_net.apply_tun_bypass([public_ip] if public_ip else [], prompt_uac=True)
        bypassed = bool(br.get("bypassed"))

    mode_zh = "内网直连" if mode == "lan" else ("中转" if mode == "relay" else "P2P 直连")

    # 优先走自编译无头核心（majing_rdesk_core）：零外部 exe 窗口，直接内嵌在工具箱右侧红框
    if core_exe:
        _emit(94, "正在启动内置远程桌面引擎（%s）…" % mode_zh)
        skey = str(session_key or target)
        close_embedded_client(skey)
        argv = [
            core_exe,
            "--target", target,
            "--peer-id", rd_id or target,
            "--server", "%s:%d" % (srv, rdesk_base.REND_PORT),
            "--key", rdesk_base.SERVER_KEY,
        ]
        if force_relay:
            argv.append("--force-relay")
        kbps, fps, tier = rdesk_net.link_tier(mode, peer_ip)
        argv += ["--max-kbps", str(kbps), "--fps", str(fps)]
        if (skey, mode) in _LAST_RATE:
            argv += ["--start-kbps", str(_LAST_RATE[(skey, mode)])]
        try:   # 中控按这个标识“每人一条公网中转”
            from . import sshserver as _ss
            who = str(_ss.get_device_id() or "")
            if who:
                argv += ["--who", who]
        except Exception:
            pass
        env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != "_MEIPASS2"}
        env["MAJING_RD_PW"] = rd_pw
        if time.time() - _NO_CLIP.get(skey, 0) < 600:
            argv.append("--no-clip")
        pop_kw = dict(
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if sys.platform == "win32":
            pop_kw["creationflags"] = rdesk_base.NOWIN | rdesk_base.NEW_PGROUP
        else:
            pop_kw["start_new_session"] = True
        log.info("拉起自编译内置远程桌面核心：target=%s mode=%s peer_ip=%s tun_bypassed=%s 档位=%s %dkbps %d帧", target, mode, peer_ip, bypassed, tier, kbps, fps)
        proc = subprocess.Popen(argv, **pop_kw)
        line = ""
        try:
            raw_line = proc.stdout.readline() if proc.stdout else b""
            line = raw_line.decode("utf-8", "replace").strip()
        except Exception:                                    # noqa: BLE001
            line = ""
        info = None
        if line.startswith("{"):
            try:
                info = json.loads(line)
            except Exception:                                # noqa: BLE001
                info = None
        if not isinstance(info, dict) or not info.get("ok") or not info.get("ws_url"):
            err_detail = ""
            try:
                if proc.poll() is not None and proc.stderr:
                    err_detail = proc.stderr.read().decode("utf-8", "replace").strip()[:200]
            except Exception:                                # noqa: BLE001
                pass
            try:
                proc.terminate()
            except Exception:                                # noqa: BLE001
                pass
            return {"ok": False, "error": "启动内置远程桌面核心失败：%s" % (err_detail or line or "未知错误")}
        _watch_core(skey, proc, mode)
        with rdesk_base._LOCK:
            _EMBED_PROCS[skey] = proc
        meta_rec = dict(target_meta) if isinstance(target_meta, dict) else {}
        meta_rec.setdefault("alias", skey)
        meta_rec.setdefault("rd_id", rd_id or "")
        meta_rec["lan_ips"] = list(dict.fromkeys(list(meta_rec.get("lan_ips") or []) + list(lan_ips or []) + ([peer_ip] if peer_ip else [])))
        if public_ip and not meta_rec.get("public_ip"):
            meta_rec["public_ip"] = public_ip
        rdesk_guard.register_outbound(skey, meta_rec)
        return {
            "ok": True,
            "embed": True,
            "proto": "rustdesk",
            "ws_url": info["ws_url"],
            "target": target,
            "mode": mode,
            "peer_ip": peer_ip,
            "tun_active": probe["tun_active"],
            "tun_bypassed": bypassed,
        }

    skey = str(session_key or target)
    label = str((target_meta or {}).get("alias") or skey)
    try:                                                     # 窗口标题用备注名，和左边主机列表一致
        from . import sshconf
        label = str((sshconf._load_host_meta().get("remarks") or {}).get(label) or label)
    except Exception:                                        # noqa: BLE001
        pass
    rdesk_setup._prepare_peer_prefs(target, force_relay=bool(force_relay))
    if native:
        close_embedded_client(skey)
        ico, png = rdesk_host._app_icon("app.ico"), rdesk_host._app_icon("app-256.png")
        if png:
            rdesk_viewer.put_logo(exe, png)
        rdesk_viewer.put_marks(exe)
        try:
            rdesk_viewer.write_prefs(rdesk_base._cfg_dir(), target, label, mode == "lan")
        except OSError as e:
            log.warning("写原版远控窗口的设置失败：%s", e)
    _emit(95, "正在打开远程桌面窗口（%s）…" % mode_zh)

    argv = [exe, "--connect", target]
    if rd_pw:
        argv += ["--password", rd_pw]
    log.info("拉起内置远程桌面：target=%s mode=%s peer_ip=%s tun_bypassed=%s", target, mode, peer_ip, bypassed)
    pop_kw = dict(
        env=rdesk_base.rd_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if sys.platform == "win32":
        pop_kw["creationflags"] = rdesk_base.NEW_PGROUP
    else:
        pop_kw["start_new_session"] = True
    subprocess.Popen(argv, **pop_kw)
    if native:
        with rdesk_base._LOCK:
            sess = _EMBED_PROCS[skey] = rdesk_viewer.ViewerSession(exe, target, label, select=lambda: subprocess.Popen([exe, "--connect", target], **pop_kw))
        if ico:
            rdesk_viewer.dress(sess, ico)
        rec = dict(target_meta or {})
        rec.setdefault("alias", skey)
        rec.setdefault("rd_id", rd_id)
        rec["lan_ips"] = list(dict.fromkeys(list(rec.get("lan_ips") or []) + list(lan_ips or []) + ([peer_ip] if peer_ip else [])))
        rec["public_ip"] = rec.get("public_ip") or public_ip
        rdesk_guard.register_outbound(skey, rec)
    return {
        "ok": True,
        "native": native,
        "target": target,
        "mode": mode,
        "peer_ip": peer_ip,
        "tun_active": probe["tun_active"],
        "tun_bypassed": bypassed,
    }
