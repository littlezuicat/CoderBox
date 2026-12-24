# -*- coding: utf-8 -*-
"""发现一台 Linux + NVIDIA 主机上正在用显卡的训练进程（只读）。悬停提示（gpumon）和 coderland exp 都用它。

1. 一次 ssh 命令：nvidia-smi 看显卡和 compute-apps，再用 /proc/*/fd 找“打开了 /dev/nvidia*”的进程（容器里 nvidia-smi 看不到进程，这条路照样行），
   取出每个进程的用户、工作目录、启动命令、已运行秒数、stdout/stderr 重定向到的文件；
2. 筛出深度学习训练进程（python 且不是 Jupyter / 编辑器后台等），同一用户+目录+命令的多卡/多进程合成一个，开始时间 = 最老的进程的启动时间。"""
import os
import re


MEM_MIN = 300                 # 显存总占用低于这个值（MiB）就当没人在跑

_SCRIPT = r"""
export LC_ALL=C
echo '@@MJ#GPU'
nvidia-smi --query-gpu=index,uuid,name,memory.used,memory.total,utilization.gpu --format=csv,noheader,nounits 2>/dev/null || { echo '@@MJ#NOGPU'; exit 0; }
echo '@@MJ#APPS'
nvidia-smi --query-compute-apps=pid,gpu_uuid,used_memory --format=csv,noheader,nounits 2>/dev/null
pids=$( { nvidia-smi --query-compute-apps=pid --format=csv,noheader 2>/dev/null; find /proc/[0-9]*/fd -maxdepth 1 -lname '/dev/nvidia[0-9]*' 2>/dev/null | cut -d/ -f3; } | tr -d ' ' | grep -E '^[0-9]+$' | sort -un | grep -vxF "$(pgrep -f '_inductor[/.]compile_worker' 2>/dev/null)" | head -80)
echo '@@MJ#PROCS'
for p in $pids; do
  [ -r /proc/$p/cmdline ] || continue
  st=$(ps -o user:24= -o ppid= -o etimes= -p $p 2>/dev/null)
  [ -n "$st" ] || continue
  set -- $st
  u=$1; pp=$2; et=$3
  cwd=$(readlink /proc/$p/cwd 2>/dev/null)
  o1=$(readlink /proc/$p/fd/1 2>/dev/null)
  o2=$(readlink /proc/$p/fd/2 2>/dev/null)
  cvd=$(tr '\0' '\n' </proc/$p/environ 2>/dev/null | grep -m1 '^CUDA_VISIBLE_DEVICES=' | cut -d= -f2)
  pc=$(tr '\0\n\t' '   ' </proc/$pp/cmdline 2>/dev/null | cut -c1-400)
  cm=$(tr '\0\n\t' '   ' </proc/$p/cmdline 2>/dev/null | cut -c1-1500)
  printf '@@MJ#P\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$p" "$u" "$pp" "$et" "$cwd" "$o1" "$o2" "$cvd" "$pc" "$cm"
done
echo '@@MJ#END'
"""

_SKIP_CMD = re.compile(r"ipykernel|jupyter|spyder|code-server|vscode|pylance|pyright|streamlit|gradio|tensorboard|-m\s+http\.server|\bpython[\d.]*\s+-c\b|gpustat|nvitop|nvidia-smi|ray::|wandb-service|\bpip\b|_inductor[/.]compile_worker", re.I)      # 最后这个是 torch.compile 的编译进程，也开着显卡
# 直接跑库里自带的脚本（.../site-packages/xxx/worker.py）
_LIB_CMD = re.compile(r"^\S*python[\d.]*(?:\s+-[^\s-]\S*)*\s+\S*/(?:site|dist)-packages/\S+\.py\b")
_PY_CMD = re.compile(r"python|torchrun|deepspeed|accelerate|colossalai|horovodrun", re.I)
_DIR_ARGS = re.compile(r"--?(?:save[_-]?dir|log[_-]?dir|logdir|output[_-]?dir|outdir|out[_-]?dir|exp[_-]?dir|work[_-]?dir|result[_-]?dir|results[_-]?dir|ckpt[_-]?dir|checkpoints?[_-]?dir|model[_-]?dir|save[_-]?path|log[_-]?path|exp[_-]?path|save[_-]?folder)[=\s]+(\S+)", re.I)
_CFG_ARGS = re.compile(r"(?:(?:^|\s)-(?:opt|c)|--?(?:config|cfg|cfg[_-]?file|yaml|opt|option|conf|config[_-]?file))[=\s]+(\S+\.(?:ya?ml|json|py|cfg|toml))", re.I)
_BAD_DIRS = re.compile(r"^/(?:|root|home/[^/]+|usr(?:/.*)?|opt|var(?:/.*)?|etc|proc|sys|dev|lib(?:64)?|bin|sbin|tmp)/?$")


def _norm_cmd(cmd):
    c = re.sub(r"--?local[_-]rank[=\s]+\d+", "", cmd or "")
    return re.sub(r"\s+", " ", c).strip()


def _abs(p, cwd):
    p = (p or "").strip("'\"")
    if not p or p.startswith("-"):
        return ""
    if p.startswith("~"):
        return ""
    if not p.startswith("/"):
        p = (cwd.rstrip("/") + "/" + p) if cwd else ""
    # 规整 ./ 和 ../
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


def _dirs_of(cmd, cwd):
    """可能放日志的目录：工作目录、脚本所在目录、命令里指定的输出目录（及其上一级）。"""
    ds = []
    if cwd and not _BAD_DIRS.match(cwd):
        ds.append(cwd)
    m = re.search(r"(\S+\.py)\b", cmd or "")
    if m:
        sp = _abs(m.group(1), cwd)
        if sp:
            d = os.path.dirname(sp)
            if d and not _BAD_DIRS.match(d) and d not in ds:
                ds.append(d)
    for m in _DIR_ARGS.finditer(cmd or ""):
        d = _abs(m.group(1), cwd)
        if d and not _BAD_DIRS.match(d) and d not in ds:
            ds.append(d)
    return ds[:5]


def _cfg_paths(cmd, cwd):
    out = []
    for m in _CFG_ARGS.finditer(cmd or ""):
        p = _abs(m.group(1), cwd)
        if p and p not in out:
            out.append(p)
    return out[:2]


_INC = re.compile(r"(?:__include__|_base_)\s*[:=]\s*(\[[^\]]*\]|['\"][^'\"]+['\"])")


def _includes(text, cfg_path):
    """配置里的 __include__ / _base_（RT-DETR、mmdet 一类把总轮数放在被引用的文件里）→ 绝对路径列表。"""
    base = os.path.dirname(cfg_path)
    out = []
    for m in _INC.finditer(text or ""):
        for q in re.findall(r"['\"]([^'\"]+\.(?:ya?ml|py|json|toml))['\"]", m.group(1)):
            p = _abs(q, base)
            if p and p not in out:
                out.append(p)
    return out[:6]


def _is_file_target(t):
    return bool(t) and t.startswith("/") and not t.startswith(("/dev/", "/proc/")) and not t.endswith(" (deleted)")


def parse_round1(out):
    """解析 _SCRIPT 的输出。返回 None = 没有 NVIDIA 显卡；否则 {"gpus": [...], "apps": {...}, "procs": [...]}。"""
    if "@@MJ#NOGPU" in out or "@@MJ#GPU" not in out:
        return None
    sec = None
    gpus, apps, procs = [], {}, []
    for ln in out.splitlines():
        if ln.startswith("@@MJ#"):
            tag = ln[5:].split("\t")[0].strip()
            if tag == "P":
                p = ln.split("\t")
                if len(p) >= 11:
                    try:
                        procs.append({"pid": int(p[1]), "user": p[2], "ppid": int(p[3] or 0), "etimes": int(p[4] or 0), "cwd": p[5], "out1": p[6], "out2": p[7],
                                      "cvd": p[8], "pcmd": p[9], "cmd": "\t".join(p[10:]).strip()})
                    except ValueError:
                        pass
                continue
            sec = tag
            continue
        if sec == "GPU":
            q = [x.strip() for x in ln.split(",")]
            if len(q) >= 6 and q[0].isdigit():
                def _n(x):
                    try:
                        return int(float(x))
                    except ValueError:
                        return 0
                gpus.append({"index": int(q[0]), "uuid": q[1], "name": ", ".join(q[2:-3]), "mem_used": _n(q[-3]), "mem_total": _n(q[-2]), "util": _n(q[-1])})
        elif sec == "APPS":
            q = [x.strip() for x in ln.split(",")]
            if len(q) >= 3 and q[0].isdigit():
                apps.setdefault(int(q[0]), []).append((q[1], int(float(q[2] or 0))))
    return {"gpus": gpus, "apps": apps, "procs": procs}


def build_groups(info, now):
    """把进程合成实验：同一用户 + 目录 + 命令（去掉 local_rank）= 一个实验。只留深度学习训练进程。"""
    uuid2idx = {g["uuid"]: g["index"] for g in info["gpus"]}
    age = {}
    groups, home = {}, {}                                     # home：进程号 -> 它在哪一组
    for p in info["procs"]:
        cmd = p["cmd"]
        if not cmd or not _PY_CMD.search(cmd) or _SKIP_CMD.search(cmd):
            continue
        key = (p["user"], p["cwd"], _norm_cmd(cmd))
        g = groups.get(key)
        if not g:
            g = groups[key] = {"user": p["user"], "cwd": p["cwd"], "cmd": _norm_cmd(cmd), "pids": [], "etimes": 0, "gpus": set(), "mem": 0, "pcmd": p["pcmd"], "outs": [], "raw_fds": [], "ppids": set()}
        g["pids"].append(p["pid"])
        g["ppids"].add(p["ppid"])
        home[p["pid"]] = key
        age[p["pid"]] = p["etimes"]
        if p["etimes"] >= g["etimes"]:
            g["etimes"] = p["etimes"]
            g["pcmd"] = p["pcmd"]
        for o in (p["out1"], p["out2"]):
            if o and o not in g["raw_fds"]:
                g["raw_fds"].append(o)
            if _is_file_target(o) and o not in g["outs"]:
                g["outs"].append(o)
        for uu, mem in info["apps"].get(p["pid"], []):
            if uu in uuid2idx:
                g["gpus"].add(uuid2idx[uu])
            g["mem"] += mem
        if p["cvd"] and not info["apps"].get(p["pid"]):
            for x in p["cvd"].split(","):
                x = x.strip()
                if x.isdigit():
                    g["gpus"].add(int(x))
                elif x.startswith(("GPU-", "MIG-")):          # CUDA_VISIBLE_DEVICES 也可以写成显卡 UUID（msh3 的容器就是）；写得不全就按前缀对
                    hit = [i for u, i in uuid2idx.items() if u == x or (len(x) >= 12 and u.startswith(x))]
                    if len(hit) == 1:
                        g["gpus"].add(hit[0])
    helpers = []                                             # W&B 自己的后台进程（wandb-core、gpu_stats），路径里带 python3.x，别当成训练
    out = []
    for key, g in groups.items():
        parents = {home[x] for x in g.pop("ppids") if x in home} - {key}
        g["gpus"] = sorted(g["gpus"])
        g["start"] = now - g["etimes"]
        g["pid"] = min(g["pids"], key=lambda x: (-age[x], x))          # 最早启动的是主进程；只看编号会认到每轮重启的数据加载进程（编号用完会从头数）
        if "/wandb/bin/" in g["cmd"] or re.search(r"\bwandb-(?:core|symon)\b", g["cmd"]):
            helpers.append(g)
            continue
        if parents and _LIB_CMD.search(g["cmd"]):              # 训练拉起来的、跑的又是库里自带的脚本：是它的后台进程，不是另一次训练
            continue
        # 命令展示：如果是 torchrun / accelerate 之类拉起来的，带上启动器的整条命令更完整
        if re.search(r"torchrun|torch\.distributed|accelerate|deepspeed|horovodrun|mpirun", g["pcmd"] or "") and "train" in (g["pcmd"] or "").lower() + g["cmd"].lower():
            g["launcher"] = g["pcmd"].strip()
        out.append(g)
    # 容器里主训练进程若没拿全卡号，借用同目录、同时启动的 wandb-symon/wandb-core 进程继承到的 CUDA_VISIBLE_DEVICES 补上
    for g in out:
        if not g["gpus"]:
            matches = {tuple(h["gpus"]) for h in helpers if h["cwd"] == g["cwd"] and abs(h["start"] - g["start"]) < 30 and h["gpus"]}
            if len(matches) == 1:
                g["gpus"] = list(matches.pop())
    if len(out) == 1 and not out[0]["gpus"]:
        out[0]["gpus"] = [x["index"] for x in info["gpus"] if x["mem_used"] >= MEM_MIN]
    return out
