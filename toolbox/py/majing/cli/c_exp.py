# -*- coding: utf-8 -*-
"""coderland exp：实验记录（只读）。数据来自工具箱后台每分钟的自动扫描（%APPDATA%\\MajingToolbox\\experiments.json）。
为什么只读：这份记录同时被运行中的工具箱界面读写，命令行再去改会互相覆盖；订阅邮件、删除记录请在界面里点。"""
import time

from majing.cli.base import CliError, clean_text, dur_h, kv, table, time_h


def _items():
    from majing.core import expmon
    expmon.monitor._load()
    return expmon.monitor.items, expmon.monitor.hosts


def _status_word(r):
    return {"running": "运行中", "done": "已完成", "failed": "出错", "stopped": "中途退出"}.get(r.get("status"), r.get("status") or "?")


def _pub(r):
    return {"id": r["id"], "host": r.get("alias"), "name": r.get("name"), "status": r.get("status"), "stage": r.get("stage"), "progress": r.get("frac"),
            "label": r.get("label"), "gpus": r.get("gpus"), "gpu_model": r.get("gpu_model"), "start": r.get("start"), "end": r.get("end"),
            "eta": r.get("eta_ts"), "note": r.get("note"), "cmd": r.get("cmd"), "cwd": r.get("cwd"), "log": r.get("log"), "error": r.get("error"),
            "last_line": r.get("last_line"), "metrics": r.get("metrics") or {}, "user": r.get("user")}


def _pick(items, rid):
    hit = [r for r in items if r["id"] == rid or r["id"].startswith(rid)]
    if not hit:
        raise CliError("E_NOT_FOUND", "没有编号为 %s 的实验记录。" % rid, "运行 coderland exp list 查看编号（第一列）。")
    if len(hit) > 1:
        raise CliError("E_USAGE", "编号 %s 匹配到多条记录，请写得更完整一些。" % rid)
    return hit[0]


def cmd_list(ctx, a):
    items, _hosts = _items()
    rows = list(items)
    if a.running:
        rows = [r for r in rows if r.get("status") == "running"]
    if a.ended:
        rows = [r for r in rows if r.get("status") != "running"]
    if a.host:
        rows = [r for r in rows if r.get("alias") == a.host]
    rows.sort(key=lambda r: -(float(r.get("start") or 0)))
    rows = rows[:a.limit]
    pub = [_pub(r) for r in rows]
    last = 0
    try:
        from majing.core import expmon
        last = expmon.monitor.last_poll
    except Exception:                                        # noqa: BLE001
        pass

    def text():
        t = table([{"id": p["id"], "host": p["host"], "st": ("运行中" if p["status"] == "running" else _status_word(p)), "pr": ("%d%%" % round(p["progress"] * 100)) if isinstance(p["progress"], (int, float)) else "-",
                    "name": (p["name"] or "")[:48], "start": time_h(p["start"]), "eta": time_h(p["eta"]) if (p["status"] == "running" and p["eta"]) else (time_h(p["end"]) if p["end"] else "")} for p in pub],
                   [("id", "编号"), ("host", "主机"), ("st", "状态"), ("pr", "进度"), ("name", "实验"), ("start", "开始"), ("eta", "预计结束/结束")])
        return t + "\n\n共 %d 条。数据来自工具箱后台的自动扫描（需工具箱在运行；最近一次扫描：%s）。" % (len(pub), time_h(last) if last else "未知")
    ctx.out({"count": len(pub), "last_poll": last, "experiments": pub}, text)


def cmd_show(ctx, a):
    items, _ = _items()
    r = _pick(items, a.id)
    p = _pub(r)
    ctx.out({"experiment": p}, lambda: kv([
        ("编号", p["id"]), ("主机", p["host"]), ("状态", _status_word(r) + ((" · " + p["stage"]) if p["stage"] else "")), ("实验", p["name"]), ("说明", p["note"]),
        ("进度", ("%d%%  %s" % (round(p["progress"] * 100), p["label"] or "")) if isinstance(p["progress"], (int, float)) else (p["label"] or "没认出进度")),
        ("显卡", "%s %s" % (p["gpus"], p["gpu_model"] or "")), ("开始", time_h(p["start"])), ("结束/预计", time_h(p["end"]) if p["end"] else (time_h(p["eta"]) if p["eta"] else "")),
        ("已运行", dur_h((p["end"] or time.time()) - float(p["start"])) if p["start"] else ""), ("命令", p["cmd"]), ("目录", p["cwd"]), ("日志", p["log"]), ("最后一行", p["last_line"]),
        ("指标", "  ".join("%s=%s" % kv_ for kv_ in (p["metrics"] or {}).items())), ("报错", p["error"])]))


def cmd_log(ctx, a):
    from majing.core import expmon
    items, _ = _items()
    r = _pick(items, a.id)
    if not r.get("log"):
        raise CliError("E_NOT_FOUND", "这个实验没有找到日志文件。", "它可能是直接输出到终端的；看 coderland exp show %s 里的目录，再用 coderland fs find/grep 找。" % r["id"])
    res = expmon.monitor.tail_log(r["id"], a.lines)
    if not res.get("ok"):
        raise CliError("E_CONNECT" if "连不上" in str(res.get("error")) else "E_REMOTE", str(res.get("error")), "运行 coderland hosts check %s 看主机在不在线。" % r.get("alias"))
    ctx.out({"id": r["id"], "host": r.get("alias"), "path": res["path"], "text": res["text"]}, clean_text(res["text"]))


def register(sub, parent, Fmt):
    e = sub.add_parser("exp", help="实验记录（只读）：list / show / log", formatter_class=Fmt, parents=[parent],
                       description="查看工具箱自动记录的深度学习实验（各台 Linux+NVIDIA 主机上占显存的训练进程，不调用任何模型，从日志里算进度和预计结束时间）。\n"
                                   "数据来自工具箱后台每分钟的自动扫描，所以工具箱要在运行（最小化到托盘也行）；这里只读，订阅邮件通知、删除记录请在工具箱界面里操作。",
                       epilog="示例：\n  coderland exp list --running\n  coderland exp show fc55ab32\n  coderland exp log fc55ab32 --lines 100\n")
    e.set_defaults(_group=e)
    s = e.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(e))

    q = s.add_parser("list", help="实验列表（最新的在前）", formatter_class=Fmt, parents=[parent],
                     description="列出实验记录。状态：运行中 / 已完成 / 出错 / 中途退出。进度是 0~1 的小数（--json）。",
                     epilog="示例：coderland exp list --ended --host gpu4 --json\n--json 输出：{\"ok\":true,\"count\",\"last_poll\",\"experiments\":[{id,host,name,status:running|done|failed|stopped,stage,progress,label,gpus,gpu_model,start,end,eta,note,cmd,cwd,log,error,last_line,metrics}]}（时间是 Unix 秒）\n")
    q.add_argument("--running", action="store_true", help="只看运行中的")
    q.add_argument("--ended", action="store_true", help="只看已结束的")
    q.add_argument("--host", metavar="别名", help="只看某台主机的")
    q.add_argument("--limit", type=int, default=50, help="最多列多少条（默认 50）")
    q.set_defaults(func=cmd_list)

    q = s.add_parser("show", help="一个实验的详细信息", formatter_class=Fmt, parents=[parent],
                     description="显示一个实验的命令、目录、日志路径、进度、指标、报错等。编号写前几位就行（唯一即可）。",
                     epilog="示例：coderland exp show fc55 --json\n--json 输出：{\"ok\":true,\"experiment\":{...同 list 里的一项}}\n")
    q.add_argument("id", help="实验编号（可只写前几位）")
    q.set_defaults(func=cmd_show)

    q = s.add_parser("log", help="看一个实验日志的最后几行", formatter_class=Fmt, parents=[parent],
                     description="连到实验所在的主机，读它日志文件的最后 N 行（进度条的回车会换成换行）。需要那台主机连得上。",
                     epilog="示例：coderland exp log fc55 --lines 200\n--json 输出：{\"ok\":true,\"id\",\"host\",\"path\",\"text\"}\n")
    q.add_argument("id", help="实验编号（可只写前几位）")
    q.add_argument("-n", "--lines", type=int, default=100, help="取最后多少行（默认 100）")
    q.set_defaults(func=cmd_log)
