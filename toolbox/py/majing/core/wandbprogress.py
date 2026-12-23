"""Read training counters from local W&B files on an SSH host.

The frame layout follows W&B's v0 datastore. The protobuf reader only extracts
configuration, scalar history, summary, and run exit records.
"""

import base64
from collections import deque
from contextlib import suppress
import io
import json
import math
from pathlib import PurePosixPath
import re
import shlex
import struct
import time
import zlib

import yaml

from . import logprog

_HEADER = b":W&B\xe1\xbe\x00"
_BLOCK = 32768
_RECORD = struct.Struct("<IHB")
_MAX_FRAME = 16 * 1024 * 1024
_MAX_VALUE_FILE = 2 * 1024 * 1024
_READ_SIZE = 4 * 1024 * 1024

_COUNTERS = (
    ("step",
     ("trainer/global_step", "train/global_step", "global_step", "train/iteration", "iteration", "train/step", "step", "iter", "train/iter"),
     ("max_steps", "max_step", "total_steps", "total_step", "max_train_steps", "num_train_steps", "num_steps", "num_step",
      "total_iters", "total_iter", "max_iters", "max_iter", "num_iters", "num_iter", "n_iters", "n_iter", "train_iters", "train_steps")),
    ("epoch",
     ("epoch", "train/epoch", "trainer/epoch", "train/epoch_completed"),
     ("max_epochs", "max_epoch", "epochs", "num_train_epochs", "total_epochs", "total_epoch",
      "num_epochs", "num_epoch", "n_epochs", "n_epoch", "train_epochs", "train_epoch", "nepochs", "epoches")),
)
_PROGRESS_KEYS = ("progress", "train/progress", "trainer/progress")
_METRICS = frozenset(name for _, names, _ in _COUNTERS for name in names)
_TOTALS = frozenset(name for _, _, names in _COUNTERS for name in names)
_SUMMARY_KEYS = _METRICS | _TOTALS | frozenset(_PROGRESS_KEYS)
_HISTORY_KEYS = _SUMMARY_KEYS | {"_timestamp", "_runtime"}
_WINDOW = 600
_RUN = re.compile(r"(?:offline-)?run-\d{8}_\d{6}-([A-Za-z0-9_-]+)$")
_TRAIN_COMMAND = re.compile(r"(?<![a-z0-9])(?:train(?:ing)?|finetun(?:e|ing)|torchrun|deepspeed|(?:max[_-])?epochs)(?![a-z0-9])", re.I)


def _varint(data, start):
    value = 0
    for shift in range(0, 70, 7):
        item = data[start]
        start += 1
        value |= (item & 127) << shift
        if item < 128:
            return value, start
    raise ValueError("invalid varint")


def _fields(data):
    offset = 0
    while offset < len(data):
        tag, offset = _varint(data, offset)
        number, wire = divmod(tag, 8)
        if not number:
            raise ValueError("invalid field number")
        if wire == 0:
            value, offset = _varint(data, offset)
        else:
            if wire == 2:
                length, offset = _varint(data, offset)
            elif wire in (1, 5):
                length = 8 if wire == 1 else 4
            else:
                raise ValueError("unsupported protobuf field")
            end = offset + length
            if end > len(data):
                raise ValueError("truncated field")
            value, offset = data[offset:end], end
        yield number, value


def _frames(stream, offset, base=0):
    """Read W&B v0 blocks, keeping the last complete offset as the writer appends."""
    stream.seek(offset - base)
    partial = None
    while True:
        remaining = _BLOCK - (base + stream.tell()) % _BLOCK
        if remaining < _RECORD.size:
            if len(stream.read(remaining)) != remaining:
                return
            remaining = _BLOCK
        header = stream.read(_RECORD.size)
        if len(header) < _RECORD.size:
            return
        crc, size, kind = _RECORD.unpack(header)
        if (crc, size, kind) == (0, 0, 0):
            return
        if size > remaining - _RECORD.size or kind not in (1, 2, 3, 4):
            raise ValueError("W&B 数据块格式无效")
        data = stream.read(size)
        if len(data) != size:
            return
        if zlib.crc32(data, zlib.crc32(bytes([kind]))) != crc:
            raise ValueError("W&B 数据块校验失败")
        if kind == 1 and partial is None:
            yield base + stream.tell(), data
        elif kind == 2 and partial is None:
            # The writer can fit just the FIRST header at the end of a block.
            partial = bytearray(data)
        elif kind in (3, 4) and partial is not None:
            partial.extend(data)
            if len(partial) > _MAX_FRAME:
                raise ValueError("W&B 单条数据过大")
            if kind == 4:
                yield base + stream.tell(), bytes(partial)
                partial = None
        else:
            raise ValueError("W&B 分段顺序无效")


def _item(body, wanted):
    keys = []
    key, encoding, payload = "", 0, None
    for field, data in _fields(body):
        if field == 1:
            key = data.decode("utf-8")
        elif field == 2:
            keys.append(data.decode("utf-8"))
        elif field in (4, 5, 6, 7, 8, 16):
            encoding, payload = field, data
    if keys:
        key = "/".join(keys)
    if key not in wanted:
        return None
    if encoding == 4:
        return key, bool(payload)
    if encoding == 5:
        return key, payload >> 1 ^ -(payload & 1)
    if encoding == 6:
        return key, struct.unpack("<d", payload)[0]
    if encoding == 7:
        return key, payload.decode("utf-8")
    if encoding in (8, 16):
        with suppress(ValueError):
            return key, json.loads(payload)
        return key, payload.decode("utf-8", "replace")
    return key, None


def _values(record, destination, keys):
    for field, body in _fields(record):
        if field in (1, 2):
            item = _item(body, keys)
            if item:
                key, value = item
                if field == 2:
                    destination.pop(key, None)
                else:
                    destination[key] = value


def _numeric(value):
    return type(value) in (int, float) and abs(value) <= 1e300 and math.isfinite(value)


def _read_config(raw):
    with suppress(ValueError, yaml.YAMLError):
        if len(raw) <= _MAX_VALUE_FILE:
            data = yaml.safe_load(raw)
            if isinstance(data, dict):
                return {key: item.get("value", item) if isinstance(item, dict) else item
                        for key, item in data.items() if key in _TOTALS}
    return {}

def _counter(values, config):
    reported = None
    for unit, metrics, totals in _COUNTERS:
        metric = next((key for key in metrics if _numeric(values.get(key)) and values[key] >= 0), None)
        if metric is None:
            continue
        current = values[metric]
        total = next((config[key] for key in totals if _numeric(config.get(key)) and config[key] > 0), None)
        if total is not None and current <= total:
            return metric, unit, current, total
        if reported is None:
            reported = metric, unit, current, None
    return reported


class Run:
    def __init__(self):
        self.offset = len(_HEADER)
        self.size = None
        self.pending = False
        self.read_size = _READ_SIZE
        self.config = {}
        self.summary = {}
        self.counters = {}
        self.reported_totals = {}
        self.samples = {}
        self.observed = deque(maxlen=256)
        self.observed_counter = None
        self.name = ""
        self.start = 0
        self.finished = False
        self.stop = {}                     # 命令行里写明的提前停止位置
        self.yaml_version = None
        self.yaml_config = {}

    def consume(self, record):
        for field, body in _fields(record):
            if field == 2:
                self._history(body)
            elif field == 3:
                _values(body, self.summary, _SUMMARY_KEYS)
            elif field == 5:
                _values(body, self.config, _TOTALS)
            elif field == 17:
                for tag, data in _fields(body):
                    if tag == 4:
                        _values(data, self.config, _TOTALS)
                    elif tag == 5:
                        _values(data, self.summary, _SUMMARY_KEYS)
                    elif tag == 8:
                        self.name = data.decode("utf-8", "replace")[:160]
                    elif tag == 17:
                        self.start = dict(_fields(data)).get(1, 0)
            elif field == 18:
                self.finished = True

    def _history(self, body):
        items = (_item(item, _HISTORY_KEYS) for tag, item in _fields(body) if tag == 1)
        values = dict(item for item in items if item is not None)
        timestamp = values.get("_timestamp")
        runtime = values.get("_runtime")
        if not _numeric(timestamp) and self.start and _numeric(runtime):
            timestamp = self.start + runtime
        for key in values.keys() & _TOTALS:
            value = values[key]
            if _numeric(value) and value > 0:
                self.reported_totals[key] = value
        for key in values.keys() & (_METRICS | frozenset(_PROGRESS_KEYS)):
            value = values[key]
            if _numeric(value):
                if key in _PROGRESS_KEYS:
                    if not (0 <= value <= 1.001):
                        continue
                    value = min(1.0, max(0.0, float(value)))
                self.counters[key] = value
                if _numeric(timestamp):
                    history = self.samples.setdefault(key, deque(maxlen=8192))
                    _append(history, timestamp, value)

    def progress(self, now):
        result = {"name": self.name, "fraction": None, "eta": None, "completed": None}
        if self.pending:
            return result
        all_values = {**self.summary, **self.counters}
        all_totals = {
            **self.yaml_config,
            **{k: v for k, v in self.summary.items() if k in _TOTALS},
            **self.reported_totals,
            **self.config,
        }
        match = _counter(all_values, all_totals)
        if match and match[3] is not None:
            key, unit, current, total = match
            stop = self.stop.get("epoch" if unit == "epoch" else "iter")
            if stop and current <= stop < total:                        # 命令行写明了提前停，以停的位置为终点
                total = stop
            result["completed"] = {"unit": unit, "value": current}
            result["fraction"] = current / total
            if current == total:
                return result
            if key != self.observed_counter:
                self.observed.clear()
                self.observed_counter = key
            _append(self.observed, now, current)
            samples = self.samples.get(key)
            if samples and samples[-1][1] == current and samples[-1][0] <= now + 30:
                result["eta"] = _estimate(samples, now, total)
            else:
                result["eta"] = _estimate(self.observed, now, total)
            return result
        if match:
            result["completed"] = {"unit": match[1], "value": match[2]}
        prog_key = next((k for k in _PROGRESS_KEYS if _numeric(all_values.get(k)) and 0 <= all_values[k] <= 1.001), None)
        if prog_key is not None:
            frac = min(1.0, max(0.0, float(all_values[prog_key])))
            result["fraction"] = frac
            if frac < 1.0:
                if prog_key != self.observed_counter:
                    self.observed.clear()
                    self.observed_counter = prog_key
                _append(self.observed, now, frac)
                samples = self.samples.get(prog_key)
                if samples and abs(samples[-1][1] - frac) <= 1e-9 and samples[-1][0] <= now + 30:
                    result["eta"] = _estimate(samples, now, 1.0)
                else:
                    result["eta"] = _estimate(self.observed, now, 1.0)
            return result
        if not match and self.start:
            result["completed"] = {"unit": "seconds", "value": max(0, now - self.start)}
        return result


def _append(samples, stamp, value):
    if samples:
        previous_time, previous_value = samples[-1]
        if stamp <= previous_time or value == previous_value:
            return
        if value < previous_value:
            samples.clear()
    samples.append((stamp, value))


def _estimate(samples, now, total):
    if len(samples) < 2:
        return None
    end, current = samples[-1]
    last_interval = end - samples[-2][0]
    if now - end > max(300, last_interval * 3):                # W&B 攒够一块才落盘，离线模式常常一两分钟才更新一次
        return None
    window = max(_WINDOW, min(3600, last_interval))
    start, first = next((point for point in samples if end - point[0] <= window), samples[-1])
    if end - start < 1 or current <= first:
        return None
    eta = min(now, end) + (total - current) * (end - start) / (current - first)
    return int(eta) if now <= eta < 253402300799 else None


_DISCOVER = r"""
valid_run() {
    case "${1##*/}" in run-*|offline-run-*) ;; *) return 1 ;; esac
    for binary in "$1"/run-*.wandb; do
        [ -f "$binary" ] && return 0
    done
    return 1
}
for spec in "$@"; do
    leader=${spec%%,*}
    fields=${spec#*,}
    min=${fields%%,*}
    pids=${fields#*,}
    saved_ifs=$IFS
    IFS=,
    set -- $pids
    IFS=$saved_ifs
    for pid in "$@"; do
        cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null) || continue
        options=$(tr '\000' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -E '^(WANDB_DIR|WANDB_MODE)=')
        printf '%s\n' "$options" | grep -qx 'WANDB_MODE=disabled' && continue
        custom=$(printf '%s\n' "$options" | sed -n 's/^WANDB_DIR=//p' | head -1)
        case "$custom" in ""|/*) ;; *) custom="$cwd/$custom" ;; esac
        path=$(
            files=$(find "/proc/$pid/fd" -maxdepth 1 \
                \( -lname '*/run-*.wandb' -o -lname '*/logs/debug.log' -o -lname '*/logs/debug-internal.log' \) \
                -printf '%l\n' 2>/dev/null)
            while IFS= read -r file; do
                case "$file" in
                    */run-*.wandb) dir=${file%/*} ;;
                    */logs/debug.log|*/logs/debug-internal.log) dir=${file%/logs/*} ;;
                    *) continue ;;
                esac
                valid_run "$dir" && { printf '%s\n' "$dir"; exit 0; }
            done <<EOF
$files
EOF
            for root in "$custom/wandb" "$custom" "$cwd/wandb"; do
                [ -n "$root" ] && [ "$root" != /wandb ] || continue
                dir=$(readlink -f "$root/latest-run" 2>/dev/null)
                valid_run "$dir" || continue
                stamp=$(basename "$dir" | sed -E 's/^(offline-)?run-([0-9]{4})([0-9]{2})([0-9]{2})_([0-9]{2})([0-9]{2})([0-9]{2})-.*/\2-\3-\4 \5:\6:\7/')
                created=$(date -d "$stamp" +%s 2>/dev/null) || continue
                [ "$created" -ge "$min" ] && { printf '%s\n' "$dir"; exit 0; }
            done
        )
        [ -n "$path" ] && { printf '%s\t%s\n' "$leader" "$path"; break; }
    done
done
exit 0
"""

# Read every known run in one SSH channel. Only transfer appended bytes, with a
# bounded first read so very long histories don't block the live view indefinitely.
_READ_RUNS = r"""
date +%s
while [ "$#" -ge 7 ]; do
    index=$1 file=$2 offset=$3 previous=$4 limit=$5 yaml_version=$6 pending=$7
    shift 7
    size=$(stat -Lc %s -- "$file" 2>/dev/null) || continue
    [ "$size" -ge "$previous" ] || offset=0
    printf '%s\t%s\t%s\t' "$index" "$size" "$offset"
    if [ "$size" -gt "$offset" ] && { [ "$size" -ne "$previous" ] || [ "$pending" -eq 1 ] || [ "$offset" -eq 0 ]; }; then
        count=$((size - offset))
        [ "$count" -le "$limit" ] || count=$limit
        dd if="$file" bs=65536 iflag=skip_bytes,count_bytes skip="$offset" count="$count" status=none 2>/dev/null | gzip -1 | base64 -w0
    fi
    printf '\t'
    if [ "$yaml_version" != skip ] || [ "$offset" -eq 0 ]; then
        config="${file%/*}/files/config.yaml"
        version=$(stat -Lc '%Y:%s' -- "$config" 2>/dev/null)
        if [ -n "$version" ] && { [ "$version" != "$yaml_version" ] || [ "$offset" -eq 0 ]; }; then
            printf '%s' "$version"
            printf '\t'
            [ "${version#*:}" -gt 2097152 ] || head -c 2097153 -- "$config" 2>/dev/null | base64 -w0
        fi
    fi
    printf '\n'
done
"""


class Monitor:
    def __init__(self):
        self.runs = {}
        self.paths = {}
        self.untracked = set()
        self.last_groups = []
        self.path_pids = {}                # W&B 目录 -> 认到它的训练（组长进程号，可能不止一个）
        self.by_pid = {}                   # 组长进程号 -> 进度：同一张卡上有几个训练时逐个给
        self.scan_started = float("-inf")
        self.devices = ()

    def sample(self, client, gpus, run_command, *, live=False):
        started = time.monotonic()
        devices = tuple((gpu["index"], gpu["uuid"]) for gpu in gpus)
        if devices != self.devices or started - self.scan_started >= (1.35 if live else 7):
            self.paths, self.untracked = self._scan(client, gpus, run_command)
            self.runs = {path: run for path, run in self.runs.items() if path in self.paths}
            self.scan_started = started
            self.devices = devices
        return self._sample_paths(client, run_command)

    def _scan(self, client, gpus, run_command):
        from . import expmon

        code, output, _ = run_command(client, "sh -c " + shlex.quote("date +%s\n" + expmon._SCRIPT), 7)
        stamp, _, output = output.partition("\n")
        if code or not stamp.isdecimal():
            raise OSError("GPU 进程扫描失败")
        info = expmon.parse_round1(output)
        indices = {gpu["index"] for gpu in gpus}
        groups = expmon.build_groups(info, int(stamp)) if info else []
        helpers = [group for group in groups if "/wandb/bin/wandb-" in group["cmd"]]
        training = []
        for group in groups:
            if group in helpers:
                continue
            cards = indices & set(group["gpus"])
            if not cards:
                matches = [indices & set(helper["gpus"]) for helper in helpers
                           if helper["cwd"] == group["cwd"] and abs(helper["start"] - group["start"]) < 30]
                if len(matches) == 1:
                    cards = matches[0]
            if cards:
                training.append({**group, "gpus": cards})
        self.last_groups = training
        paths, tracked_pids = self._discover(client, training, run_command)
        active_cards = {gpu["index"] for gpu in gpus if gpu["mem_used"] >= expmon.MEM_MIN}
        untracked_cards = {card for group in training
                           if str(group["pid"]) not in tracked_pids and _TRAIN_COMMAND.search(group["cmd"])
                           for card in group["gpus"]}
        return paths, untracked_cards & active_cards

    def _owner(self, path, run):
        """这个 W&B 目录是谁的。两个训练在同一目录下前后脚启动时，可能都顺着 latest-run 找到同一个：给启动时间最接近的那个。"""
        pids = self.path_pids.get(path) or ()
        if len(pids) < 2:
            return next(iter(pids), None)
        start = {group["pid"]: group["start"] for group in self.last_groups}
        return min(pids, key=lambda pid: (abs((run.start or 0) - start.get(pid, 0)), pid))

    def _sample_paths(self, client, run_command):
        self.by_pid = {}
        if not self.paths:
            return {}
        paths = list(self.paths)
        args = []
        for index, path in enumerate(paths):
            folder = PurePosixPath(path)
            binary = folder / ("run-" + _RUN.fullmatch(folder.name)[1] + ".wandb")
            run = self.runs.setdefault(path, Run())
            needs_yaml = not any(_numeric(run.config.get(key)) and run.config[key] > 0 for key in _TOTALS)
            offset = run.offset if run.size is not None else 0
            version = (run.yaml_version or "-") if needs_yaml else "skip"
            args.extend((index, binary, offset, run.size or 0, run.read_size, version, int(run.pending)))
        command = "sh -c " + shlex.quote(_READ_RUNS) + " wandb-read " + shlex.join(map(str, args))
        code, output, _ = run_command(client, command, 7)
        stamp, _, output = output.partition("\n")
        if code or not stamp.isdecimal():
            raise OSError("W&B 训练数据读取失败")
        remote_now = int(stamp)
        clock_offset = int(time.time()) - remote_now
        result = {}
        for row in output.splitlines():
            try:
                index, size, offset, data, version, *config = row.split("\t")
                path = paths[int(index)]
                run = self._consume(path, int(size), int(offset), data, version, config)
                if run.finished:
                    continue
                owner = self._owner(path, run)
                run.stop = logprog.find_stop(next((g["cmd"] for g in self.last_groups if g["pid"] == owner), ""))
                progress = run.progress(remote_now)
                if progress["eta"] is not None:
                    progress["eta"] += clock_offset
                progress["log"] = path + "/files/output.log"
                progress["curve"] = str(PurePosixPath(path) / ("run-" + _RUN.fullmatch(PurePosixPath(path).name)[1] + ".wandb"))
                if owner is not None:
                    self.by_pid[owner] = progress
                for gpu in self.paths[path]:
                    old = result.get(gpu)
                    if old is None or (progress["fraction"] is not None and old["fraction"] is None):
                        result[gpu] = progress
            except (ValueError, IndexError, TypeError, OverflowError, struct.error, zlib.error):
                continue
        return result

    def _discover(self, client, groups, run_command):
        self.path_pids = {}
        if not groups:
            return {}, set()
        args = []
        cards_by_pid = {}
        for group in groups[:20]:
            leader = group["pid"]
            pids = list(dict.fromkeys([leader, *group["pids"]]))[:5]
            fields = [leader, max(0, int(group["start"]) - 30), *pids]
            args.append(",".join(map(str, fields)))
            cards_by_pid[str(leader)] = group["gpus"]
        code, output, _ = run_command(client, "sh -c " + shlex.quote(_DISCOVER) + " wandb-scan " + " ".join(args), 7)
        if code:
            raise OSError("W&B 训练目录扫描失败")
        paths = {}
        tracked_pids = set()
        for row in output.splitlines():
            pid, _, path = row.partition("\t")
            if pid in cards_by_pid and path.startswith("/") and _RUN.fullmatch(PurePosixPath(path).name):
                tracked_pids.add(pid)
                self.path_pids.setdefault(path, set()).add(int(pid))
                paths.setdefault(path, set()).update(cards_by_pid[pid])
        return paths, tracked_pids

    def _consume(self, path, size, base, data, version, config):
        raw = b""
        if data:
            inflate = zlib.decompressobj(wbits=31)
            raw = inflate.decompress(base64.b64decode(data, validate=True), 2 * _MAX_FRAME + 1)
            if not inflate.eof or len(raw) > 2 * _MAX_FRAME:
                raise ValueError("Invalid compressed W&B data")
        run = self.runs[path]
        if base == 0:
            if not raw.startswith(_HEADER):
                raise ValueError("Invalid W&B file")
            run = self.runs[path] = Run()
        if raw or size != run.size:
            before = run.offset
            for offset, frame in _frames(io.BytesIO(raw), before, base):
                run.consume(frame)
                run.offset = offset
            run.pending = base + len(raw) < size
            if run.pending and run.offset == before:
                run.read_size = min(run.read_size * 2, 2 * _MAX_FRAME)
            else:
                run.read_size = _READ_SIZE
        # A writer can leave an incomplete frame at EOF. Keep its starting offset.
        run.size = size
        if version:
            run.yaml_config = _read_config(base64.b64decode(config[0], validate=True))
            run.yaml_version = version
        return run
