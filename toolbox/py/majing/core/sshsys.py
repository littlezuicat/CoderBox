# -*- coding: utf-8 -*-
"""系统信息：CPU / 内存 / 硬盘 / 容器额度。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import json
import os
import re
import shlex
import sys
from majing.core.sshconn import _run, detect_os
from majing.core.sshpool import drop_exec, err_text, exec_client


# 核数、CPU 用时（acct，纳秒）、内存上限和用量（memuse）：在容器里按 cgroup 给的额度算。监控页（wallmon.py）也用这一段
_CGROUP = r"""# ---- 容器的额度：cgroup 的 CPU 配额、内存上限（cgroup v2 或 v1）；没设上限就是整机
if [ -r /sys/fs/cgroup/cpu.max ]; then
  V2=1; read q p < /sys/fs/cgroup/cpu.max
  MEMMAX=/sys/fs/cgroup/memory.max; MEMUSE=/sys/fs/cgroup/memory.current; MEMSTAT=/sys/fs/cgroup/memory.stat; INACT=inactive_file
else
  V2=0; q=$(cat /sys/fs/cgroup/cpu/cpu.cfs_quota_us 2>/dev/null); p=$(cat /sys/fs/cgroup/cpu/cpu.cfs_period_us 2>/dev/null)
  ACCT=/sys/fs/cgroup/cpuacct/cpuacct.usage; [ -r "$ACCT" ] || ACCT=/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage
  MEMMAX=/sys/fs/cgroup/memory/memory.limit_in_bytes; MEMUSE=/sys/fs/cgroup/memory/memory.usage_in_bytes; MEMSTAT=/sys/fs/cgroup/memory/memory.stat; INACT=total_inactive_file
fi
acct() { if [ "$V2" = 1 ]; then awk '/^usage_usec/{print $2*1000}' /sys/fs/cgroup/cpu.stat; elif [ -r "$ACCT" ]; then cat "$ACCT"; else awk -v hz="$(getconf CLK_TCK 2>/dev/null || echo 100)" '/^cpu /{printf "%.0f", ($2+$3+$4+$7+$8+$9)*1e9/hz}' /proc/stat; fi; }   # 物理机用 cgroup v2 时根目录没有这些文件，改看整机的 /proc
NCPU=$(nproc 2>/dev/null)
if [ -n "$q" ] && [ "$q" != max ] && [ "$q" -gt 0 ] 2>/dev/null; then QCPU=$(awk -v q="$q" -v p="$p" 'BEGIN{printf "%.2f", q/p}'); else QCPU=$NCPU; fi
TOT=$(awk '/^MemTotal:/{print $2*1024}' /proc/meminfo)
LIM=$(cat $MEMMAX 2>/dev/null)
case "$LIM" in ''|max|*[!0-9]*) LIM=$TOT;; esac
[ "$LIM" -gt "$TOT" ] 2>/dev/null && LIM=$TOT
memuse() { USE=$(cat $MEMUSE 2>/dev/null); [ -n "$USE" ] || USE=$(awk '/^MemTotal:/{t=$2} /^MemAvailable:/{a=$2} END{printf "%.0f", (t-a)*1024}' /proc/meminfo); INA=$(awk -v k=$INACT '$1==k{print $2}' $MEMSTAT 2>/dev/null); awk -v u="${USE:-0}" -v i="${INA:-0}" 'BEGIN{x=u-i; if(x<0)x=0; printf "%.0f", x}'; }
"""
_SYS_LINUX = r"""
. /etc/os-release 2>/dev/null
echo "NAME=${PRETTY_NAME:-$(uname -s)}"
echo "ARCH=$(uname -m)"
echo "CPU=$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//')"
""" + _CGROUP + r"""echo "CORES=$(awk -v c="$QCPU" 'BEGIN{printf "%d", c+0.5}')"
a1=$(acct); t1=$(date +%s%N); sleep 0.5; a2=$(acct); t2=$(date +%s%N)
echo "CPUUSE=$(awk -v a="$a1" -v b="$a2" -v t1="$t1" -v t2="$t2" -v c="$QCPU" 'BEGIN{d=t2-t1; if(d>0 && c>0){v=(b-a)/d/c*100; if(v<0)v=0; if(v>100)v=100; printf "%.1f", v}}')"
echo "MEM=$LIM $(memuse)"
CONT=0; { [ "$(stat -f -c %T / 2>/dev/null)" = overlayfs ] || [ -e /.dockerenv ] || [ -e /run/.containerenv ]; } && CONT=1
echo "CONT=$CONT"
# 只有容器才要自己量根目录用了多少（df 报的是宿主机整块盘）；真机直接用 df，遍历整个根目录要二十多秒
[ "$CONT" = 1 ] && echo "DU=$(timeout 25 du -sxB1 --exclude=/proc --exclude=/sys --exclude=/dev / 2>/dev/null | tail -1 | awk '{print $1}')"
echo "GPUS=$(nvidia-smi -L 2>/dev/null | grep -c '^GPU')"
echo "RO=$(awk '$4 ~ /^ro(,|$)/ {print $2}' /proc/mounts 2>/dev/null | paste -sd, -)"
echo "VOLS=$(df -PB1 -T 2>/dev/null | awk 'NR>1 && $2 ~ /^(ext[234]|xfs|btrfs|zfs|ceph|nfs|nfs4|cifs|smbfs|fuse)/ && $7 !~ /^\/(etc|usr|proc|sys|dev|run|boot|snap)(\/|$)/ {print $1, $7, $3, $4, $2}' | while read src mnt tot used typ; do printf '%s|%s|%s|%s|%s;' "$mnt" "$tot" "$used" "$typ" "$src"; done)"
DESK=0
if [ -S /tmp/.X11-unix/X0 ] || [ -S /tmp/.X11-unix/X1 ] || ls /run/user/*/wayland-* >/dev/null 2>&1 || pgrep -x 'Xorg|Xwayland|gnome-shell|plasmashell|xfce4-session|cinnamon|mate-session|lxqt-session|lxsession|sway|hyprland|gdm3|gdm|sddm|lightdm' >/dev/null 2>&1; then DESK=1; fi
echo "DESK=$DESK"
"""
_SYS_WIN = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
function Load { Get-CimInstance Win32_PerfRawData_Counters_ProcessorInformation -Filter "Name='_Total'" }
$a = Load; $sw = [Diagnostics.Stopwatch]::StartNew()
$o = Get-CimInstance Win32_OperatingSystem
$c = @(Get-CimInstance Win32_Processor -Property Name, NumberOfLogicalProcessors)
$d = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'"
$n = "$($c[0].Name)".Trim(); if ($c.Count -gt 1) { $n += " x $($c.Count)" }
$left = 500 - $sw.ElapsedMilliseconds; if ($left -gt 0) { Start-Sleep -Milliseconds $left }
$b = Load; $use = 0; $dt = $b.Timestamp_Sys100NS - $a.Timestamp_Sys100NS
if ($dt -gt 0) { $use = [int][Math]::Max(0, [Math]::Min(100, 100 * (1 - ($b.PercentProcessorTime - $a.PercentProcessorTime) / $dt))) }
[pscustomobject]@{ os = $o.Caption; cpu = $n; cores = ($c | Measure-Object NumberOfLogicalProcessors -Sum).Sum; cpuUse = $use;
  memTotal = [int64]$o.TotalVisibleMemorySize * 1024; memFree = [int64]$o.FreePhysicalMemory * 1024;
  diskTotal = [int64]$d.Size; diskFree = [int64]$d.FreeSpace;
  sysDrive = $env:SystemDrive;
  drives = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object { [pscustomobject]@{ id = $_.DeviceID; size = [int64]$_.Size; free = [int64]$_.FreeSpace } }) } | ConvertTo-Json -Compress -Depth 4
"""
_SYS_DARWIN = r"""
echo "NAME=macOS $(sw_vers -productVersion 2>/dev/null)"
echo "ARCH=$(uname -m)"
echo "CPU=$(sysctl -n machdep.cpu.brand_string 2>/dev/null || echo Apple Silicon)"
echo "CORES=$(sysctl -n hw.logicalcpu 2>/dev/null || echo 0)"
echo "CPUUSE=$(top -l 1 -n 0 2>/dev/null | awk '/CPU usage:/ {gsub(/%/,""); printf "%.1f", $3+$5}')"
TOT=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
USED=$(vm_stat 2>/dev/null | awk '
  /page size of/ { match($0, /[0-9]+/); ps = substr($0, RSTART, RLENGTH) }
  /Pages active:/ { gsub(/\./,"",$3); a=$3 }
  /Pages wired down:/ { gsub(/\./,"",$4); w=$4 }
  /Pages occupied by compressor:/ { gsub(/\./,"",$5); c=$5 }
  END { if(!ps) ps=16384; printf "%.0f", (a+w+c)*ps }')
echo "MEM=${TOT:-0} ${USED:-0}"
echo "VOLS=$(df -kP / 2>/dev/null | awk 'NR==2 {u=$2-$4; if(u<0) u=$3; printf "/|%.0f|%.0f|apfs|%s;", $2*1024, u*1024, $1}')"
"""


def _num_or(s, default=0):
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return default


CONTAINER_DISK_BYTES = 200 * 1024 ** 3      # 容器没有显卡时的实例盘规格
CONTAINER_GPU_DISK_BYTES = 100 * 1024 ** 3  # 容器每张显卡配的实例盘（读不到真实额度时按这个算）


def _fnum(s, default=0.0):
    try:
        return round(float(s), 1)
    except (TypeError, ValueError):
        return default


_OS_SH = "sh -c " + shlex.quote('. /etc/os-release 2>/dev/null; echo "N=$NAME"; echo "V=$VERSION_ID"; echo "M=$(sw_vers -productVersion 2>/dev/null)"')
_OS_WIN = r'C:\Windows\System32\reg.exe query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion"'      # 写全路径：有的机器 SSH 进去 PATH 是空的


def os_brief(c):
    """操作系统的简短名字：{"family": "linux/windows/macos", "name": "Ubuntu 22.04"}。只跑一条命令；认不出返回 None。"""
    kind = detect_os(c)
    if kind == "Windows" or kind.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
        out = _run(c, _OS_WIN, 10)[1]
        product = re.search(r"ProductName\s+REG_SZ\s+(.+)", out)
        build = re.search(r"CurrentBuildNumber\s+REG_SZ\s+(\d+)", out)
        if not build:
            return None
        server = re.search(r"Server \d{4}(?: R2)?", product.group(1)) if product else None
        # Windows 11 的 ProductName 里写的还是 Windows 10，要看内部版本号
        name = "Windows " + (server.group(0) if server else "11" if int(build.group(1)) >= 22000 else "10")
        return {"family": "windows", "name": name}
    out = _run(c, _OS_SH, 10)[1]
    kv = dict(ln.strip().split("=", 1) for ln in out.splitlines() if "=" in ln)
    if kind == "Darwin":
        return {"family": "macos", "name": ("macOS " + kv.get("M", "")).strip()}
    if "N" not in kv:
        return None
    base = re.sub(r"\s+(GNU/)?Linux$", "", kv["N"]).strip() or "Linux"
    return {"family": "linux", "name": (base + " " + kv.get("V", "")).strip()}


def sysinfo(alias):
    """主机的系统信息：系统名、CPU 型号/核数/占用、内存和系统盘的总量/已用、硬盘型号。Linux/macOS 用 shell，Windows 用 PowerShell。"""
    try:
        c = exec_client(alias)
        os_name = detect_os(c)
        if os_name == "Windows":
            import base64
            enc = base64.b64encode(_SYS_WIN.encode("utf-16-le")).decode()
            code, out, err = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, 25)
            import json
            j = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
            if not j:
                return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
            mt, mf = int(j.get("memTotal") or 0), int(j.get("memFree") or 0)
            dt, df_ = int(j.get("diskTotal") or 0), int(j.get("diskFree") or 0)
            sysd = (j.get("sysDrive") or "C:").upper()
            drives = j.get("drives") or []
            if isinstance(drives, dict):
                drives = [drives]
            disks = [{"kind": "system" if str(d.get("id", "")).upper() == sysd else "mount", "mount": d.get("id", ""), "total": int(d.get("size") or 0),
                      "used": max(0, int(d.get("size") or 0) - int(d.get("free") or 0))} for d in drives if int(d.get("size") or 0) > 0]
            if not disks:
                disks = [{"kind": "system", "mount": sysd, "total": dt, "used": max(0, dt - df_)}]
            disks.sort(key=lambda x: (x["kind"] != "system", x["mount"]))
            return {"ok": True, "family": "windows", "name": j.get("os") or "Windows", "container": False, "gpus": 0, "hasDesktop": True,
                    "cpu": {"model": j.get("cpu") or "", "cores": int(j.get("cores") or 0), "usage": int(j.get("cpuUse") or 0)},
                    "mem": {"total": mt, "used": max(0, mt - mf)},
                    "disks": disks}
        if os_name == "Darwin":
            code, out, err = _run(c, "sh -c " + shlex.quote(_SYS_DARWIN), 20)
            kv = {}
            for ln in out.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    kv[k.strip()] = v.strip()
            if not kv:
                return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
            mem_t, mem_u = (kv.get("MEM") or "0 0").split()[:2] if kv.get("MEM") else ("0", "0")
            disks = []
            for item in (kv.get("VOLS") or "").split(";"):
                p = item.split("|")
                if len(p) >= 3 and p[0] and _num_or(p[1]) > 0:
                    tot, used = _num_or(p[1]), _num_or(p[2])
                    disks.append({"kind": "system" if p[0] == "/" else "mount", "mount": p[0], "total": tot, "used": min(used, tot)})
            return {"ok": True, "family": "macos", "name": kv.get("NAME") or "macOS", "arch": kv.get("ARCH", ""), "container": False, "gpus": 0, "hasDesktop": True,
                    "cpu": {"model": kv.get("CPU", ""), "cores": _num_or(kv.get("CORES")), "usage": _fnum(kv.get("CPUUSE"))},
                    "mem": {"total": _num_or(mem_t), "used": min(_num_or(mem_u), _num_or(mem_t))},
                    "disks": disks, "cloudPath": ""}
        code, out, err = _run(c, "sh -c " + shlex.quote(_SYS_LINUX), 25)
        kv = {}
        for ln in out.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                kv[k.strip()] = v.strip()
        if not kv:
            return {"ok": False, "error": (err or "没读到系统信息").strip()[:200]}
        mem_t, mem_u = (kv.get("MEM") or "0 0").split()[:2] if kv.get("MEM") else ("0", "0")
        in_container = kv.get("CONT") == "1"
        gpus = _num_or(kv.get("GPUS"))
        ro = set(filter(None, (kv.get("RO") or "").split(",")))
        disks, seen = [], set()
        for item in (kv.get("VOLS") or "").split(";"):
            p = item.split("|")
            if len(p) < 5 or not p[0] or p[0] in ro:                # 只读的（比如 /public 公共盘）不算
                continue
            mnt, tot, used, typ, src = p[0], _num_or(p[1]), _num_or(p[2]), p[3], p[4]
            if tot <= 0 or (src, tot) in seen:                      # 同一个设备被挂了多次（bind mount）只算一次
                continue
            seen.add((src, tot))
            if typ.startswith("ceph") or mnt.rstrip("/") == "/cloud":
                kind = "cloud"
            elif mnt == "/":
                kind = "system"
            else:
                kind = "mount"
            disks.append({"kind": kind, "mount": mnt, "total": tot, "used": min(used, tot)})
        if in_container:
            # 容器的系统盘：平台给的额度在容器里读不到（df 报的是宿主机整块盘），按每张显卡 100 GB 算，没有显卡就按 200 GB
            nominal = CONTAINER_GPU_DISK_BYTES * gpus if gpus > 0 else CONTAINER_DISK_BYTES
            disks = [d for d in disks if d["kind"] != "system"]
            disks.insert(0, {"kind": "system", "mount": "/", "total": nominal, "used": min(_num_or(kv.get("DU")), nominal), "nominal": True})
        elif not any(d["kind"] == "system" for d in disks):
            r = _num_or(kv.get("DU"))
            disks.insert(0, {"kind": "system", "mount": "/", "total": max(r, 0), "used": max(r, 0)})
        order = {"system": 0, "mount": 1, "cloud": 2}
        disks.sort(key=lambda d: (order[d["kind"]], d["mount"]))
        cloud = next((d["mount"] for d in disks if d["kind"] == "cloud"), "")
        return {"ok": True, "family": "linux", "name": kv.get("NAME") or "Linux", "arch": kv.get("ARCH", ""), "container": in_container, "gpus": gpus, "hasDesktop": kv.get("DESK") == "1",
                "cpu": {"model": kv.get("CPU", ""), "cores": _num_or(kv.get("CORES")), "usage": _fnum(kv.get("CPUUSE"))},
                "mem": {"total": _num_or(mem_t), "used": _num_or(mem_u)},
                "disks": disks, "cloudPath": cloud}
    except Exception as e:                                # noqa: BLE001
        drop_exec(alias, soft=True)
        return {"ok": False, "error": err_text(e, "没读到系统信息")}
