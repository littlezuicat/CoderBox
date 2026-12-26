# -*- coding: utf-8 -*-
"""GPU 采样：每台能连上的服务器跑一次 nvidia-smi，得到每张卡的利用率/显存/温度。
只在用户打开 GPU 总览（或主机列表的迷你条）时采样，页面开着期间由界面每 8 秒要求采一次；页面关了就不再采样。后端不自己跑定时器。
Windows 主机同样只读显卡占用（Windows 的 nvidia-smi 看不到进程）。"""
import logging
import shlex
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from majing.core import localhost, logprog, sshhosts, trainprog, wandbprogress

log = logging.getLogger("majing.gpu")

NOGPU_TTL = 600        # 判定“没有 NVIDIA 显卡”之后多久再试一次
NOGPU_MISSES = 3       # 之前认出过显卡的主机，连着这么多次都没查到才改口（偶发失败不该让卡片闪成“没有显卡”）

_LINUX_SCRIPT = r"""
nvidia-smi --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits || exit 3
"""
_WIN_CMD = "nvidia-smi --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits"


def _num(s, default=0.0):
    try:
        return float(str(s).strip())
    except ValueError:
        return default


def _parse_gpus(text):
    gpus = []
    for ln in text.splitlines():
        p = [x.strip() for x in ln.split(",")]
        if len(p) < 7 or not p[0].isdigit():
            continue
        gpus.append({"index": int(p[0]), "uuid": p[1], "name": ", ".join(p[2:-4]) if len(p) > 7 else p[2],
                     "util": int(_num(p[-4])), "mem_used": int(_num(p[-3])), "mem_total": int(_num(p[-2])), "temp": int(_num(p[-1]))})
    return gpus


class Monitor:
    def __init__(self):
        self.emit = lambda t, d=None: None
        self.samples = {}                  # alias -> 最近一次采样
        self.os = {}                       # alias -> "linux"/"windows"
        self._os_seen = {}                 # alias -> 认过系统的那条连接（换了连接再认一次，别名可能换成了另一台机器）
        self.nogpu = {}                    # alias -> 到期时间
        self._misses = {}                  # alias -> 认出过显卡之后，连着几次没查到
        self._lock = threading.RLock()
        self._busy = False
        self._training = {}
        self._local_prog = {}
        self._training_busy = set()
        self._training_live_pending = set()
        self._training_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wandb")
        self._training_live_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wandb-live")

    def start(self, emit):
        self.emit = emit

    def state(self):
        with self._lock:
            return {"samples": dict(self.samples)}

    def sample_all(self):
        """采样一次所有已连接的主机（界面要求时调用：打开页面、手动刷新、每 8 秒）。同一时间只跑一轮。"""
        with self._lock:
            if self._busy:
                return False
            self._busy = True
        try:
            st = sshhosts.load_status()
            hosts = [localhost.ALIAS] + [h["alias"] for h in sshhosts.list_hosts() if (st.get(h["alias"]) or {}).get("ok")]
            with ThreadPoolExecutor(max_workers=6) as ex:
                list(ex.map(self.poll_one, hosts))
        finally:
            with self._lock:
                self._busy = False
        return True

    def _learn_os(self, alias, c):
        """顺手认一下操作系统给主机卡片用：借采样这条现成的连接，每条连接只认一次。"""
        if self._os_seen.get(alias) == id(c):
            return
        self._os_seen[alias] = id(c)
        try:
            info = sshhosts.os_brief(c)
            if info and sshhosts.put_os(alias, info):
                log.info("主机 %s 的系统：%s", alias, info["name"])
                self.emit("hosts:os", {"alias": alias, "os": info})
        except Exception as e:                               # noqa: BLE001
            log.info("认不出 %s 的系统：%s", alias, e)

    def poll_one(self, alias):
        now = time.time()
        if self.nogpu.get(alias, 0) > now:
            return
        try:
            try:
                c = sshhosts.exec_client(alias)
            except Exception as e:                           # noqa: BLE001  偶发的连接失败，等一下再试一次
                log.info("采样 %s 第一次连接失败（%s），重试一次", alias, e)
                time.sleep(1.5)
                c = sshhosts.exec_client(alias)
            self._learn_os(alias, c)
            sysname = self.os.get(alias)
            if sysname is None:
                sysname = "windows" if sshhosts.detect_os(c) == "Windows" else "linux"
                self.os[alias] = sysname
            if sysname == "linux":
                code, out, err = sshhosts._run(c, "sh -c " + shlex.quote(_LINUX_SCRIPT), 20)
                if code == 3 or "not found" in err or "command not found" in err:
                    return self._no_gpu(alias)
            else:
                code, out, err = sshhosts._run(c, _WIN_CMD, 20)
                if code != 0:
                    return self._no_gpu(alias)
            gpus = _parse_gpus(out)
            if not gpus:
                return self._no_gpu(alias)
        except Exception as e:                               # noqa: BLE001
            log.warning("采样 %s 失败：%s", alias, e)
            sshhosts.drop_exec(alias, soft=True)
            with self._lock:
                self.samples[alias] = {"t": int(time.time()), "state": "error", "error": str(e)[:200], "gpus": []}
            self.emit("gpu:sample", {"alias": alias, "sample": self.samples[alias]})
            return
        sample = {"t": int(time.time()), "state": "ok", "os": sysname, "gpus": gpus}
        self._misses.pop(alias, None)
        with self._lock:
            previous = self.samples.get(alias, {})
            if sample["t"] - previous.get("training_at", 0) <= 24:
                sample["training_at"] = previous["training_at"]
                sample["training"] = {gpu["uuid"]: previous["training"][gpu["uuid"]]
                                      for gpu in gpus if gpu["uuid"] in previous.get("training", {})}
                sample["training_untracked"] = [gpu["uuid"] for gpu in gpus
                                                if gpu["uuid"] in previous.get("training_untracked", ())]
            self.samples[alias] = sample
            self.emit("gpu:sample", {"alias": alias, "sample": sample})
            self._training_pool.submit(self._sample_training, alias, c, gpus, sysname)

    def wandb_dirs(self, alias):
        """这台主机上正在跑的训练对应的 W&B 记录目录（最近一次采样认出来的）。"""
        reader = self._training.get(alias)
        return list(reader.paths) if reader else []

    def sample_training_now(self, alias):
        with self._lock:
            sample = self.samples.get(alias, {})
            if sample.get("state") != "ok":
                return
            if alias in self._training_live_pending or alias in self._training_busy:
                return
            self._training_live_pending.add(alias)
        self._training_live_pool.submit(self._sample_training, alias, None, sample["gpus"], sample.get("os") or "linux", live=True)

    def _sample_training(self, alias, client, gpus, sysname="linux", *, live=False):
        with self._lock:
            if live:
                self._training_live_pending.discard(alias)
            elif alias in self._training_live_pending:
                return
            if alias in self._training_busy:
                return
            self._training_busy.add(alias)
        try:
            if client is None:
                client = sshhosts.exec_client(alias)
            untracked_idx = set()
            rows = []                              # [(显卡下标, 进度)]，一张卡上有几个训练就有几条，先启动的在前
            local = self._local_prog.setdefault(alias, trainprog.Monitor(alias))
            if sysname == "linux":
                reader = self._training.setdefault(alias, wandbprogress.Monitor())
                try:
                    reader.sample(client, gpus, sshhosts._run, live=live)
                    untracked_idx = set(reader.untracked)
                except Exception:
                    log.debug("无法读取 %s 的 W&B 记录", alias, exc_info=True)
                wb = dict(reader.by_pid)
                groups = sorted(reader.last_groups or (), key=lambda g: (g["start"], g["pid"]))
                rest = [g for g in groups if (wb.get(g["pid"]) or {}).get("fraction") is None]
                try:
                    local.sample_linux(client, gpus, rest, set(), sshhosts._run, live=live)
                except Exception:
                    log.debug("无-W&B 训练进度补全 %s 失败", alias, exc_info=True)
                for g in groups:
                    item = wb.get(g["pid"])
                    if (item or {}).get("fraction") is None:
                        item = (local.by_pid.get(g["pid"]) or (None, None))[1] or item
                    if (item or {}).get("fraction") is not None:
                        untracked_idx -= set(g["gpus"])
                    elif not wandbprogress._TRAIN_COMMAND.search(g["cmd"]):
                        continue                   # 认不出进度、命令也不像训练的，不占一行
                    # W&B 的名字是用户起的；没有就从命令里猜
                    item = {**(item or {"fraction": None, "eta": None}), "name": (item or {}).get("name") or logprog.guess_name(g["cmd"], g["cwd"]),
                            "pid": g["pid"],       # 一个训练用几张卡时，界面靠它合成一条
                            "log": (g.get("outs") or [""])[0] or (item or {}).get("log") or ""}
                    item["curve"] = (wb.get(g["pid"]) or {}).get("curve") or ""
                    rows += [(idx, item) for idx in g["gpus"]]
            elif sysname == "windows":
                try:
                    local.sample_windows(client, gpus, sshhosts._run, live=live)
                    rows = [(idx, {**item, "pid": pid}) for pid, (cards, item) in sorted(local.by_pid.items()) for idx in cards]
                except Exception:
                    log.debug("Windows 训练进度采样 %s 失败", alias, exc_info=True)

            by_uuid = {}
            uuids = {gpu["index"]: gpu["uuid"] for gpu in gpus}
            for idx, item in rows:
                if idx in uuids:
                    by_uuid.setdefault(uuids[idx], []).append(item)
            untracked = {gpu["uuid"] for gpu in gpus if gpu["index"] in untracked_idx}
            with self._lock:
                sample = self.samples.get(alias, {})
                if sample.get("state") == "ok":
                    current = {gpu["uuid"] for gpu in sample["gpus"]}
                    updated = {**sample, "training": {uuid: items for uuid, items in by_uuid.items() if uuid in current},
                               "training_untracked": sorted(current & untracked),
                               "training_at": int(time.time())}
                    self.samples[alias] = updated
                    self.emit("gpu:sample", {"alias": alias, "sample": updated})
        except Exception:
            log.debug("无法读取 %s 的训练进度", alias, exc_info=True)
        finally:
            with self._lock:
                self._training_busy.discard(alias)

    def _no_gpu(self, alias):
        with self._lock:
            known = self.samples.get(alias, {}).get("state") == "ok"
        n = self._misses[alias] = self._misses.get(alias, 0) + 1
        if known and n < NOGPU_MISSES:                       # 保留上一次的数据，下一轮再查
            log.info("%s 这次没查到显卡（第 %d 次），先保留上次的结果", alias, n)
            return
        self._misses.pop(alias, None)
        self.nogpu[alias] = time.time() + NOGPU_TTL
        with self._lock:
            self.samples[alias] = {"t": int(time.time()), "state": "nogpu", "gpus": []}
        self.emit("gpu:sample", {"alias": alias, "sample": self.samples[alias]})


monitor = Monitor()
