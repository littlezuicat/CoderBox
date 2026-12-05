# -*- coding: utf-8 -*-
"""coderland 命令行的公共部分：错误类型、输出（文本 / JSON）、表格、确认、常用转换。

约定（给 Agent 看的，也写在 `coderland guide` 里）：
  · 成功：退出码 0；文本模式打印给人看的内容，--json 打印 {"ok": true, ...}。
  · 失败：退出码非 0；文本模式往 stderr 打印“错误 [代码]：说明 / 建议：下一步怎么办”，--json 往 stdout 打印
    {"ok": false, "error": {"code", "message", "hint"}}。
  · 进度、提示一律走 stderr，stdout 只放结果，方便管道和解析。
"""
import json
import os
import sys
import time
import unicodedata

# 错误代码 → 退出码。exec 命令例外：远端命令的退出码原样传回来（和 ssh 一样），工具自己出错用 255。
EXIT = {
    "E_USAGE": 2, "E_NEED_CONFIRM": 3,
    "E_NOT_FOUND": 4, "E_HOST_NOT_FOUND": 4, "E_FILE_NOT_FOUND": 4,
    "E_CONNECT": 5, "E_AUTH": 5, "E_JUMP": 5, "E_NO_SFTP": 5,
    "E_NETWORK": 6, "E_NOT_BOUND": 6, "E_SERVER": 6,
    "E_TIMEOUT": 124,
    "E_INTERNAL": 70,
}


class CliError(Exception):
    """可预期的失败：带错误代码、说明、下一步建议。main() 统一把它打印出来并换成退出码。"""

    def __init__(self, code, message, hint="", exit_code=None, **extra):
        super().__init__(message)
        self.code, self.message, self.hint, self.extra = code, message, hint, extra
        self.exit_code = exit_code if exit_code is not None else EXIT.get(code, 1)


class Ctx:
    """一次命令行调用的上下文：输出方式、是否自动确认等。"""

    def __init__(self, args):
        self.json = bool(getattr(args, "json", False)) or os.environ.get("CODERLAND_JSON", "") not in ("", "0")
        self.quiet = bool(getattr(args, "quiet", False))
        self.yes = bool(getattr(args, "yes", False))
        self.debug = bool(getattr(args, "debug", False)) or os.environ.get("CODERLAND_DEBUG", "") not in ("", "0")

    # ---- 输出
    def out(self, data, text=None):
        """输出结果。data 是 dict（JSON 模式整个打印，自动加 ok:true）；text 是文本模式要打印的字符串（或返回字符串的函数）。"""
        if self.json:
            body = {"ok": True}
            body.update(data if isinstance(data, dict) else {"data": data})
            print(json.dumps(body, ensure_ascii=False, default=str))
        else:
            t = text() if callable(text) else text
            if t is None:
                t = json.dumps(data, ensure_ascii=False, indent=2, default=str)
            if t != "":
                print(t)

    def note(self, msg):
        """过程提示（stderr）：--quiet 时不打印。"""
        if not self.quiet:
            print(msg, file=sys.stderr, flush=True)

    def confirm(self, what, hint_extra=""):
        """危险操作要确认：--yes 直接过；在终端里交互问；非交互（Agent 调用）报 E_NEED_CONFIRM。"""
        if self.yes:
            return
        if sys.stdin and sys.stdin.isatty() and sys.stderr.isatty() and not self.json:
            try:
                ans = input("%s [y/N] " % what)
            except EOFError:
                ans = ""
            if ans.strip().lower() in ("y", "yes", "是"):
                return
            raise CliError("E_NEED_CONFIRM", "已取消。", "没有执行任何操作。")
        raise CliError("E_NEED_CONFIRM", "这个操作需要确认：%s" % what, "确认要做的话，在命令里加 --yes。%s" % hint_extra)


# ---------------------------------------------------------------- 文本排版
def _w(s):
    """显示宽度：中日韩全角字符算 2 列。"""
    n = 0
    for ch in str(s):
        n += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return n


def clean_line(s):
    """远端来的字符串要打到终端时清一遍：换行/制表符换成空格，其它控制字符（含 ESC、DEL、C1）删掉，免得文件名、日志、命令行里夹带的转义序列
    改写终端内容（改标题、清屏、伪造输出）。思路借自 LocalSend 命令行的 cli/src/sanitize.rs（Apache-2.0），这里是自己重写的 Python 版。--json 输出不受影响（JSON 自带转义）。"""
    import unicodedata
    return "".join(" " if c in "\t\n\r" else ("" if unicodedata.category(c) == "Cc" else c) for c in str(s))


def clean_text(s):
    """多行版：保留换行和制表符（\\r\\n、单独的 \\r 都按换行），其它控制字符删掉。"""
    import unicodedata
    s = str(s).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in s if c in "\n\t" or unicodedata.category(c) != "Cc")


def table(rows, cols):
    """rows: [dict]；cols: [(key, 表头)]。返回对齐好的文本（单元格里的控制字符会被清掉）。"""
    if not rows:
        return "（空）"
    data = [[clean_line(r.get(k, "") if r.get(k, "") is not None else "") for k, _ in cols] for r in rows]
    widths = [max([_w(h)] + [_w(row[i]) for row in data]) for i, (_, h) in enumerate(cols)]

    def line(cells):
        return "  ".join(c + " " * (widths[i] - _w(c)) for i, c in enumerate(cells)).rstrip()
    return "\n".join([line([h for _, h in cols]), line(["-" * w for w in widths])] + [line(r) for r in data])


def kv(pairs, indent=0):
    """[(键, 值)] → 对齐的 “键：值” 多行文本；值为 None/空的跳过。"""
    pairs = [(k, v) for k, v in pairs if v not in (None, "")]
    if not pairs:
        return ""
    w = max(_w(k) for k, _ in pairs)
    return "\n".join(" " * indent + k + " " * (w - _w(k)) + "：" + clean_line(v) for k, v in pairs)


def size_h(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024


def time_h(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def dur_h(sec):
    sec = int(sec or 0)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    return ("%d天" % d if d else "") + ("%d小时" % h if h or d else "") + ("%d分" % m if (m or h or d) else "") + ("%d秒" % s if not (d or h) else "")


# ---------------------------------------------------------------- 把后端的 {ok:false,...} 变成 CliError
def unwrap(r, what="操作"):
    """sshhosts 等后端函数返回 {"ok": bool, "error": str, ...}：失败就抛 CliError，并按内容猜一个合适的错误代码和建议。"""
    if isinstance(r, dict) and r.get("ok") is not False:
        return r
    r = r if isinstance(r, dict) else {"error": str(r)}
    msg = str(r.get("error") or "%s失败。" % what)
    if r.get("nosftp"):
        raise CliError("E_NO_SFTP", msg, "对方没开 SFTP。工具箱会在文件页首次访问时自动修复；也可以改用 coderland exec 直接跑命令。")
    if r.get("conn"):
        raise CliError("E_CONNECT", msg, "运行 coderland hosts check <主机> 看连通性；经跳板的主机还要检查跳板能不能连。")
    low = msg
    if "不存在" in low or "No such file" in low:
        raise CliError("E_FILE_NOT_FOUND", msg, "先用 coderland fs ls <主机> <上级目录> 确认路径。")
    if "没有权限" in low or "Permission denied" in low:
        raise CliError("E_PERMISSION", msg, "换一个有权限的目录，或用有权限的账号（coderland hosts edit <主机> --user ...）。", exit_code=1)
    if "已取消" in low:
        raise CliError("E_CANCELLED", msg, exit_code=130)
    raise CliError("E_REMOTE", msg, "加 --debug 看详细原因；仍不明白可运行 coderland feedback 把日志发给开发者。")


def need_host(alias):
    """检查主机别名存在，返回主机信息（不存在时给出可选的别名列表）。"""
    from majing.core import sshhosts
    hs = sshhosts.list_hosts()
    for h in hs:
        if h["alias"] == alias:
            return h
    names = [h["alias"] for h in hs]
    near = [n for n in names if alias.lower() in n.lower() or n.lower() in alias.lower()]
    hint = "可用的主机：%s。" % ("、".join(near or names) if names else "（还没有主机，先 coderland hosts add）")
    raise CliError("E_HOST_NOT_FOUND", "没有名为“%s”的主机。" % alias, hint + " 完整列表：coderland hosts list。")


def read_stdin_bytes():
    if sys.stdin is None:
        return b""
    try:
        return sys.stdin.buffer.read()
    except (OSError, ValueError):
        return b""


def decode_bytes(b):
    """远端输出的字节 → 文字：优先 UTF-8，不行再试 GB18030（中文 Windows 主机），最后替换非法字节。"""
    for enc in ("utf-8", "gb18030"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


# ---------------------------------------------------------------- Git Bash（MSYS）会把 /xxx 参数改写成 C:/Program Files/Git/xxx
# coderland.exe 是 Windows 原生程序，从 Git Bash 里调用时，形如 /media/data 的参数会被 MSYS 自动“翻译”成 Windows 路径再传进来，
# 远端是 Linux 时就找不到文件。这里在解析完参数后，把“以 Git 安装目录开头”的远端路径还原。只在 MSYS 环境（有环境变量 MSYSTEM）里做；
# 只动远端路径参数和 exec 的命令词，本地路径（upload 的本地文件、download --to、write --file…）不碰。
_MSYS_MAP = False


def msys_map():
    """MSYS 的“把 /xxx 翻成 Windows 路径”规则的反向表：[(Windows 路径（小写、正斜杠）, 原来的 POSIX 前缀)]，长的在前。不在 MSYS 环境里返回 []。
    只收两类：根目录 /（→ 如 C:/Program Files/Git，对应 POSIX 前缀 ''）和不在根目录之下的挂载点（如 /tmp → C:/Users/xx/AppData/Local/Temp）；
    盘符挂载（/c → C:）不收：远端写 C:/xxx 多半是真的 Windows 路径。信息来自 `mount` 命令；找不到就用 EXEPATH + TEMP 凑一个。"""
    global _MSYS_MAP
    if _MSYS_MAP is not False:
        return _MSYS_MAP
    out = []
    if os.environ.get("MSYSTEM"):
        import re
        import shutil
        import subprocess
        mounts = []
        try:
            exe = shutil.which("mount")
            if exe:
                txt = subprocess.run([exe], capture_output=True, text=True, timeout=5, creationflags=0x08000000 if sys.platform == "win32" else 0).stdout
                for line in txt.splitlines():
                    m = re.match(r"^(.*) on (/\S*) type ", line)
                    if m:
                        mounts.append((m.group(1).replace("\\", "/").rstrip("/").lower(), m.group(2)))
        except Exception:                                    # noqa: BLE001
            mounts = []
        if not mounts:                                       # 没找到 mount：EXEPATH（可能带 /bin、/usr/bin、/mingw64/bin 后缀）→ 根目录；TEMP → /tmp
            r = (os.environ.get("EXEPATH") or "").replace("\\", "/").rstrip("/")
            r = re.sub(r"/(usr/bin|mingw64/bin|mingw32/bin|bin|cmd)$", "", r, flags=re.I)
            if r:
                mounts.append((r.lower(), "/"))
                t = (os.environ.get("TEMP") or os.environ.get("TMP") or "").replace("\\", "/").rstrip("/")
                if t:
                    mounts.append((t.lower(), "/tmp"))
        root = next((w for w, p in mounts if p == "/"), None)
        for w, p in mounts:
            if re.match(r"^[a-z]:$", w):                     # 盘符挂载
                continue
            if p == "/":
                out.append((w, ""))
            elif not (root and (w == root or w.startswith(root + "/"))):    # 根目录之下的子挂载（/bin → .../usr/bin）不收：按根目录还原更准（/usr/bin/x 而不是 /bin/x）
                out.append((w, p))
        out.sort(key=lambda x: -len(x[0]))
    _MSYS_MAP = out
    return out


def msys_root():
    return bool(msys_map()) or None


def unmsys(text):
    """把被 MSYS 改写过的远端路径还原：'C:/Program Files/Git/media/x' → '/media/x'，'C:/Users/me/AppData/Local/Temp/a' → '/tmp/a'，
    'FOO=C:/Program Files/Git/tmp' → 'FOO=/tmp'。没被改写的原样返回。"""
    if not isinstance(text, str) or not text:
        return text
    mp = msys_map()
    if not mp:
        return text
    import re
    for win, posix in mp:
        pat = re.compile(r"(^|=)" + re.escape(win).replace("/", r"[/\\]") + r"(?=[/\\]|$)", re.I)
        m = pat.search(text)
        if not m:
            continue
        rest = text[m.end():].replace("\\", "/")
        out = text[:m.start()] + m.group(1) + posix + rest
        if out == m.group(1):                                # 整个就是根目录
            out = m.group(1) + "/"
        elif out.endswith("="):
            out += "/"
        return out
    return text


_REMOTE_DESTS = ("path", "src", "dst", "paths", "trashed", "original", "remote_dir", "remote", "root", "cwd")


def fix_msys_args(group, ns):
    """group：命令组名（fs / exec）。就地修正 ns 里的远端路径参数。返回改了几个。"""
    if group not in ("fs", "exec") or not msys_root():
        return 0
    n = 0
    for k in _REMOTE_DESTS:
        v = getattr(ns, k, None)
        if isinstance(v, str):
            nv = unmsys(v)
            if nv != v:
                setattr(ns, k, nv)
                n += 1
        elif isinstance(v, list):
            nv = [unmsys(x) for x in v]
            if nv != v:
                setattr(ns, k, nv)
                n += 1
    if group == "exec":                                          # 远端命令的每个词、--env 的值
        for k in ("command", "env"):
            v = getattr(ns, k, None)
            if isinstance(v, list):
                nv = [unmsys(x) for x in v]
                if nv != v:
                    setattr(ns, k, nv)
                    n += 1
    if n:
        import logging
        logging.getLogger("majing.cli").info("已还原 %d 个被 Git Bash 改写的远端路径参数", n)
    return n


def drive_like_remote(ns):
    """还剩下盘符形式（C:/…）的远端路径参数？（可能是 MSYS 改写后没认出来；Windows 主机的路径是 /D:/… 这种，不算）"""
    import re
    vals = []
    for k in _REMOTE_DESTS:
        v = getattr(ns, k, None)
        vals += [v] if isinstance(v, str) else (v if isinstance(v, list) else [])
    return [x for x in vals if isinstance(x, str) and re.match(r"^[A-Za-z]:[/\\]", x)]
