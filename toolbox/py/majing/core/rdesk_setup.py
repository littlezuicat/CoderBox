# -*- coding: utf-8 -*-
"""解压内置 RustDesk、写它的隔离配置、读它的 ID。"""
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile

from . import rdesk_base, rdesk_net


log = logging.getLogger("majing.rdesk")
_HOST_ID = ""
_HOST_ID_ENC = ""     # 读到上面那个 ID 时配置文件里的 enc_id；RustDesk 会自己换 ID，这个变了就要重读


def is_unpacked():
    """本机内置 RustDesk 是否已完成首次解压（避免重复提示初始化）。"""
    if sys.platform not in ("win32", "darwin"):
        return False
    exe = rdesk_base._unpacked_exe()
    if not os.path.isfile(exe):
        if sys.platform == "darwin":
            src = rdesk_base.bundled_installer()
            return bool(src and not src.endswith(".dmg") and os.path.isfile(src))
        return False
    try:
        with open(rdesk_base._ver_marker(), encoding="ascii") as f:
            return f.read().strip() == rdesk_base.RUSTDESK_VER
    except OSError:
        return sys.platform == "darwin"


def _extract_mac_dmg(dmg_path):
    """macOS 静默挂载内置 RustDesk DMG 并拷出保留官方签名的 RustDesk.app 到隔离目录。"""
    dst_app = rdesk_base._unpacked_app()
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
    return rdesk_base._unpacked_exe()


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
    with rdesk_base._LOCK:
        exe = rdesk_base._unpacked_exe()
        marker = rdesk_base._ver_marker()
        have_ver = ""
        try:
            with open(marker, encoding="ascii") as f:
                have_ver = f.read().strip()
        except OSError:
            pass
        if os.path.isfile(exe) and have_ver == rdesk_base.RUSTDESK_VER:
            if sys.platform == "win32":
                _ensure_win_ipc_isolated(exe)
            return exe
        src = rdesk_base.bundled_installer()
        if sys.platform == "darwin":
            if os.path.isfile(exe) and (not src or not src.endswith(".dmg")):
                try:
                    with open(marker, "w", encoding="ascii") as f:
                        f.write(rdesk_base.RUSTDESK_VER)
                except OSError:
                    pass
                return exe
            if not src:
                raise RuntimeError("未找到内置远程桌面组件（%s）" % rdesk_base._mac_arch_dmg())
            if src.endswith(".dmg"):
                if not os.path.isfile(exe) or have_ver != rdesk_base.RUSTDESK_VER:
                    log.info("首次初始化 macOS 内置远程桌面组件（v%s）…", rdesk_base.RUSTDESK_VER)
                    exe = _extract_mac_dmg(src)
                    try:
                        with open(marker, "w", encoding="ascii") as f:
                            f.write(rdesk_base.RUSTDESK_VER)
                    except OSError:
                        pass
            else:
                exe = src
            r = subprocess.run(
                [exe, "--get-id"],
                env=rdesk_base.rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25,
            )
            if r.stdout and r.stdout.strip().isdigit():
                global _HOST_ID
                _HOST_ID = r.stdout.strip()
            return exe
        if not src:
            if os.path.isfile(exe):
                _ensure_win_ipc_isolated(exe)
                return exe
            raise RuntimeError("未找到内置远程桌面组件（%s）" % rdesk_base.RUSTDESK_BIN_NAME)
        log.info("首次初始化内置远程桌面组件（v%s）…", rdesk_base.RUSTDESK_VER)
        # 运行内置单文件 --get-id，自动将便携版文件解压到隔离 LOCALAPPDATA\\rustdesk\\ 并生成隔离 ID
        r = subprocess.run(
            [src, "--get-id"],
            env=rdesk_base.rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40, creationflags=rdesk_base.NOWIN,
        )
        if not os.path.isfile(exe):
            # 兜底：若某些环境未自解压到 Local\rustdesk，直接拷贝一份到隔离 bin 目录
            alt_dir = os.path.join(rdesk_base.home_dir(), "AppData", "Local", "rustdesk")
            os.makedirs(alt_dir, exist_ok=True)
            shutil.copy2(src, exe)
        _ensure_win_ipc_isolated(exe)
        try:
            with open(marker, "w", encoding="ascii") as f:
                f.write(rdesk_base.RUSTDESK_VER)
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
            with open(os.path.join(rdesk_base._cfg_dir(), "RustDesk.toml"), encoding="utf-8", errors="replace") as f:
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
        env=rdesk_base.rd_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=rdesk_base.NOWIN,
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
    cdir = cfg_dir or rdesk_base._cfg_dir()
    os.makedirs(cdir, exist_ok=True)
    srv = server_ip or rdesk_net.resolve_server_ip()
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
        "relay-server = '%s:%d'" % (srv, rdesk_base.RELAY_PORT),
        "key = '%s'" % rdesk_base.SERVER_KEY,
        "direct-server = 'Y'",
        "enable-lan-discovery = 'N'",                       # 不然谁在内网里喊一声，它就把电脑名、用户名、ID 明文报出去
        "verification-method = 'use-permanent-password'",
    ]
    if lan_ip and not rdesk_net._is_fake_ip(lan_ip):
        opts.append("local-ip-addr = '%s'" % lan_ip)

    cfg2 = (
        "rendezvous_server = '%s:%d'\n"
        "nat_type = %s\n"
        "serial = 0\n\n"
        "[options]\n"
        "%s\n"
    ) % (srv, rdesk_base.REND_PORT, nat_type, "\n".join(opts))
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
    pdir = os.path.join(rdesk_base._cfg_dir(), "peers")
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
