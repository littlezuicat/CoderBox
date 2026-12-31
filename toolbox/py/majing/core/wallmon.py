# -*- coding: utf-8 -*-
"""监控页的采样：每台主机的 CPU、内存、显卡、网速，每 3 秒一次；硬盘每分钟一次（容器要自己量目录，十分钟一次）。

每台主机只开一条通道，里面跑一段循环脚本：这边写一个回车，它报一次数。不落盘、不装东西，通道一断它读到结尾自己退出。
（每次新起一条命令的话，Windows 上光启动 PowerShell 就要一秒多，还占对方 CPU。）
节奏由界面定：开着监控页时每 3 秒要一次数；30 秒没人要（关了页面、缩到托盘）就全部收掉。
连不上的走 hostcheck 的退避，不会反复登录。"""
import base64
import logging
import re
import shlex
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from majing.core import gpumon, hostcheck, sshhosts, sshsys

log = logging.getLogger("majing.wall")

GAP = 2.4                    # 离上次报数不到这么久的不再催（刚打开时界面问得勤）
IDLE = 30                    # 这么久没人要数就收掉
DISK_GAP, DISK_GAP_BOX = 60, 600
REPLY = 25                   # 一次报数最多等多久（显卡多的机器 nvidia-smi 要几秒）
GPU_MISSES = 3               # 有显卡的机器，连着这么多次没读到才当它没有

_GPU_Q = "--query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits"

_LINUX = sshsys._CGROUP + r"""
NV=$(command -v nvidia-smi); TO=; command -v timeout >/dev/null 2>&1 && TO="timeout 15"
echo "CORES=$QCPU"
while read -r go; do
  read -r up rest < /proc/uptime
  echo "T=$up"; echo "C=$(acct)"; echo "M=$LIM $(memuse)"
  dev=; for d in /sys/class/net/*; do [ -e "$d/device" ] && dev="$dev ${d##*/}"; done
  echo "P=$dev"
  awk 'NR>2{sub(":"," "); print "N=" $1, $2, $10}' /proc/net/dev
  [ -n "$NV" ] && $TO "$NV" GPUQ </dev/null 2>/dev/null | sed 's/^/G=/'
  echo "END"
done
""".replace("GPUQ", _GPU_Q)

_WIN = r"""
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$nv=(Get-Command nvidia-smi -EA SilentlyContinue).Source
if(!$nv){$p="$env:SystemRoot\System32\nvidia-smi.exe"; if(Test-Path $p){$nv=$p}}
$o=[Console]::Out
$o.WriteLine("CORES="+[Environment]::ProcessorCount)
while($null -ne [Console]::In.ReadLine()){
 $c=Get-CimInstance Win32_PerfRawData_Counters_ProcessorInformation -Filter "Name='_Total'"
 $o.WriteLine("I=$($c.PercentProcessorTime) $($c.Timestamp_Sys100NS)")
 $m=Get-CimInstance Win32_OperatingSystem -Property TotalVisibleMemorySize,FreePhysicalMemory
 $o.WriteLine("M=$([int64]$m.TotalVisibleMemorySize*1024) $(([int64]$m.TotalVisibleMemorySize-[int64]$m.FreePhysicalMemory)*1024)")
 $o.WriteLine("T="+([Diagnostics.Stopwatch]::GetTimestamp()/[Diagnostics.Stopwatch]::Frequency).ToString([Globalization.CultureInfo]::InvariantCulture))
 foreach($n in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()){
  if("$($n.OperationalStatus)" -ne 'Up' -or "$($n.NetworkInterfaceType)" -in 'Loopback','Tunnel'){continue}
  $s=$n.GetIPStatistics()
  $k=if($n.Description -match 'virtual|vmware|vpn|\btap\b|\btun\b|wintun|wireguard|tunnel|zerotier|tailscale|clash|mihomo|loopback'){'v'}else{'p'}
  $o.WriteLine("W=$k $($n.Id) $($s.BytesReceived) $($s.BytesSent)")
 }
 if($nv){& $nv GPUQ 2>$null | ForEach-Object {$o.WriteLine("G=$_")}}
 $o.WriteLine("END"); $o.Flush()
}
""".replace("GPUQ", " ".join("'%s'" % x for x in _GPU_Q.split()))

_DARWIN = r"""
echo "CORES=$(sysctl -n hw.logicalcpu 2>/dev/null)"
TOT=$(sysctl -n hw.memsize 2>/dev/null || echo 0)
while read -r go; do
  netstat -ibn 2>/dev/null | awk '$3 ~ /^<Link/ && $1 ~ /^en/ {print "N=" $1, $(NF-4), $(NF-1)}'
  echo "M=$TOT $(vm_stat | awk '/page size of/{match($0,/[0-9]+/); ps=substr($0,RSTART,RLENGTH)} /Pages active:/{a=$3+0} /Pages wired down:/{w=$4+0} /Pages occupied by compressor:/{c=$5+0} END{printf "%.0f",(a+w+c)*ps}')"
  echo "U=$(top -l 2 -s 1 -n 0 2>/dev/null | awk '/CPU usage:/{gsub(/%/,""); v=$3+$5} END{print v}')"
  echo "END"
done
"""

_VNIC = re.compile(r"^(lo|docker|veth|br-|virbr|tun|tap|wg|ifb|dummy|sit|gre|cni|flannel|cali|kube|vxlan|bonding_masters)")


def command(kind):
    if kind == "Windows":
        return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(_WIN.encode("utf-16-le")).decode("ascii")
    return "sh -c " + shlex.quote(_DARWIN if kind == "Darwin" else _LINUX)


def _f(s, d=None):
    try:
        return float(s)
    except (TypeError, ValueError):
        return d


def parse(lines, sent):
    """一次报数 → 原始值。sent：发出请求的本机时间，对方没报自己的时钟时用它。"""
    r = {"t": sent, "nics": {}, "gpus": []}
    phys, win, gpu = None, {}, []
    for ln in lines:
        k, _, v = ln.strip().partition("=")
        p = v.split()
        if k == "T":
            r["t"] = _f(v, sent)
        elif k == "C":
            r["busy"] = _f(v)
        elif k == "U":
            r["cpu"] = _f(v)
        elif k == "I" and len(p) == 2:
            r["idle"] = (_f(p[0]), _f(p[1]))
        elif k == "M" and len(p) == 2:
            r["mem"] = [int(_f(p[1], 0)), int(_f(p[0], 0))]
        elif k == "P":
            phys = set(p)
        elif k == "N" and len(p) == 3:
            r["nics"][p[0]] = (_f(p[1], 0), _f(p[2], 0))
        elif k == "W" and len(p) == 4:
            win.setdefault(p[0], {})[p[1]] = (_f(p[2], 0), _f(p[3], 0))
        elif k == "G":
            gpu.append(v)
    if win:
        r["nics"] = win.get("p") or win.get("v") or {}
    elif phys and phys & set(r["nics"]):                      # 只算真网卡：网桥、虚拟网卡、绑定口的流量都从它们走，加进来就重复了
        r["nics"] = {k: v for k, v in r["nics"].items() if k in phys}
    else:                                                     # 容器里看不到真网卡
        r["nics"] = {k: v for k, v in r["nics"].items() if not _VNIC.match(k)}
    r["gpus"] = gpumon._parse_gpus("\n".join(gpu))
    return r


def rates(a, b, cores):
    """两次原始值 → (CPU 百分比, [下行, 上行] 字节每秒)。算不出来的是 None。"""
    cpu, dt = b.get("cpu"), b["t"] - a["t"]
    if b.get("idle") and a.get("idle") and None not in b["idle"] + a["idle"] and b["idle"][1] > a["idle"][1]:
        cpu = 100 * (1 - (b["idle"][0] - a["idle"][0]) / (b["idle"][1] - a["idle"][1]))
    elif b.get("busy") is not None and a.get("busy") is not None and cores and dt > 0:
        cpu = (b["busy"] - a["busy"]) / 1e9 / dt / cores * 100
    net = None
    if dt > 0:
        net = [0, 0]
        for k, v in b["nics"].items():
            was = a["nics"].get(k)
            if was:                                           # 新插上的网卡下一次才算；计数清零了（网卡重置）按 0
                net = [net[i] + max(0, v[i] - was[i]) for i in (0, 1)]
        net = [int(x / dt) for x in net]
    return None if cpu is None else round(max(0, min(100, cpu)), 1), net


class _Host:
    """一台主机一个线程：等人要数 → 报一次 → 接着等。"""

    def __init__(self, wall, alias):
        self.wall, self.alias = wall, alias
        self.ask = threading.Event()
        self.ch = self.c = self.prev = None
        self.buf, self.cores, self.kind = b"", None, ""
        self.fails, self.next, self.miss, self.at = 0, 0, 0, 0
        self.disk_next, self.disk_busy, self.disks = 0, False, []
        threading.Thread(target=self._run, name="wall-" + alias, daemon=True).start()

    def _run(self):
        try:
            while self.ask.wait(IDLE) and self.wall.alive(self):
                self.ask.clear()
                self.at = time.monotonic()
                if time.time() < self.next:
                    continue
                try:
                    self._once()
                    self.fails = 0
                except Exception as e:                       # noqa: BLE001
                    self._down(e)
        finally:
            self._close()
            self.wall.gone(self)

    def _down(self, e):
        self._close()
        if isinstance(e, TimeoutError):                      # 连接看着还在，对方却没声音：下次换一条新的
            sshhosts.drop_exec(self.alias, soft=True)
        self.fails += 1
        # 第一次断多半是对方重启了 SSH 或换了网，马上再试；还不行就慢慢来
        self.next = time.time() + (0 if self.fails == 1 else min(300, 10 * 2 ** min(self.fails, 5)))
        if self.fails == 1 and self.wall.state(self.alias) == "ok":
            log.info("监控 %s 断了，重连：%s", self.alias, e)
            self.ask.set()
            return
        self.wall.put(self.alias, {"state": "error", "error": sshhosts.err_text(e, "连不上")}, who=self)

    def _close(self):
        ch, self.ch, self.c, self.prev, self.buf = self.ch, None, None, None, b""
        if ch is not None:
            try:
                ch.close()
            except Exception:                                # noqa: BLE001
                pass

    def _open(self):
        r = hostcheck.check(self.alias, True)                # 有现成的连接就在上面问一声；没有的按检测的节奏来，还在退避的不去碰
        if not r.get("ok"):
            raise ConnectionError(r.get("error") or "连不上")
        self.c = sshhosts.exec_client(self.alias)
        self.kind = sshhosts.detect_os(self.c)
        if self.kind.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            self.kind = "Windows"
        self._start()

    def _start(self):
        self.buf = b""
        self.ch = self.c.get_transport().open_session(timeout=15)
        self.ch.exec_command(sshhosts._win_cmd(self.c, command(self.kind)))

    def _read(self):
        """发一次请求，读到 END 为止。"""
        sent = time.monotonic()
        self.ch.sendall(b"\n")
        lines, end = [], sent + REPLY
        while True:
            while b"\n" in self.buf:
                ln, self.buf = self.buf.split(b"\n", 1)
                ln = ln.decode("utf-8", "replace").strip()
                if ln == "END":
                    return parse(lines, sent)
                if ln.startswith("CORES="):
                    self.cores = _f(ln[6:]) or None
                else:
                    lines.append(ln)
            left = end - time.monotonic()
            if left <= 0 or len(self.buf) > 200_000:
                raise TimeoutError("没有回应")
            self.ch.settimeout(left)
            try:
                b = self.ch.recv(65536)
            except socket.timeout:
                raise TimeoutError("没有回应") from None
            if not b:
                raise EOFError("连接断开")
            self.buf += b

    def _once(self):
        if self.ch is None:
            self._open()
            try:
                self.prev = self._read()
            except EOFError:                                 # 有的 Windows 登录进去 PATH 残缺，找不到 powershell：_run 会认出来并记在连接上，补好再起一次
                if self.kind != "Windows" or getattr(self.c, "tb_bad_path", False) is True:
                    raise
                sshhosts._run(self.c, "powershell -NoProfile -Command exit", 20)
                self._start()
                self.prev = self._read()
            self._disk()
            time.sleep(1)                                    # 网速和 CPU 要两次相减，头一回隔一秒就给
        a, b = self.prev, self._read()
        self.prev = b
        cpu, net = rates(a, b, self.cores)
        old = self.wall.samples.get(self.alias) or {}
        if b["gpus"]:
            self.miss = 0
        elif old.get("gpus") and self.miss < GPU_MISSES - 1:
            self.miss += 1
            b["gpus"] = old["gpus"]
        self.wall.put(self.alias, {"state": "ok", "cpu": cpu, "net": net, "cores": round(self.cores or 0, 1), "mem": b.get("mem"), "gpus": b["gpus"], "disks": self.disks}, who=self)
        self._disk()

    def _disk(self):
        if self.disk_busy or time.time() < self.disk_next:
            return
        self.disk_busy = True

        def run():
            gap = DISK_GAP
            try:
                r = sshhosts.sysinfo(self.alias)
                if r.get("ok"):
                    self.disks = r.get("disks") or []
                    gap = DISK_GAP_BOX if r.get("container") else DISK_GAP
            except Exception as e:                           # noqa: BLE001
                log.info("读 %s 的硬盘失败：%s", self.alias, e)
            finally:
                self.disk_next, self.disk_busy = time.time() + gap, False
        self.wall.pool.submit(run)


class Wall:
    def __init__(self):
        self.samples = {}                                    # alias -> 最近一次的结果，n 每次加一
        self.hosts = {}
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wall-disk")
        self._lock = threading.RLock()
        self._n = 0

    def tick(self, aliases):
        """要一次数，马上返回手上最新的（不等这一次）。"""
        want = [str(a) for a in aliases or []]
        with self._lock:
            for a in [a for a in self.hosts if a not in want]:
                self._drop(a)
            for a in want:
                h = self.hosts.get(a)
                if h is None:
                    h = self.hosts[a] = _Host(self, a)
                if time.monotonic() - h.at > GAP:
                    h.ask.set()
            return {a: self.samples[a] for a in want if a in self.samples}

    def stop(self):
        with self._lock:
            for a in list(self.hosts):
                self._drop(a)

    def forget(self, alias):
        """主机配置改了或删了：清掉旧通道和退避状态，下次 tick 马上用新配置重连。"""
        with self._lock:
            if alias in self.hosts:
                self._drop(alias)
            else:
                self.samples.pop(alias, None)

    def _drop(self, alias):
        h = self.hosts.pop(alias)
        self.samples.pop(alias, None)
        h.ask.set()                                          # 叫醒它，发现自己不在名单里就退出

    def alive(self, h):
        return self.hosts.get(h.alias) is h

    def gone(self, h):
        with self._lock:
            if self.hosts.get(h.alias) is h:
                self._drop(h.alias)

    def state(self, alias):
        return (self.samples.get(alias) or {}).get("state")

    def put(self, alias, s, who=None):
        with self._lock:
            cur = self.hosts.get(alias)
            if cur is None or (who is not None and cur is not who):
                return
            self._n += 1
            s.update(n=self._n, t=int(time.time()))
            old = self.samples.get(alias) or {}
            if s["state"] == "error":                        # 从什么时候开始连不上的
                s["since"] = old["since"] if old.get("state") == "error" else s["t"]
            self.samples[alias] = s


wall = Wall()
