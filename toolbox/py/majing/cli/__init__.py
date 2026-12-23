# -*- coding: utf-8 -*-
"""coderland：码境工具箱的命令行（给 Agent 和习惯终端的人用）。

安装版的工具箱会自动装 coderland.exe 并加进用户 PATH（见 majing/cli/setup.py）；源码里可以直接
    python py\\coderland.py <命令> ...
入口 main(argv) 返回退出码。每个命令组一个模块（c_*.py），在这里统一注册、统一处理错误。
"""
import argparse
import logging
import sys
import traceback

import majing
from majing import APP_VERSION
from majing.cli.base import CliError, Ctx, EXIT, drive_like_remote, fix_msys_args

log = logging.getLogger("majing.cli")

# ---------------------------------------------------------------- argparse 中文化
_TR = {
    "usage: ": "用法：", "positional arguments": "位置参数", "options": "选项", "optional arguments": "选项",
    "show this help message and exit": "显示帮助并退出",
    "the following arguments are required: %s": "缺少必需的参数：%s",
    "unrecognized arguments: %s": "不认识的参数：%s",
    "expected one argument": "需要一个值", "expected at least one argument": "至少需要一个值",
    "ambiguous option: %(option)s could match %(matches)s": "选项不明确：%(option)s 可能是 %(matches)s",
    "invalid choice: %(value)r (choose from %(choices)s)": "无效的取值 %(value)r（可选：%(choices)s）",
    "invalid %(type)s value: %(value)r": "%(value)r 不是有效的%(type)s",
    "argument %(argument_name)s: %(message)s": "参数 %(argument_name)s：%(message)s",
    "not allowed with argument %s": "不能和参数 %s 同时使用",
    "one of the arguments %s is required": "必须给出其中一个参数：%s",
    "unrecognized arguments": "不认识的参数",
}
argparse._ = lambda s: _TR.get(s, s)                 # argparse 的所有文字都走模块里的 _()


class _Parser(argparse.ArgumentParser):
    """出错时不退出，抛 CliError（退出码 2，带“看 --help”的建议）。"""

    def error(self, message):
        raise CliError("E_USAGE", "用法有误：%s" % message,
                       "运行 `%s --help` 查看这个命令的参数和示例；全部命令见 coderland --help，完整教程见 coderland guide。" % self.prog)

    def format_help(self):
        if getattr(self, "_brief", False):           # 顶层帮助：命令一览已经写在 description 里，不再重复 argparse 自动生成的那份
            return self.format_usage() + "\n" + (self.description or "") + "\n" + (self.epilog or "")
        return super().format_help()

    def exit(self, status=0, message=None):
        if message:
            sys.stderr.write(message)
        raise SystemExit(status)


class _Fmt(argparse.RawDescriptionHelpFormatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=30, width=100)


def common_parent():
    """每个命令都带的选项（放在命令前后都行）。默认值用 SUPPRESS，免得子命令的默认值盖掉写在前面的。"""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("通用选项")
    g.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="用 JSON 输出（成功 {\"ok\":true,...}，失败 {\"ok\":false,\"error\":{...}}），也可设环境变量 CODERLAND_JSON=1")
    g.add_argument("-q", "--quiet", action="store_true", default=argparse.SUPPRESS, help="不打印进度和提示（只留结果）")
    g.add_argument("-y", "--yes", action="store_true", default=argparse.SUPPRESS, help="自动确认危险操作（删除等）；非交互调用必须加")
    g.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help="出错时打印详细堆栈")
    return p


def build_parser():
    from majing.cli import c_hosts, c_remote, c_exp, c_tools, c_sys, guide
    parent = common_parent()
    top = _Parser(prog="coderland", formatter_class=_Fmt, add_help=False, description=guide.OVERVIEW, epilog=guide.OVERVIEW_EPILOG)
    top._brief = True
    top.add_argument("-h", "--help", action="help", help="显示帮助并退出")
    top.add_argument("-V", "--version", action="version", version="coderland %s（码境工具箱 %s）" % (APP_VERSION, APP_VERSION), help="显示版本")
    top.add_argument("--json", action="store_true", default=False, help=argparse.SUPPRESS)
    top.add_argument("-q", "--quiet", action="store_true", default=False, help=argparse.SUPPRESS)
    top.add_argument("-y", "--yes", action="store_true", default=False, help=argparse.SUPPRESS)
    top.add_argument("--debug", action="store_true", default=False, help=argparse.SUPPRESS)
    sub = top.add_subparsers(dest="cmd", metavar="<命令>", parser_class=_Parser)
    for mod in (c_hosts, c_remote, c_exp, c_tools, c_sys, guide):
        mod.register(sub, parent, _Fmt)
    return top


_EXEC_VAL = {"--cwd", "--env", "--timeout"}
_EXEC_FLAG = {"--stdin", "--pty", "--verbose-exit", "--json", "-q", "--quiet", "-y", "--yes", "--debug"}


def _norm_exec(rest):
    """exec 的参数整理成 [选项…, 主机, --, 命令…]：选项可以写在主机前后，主机后面第一个“不是 exec 选项”的词起都算命令
    （所以 `exec gpu4 -L`、`exec gpu4 --timeout 5 ls -la` 都能按直觉工作；想明确分隔就写 --）。"""
    opts, host, i = [], None, 0
    while i < len(rest):
        t = rest[i]
        if t == "--":
            return opts + ([host] if host else []) + ["--"] + rest[i + 1:]
        if t in _EXEC_FLAG or any(t.startswith(v + "=") for v in _EXEC_VAL):
            opts.append(t)
        elif t in _EXEC_VAL and i + 1 < len(rest):
            opts += [t, rest[i + 1]]
            i += 1
        elif host is None and not t.startswith("-"):
            host = t
        else:
            break
        i += 1
    if host is None:
        return rest
    return opts + [host, "--"] + rest[i:]


def _norm_share_ssh(argv):
    """兼容 `coderland -ssh <设备码>` / `coderland --ssh <设备码>` 简写（转成子命令 ssh），不影响 exec 等后面的命令参数。"""
    out = list(argv)
    common = {"--json", "-q", "--quiet", "-y", "--yes", "--debug"}
    for i, t in enumerate(out):
        if t in common:
            continue
        if t in ("-ssh", "--ssh"):
            out[i] = "ssh"
        break
    return out


def _parse(parser, argv):
    """逐级找到要执行的（子）命令，再用“选项和位置参数可以混着写”的方式解析它的参数
    （argparse 默认不允许 `fs ls 主机 --dirs /路径` 这种写法，Agent 经常这么写）。"""
    cur, rest, names = parser, _norm_share_ssh(argv), []
    while True:
        sp = next((x for x in cur._actions if isinstance(x, argparse._SubParsersAction)), None)
        if sp is None:
            break
        idx = next((i for i, t in enumerate(rest) if not t.startswith("-")), None)
        if idx is None or rest[idx] not in sp.choices:
            break
        names.append(rest[idx])
        cur = sp.choices[rest[idx]]
        del rest[idx]
    if not names:
        return parser.parse_args(argv)
    if any(isinstance(x, argparse._SubParsersAction) for x in cur._actions):         # 只写了命令组（hosts / fs …）或写错了子命令
        extra = [t for t in rest if not t.startswith("-")]
        if extra:
            cur.error("不认识的子命令 %r（可选：%s）" % (extra[0], "、".join(c for c in next(x for x in cur._actions if isinstance(x, argparse._SubParsersAction)).choices)))
        return argparse.Namespace(cmd=names[0], func=None, _group=cur, json="--json" in rest, quiet=("-q" in rest or "--quiet" in rest), yes=False, debug=False)
    if names[0] == "exec":
        rest = _norm_exec(rest)
    if cur.usage is None:                                    # parse_intermixed_args 内部会 format_usage()[7:]（按英文 "usage: " 的 7 个字符去前缀），中文前缀只有 3 个字，会吃掉 prog 的开头；先把 usage 定死
        cur.usage = cur.format_usage()[len("用法："):].strip()
    ns = cur.parse_intermixed_args(rest)
    ns.cmd = names[0]
    fix_msys_args(names[0], ns)                              # Git Bash 会把 /xxx 改写成 C:/Program Files/Git/xxx，在这里还原远端路径
    for k, v in (("json", False), ("quiet", False), ("yes", False), ("debug", False)):
        if not hasattr(ns, k):
            setattr(ns, k, v)
    return ns


def _emit_error(ctx, e):
    if ctx.json:
        import json
        body = {"ok": False, "error": {"code": e.code, "message": e.message, "hint": e.hint}}
        body["error"].update(e.extra)
        print(json.dumps(body, ensure_ascii=False, default=str))
    else:
        print("错误 [%s]：%s" % (e.code, e.message), file=sys.stderr)
        if e.hint:
            print("建议：%s" % e.hint, file=sys.stderr)


def _is_console(stream):
    """这个流是不是真正的 Windows 控制台（是的话 Python 自己用 Unicode 接口写，不用管编码）。"""
    try:
        if sys.platform != "win32":
            return stream.isatty()
        import ctypes
        import msvcrt
        mode = ctypes.c_ulong()
        return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(stream.fileno()), ctypes.byref(mode)))
    except Exception:                                        # noqa: BLE001
        return False


def _setup_stdio():
    """不是真控制台（管道、重定向、Git Bash 的 mintty/winpty）时统一用 UTF-8：Agent 抓输出按 UTF-8 解码；
    这些情况下 Python 默认按系统代码页（中文 Windows 是 GBK）编码，中文会变成乱码。真控制台保持默认。"""
    for name in ("stdout", "stderr", "stdin"):
        s = getattr(sys, name, None)
        if s is None:
            continue
        try:
            if not _is_console(s):
                if name == "stdin":
                    s.reconfigure(encoding="utf-8", errors="replace")
                else:                                        # 输出行尾用 \n（Windows 默认写 \r\n，管道给 cut/awk 这类工具会多出 ^M）
                    s.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except Exception:                                    # noqa: BLE001
            pass


def main(argv=None):
    majing.IN_CLI = True
    _setup_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:                                                     # 日志：和工具箱同一份（设置里的档位），命令行的调用也留痕，方便反馈问题
        from majing import log as mlog
        mlog.setup()
    except Exception:                                        # noqa: BLE001
        pass
    parser = build_parser()
    ctx = Ctx(argparse.Namespace(json=("--json" in argv), quiet=("-q" in argv or "--quiet" in argv)))   # 解析失败时也能按 --json 输出错误
    args = None
    try:
        args = _parse(parser, argv)
        ctx = Ctx(args)
        if not getattr(args, "cmd", None):
            parser.print_help()
            return 0
        func = getattr(args, "func", None)
        if func is None:                                     # 只写了命令组没写子命令：打印这个组的帮助
            grp = getattr(args, "_group", None)
            (grp or parser).print_help()
            return 0
        log.info("coderland %s", " ".join(a if "pass" not in a.lower() else "***" for a in argv[:8]))
        r = func(ctx, args)
        return int(r or 0)
    except CliError as e:
        try:                                                 # 文件找不到：把实际用的远端路径写进报错；路径仍是盘符形式就提示可能被 Git Bash 改写
            if e.code == "E_FILE_NOT_FOUND" and getattr(args, "cmd", None) in ("fs", "exec"):
                bad = drive_like_remote(args)
                if bad:
                    e.message += "（收到的远端路径：%s）" % bad[0]
                    e.hint = "这个路径像 Windows 路径，如果主机是 Linux，很可能被 Git Bash 改写了。解决：命令前加 MSYS_NO_PATHCONV=1，或把远端路径写成 //media/xxx（双斜杠）。" + (("\n" + e.hint) if e.hint else "")
        except Exception:                                    # noqa: BLE001
            pass
        log.warning("命令失败 [%s] %s", e.code, e.message)
        _emit_error(ctx, e)
        return e.exit_code
    except KeyboardInterrupt:
        print("已中断。", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0
    except SystemExit as e:
        return int(e.code or 0) if not isinstance(e.code, str) else 1
    except Exception as e:                                   # noqa: BLE001
        log.exception("命令出现未预料的错误")
        err = CliError("E_INTERNAL", "工具箱自身出错了：%s: %s" % (type(e).__name__, e),
                       "这是工具箱的问题，已记进日志。可运行 coderland feedback \"出错时在做什么\" 把日志发给开发者（需先 coderland account login）。")
        _emit_error(ctx, err)
        if ctx.debug:
            traceback.print_exc()
        return err.exit_code
