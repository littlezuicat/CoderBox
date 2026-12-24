# -*- coding: utf-8 -*-
"""共享设备：连接别人共享的电脑、断开和清理临时主机。
对外统一从 majing.core.sshhosts 引用。"""
import json
import logging
import shlex
import socket
import threading
import time

from majing.core import account
from majing.core.sshconf import _ALIAS, _LOCK, _load_temp_shares, clear_password, is_temp_share, list_hosts, save_host, unmark_temp_share
from majing.core.sshconn import _params, _run, connect, detect_os, find_share_host, is_share_relay, probe_all, share_state
from majing.core.sshkeys import _ps_cmd, _pub_line, setup_key_for
from majing.core.sshpool import _EXEC, _POOL, _close_quiet, delete_host
from majing.core.sshterm import term_close_alias
from majing.core.sshdesk import _WIN_AGENT_CACHE

log = logging.getLogger("majing.rdesk")


def _query_share_mode(c):
    """查询被控端本次共享会话的鉴权模式（temp = 临时密码/弹窗允许；permanent = 长期成员/同账号）。旧版被控端返回空串。"""
    return share_state(c).get("mode") or ""


def _live_conn(alias):
    """现成的、还通着的连接；没有就是 None，不新建。"""
    with _LOCK:
        ent = _POOL.get(alias)
        return next((x for x in ((ent[0] if ent else None), _EXEC.get(alias)) if x and x.get_transport() and x.get_transport().is_active()), None)


def desk_watch(alias, gen, still, on_swap, on_ready):
    """开着对方桌面期间一直等着：对方要换桌面密码时先叫 on_swap（返回假就不管了），换好了叫 on_ready，然后结束。
    still() 为假（窗口关了）也结束。连接断了等它恢复再接上，中间换过密码的话对方会补通知（按 gen 比）。"""
    swapped = 0.0
    while not swapped and still():
        c, ch = _live_conn(alias), None
        try:
            if c is not None:
                ch = c.get_transport().open_session(timeout=8)
                ch.settimeout(2)
                ch.exec_command("__MAJING_DESK_WATCH__ %d" % gen)
                buf = b""
                while True:
                    try:
                        d = ch.recv(256)
                    except socket.timeout:
                        if (time.time() - swapped > 15) if swapped else not still():
                            break
                        continue
                    if not d:
                        break
                    buf += d
                    if not swapped and b"swap\n" in buf:
                        if not on_swap():
                            return
                        swapped = time.time()
                        ch.sendall(b"k")
                    if swapped and b"ready\n" in buf:
                        break
        except Exception as e:                               # noqa: BLE001
            log.info("等 %s 换桌面密码的通知断了：%s", alias, e)
        finally:
            if ch is not None:
                ch.close()
        if not swapped:
            for _ in range(6):
                if still():
                    time.sleep(0.5)
    if swapped:
        on_ready()


def desk_bye(alias):
    """关掉远程桌面窗口时跟对方说一声，那边才知道桌面空出来了。只用现成的连接，没有就算了。"""
    c = _live_conn(alias)
    a = getattr(c, "tb_addr", None) or {}
    if c is None or not is_share_relay(a.get("host"), a.get("port")):
        return
    try:
        _run(c, "__MAJING_DESK_BYE__", timeout=5)
    except Exception:                                        # noqa: BLE001
        pass


def _remove_pub_fallback(c, pub, os_name):
    """兼容旧版被控端（不支持 __MAJING_SHARE_DISCONNECT__）：从对方 authorized_keys 移除本次写入的临时公钥。"""
    if not pub:
        return
    try:
        if os_name != "Windows":
            cmd = (
                "f=~/.ssh/authorized_keys; [ -f \"$f\" ] && "
                "grep -vxF %s \"$f\" > \"$f.mjtmp\" 2>/dev/null; "
                "[ -f \"$f.mjtmp\" ] && mv -f \"$f.mjtmp\" \"$f\" && chmod 600 \"$f\""
            ) % shlex.quote(pub)
            _run(c, cmd, timeout=6)
        else:
            ps = (
                "$k='%s'; $f=Join-Path $env:USERPROFILE '.ssh\\authorized_keys'; "
                "if(Test-Path $f){ $ls=@(Get-Content $f | Where-Object { $_.Trim() -ne $k }); "
                "Set-Content -Path $f -Value $ls -Encoding ascii }"
            ) % pub.replace("'", "''")
            _run(c, _ps_cmd(ps), timeout=8)
    except Exception:                                        # noqa: BLE001
        pass


def disconnect_temp_share(alias, remote=True):
    """彻底断开临时共享会话：关桌面、通知被控端撤销授权并删远端临时公钥、关本机终端与 SSH/SFTP 连接、从左侧主机列表移除。"""
    alias = (alias or "").strip()
    if not alias:
        return {"ok": True}
    try:
        from majing.core import rdesk
        rdesk.close_embedded_client(alias)
    except Exception:                                        # noqa: BLE001
        pass
    meta = _load_temp_shares().get(alias) or {}
    pub_line = ""
    pub_blob = ""
    try:
        pub_line = _pub_line()
        parts = pub_line.split()
        if len(parts) >= 2:
            pub_blob = "%s %s" % (parts[0], parts[1])
    except Exception:                                        # noqa: BLE001
        pass
    if remote:
        c = None
        owned = False
        try:
            with _LOCK:
                ent = _POOL.get(alias)
                c = ent[0] if (ent and ent[0].get_transport() and ent[0].get_transport().is_active()) else None
                if c is None:
                    ex = _EXEC.get(alias)
                    c = ex if (ex and ex.get_transport() and ex.get_transport().is_active()) else None
            if c is None:
                try:
                    c, _ = connect(_params(alias), timeout=4)
                    owned = True
                except Exception:                            # noqa: BLE001
                    c = None
            if c is not None:
                arg = json.dumps({"pub": pub_blob}, separators=(",", ":"))
                code, out, _ = _run(c, "__MAJING_SHARE_DISCONNECT__ " + arg, timeout=4)
                handled = False
                if code == 0 and (out or "").strip().startswith("{"):
                    try:
                        handled = bool(json.loads((out or "").strip()).get("ok"))
                    except Exception:                        # noqa: BLE001
                        handled = False
                if not handled and meta.get("key_added") and pub_line:
                    _remove_pub_fallback(c, pub_line, detect_os(c))
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            if owned and c is not None:
                _close_quiet(c)
    try:
        term_close_alias(alias)
    except Exception:                                        # noqa: BLE001
        pass
    _WIN_AGENT_CACHE.pop(alias, None)
    delete_host(alias)
    return {"ok": True, "disconnected": True}


def cleanup_temp_shares(remote=False):
    """启动或退出时清理残留的临时共享主机条目，确保临时会话不会残留在左侧主机列表。"""
    aliases = list(_load_temp_shares().keys())
    for al in aliases:
        try:
            disconnect_temp_share(al, remote=remote)
        except Exception:                                    # noqa: BLE001
            unmark_temp_share(al)


_SHARE_WAIT_LOCK = threading.Lock()
_SHARE_WAITS = []  # [{"code": low, "ev": Event, "socks": []}]
_SHARE_FINISH_LOCK = threading.Lock()


def cancel_share_connect(code="", except_ev=None):
    """取消等待对方授权的共享连接请求，立即关闭挂起的 TCP 套接字让被控端同步关闭授权弹窗。"""
    low = (code or "").strip().lower()
    socks_to_close = []
    with _SHARE_WAIT_LOCK:
        kept = []
        for w in _SHARE_WAITS:
            if w["ev"] is except_ev:
                kept.append(w)
                continue
            if low and w["code"] != low:
                kept.append(w)
                continue
            w["ev"].set()
            socks_to_close.extend(w["socks"])
        _SHARE_WAITS[:] = kept
    for s in socks_to_close:
        try:
            s.close()
        except Exception:                                    # noqa: BLE001
            pass
    return True


def connect_share(code, alias="", password="", on_step=None):
    """主控连接一台共享设备（coderland -ssh <用户ID或用户名> 与工具箱界面共用）：
    校验码境登录 → 连接并等待对方点击「允许」授权（已授权或带密码直接通过）→ 识别临时/长期模式 → 保存主机备注 → 绑定公钥并自动配置免密密钥。"""
    from majing import APP_VERSION
    from majing.core import sharetunnel

    code = (code or "").strip()
    if not code or not sharetunnel.NAME_RE.match(code):
        return {"ok": False, "error": "用户 ID 或用户名格式不对（只能含字母、数字、点、横线和下划线）。"}
    alias = (alias or "").strip() or code
    if not _ALIAS.match(alias):
        return {"ok": False, "error": "主机备注（别名）只能用字母、数字、点、横线和下划线（最长 64 位），方便直接 ssh <备注>。"}

    # 1) 强制校验主控工具箱账号登录
    if not account.token():
        return {"ok": False, "need_login": True, "error": "连别人的电脑要先登录。"}
    st = account.status(APP_VERSION)
    if not st.get("bound"):
        return {"ok": False, "need_login": True, "error": "登录已失效，请重新登录。"}
    if st.get("offline"):
        return {"ok": False, "error": "暂时连不上账号服务器，无法确认账号登录状态，请检查网络。"}

    host, port = sharetunnel.CFG["host"], int(sharetunnel.CFG["port"])
    existing = find_share_host(code)
    existing_permanent = bool(existing and not is_temp_share(existing["alias"]))
    for h in list_hosts():
        if h["alias"] == alias and not (is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == code.lower()):
            return {"ok": False, "error": "备注“%s”已被另一台主机占用，请换一个备注。" % alias}

    # 2) 连接（带密码时优先核验密码且与等待授权可并行；无密码时先试已有密钥再弹窗等待对方点击「允许」）
    cancel_ev = threading.Event()
    cancel_socks = []
    wait_rec = {"code": code.lower(), "ev": cancel_ev, "socks": cancel_socks}
    with _SHARE_WAIT_LOCK:
        _SHARE_WAITS.append(wait_rec)
    if on_step:
        on_step("approve")
    test_p = {
        "alias": alias, "host": host, "port": port, "user": code, "password": "",
        "unattended_pw": (password or "").strip(),
        "identity": (existing or {}).get("identity", ""), "allow_ask": True,
        "_cancel_ev": cancel_ev, "_cancel_socks": cancel_socks,
    }
    try:
        r, _rows = probe_all(test_p, timeout=8)
    except ValueError as e:
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)
        return {"ok": False, "error": str(e)}
    c_probe = r.pop("_client", None)
    if cancel_ev.is_set():
        if c_probe is not None:
            _close_quiet(c_probe)
        return {"ok": False, "cancelled": True, "error": "已取消连接"}
    if not r.get("ok"):
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)
        return {"ok": False, "need_login": bool(r.get("need_login")), "error": r.get("error") or "连接失败。"}

    # 授权通过：串行完成收尾，并立刻取消同一目标的其它并发等待（例如密码直连打断了弹窗等待）
    with _SHARE_FINISH_LOCK:
        if cancel_ev.is_set():
            if c_probe is not None:
                _close_quiet(c_probe)
            return {"ok": False, "cancelled": True, "error": "已取消连接"}
        cancel_share_connect(code, except_ev=cancel_ev)
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)

        share_mode = ""
        if c_probe is not None:
            try:
                share_mode = _query_share_mode(c_probe)
            finally:
                _close_quiet(c_probe)
        if share_mode not in ("temp", "permanent"):
            share_mode = "permanent" if existing_permanent else "temp"
        is_temp = (share_mode == "temp")

        # 3) 保存主机配置并应用备注（别名）
        if on_step:
            on_step("save")
        old_alias = existing["alias"] if existing else None
        try:
            saved = save_host({"alias": alias, "host": host, "port": port, "user": code, "password": "",
                               "identity": (existing or {}).get("identity", "")}, old_alias)
            clear_password(alias)
        except Exception as e:                                   # noqa: BLE001
            return {"ok": False, "error": "保存主机配置失败：%s" % e}

        # 4) 自动配置免密密钥（绑定公钥到主控工具箱账号 + 写入被控端 authorized_keys + 写 IdentityFile）
        if on_step:
            on_step("key")
        kr = setup_key_for(alias, on_step=on_step)
        # 连接过的设备保留在主机列表，不再标记为断开即删除的临时条目
        unmark_temp_share(alias)
        if old_alias and old_alias != alias:
            unmark_temp_share(old_alias)
        saved = next((x for x in list_hosts() if x["alias"] == alias), saved)
        saved["temp_share"] = False
        note = ("已连接并配好免密密钥，可直接 ssh %s" % alias) if kr.get("ok") else ("已连接，但密钥配置未完成：%s" % kr.get("error", ""))
        return {
            "ok": True, "host": saved, "alias": alias, "code": code,
            "share_mode": share_mode, "temp_share": False,
            "account": st.get("username") or st.get("name") or "",
            "key_ok": bool(kr.get("ok")), "key_error": kr.get("error", ""), "note": note,
        }
