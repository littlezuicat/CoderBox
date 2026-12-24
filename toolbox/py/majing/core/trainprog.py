# -*- coding: utf-8 -*-
"""纯本地零模型的多源训练进度提取器（无需安装 W&B，供 gpumon 实时悬浮卡片使用）。

数据源优先级（由上层 gpumon 协调）：
  1. W&B 本地二进制文件（由 wandbprogress 优先读取；若该卡已有 W&B 进度则本模块不覆盖）
  2. 工具箱内置终端环形缓冲（0 SSH 开销）
  3. 远端终端本身捕获：tmux capture-pane / screen hardcopy（当进程 fd/1 指向 tmux/screen PTY）
  4. 进程 stdout/stderr 重定向日志文件 + pipe:[inode] → tee 输出文件反查
  5. 目录日志扫盘 + 主流框架自动元文件（trainer_state.json / hparams.yaml / args.yaml / .hydra/config.yaml）
  6. 进程环境变量（EPOCHS / MAX_EPOCHS / TOTAL_STEPS 等）
  7. 最后兜底：仅当前面所有来源都缺少总 epoch / 总 iter 时，首次静态读取入口训练脚本（.py）提取默认总数并缓存
  8. 极端无日志兜底：从本次启动后新保存的编号 checkpoint 文件名（如 *_s200.pt、epoch_15.pth）估算进度
支持 Linux 与 Windows NVIDIA 主机（全部严格只读，绝不修改目标主机任何文件）。"""
import base64
from collections import deque
import json
import logging
import os
import re
import shlex
import time

from majing.core import logprog

log = logging.getLogger("majing.trainprog")

_SKIP_WIN_CMD = re.compile(
    r"ipykernel|jupyter|spyder|code-server|vscode|pylance|pyright|streamlit|gradio|tensorboard|"
    r"multiprocessing[.-](?:spawn|fork)|background_service|serve\.py|clash|sync\.py|http\.server|\bpip\b|wandb-service|_inductor[\\/.]compile_worker",
    re.I,
)
_TRAIN_HINT = re.compile(
    r"(?<![a-z0-9])(?:train(?:ing)?|finetun(?:e|ing)|dehaze|pretrain|torchrun|deepspeed|accelerate|"
    r"(?:max|total|num)[_-]?(?:epochs?|steps?|iters?)|--epochs?\b)(?![a-z0-9])",
    re.I,
)
_DIR_ARGS = re.compile(
    r"--?(?:save[_-]?dir|log[_-]?dir|logdir|output[_-]?dir|outdir|out[_-]?dir|exp[_-]?dir|"
    r"work[_-]?dir|result[_-]?dir|results[_-]?dir|ckpt[_-]?dir|checkpoints?[_-]?dir|"
    r"model[_-]?dir|save[_-]?path|log[_-]?path|exp[_-]?path|save[_-]?folder|run[_-]?dir)[=\s]+(?:'([^']+)'|\"([^\"]+)\"|(\S+))",
    re.I,
)
_CFG_ARGS = re.compile(
    r"(?:(?:^|\s)-(?:opt|c)|--?(?:config|cfg|cfg[_-]?file|yaml|opt|option|conf|config[_-]?file))"
    r"[=\s]+(?:'([^']+\.(?:ya?ml|json|py|cfg|toml))'|\"([^\"]+\.(?:ya?ml|json|py|cfg|toml))\"|(\S+\.(?:ya?ml|json|py|cfg|toml)))",
    re.I,
)
_LOG_FILE_ARGS = re.compile(
    r"--?(?:log[_-]?txt|log[_-]?file|log[_-]?path|train[_-]?log|out[_-]?log|logfile)"
    r"[=\s]+(?:'([^']+\.(?:log|txt|out))'|\"([^\"]+\.(?:log|txt|out))\"|(\S+\.(?:log|txt|out)))",
    re.I,
)
_ENV_TOTAL_RE = re.compile(
    r"^(?:EPOCHS?|NUM_EPOCHS?|MAX_EPOCHS?|TOTAL_EPOCHS?|TRAIN_EPOCHS?|N_EPOCHS?|"
    r"TOTAL_STEPS?|MAX_STEPS?|NUM_STEPS?|TOTAL_ITERS?|MAX_ITERS?|NUM_ITERS?)=\d+$",
    re.I,
)


def _abs_posix(p, cwd):
    p = (p or "").strip("'\"")
    if not p or p.startswith("-") or p.startswith("~"):
        return ""
    if not p.startswith("/"):
        p = (cwd.rstrip("/") + "/" + p) if cwd else ""
    parts = []
    for x in p.split("/"):
        if x in ("", "."):
            continue
        if x == "..":
            if parts:
                parts.pop()
            continue
        parts.append(x)
    return "/" + "/".join(parts) if parts else ""


def _script_path_posix(cmd, cwd):
    m = re.search(r"(?:^|\s)(?:'([^']+\.py)'|\"([^\"]+\.py)\"|(\S+\.py))(?:\s|$)", cmd or "")
    if not m:
        return ""
    raw = m.group(1) or m.group(2) or m.group(3) or ""
    return _abs_posix(raw, cwd)


def _extract_dirs_posix(cmd, cwd):
    out = []
    bad = re.compile(r"^/(?:|root|home/[^/]+|usr(?:/.*)?|opt|var(?:/.*)?|etc|proc|sys|dev|lib(?:64)?|bin|sbin|tmp)/?$")
    for m in _DIR_ARGS.finditer(cmd or ""):
        raw = m.group(1) or m.group(2) or m.group(3) or ""
        d = _abs_posix(raw, cwd)
        if d and not bad.match(d) and d not in out:
            out.append(d)
    if cwd and not bad.match(cwd) and cwd not in out:
        out.append(cwd)
    sp = _script_path_posix(cmd, cwd)
    if sp:
        sd = os.path.dirname(sp)
        if sd and not bad.match(sd) and sd not in out:
            out.append(sd)
    return out[:4]


def _extract_cfgs_posix(cmd, cwd):
    out = []
    for m in _CFG_ARGS.finditer(cmd or ""):
        raw = m.group(1) or m.group(2) or m.group(3) or ""
        p = _abs_posix(raw, cwd)
        if p and p not in out:
            out.append(p)
    return out[:2]


# ----------------------------------------------------------------------------------- Linux 单次批量采样脚本（严格只读）
_LINUX_COLLECT_HEADER = r"""
export LC_ALL=C
date +%s
TMUX_PANES=""
if command -v tmux >/dev/null 2>&1; then
  TMUX_PANES=$(tmux list-panes -a -F '#{pane_tty}|#{pane_id}' 2>/dev/null || true)
fi
dump_file() {
  f=$1; hb=$2; tb=$3
  [ -f "$f" ] || return
  echo "@@TP#F $f"
  echo "@@TP#S $(stat -c '%s %Y' "$f" 2>/dev/null)"
  if [ "$hb" -gt 0 ]; then
    echo '@@TP#H'
    head -c "$hb" "$f" 2>/dev/null
    echo
  fi
  echo '@@TP#T'
  tail -c "$tb" "$f" 2>/dev/null
  echo
  echo '@@TP#E'
}
dump_pipe_tee() {
  inode=$1; hb=$2; tb=$3
  [ -n "$inode" ] || return
  for pfd in /proc/[0-9]*/fd/0; do
    [ -L "$pfd" ] || continue
    tgt=$(readlink "$pfd" 2>/dev/null)
    [ "$tgt" = "$inode" ] || continue
    rpid=${pfd#/proc/}; rpid=${rpid%%/fd/*}
    for ofd in /proc/$rpid/fd/*; do
      [ -L "$ofd" ] || continue
      ot=$(readlink "$ofd" 2>/dev/null)
      case "$ot" in
        /*)
          case "$ot" in
            /dev/*|/proc/*|/sys/*|*" (deleted)") continue ;;
          esac
          [ -f "$ot" ] && dump_file "$ot" "$hb" "$tb" && return
          ;;
      esac
    done
  done
}
dump_tty_term() {
  tty=$1
  [ -n "$tty" ] || return
  if [ -n "$TMUX_PANES" ]; then
    pane=$(printf '%s\n' "$TMUX_PANES" | awk -F'|' -v t="$tty" '$1==t{print $2; exit}')
    if [ -n "$pane" ]; then
      echo "@@TP#TERM tmux:$pane"
      tmux capture-pane -p -t "$pane" -S -400 2>/dev/null
      echo
      echo '@@TP#E'
      return
    fi
  fi
}
dump_meta() {
  for d in "$@"; do
    [ -d "$d" ] || continue
    for mf in "$d/trainer_state.json" "$d/hparams.yaml" "$d/args.yaml" "$d/.hydra/config.yaml" "$d/config.yaml"; do
      if [ -f "$mf" ]; then
        echo "@@TP#C $mf"
        head -c 32000 "$mf" 2>/dev/null
        echo
        echo '@@TP#E'
      fi
    done
  done
}
dump_env() {
  p=$1
  [ -r "/proc/$p/environ" ] || return
  ev=$(tr '\0' '\n' <"/proc/$p/environ" 2>/dev/null | grep -iE '^(EPOCHS?|NUM_EPOCHS?|MAX_EPOCHS?|TOTAL_EPOCHS?|TRAIN_EPOCHS?|N_EPOCHS?|TOTAL_STEPS?|MAX_STEPS?|NUM_STEPS?|TOTAL_ITERS?|MAX_ITERS?|NUM_ITERS?)=[0-9]+$' | head -10)
  if [ -n "$ev" ]; then
    echo '@@TP#ENV'
    printf '%s\n' "$ev"
    echo '@@TP#E'
  fi
}
dump_code() {
  f=$1
  [ -f "$f" ] || return
  echo "@@TP#CODE $f"
  head -c 65536 "$f" 2>/dev/null
  echo
  echo '@@TP#E'
  bd=$(dirname "$f")
  for cf in "$bd/config.py" "$bd/options.py" "$bd/opts.py" "$bd/args.py"; do
    if [ -f "$cf" ] && [ "$cf" != "$f" ]; then
      echo "@@TP#CODE $cf"
      head -c 32768 "$cf" 2>/dev/null
      echo
      echo '@@TP#E'
    fi
  done
}
dump_ckpts() {
  for d in "$@"; do
    [ -d "$d" ] || continue
    timeout 3 find "$d" -maxdepth 2 \( -name '.*' -o -name __pycache__ -o -name datasets \) -prune -o \
      -type f \( -name '*.pt' -o -name '*.pth' -o -name '*.ckpt' -o -name '*.safetensors' \) \
      -printf '@@TP#CKPT\t%T@\t%p\n' 2>/dev/null | head -30
  done
}
disc_logs() {
  for d in "$@"; do
    [ -d "$d" ] && timeout 4 find "$d" -maxdepth 3 \( -name '.*' -o -name node_modules -o -name __pycache__ -o -name datasets -o -name site-packages \) -prune -o \
      -type f \( -name '*.log' -o -name '*.out' -o -name '*.err' -o -name '*.txt' -o -name 'nohup*' \) -mmin -240 -size +0 \
      -printf '%T@ %p\n' 2>/dev/null
  done | sort -rn | head -3 | cut -d' ' -f2-
}
"""


def _parse_linux_collect(out):
    lines = out.split("\n")
    stamp = int(lines[0].strip()) if lines and lines[0].strip().isdecimal() else int(time.time())
    res = {}
    cur = None
    mode = None
    buf = []
    fcur = None
    cfgpath = ""
    for ln in lines[1:]:
        if ln.startswith("@@TP#"):
            tag = ln[5:]
            if tag.startswith("X "):
                cur = res.setdefault(tag[2:].strip(), {"files": [], "terms": [], "cfg": "", "cfgs": {}, "env": "", "code": "", "ckpts": []})
                mode = None
                continue
            if cur is None:
                continue
            if tag.startswith("F "):
                fcur = {"path": tag[2:], "size": 0, "mtime": 0, "head": "", "tail": ""}
                cur["files"].append(fcur)
                mode = None
            elif tag.startswith("S ") and fcur is not None:
                q = tag[2:].split()
                if len(q) >= 2 and q[0].isdigit() and q[1].isdigit():
                    fcur["size"], fcur["mtime"] = int(q[0]), int(q[1])
            elif tag == "H":
                mode, buf = "H", []
            elif tag == "T":
                if mode == "H" and fcur is not None:
                    fcur["head"] = "\n".join(buf)
                mode, buf = "T", []
            elif tag.startswith("TERM "):
                mode, buf = "TERM", []
            elif tag.startswith("C "):
                mode, buf = "C", []
                cfgpath = tag[2:].strip()
            elif tag == "ENV":
                mode, buf = "ENV", []
            elif tag.startswith("CODE "):
                mode, buf = "CODE", []
            elif tag.startswith("CKPT\t"):
                parts = tag.split("\t", 2)
                if len(parts) == 3:
                    try:
                        cur["ckpts"].append((parts[2], int(float(parts[1]))))
                    except ValueError:
                        pass
            elif tag == "E":
                txt = "\n".join(buf)
                if mode == "T" and fcur is not None:
                    fcur["tail"] = txt
                elif mode == "TERM" and txt.strip():
                    cur["terms"].append(txt)
                elif mode == "C" and txt.strip():
                    cur["cfg"] += txt + "\n"
                    if cfgpath:
                        cur["cfgs"][cfgpath] = txt
                elif mode == "ENV" and txt.strip():
                    cur["env"] += txt + "\n"
                elif mode == "CODE" and txt.strip():
                    cur["code"] += txt + "\n"
                mode, buf = None, []
            continue
        if mode:
            buf.append(ln)
    return stamp, res


# ----------------------------------------------------------------------------------- Windows 只读 PowerShell 采样脚本（紧凑版，UTF-16LE base64 < 3500 字符，严防 cmd.exe 8191 字符上限）
_WIN_PROBE_PS = r"""$ErrorActionPreference='SilentlyContinue';$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;using System.Text;public class MjCwd{[StructLayout(LayoutKind.Sequential)]struct P{public IntPtr a,b,c,d,e,f;}[DllImport("ntdll.dll")]static extern int NtQueryInformationProcess(IntPtr h,int c,ref P p,int l,out int r);[DllImport("kernel32.dll")]static extern IntPtr OpenProcess(uint a,bool i,int p);[DllImport("kernel32.dll")]static extern bool ReadProcessMemory(IntPtr h,IntPtr a,byte[] b,int s,out IntPtr r);[DllImport("kernel32.dll")]static extern bool CloseHandle(IntPtr h);public static string G(int pid){var h=OpenProcess(0x410,false,pid);if(h==IntPtr.Zero)return "";try{P p=new P();int r;if(NtQueryInformationProcess(h,0,ref p,Marshal.SizeOf(p),out r)!=0||p.b==IntPtr.Zero)return "";var b=new byte[8];IntPtr rd;if(!ReadProcessMemory(h,IntPtr.Add(p.b,0x20),b,8,out rd))return "";var pp=new IntPtr(BitConverter.ToInt64(b,0));if(pp==IntPtr.Zero)return "";var u=new byte[16];if(!ReadProcessMemory(h,IntPtr.Add(pp,0x38),u,16,out rd))return "";int ln=BitConverter.ToUInt16(u,0);var bp=new IntPtr(BitConverter.ToInt64(u,8));if(ln==0||ln>2048||bp==IntPtr.Zero)return "";var s=new byte[ln];if(!ReadProcessMemory(h,bp,s,ln,out rd))return "";return Encoding.Unicode.GetString(s).TrimEnd((char)92);}finally{CloseHandle(h);}}}'
$now=[int64][DateTimeOffset]::UtcNow.ToUnixTimeSeconds();$apps=@{}
$env:Path+=";$env:SystemRoot\System32"
foreach($ln in (& nvidia-smi --query-compute-apps=pid,gpu_uuid --format=csv,noheader 2>$null)){$p=$ln-split',';if($p.Count-ge 2 -and $p[0].Trim()-match'^\d+$'){$apps[[int]$p[0].Trim()]=$p[1].Trim()}}
$procs=@();foreach($pr in (Get-CimInstance Win32_Process -Filter "Name like '%python%'")){$pid0=[int]$pr.ProcessId;$cmd=[string]$pr.CommandLine;if(-not $cmd){continue};$og=$apps.ContainsKey($pid0);$st=if($pr.CreationDate){[int64][DateTimeOffset]::new($pr.CreationDate.ToUniversalTime()).ToUnixTimeSeconds()}else{0};$cwd=if($og -or $pr.Name-ieq'python.exe'){try{[MjCwd]::G($pid0)}catch{""}}else{""};$procs+=[pscustomobject]@{pid=$pid0;uuid=$(if($og){$apps[$pid0]}else{""});on_gpu=$og;name=[string]$pr.Name;cmd=$cmd;cwd=$cwd;start=$st}}
[pscustomobject]@{now=$now;procs=$procs}|ConvertTo-Json -Compress -Depth 4"""

_WIN_READ_PS_TMPL = r"""$ErrorActionPreference='SilentlyContinue';$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8
$spec=@'
__SPEC_JSON__
'@|ConvertFrom-Json;$out=@{}
foreach($it in $spec){$st=[int64]$it.start;$logs=@();$cfg="";$code="";$ckpts=@();$seen=@{}
foreach($lp in $it.log_files){if($lp -and (Test-Path -LiteralPath $lp) -and -not $seen[$lp]){$seen[$lp]=1;$fi=Get-Item -LiteralPath $lp;if($fi -and $fi.Length-gt 0){$mt=[int64][DateTimeOffset]::new($fi.LastWriteTimeUtc).ToUnixTimeSeconds();$tl=(Get-Content -LiteralPath $lp -Tail 250)-join"`n";$hd=if($it.need_head){(Get-Content -LiteralPath $lp -TotalCount 80)-join"`n"}else{""};$logs+=[pscustomobject]@{path=$lp;mtime=$mt;head=$hd;tail=$tl}}}}
foreach($d in $it.dirs){if(-not $d -or -not (Test-Path -LiteralPath $d)){continue}
foreach($mf in 'trainer_state.json','hparams.yaml','args.yaml','config.yaml','.hydra\config.yaml'){$mp=Join-Path $d $mf;if((Test-Path -LiteralPath $mp)-and -not $seen[$mp]){$seen[$mp]=1;$t=Get-Content -LiteralPath $mp -Raw;if($t){$cfg+=$t.Substring(0,[Math]::Min($t.Length,32000))+"`n"}}}
foreach($lf in (Get-ChildItem -LiteralPath $d -Recurse -Depth 2 -File|?{$_.Extension-in'.log','.out','.txt' -and $_.Length-gt 0 -and ([int64][DateTimeOffset]::new($_.LastWriteTimeUtc).ToUnixTimeSeconds()-ge($st-30))}|sort LastWriteTimeUtc -Desc|select -First 2)){if($seen[$lf.FullName]){continue};$seen[$lf.FullName]=1;$mt=[int64][DateTimeOffset]::new($lf.LastWriteTimeUtc).ToUnixTimeSeconds();$tl=(Get-Content -LiteralPath $lf.FullName -Tail 250)-join"`n";$hd=if($it.need_head){(Get-Content -LiteralPath $lf.FullName -TotalCount 80)-join"`n"}else{""};$logs+=[pscustomobject]@{path=$lf.FullName;mtime=$mt;head=$hd;tail=$tl}}
foreach($cf in (Get-ChildItem -LiteralPath $d -Recurse -Depth 2 -File|?{$_.Extension-in'.pt','.pth','.ckpt','.safetensors' -and ([int64][DateTimeOffset]::new($_.LastWriteTimeUtc).ToUnixTimeSeconds()-ge($st-30))}|sort LastWriteTimeUtc -Desc|select -First 12)){$ckpts+=[pscustomobject]@{path=$cf.Name;mtime=[int64][DateTimeOffset]::new($cf.LastWriteTimeUtc).ToUnixTimeSeconds()}}}
foreach($cp in $it.cfgs){if($cp -and (Test-Path -LiteralPath $cp)){$t=Get-Content -LiteralPath $cp -Raw;if($t){$cfg+=$t.Substring(0,[Math]::Min($t.Length,32000))+"`n"}}}
if($it.need_code -and $it.script -and (Test-Path -LiteralPath $it.script)){$t=Get-Content -LiteralPath $it.script -Raw;if($t){$code=$t.Substring(0,[Math]::Min($t.Length,65536))}}
$out[[string]$it.key]=[pscustomobject]@{logs=$logs;cfg=$cfg;code=$code;ckpts=$ckpts}}
$out|ConvertTo-Json -Compress -Depth 6"""


def _abs_win(p, cwd):
    p = (p or "").strip("'\"").replace("/", "\\")
    if not p or p.startswith("-"):
        return ""
    if re.match(r"^[A-Za-z]:\\", p) or p.startswith("\\\\"):
        return os.path.normpath(p)
    if cwd:
        return os.path.normpath(os.path.join(cwd.replace("/", "\\"), p))
    return ""


def _win_script_path(cmd, cwd=""):
    m = re.search(r"(?:^|\s)(?:'([^']+\.py)'|\"([^\"]+\.py)\"|([A-Za-z]:\\[^\s'\"]+\.py|\S+\.py))(?:\s|$)", cmd or "")
    if not m:
        return ""
    raw = (m.group(1) or m.group(2) or m.group(3) or "").strip("'\"")
    return _abs_win(raw, cwd)


def _win_log_files(cmd, cwd=""):
    out = []
    for m in _LOG_FILE_ARGS.finditer(cmd or ""):
        raw = (m.group(1) or m.group(2) or m.group(3) or "").strip("'\"")
        p = _abs_win(raw, cwd)
        if p and p not in out:
            out.append(p)
    return out[:3]


def _win_dirs(cmd, cwd=""):
    out = []
    for m in _DIR_ARGS.finditer(cmd or ""):
        raw = (m.group(1) or m.group(2) or m.group(3) or "").strip("'\"")
        p = _abs_win(raw, cwd)
        if p and p not in out:
            out.append(p)
    if cwd:
        nc = os.path.normpath(cwd.replace("/", "\\"))
        if nc and nc not in out:
            out.append(nc)
    sp = _win_script_path(cmd, cwd)
    if sp:
        sd = os.path.dirname(sp)
        if sd and sd not in out:
            out.append(sd)
    return out[:4]


def _win_cfgs(cmd, cwd=""):
    out = []
    for m in _CFG_ARGS.finditer(cmd or ""):
        raw = (m.group(1) or m.group(2) or m.group(3) or "").strip("'\"")
        p = _abs_win(raw, cwd)
        if p and p not in out:
            out.append(p)
    return out[:2]


class Monitor:
    """按主机实例化的纯本地无-W&B 训练进度跟踪器（兼容 Linux + Windows，严格只读）。"""

    def __init__(self, alias):
        self.alias = alias
        self._cache = {}        # key -> {heads, cfg, env, code, code_fetched, meta_fetched, observed, log_path}
        self._last_t = 0.0
        self._last_res = {}     # gpu_index -> progress dict
        self.by_pid = {}        # 进程号 -> (显卡下标列表, progress dict)：同一张卡上有几个训练时逐个给

    def _estimate_observed_eta(self, ent, now, frac):
        obs = ent.setdefault("observed", deque(maxlen=600))
        if not obs or abs(obs[-1][1] - frac) > 1e-5:
            if obs and frac < obs[-1][1] - 0.05:
                obs.clear()
            obs.append((now, frac))
        if len(obs) >= 2 and 0 < frac < 1.0:
            # 取最近 15 分钟窗口内最早点，避免短抖动
            t1, f1 = obs[-1]
            t0, f0 = next(((t, f) for t, f in obs if t1 - t <= 900), obs[0])
            dt, df = t1 - t0, f1 - f0
            if dt >= 20 and df > 1e-5:
                eta = int(now + (1.0 - frac) * dt / df)
                if now <= eta < 253402300799:
                    return eta
        return None

    def _build_entry_result(self, ent, cmd, cwd, a, ckpts, started, remote_now, clock_offset, code_text, env_text, cfg_text):
        name = logprog.guess_name(cmd, cwd)
        frac = a["frac"] if a else None
        eta_ts = None
        completed = None
        if a and frac is not None:
            if ent.get("obs_run", "") != (a.get("run") or ""):          # 换到下一组了：前一组看到的速度作废
                ent["obs_run"] = a.get("run") or ""
                ent.get("observed", deque()).clear()
            if a.get("eta_s") is not None:
                eta_ts = int(remote_now + a["eta_s"] + clock_offset)
                if a.get("eta_src") == "elapsed":
                    # “启动以来的平均速度”遇到追加在旧日志后面的续训会偏得很离谱：现场看满 5 分钟后，差得多就用看到的速度
                    now = int(time.time())
                    seen = self._estimate_observed_eta(ent, now, frac)
                    obs = ent["observed"]
                    if seen and len(obs) >= 5 and obs[-1][0] - obs[0][0] >= 300 and not 0.7 < (seen - now) / max(1, eta_ts - now) < 1.4:
                        eta_ts = seen
            else:                                    # 一个进程连跑几组时 frac 是当前这组的，换组会清空重来，估的也是这组
                eta_ts = self._estimate_observed_eta(ent, int(time.time()), frac)
            completed = {"unit": a.get("kind") or "epoch", "value": a.get("label") or ""}
            return {"name": name, "fraction": frac, "eta": eta_ts, "completed": completed, "source": "log", "run": a.get("run") or "", "pending": a.get("pending") or []}

        # 极端兜底：无日志/终端进度时，用启动后新保存的编号 checkpoint 估算进度
        if ckpts:
            totals = logprog.find_totals(cmd, cfg_text, env_text)
            if code_text and ("epoch" not in totals or "iter" not in totals):
                for k, v in logprog.extract_code_totals(code_text, cmd).items():
                    totals.setdefault(k, v)
            ck = logprog.extract_ckpt_progress(
                ckpts,
                total_epoch=totals.get("epoch"),
                total_iter=totals.get("iter"),
                started=started,
                now=remote_now,
            )
            if ck:
                if ck.get("eta_s") is not None:
                    eta_ts = int(remote_now + ck["eta_s"] + clock_offset)
                else:
                    eta_ts = self._estimate_observed_eta(ent, int(time.time()), ck["frac"])
                return {
                    "name": name,
                    "fraction": ck["frac"],
                    "eta": eta_ts,
                    "completed": {"unit": ck["unit"], "value": ck["value"]},
                    "source": "ckpt",
                }
        return None

    # ---------------------------------------------------------------- Linux 补全
    def sample_linux(self, client, gpus, groups, covered_gpus, run_command, *, live=False):
        """对 Linux 上未被 W&B 覆盖的活跃训练进程提取进度，返回 {gpu_index: progress_dict}。"""
        now_m = time.monotonic()
        min_gap = 2.0 if live else 10.0
        if now_m - self._last_t < min_gap and self._last_res:
            return {idx: v for idx, v in self._last_res.items() if idx not in covered_gpus}

        from majing.core import sshhosts

        indices = {g["index"] for g in gpus}
        targets = []
        for g in groups:
            cards = (set(g.get("gpus") or ()) & indices) - covered_gpus
            if not cards:
                continue
            targets.append((g, sorted(cards)))
        if not targets:
            self._last_res = {}
            self.by_pid = {}
            self._last_t = now_m
            return {}

        # 读取工具箱内置终端最近的环形缓冲（0 SSH 开销）
        term_bufs = sshhosts.term_recent_outputs(self.alias, max_age=3600)

        # 构造单次批量 SSH 只读采集脚本
        script = [_LINUX_COLLECT_HEADER]
        key_map = {}
        live_keys = set()
        for g, cards in targets[:10]:
            key = "%d" % g["pid"]
            live_keys.add(key)
            key_map[key] = (g, cards)
            ent = self._cache.setdefault(key, {
                "heads": {}, "cfg": "", "env": "", "code": "",
                "meta_fetched": False, "code_fetched": False, "cfg_more": [], "cfg_seen": set(),
                "need_code": False, "log_path": "", "observed": deque(maxlen=600),
            })
            script.append("echo '@@TP#X %s'" % key)
            hb = 12000 if not ent["heads"] else 0
            tb = 80000
            outs = list(g.get("outs") or ())
            raw_fds = list(g.get("raw_fds") or ())
            if outs:
                for fp in outs[:2]:
                    script.append("dump_file %s %d %d" % (shlex.quote(fp), hb, tb))
            else:
                if ent.get("log_path"):
                    script.append("dump_file %s %d %d" % (shlex.quote(ent["log_path"]), hb, tb))
                # 检查是否是 pipe (| tee) 或 /dev/pts/N (tmux/screen)
                for fd in raw_fds:
                    if fd.startswith("pipe:["):
                        script.append("dump_pipe_tee %s %d %d" % (shlex.quote(fd), hb, tb))
                    elif fd.startswith("/dev/pts/"):
                        script.append("dump_tty_term %s" % shlex.quote(fd))
                dirs = _extract_dirs_posix(g["cmd"], g["cwd"])
                if dirs and not ent.get("log_path"):
                    script.append("disc_logs %s | while IFS= read -r f; do dump_file \"$f\" %d %d; done" % (
                        " ".join(shlex.quote(d) for d in dirs), 12000, 60000,
                    ))

            if not ent["meta_fetched"]:
                ent["meta_fetched"] = True
                script.append("dump_env %d" % g["pid"])
                for cp in _extract_cfgs_posix(g["cmd"], g["cwd"]):
                    script.append("if [ -f %s ]; then echo '@@TP#C '%s; head -c 32000 %s 2>/dev/null; echo; echo '@@TP#E'; fi" % (
                        shlex.quote(cp), shlex.quote(cp), shlex.quote(cp),
                    ))
                dirs = _extract_dirs_posix(g["cmd"], g["cwd"])
                if dirs:
                    script.append("dump_meta %s" % " ".join(shlex.quote(d) for d in dirs))

            # 配置里的 __include__ / _base_（RT-DETR、mmdet 把总轮数放在被引用的文件里）：上一轮读到的引用，这一轮去读
            more = list(ent.get("cfg_more") or [])[:4]
            ent["cfg_more"] = []
            for cp in more:
                script.append("if [ -f %s ]; then echo '@@TP#C '%s; head -c 32000 %s 2>/dev/null; echo; echo '@@TP#E'; fi" % (
                    shlex.quote(cp), shlex.quote(cp), shlex.quote(cp),
                ))

            # 仅当上一轮发现了当前 epoch/iter 却拿不到总数，或者彻底无日志且无 ckpt 总数时，才作为最后兜底首次读入口 .py
            if ent.get("need_code") and not ent["code_fetched"]:
                ent["code_fetched"] = True
                sp = _script_path_posix(g["cmd"], g["cwd"])
                if sp:
                    script.append("dump_code %s" % shlex.quote(sp))

            # 若没有直接日志文件，扫一下输出目录的编号 checkpoint 作最后兜底
            if not outs:
                dirs = _extract_dirs_posix(g["cmd"], g["cwd"])
                if dirs:
                    script.append("dump_ckpts %s" % " ".join(shlex.quote(d) for d in dirs))

        # 清理已退出进程的缓存
        for k in list(self._cache):
            if k not in live_keys:
                self._cache.pop(k, None)

        code, out, _ = run_command(client, "sh -c " + shlex.quote("\n".join(script)), 12)
        if code != 0 or not out:
            return {idx: v for idx, v in self._last_res.items() if idx not in covered_gpus}

        remote_now, collected = _parse_linux_collect(out)
        clock_offset = int(time.time()) - remote_now
        result = {}
        by_pid = {}
        second_pass_codes = []

        for key, (g, cards) in key_map.items():
            ent = self._cache[key]
            d = collected.get(key) or {}
            if d.get("cfg"):
                ent["cfg"] = (ent["cfg"] + "\n" + d["cfg"])[-65536:]
                from majing.core import expmon
                seen = ent.setdefault("cfg_seen", set())
                for cp, ct in (d.get("cfgs") or {}).items():
                    seen.add(cp)
                    if len(seen) < 14:
                        for x in expmon._includes(ct, cp):
                            if x not in seen and x not in ent["cfg_more"]:
                                ent["cfg_more"].append(x)
                                seen.add(x)
            if d.get("env"):
                ent["env"] = d["env"]
            if d.get("code"):
                ent["code"] = d["code"]

            candidates = []
            for f in d.get("files") or []:
                if f.get("head"):
                    ent["heads"][f["path"]] = f["head"]
                head = ent["heads"].get(f["path"], "")
                a = logprog.analyze(
                    head, f.get("tail", ""), g["cmd"], ent["cfg"],
                    now=remote_now, mtime=f.get("mtime") or None, started=g.get("start"),
                    code_text=ent["code"], env_text=ent["env"],
                )
                score = (1 if a["frac"] is not None else 0, 1 if a["label"] else 0, f.get("mtime") or 0)
                candidates.append((score, f["path"], a))

            for ttxt in d.get("terms") or []:
                a = logprog.analyze(
                    "", ttxt, g["cmd"], ent["cfg"],
                    now=remote_now, mtime=remote_now, started=g.get("start"),
                    code_text=ent["code"], env_text=ent["env"],
                )
                score = (1 if a["frac"] is not None else 0, 1 if a["label"] else 0, remote_now)
                candidates.append((score, "", a))

            # 若无文件/tmux 命中，再匹配本机内置终端的环形缓冲
            if not any(c[2]["frac"] is not None for c in candidates) and term_bufs:
                sp_base = os.path.basename(_script_path_posix(g["cmd"], g["cwd"]))
                for _tid, tts, ttxt in term_bufs:
                    if len(targets) == 1 or (sp_base and sp_base in ttxt) or (g["cwd"] and os.path.basename(g["cwd"].rstrip("/")) in ttxt):
                        a = logprog.analyze(
                            "", ttxt, g["cmd"], ent["cfg"],
                            now=remote_now, mtime=int(tts), started=g.get("start"),
                            code_text=ent["code"], env_text=ent["env"],
                        )
                        score = (1 if a["frac"] is not None else 0, 1 if a["label"] else 0, int(tts))
                        candidates.append((score, "", a))

            best_path, best_a = "", None
            if candidates:
                candidates.sort(key=lambda x: x[0], reverse=True)
                _, best_path, best_a = candidates[0]
                if best_path and (best_a["frac"] is not None or best_a["label"]):
                    ent["log_path"] = best_path

            # 首次发现有当前进度但缺总数（例如 msh2 的 main.py）：立刻标记并纳入同轮一次补读入口代码
            # 一个任务连跑几组的，也要入口代码才知道后面还有哪几组
            if (not best_a or best_a["frac"] is None or best_a.get("run")) and not ent["code_fetched"]:
                has_cur = bool(best_a and best_a.get("label")) or bool(d.get("ckpts"))
                if has_cur:
                    ent["need_code"] = True
                    sp = _script_path_posix(g["cmd"], g["cwd"])
                    if sp:
                        second_pass_codes.append((key, g, cards, sp, best_a, d))
                        continue

            item = self._build_entry_result(
                ent, g["cmd"], g["cwd"], best_a, d.get("ckpts") or [],
                g.get("start"), remote_now, clock_offset, ent["code"], ent["env"], ent["cfg"],
            )
            if item:
                item["log"] = ent.get("log_path") or best_path
                by_pid[g["pid"]] = (cards, item)
                for gpu_idx in cards:
                    old = result.get(gpu_idx)
                    if old is None or (item["fraction"] is not None and old["fraction"] is None):
                        result[gpu_idx] = item

        # 最后兜底即时补读：同一轮里把缺总数的进程入口 .py 读一次（后续永久缓存，不再重复读）
        if second_pass_codes:
            c_script = [_LINUX_COLLECT_HEADER]
            for key, _g, _cards, sp, _ba, _d in second_pass_codes:
                self._cache[key]["code_fetched"] = True
                c_script.append("echo '@@TP#X %s'" % key)
                c_script.append("dump_code %s" % shlex.quote(sp))
            rc2, out2, _ = run_command(client, "sh -c " + shlex.quote("\n".join(c_script)), 8)
            if rc2 == 0 and out2:
                _, col2 = _parse_linux_collect(out2)
                for key, g, cards, _sp, _ba, d in second_pass_codes:
                    ent = self._cache[key]
                    c_txt = (col2.get(key) or {}).get("code", "")
                    if c_txt:
                        ent["code"] = c_txt
                    best_a = None
                    for f in d.get("files") or []:
                        head = ent["heads"].get(f["path"], "")
                        a = logprog.analyze(
                            head, f.get("tail", ""), g["cmd"], ent["cfg"],
                            now=remote_now, mtime=f.get("mtime") or None, started=g.get("start"),
                            code_text=ent["code"], env_text=ent["env"],
                        )
                        if best_a is None or (a["frac"] is not None and best_a["frac"] is None):
                            best_a = a
                    if best_a is None:
                        for ttxt in d.get("terms") or []:
                            a = logprog.analyze(
                                "", ttxt, g["cmd"], ent["cfg"],
                                now=remote_now, mtime=remote_now, started=g.get("start"),
                                code_text=ent["code"], env_text=ent["env"],
                            )
                            if best_a is None or (a["frac"] is not None and best_a["frac"] is None):
                                best_a = a
                    item = self._build_entry_result(
                        ent, g["cmd"], g["cwd"], best_a, d.get("ckpts") or [],
                        g.get("start"), remote_now, clock_offset, ent["code"], ent["env"], ent["cfg"],
                    )
                    if item:
                        item["log"] = ent.get("log_path") or next((f["path"] for f in d.get("files") or []), "")
                        by_pid[g["pid"]] = (cards, item)
                        for gpu_idx in cards:
                            old = result.get(gpu_idx)
                            if old is None or (item["fraction"] is not None and old["fraction"] is None):
                                result[gpu_idx] = item

        self._last_res = result
        self.by_pid = by_pid
        self._last_t = now_m
        return result

    # ---------------------------------------------------------------- Windows GPU 主机只读采样（如 jiajun）
    def sample_windows(self, client, gpus, run_command, *, live=False):
        """严格只读地检测 Windows GPU 主机上的训练进程（日志 / 框架产物 / 入口代码兜底 / 编号 checkpoint）。"""
        now_m = time.monotonic()
        min_gap = 3.0 if live else 15.0
        if now_m - self._last_t < min_gap:
            return dict(self._last_res)

        enc1 = base64.b64encode(_WIN_PROBE_PS.encode("utf-16-le")).decode("ascii")
        code, out, _ = run_command(client, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc1, 14)
        if code != 0 or not (out or "").strip():
            self._last_t = now_m
            return dict(self._last_res)
        try:
            j = json.loads(out.strip().splitlines()[-1])
        except ValueError:
            self._last_t = now_m
            return dict(self._last_res)

        remote_now = int(j.get("now") or time.time())
        clock_offset = int(time.time()) - remote_now
        uuid2idx = {g["uuid"]: g["index"] for g in gpus}
        active_gpus = [g["index"] for g in gpus if g.get("mem_used", 0) >= 300]
        procs = j.get("procs") or []
        if isinstance(procs, dict):
            procs = [procs]

        specs = []
        proc_map = {}
        live_keys = set()
        for pr in procs:
            cmd = str(pr.get("cmd") or "").strip()
            if not cmd or _SKIP_WIN_CMD.search(cmd):
                continue
            name_low = str(pr.get("name") or "").lower()
            if name_low == "pythonw.exe" and not _TRAIN_HINT.search(cmd):
                continue
            on_gpu = bool(pr.get("on_gpu"))
            gpu_idx = uuid2idx.get(pr.get("uuid"))
            if gpu_idx is None:
                # Windows WDDM 下部分老驱动/多卡场景 nvidia-smi compute-apps 偶尔漏报，单活跃卡且命令明确为训练时兜底绑定
                if len(active_gpus) == 1 and _TRAIN_HINT.search(cmd):
                    gpu_idx = active_gpus[0]
                else:
                    continue
            cwd = str(pr.get("cwd") or "").strip()
            key = "win:%d" % int(pr.get("pid") or 0)
            live_keys.add(key)
            ent = self._cache.setdefault(key, {
                "heads": {}, "cfg": "", "env": "", "code": "",
                "code_fetched": False, "observed": deque(maxlen=600),
            })
            sp = _win_script_path(cmd, cwd)
            dirs = _win_dirs(cmd, cwd)
            cfgs = _win_cfgs(cmd, cwd)
            log_files = _win_log_files(cmd, cwd)
            has_cmd_tot = bool(logprog.find_totals(cmd))
            need_code = (not has_cmd_tot) and (not ent["code_fetched"])
            if need_code:
                ent["code_fetched"] = True
            proc_map[key] = (pr, gpu_idx, sp, cwd)
            specs.append({
                "key": key,
                "start": int(pr.get("start") or 0),
                "dirs": dirs,
                "log_files": log_files,
                "cfgs": cfgs,
                "script": sp,
                "need_head": not bool(ent["heads"]),
                "need_code": need_code,
            })

        for k in list(self._cache):
            if k.startswith("win:") and k not in live_keys:
                self._cache.pop(k, None)

        if not specs:
            self._last_res = {}
            self.by_pid = {}
            self._last_t = now_m
            return {}

        data = {}
        # 分批执行，确保 UTF-16LE base64 始终远低于 Windows cmd.exe 的 8191 字符命令行上限
        for sp_item in specs[:4]:
            ps2 = _WIN_READ_PS_TMPL.replace("__SPEC_JSON__", json.dumps([sp_item], ensure_ascii=False))
            enc2 = base64.b64encode(ps2.encode("utf-16-le")).decode("ascii")
            code2, out2, _ = run_command(client, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc2, 16)
            if code2 == 0 and (out2 or "").strip():
                try:
                    part = json.loads(out2.strip().splitlines()[-1])
                    if isinstance(part, dict):
                        data.update(part)
                except ValueError:
                    pass
        if not data:
            self._last_t = now_m
            return dict(self._last_res)

        result = {}
        by_pid = {}
        for key, (pr, gpu_idx, sp, cwd) in proc_map.items():
            ent = self._cache[key]
            d = data.get(key) or {}
            if d.get("cfg"):
                ent["cfg"] = (ent["cfg"] + "\n" + str(d["cfg"]))[-65536:]
            if d.get("code"):
                ent["code"] = str(d["code"])
            logs = d.get("logs") or []
            if isinstance(logs, dict):
                logs = [logs]
            ckpts_raw = d.get("ckpts") or []
            if isinstance(ckpts_raw, dict):
                ckpts_raw = [ckpts_raw]
            ckpts = [(str(x.get("path") or ""), int(x.get("mtime") or 0)) for x in ckpts_raw if x]
            cmd = str(pr.get("cmd") or "")
            eff_cwd = cwd or (os.path.dirname(sp.replace("/", "\\")) if sp else "")
            started = int(pr.get("start") or 0) or None

            best_a, best_path = None, ""
            for lf in logs:
                lp = str(lf.get("path") or "")
                if lf.get("head"):
                    ent["heads"][lp] = str(lf["head"])
                a = logprog.analyze(
                    ent["heads"].get(lp, ""), str(lf.get("tail") or ""), cmd, ent["cfg"],
                    now=remote_now, mtime=int(lf.get("mtime") or 0) or None, started=started,
                    code_text=ent["code"],
                )
                if best_a is None or (a["frac"] is not None and best_a["frac"] is None):
                    best_a, best_path = a, lp

            item = self._build_entry_result(
                ent, cmd, eff_cwd, best_a, ckpts, started, remote_now, clock_offset,
                ent["code"], "", ent["cfg"],
            )
            if item:
                item["log"] = best_path
                # venv 的 python.exe 会再拉起一个真正的 python.exe，命令一样，只算一个
                if not any(c == [gpu_idx] and (x["name"], x["fraction"]) == (item["name"], item["fraction"]) for c, x in by_pid.values()):
                    by_pid[int(pr.get("pid") or 0)] = ([gpu_idx], item)
                old = result.get(gpu_idx)
                if old is None or (item["fraction"] is not None and old["fraction"] is None):
                    result[gpu_idx] = item

        self._last_res = result
        self.by_pid = by_pid
        self._last_t = now_m
        return result
