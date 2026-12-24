# -*- coding: utf-8 -*-
"""训练曲线：找出主机上的 W&B 本地记录，把一次训练里记下的全部数值读出来。只读；解析在本机做，不占训练机的算力。
文件格式的底层（分块、protobuf 字段）复用 wandbprogress；那边只关心进度计数，这里要全部指标。"""
import base64
import fnmatch
import io
import json
import math
import re
import shlex
import struct
import threading
import time
import zlib

from majing.core import sshhosts
from majing.core.wandbprogress import _HEADER, _RUN, _fields, _frames

_CHUNK = 4 * 1024 * 1024
_MAX_CHUNK = 32 * 1024 * 1024
_KEEP = 6                                  # 内存里最多留几条记录
MAX_RUNS = 80
RAW = 1000                                 # 不超过这么多点就全画，超过才分段（和 W&B 一样）
LIVE = 600                                 # 文件这么多秒内写过、又没有结束标记，就算还在跑（离线模式一两分钟才落一次盘）

# $1… = 要找的文件夹；以 = 开头的是已经知道的记录目录。每条输出：大小、修改时间、路径、文件开头一小段（里面有名字）
_LIST = r"""
date +%s
{
for r in "$@"; do
  case "$r" in
    =*) printf '%s\n' "${r#=}" ;;
    *) [ -d "$r" ] && timeout 15 find "$r" -maxdepth 6 -type d \( -name '.?*' -o -name node_modules -o -name site-packages -o -name envs -o -name pkgs \) -prune -o -type d -name wandb -print 2>/dev/null ;;
  esac
done
} | sort -u | while IFS= read -r d; do
  for f in "$d"/run-*/run-*.wandb "$d"/offline-run-*/run-*.wandb; do [ -s "$f" ] && stat -Lc '%Y %s %n' -- "$f"; done
done 2>/dev/null | sort -rn | awk '!s[$0]++' | head -n __MAX__ | while read -r m s f; do
  printf '%s\t%s\t%s\t' "$s" "$m" "$f"; head -c 16384 -- "$f" | gzip -1 | base64 -w0; printf '\n'
done
exit 0
""".replace("__MAX__", str(MAX_RUNS))

# Windows：同样的输出。走 SFTP 一层层翻，几百个文件夹要一分钟；在对方机器上找快得多。不进系统目录和联接（重定向的文件夹会绕圈）。
# 放数据集的文件夹动辄上百万个文件，在机械盘上光列一遍就要好几分钟（GetDirectories 和 EnumerateDirectories 都会闷头列完，中途停不下来）。
# 所以逐条看：一个文件夹看过 3000 项就不看了，每条都查时间，到 8 秒就交出已经找到的，最后多一行 CUT
_LIST_WIN = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$w=[Diagnostics.Stopwatch]::StartNew()
[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$q=New-Object Collections.Queue;$d=@(__KNOWN__)
foreach($r in @(__ROOT__)){$q.Enqueue(@($r,0))}
:all while($q.Count){$p,$n=$q.Dequeue();$i=0
foreach($x in ([IO.DirectoryInfo]$p).EnumerateFileSystemInfos()){
if($w.ElapsedMilliseconds -gt 8000){$cut=1;break all}
if(++$i -gt 3000){break}
if(($x.Attributes -band 1040) -ne 16){continue}
if($x.Name -eq 'wandb'){$d+=$x.FullName}
elseif($n -lt 5 -and $x.Name -notmatch '^([.$]|(node_modules|site-packages|envs|pkgs|AppData|Windows|ProgramData|Program Files.*)$)'){$q.Enqueue(@($x.FullName,($n+1)))}}}
$d|select -Unique|%{Get-ChildItem -LiteralPath $_ -Directory -Filter '*run-*'}|%{Get-ChildItem -LiteralPath $_.FullName -File -Filter 'run-*.wandb'}|?{$_.Length}|sort LastWriteTimeUtc -Descending|select -First __MAX__|%{
$f=[IO.File]::Open($_.FullName,'Open','Read','ReadWrite');$b=New-Object byte[] 16384;$n=$f.Read($b,0,16384);$f.Close()
$o=New-Object IO.MemoryStream;$z=New-Object IO.Compression.GZipStream($o,[IO.Compression.CompressionMode]::Compress);$z.Write($b,0,$n);$z.Close()
"$($_.Length)`t$(([DateTimeOffset]$_.LastWriteTimeUtc).ToUnixTimeSeconds())`t$($_.FullName)`t$([Convert]::ToBase64String($o.ToArray()))"}
if($cut){'CUT'}
""".replace("__MAX__", str(MAX_RUNS))

_READ = r"""
stat -Lc %s -- "$1" || exit 3
dd if="$1" bs=65536 iflag=skip_bytes,count_bytes skip="$2" count="$3" status=none 2>/dev/null | gzip -1 | base64 -w0
"""


def _number(raw):
    """JSON 里的一个数；不是数返回 None。NaN、Infinity 也要（损失炸了得让人看见）。"""
    try:
        return float(raw)
    except ValueError:
        return None


def _flat(key, value, out, depth=0):
    """指标本身是个字典（嵌套记录）时摊平成 a.b；图片、直方图之类带 _type 的不是数值，跳过。"""
    if isinstance(value, dict):
        if "_type" not in value and depth < 4:
            for k, v in value.items():
                _flat("%s.%s" % (key, k), v, out, depth + 1)
    elif type(value) in (int, float):
        out.append((key, float(value)))


class Series:
    __slots__ = ("at", "val", "bad", "bad_at")

    def __init__(self):
        self.at, self.val, self.bad, self.bad_at = [], [], 0, None


class Curves:
    """一次训练的全部数值。at 是第几行记录，步数和时间按行存一份，各指标共用。"""

    def __init__(self):
        self.offset, self.size, self.chunk = 0, 0, _CHUNK
        self.name, self.start, self.finished, self.code, self.broken = "", 0, False, 0, ""
        self.steps, self.times, self.walls, self.series = [], [], [], {}
        self.defs = []                                            # 训练代码里 define_metric 的设置：(名字, 是不是通配, 横轴名, 横轴序号)
        self.first_ts = None
        self.lock = threading.Lock()

    def feed(self, raw, base):
        """接着上次的位置解析一段原始内容，停在最后一条完整的记录后面。"""
        if base == 0:
            if len(raw) < len(_HEADER):
                return
            if not raw.startswith(_HEADER):
                raise ValueError("不是 W&B 记录文件")
            self.offset = len(_HEADER)
        try:
            for end, record in _frames(io.BytesIO(raw), self.offset, base):
                self._record(record)
                self.offset = end
        except (ValueError, IndexError, struct.error):
            self.broken = "记录文件从中间坏了，只能显示坏掉之前的部分"       # 训练机断电、磁盘满时会这样

    def _record(self, record):
        for field, body in _fields(record):
            if field == 2:
                self._history(body)
            elif field == 17:
                for tag, data in _fields(body):
                    if tag == 8:
                        self.name = data.decode("utf-8", "replace")[:160]
                    elif tag == 17:
                        self.start = dict(_fields(data)).get(1, 0)
            elif field == 12:
                self._define(body)
            elif field == 18:
                self.finished, self.code = True, dict(_fields(body)).get(1, 0)

    def _define(self, body):
        d = dict(_fields(body))
        name, glob = d.get(1, b""), d.get(2, b"")
        text = lambda b: b.decode("utf-8", "replace").replace("\\.", ".") if isinstance(b, bytes) else ""   # noqa: E731
        self.defs.append((text(glob or name), bool(glob), text(d.get(4, b"")), d.get(5, 0)))

    def axis_of(self, key):
        """这个指标默认按什么画：训练代码指定过就用它（一般是 epoch），没指定就是步数。"""
        for pick in (False, True):                                # 写明名字的优先，其次才是 train/* 这种通配
            for name, glob, step, index in self.defs:
                if glob is pick and (fnmatch.fnmatchcase(key, name) if glob else key == name):
                    if not step and isinstance(index, int) and 0 < index <= len(self.defs):
                        step = self.defs[index - 1][0]
                    if step and step != key and step in self.series:
                        return step
        return "step"

    def axes(self):
        """能当横轴的指标：名字像计数器，而且一直没往回走。"""
        return [k for k, s in self.series.items() if _COUNTER.search(k) and "best" not in k.lower() and len(s.val) > 1 and s.val[0] < s.val[-1] and all(a <= b for a, b in zip(s.val, s.val[1:]))]

    def _xs(self, axis):
        """每一行记录在这个横轴上的位置。横轴是某个指标时，没记它的行沿用上一次的值。"""
        if axis == "time":
            return self.times
        if axis == "wall":
            return self.walls
        s = self.series.get(axis)
        if s is None:
            return self.steps
        out, last, j = [], math.nan, 0
        for at in range(len(self.steps)):
            if j < len(s.at) and s.at[j] == at:
                last = s.val[j]
                j += 1
            out.append(last)
        return out

    def _history(self, body):
        row, step = [], None
        for tag, item in _fields(body):
            if tag == 2:
                step = dict(_fields(item)).get(1, step)
            if tag != 1:
                continue
            key, nested, value = b"", [], None
            for f, data in _fields(item):
                if f == 1:
                    key = data
                elif f == 2:
                    nested.append(data)
                elif f in (8, 16):
                    if data[:1] == b"{":
                        value = data
                    else:
                        value = _number(data)
                elif f == 5:
                    value = float(data >> 1 ^ -(data & 1))
                elif f == 6:
                    value = struct.unpack("<d", data)[0]
            if value is None:
                continue
            name = (b".".join(nested) if nested else key).decode("utf-8", "replace")
            if isinstance(value, bytes):
                if b"_type" not in value[:200]:
                    try:
                        _flat(name, json.loads(value), row)
                    except ValueError:
                        pass
            else:
                row.append((name, value))
        meta = {k: v for k, v in row if k[:1] == "_"}
        at = len(self.steps)
        ts, run = meta.get("_timestamp"), meta.get("_runtime")
        if ts is not None and self.first_ts is None:
            self.first_ts = ts - (run or 0)
        self.steps.append(meta.get("_step", step if step is not None else at))
        self.walls.append(ts if ts is not None else math.nan)
        self.times.append(run if run is not None else ts - self.first_ts if ts is not None else math.nan)
        for key, value in row:
            if key[:1] == "_":
                continue
            s = self.series.get(key) or self.series.setdefault(key, Series())
            if math.isfinite(value):
                s.at.append(at)
                s.val.append(value)
            else:
                s.bad += 1
                if s.bad_at is None:
                    s.bad_at = at

    def view(self, axis="auto", points=300, only=None, lo=None, hi=None):
        """给界面画的数据，取点方式照 W&B 的 full fidelity：横轴均分成小段，线画每段最后一个值，每段的最低最高另给，画成浅色带。
        lo、hi = 放大看的那一段横轴，只在这一段里重新分段，放得够大就是每个点都画。"""
        out, cache = [], {}
        for key, s in self.series.items():
            if only is not None and key != only:
                continue
            ax = self.axis_of(key) if axis == "auto" else axis
            if ax == key or (ax not in ("step", "time", "wall") and ax not in self.series):
                ax = "step"                                       # epoch 自己按 epoch 画没有意义
            xs = cache.get(ax)
            if xs is None:
                xs = cache[ax] = self._xs(ax)
            item = {"key": key, "axis": ax, "n": len(s.val), "min": _short(min(s.val)) if s.val else None, "max": _short(max(s.val)) if s.val else None,
                    "bad": s.bad, "bad_step": None if s.bad_at is None else _short(self.steps[s.bad_at])}
            item.update(_buckets([xs[a] for a in s.at], s.val, points, lo, hi, 13 if ax == "wall" else 7))
            out.append(item)
        return out


def _short(v, digits=6):
    if not math.isfinite(v):
        return None                                               # JSON 里没有 NaN
    if v == int(v) and abs(v) < 1e15:
        return int(v)
    return float("%.*g" % (digits, v))


def _buckets(xs, ys, points, lo=None, hi=None, digits=7):
    pts = [(x, y) for x, y in zip(xs, ys) if x == x]              # 去掉没有横坐标的
    if any(a[0] > b[0] for a, b in zip(pts, pts[1:])):
        pts.sort(key=lambda p: p[0])                              # 续训会让步数往回跳
    if lo is not None and hi is not None:
        first, last = 0, len(pts)
        while first < last and pts[first][0] < lo:
            first += 1
        while last > first and pts[last - 1][0] > hi:
            last -= 1
        pts = pts[max(0, first - 1):last + 1]                     # 两头各多带一个点，线才能连到边上
    if len(pts) <= RAW:
        return {"x": [_short(p[0], digits) for p in pts], "y": [_short(p[1]) for p in pts]}
    x0, width = pts[0][0], (pts[-1][0] - pts[0][0]) / points or 1
    out, now = [], None
    for x, y in pts:
        b = min(points - 1, int((x - x0) / width))
        if b != now:
            out.append([x, y, y, y])
            now = b
        else:
            t = out[-1]
            t[0], t[1] = x, y
            if y < t[2]:
                t[2] = y
            elif y > t[3]:
                t[3] = y
    return {"x": [_short(t[0], digits) for t in out], "y": [_short(t[1]) for t in out], "lo": [_short(t[2]) for t in out], "hi": [_short(t[3]) for t in out]}


# ------------------------------------------------------------------ 从主机上取
_RUNS = {}                                 # (alias, 文件) -> Curves，最近看的在后面
_LOCK = threading.Lock()
_COUNTER = re.compile(r"(^|[/_.])(global_step|epoch|iter|iteration|step|update|sample|token)s?$", re.I)


def _entry(path, size, mtime, now, head):
    folder = path.rsplit("/", 1)[0]
    m = _RUN.fullmatch(folder.rsplit("/", 1)[1])
    if not m:
        return None
    c = Curves()
    try:
        c.feed(head, 0)
    except Exception:                                             # noqa: BLE001 （开头这段切断在半条记录上很正常）
        pass
    t = re.search(r"run-(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)(\d\d)-", path)
    parts = folder.split("/")
    exp = parts[-3] if len(parts) > 2 and parts[-2] == "wandb" else ""
    if exp == "wandb" and len(parts) > 3:
        exp = parts[-4]
    return {"path": path, "id": m[1], "name": c.name or exp or m[1], "dir": "/".join(parts[:-2]), "started": "%s-%s-%s %s:%s" % t.groups()[:5] if t else "",
            "mtime": mtime, "size": size, "live": now - mtime < LIVE}


def list_runs(alias, root="", known=()):
    """这台主机上的训练记录，最近写过的在前。root = 文件栏打开的文件夹；known = 正在跑的训练对应的记录目录。"""
    def go():
        c = sshhosts.exec_client(alias)
        kind, win = sshhosts.detect_os(c), False
        if kind == "Linux" or kind == "Windows" or kind.upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            win = kind != "Linux"
            args = ["=" + p.rsplit("/", 1)[0] for p in known] + [root.rstrip("/") or "/"] * bool(root.strip("/"))
            code, out, err = sshhosts._run(c, _win_list([a[1:] for a in args if a[:1] == "="], [a for a in args if a[:1] != "="]) if win
                                           else "sh -c %s curves %s" % (shlex.quote(_LIST), shlex.join(args)), 60)
            stamp, _, rest = out.partition("\n")
            if code or not stamp.strip().isdigit():
                return {"ok": False, "error": (err or "没读到训练记录").strip()[:200]}
            runs, cut = [], rest.rstrip().endswith("\nCUT") or rest.strip() == "CUT"
            for ln in rest.splitlines():
                p = ln.split("\t")
                if len(p) == 4 and p[0].isdigit() and p[1].isdigit():
                    runs.append(_entry("/" + p[2].replace("\\", "/") if win else p[2], int(p[0]), int(p[1]), int(stamp), _unzip(p[3])))
        else:
            runs, cut = _list_sftp(alias, root), False
        return {"ok": True, "runs": [r for r in runs if r], "cut": cut}
    try:
        return sshhosts.steady(alias, go)
    except Exception as e:                                        # noqa: BLE001
        sshhosts.drop_exec(alias, soft=True)
        return {"ok": False, "error": sshhosts.err_text(e, "没读到训练记录")}


def _win_list(known, roots):
    """/C:/a 这种写法换成 C:\\a，放进脚本里。"""
    def q(paths):
        return ",".join("'%s'" % (p.lstrip("/").replace("/", "\\") + ("\\" if p.count("/") < 2 else "")).replace("'", "''") for p in paths if re.match(r"/?[A-Za-z]:", p))
    ps = _LIST_WIN.replace("__KNOWN__", q(known)).replace("__ROOT__", q(roots))
    return "powershell -NoProfile -NonInteractive -EncodedCommand " + base64.b64encode(ps.encode("utf-16-le")).decode()


def _list_sftp(alias, root):
    """macOS：没有 GNU 那套命令，只在打开的文件夹往下三层里找，最多找 8 秒。"""
    import stat
    t0 = time.monotonic()
    found, todo, looked = [], [(root.rstrip("/"), 0)] if root else [], 0
    with sshhosts._lease(alias) as (_c, s):
        while todo and looked < 300 and time.monotonic() - t0 < 8:
            d, depth = todo.pop(0)
            looked += 1
            try:
                items = s.listdir_attr(d or "/")
            except OSError:
                continue
            dirs = [i.filename for i in items if stat.S_ISDIR(i.st_mode or 0)]
            if d.rsplit("/", 1)[-1] == "wandb":
                for name in dirs:
                    m = _RUN.fullmatch(name)
                    if m:
                        f = "%s/%s/run-%s.wandb" % (d, name, m[1])
                        try:
                            st = s.stat(f)
                            found.append((int(st.st_mtime or 0), int(st.st_size or 0), f))
                        except OSError:
                            pass
            if depth < 3:
                todo += [("%s/%s" % (d, n), depth + 1) for n in dirs if n[:1] != "." and not _RUN.fullmatch(n) and n not in ("node_modules", "site-packages", "envs", "pkgs", "$RECYCLE.BIN")]
        runs = []
        for mtime, size, f in sorted(found, reverse=True)[:MAX_RUNS]:
            with s.open(f, "rb") as h:
                runs.append(_entry(f, size, mtime, time.time(), h.read(16384)))
    return runs


def _unzip(text):
    if not text.strip():
        return b""
    z = zlib.decompressobj(wbits=31)
    return z.decompress(base64.b64decode(text), _MAX_CHUNK + 1)


def _fetch(alias, path, offset, count):
    """从 offset 起取一段，返回 (文件现在多大, 内容)。"""
    c = sshhosts.exec_client(alias)
    if sshhosts.detect_os(c) == "Linux":
        code, out, _ = sshhosts._run(c, "sh -c %s curves %s" % (shlex.quote(_READ), shlex.join((path, str(offset), str(count)))), 90)
        size, _, data = out.partition("\n")
        if code == 3 or not size.strip().isdigit():
            raise FileNotFoundError("这条训练记录已经不在了")
        return int(size), _unzip(data)
    with sshhosts._lease(alias) as (_c, s):
        size = s.stat(path).st_size or 0
        end = min(size, offset + count)
        if end <= offset:
            return size, b""
        with s.open(path, "rb") as f:
            return size, b"".join(f.readv([(o, min(32768, end - o)) for o in range(offset, end, 32768)]))


def _state(run):
    """和 W&B 一样分：有结束标记看退出码；没有结束标记的由界面按还在不在写判断是在跑还是中断了。"""
    return ("failed" if run.code else "finished") if run.finished else ""


def read_run(alias, path, rev="", view=None, budget=2.0):
    """读一条记录的全部数值。大文件分几次读：每次最多花 budget 秒，more=True 就接着再调。rev 没变只回 same。
    view = {axis 横轴, points 分多少段, only 只要哪个指标, lo/hi 放大的范围, cached 只用已经读到的、不去主机上看有没有新的}。"""
    if not _RUN.fullmatch((path.rsplit("/", 2) + ["", ""])[1]) or not path.endswith(".wandb"):
        return {"ok": False, "error": "不是训练记录"}
    view = view or {}
    only, axis = view.get("only"), view.get("axis") or "auto"
    with _LOCK:
        run = _RUNS.pop((alias, path), None) or Curves()
        _RUNS[alias, path] = run
        while len(_RUNS) > _KEEP:
            del _RUNS[next(iter(_RUNS))]
    try:
        with run.lock:
            t0, more = time.monotonic(), False
            while not run.broken and not (view.get("cached") and run.offset):
                size, raw = sshhosts.steady(alias, lambda: _fetch(alias, path, run.offset, run.chunk))
                if size < run.offset:                             # 文件被重新写过：从头来
                    lock = run.lock
                    run.__init__()
                    run.lock = lock
                    continue
                before, run.size = run.offset, size
                run.feed(raw, before)
                more = before + len(raw) < size
                if not more:
                    break
                run.chunk = min(run.chunk * 2, _MAX_CHUNK) if run.offset == before else _CHUNK      # 一条记录比一段还长
                if run.offset == before and len(raw) >= _MAX_CHUNK:
                    run.broken = "有一条记录太大，后面的没有读"
                if time.monotonic() - t0 >= budget:
                    break
            now = "%d:%d:%d:%s" % (run.offset, run.finished, bool(run.broken), axis)
            base = {"ok": True, "rev": now, "more": more and not run.broken, "got": run.offset, "size": run.size, "finished": run.finished, "state": _state(run), "name": run.name, "note": run.broken,
                    "step": _short(run.steps[-1]) if run.steps else None}
            if rev == now and only is None:
                return {**base, "same": True}
            points = max(50, min(int(view.get("points") or 300), 3000))
            return {**base, "axes": run.axes(), "series": run.view(axis, points, only, view.get("lo"), view.get("hi"))}
    except FileNotFoundError as e:
        return {"ok": False, "error": str(e) if str(e).startswith("这条") else "这条训练记录已经不在了"}
    except Exception as e:                                        # noqa: BLE001
        sshhosts.drop_exec(alias, soft=True)
        return {"ok": False, "error": sshhosts.err_text(e, "读取失败")}
