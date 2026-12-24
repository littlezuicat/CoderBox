# -*- coding: utf-8 -*-
"""系统自带的 sshd：“开启系统 SSH”功能已停用（2026-12-23 用户要求），这里只负责收尾。

2026-12-14 到 12-23 的版本可以让工具箱装/启用系统 sshd，给同账号设备加公钥，并在路由器上做 UPnP 端口映射。现在启动后 retire() 自动撤掉：
· 不再上报给同账号设备（对方会自己把这个地址从地址池里去掉，改走工具箱内置的 SSH）；删掉路由器映射；删掉带 majing-devdisco 注释的公钥。
· sshd 是工具箱装的 / 开的（状态文件里 fresh=True）才一起停掉；**系统本来就有的不停，它的配置和防火墙也不动**。
· 要管理员权限的部分（停服务、管理员账号的公钥文件）弹一次确认，用户拒绝了就不再弹。
**密码登录保持开着**（2026-12-14 用户要求）：旧版写过的“只允许密钥登录”会自动改回来（auto_open_password）。
"""
import getpass
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

log = logging.getLogger("majing.syssshd")

KEY_TAG = "majing-devdisco"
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


def login_user():
    u = getpass.getuser()
    return u if u and not re.search(r"[\s'\"#\\/@:]", u) else ""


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
  if ($c.mode -eq 'pwopen' -and (Test-Path $conf)) {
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
if ($res.ok) { exit 0 } else { exit 2 }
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
    if mode == "pwopen":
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
        r = _win_elevated({"mode": "pwopen", "fresh": False, "admin": False, "keys": []})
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


# ------------------------------------------------------------------ 收尾：撤掉旧版开启时加的东西
def _drop_mapping(st, tag):
    """删掉旧版在路由器上加的端口映射。返回 True = 已经没有了，不用再管。"""
    from majing.core import upnp
    ext, lip = int(st.get("ext_port") or 0), st.get("map_ip") or ""
    if not ext or not lip:
        return True
    try:
        gw = upnp.discover([lip])
        if gw is None:                                       # 换了网络 / 路由器没应答：下次启动再试
            return False
        log.info("删除 UPnP 映射 %d：%s", ext, "已删" if upnp.remove_mapping(gw, ext, tag) else "已经不在了")
        return True
    except Exception as e:                                   # noqa: BLE001
        log.info("删除 UPnP 映射失败：%s", e)
        return False


def retire(tag):
    """旧版开过“系统 SSH”的电脑：撤干净。可以重复调用，没开过的什么也不做。tag = 本机设备 ID（认自己加的映射用）。"""
    with _LOCK:
        st = _load()
        if enabled():
            _settings().set("sys_sshd", False)
            st["retire"] = True
            _save(st)
        if not st.get("retire"):
            return
        if not st.get("keys_done"):
            try:
                _write_user_keys([])
            except OSError as e:
                log.info("删除授权公钥失败：%s", e)
            fresh, admin = bool(st.get("fresh")), bool(st.get("admin"))
            st["keys_done"] = True                           # 先记下来：管理员确认只弹这一次
            _save(st)
            r = {"ok": True}
            if sys.platform == "win32" and (admin or fresh):
                r = _win_elevated({"mode": "disable", "fresh": fresh, "admin": admin, "keys": []})
            elif sys.platform == "darwin" and fresh:
                r = _mac_elevated("disable", fresh)
            log.info("停用系统 SSH（工具箱装的=%s）：%s", fresh, r)
        if _drop_mapping(st, tag):
            _save({})


def _startup():
    from majing.core import sharetunnel, sshserver
    time.sleep(10)
    auto_open_password()
    try:
        tag = sharetunnel.device_id(sshserver._host_key())   # 映射上写着设备 ID，拿不到就认不出是不是自己加的
    except Exception:                                        # noqa: BLE001
        tag = ""
    try:
        retire(tag or "local")
    except Exception as e:                                   # noqa: BLE001
        log.warning("停用系统 SSH 出错：%s", e)


def start():
    if supported():
        threading.Thread(target=_startup, daemon=True, name="syssshd").start()
