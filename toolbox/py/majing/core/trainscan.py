# -*- coding: utf-8 -*-
"""现场看一台主机上正在跑的训练（给 coderland exp 用）：和主机卡片悬停提示同一套识别，只读，不存记录。"""
import time
from concurrent.futures import ThreadPoolExecutor

from majing.core import gpumon, logprog, sshhosts, trainprog, wandbprogress

_GPU_Q = "nvidia-smi --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits"


def scan(alias):
    """返回 [{id, host, name, gpus, gpu_model, progress, label, eta, start, cmd, cwd, log, user, pid}]；没有显卡返回 []。连不上抛 ConnectionError。"""
    c = sshhosts.exec_client(alias)
    code, out, _ = sshhosts._run(c, _GPU_Q, 15)
    gpus = gpumon._parse_gpus(out) if code == 0 else []
    if not gpus or sshhosts.detect_os(c) == "Windows":
        return []
    wb = wandbprogress.Monitor()
    try:
        by_gpu = wb.sample(c, gpus, sshhosts._run, live=True)
    except OSError:
        by_gpu = {}
    model = {g["index"]: g["name"] for g in gpus}
    rows = []
    for g in wb.last_groups:
        cards = sorted(g["gpus"])
        # W&B 的进度是按显卡给的：同一张卡上只有这一个训练时才能确定是它的
        alone = [i for i in cards if sum(i in x["gpus"] for x in wb.last_groups) == 1]
        item = next((by_gpu[i] for i in alone if (by_gpu.get(i) or {}).get("fraction") is not None), None)
        if item is None:
            m = trainprog.Monitor(alias)
            for _ in range(2):                       # 第二遍是为了读配置里 __include__ 引用的文件（总轮数常写在那里）
                got = m.sample_linux(c, gpus, [g], set(), sshhosts._run, live=True)
                item = next(iter(got.values()), None)
                if item and item.get("fraction") is not None:
                    break
        done = (item or {}).get("completed") or {}
        rows.append({"id": "%s:%d" % (alias, g["pid"]), "host": alias, "pid": g["pid"], "user": g.get("user"),
                     "name": (item or {}).get("name") or logprog.guess_name(g["cmd"], g["cwd"]), "gpus": cards, "gpu_model": model.get(cards[0]) if cards else None,
                     "progress": (item or {}).get("fraction"), "label": str(done.get("value") or ""), "eta": (item or {}).get("eta"),
                     "start": g.get("start"), "cmd": g["cmd"], "cwd": g["cwd"], "log": (g.get("outs") or [""])[0]})
    return rows


def scan_many(aliases):
    """同时看多台。返回 (训练列表, {主机: 错误})。"""
    rows, errs = [], {}

    def one(a):
        try:
            return a, scan(a), None
        except Exception as e:                               # noqa: BLE001
            return a, [], str(e)
    with ThreadPoolExecutor(max_workers=6) as ex:
        for a, r, err in ex.map(one, aliases):
            rows += r
            if err:
                errs[a] = err
    rows.sort(key=lambda r: -(r.get("start") or time.time()))
    return rows, errs


