# -*- coding: utf-8 -*-
"""共享设备：连接别人共享的电脑、断开和清理临时主机。
对外统一从 majing.core.sshhosts 引用。"""
import logging
import re
import socket
import threading
import time

from majing.core.sshconf import KEY_NAME, _ALIAS, _LOCK, _load_temp_shares, clear_password, list_hosts, save_host, unmark_temp_share
from majing.core.sshconn import _params, _run, connect, find_share_host, is_share_relay, share_state
from majing.core.sshkeys import ensure_key
from majing.core.sshpool import _EXEC, _POOL, _close_quiet, delete_host
from majing.core.sshterm import term_close_alias
from majing.core.sshdesk import _WIN_AGENT_CACHE

log = logging.getLogger("majing.rdesk")


def _query_share_mode(c):
    """查询被控端本次共享会话的鉴权模式（temp = 一小时；member = 长期成员）。"""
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


def disconnect_temp_share(alias, remote=True):
    """彻底断开临时共享会话：关桌面、通知被控端撤销授权、关本机终端与 SSH/SFTP 连接、从左侧主机列表移除。"""
    alias = (alias or "").strip()
    if not alias:
        return {"ok": True}
    try:
        from majing.core import rdesk
        rdesk.close_embedded_client(alias)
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
                _run(c, "__MAJING_SHARE_DISCONNECT__", timeout=4)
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


def connect_share(code, alias="", password="", on_step=None, old_alias=""):
    """主控连一台共享设备（coderland -ssh <设备ID> 与工具箱界面共用）：填了一次性密码就核对密码，没填就等对方点「允许」。"""
    from majing.core import sharetunnel

    code = re.sub(r"\s", "", str(code or ""))
    if not sharetunnel.ID_RE.match(code):
        return {"ok": False, "error": "设备 ID 是 9 位数字，请核对。"}
    alias = (alias or "").strip() or code
    old_alias = (old_alias or "").strip()
    if not _ALIAS.match(alias):
        return {"ok": False, "error": "主机备注（别名）只能用字母、数字、点、横线和下划线（最长 64 位），方便直接 ssh <备注>。"}

    host, port = sharetunnel.CFG["host"], int(sharetunnel.CFG["port"])
    existing = find_share_host(code)
    for h in list_hosts():
        if h["alias"] == alias and h["alias"] != old_alias and not (is_share_relay(h.get("host"), h.get("port")) and (h.get("user") or "").partition("+")[0].lower() == code):
            return {"ok": False, "error": "备注“%s”已被另一台主机占用，请换一个备注。" % alias}
    ensure_key()                                             # 这把钥就是本机的身份

    cancel_ev, cancel_socks = threading.Event(), []
    wait_rec = {"code": code, "ev": cancel_ev, "socks": cancel_socks}
    with _SHARE_WAIT_LOCK:
        _SHARE_WAITS.append(wait_rec)
    if on_step:
        on_step("approve")
    c = None
    try:
        c, _via = connect({"alias": alias, "host": host, "port": port, "user": code, "allow_ask": True, "unattended_pw": (password or "").strip(),
                           "_cancel_ev": cancel_ev, "_cancel_socks": cancel_socks}, timeout=8)
        # 授权通过：串行完成收尾，并立刻取消同一目标的其它并发等待（例如密码直连打断了弹窗等待）
        with _SHARE_FINISH_LOCK:
            if cancel_ev.is_set():
                return {"ok": False, "cancelled": True, "error": "已取消连接"}
            cancel_share_connect(code, except_ev=cancel_ev)
            if on_step:
                on_step("save")
            mode = _query_share_mode(c) or "temp"
            save_old = old_alias or (existing["alias"] if existing else None)
            try:
                saved = save_host({"alias": alias, "host": host, "port": port, "user": code, "identity": "~/.ssh/" + KEY_NAME}, save_old)
                clear_password(alias)
            except Exception as e:                           # noqa: BLE001
                return {"ok": False, "error": "保存主机配置失败：%s" % e}
            for a in {alias, save_old} - {None}:
                unmark_temp_share(a)                         # 连接过的设备保留在主机列表
            return {"ok": True, "host": saved, "alias": alias, "code": code, "share_mode": mode, "temp_share": False}
    except (ConnectionError, ValueError) as e:
        return {"ok": False, "cancelled": cancel_ev.is_set(), "error": str(e)}
    finally:
        with _SHARE_WAIT_LOCK:
            if wait_rec in _SHARE_WAITS:
                _SHARE_WAITS.remove(wait_rec)
        if c is not None:
            _close_quiet(c)
