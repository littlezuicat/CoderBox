# -*- coding: utf-8 -*-
"""训练日志 → 进度（纯规则，不调用任何模型）。

每个作者的日志都不一样：有的按 iter（BasicSR、MMagic、FFA-Net、KAIR），有的按 epoch（一千个 epoch 每个一行），有的是 tqdm 进度条，
有的 epoch + 轮内 batch 都有。这里的做法是不认“某个仓库的格式”，而是：
1. 从每一行里抽出所有“像进度”的数字：`epoch 3/100`、`Iter [1000/300000]`、`step :1234/20000`、tqdm 条、`epoch: 12, iter: 1,000`、`eta: 1 day, 2:03:04` 等；
2. 总数优先取日志里的 `n/总数`，没有就从启动命令、配置文件、日志开头的参数打印里找（`--epochs 200`、`total_iter: 300000`、`max_epochs=100`）；
3. 判断计数器是“全局 iter”还是“轮内 batch”（看 epoch 变化时它是归零还是接着涨），统一换算成 0~1 的进度；
4. 预计结束时间：日志自带的 eta > 日志时间戳算出来的速度 > 从启动到现在的平均速度（粗估）。
认不出来就老实说认不出来（frac=None），界面画不确定进度条。"""
import datetime
import re

from majing.core import runplan

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
N = r"(\d[\d,_]*(?:\.\d+)?)"


def _int(s):
    try:
        return int(float(str(s).replace(",", "").replace("_", "")))
    except ValueError:
        return None


def _flt(s):
    try:
        return float(str(s).replace(",", "").replace("_", ""))
    except ValueError:
        return None


# ---- 行内模式 ----
RE_EPOCH_RATIO = re.compile(r"(?:\b(?:epochs?|ep)\b[^\d\n]{0,10}|第\s*)" + N + r"\s*/\s*" + N + r"(?:\s*轮)?", re.I)
RE_YOLO_EPOCH = re.compile(r"^\s*(\d{1,5})\s*/\s*(\d{1,5})\s+\d+(?:\.\d+)?[GMK]\b")                                 # Ultralytics YOLO：65/300  4.17G  0.8002 ...
RE_EPOCH_MM = re.compile(r"\bepoch\b\W*(?:\(\w+\))?\W*\[\s*(\d+)\s*\]\s*\[\s*(\d+)\s*/\s*(\d+)\s*\]", re.I)        # mmcv：Epoch [3][100/500]
RE_EPOCH_ONE = re.compile(r"(?:\b(?:epochs?|ep)\b[^\d\n]{0,6}?|第\s*)" + N + r"(?:\s*轮)?(?!\s*/)(?![\d.]*\s*/)", re.I)
RE_ITER_RATIO = re.compile(r"\b(iters?|iterations?|steps?|updates?|global[_ ]?steps?|itr|it|batch(?:es)?)\b[^\d\n]{0,8}?(?:\(\w+\)[^\d\n]{0,6})?" + N + r"\s*/\s*" + N, re.I)
RE_ITER_ONE = re.compile(r"\b(iters?|iterations?|steps?|updates?|global[_ ]?steps?|itr)\b[^\d\n]{0,6}?" + N + r"(?!\s*/)(?![\d.]*\s*/)", re.I)
RE_TQDM = re.compile(r"(?:(\d{1,3})%\|[^|\n]*\|\s*)?(\d[\d,]*)/(\d[\d,]*)\s*\[\s*((?:\d+:)?\d+:\d+)\s*<\s*((?:\d+:)?\d+:\d+|\?)")
RE_ETA = re.compile(r"\beta\b\W{0,3}(?:(\d+)\s*days?,?\s*)?(\d+):(\d{2}):(\d{2})", re.I)
RE_ETA2 = re.compile(r"\b(?:remaining|time left|eta)\b\W{0,3}(\d+(?:\.\d+)?)\s*(h|hr|hrs|hours?|m|min|mins|minutes?)\b", re.I)
RE_PCT = re.compile(r"\((\d{1,3})\s*%\)|\b(\d{1,3}(?:\.\d+)?)\s*%\s*(?:complete|done|finished)", re.I)               # Train Epoch: 3 [1200/6000 (20%)]
RE_TS = [
    (re.compile(r"(\d{4})[-/](\d{2})[-/](\d{2})[ T](\d{2}):(\d{2}):(\d{2})"), 1),
    (re.compile(r"(?<![\d/-])(\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})"), 2),                                  # KAIR：23-11-20 10:21:33.123
    (re.compile(r"(?<![\d/-])(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})"), 3),                                          # mmengine：11/20 10:21:33
]
RE_ERR = re.compile(r"Traceback \(most recent call last\)|CUDA out of memory|OutOfMemoryError|RuntimeError:|\bKilled\b|Segmentation fault|NCCL (?:error|Error)|\bAssertionError|\bKeyError|\bValueError|\bFileNotFoundError|\bImportError|\bModuleNotFoundError|Error:")
RE_DONE = re.compile(r"training (?:finished|complete[d]?|done|ended)|finished training|train(?:ing)? (?:is )?(?:over|finish)|end of training|all (?:done|epochs? finished)|optimization finished|done training", re.I)
RE_EVAL_DONE = re.compile(r"(?:test|eval(?:uation)?|inference|testing)\s+(?:finished|complete[d]?|done)|(?:test|eval(?:uation)?|overall|final)\s+(?:averages?|results?|summary|metrics)\b|\baverages?\s*[:=]|\bsummary\b", re.I)   # 仅评测脚本用
RE_INTR = re.compile(r"KeyboardInterrupt|\bTerminated\b|\bInterrupted\b|Aborted \(core dumped\)")        # 被人中断
RE_EVAL_CMD = re.compile(r"(?:^|[\s/\\])[\w.\-]*(?:eval|evaluate|test|infer|inference|predict|benchmark|metric)[\w.\-]*\.py\b|\.py\s+(?:eval|evaluate|test|infer|predict)\b", re.I)


def is_eval_cmd(cmd):
    """命令是不是评测 / 推理脚本（跑完就退出，没有“总轮数”，不能按训练那套判进度）。只看脚本名和子命令。"""
    return bool(RE_EVAL_CMD.search(cmd or ""))
RE_VAL = re.compile(r"valid|\bval\b|evaluat|\btest(?:ing)?\b|# *validation|psnr|ssim|\bmetric", re.I)
RE_SAVE = re.compile(r"sav(?:ing|ed)\b.{0,40}(?:model|ckpt|checkpoint|state|weight|net|\.pth|\.pt\b|\.safetensors)|checkpoint.{0,20}sav", re.I)
RE_INIT = re.compile(r"\bload(?:ing|ed)\b|\bbuild(?:ing)?\b|prepar|dataset|data ?loader|total params|#params|number of param|parameters|initiali[sz]", re.I)
RE_PSNR = re.compile(r"psnr\W{0,6}(\d+(?:\.\d+)?)", re.I)
RE_SSIM = re.compile(r"ssim\W{0,6}(\d?\.\d+)", re.I)
RE_LOSS = re.compile(r"\b(?:total[_ ])?loss(?:[_ ][A-Za-z]\w*)?\W{0,6}(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", re.I)

# 命令/配置里的总数：键名 → 类型
TOTAL_KEYS = [
    ("epoch", r"(?:epoches|niter|num[_-]?train[_-]?epochs?|train[_-]?epochs?|max[_-]?epochs?|total[_-]?epochs?|num[_-]?epochs?|n[_-]?epochs?|nepochs?|epochs?|epoch[_-]?num|max[_-]?epoch|n[_-]?epoch|schedule[_-]?epochs?)"),
    ("iter", r"(?:total[_-]?iters?|max[_-]?iters?|num[_-]?iters?|n[_-]?iters?|train[_-]?iters?|iterations?|max[_-]?steps?|total[_-]?steps?|num[_-]?steps?|train[_-]?steps?|train[_-]?num[_-]?steps|steps|iters)"),
]
DECAY_KEYS = r"(?:n[_-]?epochs?[_-]?decay|niter[_-]?decay|epochs?[_-]?decay|decay[_-]?epochs?)"
_BAD_KEY_PREFIX = re.compile(r"(?:warmup|warm|save|val|valid|eval|test|log|print|start|begin|resume|cool|decay|check|freq|every|interval|early|stop|patience|milestones?)[_-]?$", re.I)
_TRIPLE_STR = re.compile(r'(?:"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\')')
_LINE_COMMENT = re.compile(r"(?m)#[^\n]*$")


def _clean(text):
    text = ANSI.sub("", text or "")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _secs(hms):
    """'1:02:03' / '02:03' → 秒。"""
    p = [int(x) for x in hms.split(":")]
    s = 0
    for x in p:
        s = s * 60 + x
    return s


def parse_ts(line):
    now = datetime.datetime.now()
    for rx, kind in RE_TS:
        m = rx.search(line)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        try:
            if kind == 1:
                d = datetime.datetime(g[0], g[1], g[2], g[3], g[4], g[5])
            elif kind == 2:
                d = datetime.datetime(2000 + g[0], g[1], g[2], g[3], g[4], g[5])
            else:
                d = datetime.datetime(now.year, g[0], g[1], g[2], g[3], g[4])
            return d.timestamp()
        except ValueError:
            continue
    return None


RE_STOP = re.compile(r"(?<!\S)--?(?:early[_-])?(?:stop|end)[_-](?:at[_-])?(epoch|iter|iteration|step)s?[=\s]+['\"]?(\d+)(?!\S)", re.I)


def find_stop(cmd):
    """命令行里写明的提前停止位置（--num_epoch 2400 --stop_epoch 1920：学习率按 2400 退火，跑到 1920 就结束）。返回 {'epoch': n, 'iter': n}。
    只看命令行：配置文件里的 stop_epoch 常常是另一个意思（RT-DETR 用它表示几轮后关掉数据增强）。"""
    out = {}
    for m in RE_STOP.finditer(cmd or ""):
        if int(m.group(2)) > 0:                    # 0 一般表示不提前停
            out["epoch" if m.group(1).lower() == "epoch" else "iter"] = int(m.group(2))
    return out


def find_totals(*texts):
    """从命令行、配置文件、框架产物、环境变量、日志开头里找“总 epoch / 总 iter”。返回 {'epoch': n, 'iter': n}（找不到的键不给）。"""
    found = {}
    for kind, keys in TOTAL_KEYS:
        rx = re.compile(r"(?<![\w.])--?(" + keys + r")(?![\w-])[=\s:]+['\"]?(\d[\d,]*)", re.I)          # 命令行：--epochs 200 / --epochs=200
        rx2 = re.compile(r"(?<![\w.-])['\"]?(" + keys + r")['\"]?\s*[:=]\s*['\"]?(\d[\d,]*)(?![\d.])", re.I)   # 配置/参数打印：total_iter: 300000、epochs=200、'epochs': 200
        for t in texts:
            if not t:
                continue
            for r in (rx, rx2):
                for m in r.finditer(t):
                    pre = t[max(0, m.start() - 24):m.start()]
                    if _BAD_KEY_PREFIX.search(pre):
                        continue
                    v = _int(m.group(2))
                    if v and v > 0 and kind not in found:
                        found[kind] = v
                        break
                if kind in found:
                    break
            if kind in found:
                break
    # CycleGAN / pix2pix：总轮数 = n_epochs + n_epochs_decay
    if "epoch" in found:
        dec = re.compile(r"(?<![\w.])--?" + DECAY_KEYS + r"[=\s:]+(\d+)", re.I)
        for t in texts:
            m = t and dec.search(t)
            if m:
                found["epoch"] += int(m.group(1))
                break
    return found


def _strip_py_comments(code):
    """去掉 Python 三引号文档串与 # 注释，避免把被注释掉的旧 epoch 当真。"""
    s = _TRIPLE_STR.sub("", code or "")
    return _LINE_COMMENT.sub("", s)


def _cmd_kv(cmd):
    """从启动命令行提取 --key val / --key=val 映射（用于匹配代码里简单的 if args.dataset == '...' 分支）。"""
    out = {}
    for m in re.finditer(r"(?:^|\s)--?([A-Za-z][\w-]{0,40})(?:=|\s+)([^\s'\"]+|'[^']*'|\"[^\"]*\")", cmd or ""):
        k = m.group(1).replace("-", "_").lower()
        v = m.group(2).strip("'\"")
        if v and not v.startswith("-"):
            out[k] = v
    return out


def extract_code_totals(code_text, cmd=""):
    """纯本地零模型兜底：仅当日志/命令行/配置文件/环境变量都拿不到总数时，静态解析入口训练代码（.py）提取总 epoch / 总 iter。
    支持：
    1. 简单条件分支（结合 cmd 实参匹配 if args.data == 'ohaze': epochs = 5000）
    2. argparse.add_argument('--num_epoch', ..., default=5000)（支持跨行与常量引用）
    3. dataclass / Trainer(max_epochs=...) / TrainingArguments(num_train_epochs=...) / 顶层常量赋值
    4. for epoch in range(start, N): / range(N)（支持追踪同文件常量）"""
    if not code_text or not code_text.strip():
        return {}
    clean = _strip_py_comments(code_text)
    found = {}

    # 先收集同文件内的整数常量（用于解析 default=NUM_EPOCHS 或 range(MAX_EPOCHS)）
    consts = {}
    for m in re.finditer(r"(?m)^[ \t]*([A-Za-z_]\w*)\s*(?::\s*int\s*)?=\s*(\d[\d_]*)\b", clean):
        v = _int(m.group(2))
        if v and v > 0:
            consts.setdefault(m.group(1), v)

    def _resolve_num(tok):
        tok = (tok or "").strip().strip("'\"")
        if not tok:
            return None
        if re.fullmatch(r"\d[\d_]*", tok):
            v = _int(tok)
            return v if (v and v > 0) else None
        return consts.get(tok)

    # 1) 若命令行有特定开关值（如 --dataset ohaze），优先检查命中的简单 if 分支
    kv = _cmd_kv(cmd)
    if kv:
        for m in re.finditer(r"(?m)^([ \t]*)(?:el)?if\b[^\n]*?\b([A-Za-z_]\w*)\s*==\s*['\"]([^'\"]+)['\"][^\n]*:\s*\n((?:\1[ \t]+[^\n]*\n?){1,8})", clean):
            var = m.group(2).lower()
            val = m.group(3)
            if kv.get(var) == val or any(v == val for v in kv.values()):
                body = m.group(4)
                sub = find_totals(body)
                for k, v in sub.items():
                    found.setdefault(k, v)

    # 2) argparse.add_argument(...) 里的 default=
    for m in re.finditer(r"add_argument\s*\(([^()]{1,420})\)", clean, re.S):
        args_blob = m.group(1)
        dm = re.search(r"\bdefault\s*=\s*([A-Za-z_]\w*|\d[\d_]*)", args_blob)
        if not dm:
            continue
        val = _resolve_num(dm.group(1))
        if not val:
            continue
        # 提取所有形参名（如 '--num_epoch', '-e'）
        flags = re.findall(r"['\"]--?([A-Za-z][\w-]*)['\"]", args_blob)
        for fl in flags:
            fl_norm = fl.replace("-", "_").lower()
            for kind, keys in TOTAL_KEYS:
                if kind in found:
                    continue
                if re.fullmatch(keys, fl_norm, re.I):
                    found[kind] = val
                    break

    # 3) Trainer / TrainingArguments / dataclass / 顶层常量赋值（排除 warmup_/save_/val_/eval_/start_/decay_）
    for kind, keys in TOTAL_KEYS:
        if kind in found:
            continue
        rx_assign = re.compile(
            r"(?<![\w.])(" + keys + r")(?:\s*:\s*int)?\s*=\s*([A-Za-z_]\w*|\d[\d_]*)\b(?!\s*\.)",
            re.I,
        )
        for m in rx_assign.finditer(clean):
            pre = clean[max(0, m.start() - 24):m.start()]
            if _BAD_KEY_PREFIX.search(pre):
                continue
            val = _resolve_num(m.group(2))
            if val and val > 1:
                found[kind] = val
                break

    # 4) for epoch in range(start, N) / range(N)
    if "epoch" not in found:
        for m in re.finditer(r"\bfor\s+(?:epoch|ep|e)\s+in\s+(?:tqdm\s*\(\s*)?range\s*\(([^()\n]{1,80})\)", clean, re.I):
            parts = [p.strip() for p in m.group(1).split(",") if p.strip()]
            cand = parts[1] if len(parts) >= 2 else (parts[0] if parts else "")
            # 去掉 + 1（常见 range(start, num_epochs + 1)）
            cand_clean = re.sub(r"\s*\+\s*1\s*$", "", cand)
            val = _resolve_num(cand_clean)
            if val and val > 1:
                found["epoch"] = val
                break

    # 5) CycleGAN 样式 n_epochs + n_epochs_decay
    if "epoch" in found:
        dm = re.search(r"add_argument\s*\([^()]{0,200}['\"]--?" + DECAY_KEYS + r"['\"][^()]{0,200}\bdefault\s*=\s*(\d+)", clean, re.I | re.S)
        if dm and int(dm.group(1)) > 0:
            found["epoch"] += int(dm.group(1))
    return found


def extract_ckpt_progress(ckpts, total_epoch=None, total_iter=None, started=None, now=None):
    """无日志/终端输出时的最后进度兜底：从输出目录里“本次启动后新保存的编号 checkpoint 文件名”估算进度。
    ckpts: [(filename, mtime), ...]。只在能匹配明确总数（total_epoch 或 total_iter）且 0 < cur <= total 时生效。"""
    import time as _t
    now = now or _t.time()
    best = None
    for name, mt in ckpts or []:
        if started and mt and mt < started - 15:
            continue
        bn = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
        if not re.search(r"(?:\.(?:pt|pth|ckpt|safetensors|bin)$|^checkpoint-\d+$)", bn, re.I):
            continue
        cur, tot, unit = None, None, None
        if total_epoch:
            m = re.search(r"(?:^|[_.-])(?:epoch|ep)[_-]?(\d+)(?=[_.-]|$)", bn, re.I)
            if m:
                v = int(m.group(1))
                if 0 < v <= total_epoch:
                    cur, tot, unit = v, total_epoch, "epoch"
        if cur is None and total_iter:
            m = re.search(r"(?:^|[_.-])(?:step|steps|iter|iters|itr|global[_-]?step|checkpoint)[_-]?(\d+)(?=[_.-]|$)", bn, re.I)
            if not m:
                m = re.search(r"(?:^|[_-])s(\d+)(?=\.(?:pt|pth|ckpt|safetensors|bin)$)", bn, re.I)
            if m:
                v = int(m.group(1))
                if 0 < v <= total_iter:
                    cur, tot, unit = v, total_iter, "step"
        if cur is not None and tot:
            cand = (cur / tot, cur, tot, unit, mt or now)
            if best is None or cand[0] > best[0]:
                best = cand
    if not best:
        return None
    frac, cur, tot, unit, mt = best
    eta_s = None
    if started and mt > started + 30 and 0 < frac < 1.0:
        # 按保存到该 ckpt 的实际耗时外推剩余时间，并扣掉保存至今已经过去的时间
        total_est = (mt - started) / frac
        eta_s = max(0, int(started + total_est - now))
    return {
        "frac": max(0.0, min(1.0, frac)),
        "label": "%s %s / %s（ckpt）" % (unit, format(cur, ","), format(tot, ",")),
        "eta_s": eta_s,
        "eta_src": "ckpt" if eta_s is not None else None,
        "unit": unit,
        "value": cur,
        "total": tot,
    }


class Rec:
    __slots__ = ("i", "ts", "epoch", "epoch_tot", "epoch_float", "batch", "it", "it_tot", "it_label", "tq", "eta", "pct", "line", "it_tag", "el", "vtq")

    def __init__(self, i, line):
        self.i, self.line = i, line
        self.ts = None
        self.epoch = self.epoch_tot = None
        self.epoch_float = False
        self.batch = None            # (cur, tot) 来自 mmcv 的 [3][100/500] 或 batch 标签
        self.it = self.it_tot = None
        self.it_label = ""
        self.tq = None               # (n, tot, elapsed_s, remain_s|None)
        self.eta = None
        self.pct = None
        self.it_tag = ""             # iter 计数器前面的阶段名（"prior_dual update 100/6000" 里的 prior_dual），没有就是 ""
        self.vtq = None              # 验证用的进度条 (n, tot, elapsed_s)：不算训练进度，但每轮的耗时要算上它
        self.el = None               # 行里自带的 “elapsed 367.2s”（本次运行起算）


RE_BEST = re.compile(r"\bbest[_ ]?(?:stats?|epoch|metrics?|scores?|model|ckpt|checkpoint|psnr|ssim|acc\w*|loss|result)\b|\bbest\b.{0,24}\bepoch\b", re.I)
RE_TAG_BEFORE = re.compile(r"([A-Za-z][\w\-]*)[\]\):\s]*$")
RE_ELAPSED = re.compile(r"\belapsed(?:[ _]time)?\W{0,3}(\d+(?:\.\d+)?)\s*s\b", re.I)
RE_TAG_SKIP = re.compile(r"val|valid|test|eval|infer|metric|psnr|ssim", re.I)


def parse_line(i, line):
    r = Rec(i, line)
    r.ts = parse_ts(line)
    if RE_BEST.search(line):
        return r                                   # “best_stat: {'epoch': 145, …}” 是历史最佳那一轮，不是当前进度
    m = RE_EPOCH_MM.search(line)
    if m:
        r.epoch = _int(m.group(1))
        r.batch = (_int(m.group(2)), _int(m.group(3)))
    else:
        m = RE_YOLO_EPOCH.search(line)
        if m and _int(m.group(2)) and _int(m.group(1)) is not None and _int(m.group(1)) <= _int(m.group(2)) + 1:
            r.epoch, r.epoch_tot = _int(m.group(1)), _int(m.group(2))
        else:
            m = RE_EPOCH_RATIO.search(line)
            if m and _int(m.group(2)) and _int(m.group(1)) is not None and _int(m.group(1)) <= _int(m.group(2)) + 1:
                r.epoch, r.epoch_tot = _int(m.group(1)), _int(m.group(2))
            else:
                m = RE_EPOCH_ONE.search(line)
                if m:
                    v = _flt(m.group(1))
                    if v is not None:
                        r.epoch_float = abs(v - round(v)) > 1e-9 or "." in m.group(1)
                        r.epoch = v if r.epoch_float else int(v)
    m = RE_ITER_RATIO.search(line)
    if m and _int(m.group(3)) and _int(m.group(2)) is not None and _int(m.group(2)) <= _int(m.group(3)) + 1:
        lab = m.group(1).lower()
        if lab.startswith("batch"):
            r.batch = (_int(m.group(2)), _int(m.group(3)))
        else:
            r.it, r.it_tot, r.it_label = _int(m.group(2)), _int(m.group(3)), lab
            tm = RE_TAG_BEFORE.search(line[:m.start(1)])
            if tm and tm.group(1).lower() not in ("epoch", "epochs", "ep", "iter", "iters", "step", "steps", "train", "training", "global"):
                r.it_tag = tm.group(1)
    else:
        m = RE_ITER_ONE.search(line)
        if m and _int(m.group(2)) is not None:
            r.it, r.it_label = _int(m.group(2)), m.group(1).lower()
    m = RE_TQDM.search(line)
    if m and re.search(r"\b(?:val|valid|validation|validating|test|testing|eval|evaluating|evaluation|infer|inference|mAP50|mAP50-95)\b|Class\s+Images\s+Instances", line[:m.start()] + line[m.end():m.end() + 40], re.I):
        r.vtq = (_int(m.group(2)), _int(m.group(3)), _secs(m.group(4)))
        m = None                   # 验证/测试用的进度条（含 YOLO 验证条）不是训练进度
    if m:
        n, tot = _int(m.group(2)), _int(m.group(3))
        if tot and n is not None and n <= tot:
            rem = None if m.group(5) == "?" else _secs(m.group(5))
            r.tq = (n, tot, _secs(m.group(4)), rem)
    if r.it is None and r.batch is None:
        # 形如 “Train Epoch: 3 [1200/6000 (20%)]”：方括号里的 n/总数 当作轮内 batch
        m = re.search(r"\[\s*(\d[\d,]*)\s*/\s*(\d[\d,]*)\s*(?:\(\s*\d+%\s*\))?\s*\]", line)
        if m and _int(m.group(2)) and _int(m.group(1)) is not None and _int(m.group(1)) <= _int(m.group(2)):
            r.batch = (_int(m.group(1)), _int(m.group(2)))
    m = RE_ELAPSED.search(line)
    if m:
        r.el = float(m.group(1))
    m = RE_ETA.search(line)
    if m:
        r.eta = int(m.group(1) or 0) * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60 + int(m.group(4))
    else:
        m = RE_ETA2.search(line)
        if m:
            v = float(m.group(1))
            r.eta = int(v * (3600 if m.group(2).lower().startswith("h") else 60))
    return r


def _has_progress(r):
    return r.epoch is not None or r.it is not None or r.batch is not None or r.tq is not None


def _inner_is_per_epoch(recs):
    """轮内计数器（iter / tqdm）是不是每个 epoch 归零。None = 看不出来。"""
    last_e, last_v = None, None
    votes_reset = votes_grow = 0
    for r in recs:
        v = r.it if r.it is not None else (r.tq[0] if r.tq else None)
        if r.epoch is not None:
            if last_e is not None and r.epoch != last_e and v is not None and last_v is not None:
                if v < last_v:
                    votes_reset += 1
                elif v > last_v:
                    votes_grow += 1
            last_e = r.epoch
        if v is not None:
            last_v = v
    if votes_reset or votes_grow:
        return votes_reset >= votes_grow
    return None


def _eta_scope(pts):
    """日志里的 eta 是整个训练剩余的（mmcv / BasicSR），还是当前这一轮剩余的（RT-DETR / DETR 一类的 MetricLogger）？
    看同一轮里 eta 随轮内进度怎么降：每轮的 eta ≈ 轮长×(1-进度)，整个训练的 eta 还要再加上后面所有轮。返回 (范围, 估计的每轮耗时秒)。"""
    pts = pts[-60:]
    lens = []
    for a, b in zip(pts, pts[1:]):
        if a[0] == b[0] and b[1] - a[1] >= 0.02 and a[2] > b[2]:
            lens.append((a[2] - b[2]) / (b[1] - a[1]))
    if not lens:
        return None, None
    lens.sort()
    ln = lens[len(lens) // 2]
    last = pts[-1]
    pred = ln * (1 - last[1])
    if abs(last[2] - pred) <= 0.35 * max(pred, 60) + 30:
        return "epoch", ln
    if last[2] > pred + 0.5 * ln:
        return "total", ln
    return None, ln


def _val_per_epoch(recs):
    """平均每轮花在验证进度条上的秒数（YOLO 之类：训练条跑完接着跑验证条，训练条的耗时不含验证）。看不出来返回 0。"""
    sums, acc, last_done = [], None, None
    for r in recs:
        if r.tq and r.tq[1] > 1 and r.tq[0] == r.tq[1]:
            if last_done == "t":
                continue                           # 同一条 100% 重复刷新
            if acc is not None:
                sums.append(acc)
            acc, last_done = 0, "t"
        elif r.tq:
            last_done = None
        elif r.vtq and r.vtq[0] == r.vtq[1] and acc is not None:
            if last_done != "v":
                acc += r.vtq[2]
            last_done = "v"
        elif r.vtq:
            last_done = None
    sums = sums[-20:]
    return sum(sums) / len(sums) if sums else 0


RE_TAG_LEVEL = re.compile(r"^(?:info|warn|warning|debug|error|log|logger|root|main|time|date|train|training)$", re.I)


def _iter_stages(recs):
    """多阶段训练（先 prior 再 dual、先预训练再微调）：同一份日志里先后出现几组 “阶段名 update n/总数”。
    日志可能是续训追加的（阶段名重复出现），所以按阶段名第一次出现的先后排序，总数取最近一次看到的。
    两个阶段名交替得太频繁（G / D 各打一行之类）说明是并行计数器，不是先后阶段 → None。返回 [(阶段名, 总数)]。"""
    seq = []
    for r in recs:
        if r.it is None or not r.it_tot or not r.it_tag or RE_TAG_SKIP.search(r.it_tag) or RE_TAG_LEVEL.match(r.it_tag):
            continue
        k = (r.it_tag, r.it_tot)
        if not seq or seq[-1] != k:
            seq.append(k)
    if len(seq) < 2 or len(seq) > 9:
        return None
    order, last = [], {}
    for tag, tot in seq:
        if tag not in last:
            order.append(tag)
        last[tag] = tot
    if len(order) < 2 or len(order) > 4:
        return None
    return [(t, last[t]) for t in order]


def _run_tag(r):
    """步数前面的组名（"clean_20261214 step 400" 里的 clean_20261214）。没有像样的名字就是 ""。"""
    if r.it is None:
        return ""
    if r.it_tag:
        tag = r.it_tag
    else:
        m = RE_ITER_ONE.search(r.line)
        t = RE_TAG_BEFORE.search(r.line[:m.start(1)]) if m else None
        tag = t.group(1) if t else ""
        if not re.search(r"[_\-\d]", tag):         # 只认 full_2026 / arm-1 这种起过名的，普通单词（at step、global step）不算
            return ""
    return "" if RE_TAG_SKIP.search(tag) or RE_TAG_LEVEL.match(tag) else tag


def _seen_runs(head_recs, recs):
    """一个进程里依次跑几组实验（full → split → clean），每组步数都从头数：返回先后出现过的组名（最后一个正在跑），不是这种情况返回 []。
    换组名的同时步数变小才算；换下去的名字又回来，说明是交替打印的并行计数器（G / D），不算。"""
    seq = []                                       # [组名, 这组最后的步数]
    for r in recs:
        tag = _run_tag(r)
        if not tag:
            continue
        if seq and seq[-1][0] == tag:
            seq[-1][1] = r.it
            continue
        if any(t == tag for t, _ in seq) or (seq and r.it >= seq[-1][1]):
            return []
        seq.append([tag, r.it])
    if not seq:
        return []
    if len(seq) > 1:
        return [t for t, _ in seq]
    first = next((t for t in map(_run_tag, head_recs) if t), "")      # 日志很长、结尾只看得到最后一组时，和开头那组比
    return [first, seq[0][0]] if first and first != seq[0][0] else []


def analyze(head, tail, cmd="", cfg_text="", now=None, mtime=None, started=None, code_text="", env_text=""):
    """分析一个实验的日志。head 是日志开头一段，tail 是结尾一大段（可含 \\r 刷新的进度条）。
    总数优先级：日志自带 cur/total > 命令行 > 配置文件/框架产物 > 进程环境变量 > 日志开头参数 > 首次静态读入口代码（code_text 最后兜底）。
    返回字典：frac(0~1/None)、label(界面显示的进度说明)、eta_s、eta_src、stage、last_line、metrics、error、finished。"""
    import time as _t
    now = now or _t.time()
    lines = [x for x in _clean(tail).split("\n") if x.strip()]
    lines = lines[-4000:]
    out = {"frac": None, "label": "", "eta_s": None, "eta_src": None, "stage": "", "last_line": "", "metrics": {}, "error": "", "finished": False, "rate": None, "kind": None}
    if not lines:
        out["stage"] = "启动中（还没有日志输出）"
        return out
    out["last_line"] = lines[-1].strip()[-220:]
    recs = [parse_line(i, ln) for i, ln in enumerate(lines)]
    prog = [r for r in recs if _has_progress(r)]
    head_recs = [parse_line(i, ln) for i, ln in enumerate([x for x in _clean(head).split("\n") if x.strip()][:400])]
    totals = find_totals(cmd, cfg_text, env_text, _clean(head)[:20000])
    # 最后兜底：仅当上述所有来源都缺少 epoch 或 iter 总数时，才用纯本地规则从入口训练代码静态补全
    if code_text and ("epoch" not in totals or "iter" not in totals):
        code_totals = extract_code_totals(code_text, cmd)
        for k, v in code_totals.items():
            totals.setdefault(k, v)

    # ---- 指标
    for key, rx in (("psnr", RE_PSNR), ("ssim", RE_SSIM), ("loss", RE_LOSS)):
        for ln in reversed(lines[-200:]):
            m = rx.search(ln)
            if m:
                out["metrics"][key] = m.group(1)
                break

    # ---- 阶段 / 错误 / 结束
    tail_text = "\n".join(lines[-60:])
    em = None
    for ln in reversed(lines[-80:]):
        if RE_ERR.search(ln):
            em = ln.strip()[:200]
            break
    out["error"] = em or ""
    out["finished"] = bool(RE_DONE.search("\n".join(lines[-40:])))
    if not out["finished"] and is_eval_cmd(cmd):
        out["finished"] = bool(RE_EVAL_DONE.search("\n".join(lines[-8:])))
    out["interrupted"] = bool(RE_INTR.search("\n".join(lines[-40:])))
    if out["interrupted"] and is_eval_cmd(cmd):
        out["finished"] = False                   # 评测被人中断，不算跑完
    last_prog_i = prog[-1].i if prog else -1
    stage = ""
    for ln_i in range(len(lines) - 1, max(-1, len(lines) - 25), -1):
        if ln_i <= last_prog_i:
            break
        ln = lines[ln_i]
        if RE_SAVE.search(ln):
            stage = "保存模型"
            break
        if RE_VAL.search(ln):
            stage = "验证 / 测试中"
            break
    if not stage:
        stage = "训练中" if prog else ("加载数据 / 构建模型" if any(RE_INIT.search(x) for x in lines[-15:]) else "运行中（没认出进度）")
    out["stage"] = stage

    if not prog:
        return out

    # ---- 总数与模式
    epoch_tot = None
    for r in reversed(prog):
        if r.epoch_tot:
            epoch_tot = r.epoch_tot
            break
    if epoch_tot is None:
        epoch_tot = totals.get("epoch")
    it_tot = None
    for r in reversed(prog):
        if r.it_tot:
            it_tot = r.it_tot
            break
    it_declared = totals.get("iter")
    stop, stopped = find_stop(cmd), False          # 写明了提前停：以停的位置为终点；已经跑过了头说明不是这个意思，不用
    e_now = max((r.epoch for r in prog if r.epoch is not None), default=0)
    if epoch_tot and "epoch" in stop and e_now <= stop["epoch"] < epoch_tot:
        epoch_tot, stopped = stop["epoch"], True
    i_now = max((r.it for r in prog if r.it is not None), default=0)
    if (it_tot or it_declared) and "iter" in stop and i_now <= stop["iter"] < (it_tot or it_declared):
        it_tot, stopped = stop["iter"], True
    has_epoch = any(r.epoch is not None for r in prog)
    per_epoch = _inner_is_per_epoch(prog)
    # 轮内计数器：batch（mmcv 样式）一定是轮内；iter / tqdm 要看归零情况
    iter_global = False
    if any(r.it is not None for r in prog):
        if per_epoch is True:
            iter_global = False
        elif per_epoch is False:
            iter_global = True
        else:
            iter_global = (not has_epoch) or (it_declared is not None and it_tot == it_declared) or (it_tot is not None and not any(r.epoch_tot for r in prog) and it_tot > 5000) or (it_tot is None and it_declared is not None)
    # 0 起还是 1 起
    firsts = [r.epoch for r in head_recs if r.epoch is not None and not r.epoch_float][:3] or [r.epoch for r in prog if r.epoch is not None and not r.epoch_float][:3]
    base = 0 if (firsts and min(firsts) == 0) else 1
    seen_zero = any(r.epoch == 0 for r in prog if not r.epoch_float)
    if seen_zero:
        base = 0

    mode = None
    I_total = it_tot or it_declared
    if iter_global and I_total:
        mode = "iter"
    elif has_epoch and epoch_tot:
        mode = "epoch"
    elif iter_global is False and any(r.it is not None for r in prog) and not has_epoch and I_total:
        mode = "iter"
    elif any(r.tq for r in prog):
        # 防止把“单轮 tqdm 进度条”误当成总训练进度：如果进程已跑远超当前进度条耗时且条总数不等于声明总轮数/步数，拒绝当总进度
        last_tq = next((r.tq for r in reversed(prog) if r.tq), None)
        tq_tot = last_tq[1] if last_tq else 0
        tq_el = last_tq[2] if last_tq else 0
        matches_tot = bool((totals.get("epoch") and tq_tot in (totals["epoch"], totals["epoch"] + 1)) or (totals.get("iter") and tq_tot == totals["iter"]))
        if not matches_tot and started and (now - started) > max(600, tq_el * 2.5) and tq_el < 7200:
            mode = None
        else:
            mode = "bar"
    elif any(r.batch for r in prog):
        mode = "bar"

    # ---- 轮内计数器没有 epoch 总数时（RT-DETR 之类），进度条/batch 只是当前这一轮的，别当成整个训练
    if mode == "bar" and has_epoch and not epoch_tot:
        mode = None
    # ---- 日志里的当前 epoch 已经超过“总 epoch”：这个总数不是这次训练的（续训/改过配置），不用它
    if mode == "epoch" and epoch_tot and not any(r.epoch_tot for r in prog):
        mx = max((r.epoch for r in prog if r.epoch is not None and not r.epoch_float), default=0)
        if mx > epoch_tot + 1:
            epoch_tot = None
            mode = "iter" if (iter_global and I_total) else None
    # ---- 多阶段训练：把前面已经跑完的阶段算进总进度
    stages = None
    stage_off = {}
    if mode == "iter" and not has_epoch:
        stages = _iter_stages(head_recs + prog)
        if stages:
            acc = 0
            for tag, tot in stages:
                stage_off[tag] = acc
                acc += tot
            I_total = acc
        else:
            stage_off = {}
    seen = _seen_runs(head_recs, prog) if mode == "iter" and not has_epoch and not stages else []
    run = seen[-1] if seen else ""
    if run:
        prog = [r for r in prog if _run_tag(r) == run]         # 前面几组的步数和这组无关

    # ---- 逐行换算进度（带“向前沿用”：epoch 和 batch 分在不同行时也能拼起来）
    def walk(recs_):
        series = []
        eta_pts = []
        cur_e = cur_it = cur_inner = None
        cur_e_float = False
        for r in recs_:
            if r.epoch is not None:
                cur_e, cur_e_float = r.epoch, r.epoch_float
                if r.tq is None and r.batch is None and r.it is None:
                    cur_inner = None
            if r.it is not None:
                cur_it = r.it
            inner = None
            if r.batch:
                inner = r.batch[0] / r.batch[1]
            elif r.tq and (has_epoch or not iter_global) and not (mode == "iter"):
                inner = r.tq[0] / r.tq[1]
            elif r.it is not None and r.it_tot and not iter_global:
                inner = r.it / r.it_tot
            if inner is not None:
                cur_inner = inner
            f = None
            if stages:
                if r.it is not None and r.it_tag in stage_off:
                    f = (stage_off[r.it_tag] + r.it) / I_total
            elif mode == "iter" and cur_it is not None:
                f = cur_it / I_total
            elif mode == "epoch" and cur_e is not None:
                if cur_e_float:
                    f = cur_e / epoch_tot
                elif cur_inner is not None and (r.batch or r.tq or r.it is not None):
                    f = (cur_e - base + cur_inner) / epoch_tot
                else:
                    f = (cur_e - base + 1) / epoch_tot
            elif mode == "bar":
                if r.tq:
                    f = r.tq[0] / r.tq[1]
                elif r.batch:
                    f = r.batch[0] / r.batch[1]
            if f is not None:
                series.append((r, max(0.0, min(1.0, f))))
            if r.eta is not None and cur_inner is not None and cur_e is not None and (r.batch or r.tq or r.it_tot):
                eta_pts.append((cur_e, cur_inner, r.eta))
        return series, eta_pts, cur_e, cur_it, cur_e_float

    series, eta_pts, cur_e, cur_it, cur_e_float = walk(prog)
    if not series:
        # 认出了数字但算不出进度（缺总数）：给个说明
        lastr = prog[-1]
        bits = []
        if lastr.epoch is not None:
            bits.append("epoch %s" % (int(lastr.epoch) if not lastr.epoch_float else lastr.epoch))
        if lastr.it is not None:
            bits.append("iter %s" % format(lastr.it, ","))
        out["label"] = " · ".join(bits) + "（总数没识别到）" if bits else ""
        return out
    lastr, frac = series[-1]
    out["frac"] = frac
    out["kind"] = mode

    # ---- 说明文字
    if mode == "iter":
        cur = lastr.it if lastr.it is not None else cur_it
        if stages:
            cur = stage_off.get(lastr.it_tag, 0) + cur
            out["label"] = "iter %s / %s（阶段 %d/%d）" % (format(cur, ","), format(I_total, ","), [t for t, _ in stages].index(lastr.it_tag) + 1, len(stages))
        else:
            out["label"] = "iter %s / %s" % (format(cur, ","), format(I_total, ","))
            if run:
                out["label"] += "（%s）" % run
        if has_epoch and cur_e is not None:
            out["label"] += "（epoch %s）" % (int(cur_e) if not cur_e_float else cur_e)
    elif mode == "epoch":
        out["label"] = "epoch %s / %s" % (int(cur_e) if not cur_e_float else cur_e, epoch_tot)
    else:
        n, t = (lastr.tq[0], lastr.tq[1]) if lastr.tq else (lastr.batch[0], lastr.batch[1])
        if totals.get("epoch") and t in (totals["epoch"], totals["epoch"] + 1):          # 进度条的总数正好等于总 epoch：这是整个训练的进度条（DehazeFormer 一类）
            out["label"] = "epoch %s / %s" % (format(n, ","), format(t, ","))
        elif totals.get("iter") and t == totals["iter"]:
            out["label"] = "iter %s / %s" % (format(n, ","), format(t, ","))
        else:
            out["label"] = "进度条 %s / %s" % (format(n, ","), format(t, ","))

    # ---- 预计结束
    if run:                                        # 一个进程连跑几组：下面估的只是当前这组什么时候完，没跑的组只列名字
        out["run"], out["pending"] = run, runplan.pending(code_text, cmd, seen)
    eta = None
    src = None
    # a) 日志自带 eta（BasicSR / mmcv / MMagic 都有）
    for r in reversed(prog[-30:]):
        if stopped:                                # 日志自己的 eta 是按原来的总数算的
            break
        if r.eta is not None:
            eta = r.eta
            if mtime and r.i >= len(lines) - 12:
                eta = max(0, eta - max(0, now - mtime))
            src = "log"
            break
    if src == "log" and mode == "epoch" and epoch_tot and eta_pts and not cur_e_float:
        scope, ln = _eta_scope(eta_pts)
        if scope == "epoch":
            inner_now = eta_pts[-1][1]
            if ln is None or ln <= 0:
                ln = eta / max(0.03, 1 - inner_now)
            left_epochs = max(0, epoch_tot - (cur_e - base) - 1)
            eta = eta + left_epochs * ln
            src = "epoch-eta"
    # b) 日志时间戳算速度
    pts = [(r.ts, f) for r, f in series if r.ts is not None]
    rate = None
    if len(pts) >= 3:
        pts = pts[-400:]
        half = pts[len(pts) // 2:] if len(pts) >= 8 else pts
        dt = half[-1][0] - half[0][0]
        df = half[-1][1] - half[0][1]
        if dt >= 60 and df > 0:
            rate = df / dt
    if not rate:
        # 日志没有时间戳时，用行里的 “elapsed N s”（本次运行起算，重启会归零）算速度：取最后一段不归零的记录
        seg = []
        for r, f in reversed(series):
            if r.el is None:
                continue
            if seg and r.el > seg[-1][0]:
                break
            seg.append((r.el, f))
        if len(seg) >= 3:
            dt, df = seg[0][0] - seg[-1][0], seg[0][1] - seg[-1][1]
            if dt >= 60 and df > 0:
                rate = df / dt
    if rate and src in (None, "epoch-eta"):
        eta, src = (1 - frac) / rate, "rate"
    if rate:
        out["rate"] = rate
    if eta is None and mode == "epoch" and epoch_tot and not cur_e_float and lastr.tq and lastr.tq[3] is not None:
        el, rem = lastr.tq[2], lastr.tq[3]
        # 优先取最近多个已完成轮次的 tqdm 耗时中位数（避免单轮刚结束或刚开始时抖动）
        done_durs = [r.tq[2] for r in prog if r.tq and r.tq[0] == r.tq[1] and r.tq[2] > 0]
        val = _val_per_epoch(recs)                 # 训练条的耗时不含每轮的验证，要另外加上
        if done_durs:
            done_durs = sorted(done_durs[-20:])
            ln = done_durs[len(done_durs) // 2]
        else:
            ln = el + rem
        if ln > 0:
            if lastr.tq[0] >= lastr.tq[1]:
                left_epochs = max(0, epoch_tot - (cur_e - base) - 1)
                eta, src = left_epochs * (ln + val), "epoch-eta"
            else:
                left_epochs = max(0, epoch_tot - (cur_e - base) - 1)
                eta, src = rem + val + left_epochs * (ln + val), "epoch-eta"
    # c) tqdm 自带剩余时间（只在“只有进度条”时可靠）
    if eta is None and mode == "bar" and lastr.tq and lastr.tq[3] is not None:
        eta, src = lastr.tq[3], "log"
    # d) 从启动到现在的平均速度。续训时断点之前的进度不是这次跑出来的，要扣掉：日志开头第一条进度就是这次的起点
    #    （日志是接着旧文件追加的话看不出起点，由 trainprog 用现场观察到的速度纠正）
    if eta is None and started and not run:         # 启动到现在的时间里有前面几组的，不能算到这组头上
        first = walk([r for r in head_recs if _has_progress(r)])[0]
        f0 = first[0][1] if first and first[0][1] < frac else 0
        el = max(0, now - started)
        if el > 120 and frac - f0 > (0.02 if f0 < 0.02 else 0.005):
            if f0 < 0.02:
                f0 = 0
            eta, src = el * (1 - frac) / (frac - f0), "elapsed"
    if frac >= 0.995:
        eta, src = 0, src or "log"
    out["eta_s"] = None if eta is None else int(eta)
    out["eta_src"] = src
    return out


def guess_name(cmd, cwd=""):
    """从命令里猜一个实验名：优先 -opt xxx.yml / --config xxx.yaml / --exp_name，其次脚本名 + 目录名。"""
    import os
    c = cmd or ""
    for rx in (r"(?:^|\s)-opt[=\s]+(\S+)", r"--(?:exp[_-]?name|name|exp|experiment|run[_-]?name|tag)[=\s]+(\S+)", r"--(?:config|cfg|cfg[_-]?file|yaml|opt|option|conf)[=\s]+(\S+)", r"(?:^|\s)-c[=\s]+(\S+\.(?:ya?ml|json))"):
        m = re.search(rx, c)
        if m:
            v = m.group(1).strip("'\"")
            stem = os.path.splitext(os.path.basename(v.rstrip("/")))[0] if re.search(r"\.(?:ya?ml|json|py|cfg|toml)$", v) else os.path.basename(v.rstrip("/"))
            if stem and not stem.startswith("-"):
                return stem[:60]
    # 再看模型名、输出目录的最后一级（同一个脚本开好几个训练时，只有这里能区分）
    m = re.search(r"--model[_-]?name[=\s]+([^\s'\"]+)", c)
    if m and not m.group(1).startswith("-"):
        return os.path.basename(m.group(1).rstrip("/"))[:60]
    m = re.search(r"--(?:out|out(?:put)?[_-]?dir|save[_-]?dir|work[_-]?dir|exp[_-]?dir)[=\s]+([^\s'\"]+)", c)
    if m and not m.group(1).startswith("-"):
        stem = os.path.basename(m.group(1).rstrip("/"))
        if stem and not re.fullmatch(r"\.*|out(?:puts?)?|results?|runs?|logs?|exps?|experiments?|ckpts?|checkpoints?|weights?|models?|save[ds]?|work_dirs?|tmp", stem, re.I):
            return stem[:60]
    m = re.search(r"(\S+\.py)\b", c)
    script = os.path.splitext(os.path.basename(m.group(1)))[0] if m else "train"
    proj = os.path.basename((cwd or "").rstrip("/")) or ""
    return ("%s · %s" % (proj, script) if proj and proj != script else script)[:60]


def fmt_dur(sec):
    sec = int(max(0, sec))
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return "%d天%d小时" % (d, h)
    if h:
        return "%d小时%d分" % (h, m)
    return "%d分钟" % max(1, m)
