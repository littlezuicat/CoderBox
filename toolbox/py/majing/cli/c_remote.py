# -*- coding: utf-8 -*-
"""远程操作：exec（在主机上跑命令）、fs（文件）、sysinfo、gpu。全部走和工具箱同一套 SSH 连接逻辑（地址池、跳板、通用密钥）。"""
import base64
import fnmatch
import json
import os
import posixpath
import shlex
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from majing.cli.base import CliError, clean_line, decode_bytes, dur_h, kv, need_host, read_stdin_bytes, size_h, table, time_h, unwrap


def client(alias):
    """拿到一条到主机的 SSH 连接（同一次命令里会复用）。失败按原因翻成 CliError。"""
    from majing.core import sshhosts
    need_host(alias)
    try:
        return sshhosts.exec_client(alias)
    except sshhosts.JumpError as e:
        raise CliError("E_JUMP", str(e), "跳板主机连不上或不让转发：先 coderland hosts check <跳板别名>；或 hosts edit %s --no-jump 改成直连。" % alias)
    except sshhosts.AuthError as e:
        raise CliError("E_AUTH", str(e), "补密码：coderland hosts edit %s --password-stdin；或配通用密钥：coderland hosts key %s。" % (alias, alias))
    except ConnectionError as e:
        raise CliError("E_CONNECT", str(e), "运行 coderland hosts check %s 看是哪个地址不通；确认本机网络/代理、主机在线、端口对。" % alias)


def _hp(a):
    return a.host


# ---------------------------------------------------------------- exec
def _build_command(words, cwd, envs):
    """一个参数 = 原样当 shell 命令（可含管道、&&）；多个参数 = 逐个加引号拼成一条命令（不会被远端 shell 二次解释）。"""
    if not words:
        raise CliError("E_USAGE", "没有给要执行的命令。", "写法：coderland exec <主机> -- <命令...>，比如 coderland exec gpu4 -- nvidia-smi -L")
    cmd = words[0] if len(words) == 1 else " ".join(shlex.quote(w) for w in words)
    pre = ""
    for e in envs or []:
        if "=" not in e:
            raise CliError("E_USAGE", "--env 要写成 名字=值：%s" % e)
        k, v = e.split("=", 1)
        if not k.replace("_", "").isalnum():
            raise CliError("E_USAGE", "环境变量名不合法：%s" % k)
        pre += "export %s=%s; " % (k, shlex.quote(v))
    if cwd:
        pre += "cd %s && " % shlex.quote(cwd)
    return pre + cmd


def cmd_exec(ctx, a):
    words = list(a.command or [])
    if words and words[0] == "--":
        words = words[1:]
    cmdline = _build_command(words, a.cwd, a.env)
    c = client(a.host)
    t0 = time.time()
    stdin_data = read_stdin_bytes() if a.stdin else b""
    try:
        ch = c.get_transport().open_session()
        if a.pty:
            ch.get_pty()
        ch.exec_command(cmdline)
        if stdin_data:
            ch.sendall(stdin_data)
        ch.shutdown_write()
    except Exception as e:                                   # noqa: BLE001
        raise CliError("E_CONNECT", "连接 %s 后开不了会话：%s" % (a.host, e), "连接可能刚断了，重试一次；仍不行运行 coderland hosts check %s。" % a.host, exit_code=255)
    out, err = bytearray(), bytearray()
    cap = 20 * 1024 * 1024
    truncated = False
    deadline = t0 + a.timeout if a.timeout else None
    so = getattr(sys.stdout, "buffer", None)
    se = getattr(sys.stderr, "buffer", None)

    def emit(buf, data, stream):
        nonlocal truncated
        if ctx.json:
            if len(buf) < cap:
                buf += data
            else:
                truncated = True
        else:
            if stream is not None:
                stream.write(data)
                stream.flush()
    timed_out = False
    while True:
        got = False
        while ch.recv_ready():
            emit(out, ch.recv(65536), so)
            got = True
        while ch.recv_stderr_ready():
            emit(err, ch.recv_stderr(65536), se)
            got = True
        if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready():
            time.sleep(0.05)                                 # 退出状态比最后的数据先到：再收一遍
            if not ch.recv_ready() and not ch.recv_stderr_ready():
                break
        if deadline and time.time() > deadline:
            timed_out = True
            try:
                ch.close()
            except Exception:                                # noqa: BLE001
                pass
            break
        if not got:
            time.sleep(0.02)
    code = 124 if timed_out else ch.recv_exit_status()
    secs = round(time.time() - t0, 2)
    if ctx.json:
        body = {"ok": code == 0, "host": a.host, "exit_code": code, "stdout": decode_bytes(bytes(out)), "stderr": decode_bytes(bytes(err)), "seconds": secs, "timed_out": timed_out,
                "truncated": truncated}
        if code != 0:
            body["error"] = {"code": "E_TIMEOUT" if timed_out else "E_REMOTE_EXIT",
                             "message": ("命令超过 %d 秒还没结束，已中断。" % a.timeout) if timed_out else "远端命令退出码 %d。" % code,
                             "hint": "用 --timeout 调大等待时间（0 = 不限）。" if timed_out else "看 stderr 里的原因；退出码就是远端命令自己的退出码。"}
        print(json.dumps(body, ensure_ascii=False))
    elif timed_out:
        print("错误 [E_TIMEOUT]：命令超过 %d 秒还没结束，已中断（%s）。\n建议：用 --timeout 调大等待时间（0 = 不限）。" % (a.timeout, a.host), file=sys.stderr)
    elif code != 0 and not a.quiet and a.verbose_exit:
        print("（远端命令退出码 %d）" % code, file=sys.stderr)
    return code


# ---------------------------------------------------------------- fs
def _abs_hint(path):
    return path or "."


def cmd_ls(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_list(a.host, a.path or ""), "列目录")
    ents = r["entries"]
    if a.dirs:
        ents = [e for e in ents if e["dir"]]
    if a.pattern:
        ents = [e for e in ents if fnmatch.fnmatch(e["name"], a.pattern)]
    rows = [{"name": e["name"], "type": "dir" if e["dir"] else ("link" if e.get("link") else "file"), "size": e["size"], "mtime": e["mtime"]} for e in ents]
    ctx.out({"host": a.host, "path": r["path"], "count": len(rows), "entries": rows},
            lambda: r["path"] + ":\n" + table([{"t": "目录" if x["type"] == "dir" else "文件", "size": "" if x["type"] == "dir" else size_h(x["size"]), "mtime": time_h(x["mtime"]),
                                                "name": x["name"] + ("/" if x["type"] == "dir" else "")} for x in rows], [("t", "类型"), ("size", "大小"), ("mtime", "修改时间"), ("name", "名称")])
            + "\n共 %d 项。" % len(rows))


def cmd_stat(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_stat(a.host, a.path), "查看")
    d = {"host": a.host, "path": a.path, "type": "dir" if r["dir"] else "file", "size": r["size"], "mtime": r["mtime"], "mode": oct(r.get("mode", 0))}
    ctx.out(d, lambda: kv([("路径", a.path), ("类型", "目录" if r["dir"] else "文件"), ("大小", size_h(r["size"])), ("修改时间", time_h(r["mtime"])), ("权限", oct(r.get("mode", 0)))]))


def cmd_cat(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_read_bytes(a.host, a.path, a.max_bytes), "读文件")
    data = base64.b64decode(r["b64"])
    if a.head or a.tail:
        lines = decode_bytes(data).splitlines(keepends=True)
        lines = lines[:a.head] if a.head else lines[-a.tail:]
        data = "".join(lines).encode("utf-8")
    if ctx.json:
        binary = b"\x00" in data[:8192]
        body = {"host": a.host, "path": a.path, "size": r["size"], "binary": binary}
        if binary:
            body["note"] = "二进制文件，没有给出内容；用 coderland fs download 取回本机。"
        else:
            body["text"] = decode_bytes(data)
        ctx.out(body)
    else:
        so = getattr(sys.stdout, "buffer", None)
        if so is not None:
            so.write(data)
            so.flush()
        else:
            print(decode_bytes(data), end="")


def cmd_write(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    src = [x for x in (a.text is not None, a.file is not None) if x]
    if a.file is not None:
        try:
            with open(a.file, "rb") as f:
                data = f.read()
        except OSError as e:
            raise CliError("E_FILE_NOT_FOUND", "读不了本地文件 %s：%s" % (a.file, e), "检查路径是否存在。")
    elif a.text is not None:
        data = a.text.encode("utf-8")
    else:
        if sys.stdin is not None and sys.stdin.isatty():
            raise CliError("E_USAGE", "没有给要写入的内容。", "用 --text '内容'、--file 本地文件，或者从标准输入管道进来：echo hi | coderland fs write 主机 /tmp/a.txt")
        data = read_stdin_bytes()
    if len(src) > 1:
        raise CliError("E_USAGE", "--text 和 --file 只能给一个。")
    if a.append:
        old = sshhosts.fs_read_bytes(a.host, a.path)
        if old.get("ok"):
            data = base64.b64decode(old["b64"]) + data
        elif sshhosts.fs_stat(a.host, a.path).get("ok"):      # 文件在、但读不出来（太大、没权限）：绝不能当成空文件覆盖掉
            raise CliError("E_REMOTE", "追加不了：%s" % old.get("error"), "文件原样没动。大文件请用 coderland exec 主机 -- 'cat >> 文件'。")
    r = unwrap(sshhosts.fs_write_bytes(a.host, a.path, base64.b64encode(data).decode("ascii"), True, not a.no_overwrite), "写文件")
    ctx.out({"host": a.host, "path": a.path, "size": r["size"]}, "已写入 %s（%s）。" % (a.path, size_h(r["size"])))


def _sh(a, cmd, timeout=120):
    """在主机上跑一条 shell 命令（Linux/macOS）。返回 (退出码, 输出, 错误)。"""
    from majing.core import sshhosts
    c = client(a.host)
    return sshhosts._run(c, cmd, timeout)


def cmd_mkdir(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    if a.parents:
        code, out, err = _sh(a, "mkdir -p -- %s" % shlex.quote(a.path))
        if code != 0:
            raise CliError("E_REMOTE", "新建失败：%s" % (err or out).strip()[:200], "检查路径和权限；Windows 主机不支持 -p。")
    else:
        parent, name = posixpath.split(a.path.rstrip("/"))
        unwrap(sshhosts.fs_mkdir(a.host, parent or "/", name), "新建文件夹")
    ctx.out({"host": a.host, "path": a.path}, "已新建文件夹 %s。" % a.path)


def cmd_mv(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    unwrap(sshhosts.fs_rename_path(a.host, a.src, a.dst, a.force), "移动/重命名")
    ctx.out({"host": a.host, "src": a.src, "dst": a.dst}, "已把 %s 移到 %s。" % (a.src, a.dst))


def cmd_cp(ctx, a):
    need_host(a.host)
    code, out, err = _sh(a, "cp -a%s -- %s %s" % ("" if a.force else "n", shlex.quote(a.src), shlex.quote(a.dst)), 3600)
    if code != 0:
        raise CliError("E_REMOTE", "复制失败：%s" % (err or out).strip()[:300], "检查源路径是否存在、目标目录权限；复制目录会连同内容一起复制。")
    ctx.out({"host": a.host, "src": a.src, "dst": a.dst}, "已复制 %s → %s。" % (a.src, a.dst))


def cmd_rm(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    if a.permanent:
        ctx.confirm("永久删除 %s 上的：%s（不进回收目录，无法恢复）" % (a.host, "、".join(a.paths)))
    else:
        ctx.confirm("删除 %s 上的：%s（100MB 以内会移进对方的回收目录，可用 fs restore 恢复）" % (a.host, "、".join(a.paths)))
    done = []
    for p in a.paths:
        parent, name = posixpath.split(p.rstrip("/"))
        parent = parent or "/"
        if a.permanent:
            unwrap(sshhosts.fs_delete(a.host, parent, [name]), "删除")
            done.append({"path": p, "trash": None})
            continue
        r = unwrap(sshhosts.fs_trash(a.host, parent, [name]), "删除")
        if r.get("big"):
            raise CliError("E_NEED_CONFIRM", "%s 超过 100MB（或条目太多），不进回收目录。" % p, "确认要永久删除就加 --permanent --yes。")
        done.append({"path": p, "trash": (r.get("pairs") or [[None, None]])[0][1]})
    ctx.out({"host": a.host, "removed": done}, lambda: "\n".join("已删除 %s%s" % (d["path"], ("（回收目录：%s，恢复：coderland fs restore %s %s %s）" % (d["trash"], a.host, d["trash"], d["path"])) if d["trash"] else "（永久）") for d in done))


def cmd_restore(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_restore(a.host, [[a.original, a.trashed]]), "恢复")
    ctx.out({"host": a.host, "restored": a.original}, "已恢复到 %s（原位置被占时会自动加序号）。" % a.original)


class _Prog:
    """上传/下载进度：输出到 stderr，最多每 0.5 秒一行；--quiet 或 --json 时不输出。"""

    def __init__(self, ctx, verb):
        self.ctx, self.verb, self.last = ctx, verb, 0

    def __call__(self, d):
        now = time.time()
        if self.ctx.quiet or now - self.last < 0.5:
            return
        self.last = now
        t = d.get("total") or 0
        print("%s %s / %s  %s/s  %s%s" % (self.verb, size_h(d.get("sent")), size_h(t), size_h(d.get("speed")), ("[文件 %s] " % d["files"]) if d.get("files") else "", d.get("file") or ""), file=sys.stderr, flush=True)


def _xfer_args(a):
    mode = "resume" if a.resume else "skip" if a.skip_existing else "overwrite" if a.overwrite else "rename"
    if not 1 <= a.parallel <= 8:
        raise CliError("E_USAGE", "--parallel 要在 1 到 8 之间。", "对方 sshd 默认最多 10 个会话，别占满。")
    if not 1 <= a.connections <= 4:
        raise CliError("E_USAGE", "--connections 要在 1 到 4 之间。")
    return mode


def _xfer_finish(ctx, r, kind, a, mode, where):
    """上传/下载的统一收尾：错误 → CliError；成功 → 汇总输出。kind：'上传' / '下载'；where：结果里要带的位置字段 {键: 值}。"""
    if r.get("error") and not r["failed"] and not r["ok"]:
        if r["error"] == "已取消。":
            raise CliError("E_CANCELLED", r["error"], "没传完的文件带 .cl-part 后缀；加 --resume 重跑同一条命令可以接着传。", exit_code=130)
        if "本地目录" in r["error"] and not r.get("conn"):
            raise CliError("E_IO", r["error"], "换一个有写权限的本地目录（--to ...）。", exit_code=1)
        if "不存在" in r["error"] and not r.get("conn"):
            raise CliError("E_FILE_NOT_FOUND", r["error"], "先用 coderland fs ls <主机> <上级目录> 确认路径。")
        unwrap({"ok": False, "error": r["error"], "conn": r.get("conn")}, kind)
    key = "uploaded" if kind == "上传" else "downloaded"
    n = r[key] + r["resumed"]
    mbps = round(r["sent_bytes"] / 1048576 / max(r["seconds"], 0.001), 1)
    summary = {"host": a.host, **where, "mode": mode, "files": n, key: r[key], "resumed": r["resumed"], "skipped": r["skipped"], "failed": r["failed"],
               "bytes": r["sent_bytes"], "seconds": r["seconds"], "speed_mbps": mbps}
    if r["failed"]:
        first = r["failed"][0]
        raise CliError("E_REMOTE", "%d 个文件没%s成功（成功 %d 个，跳过 %d 个）。第一个：%s —— %s" % (len(r["failed"]), kind, n, r["skipped"], first["file"], first["error"]),
                       "原样再运行同一条命令并加 --resume：传完的会跳过，没传完的接着传。完整失败列表在 --json 输出的 error.failed 里。",
                       failed=r["failed"], **{key: r[key] + r["resumed"], "skipped": r["skipped"]})

    def text():
        t = "已%s %d 个文件（%s，%s/s，用时 %s）" % (kind, n, size_h(r["sent_bytes"]), size_h(mbps * 1048576), dur_h(r["seconds"]))
        if r["resumed"]:
            t += "，其中 %d 个是接着断点传完的" % r["resumed"]
        if r["skipped"]:
            t += "，跳过已有的 %d 个" % r["skipped"]
        return t + ("。" if mode != "rename" else "。同名文件没有覆盖，已自动加序号。")
    ctx.out(summary, text)


def cmd_upload(ctx, a):
    from majing.core import xfer
    need_host(a.host)
    for p in a.local:
        if not os.path.exists(p):
            raise CliError("E_FILE_NOT_FOUND", "本地路径不存在：%s" % p, "检查路径；含空格要加引号。")
    mode = _xfer_args(a)
    r = xfer.upload(a.host, [os.path.abspath(p) for p in a.local], a.remote_dir, mode=mode, parallel=a.parallel, connections=a.connections, emit=_Prog(ctx, "上传"))
    _xfer_finish(ctx, r, "上传", a, mode, {"remote_dir": a.remote_dir})


def cmd_download(ctx, a):
    from majing.core import xfer
    need_host(a.host)
    mode = _xfer_args(a)
    dest = os.path.abspath(a.to or ".")
    r = xfer.download(a.host, a.remote, dest, mode=mode, parallel=a.parallel, connections=a.connections, emit=_Prog(ctx, "下载"))
    _xfer_finish(ctx, r, "下载", a, mode, {"dest": dest})


def cmd_find(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_search_files(a.host, a.root, a.limit), "查找")
    files = r["files"]
    if a.name:
        files = [f for f in files if fnmatch.fnmatch(posixpath.basename(f), a.name)]
    ctx.out({"host": a.host, "root": a.root, "count": len(files), "limit_hit": bool(r.get("limitHit")), "files": files},
            lambda: "\n".join(clean_line(f) for f in files) + ("\n\n共 %d 个%s。" % (len(files), "（已达上限，缩小范围或加 --name）" if r.get("limitHit") else "")))


def cmd_grep(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    r = unwrap(sshhosts.fs_search_text(a.host, a.root, a.pattern, a.regex, a.case, a.word, a.include or [], a.exclude or [], a.limit), "搜索")
    ms = r["matches"]
    ctx.out({"host": a.host, "root": a.root, "count": len(ms), "limit_hit": bool(r.get("limitHit")), "matches": ms},
            lambda: "\n".join("%s:%d:%s" % (clean_line(m["path"]), m["line"], clean_line(m["text"].strip()[:200])) for m in ms) + "\n\n共 %d 处%s。" % (len(ms), "（已达上限）" if r.get("limitHit") else ""))


def cmd_archive(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    parent, name = posixpath.split(a.path.rstrip("/"))
    r = unwrap(sshhosts.fs_archive(a.host, parent or "/", [name], "tgz" if a.tgz else "zip"), "压缩")
    ctx.out({"host": a.host, "created": r.get("created", [])}, "已生成：%s" % "、".join(r.get("created", [])))


def cmd_extract(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    parent, name = posixpath.split(a.path.rstrip("/"))
    r = unwrap(sshhosts.fs_extract(a.host, parent or "/", [name], a.here), "解压")
    ctx.out({"host": a.host, "created": r.get("created", [])}, "已解压：%s" % ("、".join(r.get("created", [])) or "（解到当前文件夹）"))


# ---------------------------------------------------------------- sysinfo / gpu
def cmd_sysinfo(ctx, a):
    from majing.core import sshhosts
    need_host(a.host)
    client(a.host)                                           # 先确保能连，连不上给出规范的错误
    r = unwrap(sshhosts.sysinfo(a.host), "读系统信息")
    r = {k: v for k, v in r.items() if k != "ok"}

    def text():
        cpu, mem = r.get("cpu", {}), r.get("mem", {})
        lines = [("系统", r.get("name")), ("架构", r.get("arch")), ("容器", "是" if r.get("container") else ""), ("GPU 数量", r.get("gpus")),
                 ("CPU", "%s（%s 核，占用 %s%%）" % (cpu.get("model", ""), cpu.get("cores", "?"), cpu.get("usage", "?"))),
                 ("内存", "%s / %s" % (size_h(mem.get("used")), size_h(mem.get("total"))))]
        for d in r.get("disks", []):
            lines.append(("磁盘 " + str(d.get("mount")), "%s / %s" % (size_h(d.get("used")), size_h(d.get("total")))))
        return kv(lines)
    ctx.out({"host": a.host, "info": r}, text)


def _gpu_rows(sample):
    return [{"index": g["index"], "name": g["name"], "util": g["util"], "mem_used_mb": g["mem_used"], "mem_total_mb": g["mem_total"], "temp": g["temp"]} for g in sample.get("gpus", [])]


def cmd_gpu(ctx, a):
    from majing.core import gpumon, sshhosts
    hs = sshhosts.list_hosts()
    names = a.hosts or [h["alias"] for h in hs]
    for n in names:
        need_host(n)
    if not a.hosts:                                          # 不指定 = 所有“上次连得通”的主机，免得为离线主机干等超时
        st = sshhosts.load_status()
        names = [n for n in names if (st.get(n) or {}).get("ok")] or names
    ctx.note("正在采样 %d 台主机的显卡…" % len(names))
    gpumon.monitor.nogpu.clear()

    def one(n):
        gpumon.monitor.poll_one(n)
        return n, gpumon.monitor.samples.get(n) or {"state": "error", "error": "没有采到数据", "gpus": []}
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = dict(ex.map(one, names))
    out = []
    for n in names:
        s = res[n]
        out.append({"host": n, "state": s.get("state"), "error": s.get("error"), "os": s.get("os"), "gpus": _gpu_rows(s)})

    def text():
        rows = []
        for h in out:
            if h["state"] == "ok":
                for g in h["gpus"]:
                    rows.append({"host": h["host"], "g": "GPU%d" % g["index"], "name": g["name"], "util": "%d%%" % g["util"], "mem": "%d / %d MB" % (g["mem_used_mb"], g["mem_total_mb"]), "temp": "%d°C" % g["temp"]})
            else:
                rows.append({"host": h["host"], "g": "-", "name": "（没有 NVIDIA 显卡）" if h["state"] == "nogpu" else "（采样失败：%s）" % (h["error"] or ""), "util": "", "mem": "", "temp": ""})
        return table(rows, [("host", "主机"), ("g", "显卡"), ("name", "型号"), ("util", "利用率"), ("mem", "显存"), ("temp", "温度")])
    ctx.out({"hosts": out}, text)
    return 0 if any(h["state"] in ("ok", "nogpu") for h in out) else 1


# ---------------------------------------------------------------- 注册
def register(sub, parent, Fmt):
    hostarg = lambda q: q.add_argument("host", help="主机别名（coderland hosts list 里看）")

    q = sub.add_parser("exec", help="在主机上执行命令，实时返回输出和退出码", formatter_class=Fmt, parents=[parent],
                       description="在主机上跑一条命令（走 SSH 的 exec 通道，不开终端）。输出实时打印；命令的退出码原样作为 coderland 的退出码（和 ssh 一样），\n"
                                   "工具自己出错（连不上等）退出码 255，超时 124。\n"
                                   "命令怎么写：\n  · 一个参数：整个交给远端 shell，可以用管道、&&、重定向：  coderland exec gpu4 \"ls /data | head\"\n"
                                   "  · 多个参数：逐个加好引号拼成命令，不会被远端 shell 二次解释：  coderland exec gpu4 -- nvidia-smi -L\n"
                                   "不会弹出交互提示：标准输入默认是空的（命令读 stdin 会直接读到结束）；要喂数据加 --stdin。需要交互式终端请用工具箱界面。\n"
                                   "默认最长等 600 秒，--timeout 0 不限。Windows 主机的 --cwd 不支持（请在命令里自己 cd /d）。",
                       epilog="示例：\n  coderland exec gpu4 -- nvidia-smi --query-gpu=name,memory.used --format=csv\n  coderland exec gpu4 --cwd /data/proj --env CUDA_VISIBLE_DEVICES=0 -- python train.py --epochs 1\n"
                              "  coderland exec gpu4 --timeout 30 \"tail -n 50 train.log\"\n  cat script.sh | coderland exec gpu4 --stdin \"bash -s\"\n"
                              "--json 输出（整个命令跑完后一次性给出）：{\"ok\":退出码==0,\"host\",\"exit_code\",\"stdout\",\"stderr\",\"seconds\",\"timed_out\",\"truncated\"}；非 0 时多一个 error 字段。\n"
                              "输出超过 20MB 时 --json 会截断（truncated:true）；大输出请重定向到远端文件再用 fs cat/download 取。\n")
    hostarg(q)
    q.add_argument("command", nargs="*", help="要执行的命令（建议前面加 -- 隔开）")
    q.add_argument("--cwd", metavar="目录", help="先 cd 到这个目录再执行（Linux/macOS 主机）")
    q.add_argument("--env", action="append", metavar="名字=值", help="设置环境变量（可重复）")
    q.add_argument("--timeout", type=int, default=600, metavar="秒", help="最长等待秒数，默认 600；0 = 不限")
    q.add_argument("--stdin", action="store_true", help="把本命令的标准输入原样传给远端命令")
    q.add_argument("--pty", action="store_true", help="分配伪终端（少数要求 tty 的程序用；输出里的 stdout/stderr 会合并）")
    q.add_argument("--verbose-exit", action="store_true", help="远端命令非 0 退出时在 stderr 提示一行退出码")
    q.set_defaults(func=cmd_exec)

    fs = sub.add_parser("fs", help="远程文件：ls / cat / write / upload / download / rm / find / grep …", formatter_class=Fmt, parents=[parent],
                        description="操作主机上的文件（SFTP）。路径都写远端的绝对路径（相对路径从登录目录算）。\n"
                                    "  浏览   ls  stat  cat  find  grep\n  修改   write  mkdir  mv  cp  rm  restore\n  传输   upload（本机→主机）  download（主机→本机）\n  压缩   archive  extract（在主机上做，不经过本机）\n"
                                    "删除默认是“软删除”：100MB 以内移进对方的回收目录（~/.local/share/Trash），可以 fs restore 恢复；加 --permanent 才真删。\n"
                                    "在 Git Bash 里 /xxx 会被系统改写成 C:/Program Files/Git/xxx，coderland 会自动还原远端路径；万一不行：命令前加 MSYS_NO_PATHCONV=1，或写成 //xxx。",
                        epilog="示例：\n  coderland fs ls gpu4 /data/proj\n  coderland fs cat gpu4 /data/proj/train.log --tail 100\n  coderland fs upload gpu4 ./model.pt /data/models\n  coderland fs download gpu4 /data/out/result.csv --to .\n")
    fs.set_defaults(_group=fs)
    f = fs.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(fs))

    def leaf(name, help_, desc, epi, func):
        q = f.add_parser(name, help=help_, description=desc, epilog=epi, formatter_class=Fmt, parents=[parent])
        hostarg(q)
        q.set_defaults(func=func)
        return q

    q = leaf("ls", "列出目录", "列出主机上一个目录里的内容（文件夹在前）。路径不写 = 登录目录。", "示例：coderland fs ls gpu4 /data --pattern \"*.pt\"\n--json 输出：{\"ok\":true,\"host\",\"path\",\"count\",\"entries\":[{name,type:dir|file|link,size,mtime}]}\n", cmd_ls)
    q.add_argument("path", nargs="?", default="", help="远端目录（默认登录目录）")
    q.add_argument("--dirs", action="store_true", help="只看文件夹")
    q.add_argument("--pattern", metavar="通配符", help="按名字过滤，比如 \"*.log\"")

    q = leaf("stat", "查看文件/文件夹的信息", "显示类型、大小、修改时间、权限。", "--json 输出：{\"ok\":true,\"type\":\"dir|file\",\"size\",\"mtime\",\"mode\"}\n", cmd_stat)
    q.add_argument("path", help="远端路径")

    q = leaf("cat", "读取文件内容（输出到标准输出）", "读远端文件。文本直接打印；--head/--tail 只取前/后 N 行。默认最大 200MB，--max-bytes 可以更小。二进制文件请用 download。",
             "示例：\n  coderland fs cat gpu4 /data/conf.yaml\n  coderland fs cat gpu4 /data/train.log --tail 50\n--json 输出：{\"ok\":true,\"size\",\"binary\",\"text\"}\n", cmd_cat)
    q.add_argument("path", help="远端文件路径")
    q.add_argument("--head", type=int, metavar="N", help="只要前 N 行")
    q.add_argument("--tail", type=int, metavar="N", help="只要后 N 行")
    q.add_argument("--max-bytes", type=int, metavar="字节", help="文件超过这个大小就不读（默认 200MB）")

    q = leaf("write", "写入文件（覆盖）", "把内容写进远端文件。内容来源三选一：--text、--file（本地文件）、标准输入。默认覆盖；--append 追加；--no-overwrite 已存在就报错。",
             "示例：\n  coderland fs write gpu4 /tmp/hello.txt --text \"hi\"\n  coderland fs write gpu4 /data/run.sh --file ./run.sh\n  echo hi | coderland fs write gpu4 /tmp/a.txt\n--json 输出：{\"ok\":true,\"path\",\"size\"}\n", cmd_write)
    q.add_argument("path", help="远端文件路径")
    q.add_argument("--text", help="要写入的文字")
    q.add_argument("--file", metavar="本地文件", help="把这个本地文件的内容写进去")
    q.add_argument("--append", action="store_true", help="追加到文件末尾（先读出原内容再写回）")
    q.add_argument("--no-overwrite", action="store_true", help="目标已存在就报错，不覆盖")

    q = leaf("mkdir", "新建文件夹", "新建一个文件夹；-p 连同上级一起建（Linux/macOS）。", "示例：coderland fs mkdir gpu4 /data/proj/out -p\n", cmd_mkdir)
    q.add_argument("path", help="远端文件夹路径")
    q.add_argument("-p", "--parents", action="store_true", help="上级不存在也一起建")

    q = leaf("mv", "移动 / 重命名", "在同一台主机上移动或重命名。目标已存在默认报错，--force 覆盖。", "示例：coderland fs mv gpu4 /data/a.txt /data/b.txt\n", cmd_mv)
    q.add_argument("src", help="原路径")
    q.add_argument("dst", help="新路径")
    q.add_argument("--force", action="store_true", help="目标已存在就覆盖")

    q = leaf("cp", "复制（文件或文件夹）", "在主机上复制（cp -a，目录连内容一起）。目标已存在默认不覆盖，--force 覆盖。Linux/macOS。", "示例：coderland fs cp gpu4 /data/ckpt /backup/ckpt\n", cmd_cp)
    q.add_argument("src", help="原路径")
    q.add_argument("dst", help="目标路径")
    q.add_argument("--force", action="store_true", help="已存在就覆盖")

    q = leaf("rm", "删除（默认进回收目录，可恢复）", "删除文件/文件夹（文件夹连内容）。需要 --yes 确认。默认软删除：100MB 以内移进对方的回收目录，结果里会给出恢复命令；超过 100MB 要加 --permanent。",
             "示例：\n  coderland fs rm gpu4 /data/old.log --yes\n  coderland fs rm gpu4 /data/big_dir --permanent --yes\n--json 输出：{\"ok\":true,\"removed\":[{path,trash}]}\n", cmd_rm)
    q.add_argument("paths", nargs="+", help="要删除的远端路径（可多个）")
    q.add_argument("--permanent", action="store_true", help="永久删除（不进回收目录，无法恢复）")

    q = leaf("restore", "从回收目录恢复", "把 rm 软删除的东西放回原处（原位置被占时自动加序号）。恢复命令 rm 的结果里会直接给出。", "示例：coderland fs restore gpu4 /home/u/.local/share/Trash/files/old.log /data/old.log\n", cmd_restore)
    q.add_argument("trashed", help="回收目录里的路径（rm 的输出里有）")
    q.add_argument("original", help="要恢复到的原路径")

    q = leaf("upload", "上传：本机 → 主机", "把本机的文件/文件夹传到主机的某个目录（远端目录不存在会自动建）。默认同名文件不会被覆盖（自动加序号）。进度打印在 stderr。\n"
             "大批量传输用法：多个文件同时传（--parallel，默认 4 个），中断后加 --resume 重跑同一条命令即可续传——\n"
             "传输中的文件带 .cl-part 后缀，传完校验大小才改成正式名字；所以正式名字的文件一定是完整的。\n"
             "--resume 的判断：远端已有同名、大小一样、且不比本地旧 → 当作传完了跳过；没传完的（.cl-part）先比对断点前最后 1MB 一致再接着传，对不上就从头传；其它同名文件覆盖重传。\n"
             "连接断了会自动重连，失败的文件自动重试最多 4 次，最后统一报告失败列表（退出码 1），再加 --resume 重跑就只补失败的。",
             "示例：coderland fs upload gpu4 ./data.zip ./scripts /data/inbox\n（最后一个参数是远端目录，前面的都是本机路径）\n"
             "      coderland fs upload gpu4 ./dataset /data --resume --parallel 6      # 传大数据集：续传 + 6 路并发\n"
             "--json 输出：{\"ok\":true,\"files\",\"uploaded\",\"resumed\",\"skipped\",\"bytes\",\"seconds\",\"speed_mbps\",\"failed\":[]}；\n"
             "              有失败时是错误 E_REMOTE，error.failed 里是 [{file,remote,error}]\n", cmd_upload)
    q.add_argument("local", nargs="+", help="本机文件或文件夹（可多个）")
    q.add_argument("remote_dir", help="远端目标目录")
    g = q.add_mutually_exclusive_group()
    g.add_argument("--resume", action="store_true", help="断点续传：传完的跳过，没传完的接着传（合并进同名文件夹，不再加序号）")
    g.add_argument("--skip-existing", action="store_true", help="远端已有同名就跳过（不比大小），没有的才传")
    g.add_argument("--overwrite", action="store_true", help="同名直接覆盖（不加序号）")
    q.add_argument("--parallel", type=int, default=4, metavar="N", help="同时传几个文件，1~8，默认 4（对一个大文件没用，对很多文件很有用）")
    q.add_argument("--connections", type=int, default=1, metavar="N", help="用几条 SSH 连接，1~4，默认 1（每条连接上开多条通道）；单条连接跑不满带宽时再加")
    # argparse 无法把“最后一个位置参数”接在 nargs=+ 之后，所以后面再拆
    q.set_defaults(_upload=True)

    q = leaf("download", "下载：主机 → 本机", "把主机上的文件/文件夹下载到本机目录（默认当前目录）。默认同名文件不会被覆盖（自动加序号）。进度打印在 stderr。\n"
             "大批量下载用法和上传一样：多个文件同时下（--parallel，默认 4 个），中断后加 --resume 重跑同一条命令即可续传——\n"
             "下载中的文件带 .cl-part 后缀，下完校验大小才改成正式名字；所以正式名字的文件一定是完整的。\n"
             "--resume 的判断：本地已有同名、大小一样、且不比远端旧 → 当作下完了跳过；没下完的（.cl-part）先比对断点前最后 1MB 一致再接着下，对不上就从头下；其它同名文件覆盖重下。\n"
             "远端文件名里 Windows 不能用的字符（: * ? \" < > |）会换成 _。符号链接会跟随（和 scp -r 一样）。连接断了自动重连，失败的文件自动重试最多 4 次，最后统一报告失败列表（退出码 1）。",
             "示例：coderland fs download gpu4 /data/out/result.csv /data/out/figs --to ./results\n"
             "      coderland fs download gpu4 /data/checkpoints --to D:/backup --resume --parallel 6      # 下大目录：续传 + 6 路并发\n"
             "--json 输出：{\"ok\":true,\"dest\",\"files\",\"downloaded\",\"resumed\",\"skipped\",\"bytes\",\"seconds\",\"speed_mbps\",\"failed\":[]}；\n"
             "              有失败时是错误 E_REMOTE，error.failed 里是 [{file(本地路径),remote,error}]\n", cmd_download)
    q.add_argument("remote", nargs="+", help="远端文件或文件夹（可多个）")
    q.add_argument("--to", metavar="本机目录", help="保存到哪个本机目录（默认当前目录，不存在会自动建）")
    g = q.add_mutually_exclusive_group()
    g.add_argument("--resume", action="store_true", help="断点续传：下完的跳过，没下完的接着下（合并进同名文件夹，不再加序号）")
    g.add_argument("--skip-existing", action="store_true", help="本地已有同名就跳过（不比大小），没有的才下")
    g.add_argument("--overwrite", action="store_true", help="同名直接覆盖（不加序号）")
    q.add_argument("--parallel", type=int, default=4, metavar="N", help="同时下几个文件，1~8，默认 4")
    q.add_argument("--connections", type=int, default=1, metavar="N", help="用几条 SSH 连接，1~4，默认 1")

    q = leaf("find", "按名字找文件", "列出目录树下的所有文件（跳过 .git、node_modules 等），可用 --name 按文件名通配符过滤。Linux/macOS。", "示例：coderland fs find gpu4 /data/proj --name \"*.ckpt\"\n--json 输出：{\"ok\":true,\"count\",\"limit_hit\",\"files\":[相对路径]}\n", cmd_find)
    q.add_argument("root", help="起始目录")
    q.add_argument("--name", metavar="通配符", help="文件名通配符，如 \"*.py\"")
    q.add_argument("--limit", type=int, default=30000, help="最多列多少个（默认 30000）")

    q = leaf("grep", "按内容搜索", "在目录树下搜索文本（ripgrep 优先，没有就用 grep）。默认不区分大小写、按字面量匹配；--regex 用正则。跳过 .git、node_modules 和 2MB 以上的文件。Linux/macOS。",
             "示例：coderland fs grep gpu4 /data/proj \"CUDA out of memory\" --include \"*.log\"\n--json 输出：{\"ok\":true,\"count\",\"limit_hit\",\"matches\":[{path,line,text}]}\n", cmd_grep)
    q.add_argument("root", help="起始目录")
    q.add_argument("pattern", help="要搜的文字")
    q.add_argument("--regex", action="store_true", help="按正则表达式")
    q.add_argument("--case", action="store_true", help="区分大小写")
    q.add_argument("--word", action="store_true", help="整词匹配")
    q.add_argument("--include", action="append", metavar="通配符", help="只搜这些文件名（可重复）")
    q.add_argument("--exclude", action="append", metavar="通配符", help="跳过这些文件名（可重复）")
    q.add_argument("--limit", type=int, default=3000, help="最多返回多少处（默认 3000）")

    q = leaf("archive", "在主机上压缩", "把主机上的文件/文件夹压成 zip（默认）或 tar.gz，放在同一个文件夹里，重名自动加序号。", "示例：coderland fs archive gpu4 /data/proj/out --tgz\n--json 输出：{\"ok\":true,\"created\":[包路径]}\n", cmd_archive)
    q.add_argument("path", help="要压缩的远端路径")
    q.add_argument("--tgz", action="store_true", help="用 tar.gz 而不是 zip")

    q = leaf("extract", "在主机上解压", "解压 zip/tar/7z/rar 等。默认解到和压缩包同名的新文件夹（不会覆盖任何东西）；--here 解到当前文件夹（已有同名文件跳过）。", "示例：coderland fs extract gpu4 /data/inbox/data.zip\n--json 输出：{\"ok\":true,\"created\":[新文件夹]}\n", cmd_extract)
    q.add_argument("path", help="压缩包的远端路径")
    q.add_argument("--here", action="store_true", help="解到压缩包所在的文件夹")

    q = sub.add_parser("sysinfo", help="主机的系统信息：CPU / 内存 / 磁盘 / GPU 数", formatter_class=Fmt, parents=[parent],
                       description="读主机的系统名、CPU 型号和占用、内存、磁盘用量。容器会按容器自己的额度算。",
                       epilog="示例：coderland sysinfo gpu4 --json\n--json 输出：{\"ok\":true,\"host\",\"info\":{name,arch,container,gpus,cpu:{model,cores,usage},mem:{total,used},disks:[{mount,total,used}]}}\n")
    hostarg(q)
    q.set_defaults(func=cmd_sysinfo)

    q = sub.add_parser("gpu", help="各主机的显卡利用率 / 显存 / 温度（现采一次）", formatter_class=Fmt, parents=[parent],
                       description="现场采样主机的 NVIDIA 显卡（nvidia-smi）。不写主机 = 所有上次连得通的主机。没有 NVIDIA 显卡的主机会标出来。\n谁在占显卡、跑什么实验，看 coderland exp list。",
                       epilog="示例：\n  coderland gpu\n  coderland gpu gpu4 gpu5 --json\n--json 输出：{\"ok\":true,\"hosts\":[{host,state:ok|nogpu|error,error,os,gpus:[{index,name,util,mem_used_mb,mem_total_mb,temp}]}]}\n")
    q.add_argument("hosts", nargs="*", help="主机别名（可多个；不写 = 全部在线的）")
    q.set_defaults(func=cmd_gpu)
