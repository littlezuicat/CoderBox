# -*- coding: utf-8 -*-
"""工具类命令：ppt（PPT 定图）、convert（格式转换）、ffmpeg（转换组件）、security（设备安全检测）。"""
import os
import sys
import time

from majing.cli.base import CliError, kv, size_h, table


def _bar(ctx, label, frac):
    if not ctx.quiet:
        print("%s %3d%%" % (label, int(max(0, min(1, frac)) * 100)), file=sys.stderr, flush=True)


# ---------------------------------------------------------------- ppt
def cmd_ppt_fix(ctx, a):
    from majing.core import ppt_engine
    files = []
    for p in a.files:
        if not os.path.isfile(p):
            raise CliError("E_FILE_NOT_FOUND", "找不到文件：%s" % p, "检查路径；含空格要加引号。")
        files.append(os.path.abspath(p))
    if a.out:
        try:
            os.makedirs(a.out, exist_ok=True)
        except OSError as e:
            raise CliError("E_IO", "不能创建输出目录 %s：%s" % (a.out, e), exit_code=1)
    pythoncom = None
    if sys.platform == "win32":
        import pythoncom
        pythoncom.CoInitialize()
    results, bad = [], 0
    eng = ppt_engine.make_engine()
    try:
        try:
            eng.start()
        except Exception as e:                               # noqa: BLE001
            raise CliError("E_UNSUPPORTED", "启动不了 PowerPoint/WPS：%s" % e, "需要本机装有 Microsoft PowerPoint 或 WPS；确认它能正常打开演示文稿后重试。", exit_code=1)
        ctx.note("使用引擎：%s" % (eng.name or "?"))
        opt = ppt_engine.PptOptions(width=a.width, jpeg=a.jpeg, notes=not a.no_notes, skip_hidden=not a.include_hidden, out_dir=os.path.abspath(a.out) if a.out else "")
        for path in files:
            ctx.note("处理 %s …" % os.path.basename(path))
            last = [0]

            def prog(i, n, last=last):
                if n and (time.time() - last[0] > 1.0 or i == n):
                    last[0] = time.time()
                    _bar(ctx, "  第 %d/%d 页" % (i, n), i / n)
            try:
                r = eng.convert(path, opt, prog, lambda: False)
                results.append({"file": path, "ok": True, "output": r.output, "pages": r.pages, "image_size": [r.img_w, r.img_h], "warning": r.warning})
            except Exception as e:                           # noqa: BLE001
                bad += 1
                results.append({"file": path, "ok": False, "error": str(e).split("：(")[0][:300]})
    finally:
        try:
            eng.close()
        except Exception:                                    # noqa: BLE001
            pass
        if pythoncom:
            pythoncom.CoUninitialize()

    def text():
        lines = []
        for r in results:
            lines.append(("✓ %s → %s（%d 页，%d×%d%s）" % (os.path.basename(r["file"]), r["output"], r["pages"], r["image_size"][0], r["image_size"][1], ("；" + r["warning"]) if r["warning"] else ""))
                         if r["ok"] else "✗ %s：%s" % (os.path.basename(r["file"]), r["error"]))
        return "\n".join(lines)
    ctx.out({"results": results, "failed": bad}, text)
    return 1 if bad else 0


# ---------------------------------------------------------------- convert / ffmpeg
def _need_ffmpeg(kind):
    from majing.core import ffsetup, media
    if kind == "image":
        return
    d = ffsetup.find()
    if not d:
        raise CliError("E_UNSUPPORTED", "还没有装转换组件（ffmpeg），音视频转换要用它。", "运行 coderland ffmpeg install（约 47MB，下载一次就行）。", exit_code=1)
    media.set_ffmpeg_dir(d)


def _unique_out(src, ext, used, out_dir=""):
    base = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0]) if out_dir else os.path.splitext(src)[0]
    p = "%s.%s" % (base, ext)
    k = 2
    while os.path.exists(p) or p in used or os.path.normcase(p) == os.path.normcase(src):
        p = "%s (%d).%s" % (base, k, ext)
        k += 1
    used.add(p)
    return p


def cmd_convert(ctx, a):
    from majing.core import media
    results, used, bad = [], set(), 0
    if a.out:
        try:
            os.makedirs(a.out, exist_ok=True)
        except OSError as e:
            raise CliError("E_IO", "不能创建输出目录 %s：%s" % (a.out, e), exit_code=1)
    plan = []
    for p in a.files:
        if not os.path.isfile(p):
            raise CliError("E_FILE_NOT_FOUND", "找不到文件：%s" % p, "检查路径；含空格要加引号。")
        kind = media.kind_of(p)
        if not kind:
            raise CliError("E_USAGE", "不认识这个文件类型：%s" % os.path.basename(p), "支持常见的视频、音频、图片格式；运行 coderland convert targets 看能转成什么。")
        spec = media.target_spec(kind, a.to)
        if not spec:
            ok = [k for k, _l, _e in media.targets_for(kind)]
            raise CliError("E_USAGE", "%s（%s）不能转成 %s。" % (os.path.basename(p), {"video": "视频", "audio": "音频", "image": "图片"}[kind], a.to), "这类文件可选的目标格式：%s。" % "、".join(ok))
        plan.append((os.path.abspath(p), kind, spec))
    for p, kind, spec in plan:
        _need_ffmpeg(kind)
    for src, kind, spec in plan:
        scale = a.scale if a.scale in media.SCALES.get(kind, {}) else "orig"
        if a.scale and a.scale not in media.SCALES.get(kind, {}):
            raise CliError("E_USAGE", "--scale %s 不适用于%s。" % (a.scale, {"video": "视频", "audio": "音频", "image": "图片"}[kind]), "可选：%s。" % "、".join(media.SCALES[kind]))
        out = _unique_out(src, spec[1], used, os.path.abspath(a.out) if a.out else "")
        job = media.Job(src, out, kind, a.to, a.quality, scale)
        ctx.note("转换 %s → %s …" % (os.path.basename(src), os.path.basename(out)))
        last = [0]

        def prog(f, eta, last=last):
            if time.time() - last[0] > 1.0:
                last[0] = time.time()
                _bar(ctx, "  进度", f)
        err = media.run_job(job, prog)
        if err:
            bad += 1
            results.append({"file": src, "ok": False, "error": err})
        else:
            results.append({"file": src, "ok": True, "output": out, "size": os.path.getsize(out)})
    ctx.out({"results": results, "failed": bad}, lambda: "\n".join(("✓ %s → %s（%s）" % (os.path.basename(r["file"]), r["output"], size_h(r["size"]))) if r["ok"] else "✗ %s：%s" % (os.path.basename(r["file"]), r["error"]) for r in results))
    return 1 if bad else 0


def cmd_convert_targets(ctx, a):
    from majing.core import media
    kinds = [a.kind] if a.kind else ["video", "audio", "image"]
    data = {k: [{"key": key, "label": label, "ext": ext} for key, label, ext in media.targets_for(k)] for k in kinds}
    names = {"video": "视频文件可转成", "audio": "音频文件可转成", "image": "图片文件可转成"}
    ctx.out({"targets": data, "quality": list(media.QUALITY), "scales": {k: list(media.SCALES[k]) for k in kinds}},
            lambda: "\n".join("%s：%s\n  --scale 可选：%s" % (names[k], "、".join(x["key"] for x in data[k]), "、".join(media.SCALES[k])) for k in kinds) + "\n\n--quality 可选：%s（balanced 均衡 / high 画质优先 / small 体积优先）" % "、".join(media.QUALITY))


def cmd_ffmpeg_status(ctx, a):
    from majing.core import ffsetup
    d = ffsetup.find()
    ctx.out({"installed": bool(d), "dir": d}, "已安装：%s" % d if d else "还没有安装转换组件。运行 coderland ffmpeg install。")


def cmd_ffmpeg_install(ctx, a):
    from majing.core import ffsetup
    d = ffsetup.find()
    if d and not a.force:
        ctx.out({"installed": True, "dir": d, "downloaded": False}, "已经装好了：%s" % d)
        return 0
    last = [0, 0]

    def prog(got, total):
        if time.time() - last[0] > 1.0 and not ctx.quiet:
            last[0] = time.time()
            print("下载 %s / %s" % (size_h(got), size_h(total)), file=sys.stderr, flush=True)
    try:
        ffsetup.download(prog)
    except Exception as e:                                   # noqa: BLE001
        raise CliError("E_NETWORK", "下载转换组件失败：%s" % (str(e) or e.__class__.__name__), "检查网络（需要能访问 www.zuicat.cn）后重试。")
    d = ffsetup.find()
    ctx.out({"installed": bool(d), "dir": d, "downloaded": True}, "已安装到 %s" % d)
    return 0


# ---------------------------------------------------------------- security
_RESTRICTED = {"CN": "中国大陆", "HK": "香港", "MO": "澳门", "RU": "俄罗斯", "KP": "朝鲜", "IR": "伊朗", "SY": "叙利亚", "CU": "古巴", "BY": "白俄罗斯", "VE": "委内瑞拉"}
_CC_TZ = {"CN": "Asia/Shanghai", "TW": "Asia/Taipei", "HK": "Asia/Hong_Kong", "JP": "Asia/Tokyo", "KR": "Asia/Seoul", "SG": "Asia/Singapore", "US": "America/Los_Angeles",
          "GB": "Europe/London", "DE": "Europe/Berlin", "FR": "Europe/Paris", "CA": "America/Toronto", "AU": "Australia/Sydney", "IN": "Asia/Kolkata"}


def _tz_offset_min(name):
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return int(datetime.now(ZoneInfo(name)).utcoffset().total_seconds() // 60)
    except Exception:                                        # noqa: BLE001
        return None


def cmd_security_check(ctx, a):
    from majing.core import devsec
    items = []

    def add(group, key, label, state, text, sub=""):
        items.append({"group": group, "id": key, "label": label, "state": state, "text": text, "detail": sub})
    ctx.note("正在检测（会把出口 IP 发给 ip.net.coffee 查询 IP 质量，约 10~30 秒）…")
    ips = devsec.exit_ips()
    cn, cf, cl = (ips.get("cn") or {}).get("ip"), (ips.get("cf") or {}).get("ip"), (ips.get("claude") or {}).get("ip")
    add("出口 IP", "cn", "国内出口", "pass" if cn else "unknown", cn or "没取到")
    add("出口 IP", "cf", "Cloudflare 出口", "pass" if cf else "unknown", cf or "没取到")
    add("出口 IP", "claude", "Claude 出口", "pass" if cl else "fail", cl or "没取到（连不上 claude.ai）")
    cc, tz = ((ips.get("claude") or {}).get("loc") or "").upper(), ""
    if cl:
        try:
            d = devsec.iprisk(cl)
            cc = str(d.get("countryCode") or cc).upper()
            tz = d.get("timezone") or ""
            restricted = _RESTRICTED.get(cc)
            score = d.get("trust_score") if isinstance(d.get("trust_score"), (int, float)) else None
            if restricted:
                add("IP 质量", "trust", "信任评分", "fail", "0 分 · 处于不可访问地区")
            elif score is None:
                add("IP 质量", "trust", "信任评分", "unknown", "暂无评分数据")
            else:
                add("IP 质量", "trust", "信任评分", "pass" if score >= 50 else "warn" if score >= 25 else "fail", "%d 分" % score)
            add("IP 质量", "region", "所在地区", "fail" if restricted else ("pass" if cc else "unknown"), ("位于%s，Claude 会严格风控" % restricted) if restricted else ("%s · 在支持地区" % (d.get("country") or cc) if cc else "未知"))
            res = d.get("isResidential")
            add("IP 质量", "kind", "IP 类型", "pass" if res is True else "warn" if res is False else "unknown", "家庭住宅 IP" if res is True else "机房 IP" if res is False else "未知")
            for key, label, field, bad, st_bad in (("vpn", "VPN", "is_vpn", "被识别为 VPN", "fail"), ("proxy", "代理", "is_proxy", "被识别为代理", "fail"), ("tor", "Tor", "is_tor", "Tor 出口", "fail"),
                                                   ("crawler", "爬虫标记", "is_crawler", "被标记为爬虫", "warn"), ("abuse", "滥用记录", "is_abuser", "有滥用记录", "warn")):
                v = d.get(field)
                add("IP 质量", key, label, st_bad if v is True else "pass" if v is False else "unknown", bad if v is True else "无" if v is False else "未知")
        except Exception as e:                               # noqa: BLE001
            add("IP 质量", "quality", "IP 质量", "unknown", "IP 信息服务没响应：%s" % e)
    else:
        add("IP 质量", "quality", "IP 质量", "unknown", "没拿到 Claude 出口 IP，无法查询")
    try:
        dns = devsec.dns_leak()
        sv = dns.get("servers") or []
        leak = next((s for s in sv if s.get("country_code") == "cn"), None)
        if not sv:
            add("泄露", "dns", "DNS 泄露", "pass", "DNS 加密或未暴露出口")
        elif leak and cc != "CN":
            add("泄露", "dns", "DNS 泄露", "fail", "可能泄露：中国 DNS %s" % leak["ip"], leak.get("isp", ""))
        else:
            add("泄露", "dns", "DNS 泄露", "pass", "未检测到泄露 · %s" % sv[0]["ip"], sv[0].get("isp", ""))
    except Exception as e:                                   # noqa: BLE001
        add("泄露", "dns", "DNS 泄露", "unknown", "检测没成功：%s" % e)
    add("泄露", "webrtc", "WebRTC 泄露", "skipped", "命令行测不了（需要浏览器环境）；请在工具箱「设备安全」页里测")
    try:
        av = devsec.avail()
        for s in av["sites"]:
            add("服务可用性", "site_claude" if s["name"] == "claude.ai" else "site_anthropic", s["name"], "pass" if s["ok"] else "fail", ("可访问 · %d ms%s" % (s["ms"], "（较慢）" if s["ms"] >= 500 else "")) if s["ok"] else "不可访问")
        st = av.get("status")
        m = {"none": ("pass", "全部服务正常"), "minor": ("warn", "轻微故障"), "major": ("fail", "重大故障"), "critical": ("fail", "严重故障"), "maintenance": ("warn", "维护中")}
        add("服务可用性", "status", "Claude 服务状态", *(m.get(st, ("warn", "服务异常")) if st else ("unknown", "未知")))
    except Exception as e:                                   # noqa: BLE001
        add("服务可用性", "avail", "服务可用性", "unknown", "检测没成功：%s" % e)
    local_off = -int(time.timezone // 60) if not time.daylight else -int((time.altzone if time.localtime().tm_isdst > 0 else time.timezone) // 60)
    ctz = tz or _CC_TZ.get(cc, "")
    coff = _tz_offset_min(ctz) if ctz else None
    if coff is None:
        add("设备环境", "tz", "时区", "unknown", "本地 UTC%+d（没法和 Claude 出口 %s 比较）" % (local_off // 60, cc or "?"))
    else:
        same = abs(coff - local_off) <= 60
        add("设备环境", "tz", "时区", "pass" if same else "warn", ("时区一致" if same else "时区不一致") + "：本地 UTC%+g，Claude 出口 %s（UTC%+g）" % (local_off / 60, ctz, coff / 60))
    summary = {s: sum(1 for i in items if i["state"] == s) for s in ("pass", "warn", "fail", "unknown", "skipped")}
    mark = {"pass": "✓", "warn": "!", "fail": "✗", "unknown": "?", "skipped": "-"}

    def text():
        out, grp = [], None
        for i in items:
            if i["group"] != grp:
                grp = i["group"]
                out.append("\n[%s]" % grp)
            out.append(" %s %s：%s%s" % (mark[i["state"]], i["label"], i["text"], ("（%s）" % i["detail"]) if i["detail"] else ""))
        out.append("\n通过 %(pass)d · 注意 %(warn)d · 未通过 %(fail)d · 未知 %(unknown)d · 跳过 %(skipped)d" % summary)
        return "\n".join(out).lstrip()
    ctx.out({"summary": summary, "items": items, "exit_ips": {"cn": cn, "cf": cf, "claude": cl}, "claude_country": cc}, text)
    return 1 if summary["fail"] else 0


def cmd_security_fix(ctx, a):
    from majing.core import clashfix
    ctx.confirm("修改本机 Clash Verge 的配置来修复 %s 泄露（会先备份原配置）" % a.kind.upper())
    try:
        r = clashfix.fix(a.kind)
    except clashfix.ClashFixError as e:
        raise CliError("E_UNSUPPORTED", str(e), "这个修复只支持 Clash Verge Rev；其它代理软件请手动处理。", exit_code=1)
    ctx.out({"kind": a.kind, "result": r}, str(r.get("msg") if isinstance(r, dict) else r))


# ---------------------------------------------------------------- 注册
def register(sub, parent, Fmt):
    p = sub.add_parser("ppt", help="PPT 定图：每页渲染成高清图片再装回 PPT", formatter_class=Fmt, parents=[parent],
                       description="PPT 定图：用本机真正的 PowerPoint/WPS 把每一页导出成高清图片，再装回一个新的 PPT（版式、字体不再变；演讲者备注保留）。",
                       epilog="示例：coderland ppt fix 汇报.pptx --out D:\\out\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("fix", help="把 PPT 每页渲染成图片并装回新 PPT", formatter_class=Fmt, parents=[parent],
                     description="对每个 PPT 生成一个定图版（原文件不动）。需要本机装有 Microsoft PowerPoint 或 WPS。\n默认输出在原文件旁边；--out 指定输出目录。同名自动加序号。\n"
                                 "默认：每页宽 3840 像素的 PNG、保留演讲者备注、跳过隐藏页。",
                     epilog="示例：\n  coderland ppt fix a.pptx b.pptx\n  coderland ppt fix a.pptx --width 2560 --jpeg --out D:\\out\n"
                            "--json 输出：{\"ok\":true,\"failed\":N,\"results\":[{file,ok,output,pages,image_size:[宽,高],warning}|{file,ok:false,error}]}\n"
                            "退出码：全部成功 0，有失败 1。耗时较长（每页要渲染），Agent 请调大自己的命令超时。\n")
    q.add_argument("files", nargs="+", help="PPT 文件（可多个）")
    q.add_argument("--width", type=int, default=3840, help="每页图片宽度（像素，默认 3840）")
    q.add_argument("--jpeg", action="store_true", help="用 JPEG 而不是 PNG（体积小一些）")
    q.add_argument("--no-notes", action="store_true", help="不保留演讲者备注")
    q.add_argument("--include-hidden", action="store_true", help="隐藏的页也处理（默认跳过）")
    q.add_argument("--out", metavar="目录", help="输出目录（默认在原文件旁边）")
    q.set_defaults(func=cmd_ppt_fix)

    p = sub.add_parser("convert", help="格式转换：视频 / 音频 / 图片互转", formatter_class=Fmt, parents=[parent],
                       description="转换视频、音频、图片的格式（视频/音频用 ffmpeg，图片用内置库）。\n用法：coderland convert <文件...> --to <目标格式>；能转成什么：coderland convert targets。\n"
                                   "默认输出在原文件旁边，同名自动加序号，不会覆盖任何文件；--out 指定输出目录。\n音视频要先装转换组件：coderland ffmpeg install（一次）。",
                       epilog="示例：\n  coderland convert demo.mov --to mp4\n  coderland convert a.png b.png --to webp --quality small --scale 1024\n  coderland convert talk.mp4 --to mp3\n  coderland convert targets video\n"
                              "--json 输出：{\"ok\":true,\"failed\":N,\"results\":[{file,ok,output,size}|{file,ok:false,error}]}\n退出码：全部成功 0，有失败 1。\n")
    p.add_argument("files", nargs="*", help="要转换的文件（可多个）；或写 targets 查看可选格式")
    p.add_argument("--to", metavar="格式", help="目标格式，如 mp4、webm、mp3、png、webp（coderland convert targets 看全部）")
    p.add_argument("--quality", choices=["balanced", "high", "small"], default="balanced", help="balanced 均衡（默认）/ high 画质优先 / small 体积优先")
    p.add_argument("--scale", metavar="档位", help="缩小：视频 1080/720/480（短边上限）；图片 2048/1024/512（长边上限）；默认 orig 保持原样")
    p.add_argument("--out", metavar="目录", help="输出目录（默认在原文件旁边）")
    _conv_orig = cmd_convert

    def convert_entry(ctx, a):
        if a.files and a.files[0] == "targets":
            a.kind = a.files[1] if len(a.files) > 1 else None
            if a.kind and a.kind not in ("video", "audio", "image"):
                raise CliError("E_USAGE", "类别要写 video / audio / image。")
            return cmd_convert_targets(ctx, a)
        if not a.files:
            raise CliError("E_USAGE", "没有给要转换的文件。", "写法：coderland convert 文件... --to mp4；能转成什么：coderland convert targets")
        if not a.to:
            raise CliError("E_USAGE", "没有指定目标格式 --to。", "比如 --to mp4；可选格式：coderland convert targets")
        return _conv_orig(ctx, a)
    p.set_defaults(func=convert_entry)

    p = sub.add_parser("ffmpeg", help="转换组件（ffmpeg）：status / install", formatter_class=Fmt, parents=[parent],
                       description="音视频转换要用 ffmpeg。工具箱不自带，第一次用时下载（约 47MB，到 %LOCALAPPDATA%\\MajingToolbox\\ffmpeg-8.1）。",
                       epilog="示例：\n  coderland ffmpeg status\n  coderland ffmpeg install\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("status", help="是否已安装", formatter_class=Fmt, parents=[parent], description="检查转换组件有没有装好。",
                     epilog="--json 输出：{\"ok\":true,\"installed\":true|false,\"dir\":\"目录\"}\n")
    q.set_defaults(func=cmd_ffmpeg_status)
    q = s.add_parser("install", help="下载并安装", formatter_class=Fmt, parents=[parent], description="下载并安装转换组件（已装好就跳过；--force 重装）。进度打印在 stderr。",
                     epilog="--json 输出：{\"ok\":true,\"installed\":true,\"dir\",\"downloaded\":bool}\n常见错误：E_NETWORK（下载失败，检查能否访问 www.zuicat.cn）。\n")
    q.add_argument("--force", action="store_true", help="已装好也重新下载安装")
    q.set_defaults(func=cmd_ffmpeg_install)

    p = sub.add_parser("security", help="设备安全：出口 IP 质量 / DNS 泄露 / Claude 可用性", formatter_class=Fmt, parents=[parent],
                       description="检查这台电脑当前的网络环境对 Claude 是否安全：出口 IP 的质量和地区、DNS 泄露、claude.ai 能否访问、时区是否协调。\n"
                                   "会把出口 IP 发给第三方站点 ip.net.coffee 查询，所以不会自动运行，只在你调用时检测。",
                       epilog="示例：coderland security check\n")
    p.set_defaults(_group=p)
    s = p.add_subparsers(dest="sub", metavar="<子命令>", parser_class=type(p))
    q = s.add_parser("check", help="运行全部检测", formatter_class=Fmt, parents=[parent],
                     description="逐项检测并给出 通过(pass) / 注意(warn) / 未通过(fail) / 未知(unknown) / 跳过(skipped)。WebRTC 泄露需要浏览器环境，命令行里会标成跳过。\n"
                                 "注意：IP 质量数据由对方站点缓存，同一网段最长约一小时才更新；换节点后会立刻变。\n退出码：没有“未通过”项 0，有 1。",
                     epilog="--json 输出：{\"ok\":true,\"summary\":{pass,warn,fail,unknown,skipped},\"exit_ips\":{cn,cf,claude},\"claude_country\",\"items\":[{group,id,label,state,text,detail}]}\n")
    q.set_defaults(func=cmd_security_check)
    q = s.add_parser("fix", help="一键修复 DNS / WebRTC 泄露（改 Clash Verge 配置）", formatter_class=Fmt, parents=[parent],
                     description="修改本机 Clash Verge Rev 的配置来修复泄露（会先备份原配置）。需要 --yes 确认。只支持 Clash Verge Rev。",
                     epilog="示例：coderland security fix dns --yes\n")
    q.add_argument("kind", choices=["dns", "webrtc"], help="修复哪一项")
    q.set_defaults(func=cmd_security_fix)
