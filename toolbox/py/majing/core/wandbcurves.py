# -*- coding: utf-8 -*-
"""训练曲线：找出主机上的 W&B 本地记录，把一次训练里记下的全部数值读出来。只读；解析在本机做，不占训练机的算力。
文件格式的底层（分块、protobuf 字段）复用 wandbprogress；那边只关心进度计数，这里要全部指标。"""
import base64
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
    __slots__ = ("at", "val", "bad", "bad_step")

    def __init__(self):
        self.at, self.val, self.bad, self.bad_step = [], [], 0, None


class Curves:
    """一次训练的全部数值。at 是第几行记录，步数和时间按行存一份，各指标共用。"""

    def __init__(self):
        self.offset, self.size, self.chunk = 0, 0, _CHUNK
        self.name, self.start, self.finished, self.broken = "", 0, False, ""
        self.steps, self.times, self.series = [], [], {}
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
            elif field == 18:
                self.finished = True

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
                if s.bad_step is None:
                    s.bad_step = self.steps[at]

    def view(self, points=500, only=None):
        """给界面画的数据：点太多时每一小段留最低和最高两个点，尖峰不会被抹掉。"""
        out = []
        for key, s in self.series.items():
            if only is not None and key != only:
                continue
            idx = _thin(s.val, points)
            out.append({"key": key, "x": [_short(self.steps[s.at[i]]) for i in idx], "t": [_short(self.times[s.at[i]], 7) for i in idx], "y": [_short(s.val[i]) for i in idx],
                        "n": len(s.val), "min": _short(min(s.val)) if s.val else None, "max": _short(max(s.val)) if s.val else None,
                        "bad": s.bad, "bad_step": None if s.bad_step is None else _short(s.bad_step)})
        return out


def _short(v, digits=6):
    if not math.isfinite(v):
        return None                                               # JSON 里没有 NaN
    if v == int(v) and abs(v) < 1e15:
        return int(v)
    return float("%.*g" % (digits, v))


def _thin(val, points):
    n = len(val)
    if n <= points:
        return range(n)
    half, keep = max(2, points // 2), {0, n - 1}
    for b in range(half):
        lo, hi = b * n // half, (b + 1) * n // half
        part = val[lo:hi]
        keep.add(lo + part.index(min(part)))
        keep.add(lo + part.index(max(part)))
    return sorted(keep)


# ------------------------------------------------------------------ 从主机上取
_RUNS = {}                                 # (alias, 文件) -> Curves，最近看的在后面
_LOCK = threading.Lock()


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
    try:
        c = sshhosts.exec_client(alias)
        kind = sshhosts.detect_os(c)
        if kind == "Linux":
            args = ["=" + p.rsplit("/", 1)[0] for p in known] + [root.rstrip("/") or "/"] * bool(root.strip("/"))
            code, out, err = sshhosts._run(c, "sh -c %s curves %s" % (shlex.quote(_LIST), shlex.join(args)), 60)
            stamp, _, rest = out.partition("\n")
            if code or not stamp.strip().isdigit():
                return {"ok": False, "error": (err or "没读到训练记录").strip()[:200]}
            runs = []
            for ln in rest.splitlines():
                p = ln.split("\t")
                if len(p) == 4 and p[0].isdigit() and p[1].isdigit():
                    runs.append(_entry(p[2], int(p[0]), int(p[1]), int(stamp), _unzip(p[3])))
        else:
            runs = _list_sftp(alias, root)
        return {"ok": True, "runs": [r for r in runs if r]}
    except Exception as e:                                        # noqa: BLE001
        sshhosts.drop_exec(alias)
        return {"ok": False, "error": str(e)[:200] or "没读到训练记录"}


def _list_sftp(alias, root):
    """Windows、macOS：没有 GNU 那套命令，只在打开的文件夹往下三层里找。"""
    import stat
    found, todo, looked = [], [(root.rstrip("/"), 0)] if root else [], 0
    with sshhosts._lease(alias) as (_c, s):
        while todo and looked < 300:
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


def read_run(alias, path, rev="", points=500, only=None, budget=2.0):
    """读一条记录的全部数值。大文件分几次读：每次最多花 budget 秒，more=True 就接着再调。rev 没变只回 same。"""
    if not _RUN.fullmatch((path.rsplit("/", 2) + ["", ""])[1]) or not path.endswith(".wandb"):
        return {"ok": False, "error": "不是训练记录"}
    with _LOCK:
        run = _RUNS.pop((alias, path), None) or Curves()
        _RUNS[alias, path] = run
        while len(_RUNS) > _KEEP:
            del _RUNS[next(iter(_RUNS))]
    try:
        with run.lock:
            t0, more = time.monotonic(), False
            while not run.broken:
                size, raw = _fetch(alias, path, run.offset, run.chunk)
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
            now = "%d:%d:%d" % (run.offset, run.finished, bool(run.broken))
            base = {"ok": True, "rev": now, "more": more and not run.broken, "got": run.offset, "size": run.size, "finished": run.finished, "name": run.name, "note": run.broken,
                    "step": _short(run.steps[-1]) if run.steps else None}
            if rev == now and only is None:
                return {**base, "same": True}
            return {**base, "series": run.view(max(50, min(int(points), 5000)), only)}
    except FileNotFoundError as e:
        return {"ok": False, "error": str(e) if str(e).startswith("这条") else "这条训练记录已经不在了"}
    except Exception as e:                                        # noqa: BLE001
        sshhosts.drop_exec(alias)
        return {"ok": False, "error": str(e)[:200] or "读取失败"}
