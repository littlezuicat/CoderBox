# -*- coding: utf-8 -*-
"""coderland exp：现场查看各台主机上正在跑的训练（只读）。每次都真的去主机上看，不依赖工具箱在不在运行，也不存历史。"""
import shlex
import time

from majing.cli.base import CliError, clean_text, dur_h, kv, table, time_h


def _online():
    from majing.core import sshhosts
    st = sshhosts.load_status()
    return [h["alias"] for h in sshhosts.list_hosts() if (st.get(h["alias"]) or {}).get("ok")]


def _pick(rid):
    from majing.core import sshhosts, trainscan
    host, _, pid = rid.rpartition(":")
    if not host or not pid.isdigit():
        raise CliError("E_USAGE", "编号 %s 格式不对。" % rid, "编号是 主机:进程号，运行 coderland exp list 查看（第一列）。")
    if host not in [h["alias"] for h in sshhosts.list_hosts()]:
        raise CliError("E_NOT_FOUND", "没有叫 %s 的主机。" % host, "运行 coderland hosts list 查看主机。")
    try:
        rows = trainscan.scan(host)
    except ConnectionError as e:
        raise CliError("E_CONNECT", str(e), "运行 coderland hosts check %s 看主机在不在线。" % host)
    hit = next((r for r in rows if r["id"] == rid), None)
    if not hit:
        raise CliError("E_NOT_FOUND", "%s 上没有进程号 %s 的训练，可能已经结束了。" % (host, pid), "运行 coderland exp list --host %s 看现在在跑的。" % host)
    return hit


def _pct(r):
    return "%d%%" % round(r["progress"] * 100) if isinstance(r["progress"], (int, float)) else "-"


def cmd_list(ctx, a):
    from majing.core import trainscan
    hosts = [a.host] if a.host else _online()
    rows, errs = trainscan.scan_many(hosts)
    if a.host and errs:
        raise CliError("E_CONNECT", errs[a.host], "运行 coderland hosts check %s 看主机在不在线。" % a.host)

    def text():
        t = table([{"id": r["id"], "gpu": ",".join(map(str, r["gpus"])) or "?", "pr": _pct(r), "label": r["label"], "name": (r["name"] or "")[:48],
                    "start": time_h(r["start"]), "eta": time_h(r["eta"]) if r["eta"] else ""} for r in rows],
                  [("id", "编号"), ("gpu", "显卡"), ("pr", "进度"), ("label", "当前"), ("name", "训练"), ("start", "开始"), ("eta", "预计结束")])
        tail = "\n\n现场查了 %d 台主机，%d 个训练在跑。" % (len(hosts), len(rows))
        return t + tail + ("".join("\n没查成 %s：%s" % kv_ for kv_ in errs.items()))
    ctx.out({"count": len(rows), "scanned_at": int(time.time()), "hosts": hosts, "errors": errs, "experiments": rows}, text)


def cmd_show(ctx, a):
    r = _pick(a.id)
    ctx.out({"experiment": r}, lambda: kv([
        ("编号", r["id"]), ("训练", r["name"]), ("进度", ("%s  %s" % (_pct(r), r["label"])) if r["progress"] is not None else "没认出进度"),
        ("显卡", "%s %s" % (r["gpus"], r["gpu_model"] or "")), ("用户", r["user"]), ("开始", time_h(r["start"])), ("已运行", dur_h(time.time() - r["start"]) if r["start"] else ""),
        ("预计结束", time_h(r["eta"]) if r["eta"] else ""), ("命令", r["cmd"]), ("目录", r["cwd"]), ("日志", r["log"])]))


def cmd_log(ctx, a):
    from majing.core import logprog, sshhosts
    r = _pick(a.id)
    if not r["log"]:
        raise CliError("E_NOT_FOUND", "这个训练没有把输出写到文件里。", "它可能直接输出到终端；看 coderland exp show %s 里的目录，再用 coderland fs find 找。" % r["id"])
    code, out, err = sshhosts._run(sshhosts.exec_client(r["host"]), "tail -c 400000 -- %s | tr '\\r' '\\n' | tail -n %d" % (shlex.quote(r["log"]), max(1, a.lines)), 20)
    if code:
        raise CliError("E_REMOTE", "读不了日志：%s" % (err.strip() or code), "路径：%s" % r["log"])
    txt = logprog._clean(out)
    ctx.out({"id": r["id"], "host": r["host"], "path": r["log"], "text": txt}, clean_text(txt))


def register(sub, parent, Fmt):
    e = sub.add_parser("exp", help="正在跑的训练（只读）：list / show / log", formatter_class=Fmt, parents=[parent],
                       description="现场查看各台 Linux+NVIDIA 主机上正在占用显卡的训练：进度、预计结束、命令、日志路径（从日志、配置和 W&B 本地文件里算，不调用任何模型）。\n"
                                   "每次都真的连到主机上看，工具箱不用开着；只显示正在跑的，不保存历史。",
                       epilog="示例：\n  coderland exp list\n  coderland exp show gpu4:12345\n  coderland exp log gpu4:12345 --lines 100\n")
    e.set_defaults(_group=e)
    s = e.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(e))

    q = s.add_parser("list", help="正在跑的训练（最新的在前）", formatter_class=Fmt, parents=[parent],
                     description="列出正在跑的训练。不写主机 = 所有上次连得通的主机。进度是 0~1 的小数（--json），认不出就是 null。",
                     epilog="示例：coderland exp list --host gpu4 --json\n--json 输出：{\"ok\":true,\"count\",\"scanned_at\",\"hosts\",\"errors\",\"experiments\":[{id,host,pid,user,name,gpus,gpu_model,progress,label,eta,start,cmd,cwd,log}]}（时间是 Unix 秒）\n")
    q.add_argument("--host", metavar="别名", help="只看某台主机的")
    q.add_argument("--running", action="store_true", help="兼容旧写法：现在只有正在跑的")
    q.set_defaults(func=cmd_list)

    q = s.add_parser("show", help="一个训练的详细信息", formatter_class=Fmt, parents=[parent],
                     description="显示一个训练的命令、目录、日志路径、进度等。编号是 主机:进程号。",
                     epilog="示例：coderland exp show gpu4:12345 --json\n--json 输出：{\"ok\":true,\"experiment\":{...同 list 里的一项}}\n")
    q.add_argument("id", help="编号，如 gpu4:12345")
    q.set_defaults(func=cmd_show)

    q = s.add_parser("log", help="看一个训练日志的最后几行", formatter_class=Fmt, parents=[parent],
                     description="读这个训练日志文件的最后 N 行（进度条的回车会换成换行）。",
                     epilog="示例：coderland exp log gpu4:12345 --lines 200\n--json 输出：{\"ok\":true,\"id\",\"host\",\"path\",\"text\"}\n")
    q.add_argument("id", help="编号，如 gpu4:12345")
    q.add_argument("-n", "--lines", type=int, default=100, help="取最后多少行（默认 100）")
    q.set_defaults(func=cmd_log)
