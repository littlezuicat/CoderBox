# -*- coding: utf-8 -*-
"""本机回环桥：系统 sshd 登录进来的主控，通过它让正在运行的工具箱准备桌面。"""
import hmac
import json
import logging
import os
import secrets
import socket
import sys
import threading

from . import rdesk_base, rdesk_guard, rdesk_host


log = logging.getLogger("majing.rdesk")
_LOCAL_RPC_SOCK = None
_LOCAL_RPC_STOP = False
_LOCAL_RPC_TOKEN = ""


def _local_rpc_info_path():
    if sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "MajingToolbox")
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
        d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "rdesk_local.json")


def _rpc_send(conn, status, body=b""):
    hdr = (
        "HTTP/1.1 %s\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        "Content-Length: %d\r\n"
        "Connection: close\r\n\r\n"
    ) % (status, len(body))
    try:
        conn.sendall(hdr.encode("ascii") + body)
    except OSError:
        pass


def _rpc_handle(conn, tok):
    try:
        conn.settimeout(5.0)
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 8192:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
        if b"\r\n\r\n" not in buf:
            _rpc_send(conn, "400 Bad Request")
            return
        head_raw, rest = buf.split(b"\r\n\r\n", 1)
        lines = head_raw.decode("iso-8859-1", "replace").split("\r\n")
        parts = lines[0].split()
        if len(parts) < 2:
            _rpc_send(conn, "400 Bad Request")
            return
        method, path = parts[0].upper(), parts[1].split("?", 1)[0]
        if path not in ("/prep", "/health", "/stop"):
            _rpc_send(conn, "404 Not Found")
            return
        hdrs = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        got_tok = hdrs.get("x-majing-token", "")
        if not got_tok or not hmac.compare_digest(got_tok, tok):
            _rpc_send(conn, "403 Forbidden")
            return
        if path == "/health":
            _rpc_send(conn, "200 OK", json.dumps({"ok": True, "hud": True, "agent_ver": rdesk_base.AGENT_VERSION, "host_running": rdesk_host._host_alive(), "active_cm": bool(rdesk_guard._CM_PIDS)}).encode("utf-8"))
            return
        if method != "POST":
            _rpc_send(conn, "405 Method Not Allowed")
            return
        if path == "/stop":
            rdesk_host.stop_host()
            _rpc_send(conn, "200 OK", b'{"ok":true}')
            return
        clen = min(max(int(hdrs.get("content-length") or 0), 0), 262144)
        body = rest[:clen]
        while len(body) < clen:
            chunk = conn.recv(clen - len(body))
            if not chunk:
                break
            body += chunk
        try:
            req_obj = json.loads(body.decode("utf-8", "replace")) if body else {}
            if not isinstance(req_obj, dict):
                req_obj = {}
            av_rgb = None
            av_sz = int(req_obj.get("caller_avatar_size") or 0)
            av_b64 = str(req_obj.get("caller_avatar_rgb") or "").strip()
            if av_b64 and av_sz > 0:
                try:
                    import base64 as _b64
                    av_rgb = _b64.b64decode(av_b64)
                except Exception:                            # noqa: BLE001
                    av_rgb = None
            res = rdesk_host.prepare_host(
                caller_public_ip=str(req_obj.get("caller_ip") or "").strip(),
                caller_lan_ips=req_obj.get("caller_lan_ips") or [],
                rev_port=int(req_obj.get("rev_port") or 0),
                rev_token=str(req_obj.get("rev_token") or "").strip(),
                caller_name=str(req_obj.get("caller_name") or "").strip(),
                caller_avatar=str(req_obj.get("caller_avatar") or "").strip(),
                caller_avatar_rgb=av_rgb,
                caller_avatar_size=av_sz,
                caller_machine_id=str(req_obj.get("caller_machine_id") or "").strip(),
                caller_chain=req_obj.get("caller_chain") or [],
                caller_rd_id=str(req_obj.get("caller_rd_id") or "").strip(),
                caller_hostname=str(req_obj.get("caller_hostname") or "").strip(),
            )
        except Exception as e:                               # noqa: BLE001
            res = {"ok": False, "error": "准备远程桌面失败：%s" % e}
        _rpc_send(conn, "200 OK", json.dumps(res, ensure_ascii=False).encode("utf-8"))
    except Exception:                                        # noqa: BLE001
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def start_local_rpc():
    """启动本机回环控制口（仅 127.0.0.1 + 随机 32 字节密钥，纯 socket 实现免新增打包依赖）：
    让经系统 OpenSSH 连入的同机/局域网主机（Windows / macOS）也能通知正在桌面会话运行的工具箱按需拉起便携远程桌面。"""
    global _LOCAL_RPC_SOCK, _LOCAL_RPC_STOP, _LOCAL_RPC_TOKEN
    if sys.platform not in ("win32", "darwin"):
        return
    with rdesk_base._LOCK:
        if _LOCAL_RPC_SOCK is not None:
            return
        tok = secrets.token_urlsafe(24)
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(8)
            srv.settimeout(1.0)
            port = srv.getsockname()[1]
            _LOCAL_RPC_SOCK = srv
            _LOCAL_RPC_STOP = False
            _LOCAL_RPC_TOKEN = tok
            p = _local_rpc_info_path()
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"port": port, "token": tok, "pid": os.getpid(), "hud": True, "agent_ver": rdesk_base.AGENT_VERSION}, f)
            if sys.platform != "win32":
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
            os.replace(tmp, p)

            def _serve():
                while not _LOCAL_RPC_STOP:
                    try:
                        conn, _addr = srv.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    threading.Thread(target=_rpc_handle, args=(conn, tok), daemon=True).start()

            threading.Thread(target=_serve, daemon=True).start()
            log.info("远程桌面本地回环桥已就绪：127.0.0.1:%d", port)
        except Exception as e:                               # noqa: BLE001
            log.warning("启动远程桌面本地回环桥失败：%s", e)


def stop_local_rpc():
    global _LOCAL_RPC_SOCK, _LOCAL_RPC_STOP, _LOCAL_RPC_TOKEN
    with rdesk_base._LOCK:
        _LOCAL_RPC_STOP = True
        srv = _LOCAL_RPC_SOCK
        _LOCAL_RPC_SOCK = None
        _LOCAL_RPC_TOKEN = ""
    if srv is not None:
        try:
            srv.close()
        except OSError:
            pass
    try:
        os.remove(_local_rpc_info_path())
    except OSError:
        pass
    try:
        os.remove(rdesk_guard._outbound_file_path())
    except OSError:
        pass
    rdesk_guard._clear_incoming_state()
