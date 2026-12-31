# -*- coding: utf-8 -*-
"""按文件名、按内容搜索。"""
import re

from . import sshfs_winsearch
from majing.core import localhost
from majing.core.sshconn import _run_long, detect_os
from majing.core.sshpool import exec_client


_SKIP_DIRS = (".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", ".idea", ".mypy_cache", ".pytest_cache", ".tox", "site-packages")


_SEARCH_SECS = 20          # 大盘、网络盘上翻一遍要几分钟：到点就把已经找到的交出去
# 优先用 ripgrep（多线程）：PATH 里的 rg，或者装过 VS Code Remote 的服务器上自带的那份。T：本机不等了，服务器上也别一直翻下去
_PICK_RG = ('RG=$(command -v rg 2>/dev/null || ls -d "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/rg "$HOME"/.vscode-server/bin/*/node_modules/@vscode/ripgrep*/bin/linux-*/rg 2>/dev/null | head -n 1); '
            'T=$(command -v timeout >/dev/null 2>&1 && echo timeout %d)' % (_SEARCH_SECS + 5))


def _search_run(c, cmd, **k):
    """搜索命令固定用 sh 跑：登录 shell 是 zsh 的（Mac 默认就是），通配符没匹配到会放弃整条命令，$T 也不会拆成几个词，结果总是空的。"""
    import shlex
    r = _run_long(c, "sh -c " + shlex.quote(cmd), _SEARCH_SECS, cap=24 * 1024 * 1024, partial=True, **k)
    if r[0] not in (0, -1, 9) and not r[1]:
        raise ValueError("搜索失败：%s" % (r[2].strip()[:200] or r[0]))
    return r


_SEARCH_NOW = {}           # 主机 -> 最近一次内容搜索的编号


def fs_search_files(alias, root, limit=30000):
    """列出 root 下的文件（相对路径），给 Ctrl+P 找文件用；跳过 .git、node_modules 等。partial = 时间到了没翻完。"""
    import shlex
    try:
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.search_files(root, _SKIP_DIRS, int(limit))
        c = exec_client(alias)
        if detect_os(c) == "Windows":
            files, late = sshfs_winsearch.win_search(c, root, "", False, None, None, _SKIP_DIRS, limit, _SEARCH_SECS)
            return {"ok": True, "files": files[:limit], "limitHit": len(files) > limit, "partial": late}
        prune = " -o ".join("-name %s" % shlex.quote(d) for d in _SKIP_DIRS)
        skip = " ".join("-g %s" % shlex.quote("!" + d) for d in _SKIP_DIRS)
        cmd = ("cd %s || exit 9; %s; if [ -n \"$RG\" ]; then $T \"$RG\" --files --hidden --no-ignore --no-messages %s; else $T find . \\( %s \\) -prune -o -type f -print; fi 2>/dev/null | head -n %d"
               % (shlex.quote(root), _PICK_RG, skip, prune, int(limit) + 1))
        code, out, err = _search_run(c, cmd)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        files = [l[2:] if l.startswith("./") else l for l in out.split("\n") if l.strip()]
        if code == -1 and out and not out.endswith("\n"):
            files.pop()                                          # 最后一行可能只收到一半
        return {"ok": True, "files": files[:limit], "limitHit": len(files) > limit, "partial": code == -1}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}


def fs_search_text(alias, root, pattern, regex=False, case=False, word=False, includes=None, excludes=None, limit=3000):
    """在 root 下按内容搜索（grep -rIn）；同一台又搜了新的，旧的马上停。返回 [{path(相对), line(从 1 起), text}]；每个文件最多 200 处，总共 limit 处。"""
    import shlex
    q = shlex.quote
    me = _SEARCH_NOW[alias] = object()
    try:
        if localhost.is_local(alias) and localhost.WIN:
            return localhost.search_text(root, pattern, regex, case, word, includes, excludes, _SKIP_DIRS, int(limit))
        c = exec_client(alias)
        if detect_os(c) == "Windows":
            src = pattern if regex else re.sub(r"([\\^$.|?*+()\[\]{}#])", r"\\\1", pattern)
            rows, late = sshfs_winsearch.win_search(c, root, r"(?<!\w)(?:%s)(?!\w)" % src if word else src, case, includes, excludes, _SKIP_DIRS, limit, _SEARCH_SECS,
                                             stop=lambda: _SEARCH_NOW.get(alias) is not me)
            res = [{"path": a[0], "line": int(a[1]), "text": a[2]} for a in (r.split("\t", 2) for r in rows) if len(a) == 3 and a[1].isdigit()]
            return {"ok": True, "matches": res[:limit], "limitHit": len(res) > limit, "partial": late}
        # 先用 find 挑出要搜的文件（跳过 .git/node_modules 等目录和超过 2MB 的文件，按 include/exclude 通配符过滤），再 4 路并行 grep
        prune = " -o ".join("-name %s" % q(x) for x in _SKIP_DIRS)
        flt = ""
        if includes:
            flt += " \( " + " -o ".join("-name %s" % q(g) for g in includes) + " \)"
        for g in (excludes or []):
            flt += " ! -name %s" % q(g)
        gp = ["grep", "-InH", "--color=never", "-m", "200", "--binary-files=without-match", "-E" if regex else "-F"]
        rg = ["\"$RG\"", "--hidden", "-n", "--no-heading", "--with-filename", "--color", "never", "--max-filesize", "2M", "--max-count", "200", "--no-messages"]
        if regex:
            pass
        else:
            rg.append("-F")
        rg.append("-i" if not case else "-s")
        if not case:
            gp.append("-i")
        if word:
            gp.append("-w"); rg.append("-w")
        for dname in _SKIP_DIRS:
            rg += ["-g", q("!" + dname)]
        for g in (includes or []):
            rg += ["-g", q(g)]
        for g in (excludes or []):
            rg += ["-g", q("!" + g)]
        gp += ["-e", q(pattern)]
        rg += ["-e", q(pattern), "."]
        grep_cmd = "$T find . \( %s \) -prune -o -type f -size -2M%s -print0 2>/dev/null | LC_ALL=C $T xargs -0 -r -P 4 %s" % (prune, flt, " ".join(gp))
        cmd = "cd %s || exit 9; %s; if [ -n \"$RG\" ]; then $T %s; else %s; fi 2>/dev/null | head -n %d" % (q(root), _PICK_RG, " ".join(rg), grep_cmd, int(limit) + 1)
        code, out, err = _search_run(c, cmd, stop=lambda: _SEARCH_NOW.get(alias) is not me)
        if code == 9:
            raise ValueError("打不开这个文件夹。")
        res = []
        for ln in out.split("\n"):
            if not ln:
                continue
            a = ln.split(":", 2)
            if len(a) < 3 or not a[1].isdigit():
                continue
            res.append({"path": a[0][2:] if a[0].startswith("./") else a[0], "line": int(a[1]), "text": a[2][:2000]})
        return {"ok": True, "matches": res[:limit], "limitHit": len(res) > limit, "partial": code == -1}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "error": str(e) if isinstance(e, ValueError) else "搜索失败：%s" % e}
