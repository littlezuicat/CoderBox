# -*- coding: utf-8 -*-
"""系统自带的 sshd（2026-12-14 用户需求）：被控端把工具箱退了，同账号的主控也能用原生 ssh / VS Code 在内网直连过来。

开启（用户在「共享设备 → 我是被控」里点一次，弹一次管理员确认）：
· Windows：没有 OpenSSH 服务端就装（Add-WindowsCapability）→ 设为自动启动并启动；**是我们新装的**才“加固”：
  防火墙规则只放行内网网段。**不关密码登录**（2026-12-14 用户要求：密码登录一律保持开着，以后也不要关）；
  旧版写进 sshd_config 的“# Majing Toolbox: key-only login / PasswordAuthentication no”两行，每次开启时自动删掉。
  用户本来就有的 sshd，配置和防火墙一律不动。管理员账号的公钥写 C:\\ProgramData\\ssh\\administrators_authorized_keys（按 SID 设权限）。
· macOS：osascript 弹系统的管理员密码框（工具箱拿不到密码）→ launchctl 开启远程登录；旧版写的只允许密钥的 sshd_config.d/100-majing.conf 会删掉。
· 授权的公钥 = 本机通用密钥（三端同步的同一把）+ 同账号在线设备上报的公钥，每行带注释 majing-devdisco，关闭时只删这些行。
上报（devdisco 的在线表）：{user 系统账号, port, key 主机公钥(ed25519), wan 路由器 UPnP 映射出来的“外侧IP:端口”}。
主控拿到后连一下、核对主机公钥，对得上才把这个地址写进 ~/.ssh/config（syssshd 只负责被控这一侧）。
"""
import base64
import getpass
import json
import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

import paramiko

log = logging.getLogger("majing.syssshd")
logging.getLogger("majing.probe").setLevel(logging.CRITICAL)

KEY_TAG = "majing-devdisco"
REFRESH_SECS = 600                     # UPnP 映射、主机公钥多久复查一次
_LOCK = threading.RLock()
_NOWIN = 0x08000000 if sys.platform == "win32" else 0


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path():
    return os.path.join(_data_dir(), "syssshd.json")


def _load():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _save(d):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, _state_path())


def _settings():
    from majing.settings import settings
    return settings


def supported():
    return sys.platform in ("win32", "darwin")


def enabled():
    return bool(_settings().get("sys_sshd", False))


def upnp_enabled():
    return bool(_settings().get("sys_sshd_upnp", True))


def _run(argv, timeout=15):
    return subprocess.run(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=_NOWIN)


# ------------------------------------------------------------------ 本机 sshd 现状（都不需要管理员权限）
def _config_paths():
    if sys.platform == "win32":
        return [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "ssh", "sshd_config")]
    return ["/etc/ssh/sshd_config"] + sorted(
        os.path.join("/etc/ssh/sshd_config.d", f) for f in (os.listdir("/etc/ssh/sshd_config.d") if os.path.isdir("/etc/ssh/sshd_config.d") else []))


def sshd_port():
    """sshd_config 里的 Port（第一个 Match 之前的；没写就是 22）。"""
    for p in _config_paths():
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for ln in f:
                    s = ln.strip()
                    if re.match(r"(?i)^match\s", s):
                        break
                    m = re.match(r"(?i)^port\s+(\d+)", s)
                    if m and 1 <= int(m.group(1)) <= 65535:
                        return int(m.group(1))
        except OSError:
            continue
    return 22


def installed():
    if sys.platform == "win32":
        r = _run(["sc.exe", "query", "sshd"])
        return r.returncode == 0
    return os.path.exists("/usr/sbin/sshd")


def running(port=None):
    """本机 127.0.0.1:port 上能读到 SSH banner 才算在跑。"""
    port = port or sshd_port()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.5) as s:
            s.settimeout(2.0)
            return s.recv(64).startswith(b"SSH-")
    except OSError:
        return False


_KEY_CACHE = {"t": 0.0, "port": 0, "key": ""}


def host_key(port=None, force=False):
    """连一下本机 sshd 拿它的 ed25519 主机公钥（base64）。Windows 上公钥文件普通用户读不到，所以不读文件。"""
    port = port or sshd_port()
    if not force and _KEY_CACHE["port"] == port and time.time() - _KEY_CACHE["t"] < 3600 and _KEY_CACHE["key"]:
        return _KEY_CACHE["key"]
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
    except OSError:
        return ""
    t = paramiko.Transport(s)
    t.set_log_channel("majing.probe")                     # 连不上时 paramiko 会打整段异常，静音
    try:
        t.get_security_options().key_types = ("ssh-ed25519",)
        t.start_client(timeout=6)
        k = t.get_remote_server_key()
        key = k.get_base64() if k.get_name() == "ssh-ed25519" else ""
    except Exception as e:                                   # noqa: BLE001
        log.info("取本机 sshd 主机公钥失败：%s", e)
        key = ""
    finally:
        t.close()
    _KEY_CACHE.update(t=time.time(), port=port, key=key)
    return key


def login_user():
    u = getpass.getuser()
    return u if u and not re.search(r"[\s'\"#\\/@:]", u) else ""


def is_win_admin():
    """当前 Windows 账号在不在 Administrators 组（UAC 下是“仅用于拒绝”也算：sshd 按组判断，会用 administrators_authorized_keys）。"""
    if sys.platform != "win32":
        return False
    try:
        r = _run(["whoami", "/groups"], timeout=10)
        return b"S-1-5-32-544" in r.stdout
    except Exception:                                        # noqa: BLE001
        return False


def check_login(port=None):
    """用通用密钥登一下本机 sshd，确认主控那边真能登上来。"""
    from majing.core import sshhosts
    port = port or sshd_port()
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        c.connect("127.0.0.1", port, username=login_user(), key_filename=sshhosts.key_path(), allow_agent=False,
                  look_for_keys=False, timeout=5, banner_timeout=5, auth_timeout=8)
        return True, ""
    except paramiko.AuthenticationException:
        return False, "公钥没被接受"
    except Exception as e:                                   # noqa: BLE001
        return False, str(e)
    finally:
        c.close()


# ------------------------------------------------------------------ 要授权的公钥
def _wanted_keys():
    from majing.core import devdisco, sshhosts
    out = []
    try:
        sshhosts.ensure_key()
        with open(sshhosts.key_path() + ".pub", encoding="ascii") as f:
            parts = f.read().split()
        if len(parts) >= 2:
            out.append("%s %s %s" % (parts[0], parts[1], KEY_TAG))
    except Exception as e:                                   # noqa: BLE001
        log.warning("读通用密钥公钥失败：%s", e)
    with devdisco.monitor._lock:
        pubs = [p.get("pub") for p in devdisco.monitor._peers.values() if p.get("pub")]
    for b in pubs:
        line = "ssh-ed25519 %s %s" % (b, KEY_TAG)
        if not any(b in x for x in out):
            out.append(line)
    return out


def _user_keys_file():
    return os.path.join(os.path.expanduser("~"), ".ssh", "authorized_keys")


def _write_user_keys(keys):
    """~/.ssh/authorized_keys：删掉我们以前写的行，再写入 keys（不动用户自己的行）。"""
    p = _user_keys_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    lines = []
    if os.path.exists(p):
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = [ln.rstrip("\r\n") for ln in f if ln.strip() and not ln.rstrip().endswith(KEY_TAG)]
    lines += keys
    if not keys and not lines and not os.path.exists(p):
        return
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    if sys.platform != "win32":
        os.chmod(p, 0o600)


# ------------------------------------------------------------------ 提权执行
_PS = r"""param([string]$Cfg)
$ErrorActionPreference = 'Stop'
$c = Get-Content -Raw -Encoding UTF8 $Cfg | ConvertFrom-Json
$res = @{ ok = $false; fresh = [bool]$c.fresh; error = '' }
$utf8 = New-Object System.Text.UTF8Encoding($false)
try {
  $conf = Join-Path $env:ProgramData 'ssh\sshd_config'
  if ($c.mode -eq 'enable') {
    $svc = Get-Service sshd -ErrorAction SilentlyContinue
    if (-not $svc) {
      $res.fresh = $true
      $cap = Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*' | Select-Object -First 1
      if (-not $cap) { throw 'NO_CAPABILITY' }
      if ($cap.State -ne 'Installed') { Add-WindowsCapability -Online -Name $cap.Name | Out-Null }
      $svc = Get-Service sshd
    }
    Set-Service sshd -StartupType Automatic
    if ((Get-Service sshd).Status -ne 'Running') { Start-Service sshd }
    if ($res.fresh) { for ($i = 0; $i -lt 20 -and -not (Test-Path $conf); $i++) { Start-Sleep -Milliseconds 300 } }
  }
  if (($c.mode -eq 'enable' -or $c.mode -eq 'pwopen') -and (Test-Path $conf)) {
      # 密码登录保持开着：只删旧版工具箱自己加的那两行（标记行 + 紧跟的 PasswordAuthentication no），用户自己写的不动
      $lines = [string[]][IO.File]::ReadAllLines($conf)
      $out = New-Object System.Collections.Generic.List[string]
      $drop = $false; $changed = $false
      foreach ($l in $lines) {
        if ($l.Trim() -eq '# Majing Toolbox: key-only login') { $drop = $true; $changed = $true; continue }
        if ($drop -and $l -match '^\s*PasswordAuthentication\s+no\s*$') { $drop = $false; continue }
        $drop = $false; $out.Add($l)
      }
      if ($changed) { [IO.File]::WriteAllLines($conf, [string[]]$out, $utf8); Restart-Service sshd -ErrorAction SilentlyContinue; $res.pw_restored = $true }
  }
  if ($c.mode -eq 'enable' -and $res.fresh) {
      $ranges = @('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')
      if (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -RemoteAddress $ranges -Profile Any -Enabled True
      } else {
        New-NetFirewallRule -Name 'Majing-sshd' -DisplayName 'Majing sshd (LAN only)' -Direction Inbound -Protocol TCP -LocalPort ([int]$c.port) -RemoteAddress $ranges -Profile Any -Action Allow | Out-Null
      }
  }
  if ($c.admin) {
    $f = Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'
    $keep = @()
    if (Test-Path $f) { $keep = @([IO.File]::ReadAllLines($f) | Where-Object { $_.Trim() -and ($_.TrimEnd() -notmatch 'majing-devdisco$') }) }
    $all = @($keep) + @($c.keys)
    if ($all.Count -gt 0 -or (Test-Path $f)) {
      [IO.File]::WriteAllLines($f, [string[]]$all, $utf8)
      & icacls.exe $f /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
    }
  }
  if ($c.mode -eq 'disable' -and $c.fresh) {
    Stop-Service sshd -ErrorAction SilentlyContinue
    Set-Service sshd -StartupType Manual -ErrorAction SilentlyContinue
  }
  $res.ok = $true
} catch { $res.error = $_.Exception.Message }
try { [IO.File]::WriteAllText($c.result, ($res | ConvertTo-Json -Compress), $utf8) } catch {}
if ($res.ok) { exit 0 } elseif ($res.error -eq 'NO_CAPABILITY') { exit 3 } else { exit 2 }
"""


def _work_dir():
    """提权脚本的临时目录：放在本用户自己的数据目录里。不能用系统临时目录——工具箱有时是在 TEMP=C:\\Windows\\TEMP 的环境里
    启动的（2026-12-14 用户机器上就是），管理员进程在那里写的文件归 Administrators 所有，普通权限的工具箱读不到结果。"""
    cands = []
    try:
        cands.append(os.path.join(_data_dir(), "tmp"))
    except OSError:
        pass
    cands.append(os.path.join(os.path.expanduser("~"), "AppData", "Local", "MajingToolbox", "tmp"))
    for d in cands:
        try:
            os.makedirs(d, exist_ok=True)
            return tempfile.mkdtemp(prefix="mjsshd_", dir=d)
        except OSError:
            continue
    return tempfile.mkdtemp(prefix="mjsshd_")


def _powershell_exe():
    p = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return p if os.path.isfile(p) else "powershell.exe"


def _win_elevated(cfg, timeout_ms=20 * 60 * 1000):
    import ctypes
    from ctypes import wintypes as wt
    tmp = _work_dir()
    ps1, cj, rj = (os.path.join(tmp, n) for n in ("setup.ps1", "cfg.json", "result.json"))
    with open(ps1, "w", encoding="utf-8-sig") as f:              # 5.1 读无 BOM 的脚本按系统编码
        f.write(_PS)
    with open(cj, "w", encoding="utf-8") as f:
        json.dump({**cfg, "result": rj}, f, ensure_ascii=False)

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
                    ("lpDirectory", wt.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR),
                    ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE)]
    sh, k = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    sh.ShellExecuteExW.argtypes = [ctypes.POINTER(SEI)]
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.WaitForSingleObject.restype = wt.DWORD
    k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    e = SEI()
    e.cbSize = ctypes.sizeof(SEI)
    e.fMask = 0x00000040                                         # SEE_MASK_NOCLOSEPROCESS
    e.lpVerb, e.lpFile, e.nShow = "runas", _powershell_exe(), 0
    e.lpParameters = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s" -Cfg "%s"' % (ps1, cj)
    t0 = time.time()
    try:
        if not sh.ShellExecuteExW(ctypes.byref(e)):
            err = ctypes.get_last_error()
            log.info("系统 sshd 提权没拉起来：错误码 %s", err)
            return {"ok": False, "cancelled": True} if err == 1223 else {"ok": False, "error": "没能拉起管理员权限（错误码 %s）" % err}
        code = wt.DWORD(259)
        if e.hProcess:
            w = k.WaitForSingleObject(e.hProcess, timeout_ms)
            k.GetExitCodeProcess(e.hProcess, ctypes.byref(code))
            k.CloseHandle(e.hProcess)
        else:
            w = None
        if code.value == 259:                                    # 没拿到进程句柄 / 还在跑：再等等结果文件
            for _ in range(60):
                if os.path.exists(rj):
                    break
                time.sleep(0.5)
        r, why = None, ""
        for _ in range(6):                                       # 结果文件可能刚写完还被占着
            try:
                with open(rj, encoding="utf-8-sig") as f:
                    r = json.load(f)
                break
            except Exception as ex:                              # noqa: BLE001
                why = "%s: %s" % (type(ex).__name__, ex)
                time.sleep(0.2)
        log.info("系统 sshd 提权脚本（%s）：等待=%s 退出码=%s 用时 %.1fs 结果=%s%s", cfg.get("mode"), w, code.value, time.time() - t0,
                 r if r is not None else "读不到", "" if r is not None else "（%s）" % why)
        if r is not None:
            return r
        if code.value == 0:                                      # 结果文件读不到，但脚本是走完了正常退出的
            return {"ok": True}
        if code.value == 3:
            return {"ok": False, "error": "NO_CAPABILITY"}
        if code.value == 259:
            return {"ok": False, "error": "管理员脚本超时没有结束"}
        return {"ok": False, "error": "管理员脚本没有成功（退出码 %s）" % code.value}
    finally:
        for n in (ps1, cj, rj):
            try:
                os.remove(n)
            except OSError:
                pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass


def _mac_elevated(mode, fresh):
    conf = "/etc/ssh/sshd_config.d/100-majing.conf"
    if mode == "enable":
        cmd = ("launchctl enable system/com.openssh.sshd; "
               "launchctl bootstrap system /System/Library/LaunchDaemons/ssh.plist 2>/dev/null; ")
        # 密码登录保持开着（用户要求）：旧版写的只允许密钥的配置删掉并重启 sshd
        cmd += "if [ -f %s ]; then rm -f %s; launchctl kickstart -k system/com.openssh.sshd; fi; true" % (conf, conf)
    elif mode == "pwopen":
        cmd = "rm -f %s; launchctl kickstart -k system/com.openssh.sshd 2>/dev/null; true" % conf
    else:
        cmd = ("rm -f %s; launchctl bootout system/com.openssh.sshd 2>/dev/null; launchctl disable system/com.openssh.sshd; true" % conf
               if fresh else "true")
    script = "do shell script " + json.dumps(cmd) + " with administrator privileges"
    r = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, timeout=180)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace")
        return {"ok": False, "cancelled": "-128" in err, "error": err.strip()}
    return {"ok": True, "fresh": fresh}


# ------------------------------------------------------------------ 密码登录保持开着（2026-12-14 用户要求，以后也不要关）
_MARK = "# Majing Toolbox: key-only login"
_MAC_CONF = "/etc/ssh/sshd_config.d/100-majing.conf"


def pw_locked():
    """旧版工具箱有没有在本机 sshd 配置里关掉密码登录（读配置文件，不需要管理员）。"""
    if sys.platform == "darwin":
        return os.path.exists(_MAC_CONF)
    for p in _config_paths():
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                if any(ln.strip() == _MARK for ln in f):
                    return True
        except OSError:
            continue
    return False


def open_password():
    """把旧版写的“只允许密钥登录”删掉（弹一次管理员确认）。返回 {ok, error?, cancelled?}。"""
    if not pw_locked():
        return {"ok": True}
    if sys.platform == "win32":
        r = _win_elevated({"mode": "pwopen", "fresh": False, "admin": False, "keys": [], "port": sshd_port()})
    else:
        r = _mac_elevated("pwopen", False)
    log.info("恢复系统 sshd 的密码登录：%s", r)
    return r


def auto_open_password():
    """启动后调：本机 sshd 被旧版关了密码登录就自动恢复；只自动试一次（拒绝了不再弹）。"""
    try:
        if not supported() or not pw_locked() or _settings().get("sshd_pw_reopen_tried"):
            return
        _settings().set("sshd_pw_reopen_tried", True)
        open_password()
    except Exception as e:  # noqa: BLE001
        log.warning("恢复密码登录失败：%s", e)


# ------------------------------------------------------------------ 开启 / 关闭
def enable(progress=None):
    """开启：装/启用系统 sshd 并授权同账号公钥。返回 {ok, error?, cancelled?}。会弹一次管理员确认。"""
    progress = progress or (lambda t: None)
    if not supported():
        return {"ok": False, "error": "这个系统暂不支持。"}
    user = login_user()
    if not user:
        return {"ok": False, "error": "当前系统账号名里有空格或特殊字符，原生 ssh 不好用这个名字登录。"}
    with _LOCK:
        st = _load()
        fresh = bool(st.get("fresh")) or not installed() or (sys.platform == "darwin" and not running())
        keys = _wanted_keys()
        admin = is_win_admin()
        progress("等待管理员确认…")
        if sys.platform == "win32":
            r = _win_elevated({"mode": "enable", "fresh": fresh, "admin": admin, "keys": keys if admin else [], "port": sshd_port()})
            if r.get("error") == "NO_CAPABILITY":
                r["error"] = "这台 Windows 没有自带 OpenSSH 服务端组件（可能是精简版系统）。"
        else:
            r = _mac_elevated("enable", fresh)
        if not r.get("ok"):
            return {"ok": False, "cancelled": bool(r.get("cancelled")), "error": r.get("error") or ("已取消" if r.get("cancelled") else "开启失败")}
        fresh = bool(r.get("fresh", fresh))
        if not admin:
            _write_user_keys(keys)
        st.update(fresh=fresh, admin=admin, keys=keys, t=time.time())
        _save(st)
        progress("检查能不能用密钥登录…")
        for _ in range(10):
            if running():
                break
            time.sleep(0.5)
        ok, why = check_login()
        if not ok:
            return {"ok": False, "error": "系统 sshd 开好了，但用通用密钥登不上：%s" % why}
        _settings().set("sys_sshd", True)
    keeper.wake()
    return {"ok": True, "fresh": fresh}


def disable():
    """关闭：撤掉我们授权的公钥、删 UPnP 映射；sshd 是我们装/开的才一起停掉。"""
    with _LOCK:
        st = _load()
        fresh, admin = bool(st.get("fresh")), bool(st.get("admin"))
        if sys.platform == "win32" and (admin or fresh):
            r = _win_elevated({"mode": "disable", "fresh": fresh, "admin": admin, "keys": [], "port": sshd_port()})
        elif sys.platform == "darwin" and fresh:
            r = _mac_elevated("disable", fresh)
        else:
            r = {"ok": True}
        if not r.get("ok"):
            return {"ok": False, "cancelled": bool(r.get("cancelled")), "error": r.get("error") or "关闭失败"}
        try:
            _write_user_keys([])
        except OSError:
            pass
        keeper.drop_mapping()
        _settings().set("sys_sshd", False)
        _save({})
    keeper.wake()
    return {"ok": True}


def set_upnp(on):
    _settings().set("sys_sshd_upnp", bool(on))
    if not on:
        keeper.drop_mapping()
    keeper.wake()
    return status()


# ------------------------------------------------------------------ 状态 / 上报
def status():
    st = _load()
    on = enabled()
    port = sshd_port()
    run = running(port) if on or installed() else False
    with keeper.lock:
        up = dict(keeper.upnp)
    pending = 0
    if on and st.get("admin"):
        have = set(st.get("keys") or [])
        pending = len([k for k in _wanted_keys() if k not in have])
    return {"supported": supported(), "enabled": on, "installed": installed(), "running": run, "port": port,
            "user": login_user(), "fresh": bool(st.get("fresh")), "keys_pending": pending,
            "upnp": upnp_enabled(), "wan": up.get("wan", ""), "upnp_error": up.get("error", ""), "router": up.get("router", "")}


def report():
    """给在线表上报的 sshd 信息；没开启或没在跑返回 None。"""
    if not enabled():
        return None
    port = sshd_port()
    key = host_key(port)
    user = login_user()
    if not key or not user:
        return None
    with keeper.lock:
        wan = keeper.upnp.get("wan", "")
    return {"user": user, "port": port, "key": key, "wan": wan}


# ------------------------------------------------------------------ 后台：维持 UPnP 映射、补授权新设备的公钥
class Keeper:
    def __init__(self):
        self.lock = threading.Lock()
        self.upnp = {}                       # {wan, router, error, ext_port, local_ip}
        self._wake = threading.Event()
        self._started = False
        self._sig = None

    def start(self):
        with self.lock:
            if self._started:
                return
            self._started = True
        threading.Thread(target=self._loop, daemon=True, name="syssshd").start()
        t = threading.Timer(10, auto_open_password)
        t.daemon = True
        t.start()

    def wake(self):
        self._wake.set()

    def _tag(self):
        from majing.core import devdisco
        return devdisco.monitor.device_id() or "local"

    def _prefer_port(self):
        d = self._tag()
        return 20000 + (int(d) % 40000 if d.isdigit() else 2222)

    def drop_mapping(self):
        from majing.core import upnp
        st = _load()
        ext, lip = int(st.get("ext_port") or 0), st.get("map_ip") or ""
        with self.lock:
            self.upnp = {}
        if not ext or not lip:
            return
        try:
            gw = upnp.discover([lip])
            if gw and upnp.remove_mapping(gw, ext, self._tag()):
                log.info("已删除 UPnP 映射 %d", ext)
        except Exception as e:                               # noqa: BLE001
            log.info("删除 UPnP 映射失败：%s", e)
        st.pop("ext_port", None)
        st.pop("map_ip", None)
        _save(st) if st else None

    def _map(self):
        from majing.core import devdisco, upnp
        ips = devdisco._my_lan_ips()
        if not ips:
            return {"error": "没有内网地址"}
        gw = upnp.discover(ips)
        if gw is None:
            return {"error": "没发现支持 UPnP 的路由器（直接在内网里就不需要）"}
        st = _load()
        prefer = int(st.get("ext_port") or 0) or self._prefer_port()
        try:
            ext_ip, ext_port = upnp.ensure_mapping(gw, sshd_port(), self._tag(), prefer)
        except upnp.UpnpError as e:
            return {"router": gw.host, "error": str(e)}
        st.update(ext_port=ext_port, map_ip=gw.local_ip)
        _save(st)
        return {"router": gw.host, "wan": "%s:%d" % (ext_ip, ext_port), "ext_port": ext_port, "local_ip": gw.local_ip}

    def _tick(self):
        from majing.core import devdisco
        if not enabled():
            return
        if upnp_enabled():
            try:
                r = self._map()
            except Exception as e:                           # noqa: BLE001
                r = {"error": "UPnP 出错：%s" % e}
            with self.lock:
                self.upnp = r
        st = _load()
        if not st.get("admin") and sys.platform in ("win32", "darwin"):
            keys = _wanted_keys()                            # 非管理员账号 / macOS：新设备的公钥直接补进 ~/.ssh/authorized_keys
            if sorted(keys) != sorted(st.get("keys") or []):
                try:
                    _write_user_keys(keys)
                    st["keys"] = keys
                    _save(st)
                except OSError as e:
                    log.info("补授权公钥失败：%s", e)
        sig = json.dumps(report(), sort_keys=True)
        if sig != self._sig:
            self._sig = sig
            devdisco.monitor.wake()                          # 上报内容变了：马上让在线表知道

    def _loop(self):
        time.sleep(8)
        while True:
            try:
                self._tick()
            except Exception as e:                           # noqa: BLE001
                log.warning("系统 sshd 维护出错：%s", e)
            self._wake.wait(REFRESH_SECS)
            self._wake.clear()


keeper = Keeper()
