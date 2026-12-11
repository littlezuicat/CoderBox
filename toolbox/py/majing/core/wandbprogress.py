"""Read training counters from local W&B files on an SSH host.

The frame layout follows W&B's v0 datastore. The protobuf reader only extracts
configuration, scalar history, summary, and run exit records.
"""

from collections import deque
from contextlib import suppress
import json
import math
from pathlib import PurePosixPath
import re
import shlex
import struct
import time
import zlib

_HEADER = b":W&B\xe1\xbe\x00"
_BLOCK = 32768
_RECORD = struct.Struct("<IHB")
_MAX_FRAME = 16 * 1024 * 1024
_MAX_VALUE_FILE = 2 * 1024 * 1024

_COUNTERS = (
    (("trainer/global_step", "train/global_step", "global_step", "train/iteration", "iteration"),
     ("max_steps", "total_steps", "max_train_steps", "total_iter", "max_iters")),
    (("epoch", "train/epoch", "trainer/epoch", "train/epoch_completed"),
     ("max_epochs", "epochs", "num_train_epochs", "total_epochs")),
)
_METRICS = frozenset(name for names, _ in _COUNTERS for name in names)
_TOTALS = frozenset(name for _, names in _COUNTERS for name in names)
_WINDOW = 600
_MIN_SPAN = 15
_RUN = re.compile(r"(?:offline-)?run-\d{8}_\d{6}-([A-Za-z0-9_-]+)$")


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


def _frames(stream, offset):
    """Read W&B v0 blocks, keeping the last complete offset as the writer appends."""
    stream.seek(offset)
    partial = bytearray()
    while True:
        remaining = _BLOCK - stream.tell() % _BLOCK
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
        if kind == 1 and not partial:
            yield stream.tell(), data
        elif kind == 2 and not partial:
            partial.extend(data)
        elif kind in (3, 4) and partial:
            partial.extend(data)
            if len(partial) > _MAX_FRAME:
                raise ValueError("W&B 单条数据过大")
            if kind == 4:
                yield stream.tell(), bytes(partial)
                partial.clear()
        else:
            raise ValueError("W&B 分段顺序无效")


def _item(body):
    keys = []
    key, value = "", None
    for field, data in _fields(body):
        if field == 1:
            key = data.decode("utf-8")
        elif field == 2:
            keys.append(data.decode("utf-8"))
        elif field == 4:
            value = bool(data)
        elif field == 5:
            value = data >> 1 ^ -(data & 1)
        elif field == 6:
            value = struct.unpack("<d", data)[0]
        elif field == 7:
            value = data.decode("utf-8")
        elif field in (8, 16):
            try:
                value = json.loads(data)
            except ValueError:
                value = data.decode("utf-8", "replace")
    return "/".join(keys) if keys else key, value


def _values(record, destination, keys):
    for field, body in _fields(record):
        if field in (1, 2):
            key, value = _item(body)
            if key in keys:
                if field == 2:
                    destination.pop(key, None)
                else:
                    destination[key] = value


def _numeric(value):
    return type(value) in (int, float) and abs(value) <= 1e300 and math.isfinite(value)


def _read_config(opener, path):
    import yaml

    try:
        with opener(path, "rb") as source:
            raw = source.read(_MAX_VALUE_FILE + 1)
        if len(raw) <= _MAX_VALUE_FILE:
            data = yaml.safe_load(raw)
            if isinstance(data, dict):
                return {str(key): item.get("value", item) if isinstance(item, dict) else item
                        for key, item in data.items() if key != "_wandb"}
    except (OSError, ValueError, yaml.YAMLError):
        pass
    return {}




def _counter(values, config):
    for metrics, totals in _COUNTERS:
        metric = next((key for key in metrics if _numeric(values.get(key))), "")
        total = next((config[key] for key in totals if _numeric(config.get(key)) and config[key] > 0), None)
        if metric and total is not None and 0 <= values[metric] <= total:
            return metric, values[metric], total
    return None


class Run:
    def __init__(self):
        self.offset = len(_HEADER)
        self.size = 0
        self.config = {}
        self.summary = {}
        self.counters = {}
        self.samples = {}
        self.observed = deque(maxlen=256)
        self.observed_counter = None
        self.name = ""
        self.start = 0
        self.finished = False
        self.yaml_version = None
        self.yaml_config = {}

    def consume(self, record):
        for field, body in _fields(record):
            if field == 2:
                self._history(body)
            elif field == 3:
                _values(body, self.summary, _METRICS)
            elif field == 5:
                _values(body, self.config, _TOTALS)
            elif field == 17:
                for tag, data in _fields(body):
                    if tag == 4:
                        _values(data, self.config, _TOTALS)
                    elif tag == 5:
                        _values(data, self.summary, _METRICS)
                    elif tag == 8:
                        self.name = data.decode("utf-8", "replace")[:160]
                    elif tag == 17:
                        self.start = dict(_fields(data)).get(1, 0)
            elif field == 18:
                self.finished = True

    def _history(self, body):
        values = dict(_item(item) for tag, item in _fields(body) if tag == 1)
        timestamp = values.get("_timestamp")
        runtime = values.get("_runtime")
        if not _numeric(timestamp) and self.start and _numeric(runtime):
            timestamp = self.start + runtime
        for key in values.keys() & _METRICS:
            value = values[key]
            if _numeric(value):
                self.counters[key] = value
                if _numeric(timestamp):
                    history = self.samples.setdefault(key, deque(maxlen=8192))
                    _append(history, timestamp, value)

    def progress(self, now):
        match = _counter({**self.summary, **self.counters}, {**self.yaml_config, **self.config})
        result = {"name": self.name, "fraction": None, "eta": None}
        if not match:
            return result
        key, current, total = match
        result["fraction"] = current / total
        if current == total:
            return result
        if key != self.observed_counter:
            self.observed.clear()
            self.observed_counter = key
        _append(self.observed, now, current)
        samples = self.samples.get(key)
        if not samples or samples[-1][1] != current or samples[-1][0] > now + 30:
            samples = self.observed
        result["eta"] = _estimate(samples, now, total)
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
    if now - end > max(90, last_interval * 2):
        return None
    window = max(_WINDOW, min(3600, last_interval))
    start, first = next((point for point in samples if end - point[0] <= window), samples[-1])
    if end - start < _MIN_SPAN or current <= first:
        return None
    eta = min(now, end) + (total - current) * (end - start) / (current - first)
    return int(eta) if now <= eta < 253402300799 else None


_DISCOVER = r"""
valid_run() {
    case "$(basename "$1")" in run-*|offline-run-*) ;; *) return 1 ;; esac
    test -n "$(find "$1" -maxdepth 1 -name 'run-*.wandb' -type f -print -quit 2>/dev/null)"
}
for spec in "$@"; do
    leader=$(printf '%s' "$spec" | cut -d, -f1)
    min=$(printf '%s' "$spec" | cut -d, -f2)
    shift_pids=$(printf '%s' "$spec" | cut -d, -f3- | tr ',' ' ')
    for pid in $shift_pids; do
        cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null) || continue
        options=$(tr '\000' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -E '^(WANDB_DIR|WANDB_MODE)=')
        printf '%s\n' "$options" | grep -qx 'WANDB_MODE=disabled' && continue
        custom=$(printf '%s\n' "$options" | sed -n 's/^WANDB_DIR=//p' | head -1)
        case "$custom" in ""|/*) ;; *) custom="$cwd/$custom" ;; esac
        path=$(
            for fd in /proc/"$pid"/fd/*; do
                file=$(readlink "$fd" 2>/dev/null) || continue
                case "$file" in
                    */run-*.wandb) dir=$(dirname "$file") ;;
                    */logs/debug.log|*/logs/debug-internal.log) dir=$(dirname "$(dirname "$file")") ;;
                    *) continue ;;
                esac
                valid_run "$dir" && { printf '%s\n' "$dir"; exit 0; }
            done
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


class Monitor:
    def __init__(self):
        self.runs = {}

    def sample(self, client, gpus, run_command):
        from . import expmon

        code, output, _ = run_command(client, "sh -c " + shlex.quote(expmon._SCRIPT), 7)
        if code:
            raise OSError("GPU 进程扫描失败")
        info = expmon.parse_round1(output)
        indices = {gpu["index"] for gpu in gpus}
        groups = expmon.build_groups(info, time.time()) if info else []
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
        paths = self._discover(client, training, run_command)
        self.runs = {path: run for path, run in self.runs.items() if path in paths}
        if not paths:
            return {}
        now = time.time()
        result = {}
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(4)
            for path, cards in paths.items():
                try:
                    run = self._read(sftp, path)
                    if run.finished:
                        continue
                    progress = run.progress(now)
                    for gpu in cards:
                        old = result.get(gpu)
                        if old is None or (progress["fraction"] is not None and old["fraction"] is None):
                            result[gpu] = progress
                except (OSError, ValueError, IndexError, TypeError, OverflowError, struct.error):
                    continue
        return result

    def _discover(self, client, groups, run_command):
        if not groups:
            return {}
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
        for row in output.splitlines():
            pid, _, path = row.partition("\t")
            if pid in cards_by_pid and path.startswith("/") and _RUN.fullmatch(PurePosixPath(path).name):
                paths.setdefault(path, set()).update(cards_by_pid[pid])
        return paths

    def _read(self, sftp, path):
        folder = PurePosixPath(path)
        match = _RUN.fullmatch(folder.name)
        binary = str(folder / ("run-" + match[1] + ".wandb"))
        size = sftp.stat(binary).st_size
        run = self.runs.get(path)
        if run is None or size < run.size:
            run = self.runs[path] = Run()
        if size != run.size:
            with sftp.open(binary, "rb", bufsize=65536) as source:
                if source.read(len(_HEADER)) != _HEADER:
                    raise ValueError("Invalid W&B file")
                source.seek(run.offset)
                if 0 < size - run.offset <= 8 * 1024 * 1024:
                    source.prefetch(file_size=size, max_concurrent_requests=16)
                for offset, frame in _frames(source, run.offset):
                    run.consume(frame)
                    run.offset = offset
            run.size = size
        config = str(folder / "files" / "config.yaml")
        if not _counter({**run.summary, **run.counters}, run.config):
            with suppress(OSError):
                stat = sftp.stat(config)
                version = (stat.st_mtime, stat.st_size)
                if version != run.yaml_version:
                    data = _read_config(sftp.open, config)
                    run.yaml_config = {key: value for key, value in data.items() if key in _TOTALS}
                    run.yaml_version = version
        return run
