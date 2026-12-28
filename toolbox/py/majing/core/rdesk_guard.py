# -*- coding: utf-8 -*-
"""远程桌面防回环：记下谁在控制谁，A 控 B 时不许 B 再控回 A。"""
import json
import os
import secrets
import socket
import subprocess
import sys
import time

from . import rdesk_base, rdesk_client, rdesk_host, rdesk_setup


_CM_PIDS = set()
_ACTIVE_OUTBOUND = {}         # session_key -> {machine_id, rd_id, lan_ips, public_ip, hostname, alias, ts}
_INCOMING_CTRL = {"chain": [], "lan_ips": [], "rd_ids": [], "hostnames": [], "ts": 0.0}
_LOCAL_MACHINE_ID = ""


def _rdesk_state_dir():
    if sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "MajingToolbox")
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
        d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _outbound_file_path():
    return os.path.join(_rdesk_state_dir(), "rdesk_outbound.json")


def _incoming_file_path():
    return os.path.join(_rdesk_state_dir(), "rdesk_incoming.json")


def local_machine_id():
    """本机稳定机器标识（优先取本机设备 ID，否则落盘随机 16 位 hex）。"""
    global _LOCAL_MACHINE_ID
    if _LOCAL_MACHINE_ID:
        return _LOCAL_MACHINE_ID
    try:
        from majing.core import sharetunnel, sshserver
        did = sharetunnel.device_id(sshserver._host_key())
        if did:
            _LOCAL_MACHINE_ID = did
            return did
    except Exception:                                        # noqa: BLE001
        pass
    p = os.path.join(_rdesk_state_dir(), "rdesk_machine.id")
    try:
        if os.path.isfile(p):
            v = open(p, "r", encoding="ascii").read().strip()
            if v:
                _LOCAL_MACHINE_ID = v
                return v
    except OSError:
        pass
    v = secrets.token_hex(8)
    try:
        with open(p, "w", encoding="ascii") as f:
            f.write(v)
    except OSError:
        pass
    _LOCAL_MACHINE_ID = v
    return v


def _clean_lan_list(ips):
    out = []
    for ip in (ips or []):
        s = str(ip or "").strip().lower()
        if s and not s.startswith(("127.", "169.254.", "198.18.", "198.19.", "::1", "fe80:")):
            if s not in out:
                out.append(s)
    return out


def local_identity():
    """返回本机用于回环判定的身份快照（machine_id / rd_id / lan_ips / hostname）。"""
    lan_ips = []
    try:
        from majing.core import sshserver
        lan_ips = _clean_lan_list(sshserver.local_ips())
    except Exception:                                        # noqa: BLE001
        pass
    rd_id = ""
    try:
        rd_id = str(rdesk_setup.get_rd_id() or "").strip()
    except Exception:                                        # noqa: BLE001
        pass
    return {
        "machine_id": local_machine_id(),
        "rd_id": rd_id,
        "lan_ips": lan_ips,
        "hostname": (socket.gethostname() or "").strip().lower(),
    }


def _prune_dead_outbound():
    """清理已结束的远控子进程，避免已断开的会话误拦截后续连接。"""
    changed = False
    with rdesk_base._LOCK:
        for k in list(_ACTIVE_OUTBOUND.keys()):
            p = rdesk_client._EMBED_PROCS.get(k)
            if p is None or p.poll() is not None:
                _ACTIVE_OUTBOUND.pop(k, None)
                if p is not None and p.poll() is not None:
                    rdesk_client._EMBED_PROCS.pop(k, None)
                changed = True
        snap = list(_ACTIVE_OUTBOUND.values())
    if changed:
        _sync_outbound_file()
    return snap


def _sync_outbound_file():
    p = _outbound_file_path()
    try:
        with rdesk_base._LOCK:
            sessions = list(_ACTIVE_OUTBOUND.values())
        if not sessions:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            return
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "ts": time.time(), "sessions": sessions}, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


def register_outbound(session_key, meta):
    """登记当前正在主动远控的目标主机（供防回环检测使用）。"""
    skey = str(session_key or "")
    if not skey or not isinstance(meta, dict):
        return
    entry = {
        "alias": str(meta.get("alias") or skey),
        "machine_id": str(meta.get("machine_id") or "").strip(),
        "rd_id": str(meta.get("rd_id") or "").strip(),
        "lan_ips": _clean_lan_list(meta.get("lan_ips") or []),
        "public_ip": str(meta.get("public_ip") or "").strip(),
        "hostname": str(meta.get("hostname") or "").strip().lower(),
        "ts": time.time(),
    }
    with rdesk_base._LOCK:
        _ACTIVE_OUTBOUND[skey] = entry
    _sync_outbound_file()


def _clear_incoming_state():
    with rdesk_base._LOCK:
        _INCOMING_CTRL.update({"chain": [], "lan_ips": [], "rd_ids": [], "hostnames": [], "ts": 0.0})
    try:
        os.remove(_incoming_file_path())
    except OSError:
        pass


def _record_incoming_state(caller_machine_id="", caller_chain=None, caller_lan_ips=None, caller_rd_id="", caller_hostname=""):
    chain = []
    for x in list(caller_chain or []) + ([caller_machine_id] if caller_machine_id else []):
        s = str(x or "").strip()
        if s and s not in chain:
            chain.append(s)
    lans = _clean_lan_list(caller_lan_ips or [])
    rds = [str(caller_rd_id).strip()] if str(caller_rd_id or "").strip() else []
    hns = [str(caller_hostname).strip().lower()] if str(caller_hostname or "").strip() else []
    now = time.time()
    with rdesk_base._LOCK:
        _INCOMING_CTRL.update({"chain": chain, "lan_ips": lans, "rd_ids": rds, "hostnames": hns, "ts": now})
    try:
        p = _incoming_file_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "chain": chain, "lan_ips": lans, "rd_ids": rds, "hostnames": hns, "ts": now}, f, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        pass


def _win_agent_active_cm():
    """查询本机独立轻量远控组件（MajingRdeskAgent）的 /health，判断当前是否有活跃的入站远控会话。"""
    if sys.platform != "win32":
        return False, False
    try:
        aj = os.path.join(os.environ.get("LOCALAPPDATA") or "", "MajingRdeskAgent", "agent.json")
        if not os.path.isfile(aj):
            return False, False
        ag = json.loads(open(aj, "r", encoding="utf-8").read())
        port, tok = int(ag.get("port") or 0), str(ag.get("token") or "")
        if port <= 0 or not tok:
            return False, False
        s = socket.create_connection(("127.0.0.1", port), timeout=0.35)
        try:
            s.settimeout(0.5)
            s.sendall(("GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Majing-Token: %s\r\nConnection: close\r\n\r\n" % tok).encode("ascii"))
            resp = b""
            while len(resp) < 8192:
                ch = s.recv(2048)
                if not ch:
                    break
                resp += ch
        finally:
            s.close()
        body = resp.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in resp else b""
        hj = json.loads(body.decode("utf-8", "replace")) if body else {}
        return bool(hj.get("active_cm")), bool(hj.get("host_running"))
    except Exception:                                        # noqa: BLE001
        return False, False


def is_being_controlled():
    """判断本机当前是否正被他人远程桌面控制（覆盖工具箱自带宿主、独立轻量 Agent 以及 Linux RustDesk --cm）。"""
    now = time.time()
    if rdesk_host._host_alive():
        with rdesk_base._LOCK:
            ts = float(_INCOMING_CTRL.get("ts") or 0)
        if sys.platform != "win32" or _CM_PIDS or (ts > 0 and now - ts < 18.0):
            return True
    if sys.platform == "win32":
        active_cm, host_running = _win_agent_active_cm()
        if active_cm:
            return True
        if host_running:
            try:
                p = _incoming_file_path()
                if os.path.isfile(p):
                    d = json.loads(open(p, "r", encoding="utf-8").read())
                    if isinstance(d, dict) and now - float(d.get("ts") or 0) < 18.0:
                        return True
            except Exception:                                # noqa: BLE001
                pass
    elif sys.platform.startswith("linux"):
        try:
            r = subprocess.run(["pgrep", "-f", "rustdesk.*--cm"], capture_output=True, timeout=1.0)
            if r.returncode == 0 and (r.stdout or b"").strip():
                return True
        except Exception:                                    # noqa: BLE001
            pass
    return False


def active_incoming_info():
    """若本机当前正被远程桌面控制，返回当前控制链信息；否则返回空 dict。"""
    now = time.time()
    if rdesk_host._host_alive():
        with rdesk_base._LOCK:
            st = dict(_INCOMING_CTRL)
        if sys.platform != "win32" or _CM_PIDS or (now - float(st.get("ts") or 0) < 18.0):
            if st.get("chain") or st.get("lan_ips") or st.get("rd_ids"):
                return st
    try:
        p = _incoming_file_path()
        if os.path.isfile(p):
            d = json.loads(open(p, "r", encoding="utf-8").read())
            if isinstance(d, dict) and (now - float(d.get("ts") or 0) < 3600.0):
                active_cm, host_running = _win_agent_active_cm()
                if active_cm or (host_running and now - float(d.get("ts") or 0) < 18.0):
                    return d
    except Exception:                                        # noqa: BLE001
        pass
    return {}


def outgoing_control_chain():
    """本机向外发起远控时携带的控制链：把当前正在控制本机的上游链 + 本机 ID 一起透传，防止 A→B→C→A 多跳回环。"""
    inc = active_incoming_info()
    chain = []
    for x in list(inc.get("chain") or []) + [local_machine_id()]:
        s = str(x or "").strip()
        if s and s not in chain:
            chain.append(s)
    return chain


def _entities_match(a_mid, a_rd, a_lans, b_mid, b_rd, b_lans):
    if a_mid and b_mid and a_mid == b_mid:
        return True
    if a_rd and b_rd and a_rd == b_rd:
        return True
    sa, sb = set(_clean_lan_list(a_lans)), set(_clean_lan_list(b_lans))
    if sa and sb and (sa & sb):
        return True
    return False


def check_inbound_loopback(caller_machine_id="", caller_chain=None, caller_lan_ips=None, caller_rd_id=""):
    """被控端（A）收到主控（B）发来的 /prep 时校验是否构成回环控制。构成回环返回错误 dict，否则返回 None。"""
    my_id = local_machine_id()
    c_mid = str(caller_machine_id or "").strip()
    c_rd = str(caller_rd_id or "").strip()
    c_lans = _clean_lan_list(caller_lan_ips or [])
    c_chain = [str(x or "").strip() for x in (caller_chain or []) if str(x or "").strip()]

    if c_mid and c_mid == my_id:
        return {"ok": False, "loopback": True, "error": "不允许远程桌面控制本机自己（SSH 仍可正常使用）"}
    if my_id in c_chain:
        return {"ok": False, "loopback": True, "error": "不允许回环控制：当前存在循环远程桌面控制链（SSH 仍可正常使用）"}

    # 检查本机是否正主动控制着对方（A→B 正在进行中，B 不能反过来控制 A）
    for out in _prune_dead_outbound():
        if _entities_match(c_mid, c_rd, c_lans, out.get("machine_id"), out.get("rd_id"), out.get("lan_ips")):
            return {"ok": False, "loopback": True, "error": "不允许回环控制：对方当前正在远程控制本机桌面，请先断开原远控会话（SSH 仍可正常使用）"}
    return None


def forwarded_loopback(addr, jump=""):
    """写的是 127.0.0.1，其实是别的电脑：经跳板连反向隧道、或本机端口转发。连上后还会核对机器编号，真连到自己照样拦。"""
    h = str(addr.get("host") or "").strip().lower()
    if h not in ("127.0.0.1", "localhost", "::1"):
        return False
    return bool(addr.get("via") if "via" in addr else jump) or int(addr.get("port") or 22) != 22


def check_outbound_loopback(target_addrs=None, target_meta=None):
    """主控端发起远控前/拿到目标元数据后校验：
    1) 当本机当前正被远程桌面控制时，禁止再去远控任何其他主机（SSH 仍可正常使用）；
    2) 禁止远程桌面控制本机自己。"""
    if is_being_controlled():
        return {"ok": False, "loopback": True, "error": "本机当前正被远程桌面控制，暂不允许远控其他主机（SSH 仍可正常使用）"}

    me = local_identity()
    t_ips = []
    for a in (target_addrs or []):
        h = str(a.get("host") if isinstance(a, dict) else a or "").strip().lower()
        if h:
            t_ips.append(h)
    meta = target_meta if isinstance(target_meta, dict) else {}
    t_mid = str(meta.get("machine_id") or "").strip()
    t_rd = str(meta.get("rd_id") or "").strip()
    t_lans = _clean_lan_list(list(meta.get("lan_ips") or []) + t_ips)

    if any(ip in ("127.0.0.1", "localhost", "::1") for ip in t_ips):
        return {"ok": False, "loopback": True, "error": "不允许远程桌面控制本机自己（SSH 仍可正常使用）"}
    if _entities_match(me["machine_id"], me["rd_id"], me["lan_ips"], t_mid, t_rd, t_lans):
        return {"ok": False, "loopback": True, "error": "不允许远程桌面控制本机自己（SSH 仍可正常使用）"}
    return None


def check_remote_outbound_doc(doc, my_ident=None):
    """检查目标主机落盘的 rdesk_outbound.json，判断目标主机是否当前正在远控本机。"""
    if not isinstance(doc, dict):
        return None
    sessions = doc.get("sessions") or []
    if not isinstance(sessions, list) or not sessions:
        return None
    ts = float(doc.get("ts") or 0)
    if ts > 0 and abs(time.time() - ts) > 3600 * 12:
        return None
    me = my_ident or local_identity()
    my_chain = set(outgoing_control_chain())
    for s in sessions:
        if not isinstance(s, dict):
            continue
        if _entities_match(me["machine_id"], me["rd_id"], me["lan_ips"], s.get("machine_id"), s.get("rd_id"), s.get("lan_ips")):
            return {"ok": False, "loopback": True, "error": "不允许回环控制：目标主机当前正在远程控制本机桌面（SSH 仍可正常使用）"}
        smid = str(s.get("machine_id") or "").strip()
        if smid and smid in my_chain:
            return {"ok": False, "loopback": True, "error": "不允许回环控制：当前存在循环远程桌面控制链（SSH 仍可正常使用）"}
    return None
