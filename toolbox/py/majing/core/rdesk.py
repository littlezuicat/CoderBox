# -*- coding: utf-8 -*-
"""内置远程桌面（基于开源 RustDesk 1.5.5，AGPL-3.0）：完全隔离运行，不触碰本机原有 RustDesk 配置。

设计要点：
  · 零按需下载：rustdesk-1.5.5-x86_64.exe 内置在 MajingToolbox.exe 运行时层（sys._MEIPASS/rustdesk/），
    日常负载包更新不受体积影响；首次使用时自解压到 %LOCALAPPDATA%\\MajingToolbox\\rustdesk_home\\。
  · 纯便携零管理员：按需隐藏启动 `rustdesk.exe --server`，每次共享会话生成随机临时密码并只经已授权的
    码境加密 SSH 通道（或同机 Session-1 本地回环桥）下发；撤销授权或退出工具箱时立刻停止进程并清空临时密码。
  · 自建中控：固定指向 todesk.zuicat.cn（AliDNS 直解析避开 Clash Fake-IP），只对 jing 中转做单路并发保护，
    P2P 与同局域网直连完全不限并发且 0 消耗 jing 带宽。
  · Windows 静默自动绕过 TUN：启动及公网直连检测到 Clash/Mihomo 等 TUN 虚拟网卡时，通过 UAC 临时写入 /32
    物理网卡路由（ActiveStore，重启自动失效），不改动任何代理配置即可让 P2P 打洞正常穿透。
"""
import ctypes
import hmac
import ipaddress
import json
import logging
import os
import platform
import queue
import re
import secrets
import shutil
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from . import rdesk_viewer

log = logging.getLogger("majing.rdesk")

SERVER_DOMAIN = os.environ.get("MAJING_RDESK_DOMAIN") or "todesk.zuicat.cn"
SERVER_FALLBACK_IP = os.environ.get("MAJING_RDESK_IP") or "82.157.113.47"


def _server_key():
    """自建中控的公钥，不进仓库：打包时由 rdesk.key 带上（见 docs 里的打包与更新）。没有它时内网直连照常，公网打洞和中转用不了。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "rdesk.key"), encoding="ascii") as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ""


SERVER_KEY = os.environ.get("MAJING_RDESK_KEY") or _server_key()
RUSTDESK_VER = "1.5.5"
RUSTDESK_BIN_NAME = "rustdesk-1.5.5-x86_64.exe"
AGENT_VERSION = "1.1.2"
DIRECT_PORT = 21118
RELAY_PORT = 21117
REND_PORT = 21116
FIRST_WORD = 5.0        # 接到对方桌面后，这么多秒没开口就换一条
SETTLED = 4.0           # 接上不到这么多秒就断的，不当成对方点了断开
VIEWER_IDLE = 10.0      # 原版客户端看着时，对方这么多秒没动静就断开让它重连


def _mac_arch_dmg():
    try:
        m = os.uname().machine.lower()
    except Exception:
        m = ""
    return "rustdesk-%s-aarch64.dmg" % RUSTDESK_VER if m in ("arm64", "aarch64") else ("rustdesk-%s-x86_64.dmg" % RUSTDESK_VER)

NOWIN = 0x08000000 if sys.platform == "win32" else 0
NEW_PGROUP = 0x00000200 if sys.platform == "win32" else 0
TUN_NAME_RE = re.compile(r"Mihomo|Clash|Wintun|TUN|TAP|WireGuard|Tailscale|ZeroTier|WSL|vEthernet|Meta", re.I)
IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")

_LOCK = threading.RLock()
_DNS_CACHE = {"ip": "", "ts": 0.0}
_PUB_CACHE = {"ip": "", "ts": 0.0}
_NET_PROBE_CACHE = {"val": None, "ts": 0.0}
_TUN_ALIAS_RE = re.compile(r"Mihomo|Clash|Wintun|TUN|TAP|Meta", re.I)
_HOST_PROC = None
_HOST_PW = ""
_HOST_ID = ""
_HOST_ID_ENC = ""     # 读到上面那个 ID 时配置文件里的 enc_id；RustDesk 会自己换 ID，这个变了就要重读
_LAST_RATE = {}        # (session_key, 连接方式) -> 上次稳定下来的码率 kbps：下次从这里开始，不用再堵一回
_CORE_OFFLINE = {}     # session_key -> 时间：中控说对方的 ID 不在线
_BYPASSED_IPS = set()
_AUTO_BYPASS_TRIED = False
_LOCAL_RPC_SOCK = None
_LOCAL_RPC_STOP = False
_LOCAL_RPC_TOKEN = ""
_REV_BRIDGES = []
_REV_SLOT = 2
_NO_CLIP = {}      # session_key -> 时间：上次断在接收对方的大图片上，短时间内重连先不同步剪贴板
_EMBED_PROCS = {}  # session_key -> subprocess.Popen (自编译无头 RustDesk 协议核心)
_LAST_CALLER = {"name": "", "avatar": "", "avatar_rgb": None, "avatar_size": 0}
_CM_WATCHER_ON = False
_CM_PIDS = set()
_CM_FAST_UNTIL = 0.0


# ------------------------------------------------------------------ 路径与隔离环境
def home_dir():
    # 注意：macOS 版 RustDesk 内部对配置目录路径执行 `replace("Application Support", "Preferences")`，
    # 若 HOME 自身含 "Application Support" 会把整段 HOME 替换跑偏导致读不到 RustDesk2.toml；
    # 因此 macOS 固定放在 ~/.local/share/MajingToolbox/rustdesk_home（与 payload 目录一致且不含该字样）。
    if sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), ".local", "share", "MajingToolbox", "rustdesk_home")
    else:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
        d = os.path.join(base, "MajingToolbox", "rustdesk_home")
    os.makedirs(d, exist_ok=True)
    return d


def _cfg_dir():
    if sys.platform == "darwin":
        d = os.path.join(home_dir(), "Library", "Preferences", "com.carriez.RustDesk")
    else:
        d = os.path.join(home_dir(), "AppData", "Roaming", "RustDesk", "config")
    os.makedirs(d, exist_ok=True)
    return d


def _unpacked_app():
    return os.path.join(home_dir(), "RustDesk.app")


def _unpacked_exe():
    if sys.platform == "darwin":
        return os.path.join(_unpacked_app(), "Contents", "MacOS", "RustDesk")
    return os.path.join(home_dir(), "AppData", "Local", "rustdesk", "rustdesk.exe")


def _ver_marker():
    return os.path.join(home_dir(), ".rdesk_ver")


def bundled_installer():
    """查找内置的 RustDesk 二进制/安装包（Windows: rustdesk-1.5.5-x86_64.exe；macOS: 对应架构 .dmg 或 .app）。"""
    env_p = os.environ.get("MAJING_RUSTDESK_EXE") or os.environ.get("MAJING_RUSTDESK_DMG")
    if env_p and os.path.isfile(env_p):
        return env_p
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    meipass = getattr(sys, "_MEIPASS", None)
    if sys.platform == "darwin":
        dmg_name = _mac_arch_dmg()
        dirs = []
        if meipass:
            dirs.append(os.path.join(meipass, "rustdesk"))
        dirs.append(os.path.join(root, "stage", "rustdesk"))
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            dirs.append(os.path.join(exe_dir, "rustdesk"))
            dirs.append(os.path.abspath(os.path.join(exe_dir, "..", "Resources", "rustdesk")))
        for d in dirs:
            p_dmg = os.path.join(d, dmg_name)
            if os.path.isfile(p_dmg):
                return p_dmg
            p_app = os.path.join(d, "RustDesk.app", "Contents", "MacOS", "RustDesk")
            if os.path.isfile(p_app):
                return p_app
        sys_app = "/Applications/RustDesk.app/Contents/MacOS/RustDesk"
        if os.path.isfile(sys_app):
            return sys_app
        return ""
    cands = []
    if meipass:
        cands.append(os.path.join(meipass, "rustdesk", RUSTDESK_BIN_NAME))
    cands.append(os.path.join(root, "stage", "rustdesk", RUSTDESK_BIN_NAME))
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), "rustdesk", RUSTDESK_BIN_NAME))
    for p in cands:
        if os.path.isfile(p):
            return p
    return ""


def embedded_core_exe():
    """查找自编译的无头 RustDesk 1.5.5 协议核心（majing_rdesk_core），直出 WebCodecs Canvas，不再依赖外部 rustdesk.exe。"""
    env_p = os.environ.get("MAJING_RDESK_CORE")
    if env_p and os.path.isfile(env_p):
        return env_p
    here = os.path.dirname(os.path.abspath(__file__))
    name = "majing_rdesk_core.exe" if sys.platform == "win32" else "majing_rdesk_core"
    cands = [
        os.path.join(here, "..", "bin", name),
        os.path.join(here, "..", "..", "..", "rdesk_core", "target", "release", name),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "majing", "bin", name))
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "majing", "bin", name))
        cands.append(os.path.join(os.path.dirname(os.path.abspath(sys.executable)), name))
    for p in cands:
        ap = os.path.abspath(p)
        if os.path.isfile(ap):
            if sys.platform != "win32" and not os.access(ap, os.X_OK):
                try:
                    os.chmod(ap, 0o755)
                except OSError:
                    pass
            return ap
    return ""


def available():
    """本机是否具备可用的内置远程桌面组件（支持自编译无头核心及原有二进制）。"""
    if sys.platform not in ("win32", "darwin") and not sys.platform.startswith("linux"):
        return False
    return bool(embedded_core_exe() or bundled_installer() or os.path.isfile(_unpacked_exe()))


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
    with _LOCK:
        p = _EMBED_PROCS.pop(skey, None)
        _ACTIVE_OUTBOUND.pop(skey, None)
    _sync_outbound_file()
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


# ------------------------------------------------------------------ 远程桌面防回环控制（仅限制远程桌面，不影响 SSH）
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
        rd_id = str(get_rd_id() or "").strip()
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
    with _LOCK:
        for k in list(_ACTIVE_OUTBOUND.keys()):
            p = _EMBED_PROCS.get(k)
            if p is None or p.poll() is not None:
                _ACTIVE_OUTBOUND.pop(k, None)
                if p is not None and p.poll() is not None:
                    _EMBED_PROCS.pop(k, None)
                changed = True
        snap = list(_ACTIVE_OUTBOUND.values())
    if changed:
        _sync_outbound_file()
    return snap


def _sync_outbound_file():
    p = _outbound_file_path()
    try:
        with _LOCK:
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
    with _LOCK:
        _ACTIVE_OUTBOUND[skey] = entry
    _sync_outbound_file()


def _clear_incoming_state():
    with _LOCK:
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
    with _LOCK:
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
    if _host_alive():
        with _LOCK:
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
    if _host_alive():
        with _LOCK:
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


def viewer_session(session_key):
    """这台主机开着的原版远控窗口；没开就是 None。"""
    with _LOCK:
        p = _EMBED_PROCS.get(str(session_key or ""))
    return p if isinstance(p, rdesk_viewer.ViewerSession) and p.poll() is None else None


def close_all_embedded():
    with _LOCK:
        keys = list(_EMBED_PROCS.keys())
    for k in keys:
        close_embedded_client(k)


def rd_env():
    """完全隔离的环境变量：不触碰用户原有 RustDesk 配置（Windows 隔离 USERPROFILE/APPDATA，macOS 隔离 HOME）。"""
    h = home_dir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI") and k != "_MEIPASS2"}
    if sys.platform == "darwin":
        env["HOME"] = h
        os.makedirs(os.path.join(h, "Library", "Preferences", "com.carriez.RustDesk"), exist_ok=True)
        return env
    env["USERPROFILE"] = h
    env["APPDATA"] = os.path.join(h, "AppData", "Roaming")
    env["LOCALAPPDATA"] = os.path.join(h, "AppData", "Local")
    os.makedirs(env["APPDATA"], exist_ok=True)
    os.makedirs(env["LOCALAPPDATA"], exist_ok=True)
    return env


_MAC_FRESH = (0.0, False, False)
_MAC_JS = """ObjC.bindFunction("CGPreflightScreenCaptureAccess",["bool",[]]);ObjC.bindFunction("AXIsProcessTrusted",["bool",[]]);
[$.CGPreflightScreenCaptureAccess(),$.AXIsProcessTrusted()].map(Number).join(" ")"""


def _mac_fresh_permissions():
    """新起一个小进程问一遍：刚授权时本进程读到的还是旧结果，要重启才变，而新起的进程（远程桌面被控端也是）马上就有权限。"""
    global _MAC_FRESH
    if time.time() - _MAC_FRESH[0] < 1:
        return _MAC_FRESH[1:]
    screen = ax = False
    try:
        out = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_JS], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=5).stdout.split()
        screen, ax = out[0] == "1", out[1] == "1"
    except Exception as e:                                   # noqa: BLE001
        log.info("新进程查 Mac 权限失败：%s", e)
    _MAC_FRESH = (time.time(), screen, ax)
    return screen, ax


def _mac_version():
    try:
        return tuple(int(x) for x in (platform.mac_ver()[0] or "0").split(".")[:2])
    except ValueError:
        return (0,)


def mac_permissions():
    """macOS 检查屏幕录制和辅助功能权限；其他平台恒返回 True。
    ax_name / screen_name 是这个系统版本里设置页的名字；ax_add：27.3 起系统不再替程序登记，要用户点「+」自己加。"""
    if sys.platform != "darwin":
        return {"supported": False, "screen": True, "accessibility": True}
    screen = True
    accessibility = True
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        screen = bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:
        pass
    try:
        ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        accessibility = bool(ax.AXIsProcessTrusted())
    except Exception:
        pass
    if not (screen and accessibility):
        fresh = _mac_fresh_permissions()
        screen, accessibility = screen or fresh[0], accessibility or fresh[1]
    ver = _mac_version()
    return {"supported": True, "screen": screen, "accessibility": accessibility, "ax_add": ver >= (27, 3),
            "ax_name": "系统与 App 保护覆盖" if ver >= (27, 3) else "辅助功能",
            "screen_name": "录屏与系统录音" if ver >= (15,) else "屏幕录制"}


def open_mac_privacy(kind="screen"):
    """macOS 一键跳转「系统设置 → 隐私与安全性」对应权限页（屏幕录制 / 辅助功能）。"""
    if sys.platform != "darwin":
        return {"ok": False, "error": "仅 macOS 支持"}
    url = (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        if kind == "accessibility"
        else "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
    )
    try:
        if kind == "screen":
            try:
                cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
                cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
                cg.CGRequestScreenCaptureAccess()
            except Exception:
                pass
        else:
            try:                                             # 27.3 以前：不申请一次，工具箱不会出现在列表里，用户找不到它
                opts = __import__("Foundation").NSDictionary.dictionaryWithObject_forKey_(True, "AXTrustedCheckOptionPrompt")
                ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
                ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
                ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
                ax.AXIsProcessTrustedWithOptions(__import__("objc").pyobjc_id(opts))
            except Exception as e:                           # noqa: BLE001
                log.warning("申请辅助功能权限失败：%s", e)
        subprocess.Popen(["open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ 真实 DNS 与公网出口 IP（防 Fake-IP）
def _is_valid_public_ipv4(ip):
    if not ip or not IPV4_RE.match(ip):
        return False
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved:
        return False
    # 排除 Clash Fake-IP 网段 198.18.0.0/15
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return True


def _is_fake_ip(ip):
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network("198.18.0.0/15")
    except ValueError:
        return False


def _dns_a_direct(domain, server="223.5.5.5", timeout=1.5):
    """直接发 UDP DNS A 查询到公共 DNS，避免拿到 Clash Fake-IP（198.18.x.x）。"""
    tid = secrets.randbelow(65535)
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.strip(".").split(".")) + b"\x00"
    pkt = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (server, 53))
        resp, _ = s.recvfrom(512)
    finally:
        s.close()
    if len(resp) < 12 or struct.unpack("!H", resp[:2])[0] != tid:
        return ""
    qdcount, ancount = struct.unpack("!HH", resp[4:8])
    pos = 12
    # 跳过 Question 区
    for _ in range(qdcount):
        while pos < len(resp) and resp[pos] != 0:
            if resp[pos] & 0xC0 == 0xC0:
                pos += 2
                break
            pos += resp[pos] + 1
        else:
            pos += 1
        pos += 4
    # 读取 Answer 区里的第一个 A 记录
    for _ in range(ancount):
        if pos >= len(resp):
            break
        if resp[pos] & 0xC0 == 0xC0:
            pos += 2
        else:
            while pos < len(resp) and resp[pos] != 0:
                pos += resp[pos] + 1
            pos += 1
        if pos + 10 > len(resp):
            break
        rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", resp[pos:pos + 10])
        pos += 10
        if rtype == 1 and rclass == 1 and rdlen == 4 and pos + 4 <= len(resp):
            ip = socket.inet_ntoa(resp[pos:pos + 4])
            if _is_valid_public_ipv4(ip):
                return ip
        pos += rdlen
    return ""


def link_tier(mode, peer_ip):
    """远程桌面码率/帧率上限，延迟优先：码率封顶在链路带宽以下，数据就不会在路上排队。
    返回 (kbps, 帧率, 档位名)。
    - 同一个路由器下（对端和本机同一 /24，且是 192.168/172.16 家用网段）：50 Mbps / 60 帧
    - 其它内网直连（跨网段内网、跨路由器的反向内网桥）：30 Mbps / 60 帧
    - 公网（P2P / 中转）：带宽 1.5 Mbps，留两成余量给突发帧和协议开销 → 1.2 Mbps / 30 帧"""
    dbg = os.environ.get("MAJING_RD_KBPS", "").strip()   # 调试用：强制码率上限（kbps）
    if dbg.isdigit() and int(dbg) > 0:
        return int(dbg), (30 if mode != "lan" else 60), "调试"
    if mode != "lan":
        return 1200, 30, "公网"
    try:
        import ipaddress
        from . import sshserver
        pip = ipaddress.ip_address((peer_ip or "").strip())
        home = any(pip in ipaddress.ip_network(n) for n in ("192.168.0.0/16", "172.16.0.0/12"))
        if home:
            for ip in sshserver.local_ips():
                try:
                    if pip in ipaddress.ip_network(ip + "/24", strict=False):
                        return 50000, 60, "路由器内网"
                except ValueError:
                    pass
    except Exception:
        pass
    return 30000, 60, "跨网段内网"


def resolve_server_ip(force=False):
    """获取中控服务器真实公网 IP（优先 AliDNS 直解，过滤 Fake-IP，兜底 82.157.113.47）。"""
    now = time.time()
    if not force and _DNS_CACHE["ip"] and (now - _DNS_CACHE["ts"]) < 600:
        return _DNS_CACHE["ip"]
    ip = ""
    if _is_valid_public_ipv4(SERVER_DOMAIN):
        ip = SERVER_DOMAIN
    else:
        for dns_srv in ("223.5.5.5", "119.29.29.29"):
            try:
                ip = _dns_a_direct(SERVER_DOMAIN, dns_srv, timeout=1.2)
                if ip:
                    break
            except Exception:
                pass
        if not ip:
            try:
                cand = socket.gethostbyname(SERVER_DOMAIN)
                if _is_valid_public_ipv4(cand):
                    ip = cand
            except Exception:
                pass
    ip = ip or SERVER_FALLBACK_IP
    _DNS_CACHE["ip"] = ip
    _DNS_CACHE["ts"] = now
    return ip


def detect_public_ip(force=False):
    """通过 jing:21117/myip 探测本机真实公网出口 IP（绕过 TUN 时拿到真实宽带/校网出口 IP，用于对端 P2P 绕 TUN）。"""
    now = time.time()
    if not force and _PUB_CACHE["ip"] and (now - _PUB_CACHE["ts"]) < 180:
        return _PUB_CACHE["ip"]
    srv = resolve_server_ip()
    try:
        req = urllib.request.Request("http://%s:%d/myip" % (srv, RELAY_PORT), headers={"User-Agent": "MajingToolbox"})
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(req, timeout=2.5) as r:
            ip = r.read(64).decode("ascii", "ignore").strip()
        if _is_valid_public_ipv4(ip):
            _PUB_CACHE["ip"] = ip
            _PUB_CACHE["ts"] = now
            return ip
    except Exception:
        pass
    return _PUB_CACHE["ip"] or ""


# ------------------------------------------------------------------ Windows 管理员与 TUN 绕过热修复
def is_admin():
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _ps_json(script, timeout=8):
    if sys.platform != "win32":
        return None
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NOWIN,
        )
        out = (r.stdout or "").strip()
        if not out:
            return None
        return json.loads(out)
    except Exception as e:
        log.debug("ps_json failed: %s", e)
        return None


def _get_best_if_index(ip_str):
    """调用 Windows iphlpapi.GetBestInterface（<1ms，零子进程）查某 IPv4 地址实际出站网卡索引。"""
    if sys.platform != "win32" or not IPV4_RE.match(ip_str or ""):
        return -1
    try:
        packed = struct.unpack("<I", socket.inet_aton(ip_str))[0]
        idx = ctypes.c_ulong(0)
        rc = ctypes.windll.iphlpapi.GetBestInterface(ctypes.c_ulong(packed), ctypes.byref(idx))
        return int(idx.value) if rc == 0 else -1
    except Exception:
        return -1


def _mac_route_command(*argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=3)
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _mac_route_interface(ip):
    output = _mac_route_command("/sbin/route", "-n", "get", "-inet", ip)
    match = re.search(r"^\s*interface:\s*(\S+)", output, re.M)
    return match.group(1) if match else ""


def _mac_network_probe():
    routes = _mac_route_command("/usr/sbin/netstat", "-rn", "-f", "inet")
    phy, gateway, tun = "", "", set()
    for line in routes.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        dest, gw, flags, interface = parts[:4]
        if not phy and dest == "default" and "G" in flags and re.fullmatch(r"en[0-9]+", interface) and IPV4_RE.fullmatch(gw):
            phy, gateway = interface, gw
        if re.fullmatch(r"utun[0-9]+", interface) and (dest in ("default", "0/1", "128.0/1") or dest.startswith(("198.18.", "198.19."))):
            tun.add(interface)
    server = resolve_server_ip()
    current = _mac_route_interface(server)
    if current.startswith("utun"):
        tun.add(current)
    return {"tun_active": bool(tun), "tun_ifs": sorted(tun), "phys_if": phy, "phys_alias": phy, "phys_gw": gateway,
            "server_ip": server, "server_bypassed": not tun or bool(current and current not in tun)}


def _mac_apply_tun_bypass(extra_ips, prompt):
    probe = network_probe()
    targets = list(dict.fromkeys(ip for ip in [probe["server_ip"], *(extra_ips or [])] if _is_valid_public_ipv4(ip)))
    tun = probe["tun_ifs"]
    if not tun:
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True}
    need = [ip for ip in targets if not _ip_is_bypassed(ip, tun)]
    if not need:
        return {"ok": True, "tun_active": True, "bypassed": True, "already": True, "ips": targets}
    gw = probe["phys_gw"]
    if not gw:
        return {"ok": False, "tun_active": True, "bypassed": False, "error": "未找到物理默认网关"}
    if not prompt and not is_admin():
        return {"ok": False, "tun_active": True, "bypassed": False, "need_uac": True, "error": "绕过 TUN 需要 macOS 管理员授权"}

    commands = [["/sbin/route", "-n", "add", "-host", ip, gw] for ip in need]
    try:
        if is_admin():
            for argv in commands:
                subprocess.run(argv, capture_output=True, timeout=5)
        else:
            cmd = "; ".join(shlex.join(argv) for argv in commands)
            script = "do shell script " + json.dumps(cmd) + " with administrator privileges"
            subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.info("macOS TUN 路由配置失败：%s", exc)
    ok = all(_mac_route_interface(ip) == probe["phys_alias"] for ip in targets)
    _PUB_CACHE["ts"] = 0.0
    return {"ok": ok, "tun_active": True, "bypassed": ok, "ips": targets,
            "error": "" if ok else "未能将远程桌面流量切换至物理网卡"}


def _win_network_probe_fast():
    """纯 Win32 iphlpapi 探测默认网关与 TUN 接口（~1-3ms，零 PowerShell 子进程）。"""
    from ctypes import wintypes
    iphlp = ctypes.windll.iphlpapi
    iphlp.GetIpForwardTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    iphlp.GetIpAddrTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    iphlp.ConvertInterfaceIndexToLuid.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_uint64)]
    iphlp.ConvertInterfaceLuidToAlias.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.LPWSTR, ctypes.c_size_t]

    alias_cache = {}

    def _alias(idx):
        if idx in alias_cache:
            return alias_cache[idx]
        luid = ctypes.c_uint64(0)
        name = ""
        if iphlp.ConvertInterfaceIndexToLuid(wintypes.DWORD(idx), ctypes.byref(luid)) == 0:
            buf = ctypes.create_unicode_buffer(257)
            if iphlp.ConvertInterfaceLuidToAlias(ctypes.byref(luid), buf, 257) == 0:
                name = buf.value
        alias_cache[idx] = name
        return name

    tun_ifs = set()
    sz = wintypes.DWORD(0)
    iphlp.GetIpAddrTable(None, ctypes.byref(sz), False)
    if sz.value >= 4:
        buf = (ctypes.c_ubyte * sz.value)()
        if iphlp.GetIpAddrTable(buf, ctypes.byref(sz), False) == 0:
            raw = bytes(buf)
            cnt = struct.unpack_from("<I", raw, 0)[0]
            for i in range(cnt):
                off = 4 + i * 24
                if off + 24 > len(raw):
                    break
                dw_addr, dw_idx = struct.unpack_from("<II", raw, off)
                ip_s = socket.inet_ntoa(struct.pack("<I", dw_addr))
                al = _alias(dw_idx)
                if ip_s.startswith("198.18.") or _TUN_ALIAS_RE.search(al):
                    tun_ifs.add(int(dw_idx))

    tun_routes = 0
    phys_cands = []
    sz2 = wintypes.DWORD(0)
    iphlp.GetIpForwardTable(None, ctypes.byref(sz2), False)
    if sz2.value >= 4:
        buf2 = (ctypes.c_ubyte * sz2.value)()
        if iphlp.GetIpForwardTable(buf2, ctypes.byref(sz2), False) == 0:
            raw2 = bytes(buf2)
            cnt2 = struct.unpack_from("<I", raw2, 0)[0]
            for i in range(cnt2):
                off = 4 + i * 56
                if off + 56 > len(raw2):
                    break
                dest, mask, _pol, nhop, if_idx, _ty, _pr, _age, _as, m1 = struct.unpack_from("<10I", raw2, off)
                if dest != 0 or mask != 0:
                    continue
                gw = socket.inet_ntoa(struct.pack("<I", nhop))
                al = _alias(if_idx)
                if gw.startswith("198.18.") or _TUN_ALIAS_RE.search(al):
                    tun_routes += 1
                    tun_ifs.add(int(if_idx))
                elif gw != "0.0.0.0" and not TUN_NAME_RE.search(al):
                    phys_cands.append((m1, int(if_idx), al, gw))

    phys_cands.sort(key=lambda x: x[0])
    phys_if, phys_alias, phys_gw = (-1, "", "")
    if phys_cands:
        _, phys_if, phys_alias, phys_gw = phys_cands[0]
    tun_list = sorted(tun_ifs)
    tun_active = tun_routes > 0
    srv_ip = resolve_server_ip()
    srv_if = _get_best_if_index(srv_ip)
    return {
        "tun_active": tun_active,
        "tun_ifs": tun_list,
        "phys_if": phys_if,
        "phys_alias": phys_alias,
        "phys_gw": phys_gw,
        "server_ip": srv_ip,
        "server_bypassed": (not tun_active) or (srv_if > 0 and srv_if not in tun_list),
    }


def network_probe(force=False):
    """探测默认网关、TUN 虚拟网卡以及中控的实际出站接口。"""
    if sys.platform == "darwin":
        return _mac_network_probe()
    if sys.platform != "win32":
        return {"tun_active": False, "phys_if": -1, "phys_alias": "", "phys_gw": "", "tun_ifs": [], "server_bypassed": True}
    now = time.time()
    if not force and _NET_PROBE_CACHE["val"] is not None and (now - _NET_PROBE_CACHE["ts"]) < 10.0:
        return dict(_NET_PROBE_CACHE["val"])
    try:
        res = _win_network_probe_fast()
        _NET_PROBE_CACHE["val"] = res
        _NET_PROBE_CACHE["ts"] = now
        return dict(res)
    except Exception as e:
        log.debug("win_network_probe_fast fallback: %s", e)
    ps = r"""
$routes = Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue
$tunIfs = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
  Where-Object { $_.IPAddress -like '198.18.*' -or $_.InterfaceAlias -match 'Mihomo|Clash|Wintun|TUN|TAP|Meta' } |
  Select-Object -ExpandProperty InterfaceIndex -Unique)
$tunRoutes = @($routes | Where-Object { $_.NextHop -like '198.18.*' -or $_.InterfaceAlias -match 'Mihomo|Clash|Wintun|TUN|TAP|Meta' })
foreach ($r in $tunRoutes) { if ($tunIfs -notcontains $r.InterfaceIndex) { $tunIfs += $r.InterfaceIndex } }
$phys = $routes | Where-Object {
  $_.NextHop -ne '0.0.0.0' -and $_.NextHop -notlike '198.18.*' -and
  $_.InterfaceAlias -notmatch 'Mihomo|Clash|Wintun|TUN|TAP|WireGuard|Tailscale|ZeroTier|WSL|vEthernet|Meta'
} | Sort-Object { $_.RouteMetric + $_.InterfaceMetric } | Select-Object -First 1
@{
  tun_active = ($tunRoutes.Count -gt 0)
  tun_ifs = @($tunIfs)
  phys_if = $(if ($phys) { [int]$phys.InterfaceIndex } else { -1 })
  phys_alias = $(if ($phys) { [string]$phys.InterfaceAlias } else { '' })
  phys_gw = $(if ($phys) { [string]$phys.NextHop } else { '' })
} | ConvertTo-Json -Compress
"""
    d = _ps_json(ps, timeout=6) or {}
    tun_ifs = [int(x) for x in (d.get("tun_ifs") or [])]
    tun_active = bool(d.get("tun_active"))
    srv_ip = resolve_server_ip()
    srv_if = _get_best_if_index(srv_ip)
    server_bypassed = (not tun_active) or (srv_if > 0 and srv_if not in tun_ifs)
    res = {
        "tun_active": tun_active,
        "tun_ifs": tun_ifs,
        "phys_if": int(d.get("phys_if", -1)),
        "phys_alias": str(d.get("phys_alias") or ""),
        "phys_gw": str(d.get("phys_gw") or ""),
        "server_ip": srv_ip,
        "server_bypassed": server_bypassed,
    }
    _NET_PROBE_CACHE["val"] = res
    _NET_PROBE_CACHE["ts"] = now
    return dict(res)


def _ip_is_bypassed(ip_str, tun_ifs):
    if not tun_ifs:
        return True
    if sys.platform == "darwin":
        interface = _mac_route_interface(ip_str)
        return bool(interface and not interface.startswith("utun"))
    idx = _get_best_if_index(ip_str)
    return idx > 0 and idx not in tun_ifs


def _run_elevated_ps(ps_path, timeout=45):
    """以管理员权限（UAC）静默执行临时 PowerShell 脚本并等待完成。返回 (launched, exit_code)。"""
    # 使用 PowerShell Start-Process -Verb RunAs -Wait，方便准确拿到退出码并处理取消 UAC
    wrapper = (
        "$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -WindowStyle Hidden -Wait -PassThru "
        "-ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File','%s'); "
        "exit $p.ExitCode"
    ) % ps_path.replace("'", "''")
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapper],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NOWIN,
        )
        return r.returncode == 0, r.returncode, (r.stderr or r.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return False, -2, "等待管理员授权超时"
    except Exception as e:
        return False, -1, str(e)


def apply_tun_bypass(extra_ips=None, prompt_uac=True):
    """Windows 管理员热修复：给中控服务器 IP + 对端公网 IP 添加临时 /32 物理网卡路由（ActiveStore，不改 Clash 配置）。"""
    if sys.platform == "darwin":
        return _mac_apply_tun_bypass(extra_ips, prompt_uac)
    if sys.platform != "win32":
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True}
    probe = network_probe()
    if not probe["tun_active"]:
        return {"ok": True, "tun_active": False, "bypassed": True, "already": True, "note": "当前未开启 TUN，无需绕过"}
    if probe["phys_if"] <= 0 or not probe["phys_gw"]:
        return {"ok": False, "tun_active": True, "bypassed": False, "error": "未找到物理默认网关，无法自动绕过 TUN"}

    targets = []
    for ip in [resolve_server_ip()] + list(extra_ips or []):
        ip = str(ip or "").strip()
        if _is_valid_public_ipv4(ip) and ip not in targets:
            targets.append(ip)
    need = [ip for ip in targets if not _ip_is_bypassed(ip, probe["tun_ifs"])]
    if not need:
        _BYPASSED_IPS.update(targets)
        return {"ok": True, "tun_active": True, "bypassed": True, "already": True, "ips": targets}

    gw = probe["phys_gw"]
    if_idx = probe["phys_if"]
    lines = ["$ErrorActionPreference = 'Continue'"]
    for ip in need:
        prefix = "%s/32" % ip
        lines.append(
            "Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '%s' -ErrorAction SilentlyContinue | "
            "Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue" % prefix
        )
        lines.append(
            "New-NetRoute -AddressFamily IPv4 -DestinationPrefix '%s' -InterfaceIndex %d "
            "-NextHop '%s' -RouteMetric 1 -PolicyStore ActiveStore -ErrorAction Stop | Out-Null"
            % (prefix, if_idx, gw)
        )
    ps_code = "\r\n".join(lines) + "\r\n"

    if is_admin():
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_code],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=NOWIN,
        )
        ok = r.returncode == 0
        err = (r.stderr or r.stdout or "").strip()
    elif prompt_uac:
        ps_file = os.path.join(home_dir(), "tun_bypass.ps1")
        with open(ps_file, "w", encoding="utf-8") as f:
            f.write(ps_code)
        ok, _code, err = _run_elevated_ps(ps_file, timeout=45)
    else:
        return {"ok": False, "tun_active": True, "bypassed": False, "need_uac": True, "error": "需要管理员权限添加绕过路由"}

    if not ok:
        log.info("TUN 绕过热修复未执行：%s", err)
        return {"ok": False, "tun_active": True, "bypassed": False, "cancelled": True, "error": err or "未授予管理员权限"}

    still = [ip for ip in targets if not _ip_is_bypassed(ip, probe["tun_ifs"])]
    _BYPASSED_IPS.update(ip for ip in targets if ip not in still)
    # 路由切回物理网卡后，顺手刷新真实公网出口 IP 与网络探测缓存
    _PUB_CACHE["ts"] = 0.0
    _NET_PROBE_CACHE["ts"] = 0.0
    log.info("TUN 绕过热修复生效：%s -> %s (%s)", ", ".join(need), gw, probe["phys_alias"])
    return {
        "ok": len(still) == 0,
        "tun_active": True,
        "bypassed": len(still) == 0,
        "ips": targets,
        "phys_alias": probe["phys_alias"],
        "phys_gw": gw,
    }


def auto_bypass_tun_silent():
    """启动时后台静默自动绕过 TUN（仅在检测到本机开了 TUN 且中控 IP 尚未绕过时触发一次 UAC，失败/取消不再打扰）。"""
    global _AUTO_BYPASS_TRIED
    if sys.platform != "win32" or _AUTO_BYPASS_TRIED:
        return {"ok": True, "skipped": True}
    _AUTO_BYPASS_TRIED = True
    try:
        probe = network_probe()
        if not probe["tun_active"] or probe["server_bypassed"]:
            return {"ok": True, "tun_active": probe["tun_active"], "bypassed": True}
        return apply_tun_bypass(prompt_uac=True)
    except Exception as e:                                   # noqa: BLE001
        log.debug("自动绕过 TUN 失败：%s", e)
        return {"ok": False, "error": str(e)}


def clear_tun_bypass():
    """清理本会话添加的临时 /32 绕过路由（仅在已提权时静默清理；未提权时重启也会自动清除）。"""
    if sys.platform != "win32" or not _BYPASSED_IPS or not is_admin():
        return
    lines = []
    for ip in list(_BYPASSED_IPS):
        lines.append(
            "Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '%s/32' -ErrorAction SilentlyContinue | "
            "Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue" % ip
        )
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "\n".join(lines)],
            capture_output=True, timeout=8, creationflags=NOWIN,
        )
        _BYPASSED_IPS.clear()
    except Exception:
        pass


# ------------------------------------------------------------------ RustDesk 二进制与隔离配置管理
def is_unpacked():
    """本机内置 RustDesk 是否已完成首次解压（避免重复提示初始化）。"""
    if sys.platform not in ("win32", "darwin"):
        return False
    exe = _unpacked_exe()
    if not os.path.isfile(exe):
        if sys.platform == "darwin":
            src = bundled_installer()
            return bool(src and not src.endswith(".dmg") and os.path.isfile(src))
        return False
    try:
        with open(_ver_marker(), encoding="ascii") as f:
            return f.read().strip() == RUSTDESK_VER
    except OSError:
        return sys.platform == "darwin"


def _extract_mac_dmg(dmg_path):
    """macOS 静默挂载内置 RustDesk DMG 并拷出保留官方签名的 RustDesk.app 到隔离目录。"""
    dst_app = _unpacked_app()
    mnt = tempfile.mkdtemp(prefix="mj_rdmnt_")
    try:
        r = subprocess.run(
            ["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mnt, dmg_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
        )
        if r.returncode != 0:
            raise RuntimeError("挂载内置远程桌面镜像失败：%s" % (r.stderr or r.stdout or r.returncode).strip()[:160])
        src_app = os.path.join(mnt, "RustDesk.app")
        if not os.path.isdir(src_app):
            raise RuntimeError("内置远程桌面镜像中缺少 RustDesk.app")
        tmp_app = dst_app + ".tmp"
        shutil.rmtree(tmp_app, ignore_errors=True)
        r2 = subprocess.run(["ditto", src_app, tmp_app], capture_output=True, text=True, timeout=60)
        if r2.returncode != 0:
            shutil.rmtree(tmp_app, ignore_errors=True)
            raise RuntimeError("解压 RustDesk.app 失败：%s" % (r2.stderr or r2.returncode))
        shutil.rmtree(dst_app, ignore_errors=True)
        os.replace(tmp_app, dst_app)
        try:
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", dst_app], capture_output=True, timeout=15)
        except Exception:
            pass
    finally:
        try:
            subprocess.run(["hdiutil", "detach", mnt, "-quiet"], capture_output=True, timeout=15)
        except Exception:
            pass
        shutil.rmtree(mnt, ignore_errors=True)
    return _unpacked_exe()


def _ensure_win_ipc_isolated(exe):
    """隔离便携版 RustDesk 的 Windows 命名管道（\\query -> \\mjbox），避免与本机已安装的系统 RustDesk 服务冲突导致 1 秒自退。"""
    if sys.platform != "win32" or not exe:
        return False
    dll_path = os.path.join(os.path.dirname(os.path.abspath(exe)), "librustdesk.dll")
    if not os.path.isfile(dll_path):
        return False
    marker = os.path.join(os.path.dirname(dll_path), ".ipc_isolated")
    try:
        st = os.stat(dll_path)
        stamp = "%d:%d:mjbox" % (st.st_size, int(st.st_mtime))
        try:
            with open(marker, encoding="ascii") as f:
                if f.read().strip() == stamp:
                    return True
        except OSError:
            pass
        with open(dll_path, "rb") as f:
            data = f.read()
        old = b"\\\\.\\pipe\\\\query"
        new = b"\\\\.\\pipe\\\\mjbox"
        if old in data:
            patched = data.replace(old, new)
            tmp = dll_path + ".mjtmp"
            with open(tmp, "wb") as f:
                f.write(patched)
            os.replace(tmp, dll_path)
            st = os.stat(dll_path)
            stamp = "%d:%d:mjbox" % (st.st_size, int(st.st_mtime))
            log.info("已为便携远程桌面隔离 Windows IPC 管道（\\mjbox），避免与系统 RustDesk 冲突")
        elif new not in data:
            return False
        try:
            with open(marker, "w", encoding="ascii") as f:
                f.write(stamp)
        except OSError:
            pass
        return True
    except OSError as e:
        log.warning("隔离便携远程桌面 Windows IPC 管道失败：%s", e)
        return False


def ensure_binary():
    """确保内置 RustDesk 1.5.5 已解压到独立目录，返回可执行文件路径。"""
    if sys.platform not in ("win32", "darwin"):
        raise RuntimeError("内置远程桌面目前仅支持 Windows 与 macOS")
    with _LOCK:
        exe = _unpacked_exe()
        marker = _ver_marker()
        have_ver = ""
        try:
            with open(marker, encoding="ascii") as f:
                have_ver = f.read().strip()
        except OSError:
            pass
        if os.path.isfile(exe) and have_ver == RUSTDESK_VER:
            if sys.platform == "win32":
                _ensure_win_ipc_isolated(exe)
            return exe
        src = bundled_installer()
        if sys.platform == "darwin":
            if os.path.isfile(exe) and (not src or not src.endswith(".dmg")):
                try:
                    with open(marker, "w", encoding="ascii") as f:
                        f.write(RUSTDESK_VER)
                except OSError:
                    pass
                return exe
            if not src:
                raise RuntimeError("未找到内置远程桌面组件（%s）" % _mac_arch_dmg())
            if src.endswith(".dmg"):
                if not os.path.isfile(exe) or have_ver != RUSTDESK_VER:
                    log.info("首次初始化 macOS 内置远程桌面组件（v%s）…", RUSTDESK_VER)
                    exe = _extract_mac_dmg(src)
                    try:
                        with open(marker, "w", encoding="ascii") as f:
                            f.write(RUSTDESK_VER)
                    except OSError:
                        pass
            else:
                exe = src
            r = subprocess.run(
                [exe, "--get-id"],
                env=rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
            )
            if r.stdout and r.stdout.strip().isdigit():
                global _HOST_ID
                _HOST_ID = r.stdout.strip()
            return exe
        if not src:
            if os.path.isfile(exe):
                _ensure_win_ipc_isolated(exe)
                return exe
            raise RuntimeError("未找到内置远程桌面组件（%s）" % RUSTDESK_BIN_NAME)
        log.info("首次初始化内置远程桌面组件（v%s）…", RUSTDESK_VER)
        # 运行内置单文件 --get-id，自动将便携版文件解压到隔离 LOCALAPPDATA\\rustdesk\\ 并生成隔离 ID
        r = subprocess.run(
            [src, "--get-id"],
            env=rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=NOWIN,
        )
        if not os.path.isfile(exe):
            # 兜底：若某些环境未自解压到 Local\rustdesk，直接拷贝一份到隔离 bin 目录
            alt_dir = os.path.join(home_dir(), "AppData", "Local", "rustdesk")
            os.makedirs(alt_dir, exist_ok=True)
            shutil.copy2(src, exe)
        _ensure_win_ipc_isolated(exe)
        try:
            with open(marker, "w", encoding="ascii") as f:
                f.write(RUSTDESK_VER)
        except OSError:
            pass
        if r.stdout and r.stdout.strip().isdigit():
            _HOST_ID = r.stdout.strip()
        return exe


def get_rd_id():
    """获取隔离便携版 RustDesk 的 ID（不碰用户自己的 RustDesk；优先直接读 RustDesk.toml 避免拉起子进程）。"""
    global _HOST_ID, _HOST_ID_ENC

    def _read():
        try:
            with open(os.path.join(_cfg_dir(), "RustDesk.toml"), encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except OSError:
            return "", ""
        m = re.search(r"^\s*id\s*=\s*['\"]?(\d{6,})['\"]?", txt, re.M)
        e = re.search(r"^\s*enc_id\s*=\s*['\"]([^'\"]+)", txt, re.M)
        return (m.group(1) if m else ""), (e.group(1) if e else "")

    # 不能一直用内存里那个：两份配置算出同一个 ID 时，中控会让其中一份换新 ID（UUID_MISMATCH），
    # 继续报旧的，别人走公网就永远是“未在线”（622 就这样坏了两天）
    plain, enc = _read()
    if plain:
        _HOST_ID = plain
        return plain
    if _HOST_ID and enc == _HOST_ID_ENC:
        return _HOST_ID
    exe = ensure_binary()
    r = subprocess.run(
        [exe, "--get-id"],
        env=rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=NOWIN,
    )
    for line in (r.stdout or "").splitlines():
        s = line.strip()
        if s.isdigit() and len(s) >= 6:
            if _HOST_ID and s != _HOST_ID:
                log.warning("本机远程桌面 ID 变了：%s -> %s", _HOST_ID, s)
            _HOST_ID, _HOST_ID_ENC = s, _read()[1]
            return s
    return _HOST_ID


def _real_local_ip():
    try:
        from majing.core import sshserver
        ips = sshserver.local_ips()
        if ips:
            return ips[0]
    except Exception:
        pass
    return ""


def write_config(server_ip=None, permanent_password=None, cfg_dir=None):
    """写入隔离目录的 RustDesk2.toml（自建中控）和可选的临时密码到 RustDesk.toml。"""
    cdir = cfg_dir or _cfg_dir()
    os.makedirs(cdir, exist_ok=True)
    srv = server_ip or resolve_server_ip()
    lan_ip = _real_local_ip()

    cfg2_path = os.path.join(cdir, "RustDesk2.toml")
    nat_type = "1"
    if os.path.isfile(cfg2_path):
        try:
            old = open(cfg2_path, encoding="utf-8", errors="replace").read()
            m = re.search(r"^\s*nat_type\s*=\s*(\d+)", old, re.M)
            if m:
                nat_type = m.group(1)
        except OSError:
            pass

    opts = [
        "custom-rendezvous-server = '%s'" % srv,
        "relay-server = '%s:%d'" % (srv, RELAY_PORT),
        "key = '%s'" % SERVER_KEY,
        "direct-server = 'Y'",
        "verification-method = 'use-permanent-password'",
    ]
    if lan_ip and not _is_fake_ip(lan_ip):
        opts.append("local-ip-addr = '%s'" % lan_ip)

    cfg2 = (
        "rendezvous_server = '%s:%d'\n"
        "nat_type = %s\n"
        "serial = 0\n\n"
        "[options]\n"
        "%s\n"
    ) % (srv, REND_PORT, nat_type, "\n".join(opts))
    with open(cfg2_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(cfg2)

    # 默认启用自适应缩放（避免高分屏/小窗口按 1:1 原始比例裁剪）
    def_path = os.path.join(cdir, "RustDesk_default.toml")
    try:
        if os.path.isfile(def_path):
            dtxt = open(def_path, encoding="utf-8", errors="replace").read()
            if re.search(r"^\s*view_style\s*=", dtxt, re.M):
                dtxt = re.sub(r"^\s*view_style\s*=\s*['\"][^'\"]*['\"]", "view_style = 'adaptive'", dtxt, flags=re.M)
            elif "[options]" in dtxt:
                dtxt = dtxt.replace("[options]", "[options]\nview_style = 'adaptive'", 1)
            else:
                dtxt = dtxt.rstrip() + "\n\n[options]\nview_style = 'adaptive'\n"
            with open(def_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(dtxt)
        else:
            with open(def_path, "w", encoding="utf-8", newline="\n") as f:
                f.write("[options]\nview_style = 'adaptive'\n")
    except OSError:
        pass

    if permanent_password is not None:
        cfg1_path = os.path.join(cdir, "RustDesk.toml")
        escaped_pw = permanent_password.replace("'", "")
        if os.path.isfile(cfg1_path):
            txt = open(cfg1_path, encoding="utf-8", errors="replace").read()
            if re.search(r"^\s*password\s*=", txt, re.M):
                txt = re.sub(r"^\s*password\s*=\s*'[^']*'", "password = '%s'" % escaped_pw, txt, count=1, flags=re.M)
                txt = re.sub(r'^\s*password\s*=\s*"[^"]*"', "password = '%s'" % escaped_pw, txt, count=1, flags=re.M)
            else:
                txt = "password = '%s'\n" % escaped_pw + txt
            with open(cfg1_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(txt)
        else:
            with open(cfg1_path, "w", encoding="utf-8", newline="\n") as f:
                f.write("password = '%s'\nsalt = ''\n" % escaped_pw)


def _prepare_peer_prefs(target_id, force_relay=False):
    """连接前预处理该节点的 peers/<id>.toml：
    1) 自动设置 view_style = 'adaptive'（自适应窗口缩放比，不按 1:1 裁剪画面）；
    2) 非强制中转时清除可能残留的 force-always-relay = 'Y'（修复 RustDesk 1.5.5 曾走 /r 后永久跳过 P2P 的问题）。"""
    pdir = os.path.join(_cfg_dir(), "peers")
    os.makedirs(pdir, exist_ok=True)
    stem = str(target_id).split("/")[0].replace(":", "_")
    p = os.path.join(pdir, "%s.toml" % stem)
    try:
        if os.path.isfile(p):
            txt = open(p, encoding="utf-8", errors="replace").read()
            if not force_relay:
                lines = [l for l in txt.splitlines(True) if "force-always-relay" not in l]
                txt = "".join(lines)
            if re.search(r"^\s*view_style\s*=", txt, re.M):
                txt = re.sub(r"^\s*view_style\s*=\s*['\"][^'\"]*['\"]", "view_style = 'adaptive'", txt, count=1, flags=re.M)
            else:
                txt = "view_style = 'adaptive'\n" + txt
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(txt)
        else:
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write("view_style = 'adaptive'\n")
    except OSError:
        pass


# ------------------------------------------------------------------ 被控端宿主生命周期（纯便携零管理员）
def _port_open_local(port):
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=0.25)
        s.close()
        return True
    except OSError:
        return False


def _host_alive():
    global _HOST_PROC
    return _HOST_PROC is not None and _HOST_PROC.poll() is None


def _set_tcp_fast(sock):
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    for opt in (socket.SO_SNDBUF, socket.SO_RCVBUF):
        try:
            sock.setsockopt(socket.SOL_SOCKET, opt, 524288)
        except OSError:
            pass


def _rd_close_frame(why):
    """RustDesk 的“关闭连接”消息（Message.misc.close_reason）。按 IP 直连不加密，桥可以自己发一条。why 是英文原文，客户端会翻译。"""
    s = why.encode("ascii")
    misc = b"\x4a" + bytes([len(s)]) + s
    msg = b"\x9a\x01" + bytes([len(misc)]) + misc
    return bytes([len(msg) << 2]) + msg


RD_BYE = _rd_close_frame("")                                 # 关标签时客户端最后说的一句
RD_KICK = _rd_close_frame("Closed manually by the peer")     # 收到带 manually 的，客户端停在提示上，不再自动重连


def _splice_pair(a, b, on_done=None, on_hangup=None, on_leave=None):
    """双向零拷贝感 TCP 转发（64KB 块 + TCP_NODELAY），任一端关闭（或 a 设了超时、到点没动静）就两头一起收尾。
    a 是原版客户端时也要正常关：给它 RST 的话它弹一个要人选的框（10054，再试 / 中继连接），不会自己重连。
    on_hangup：b 先干净地挂断时叫一声（对方点了断开；断网是超时或报错，不算）。
    on_leave：a 说完再见才挂断时叫一声（用户关了标签，或者点了重连）。"""
    ended = []

    def _pipe(src, dst):
        tail = b""
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    if src is b and not ended and on_hangup:
                        on_hangup()
                    if src is a and on_leave and tail == RD_BYE:
                        on_leave()
                    break
                if src is a and on_leave:
                    tail = (tail + data[-len(RD_BYE):])[-len(RD_BYE):]
                dst.sendall(data)
        except OSError:
            pass
        finally:
            ended.append(src)
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    t1 = threading.Thread(target=_pipe, args=(a, b), daemon=True)
    t2 = threading.Thread(target=_pipe, args=(b, a), daemon=True)
    t1.start()
    t2.start()

    def _wait():
        t1.join()
        t2.join()
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass
        if on_done:
            on_done()

    threading.Thread(target=_wait, daemon=True).start()


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return b""
        buf += chunk
    return buf


class RevBridge:
    """反向内网直连桥（主控端监听内网端口 + 回环入口，解决跨路由器对称 NAT 下正向连不通内网但反向 60+ Mbps 直通的问题）。"""

    def __init__(self):
        global _REV_SLOT
        self.token = secrets.token_hex(16)
        self.closed = False
        self.ready_ev = threading.Event()
        self.peer_ip = ""
        self._standby = queue.Queue()
        self._ready = queue.Queue()      # 借别的主机接好的整条连接：拿来就能用，不用再发 0x01
        self._lock = threading.Lock()
        self._active = 0
        self._ever_used = False
        self._last_ts = time.time()
        self.viewer = None       # 用原版客户端看时是它的 ViewerSession：窗口开着桥就不收
        self.redial = None       # 让对方重新连回来；原版客户端掉线后自己重连，得有人给它接线
        self._redialing = False
        self._locs = set()       # 正接着的客户端连接

        self.lan_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.lan_sock.bind(("0.0.0.0", 0))
        self.lan_sock.listen(8)
        self.lan_sock.settimeout(1.0)
        self.lan_port = self.lan_sock.getsockname()[1]

        # 优先绑定 127.0.10.<slot>:21118（Windows 上 target 无冒号最稳）；macOS lo0 默认只有 127.0.0.1，直接绑 127.0.0.1:<随机端口>
        self.loc_sock = None
        self.target = ""
        if sys.platform != "darwin":
            with _LOCK:
                start_slot = _REV_SLOT
                _REV_SLOT = 2 if _REV_SLOT >= 200 else (_REV_SLOT + 1)
            for off in range(12):
                slot = 2 + ((start_slot - 2 + off) % 199)
                ip = "127.0.10.%d" % slot
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    s.bind((ip, DIRECT_PORT))
                    s.listen(8)
                    s.settimeout(1.0)
                    self.loc_sock = s
                    self.target = ip
                    break
                except OSError:
                    s.close()
        if self.loc_sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("127.0.0.1", 0))
            s.listen(8)
            s.settimeout(1.0)
            self.loc_sock = s
            self.target = "127.0.0.1:%d" % s.getsockname()[1]

        threading.Thread(target=self._accept_lan, daemon=True).start()
        threading.Thread(target=self._accept_loc, daemon=True).start()
        threading.Thread(target=self._reaper, daemon=True).start()

    def _accept_lan(self):
        expect = self.token.encode("ascii")
        while not self.closed:
            try:
                conn, addr = self.lan_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            ip = addr[0] if addr else ""
            try:
                if not ipaddress.IPv4Address(ip).is_private:
                    conn.close()
                    continue
            except ValueError:
                conn.close()
                continue
            threading.Thread(target=self._verify_rev, args=(conn, ip, expect), daemon=True).start()

    def _verify_rev(self, conn, ip, expect):
        try:
            conn.settimeout(2.5)
            got = _recv_exact(conn, len(expect))
            if len(got) != len(expect) or not hmac.compare_digest(got, expect):
                conn.close()
                return
            conn.settimeout(None)
            _set_tcp_fast(conn)
            if self.closed:
                conn.close()
                return
            if not self.peer_ip:
                self.peer_ip = ip
            self._standby.put(conn)
            self.ready_ev.set()
        except OSError:
            try:
                conn.close()
            except OSError:
                pass

    def _accept_loc(self):
        while not self.closed:
            try:
                lsock, _addr = self.loc_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._pair_loc, args=(lsock,), daemon=True).start()

    def put_ready(self, sock, ip):
        """借道的主机已经把连接一直接到对方的桌面端口了。"""
        _set_tcp_fast(sock)
        self.peer_ip = self.peer_ip or ip
        self._ready.put(sock)
        self.ready_ev.set()

    def _pair_loc(self, lsock):
        _set_tcp_fast(lsock)
        if self.viewer is not None and self.viewer.kicked:
            try:                                             # 这台已经断开了，窗口里还有别的主机：告诉客户端别再重连
                lsock.sendall(RD_KICK)
                lsock.shutdown(socket.SHUT_WR)
                lsock.settimeout(3)
                while lsock.recv(4096):
                    pass
            except OSError:
                pass
            lsock.close()
            return
        rsock, t0 = None, time.time()
        while rsock is None and not self.closed and time.time() < t0 + (15.0 if self.redial else 5.0):
            try:
                cand, go = self._ready.get_nowait(), b""
            except queue.Empty:
                try:
                    cand, go = self._standby.get(timeout=0.3), b"\x01"
                except queue.Empty:
                    self._ask_redial()
                    continue
            try:
                # 连上后总是被控端先说话。一句没说就断的是它的 RustDesk 正在重启（Linux 上每次远控结束都会重启一遍），换一条再等等，
                # 别把空连接交给客户端：那边会当成对方断开了
                cand.settimeout(FIRST_WORD)
                if go:
                    cand.sendall(go)
                first = cand.recv(65536)
                if not first:
                    raise ConnectionError("对方马上断开了")
                cand.settimeout(None)
                lsock.sendall(first)
                rsock = cand
            except OSError as e:
                log.info("内网桥 %s 换一条连接：%s", self.target, e)
                try:
                    cand.close()
                except OSError:
                    pass
        if rsock is None:
            try:
                lsock.close()
            except OSError:
                pass
            return
        with self._lock:
            self._active += 1
            self._locs.add(lsock)
            self._ever_used = True
            self._last_ts = time.time()

        t_on = time.time()

        def _hung():
            if time.time() - t_on > SETTLED:                       # 刚接上就断的不是人点的：让客户端自己重连
                self._hangup()

        def _done():
            with self._lock:
                self._active = max(0, self._active - 1)
                self._locs.discard(lsock)
                self._last_ts = time.time()

        def _left():
            if self.viewer is not None:
                self.viewer.leave()

        if self.viewer is not None:
            self.viewer.link()
        if self.viewer is not None:                          # 对方每秒都有心跳；一直没动静就是网断了，原版客户端自己不会发现，画面会一直定住
            rsock.settimeout(VIEWER_IDLE)
        _splice_pair(lsock, rsock, on_done=_done, on_hangup=_hung if self.viewer is not None else None, on_leave=_left)

    def _hangup(self):
        """对方点了断开：原版客户端会自己重连，不收掉的话对方的断开等于没用。"""
        if self.closed or self.viewer.poll() is not None:
            return
        log.info("对方断开了远控：%s", self.target)
        self.viewer.by_peer = True
        self.viewer.terminate()
        if not self.viewer.kicked:                           # 窗口里还有别的主机时桥先留着，等客户端来重连时回绝它
            self.close()

    def watch(self, viewer):
        """开关都跟着原版窗口里的这个标签走。"""
        self.viewer, viewer.on_kick = viewer, self._cut
        if self._active:                                     # 客户端比我们快，已经连上了
            viewer.link()

    def _cut(self):
        with self._lock:
            socks = list(self._locs)
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _ask_redial(self):
        with self._lock:
            if self._redialing or not self.redial:
                return
            self._redialing = True

        def run():
            try:
                self.ready_ev.clear()
                self.redial()
            except Exception as e:                           # noqa: BLE001
                log.info("让对方重新连回来没成：%s", e)
            finally:
                time.sleep(1.0)
                self._redialing = False
        threading.Thread(target=run, daemon=True).start()

    def _reaper(self):
        while not self.closed:
            time.sleep(5.0)
            with self._lock:
                idle = time.time() - self._last_ts
                active = self._active
                ever = self._ever_used
            if self.viewer is not None:
                if self.viewer.poll() is not None:
                    if time.time() - self.viewer.kicked < 60:
                        continue
                    self.close()
                    return
                continue
            if active == 0 and ((ever and idle > 90) or (not ever and idle > 45)):
                self.close()
                return

    def wait_ready(self, timeout=1.5):
        return self.ready_ev.wait(timeout) and not self.closed

    def close(self):
        if self.closed:
            return
        self.closed = True
        for s in (self.lan_sock, self.loc_sock):
            try:
                s.close()
            except OSError:
                pass
        for q in (self._standby, self._ready):
            while True:
                try:
                    q.get_nowait().close()
                except queue.Empty:
                    break
                except OSError:
                    pass


def start_rev_bridge():
    """启动一条反向内网直连桥并登记生命周期。"""
    b = RevBridge()
    with _LOCK:
        _REV_BRIDGES[:] = [x for x in _REV_BRIDGES if not x.closed]
        _REV_BRIDGES.append(b)
    return b


def stop_all_bridges():
    with _LOCK:
        items = list(_REV_BRIDGES)
        _REV_BRIDGES.clear()
    for b in items:
        b.close()


def _route_via_fake_tun(dst_ip, port):
    """快速检查到目标内网 IP 的路由出口是否落在 Clash/Mihomo TUN（198.18.0.0/15），防止 TUN 假 ACK 误判为内网连通。"""
    u = None
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect((dst_ip, int(port) or 1))
        src_ip = u.getsockname()[0]
        return _is_fake_ip(src_ip)
    except OSError:
        return False
    finally:
        if u is not None:
            try:
                u.close()
            except OSError:
                pass


def start_rev_connector(caller_lan_ips, rev_port, rev_token, direct_port=DIRECT_PORT):
    """被控端反向连接主控内网端口，收到 0x01 后把流量直连到本机 127.0.0.1:21118（跨路由内网 60+ Mbps 直连）。"""
    port = int(rev_port or 0)
    tok = str(rev_token or "").strip()
    if not (1 <= port <= 65535) or len(tok) != 32:
        return False
    ips = [
        str(ip or "").strip()
        for ip in (caller_lan_ips or [])
        if IPV4_RE.match(str(ip or "").strip())
        and not _is_fake_ip(str(ip or "").strip())
        and not _route_via_fake_tun(str(ip or "").strip(), port)
    ]
    if not ips:
        return False

    def _worker():
        hit_ip = ""
        first_sock = None
        if len(ips) == 1:
            try:
                s = socket.create_connection((ips[0], port), timeout=1.0)
                _set_tcp_fast(s)
                s.sendall(tok.encode("ascii"))
                hit_ip, first_sock = ips[0], s
            except OSError:
                pass
        else:
            # 并行竞速全部候选内网 IP，避免第一个不可达 IP 白等 1 秒
            win_lock = threading.Lock()
            win_ev = threading.Event()
            win = [None, ""]
            rem = [len(ips)]

            def _try(cand_ip):
                s = None
                try:
                    s = socket.create_connection((cand_ip, port), timeout=1.0)
                    _set_tcp_fast(s)
                    s.sendall(tok.encode("ascii"))
                    with win_lock:
                        if win[0] is None:
                            win[0], win[1] = s, cand_ip
                            s = None
                            win_ev.set()
                except OSError:
                    pass
                finally:
                    if s is not None:
                        try:
                            s.close()
                        except OSError:
                            pass
                    with win_lock:
                        rem[0] -= 1
                        if rem[0] <= 0:
                            win_ev.set()

            for cand in ips:
                threading.Thread(target=_try, args=(cand,), daemon=True).start()
            win_ev.wait(1.1)
            first_sock, hit_ip = win[0], win[1]
        if not first_sock:
            return
        log.info("反向内网直连已接通主控 %s:%d", hit_ip, port)
        cur = first_sock
        while cur is not None:
            try:
                cur.settimeout(95.0)
                sig = cur.recv(1)
                if sig != b"\x01":
                    cur.close()
                    return
                cur.settimeout(12.0)                         # 主控一直有心跳，这么久没动静就是没了（原因见 sshdesk.REV_IDLE）
                rsock = cur
                cur = None
                try:
                    lsock = socket.create_connection(("127.0.0.1", int(direct_port)), timeout=3.0)
                    lsock.settimeout(None)
                    _set_tcp_fast(lsock)
                    _splice_pair(rsock, lsock)
                except OSError:
                    try:
                        rsock.close()
                    except OSError:
                        pass
                    return
                # 立刻补一条备用反向通道（支持多路/文件传输/重连）
                try:
                    nxt = socket.create_connection((hit_ip, port), timeout=1.5)
                    _set_tcp_fast(nxt)
                    nxt.sendall(tok.encode("ascii"))
                    cur = nxt
                except OSError:
                    return
            except OSError:
                try:
                    cur.close()
                except OSError:
                    pass
                return

    threading.Thread(target=_worker, daemon=True).start()
    return True


def _pid_cmdline_win(pid):
    """通过 ntdll!NtQueryInformationProcess(ProcessCommandLineInformation=60) 读取 Windows 进程命令行（小写）。"""
    if not pid or sys.platform != "win32":
        return ""
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        nt = ctypes.windll.ntdll
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        nt.NtQueryInformationProcess.restype = ctypes.c_long
        nt.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
        ]
        hp = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return ""
        try:
            buf = ctypes.create_string_buffer(4096)
            ret_len = wintypes.ULONG(0)
            st = nt.NtQueryInformationProcess(hp, 60, buf, 4096, ctypes.byref(ret_len))
            ptr_sz = ctypes.sizeof(ctypes.c_void_p)
            hdr_sz = 16 if ptr_sz == 8 else 8
            if st != 0 or ret_len.value < hdr_sz:
                return ""
            if ptr_sz == 8:
                length, _max_len, _pad, ptr = struct.unpack_from("<HHIQ", buf.raw, 0)
            else:
                length, _max_len, ptr = struct.unpack_from("<HHI", buf.raw, 0)
            if not ptr or not length:
                return ""
            return ctypes.wstring_at(ptr, length // 2).lower()
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        return ""


def _pid_start_ts_win(pid):
    """读取 Windows 进程创建时间戳（Unix 秒），失败返回 0.0。"""
    if not pid or sys.platform != "win32":
        return 0.0
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64),
            ctypes.POINTER(ctypes.c_uint64), ctypes.POINTER(ctypes.c_uint64),
        ]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.OpenProcess(0x1000, False, int(pid))
        if not hp:
            return 0.0
        try:
            c_ft = ctypes.c_uint64(0)
            e_ft = ctypes.c_uint64(0)
            k_ft = ctypes.c_uint64(0)
            u_ft = ctypes.c_uint64(0)
            if k32.GetProcessTimes(hp, ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)):
                if c_ft.value > 116444736000000000:
                    return (c_ft.value - 116444736000000000) / 1e7
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        pass
    return 0.0


def _pid_is_our_rustdesk(pid, home_low):
    """判断指定 Windows PID 是否是本工具箱隔离目录内的 rustdesk --cm 会话进程（排除 --tray / --server）。"""
    if not pid or sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        hp = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return False
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = wintypes.DWORD(512)
            if not k32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(sz)):
                return False
            p = buf.value.lower().replace("/", "\\")
            if not (home_low in p and "rustdesk" in os.path.basename(p)):
                return False
        finally:
            k32.CloseHandle(hp)
        cl = _pid_cmdline_win(pid)
        if cl:
            return ("--cm" in cl) and ("--tray" not in cl) and ("--server" not in cl)
        return True
    except Exception:                                        # noqa: BLE001
        pass
    return False


def _cm_log_session_state(cm_log_path, cm_start_ts, last_killed_sig):
    """解析隔离 RustDesk --cm 当前日志，判断远控会话是否已全部断开。
    返回 (state, sig)：state 为 'ended' | 'active' | 'starting'；sig 为 (mtime_ns, size)。
    RustDesk --cm 在主控断开后会记录 `ipc task end` 但隐藏窗常驻进程不退出，需主动识别并清理。"""
    try:
        st = os.stat(cm_log_path)
    except OSError:
        return "starting", None
    sig = (int(st.st_mtime_ns), int(st.st_size))
    if last_killed_sig is not None and sig == last_killed_sig:
        return "starting", sig
    mtime_s = st.st_mtime
    if cm_start_ts > 0 and mtime_s < (cm_start_ts - 0.5):
        return "starting", sig
    try:
        with open(cm_log_path, "rb") as f:
            if st.st_size > 65536:
                f.seek(st.st_size - 65536)
            txt = f.read().decode("utf-8", "ignore")
    except OSError:
        return "starting", sig
    begins = txt.count("ipc task begin")
    ends = txt.count("ipc task end")
    if begins > 0 and ends >= begins:
        return "ended", sig
    if begins > ends:
        return "active", sig
    if "Started ipc_cm server" in txt and cm_start_ts > 0 and (time.time() - cm_start_ts) >= 8.0:
        return "ended", sig
    return "starting", sig


def _pid_alive_win(pid):
    if not pid or sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        hp = k32.OpenProcess(0x1000, False, int(pid))
        if not hp:
            return False
        try:
            code = wintypes.DWORD(0)
            return bool(k32.GetExitCodeProcess(hp, ctypes.byref(code)) and code.value == 259)  # STILL_ACTIVE
        finally:
            k32.CloseHandle(hp)
    except Exception:                                        # noqa: BLE001
        return False


_TRAY_LOCK = None


def _hold_tray_lock():
    """有人连进来时，原版被控服务会自己再起一个托盘（--tray），和工具箱的托盘重复。它靠一把锁保证只有一个，
    先占住，它起来就直接退出，图标不会冒出来。用户自己装的 RustDesk 已经有托盘时锁本来就在，用不着占。"""
    global _TRAY_LOCK
    if sys.platform != "win32" or _TRAY_LOCK:
        return
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    h = k32.CreateMutexW(None, False, "Local\\RustDesk_tray")
    if h and ctypes.get_last_error() == 183:                 # ERROR_ALREADY_EXISTS：别攥着，不然人家退出后再开会以为还有一个
        k32.CloseHandle(h)
    elif h:
        _TRAY_LOCK = h


def _drop_tray_lock():
    global _TRAY_LOCK
    h, _TRAY_LOCK = _TRAY_LOCK, None
    if h:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle(h)


def _kill_our_trays():
    """旧版本留下的托盘进程（只认隔离目录里的那份 rustdesk.exe）。"""
    if sys.platform != "win32":
        return
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        want, ids, got = os.path.normcase(os.path.abspath(_unpacked_exe())), (wintypes.DWORD * 8192)(), wintypes.DWORD()
        k32.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(got))
        for pid in ids[:got.value // 4]:
            h = k32.OpenProcess(0x1001, False, pid) if pid else None      # QUERY_LIMITED_INFORMATION | TERMINATE
            if not h:
                continue
            try:
                buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) and os.path.normcase(buf.value) == want \
                        and "--tray" in (_pid_cmdline_win(pid) or ""):
                    k32.TerminateProcess(h, 0)
            finally:
                k32.CloseHandle(h)
    except Exception:                                        # noqa: BLE001
        log.debug("清理旧托盘失败", exc_info=True)


def _app_icon(name):
    for d in (os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), getattr(sys, "_MEIPASS", "")):
        p = os.path.join(d, "res", name)
        if d and os.path.isfile(p):
            return p
    return ""


def _kill_stray_hosts():
    """Mac：工具箱崩溃或被强行结束后，被控端会自己留着。它还认旧密码；而且 RustDesk 只许有一个，新起的会马上退出。"""
    if sys.platform != "darwin" or _host_alive():
        return
    try:
        from majing.core import rdesk_hud_mac as mac
        find = lambda: mac.our_pids(mac.ps_text(), "--server")          # noqa: E731
        pids = find()
        for sig in (15, 9):
            for pid in pids:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            end = time.time() + 2
            while pids and time.time() < end:
                time.sleep(0.1)
                pids = find()
            if not pids:
                break
    except Exception as e:                                   # noqa: BLE001
        log.info("清理留下的被控端失败：%s", e)


def _kill_our_cm_pids():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        for pid in list(_CM_PIDS):
            hp = k32.OpenProcess(0x0001, False, int(pid))      # PROCESS_TERMINATE
            if hp:
                try:
                    k32.TerminateProcess(hp, 0)
                finally:
                    k32.CloseHandle(hp)
        _CM_PIDS.clear()
    except Exception:                                        # noqa: BLE001
        pass


def _start_cm_watcher():
    """Windows 被控端守护：隐藏隔离 RustDesk 自动弹出的原生 --cm 窗口，并在检测到有主控连入时
    在屏幕右下角弹出码境工具箱控制悬浮栏（头像 + 用户名 + 计时 + 收回 + 断开），主控断开后自动收起。"""
    global _CM_WATCHER_ON
    if sys.platform != "win32":
        return
    with _LOCK:
        if _CM_WATCHER_ON:
            return
        _CM_WATCHER_ON = True

    def _loop():
        global _CM_WATCHER_ON
        import ctypes
        from ctypes import wintypes
        from majing.core import rdesk_hud
        u = ctypes.windll.user32
        WNDENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [WNDENUM, wintypes.LPARAM]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]

        home_low = os.path.abspath(home_dir()).lower().replace("/", "\\")
        cm_log_path = os.path.join(home_dir(), "AppData", "Roaming", "RustDesk", "log", "cm", "rustdesk_rCURRENT.log")
        pid_cache = {}
        cm_start_map = {}
        hud_shown = False
        cm_ended_since = 0.0
        last_killed_sig = None
        cls_buf = ctypes.create_unicode_buffer(128)

        try:
            while _host_alive():
                host_pid = _HOST_PROC.pid if _HOST_PROC is not None else 0
                found_cm = set()

                def _cb(hwnd, _lp):
                    dp = wintypes.DWORD(0)
                    u.GetWindowThreadProcessId(hwnd, ctypes.byref(dp))
                    pid = int(dp.value)
                    if not pid or pid == host_pid:
                        return True
                    is_rd = pid_cache.get(pid)
                    if is_rd is None:
                        is_rd = _pid_is_our_rustdesk(pid, home_low)
                        pid_cache[pid] = is_rd
                    if not is_rd:
                        return True
                    vis = bool(u.IsWindowVisible(hwnd))
                    n = u.GetClassNameW(hwnd, cls_buf, 128)
                    cls = cls_buf.value[:n] if n > 0 else ""
                    # 仅跟踪隔离目录内 --cm 窗口（已在 _pid_is_our_rustdesk 中排除 --tray / --server）
                    if vis or cls == "FLUTTER_RUNNER_WIN32_WINDOW" or pid in _CM_PIDS:
                        found_cm.add(pid)
                        if vis:
                            ex = u.GetWindowLongPtrW(hwnd, -20)       # GWL_EXSTYLE
                            new_ex = (ex & ~0x00040000) | 0x00000080  # ~WS_EX_APPWINDOW | WS_EX_TOOLWINDOW
                            if new_ex != ex:
                                u.SetWindowLongPtrW(hwnd, -20, new_ex)
                            u.ShowWindow(hwnd, 0)                     # SW_HIDE
                    return True

                try:
                    u.EnumWindows(WNDENUM(_cb), 0)
                except Exception:                            # noqa: BLE001
                    pass

                now_ts = time.time()
                for pid in found_cm:
                    if pid not in _CM_PIDS:
                        _CM_PIDS.add(pid)
                        cm_start_map[pid] = _pid_start_ts_win(pid) or now_ts
                for pid in list(_CM_PIDS):
                    if not _pid_alive_win(pid):
                        _CM_PIDS.discard(pid)
                        cm_start_map.pop(pid, None)
                        pid_cache.pop(pid, None)
                if len(pid_cache) > 512:                     # 太小的话，进程一多每圈都清空重查，很费 CPU
                    pid_cache.clear()

                # 检测 RustDesk --cm 所有远控会话是否均已断开（主控断开后 --cm 隐藏窗会常驻，需主动终结并收起悬浮窗）
                if _CM_PIDS:
                    cm_t0 = min((cm_start_map.get(p, 0.0) for p in _CM_PIDS), default=0.0)
                    cm_st, cm_sig = _cm_log_session_state(cm_log_path, cm_t0, last_killed_sig)
                    if cm_st == "ended":
                        if not cm_ended_since:
                            cm_ended_since = now_ts
                        elif (now_ts - cm_ended_since) >= 0.35:
                            log.info("检测到主控已断开全部远程会话，清理残留 --cm 进程并收起悬浮窗")
                            last_killed_sig = cm_sig
                            cm_ended_since = 0.0
                            for pid in list(_CM_PIDS):
                                cm_start_map.pop(pid, None)
                                pid_cache.pop(pid, None)
                            _kill_our_cm_pids()
                    else:
                        cm_ended_since = 0.0
                else:
                    cm_ended_since = 0.0

                if _CM_PIDS:
                    if not hud_shown:
                        hud_shown = True
                        try:
                            close_all_embedded()
                        except Exception:                    # noqa: BLE001
                            pass
                        try:
                            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001 | 0x00000002)
                        except Exception:                    # noqa: BLE001
                            pass
                        rdesk_hud.show_hud(
                            _LAST_CALLER.get("name") or "码境用户",
                            _LAST_CALLER.get("avatar") or "",
                            on_disconnect=stop_host,
                            avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                            avatar_size=_LAST_CALLER.get("avatar_size") or 0,
                        )
                elif hud_shown:
                    hud_shown = False
                    _clear_incoming_state()
                    rdesk_hud.hide_hud()
                    try:
                        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
                    except Exception:                        # noqa: BLE001
                        pass

                time.sleep(0.04 if time.time() < _CM_FAST_UNTIL else 0.14)
        finally:
            _clear_incoming_state()
            rdesk_hud.hide_hud()
            try:
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:                                # noqa: BLE001
                pass
            with _LOCK:
                _CM_WATCHER_ON = False

    threading.Thread(target=_loop, daemon=True, name="rdesk-cm-watch").start()


def prepare_host(caller_public_ip="", rotate_pw=False, caller_lan_ips=None, rev_port=0, rev_token="", caller_name="", caller_avatar="", caller_avatar_rgb=None, caller_avatar_size=0, caller_machine_id="", caller_chain=None, caller_rd_id="", caller_hostname=""):
    """被控端收到已授权主控的桌面连接请求时调用：确保便携宿主运行、写入本次随机密码并返回连接参数。"""
    global _HOST_PROC, _HOST_PW, _CM_FAST_UNTIL
    if sys.platform not in ("win32", "darwin"):
        return {"ok": False, "error": "被控端内置远程桌面目前仅支持 Windows 与 macOS"}
    lb_err = check_inbound_loopback(
        caller_machine_id=caller_machine_id,
        caller_chain=caller_chain,
        caller_lan_ips=caller_lan_ips,
        caller_rd_id=caller_rd_id,
    )
    if lb_err is not None:
        log.warning("拦截回环远程桌面请求：caller_mid=%s caller_lans=%s", caller_machine_id, caller_lan_ips)
        return lb_err
    _record_incoming_state(
        caller_machine_id=caller_machine_id,
        caller_chain=caller_chain,
        caller_lan_ips=caller_lan_ips,
        caller_rd_id=caller_rd_id,
        caller_hostname=caller_hostname,
    )
    if caller_name:
        _LAST_CALLER["name"] = str(caller_name).strip()
    if caller_avatar_rgb and int(caller_avatar_size or 0) > 0:
        _LAST_CALLER["avatar_rgb"] = caller_avatar_rgb
        _LAST_CALLER["avatar_size"] = int(caller_avatar_size)
    elif caller_avatar is not None and str(caller_avatar).strip():
        _LAST_CALLER["avatar"] = str(caller_avatar).strip()
        _LAST_CALLER["avatar_rgb"] = None
        _LAST_CALLER["avatar_size"] = 0
    elif caller_name:
        _LAST_CALLER["avatar"] = ""
        _LAST_CALLER["avatar_rgb"] = None
        _LAST_CALLER["avatar_size"] = 0
    _CM_FAST_UNTIL = time.time() + 18.0
    if sys.platform == "win32" and _CM_PIDS:
        try:
            from majing.core import rdesk_hud
            rdesk_hud.show_hud(
                _LAST_CALLER.get("name") or "码境用户",
                _LAST_CALLER.get("avatar") or "",
                on_disconnect=stop_host,
                avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                avatar_size=_LAST_CALLER.get("avatar_size") or 0,
            )
        except Exception:                                    # noqa: BLE001
            pass
    with _LOCK:
        exe = ensure_binary()
        srv = resolve_server_ip()
        probe = network_probe()
        # 如果已提权且 TUN 开启，静默帮被控端也加上中控 + 主控公网 IP 的绕过路由（进一步提高公网 P2P 成功率）
        if probe["tun_active"] and is_admin():
            apply_tun_bypass([caller_public_ip] if caller_public_ip else [], prompt_uac=False)
            probe = network_probe()

        if rotate_pw or not _HOST_PW:
            _HOST_PW = secrets.token_urlsafe(14).replace("-", "a").replace("_", "b")

        rd_id = get_rd_id()
        if not rd_id:
            return {"ok": False, "error": "无法获取本机远程桌面 ID"}

        # 始终使用纯便携零管理员宿主（已取消系统服务模式，不碰用户原有 RustDesk）
        need_restart = rotate_pw and _host_alive()
        if need_restart:
            stop_host(keep_pw=True)
        write_config(server_ip=srv, permanent_password=_HOST_PW)
        if not _host_alive():
            log.info("启动便携零管理员远程桌面宿主（ID=%s, server=%s）", rd_id, srv)
            pop_kw = dict(
                env=rd_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if sys.platform == "win32":
                pop_kw["creationflags"] = NOWIN | NEW_PGROUP
            else:
                pop_kw["start_new_session"] = True
            _hold_tray_lock()
            _kill_our_trays()
            _kill_stray_hosts()
            _HOST_PROC = subprocess.Popen([exe, "--server"], **pop_kw)
            # 等待直连监听端口就绪并完成 hbbs 注册
            deadline = time.time() + (9.5 if sys.platform == "darwin" else 6.0)
            while time.time() < deadline:
                if not _host_alive():
                    break
                if _port_open_local(DIRECT_PORT):
                    time.sleep(0.5 if sys.platform == "darwin" else 0.15)
                    break
                time.sleep(0.05)
        if not _host_alive():
            return {"ok": False, "error": "便携远程桌面进程未能正常启动"}
        if sys.platform == "win32":
            _start_cm_watcher()
        elif sys.platform == "darwin":
            try:
                from majing.core import rdesk_hud
                rdesk_hud.show_hud(
                    _LAST_CALLER.get("name") or "码境用户",
                    _LAST_CALLER.get("avatar") or "",
                    avatar_rgb=_LAST_CALLER.get("avatar_rgb"),
                    avatar_size=_LAST_CALLER.get("avatar_size") or 0,
                    on_disconnect=stop_host,
                )
            except Exception as e:                           # noqa: BLE001
                log.warning("Mac 被控悬浮窗没开起来：%s", e)

        rev_started = False
        if caller_lan_ips and rev_port and rev_token:
            rev_started = start_rev_connector(caller_lan_ips, rev_port, rev_token, DIRECT_PORT)

        from majing.core import sshserver
        lan_ips = sshserver.local_ips()
        pub_ip = detect_public_ip()
        res = {
            "ok": True,
            "hud": True,
            "agent_ver": AGENT_VERSION,
            "machine_id": local_machine_id(),
            "hostname": (socket.gethostname() or "").strip().lower(),
            "rd_id": rd_id,
            "rd_pw": _HOST_PW,
            "lan_ips": lan_ips,
            "direct_port": DIRECT_PORT,
            "public_ip": pub_ip,
            "server_ip": srv,
            "rev_started": rev_started,
            "tun_active": probe["tun_active"],
            "tun_bypassed": probe["server_bypassed"],
        }
        if sys.platform == "darwin":
            res["mac_perms"] = mac_permissions()
            res["mac_hud"] = True
        return res


def stop_host(keep_pw=False):
    """停止便携远程桌面宿主并清空临时密码（关闭共享 / 撤销授权 / 退出工具箱时调用）。"""
    global _HOST_PROC, _HOST_PW
    _clear_incoming_state()
    if sys.platform in ("win32", "darwin"):
        try:
            from majing.core import rdesk_hud
            rdesk_hud.hide_hud()
        except Exception:                                    # noqa: BLE001
            pass
    with _LOCK:
        p = _HOST_PROC
        _HOST_PROC = None
        if not keep_pw:
            _HOST_PW = ""
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=2.5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        _kill_our_cm_pids()
        _drop_tray_lock()
        # 清空隔离 RustDesk.toml 里的密码，防止关闭后还能直连
        if not keep_pw and os.path.isdir(_cfg_dir()):
            try:
                write_config(permanent_password="")
            except Exception:
                pass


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
            _rpc_send(conn, "200 OK", json.dumps({"ok": True, "hud": True, "agent_ver": AGENT_VERSION, "host_running": _host_alive(), "active_cm": bool(_CM_PIDS)}).encode("utf-8"))
            return
        if method != "POST":
            _rpc_send(conn, "405 Method Not Allowed")
            return
        if path == "/stop":
            stop_host()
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
            res = prepare_host(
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
    with _LOCK:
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
                json.dump({"port": port, "token": tok, "pid": os.getpid(), "hud": True, "agent_ver": AGENT_VERSION}, f)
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
    with _LOCK:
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
        os.remove(_outbound_file_path())
    except OSError:
        pass
    _clear_incoming_state()


def host_status():
    """给界面展示的远程桌面状态摘要（不触发 UAC、不启动进程）。"""
    probe = network_probe()
    res = {
        "available": available(),
        "host_running": _host_alive(),
        "tun_active": probe.get("tun_active", False),
        "tun_bypassed": probe.get("server_bypassed", True),
        "phys_alias": probe.get("phys_alias", ""),
        "server": SERVER_DOMAIN,
        "version": RUSTDESK_VER,
    }
    if sys.platform == "darwin":
        res["mac_perms"] = mac_permissions()
    return res


# ------------------------------------------------------------------ 主控端发起远程桌面连接
def _probe_lan_direct(lan_ips, port, tun_ifs, timeout=0.25):
    """并行探测对端局域网 IP 是否可物理直连（跳过被 TUN 劫持的假 ACK 路由），首个连通立刻返回。"""
    cands = []
    for ip in lan_ips or []:
        ip = str(ip or "").strip()
        if not ip or not IPV4_RE.match(ip) or _is_fake_ip(ip):
            continue
        if tun_ifs and not _ip_is_bypassed(ip, tun_ifs):
            continue
        if ip not in cands:
            cands.append(ip)
    if not cands:
        return ""
    if len(cands) == 1:
        try:
            s = socket.create_connection((cands[0], int(port)), timeout=timeout)
            s.close()
            return cands[0]
        except OSError:
            return ""
    found = [""]
    ev = threading.Event()
    rem = [len(cands)]
    lk = threading.Lock()

    def _check(cand):
        try:
            s = socket.create_connection((cand, int(port)), timeout=timeout)
            s.close()
            with lk:
                if not found[0]:
                    found[0] = cand
                    ev.set()
        except OSError:
            pass
        finally:
            with lk:
                rem[0] -= 1
                if rem[0] <= 0:
                    ev.set()

    for ip in cands:
        threading.Thread(target=_check, args=(ip,), daemon=True).start()
    ev.wait(timeout + 0.05)
    return found[0]


def connect_peer(rd_id, rd_pw, lan_ips=None, public_ip="", direct_port=DIRECT_PORT, force_relay=False, auto_bypass=True, rev_target="", rev_peer_ip="", on_progress=None, session_key="", target_meta=None):
    """主控端一键连接目标远程桌面：
    优先使用自编译无头 RustDesk 1.5.5 协议核心（majing_rdesk_core）直出 WebView2 内嵌画布，零外部弹窗；
    通道优先级：局域网/内网双向直连（正向或反向内网桥） → 绕 TUN 公网 P2P 打洞 → 兜底 jing 中转。
    """
    if sys.platform not in ("win32", "darwin") and not sys.platform.startswith("linux"):
        return {"ok": False, "error": "内置远程桌面客户端目前仅支持 Windows、macOS 与 Linux"}
    if is_being_controlled():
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

    native = rdesk_viewer.enabled() and bool(bundled_installer() or os.path.isfile(_unpacked_exe()))
    core_exe = "" if native else embedded_core_exe()
    if core_exe:
        _emit(78, "正在检测本机网络环境…")
    else:
        if not is_unpacked():
            _emit(76, "首次连接正在解压本机远程桌面组件（约 10 秒）…")
        else:
            _emit(78, "正在检测本机网络环境…")
        exe = ensure_binary()
    srv = resolve_server_ip()
    if not core_exe:
        write_config(server_ip=srv)
    probe = network_probe()

    mode = "relay" if force_relay else "p2p"
    target = ("%s/r" % rd_id) if force_relay else rd_id
    bypassed = probe["server_bypassed"]
    peer_ip = ""

    # 1) 优先正向局域网直连探测（同网段直接连对端 :21118，0 消耗 jing 带宽；已有反向内网桥时限时 120ms 并行探测）
    if not force_relay and lan_ips and not (native and rev_target):      # 原版窗口优先走桥：断网和对方断开都靠它分辨
        _emit(83, "正在探测局域网直连…")
        lan_hit = _probe_lan_direct(lan_ips, direct_port, probe["tun_ifs"], timeout=(0.12 if rev_target else 0.25))
        if lan_hit:
            target = lan_hit if int(direct_port) == DIRECT_PORT else ("%s:%d" % (lan_hit, int(direct_port)))
            mode = "lan"
            peer_ip = lan_hit

    # 1b) 若跨路由器/跨网段内网已建立反向直连桥（如 622/worker -> 10.90.x.x，60+ Mbps），直接走桥接地址
    if mode != "lan" and not force_relay and rev_target:
        target = rev_target
        mode = "lan"
        peer_ip = rev_peer_ip or ""

    # 2) 非内网直连且本机开了 Clash/Mihomo TUN：自动请求管理员热修复绕过 TUN（让 P2P 打洞成功）
    if mode != "lan" and not force_relay and auto_bypass and probe["tun_active"]:
        need_ip = public_ip if (public_ip and IPV4_RE.match(public_ip) and not _ip_is_bypassed(public_ip, probe["tun_ifs"])) else ""
        if (not probe["server_bypassed"]) or need_ip:
            _emit(88, "正在配置代理 TUN 绕过以加速 P2P 直连…")
        br = apply_tun_bypass([public_ip] if public_ip else [], prompt_uac=True)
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
            "--server", "%s:%d" % (srv, REND_PORT),
            "--key", SERVER_KEY,
        ]
        if force_relay:
            argv.append("--force-relay")
        kbps, fps, tier = link_tier(mode, peer_ip)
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
            pop_kw["creationflags"] = NOWIN | NEW_PGROUP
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
        with _LOCK:
            _EMBED_PROCS[skey] = proc
        meta_rec = dict(target_meta) if isinstance(target_meta, dict) else {}
        meta_rec.setdefault("alias", skey)
        meta_rec.setdefault("rd_id", rd_id or "")
        meta_rec["lan_ips"] = list(dict.fromkeys(list(meta_rec.get("lan_ips") or []) + list(lan_ips or []) + ([peer_ip] if peer_ip else [])))
        if public_ip and not meta_rec.get("public_ip"):
            meta_rec["public_ip"] = public_ip
        register_outbound(skey, meta_rec)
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
    _prepare_peer_prefs(target, force_relay=bool(force_relay))
    if native:
        close_embedded_client(skey)
        ico, png = _app_icon("app.ico"), _app_icon("app-256.png")
        if png:
            rdesk_viewer.put_logo(exe, png)
        rdesk_viewer.put_marks(exe)
        try:
            rdesk_viewer.write_prefs(_cfg_dir(), target, label, mode == "lan")
        except OSError as e:
            log.warning("写原版远控窗口的设置失败：%s", e)
    _emit(95, "正在打开远程桌面窗口（%s）…" % mode_zh)

    argv = [exe, "--connect", target]
    if rd_pw:
        argv += ["--password", rd_pw]
    log.info("拉起内置远程桌面：target=%s mode=%s peer_ip=%s tun_bypassed=%s", target, mode, peer_ip, bypassed)
    pop_kw = dict(
        env=rd_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if sys.platform == "win32":
        pop_kw["creationflags"] = NEW_PGROUP
    else:
        pop_kw["start_new_session"] = True
    subprocess.Popen(argv, **pop_kw)
    if native:
        with _LOCK:
            sess = _EMBED_PROCS[skey] = rdesk_viewer.ViewerSession(exe, target, label, select=lambda: subprocess.Popen([exe, "--connect", target], **pop_kw))
        if ico:
            rdesk_viewer.dress(sess, ico)
        rec = dict(target_meta or {})
        rec.setdefault("alias", skey)
        rec.setdefault("rd_id", rd_id)
        rec["lan_ips"] = list(dict.fromkeys(list(rec.get("lan_ips") or []) + list(lan_ips or []) + ([peer_ip] if peer_ip else [])))
        rec["public_ip"] = rec.get("public_ip") or public_ip
        register_outbound(skey, rec)
    return {
        "ok": True,
        "native": native,
        "target": target,
        "mode": mode,
        "peer_ip": peer_ip,
        "tun_active": probe["tun_active"],
        "tun_bypassed": bypassed,
    }
