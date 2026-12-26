# -*- coding: utf-8 -*-
"""经 SSH 给对方的 Windows 电脑装好（或更新、启动）码境工具箱，好让它能被远程控制。
安装包由对方自己从官网下载，本机只负责查版本、验签名，再把核对过的大小和 SHA-256 交给对方，所以主控是 Windows、Mac、Linux 都行。"""
import base64
import logging
import time

log = logging.getLogger("majing.rdesk")

STALL = 150          # 对方这么久一个字都没回，就当断了

_WIN_SETUP_PS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.IO.Compression.FileSystem

$TargetVer = '__TARGET_VER__'
$ExeVer    = '__EXE_VER__'
$ExeUrl    = '__EXE_URL__'
$ExeSha    = '__EXE_SHA__'
$ExeSize   = [int64]__EXE_SIZE__
$PlUrl     = '__PL_URL__'
$PlSha     = '__PL_SHA__'
$PlSize    = [int64]__PL_SIZE__
$RegKey    = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ClaudeToolbox'
$exePath   = ''

# 只结束装在这个位置的工具箱，不碰别处正在跑的（便携版、源码版）
function Stop-Toolbox {
  Get-Process -Name 'ClaudeToolbox' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exePath } | Stop-Process -Force -ErrorAction SilentlyContinue
}

function Emit-Prog([int]$pct, [string]$msg) {
  [Console]::Out.WriteLine("PROG $pct $msg")
  [Console]::Out.Flush()
}

function Download-Checked([string]$url, [string]$dest, [string]$expectSha, [int64]$expectSize, [int]$pStart, [int]$pEnd, [string]$label) {
  $part = $dest + '.part'
  New-Item -ItemType Directory -Force -Path (Split-Path $dest -Parent) | Out-Null
  $req = [System.Net.HttpWebRequest]::Create($url)
  $req.UserAgent = 'MajingToolbox-RemoteSetup'
  $req.Timeout = 30000
  $req.ReadWriteTimeout = 60000
  try { $resp = $req.GetResponse() } catch { throw ('那台电脑下载不了安装包：' + $_.Exception.InnerException.Message) }
  $total = $resp.ContentLength
  if ($total -le 0) { $total = $expectSize }
  $stream = $resp.GetResponseStream()
  $fs = [System.IO.File]::Create($part)
  $sha = [System.Security.Cryptography.SHA256]::Create()
  $buf = New-Object byte[] 262144
  [int64]$got = 0
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $lastMs = -1000
  try {
    while (($n = $stream.Read($buf, 0, $buf.Length)) -gt 0) {
      $fs.Write($buf, 0, $n)
      $sha.TransformBlock($buf, 0, $n, $null, 0) | Out-Null
      $got += $n
      if ($sw.ElapsedMilliseconds - $lastMs -ge 600) {
        $lastMs = $sw.ElapsedMilliseconds
        $frac = if ($total -gt 0) { [Math]::Min(1.0, $got / [double]$total) } else { 0.0 }
        $pct = [int]($pStart + ($pEnd - $pStart) * $frac)
        $gMB = [Math]::Round($got / 1048576.0, 1)
        $tMB = [Math]::Round($total / 1048576.0, 1)
        Emit-Prog $pct ("{0} ({1:0.0} / {2:0.0} MB)" -f $label, $gMB, $tMB)
      }
    }
    $sha.TransformFinalBlock($buf, 0, 0) | Out-Null
  } finally {
    $fs.Close(); $stream.Close(); $resp.Close()
  }
  $gotSha = ([System.BitConverter]::ToString($sha.Hash) -replace '-', '').ToLowerInvariant()
  if ($expectSize -gt 0 -and $got -ne $expectSize) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw ("下载不完整 ({0}/{1} 字节)" -f $got, $expectSize)
  }
  if ($expectSha -and $gotSha -ne $expectSha.ToLowerInvariant()) {
    Remove-Item $part -Force -ErrorAction SilentlyContinue
    throw "下载文件校验失败（SHA-256 不匹配）"
  }
  Move-Item -Force $part $dest
}

# 不用 Get-FileHash：对方 SSH 默认命令行是 PowerShell 7 时，这里会继承它的模块路径，找不到这个命令
function Get-Sha([string]$p) {
  $f = [System.IO.File]::OpenRead($p)
  $h = [System.Security.Cryptography.SHA256]::Create()
  try { return ([System.BitConverter]::ToString($h.ComputeHash($f)) -replace '-', '').ToLowerInvariant() } finally { $f.Dispose(); $h.Dispose() }
}

try {
  if (-not (Get-Process -Name 'explorer' -ErrorAction SilentlyContinue)) { throw '那台电脑还没登录 Windows 桌面，登录后再试。' }
  Emit-Prog 4 '正在检查对方电脑…'
  $instDir = ''
  try {
    $k = Get-ItemProperty $RegKey -ErrorAction Stop
    if ($k.InstallLocation) { $instDir = [string]$k.InstallLocation }
  } catch {}
  if (-not $instDir) { $instDir = Join-Path $env:LOCALAPPDATA 'Programs\ClaudeToolbox' }
  $exePath = Join-Path $instDir 'ClaudeToolbox.exe'
  $installed = Test-Path $exePath
  $needExe = $true
  if ($installed -and $ExeSha) {
    $curSha = Get-Sha $exePath
    if ($curSha -eq $ExeSha.ToLowerInvariant()) { $needExe = $false }
  }

  $updDir = Join-Path $env:LOCALAPPDATA 'MajingToolbox\update'
  New-Item -ItemType Directory -Force -Path $updDir | Out-Null

  if ($needExe) {
    $lbl = if ($installed) { '正在下载新版工具箱' } else { '正在下载码境工具箱' }
    Emit-Prog 8 ($lbl + '…')
    $dlExe = Join-Path $updDir ("MajingToolbox-{0}.exe" -f $ExeVer)
    $useCache = $false
    if (Test-Path $dlExe) {
      $cSha = Get-Sha $dlExe
      if ($cSha -eq $ExeSha.ToLowerInvariant()) { $useCache = $true }
    }
    if (-not $useCache) {
      Download-Checked $ExeUrl $dlExe $ExeSha $ExeSize 10 66 $lbl
    }
    Emit-Prog 70 '正在安装…'
    Stop-Toolbox
    Start-Sleep -Milliseconds 600
    New-Item -ItemType Directory -Force -Path $instDir | Out-Null
    if (Test-Path $exePath) {
      try { Remove-Item $exePath -Force -ErrorAction Stop } catch {
        $old = $exePath + '.old'
        Remove-Item $old -Force -ErrorAction SilentlyContinue
        Move-Item -Force $exePath $old
      }
    }
    Copy-Item -Force $dlExe $exePath
    Remove-Item $dlExe -Force -ErrorAction SilentlyContinue
    $unixNow = [int64]((Get-Date).ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds
    $meta = @{ version = $TargetVer; installed_at = $unixNow; dir = $instDir; from = 'remote-setup' } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText((Join-Path $instDir 'install.json'), $meta, [Text.UTF8Encoding]::new($false))

    # 快捷方式与卸载注册表项（纯当前用户，无需管理员）
    try {
      $ws = New-Object -ComObject WScript.Shell
      $deskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) '码境工具箱.lnk'
      if (-not $installed -or -not (Test-Path $deskLnk)) {
        $s = $ws.CreateShortcut($deskLnk); $s.TargetPath = $exePath; $s.WorkingDirectory = $instDir; $s.IconLocation = "$exePath,0"; $s.Description = '码境工具箱'; $s.Save()
      }
      $smDir = Join-Path ([Environment]::GetFolderPath('Programs')) '码境工具箱'
      New-Item -ItemType Directory -Force -Path $smDir | Out-Null
      $smLnk = Join-Path $smDir '码境工具箱.lnk'
      $s2 = $ws.CreateShortcut($smLnk); $s2.TargetPath = $exePath; $s2.WorkingDirectory = $instDir; $s2.IconLocation = "$exePath,0"; $s2.Description = '码境工具箱'; $s2.Save()
    } catch {}
    try {
      New-Item -Path $RegKey -Force | Out-Null
      Set-ItemProperty -Path $RegKey -Name 'DisplayName' -Value '码境工具箱'
      Set-ItemProperty -Path $RegKey -Name 'DisplayVersion' -Value $TargetVer
      Set-ItemProperty -Path $RegKey -Name 'Publisher' -Value 'zuicat'
      Set-ItemProperty -Path $RegKey -Name 'InstallLocation' -Value $instDir
      Set-ItemProperty -Path $RegKey -Name 'DisplayIcon' -Value "$exePath,0"
      Set-ItemProperty -Path $RegKey -Name 'UninstallString' -Value "`"$exePath`" --uninstall"
      Set-ItemProperty -Path $RegKey -Name 'URLInfoAbout' -Value 'https://www.zuicat.cn/'
      Set-ItemProperty -Path $RegKey -Name 'NoModify' -Type DWord -Value 1
      Set-ItemProperty -Path $RegKey -Name 'NoRepair' -Type DWord -Value 1
      Set-ItemProperty -Path $RegKey -Name 'EstimatedSize' -Type DWord -Value ([int]($ExeSize / 1024))
    } catch {}
  } else {
    Emit-Prog 50 '已经装好，正在检查更新…'
  }

  $plStore = Join-Path $env:LOCALAPPDATA 'MajingToolbox\payload'
  $plDir = Join-Path $plStore $TargetVer
  $plOk = Join-Path $plDir '.ok'
  if ($PlUrl -and $TargetVer -ne $ExeVer -and -not (Test-Path $plOk)) {
    Emit-Prog 74 ('正在下载更新包…')
    $dlPl = Join-Path $updDir ("payload-{0}.zip" -f $TargetVer)
    Download-Checked $PlUrl $dlPl $PlSha $PlSize 75 84 '正在下载更新包'
    $plTmp = $plDir + '.tmp'
    if (Test-Path $plTmp) { Remove-Item $plTmp -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $plStore | Out-Null
    [System.IO.Compression.ZipFile]::ExtractToDirectory($dlPl, $plTmp)
    if (Test-Path $plDir) { Remove-Item $plDir -Recurse -Force }
    Move-Item -Force $plTmp $plDir
    $unixNow2 = [int64]((Get-Date).ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds
    [IO.File]::WriteAllText($plOk, $unixNow2.ToString(), [Text.Encoding]::ASCII)
    Remove-Item $dlPl -Force -ErrorAction SilentlyContinue
  }
  if (Test-Path $plDir) {
    $lch = Join-Path $plDir '.launching'
    $ver = Join-Path $plDir '.verified'
    if ((Test-Path $lch) -and -not (Test-Path $ver)) { Remove-Item $lch -Force -ErrorAction SilentlyContinue }
  }

  # 防火墙放行（和 majing\firewall.py 一样的规则）：SSH 登录的管理员本来就有权限，不用那边的人确认；不是管理员的，打开工具箱时会要求确认
  try {
    if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
      $fw = (New-Object -ComObject HNetCfg.FwPolicy2).Rules
      $fwExe = @{ $exePath = '码境工具箱'; (Join-Path $env:LOCALAPPDATA 'MajingToolbox\rustdesk_home\AppData\Local\rustdesk\rustdesk.exe') = '码境工具箱远程桌面' }
      $n = 0
      foreach ($r in @($fw | Where-Object { $_.Direction -eq 1 -and $_.ApplicationName -and $fwExe.ContainsKey($_.ApplicationName) -and ($_.Action -eq 0 -or $_.Name -eq $fwExe[$_.ApplicationName]) })) {
        $r.Name = "majing-old-$PID-$n"; $fw.Remove($r.Name); $n++
      }
      foreach ($p in $fwExe.Keys) {
        $r = New-Object -ComObject HNetCfg.FWRule
        $r.Name = $fwExe[$p]; $r.ApplicationName = $p; $r.Protocol = 256; $r.Direction = 1; $r.Action = 1; $r.Profiles = 0x7FFFFFFF; $r.Enabled = $true
        $fw.Add($r)
        if ((Split-Path $p -Leaf) -eq 'rustdesk.exe') {
          $r = New-Object -ComObject HNetCfg.FWRule
          $r.Name = '码境工具箱远程桌面 不走明文'; $r.ApplicationName = $p; $r.Protocol = 6; $r.LocalPorts = '21118'; $r.Direction = 1; $r.Action = 0; $r.Profiles = 0x7FFFFFFF; $r.Enabled = $true
          $fw.Add($r)
        }
      }
    }
  } catch {}

  # 确保重启为最新版并清理旧回环桥文件
  Stop-Toolbox
  Start-Sleep -Milliseconds 400
  $rpcFile = Join-Path $env:LOCALAPPDATA 'MajingToolbox\rdesk_local.json'
  Remove-Item $rpcFile -Force -ErrorAction SilentlyContinue

  Emit-Prog 88 '正在启动码境工具箱…'
  $taskName = 'MajingToolboxRemoteLaunch'
  $escapedExe = [System.Security.SecurityElement]::Escape($exePath)
  $escapedDir = [System.Security.SecurityElement]::Escape($instDir)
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
      <Command>$escapedExe</Command>
      <Arguments>--autostart</Arguments>
      <WorkingDirectory>$escapedDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
  $xmlFile = Join-Path $env:TEMP 'mj_remote_launch.xml'
  [IO.File]::WriteAllText($xmlFile, $xml, [Text.Encoding]::Unicode)
  schtasks.exe /Create /TN $taskName /XML $xmlFile /F | Out-Null
  schtasks.exe /Run /TN $taskName | Out-Null
  Start-Sleep -Milliseconds 600
  schtasks.exe /Delete /TN $taskName /F | Out-Null
  Remove-Item $xmlFile -Force -ErrorAction SilentlyContinue

  Emit-Prog 92 '正在等工具箱准备好…'
  $ready = $false
  for ($i = 0; $i -lt 180; $i++) {
    Start-Sleep -Milliseconds 500
    if ($i -ge 40 -and $i % 10 -eq 0 -and -not (Get-Process -Name 'ClaudeToolbox' -ErrorAction SilentlyContinue)) { break }      # 20 秒还没起来，就是没启动成
    if (Test-Path $rpcFile) {
      try {
        $j = Get-Content $rpcFile -Raw | ConvertFrom-Json
        if ($j.port -and $j.token) {
          $tc = New-Object System.Net.Sockets.TcpClient
          $ar = $tc.BeginConnect('127.0.0.1', [int]$j.port, $null, $null)
          if ($ar.AsyncWaitHandle.WaitOne(400, $false)) {
            $tc.EndConnect($ar); $tc.Close(); $ready = $true; break
          }
          $tc.Close()
        }
      } catch {}
    }
  }
  if ($ready) {
    [Console]::Out.WriteLine('DONE_OK')
    [Console]::Out.Flush()
  } else {
    $alive = @(Get-Process -Name 'ClaudeToolbox' -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exePath }).Count -gt 0
    if ($alive) {
      [Console]::Out.WriteLine('DONE_ERR 工具箱已经装好并启动，但还没准备好，过一会儿再点一次远控。')
    } else {
      [Console]::Out.WriteLine('DONE_ERR 工具箱已经装好，但没能在那台电脑的桌面上启动。用同一个 Windows 账户登录桌面后再试。')
    }
    [Console]::Out.Flush()
  }
} catch {
  [Console]::Out.WriteLine('DONE_ERR ' + $_.Exception.Message)
  [Console]::Out.Flush()
  exit 1
}
"""


def win_script():
    """查线上最新版并验签名，返回要在对方电脑上跑的 PowerShell 脚本。签名不对抛 updatesig.BadSignature。"""
    from majing.core import updater

    info = updater.check("0")
    info.verify("exe")
    pl = info.payload if info.payload and info.payload["runtime"] == info.runtime else None
    if pl:
        info.verify("payload")
    ver = info.version if pl else info.exe_version
    for v in (ver, info.exe_version):                        # 要拼进脚本里，只认纯数字版本号
        if not v or v.strip("0123456789."):
            raise ValueError("更新信息格式不对")
    ps = _WIN_SETUP_PS
    for k, v in (("TARGET_VER", ver), ("EXE_VER", info.exe_version), ("EXE_URL", info.url), ("EXE_SHA", info.sha256), ("EXE_SIZE", info.size),
                 ("PL_URL", pl["url"] if pl else ""), ("PL_SHA", pl["sha256"] if pl else ""), ("PL_SIZE", pl["size"] if pl else 0)):
        ps = ps.replace("__%s__" % k, str(v))
    return ps


def install_win(c, emit):
    """在对方的 Windows 上装好并启动工具箱。c 是连着的 SSH 客户端，emit(百分比, 文字) 报进度。"""
    from majing.core import updatesig

    emit(3, "正在查最新版本…")
    try:
        ps = win_script()
    except updatesig.BadSignature as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:                                   # noqa: BLE001
        log.warning("[rdsetup] version check failed: %r", e)
        return {"ok": False, "error": "没查到最新版本，请检查这台电脑的网络。"}
    # 脚本比 cmd 的命令行上限长，中文也过不了 GBK：命令行里只放一小段引导，脚本本身从标准输入送过去
    boot = ("$b = [Console]::In.ReadToEnd().Trim(); $f = Join-Path $env:TEMP ('mj_setup_' + $PID + '.ps1'); "
            "[IO.File]::WriteAllBytes($f, [Convert]::FromBase64String($b)); try { & $f } finally { Remove-Item $f -Force -ErrorAction SilentlyContinue }")
    chan = None
    done, err, buf, errs, last = False, "", b"", b"", time.monotonic()
    try:
        chan = c.get_transport().open_session(timeout=20)
        chan.settimeout(30)
        chan.exec_command("powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + base64.b64encode(boot.encode("utf-16-le")).decode("ascii"))
        chan.sendall(base64.b64encode(ps.encode("utf-8-sig")) + b"\n")
        chan.shutdown_write()
        while True:
            busy = False
            while chan.recv_ready():
                part = chan.recv(4096)
                if not part:
                    break
                busy, buf = True, buf + part
            while chan.recv_stderr_ready():
                part = chan.recv_stderr(4096)
                if not part:
                    break
                busy, errs = True, (errs + part)[-4000:]
            ended = not busy and (chan.exit_status_ready() or chan.closed)
            lines = buf.split(b"\n")
            buf = b"" if ended else lines.pop()
            for raw in lines:
                ln = raw.decode("utf-8", "replace").strip()
                p = ln.split(" ", 2)
                if p[0] == "PROG" and len(p) == 3 and p[1].isdigit():
                    emit(int(p[1]), p[2])
                elif ln == "DONE_OK":
                    done = True
                elif ln.startswith("DONE_ERR "):
                    err = ln[9:].strip()
            if ended:
                break
            if busy:
                last = time.monotonic()
            elif time.monotonic() - last > STALL:
                return {"ok": False, "error": "那台电脑很久没有回应，安装没有完成。"}
            else:
                time.sleep(0.08)
    except Exception as e:                                   # noqa: BLE001
        log.warning("[rdsetup] remote install broke: %r", e)
        return {"ok": False, "error": "安装中途断开了：%s" % (e or type(e).__name__)}
    finally:
        if chan is not None:
            chan.close()
    if done:
        return {"ok": True}
    log.warning("[rdsetup] remote install failed: %s | %s", err, errs.decode("utf-8", "replace")[-600:])
    return {"ok": False, "error": err or "安装没有完成。"}
