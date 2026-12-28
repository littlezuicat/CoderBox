# -*- coding: utf-8 -*-
"""Windows 被控端：投放和更新远控代理，经它快速准备桌面。"""
import base64
import json
import os
import re
import time

from majing.core.sshconn import _run


_WIN_AGENT_CACHE = {}  # alias -> {"port": int, "token": str, "ver": str, "hud": bool, "ts": float}


def _http_post_via_ssh_tunnel(c, port, token, body_bytes, path="/prep", timeout=55.0):
    """经 Paramiko SSH direct-tcpip 隧道直连远端 127.0.0.1:<port> 轻量远控组件（零 PowerShell / cmd 进程启动）。"""
    tr = c.get_transport()
    if not tr or not tr.is_active():
        return None
    chan = None
    try:
        chan = tr.open_channel("direct-tcpip", ("127.0.0.1", int(port)), ("127.0.0.1", 0), timeout=4.0)
        chan.settimeout(timeout)
        hdr = (
            "POST %s HTTP/1.1\r\n"
            "Host: 127.0.0.1:%d\r\n"
            "X-Majing-Token: %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n\r\n"
        ) % (path, int(port), token, len(body_bytes))
        chan.sendall(hdr.encode("ascii") + body_bytes)
        chunks = []
        while True:
            d = chan.recv(16384)
            if not d:
                break
            chunks.append(d)
        raw = b"".join(chunks)
        if b"\r\n\r\n" not in raw:
            return None
        head, body = raw.split(b"\r\n\r\n", 1)
        first = head.split(b"\r\n", 1)[0].decode("ascii", "replace")
        if " 200 " not in first:
            return None
        obj = json.loads(body.decode("utf-8", "replace"))
        return obj if isinstance(obj, dict) else None
    except Exception:                                        # noqa: BLE001
        return None
    finally:
        if chan is not None:
            try:
                chan.close()
            except Exception:                                # noqa: BLE001
                pass


def _try_win_agent_fast_prep(c, alias, body_bytes, want_ver):
    """Windows OpenSSH 极速通道：优先复用缓存的 (port, token) 走 direct-tcpip 直连 /prep；
    未命中时用极轻量 cmd.exe 一次读取 agent.json / rdesk_local.json 后走 direct-tcpip，完全跳过 ~1.5-2.5 秒的远端 PowerShell 冷启动。"""
    def _ver_ok(ver, hud_ok):
        if ver and (ver == want_ver or not want_ver):
            return True
        return bool(hud_ok and not ver)

    ent = _WIN_AGENT_CACHE.get(alias)
    if ent and _ver_ok(ent.get("ver") or "", ent.get("hud")):
        res = _http_post_via_ssh_tunnel(c, ent["port"], ent["token"], body_bytes, timeout=25.0)
        if isinstance(res, dict) and (res.get("ok") or res.get("loopback")):
            return res
        _WIN_AGENT_CACHE.pop(alias, None)

    cmd = (
        'echo ===AJ=== & '
        'if exist "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json" (type "%LOCALAPPDATA%\\MajingRdeskAgent\\agent.json") & '
        'echo. & echo ===TP=== & '
        'if exist "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json" (type "%LOCALAPPDATA%\\MajingToolbox\\rdesk_local.json")'
    )
    try:
        rc, out, _ = _run(c, cmd, timeout=8)
    except Exception:                                        # noqa: BLE001
        return None
    txt = out or ""
    sections = []
    if "===AJ===" in txt and "===TP===" in txt:
        p1 = txt.split("===AJ===", 1)[1]
        aj_part, tp_part = p1.split("===TP===", 1)
        sections = [aj_part.strip(), tp_part.strip()]
    else:
        sections = [txt.strip()]

    for sec in sections:
        m = re.search(r"\{.*\}", sec, re.S)
        if not m:
            continue
        try:
            j = json.loads(m.group(0))
        except Exception:                                    # noqa: BLE001
            continue
        if not isinstance(j, dict):
            continue
        port = int(j.get("port") or 0)
        tok = str(j.get("token") or "").strip()
        ver = str(j.get("version") or "").strip()
        hud_ok = bool(j.get("hud") is True)
        if not (port > 0 and tok and _ver_ok(ver, hud_ok)):
            continue
        res = _http_post_via_ssh_tunnel(c, port, tok, body_bytes, timeout=25.0)
        if isinstance(res, dict) and res.get("loopback"):
            return res
        if isinstance(res, dict) and res.get("ok"):
            _WIN_AGENT_CACHE[alias] = {"port": port, "token": tok, "ver": ver, "hud": hud_ok, "ts": time.time()}
            return res
    return None


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(262144)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def _win_to_sftp_path(sftp, win_path):
    p = str(win_path).replace("\\", "/")
    home = ""
    try:
        home = sftp.normalize(".") or ""
    except Exception:                                        # noqa: BLE001
        pass
    if home.startswith("/") and len(p) >= 2 and p[1] == ":" and not p.startswith("/"):
        return "/" + p
    return p


def _sftp_put_fast(sftp, local_path, remote_path, on_chunk=None):
    """高速管道化 SFTP 上传（128 KB 块 + set_pipelined，局域网实测 40–100 MB/s）。"""
    total = os.path.getsize(local_path)
    sent = 0
    last_t = 0.0
    with open(local_path, "rb") as src, sftp.open(remote_path, "wb") as dst:
        dst.set_pipelined(True)
        while True:
            buf = src.read(131072)
            if not buf:
                break
            dst.write(buf)
            sent += len(buf)
            now = time.time()
            if on_chunk and (now - last_t >= 0.25 or sent >= total):
                last_t = now
                on_chunk(sent, total)
    got = sftp.stat(remote_path).st_size or 0
    if got != sent:                                          # 管道写入时服务器报错（磁盘满）不会抛异常，要自己核对
        raise OSError("只传过去 %d / %d 字节，对方磁盘可能满了。" % (got, sent))


def _deploy_win_agent(c, alias, emit):
    """在远程 Windows 主机上部署/静默热更新「码境轻量远控组件」（majing_rdesk_core.exe --agent + 隔离远控内核），
    无需安装完整 75 MB 码境工具箱，全离线 SFTP 推送并复用已有远控内核缓存，启动后自动在右下角展示码境控制浮窗。"""
    from majing.core import rdesk

    core_local = rdesk.embedded_core_exe()
    if not core_local or not os.path.isfile(core_local):
        return {"ok": False, "error": "本机未找到码境轻量远控核心（majing_rdesk_core.exe）"}
    rd_local = rdesk.bundled_installer()
    core_sha = _file_sha256(core_local)
    rd_sha = _file_sha256(rd_local) if (rd_local and os.path.isfile(rd_local)) else ""

    emit(6, "正在检查 %s 远控组件状态…" % alias)
    ps_probe = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
        "New-Item -ItemType Directory -Force -Path $dir | Out-Null; "
        "$core = Join-Path $dir 'majing_rdesk_core.exe'; "
        "$coreSha = ''; if (Test-Path $core) { try { $coreSha = (Get-FileHash $core -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "$rdHomeExe = Join-Path $dir 'rd_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$rdHomeVer = Join-Path $dir 'rd_home\\.rdesk_ver'; "
        "$hasUnpacked = (Test-Path $rdHomeExe) -and (Test-Path $rdHomeVer) -and ((Get-Content $rdHomeVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5'); "
        "$tbRdExe = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk\\rustdesk.exe'; "
        "$tbRdVer = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\.rdesk_ver'; "
        "$hasTbCache = (Test-Path $tbRdExe) -and (( -not (Test-Path $tbRdVer) ) -or ((Get-Content $tbRdVer -Raw -ErrorAction SilentlyContinue).Trim() -eq '1.5.5')); "
        "$rdInst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
        "$rdInstSha = ''; if (Test-Path $rdInst) { try { $rdInstSha = (Get-FileHash $rdInst -Algorithm SHA256).Hash.ToLowerInvariant() } catch {} }; "
        "@{ dir = $dir; core_sha = $coreSha; has_unpacked = $hasUnpacked; has_tb_cache = $hasTbCache; rd_inst_sha = $rdInstSha } | ConvertTo-Json -Compress"
    )
    enc_p = base64.b64encode(ps_probe.encode("utf-16-le")).decode("ascii")
    _rc, out_p, err_p = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc_p, timeout=20)
    m_p = re.search(r"\{.*\}", (out_p or "").strip(), re.S)
    if not m_p:
        return {"ok": False, "error": "检查远端目录失败：%s" % ((err_p or out_p or "无响应").strip()[:160])}
    try:
        st = json.loads(m_p.group(0))
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "error": "解析远端状态失败：%s" % e}

    rem_dir = str(st.get("dir") or "").strip()
    if not rem_dir:
        return {"ok": False, "error": "无法获取远端用户目录"}
    need_core = (str(st.get("core_sha") or "").lower() != core_sha)
    has_unpacked = bool(st.get("has_unpacked"))
    has_tb_cache = bool(st.get("has_tb_cache"))
    need_rd_upload = (not has_unpacked) and (not has_tb_cache) and (not rd_sha or str(st.get("rd_inst_sha") or "").lower() != rd_sha)

    if need_rd_upload and (not rd_local or not os.path.isfile(rd_local)):
        return {"ok": False, "error": "本机未找到内置远控内核（%s）" % rdesk.RUSTDESK_BIN_NAME}

    if need_core or need_rd_upload:
        try:
            sftp = c.open_sftp()
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "无法通过 SFTP 传输远控组件：%s" % e}
        try:
            if need_core:
                # 若旧版代理正在运行，先优雅退出以免锁定 exe 文件
                ps_stop_old = (
                    "$aj = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent\\agent.json'; "
                    "if (Test-Path $aj) { try { $j = Get-Content $aj -Raw | ConvertFrom-Json; "
                    "Invoke-RestMethod -Uri ('http://127.0.0.1:' + $j.port + '/shutdown') -Method Post -Headers @{ 'X-Majing-Token' = $j.token } -TimeoutSec 2 | Out-Null } catch {} }; "
                    "Get-Process -Name 'majing_rdesk_core' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; "
                    "Start-Sleep -Milliseconds 300"
                )
                _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_stop_old.encode("utf-16-le")).decode("ascii"), timeout=10)

                p_end = 38 if need_rd_upload else 72
                emit(12, "正在部署码境轻量远控核心…")
                core_part_win = rem_dir + "\\majing_rdesk_core.exe.part"
                core_part_sftp = _win_to_sftp_path(sftp, core_part_win)

                def _cb_core(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(12 + (p_end - 12) * frac)
                    emit(pct, "正在传输码境轻量远控核心（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, core_local, core_part_sftp, on_chunk=_cb_core)
                ps_mv_core = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'majing_rdesk_core.exe.part') (Join-Path $dir 'majing_rdesk_core.exe')"
                )
                rc_mv, _, err_mv = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_core.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv != 0:
                    return {"ok": False, "error": "替换远端远控核心失败：%s" % (err_mv.strip()[:160] or rc_mv)}

            if need_rd_upload:
                emit(40, "正在推送隔离远控内核（离线可用）…")
                rd_part_win = rem_dir + "\\rustdesk-1.5.5-x86_64.exe.part"
                rd_part_sftp = _win_to_sftp_path(sftp, rd_part_win)

                def _cb_rd(sent, total):
                    frac = min(1.0, sent / max(1, total))
                    pct = int(40 + 38 * frac)
                    emit(pct, "正在推送隔离远控内核（%.1f / %.1f MB）…" % (sent / 1048576.0, total / 1048576.0))

                _sftp_put_fast(sftp, rd_local, rd_part_sftp, on_chunk=_cb_rd)
                ps_mv_rd = (
                    "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
                    "Move-Item -Force (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe.part') (Join-Path $dir 'rustdesk-1.5.5-x86_64.exe')"
                )
                rc_mv2, _, err_mv2 = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_mv_rd.encode("utf-16-le")).decode("ascii"), timeout=12)
                if rc_mv2 != 0:
                    return {"ok": False, "error": "保存远控内核失败：%s" % (err_mv2.strip()[:160] or rc_mv2)}
            elif not has_unpacked and has_tb_cache:
                emit(75, "检测到远端已有远控内核缓存，零传输直接复用…")
        finally:
            try:
                sftp.close()
            except Exception:                                # noqa: BLE001
                pass

    # 若 rd_home 尚未解压，直接本地复用缓存或自解压到隔离目录（一次完成，后续秒连）
    if not has_unpacked:
        emit(80, "正在初始化隔离远控环境…")
        ps_unpack = (
            "$ErrorActionPreference = 'Stop'; "
            "$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'; "
            "$rdHome = Join-Path $dir 'rd_home'; "
            "$rdDstDir = Join-Path $rdHome 'AppData\\Local\\rustdesk'; "
            "$rdDstExe = Join-Path $rdDstDir 'rustdesk.exe'; "
            "$marker = Join-Path $rdHome '.rdesk_ver'; "
            "$tbSrcDir = Join-Path $env:LOCALAPPDATA 'MajingToolbox\\rustdesk_home\\AppData\\Local\\rustdesk'; "
            "New-Item -ItemType Directory -Force -Path (Join-Path $rdHome 'AppData\\Roaming\\RustDesk\\config') | Out-Null; "
            "New-Item -ItemType Directory -Force -Path $rdDstDir | Out-Null; "
            "if (Test-Path (Join-Path $tbSrcDir 'rustdesk.exe')) { "
            "  Copy-Item -Path (Join-Path $tbSrcDir '*') -Destination $rdDstDir -Recurse -Force "
            "} else { "
            "  $inst = Join-Path $dir 'rustdesk-1.5.5-x86_64.exe'; "
            "  $env:USERPROFILE = $rdHome; $env:APPDATA = Join-Path $rdHome 'AppData\\Roaming'; $env:LOCALAPPDATA = Join-Path $rdHome 'AppData\\Local'; "
            "  & $inst --get-id *> $null; "
            "  if (-not (Test-Path $rdDstExe)) { Copy-Item -Force $inst $rdDstExe } "
            "} "
            "[IO.File]::WriteAllText($marker, '1.5.5', [Text.Encoding]::ASCII)"
        )
        _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_unpack.encode("utf-16-le")).decode("ascii"), timeout=50)

    # 通过一次性 InteractiveToken 计划任务 + UTF-16LE VBS 静默启动 --agent（0 黑窗闪烁、不留桌面快捷方式）
    emit(88, "正在目标桌面会话启动码境轻量远控组件…")
    ps_launch = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$dir = Join-Path $env:LOCALAPPDATA 'MajingRdeskAgent'
$exe = Join-Path $dir 'majing_rdesk_core.exe'
$vbs = Join-Path $dir 'launch_agent.vbs'
$aj  = Join-Path $dir 'agent.json'
Remove-Item $aj -Force -ErrorAction SilentlyContinue
$q = [char]34
$vbsBody = 'CreateObject(' + $q + 'WScript.Shell' + $q + ').Run ' + $q + $q + $q + $exe + $q + $q + ' --agent' + $q + ', 0, False'
[IO.File]::WriteAllText($vbs, $vbsBody, [Text.Encoding]::Unicode)
$taskName = 'MajingRdeskAgentLaunch'
$escVbs = [System.Security.SecurityElement]::Escape($vbs)
$escDir = [System.Security.SecurityElement]::Escape($dir)
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowStartOnDemand>true</AllowStartOnDemand>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>wscript.exe</Command>
      <Arguments>//B //Nologo "$escVbs"</Arguments>
      <WorkingDirectory>$escDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
$xmlFile = Join-Path $env:TEMP 'mj_agent_launch.xml'
[IO.File]::WriteAllText($xmlFile, $xml, [Text.Encoding]::Unicode)
schtasks.exe /Create /TN $taskName /XML $xmlFile /F | Out-Null
schtasks.exe /Run /TN $taskName | Out-Null
Start-Sleep -Milliseconds 400
schtasks.exe /Delete /TN $taskName /F | Out-Null
Remove-Item $xmlFile -Force -ErrorAction SilentlyContinue

$ready = $false
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 350
  if (Test-Path $aj) {
    try {
      $j = Get-Content $aj -Raw | ConvertFrom-Json
      if ($j.port -and $j.token) {
        $tc = New-Object System.Net.Sockets.TcpClient
        $ar = $tc.BeginConnect('127.0.0.1', [int]$j.port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(350, $false)) {
          $tc.EndConnect($ar); $tc.Close(); $ready = $true; break
        }
        $tc.Close()
      }
    } catch {}
  }
}
if ($ready) { Write-Output 'AGENT_OK' } else { Write-Output 'AGENT_TIMEOUT' }
"""
    rc_l, out_l, err_l = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps_launch.encode("utf-16-le")).decode("ascii"), timeout=30)
    if "AGENT_OK" not in (out_l or ""):
        return {
            "ok": False,
            "error": "组件已部署，但目标主机当前没有已登录的交互桌面会话（或启动超时），请在对方电脑登录后重试。" + ((" (%s)" % err_l.strip()[:120]) if err_l.strip() else ""),
        }
    emit(94, "码境轻量远控组件已就绪")
    _WIN_AGENT_CACHE.pop(alias, None)
    return {"ok": True}
