# -*- coding: utf-8 -*-
"""主机的环境：装了哪些工具、有哪些 conda 环境，以及新开的终端进哪个环境。探测全程只读。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import json
import re
import shlex
from majing.core.sshconf import _LOCK, _load_host_meta, _save_host_meta
from majing.core.sshconn import _run, detect_os
from majing.core.sshpool import drop_exec, exec_client

SYSTEM = "system"          # 不用 conda
_SEEN = {}                 # alias -> 上次探测的结果，切换环境时用它核对

# 先问一次登录 shell 的 PATH（conda、nvm、uv 都写在 .bashrc 里），之后都用 sh 查；conda 自己很慢，版本和环境直接看目录
_SH = r"""
T() { if command -v timeout >/dev/null 2>&1; then timeout "$@"; else shift; "$@"; fi; }
R() { (cd -P "$1" 2>/dev/null && pwd); }
SH="${SHELL:-/bin/sh}"
L=$(T 10 "$SH" -lic 'echo "@P $PATH"; echo "@X $CONDA_PREFIX"; echo "@C $CONDA_EXE"' </dev/null 2>/dev/null)
g() { printf '%s\n' "$L" | sed -n "s/^@$1 //p" | tail -1; }
P=$(g P); X=$(g X); C=$(g C); [ -n "$P" ] && PATH=$P
echo "SH=${SH##*/}"
[ -n "$C" ] || C=$(command -v conda 2>/dev/null)
B=
for d in "${C%/*/*}" "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda" "$HOME/anaconda" /opt/conda /opt/miniconda3 /opt/anaconda3 /opt/miniforge3 /usr/local/miniconda3 /usr/local/anaconda3 /usr/local/miniforge3 /root/miniconda3 /opt/homebrew/Caskroom/miniconda/base /opt/homebrew/Caskroom/miniforge/base; do
  [ -n "$d" ] && [ -f "$d/etc/profile.d/conda.sh" ] && { B=$d; break; }
done
echo "BASE=$B"
e() {
  [ -d "$1/conda-meta" ] || return
  v=; t=
  for f in "$1"/conda-meta/python-[0-9]*.json; do [ -e "$f" ] && v=${f##*/python-}; done
  for f in "$1"/lib/python3*/site-packages/torch-[0-9]*; do [ -e "$f" ] && t=${f##*/torch-}; done
  echo "ENV=$1|$(R "$1")|$v|$t"
}
if [ -n "$B" ]; then
  for f in "$B"/conda-meta/conda-[0-9]*.json; do [ -e "$f" ] && echo "V conda=${f##*/conda-}"; done
  e "$B"
  for d in "$B"/envs/* "$HOME"/.conda/envs/*; do e "$d"; done
  [ -r "$HOME/.conda/environments.txt" ] && while IFS= read -r d; do e "$d"; done < "$HOME/.conda/environments.txt"
  [ -n "$X" ] || case "$(command -v python 2>/dev/null)" in "$B"/bin/*) X=$B;; esac
fi
[ -n "$X" ] && echo "CUR=$(R "$X")"
v() { n=$1; shift; command -v "$1" >/dev/null 2>&1 && echo "V $n=$(T 5 "$@" 2>&1 </dev/null | grep -m1 '[0-9]\.[0-9]')"; }
D=$(cat /sys/module/nvidia/version 2>/dev/null); [ -n "$D" ] || D=$(T 8 nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1)
[ -n "$D" ] && echo "V driver=$D"
N=$(command -v nvcc 2>/dev/null); [ -n "$N" ] || N=/usr/local/cuda/bin/nvcc
[ -x "$N" ] && echo "V cuda=$("$N" --version 2>/dev/null | grep release | sed 's/.*release //')"
v gcc gcc -dumpfullversion; v cmake cmake --version; v git git --version; v tmux tmux -V; v docker docker --version
v ffmpeg ffmpeg -version; v node node --version; v uv uv --version
# 系统自带的 Python：把 conda 的目录从 PATH 里去掉再找
PATH=$(printf %s "$PATH" | tr ':' '\n' | while IFS= read -r d; do case "$d/" in "${B:-//}"/*|"${X:-//}"/*) ;; *) printf '%s:' "$d";; esac; done)
for p in python3 python; do command -v $p >/dev/null 2>&1 && { echo "PY=$(T 5 $p --version 2>&1)"; echo "TORCH=$(T 8 $p -c 'import importlib.metadata as m;print(m.version("torch"))' 2>/dev/null)"; break; }; done
echo DONE=1
"""

# 命令行最长 8191 个字符，编码后约是脚本的 2.7 倍，别写长
_PS1 = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$u=$env:USERPROFILE;$c=@()
$k=(Get-Command conda.exe,conda.bat|select -First 1).Source
if($k){$c+=Split-Path(Split-Path $k)}
$c+=Get-ChildItem HKCU:\Software\Python\ContinuumAnalytics,HKLM:\Software\Python\ContinuumAnalytics|%{(Get-ItemProperty "$($_.PSPath)\InstallPath").'(default)'}
foreach($r in $u,$env:ProgramData,'C:','D:'){foreach($n in 'miniconda3','anaconda3','miniforge3'){$c+="$r\$n"}}
$b=$c|?{$_ -and (Test-Path "$_\condabin\conda.bat")}|select -First 1
"BASE=$b"
function E($d){if(Test-Path "$d\conda-meta"){
$v=(Get-ChildItem "$d\conda-meta\python-3*.json"|select -First 1).Name -replace '^python-'
$t=(Get-ChildItem "$d\Lib\site-packages" -Filter 'torch-*'|select -First 1).Name -replace '^torch-'
"ENV=$d|$($d.ToLower())|$v|$t"}}
if($b){
"V conda="+((Get-ChildItem "$b\conda-meta\conda-*.json"|?{$_.Name -match '^conda-\d'}|select -First 1).Name -replace '^conda-')
E $b
Get-ChildItem "$b\envs","$u\.conda\envs" -Directory|%{E $_.FullName}
Get-Content "$u\.conda\environments.txt" -Encoding UTF8|?{$_}|%{E $_}}
function V($n,$x,$a){if(Get-Command $x -CommandType Application){"V $n="+(& $x $a 2>&1|?{"$_" -match '\d\.\d'}|select -First 1)}}
V driver nvidia-smi '--query-gpu=driver_version','--format=csv,noheader'
$q=& nvcc --version|Out-String;if($q -match 'release ([\d.]+)'){"V cuda="+$matches[1]}
V gcc gcc '-dumpfullversion'
foreach($n in 'cmake','git','docker','node','uv'){V $n $n '--version'}
V ffmpeg ffmpeg '-version'
$p=(Get-Command python -All -CommandType Application|?{$_.Source -notmatch 'WindowsApps' -and !(Test-Path "$(Split-Path $_.Source)\conda-meta")}|select -First 1).Source
if($p){"PY="+(& $p --version 2>&1);"TORCH="+(& $p -c 'import importlib.metadata as m;print(m.version(chr(116)+chr(111)+chr(114)+chr(99)+chr(104)))' 2>$null)}
'DONE=1'
"""

_TOOLS = (("driver", "显卡驱动"), ("cuda", "CUDA"), ("conda", "conda"), ("uv", "uv"), ("gcc", "GCC"), ("cmake", "CMake"),
          ("git", "Git"), ("tmux", "tmux"), ("docker", "Docker"), ("ffmpeg", "FFmpeg"), ("node", "Node.js"))
_UNIX = ("bash", "zsh", "sh", "dash", "ash", "ksh")


def _ver(s):
    m = re.search(r"\d+(?:\.\d+)+[a-z]?(?![a-z])|\d+(?:\.\d+)+", s or "")
    return m.group(0) if m else ""


def _parse(out, windows=False, sh=""):
    """把探测输出整理成 {tools, envs, default, base, sh}；没跑完整（没有 DONE）返回 None。"""
    kv, vers, envs, seen = {}, {}, [], set()
    for ln in out.splitlines():
        ln = ln.strip()
        if "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        if k.startswith("V "):
            vers.setdefault(k[2:], _ver(v))
        elif k == "ENV":
            p = v.split("|")
            if len(p) != 4 or (p[1] or p[0]) in seen:             # 软链接指到同一处的只算一个
                continue
            seen.add(p[1] or p[0])
            parts = re.split(r"[\\/]", p[0].rstrip("\\/"))
            name = "base" if p[0] == kv.get("BASE") else parts[-1]
            if name in (".conda", "env", ".env", "conda", ".venv") and len(parts) > 2:      # 建在项目目录里的，光看这个名字分不清是谁
                name = parts[-2] + "/" + name
            envs.append({"id": p[0], "real": p[1], "name": name, "py": _ver(p[2]), "torch": _ver(p[3])})
        else:
            kv[k] = v
    if "DONE" not in kv:
        return None
    base, sh = kv.get("BASE", ""), sh or kv.get("SH", "")
    cur = next((e["id"] for e in envs if kv.get("CUR") and e["real"] == kv["CUR"]), SYSTEM)
    first = [e for e in envs if e["name"] == "base"]
    envs = first + sorted((e for e in envs if e not in first), key=lambda e: e["name"].lower())
    rows = [{"id": SYSTEM, "name": "系统环境", "py": _ver(kv.get("PY")), "torch": _ver(kv.get("TORCH"))}]
    rows += [{k: e[k] for k in ("id", "name", "py", "torch")} for e in envs]
    skip = {"tmux"} if windows else set()
    if "driver" not in vers:                                      # 没有 N 卡的机器不提驱动和 CUDA
        skip |= {"driver"} | ({"cuda"} if "cuda" not in vers else set())
    tools = [{"id": i, "name": n, "on": i in vers, "ver": vers.get(i, "")} for i, n in _TOOLS if i not in skip]
    return {"tools": tools, "envs": rows, "default": cur, "base": base, "sh": sh}


def _can(sh):
    return sh in _UNIX or sh in ("fish", "cmd", "powershell")


def env_info(alias):
    """探测一次。cur = 新终端会进的环境；没选过就是服务器自己默认的那个。"""
    try:
        c = exec_client(alias)
        kind = detect_os(c)
        win = kind == "Windows" or kind.upper().startswith(("MINGW", "MSYS", "CYGWIN"))
        if win:
            sh = "powershell" if "%" in _run(c, "echo %COMSPEC%", 10)[1] else "cmd"
            enc = base64.b64encode(_PS1.encode("utf-16-le")).decode()
            _, out, err = _run(c, "powershell -NoProfile -NonInteractive -EncodedCommand " + enc, 40)
        else:
            sh = ""
            _, out, err = _run(c, "sh -c " + shlex.quote(_SH), 60)
        r = _parse(out, win, sh)
    except Exception as e:                                        # noqa: BLE001
        drop_exec(alias)
        return {"ok": False, "error": str(e)[:200]}
    if not r:
        return {"ok": False, "error": (err or "没读到环境信息").strip()[:200]}
    with _LOCK:
        _SEEN[alias] = r
    pick = _pref(alias)
    if pick and pick["id"] != SYSTEM and r["base"] and not any(e["id"] == pick["id"] for e in r["envs"]):
        _store(alias, None)                                       # 选过的环境已经被删了
        pick = None
    return {"ok": True, "tools": r["tools"], "envs": r["envs"], "cur": pick["id"] if pick else r["default"], "can": _can(r["sh"])}


def _pref(alias):
    d = _load_host_meta()["envs"].get(alias)
    return d if isinstance(d, dict) and d.get("id") else None


def _store(alias, d):
    with _LOCK:
        m = _load_host_meta()
        if d:
            m["envs"][alias] = d
        elif m["envs"].pop(alias, None) is None:
            return
        _save_host_meta(m)


def set_env(alias, env_id):
    """以后新开的终端进哪个环境。选回服务器默认的那个就等于没选，开终端时什么都不做。"""
    r = _SEEN.get(alias)
    if not r:
        return {"ok": False, "error": "还没读到这台主机的环境"}
    if not any(e["id"] == env_id for e in r["envs"]):
        return {"ok": False, "error": "没有这个环境"}
    if not _can(r["sh"]):
        return {"ok": False, "error": "这台主机的 shell 是 %s，不支持切换" % (r["sh"] or "未知")}
    _store(alias, None if env_id == r["default"] else {"id": env_id, "base": r["base"], "sh": r["sh"]})
    return {"ok": True, "cur": env_id}


def enter_line(alias):
    """新终端开好后要补的那一行命令（不含回车）；没选过返回空。失败时不清屏，让报错留在终端里。"""
    d = _pref(alias)
    if not d:
        return ""
    env, base, sh = str(d["id"]), str(d.get("base") or ""), str(d.get("sh") or "")
    if any(ord(ch) < 32 for ch in env + base):                    # 路径里混进换行就不能当命令打出去
        return ""
    if sh == "cmd":
        return "" if env == SYSTEM else '"%s\\Scripts\\activate.bat" "%s" && cls' % (base, env)
    if sh == "powershell":
        q = lambda s: "'" + s.replace("'", "''") + "'"            # noqa: E731
        return "" if env == SYSTEM else "& %s; conda activate %s; if ($?) { cls }" % (q(base + "\\shell\\condabin\\conda-hook.ps1"), q(env))
    q = shlex.quote
    if sh == "fish":
        if env == SYSTEM:
            return " while test -n \"$CONDA_PREFIX\"; conda deactivate; or break; end; set -gx PATH (string match -v -- %s $PATH); clear" % q(base + "/bin")
        return " source %s; and conda activate %s; and clear" % (q(base + "/etc/fish/conf.d/conda.fish"), q(env))
    if sh not in _UNIX:
        return ""
    if env == SYSTEM:                                             # 有的镜像不激活、直接把 conda 写进 PATH，也要去掉
        return (" while [ -n \"$CONDA_PREFIX\" ]; do conda deactivate || break; done; "
                "export PATH=\"$(printf %%s \"$PATH\" | tr : '\\n' | grep -vxF %s | paste -sd: -)\"; clear" % q(base + "/bin"))
    return " . %s && conda activate %s && clear" % (q(base + "/etc/profile.d/conda.sh"), q(env))
