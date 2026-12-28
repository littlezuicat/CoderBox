# -*- coding: utf-8 -*-
"""远程桌面的公用部分：中控地址、端口、内置程序放在哪、隔离用的环境变量。"""
import os
import re
import sys
import threading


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
AGENT_VERSION = "1.1.4"
DIRECT_PORT = 21118
RELAY_PORT = 21117
REND_PORT = 21116
PEER_IDLE = 12.0         # 被控端：主控一直有心跳，这么久没动静就是没了，两头断开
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


# ---- 主控、被控、防回环几个文件共用的运行状态：放在最底层，它们才不用互相引用
_HOST_PROC = None             # 被控端的 RustDesk 进程
_EMBED_PROCS = {}  # session_key -> subprocess.Popen (自编译无头 RustDesk 协议核心)
_ACTIVE_OUTBOUND = {}         # session_key -> {machine_id, rd_id, lan_ips, public_ip, hostname, alias, ts}
_CM_PIDS = set()


def _host_alive():
    return _HOST_PROC is not None and _HOST_PROC.poll() is None


def _app_icon(name):
    for d in (os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), getattr(sys, "_MEIPASS", "")):
        p = os.path.join(d, "res", name)
        if d and os.path.isfile(p):
            return p
    return ""
