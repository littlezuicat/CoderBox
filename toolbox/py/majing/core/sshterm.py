# -*- coding: utf-8 -*-
"""内嵌终端：交互式 shell 通道。
对外统一从 majing.core.sshhosts 引用。"""
import re
import shlex
import threading
import time

import paramiko
from majing.core import linkwatch
from majing.settings import settings
from majing.core.sshconf import _LOCK, _put_status
from majing.core.sshconn import _login_stop, _params, _run, connect, detect_os
from majing.core.sshenv import enter_line, switch_line


# ------------------------------------------------------------------ 内嵌命令行（交互式 shell）
_TERMS = {}
_TERM_RINGS = {}          # tid -> {"alias": str, "chunks": deque, "chars": int, "ts": float}


def term_recent_outputs(alias, max_age=3600):
    """返回本机内置终端在该主机上最近的纯文本输出片段列表 [(tid, ts, text), ...]，供本地无-W&B 训练监控复用（0 SSH 开销）。"""
    now = time.time()
    out = []
    with _LOCK:
        for tid, ent in list(_TERM_RINGS.items()):
            if ent["alias"] != alias:
                continue
            if now - ent["ts"] > max_age:
                if tid not in _TERMS:
                    _TERM_RINGS.pop(tid, None)
                continue
            txt = "".join(ent["chunks"])
            if txt.strip():
                out.append((tid, ent["ts"], txt))
    out.sort(key=lambda x: x[1], reverse=True)
    return out


class _TermCodec:
    """交互 shell 的编解码。Windows 上 exec 通道里 chcp 报的代码页（常是 936/GBK）和交互 shell 实际输出的编码可能不一样
    （新版 Windows 的 ConPTY 常直接输出 UTF-8，按 GBK 解就成了“鍏”这种乱码）。所以第一次出现非 ASCII 字节时判断一次：
    是合法 UTF-8 就按 UTF-8，否则按代码页，之后固定。Linux 不猜，按 locale 声明的编码。"""

    def __init__(self, enc, auto):
        import codecs
        self._codecs = codecs
        self.enc, self.auto = enc, auto
        self.mode = None if auto else enc
        self.dec = None if auto else codecs.getincrementaldecoder(enc)("replace")

    def decode(self, data):
        if self.mode is None:
            if all(b < 0x80 for b in data):
                return data.decode("ascii")
            probe = self._codecs.getincrementaldecoder("utf-8")("strict")
            try:
                txt = probe.decode(data, False)                    # 允许末尾被切在多字节字符中间
                self.mode, self.dec = "utf-8", self._codecs.getincrementaldecoder("utf-8")("replace")
                return self.dec.decode(data, False) if txt is not None else ""
            except UnicodeDecodeError:
                self.mode, self.dec = self.enc, self._codecs.getincrementaldecoder(self.enc)("replace")
        return self.dec.decode(data)

    def encode(self, text):
        return text.encode(self.mode or self.enc, "replace")


def _encoding(alias, c):
    """问编码要跑一遍对方的登录脚本，装了 conda 的常要一两秒。问到过就记住：开终端直接用，后台再问一遍，变了下次生效。没问成的不记。"""
    p = _params(alias)
    if p.get("local"):                                       # 自己的服务端收发都是 UTF-8，不看控制台代码页
        return "utf-8", False, False
    key = "%s@%s:%s" % (p.get("user"), p.get("host"), p.get("port"))

    def ask():
        r = _remote_encoding(c)
        known = settings.get("term_enc", {})
        if r and known.get(key) != list(r):
            settings.set("term_enc", {**known, key: list(r)})
        return r

    old = settings.get("term_enc", {}).get(key)
    if not old:
        return ask() or ("utf-8", False, False)
    t = threading.Timer(3, ask)                              # 先让终端把欢迎语和提示符出完
    t.daemon = True
    t.start()
    return tuple(old)


def _remote_encoding(c):
    """交互 shell 的字符编码与 Windows OpenSSH 提示符探测，返回 (编码名, 是否需要强制 UTF-8, 是否去掉 Windows OpenSSH 默认的 user@host 提示符前缀)，没问成返回 None。
    Windows 的 OpenSSH 按控制台代码页输出（中文系统是 GBK/cp936），且 sshd 会强行注入 PROMPT=user@host $P$G；
    Linux 看登录 shell 的 locale：UTF-8 → 不动；GBK/GB2312/GB18030 → 按 gb18030 解码；POSIX/ASCII → 开 shell 时要求用 UTF-8。"""
    import codecs
    try:
        if detect_os(c) != "Windows":
            _, out, _ = _run(c, '"${SHELL:-sh}" -lc "locale charmap" 2>/dev/null', 8)
            cm = out.strip().upper()
            if not cm or cm.startswith("UTF"):
                return "utf-8", False, False
            if cm.startswith("ANSI_X3.4") or cm in ("ASCII", "POSIX", "C"):
                return "utf-8", True, False
            if cm in ("GBK", "GB2312", "GB18030", "CP936"):
                return "gb18030", False, False
            try:
                codecs.lookup(cm)
                return cm.lower(), False, False
            except LookupError:
                return "utf-8", False, False
        _, out, _ = _run(c, "chcp & echo __MJ_P__%PROMPT%", 8)
        m_p = re.search(r"__MJ_P__([^\r\n]+)", out)
        pr = m_p.group(1).strip() if m_p else ""
        # Windows OpenSSH sshd 默认以 cmd.exe 启动并把 PROMPT 设成 "user@HOST $P$G"；
        # 仅当 %PROMPT% 真正被 cmd 展开且符合 "user@host $P$G" 形态时启用精简提示符（不影响 PowerShell/Git Bash 及自定义 PROMPT）
        clean_prompt = bool(pr and pr != "%PROMPT%" and re.match(r"^\S+@\S+\s+\$P\$G$", pr, re.IGNORECASE))
        m = re.search(r"(\d{3,5})", out.split("__MJ_P__", 1)[0])
        if m:
            name = "cp" + m.group(1)
            codecs.lookup(name)
            return ("utf-8" if m.group(1) == "65001" else name), False, clean_prompt
        return "utf-8", False, clean_prompt
    except Exception:
        return None


def term_open(alias, cols, rows, on_data, on_close):
    """在应用里开一个到主机的交互 shell。on_data(id, 文本) / on_close(id, 原因, 是否正常退出) 在后台线程里回调。返回 {ok, id, error}。
    正常退出 = shell 自己结束了（用户敲 exit、服务器发回退出码，连接还在）；否则是连接断了（对方重启/网络断），界面会自动重连。"""
    import codecs
    import uuid
    try:
        c, via = connect(_params(alias))
        linkwatch.watch(c.get_transport(), grace=linkwatch.GRACE_TERM)
        enc, force_utf8, win_clean_prompt = _encoding(alias, c)
        chan = c.get_transport().open_session()
        env_ok = True
        if force_utf8:
            try:
                chan.set_environment_variable("LANG", "C.UTF-8")          # 服务器没开放 AcceptEnv 的话会被拒，下面再用命令补
            except Exception:
                env_ok = False
        chan.get_pty(term="xterm-256color", width=max(int(cols), 20), height=max(int(rows), 5))
        if win_clean_prompt:
            chan.exec_command("cmd.exe /k prompt $P$G")
        else:
            chan.invoke_shell()
        clears = 0                                                    # 替用户敲了几条带清屏的命令：界面重连时等它们跑完再显示
        if force_utf8 and not env_ok:
            clears += 1
            chan.send(b" export LANG=C.UTF-8 2>/dev/null; clear\r")
        line = enter_line(alias)                                      # 用户在「环境」里选过：新终端先进那个环境，掉线重连也一样
        if line:
            clears += 1
            chan.send(line.encode(enc, "replace") + b"\r")
    except ConnectionError as e:
        _put_status(alias, {"ok": False, "error": str(e)})
        return {"ok": False, "error": str(e), "conn": True, "stop": _login_stop(e)}
    except Exception as e:
        return {"ok": False, "error": "打开命令行失败：%s" % e}
    tid = uuid.uuid4().hex[:8]
    codec = _TermCodec(enc, enc.startswith("cp") and enc != "cp65001")
    from collections import deque as _deque
    with _LOCK:
        _TERMS[tid] = (c, chan, codec)
        ring = _TERM_RINGS[tid] = {"alias": alias, "chunks": _deque(maxlen=400), "chars": 0, "ts": time.time()}

    def pump():
        reason = ""
        try:
            while True:
                data = chan.recv(32768)
                if not data:
                    break
                txt = codec.decode(data)
                if txt:
                    with _LOCK:
                        ring["chunks"].append(txt)
                        ring["chars"] += len(txt)
                        ring["ts"] = time.time()
                        while ring["chars"] > 65536 and len(ring["chunks"]) > 1:
                            ring["chars"] -= len(ring["chunks"].popleft())
                    on_data(tid, txt)
        except Exception as e:
            reason = str(e)
        finally:
            try:                                              # 收到过退出码，或连接本身还活着 → shell 正常结束；否则是掉线
                exited = chan.exit_status != -1                # 真收到了退出码（掉线时 paramiko 也会置 status_event，所以不能看它）
                if not exited:                                # paramiko 掉线时先唤醒通道、后标记连接失效，稍等再看
                    tr = c.get_transport()
                    t_end = time.time() + 0.5
                    while tr and tr.is_active() and time.time() < t_end:
                        time.sleep(0.05)
                    exited = bool(tr and tr.is_active())
            except Exception:
                exited = False
            with _LOCK:
                _TERMS.pop(tid, None)
                ring["ts"] = time.time()
            try:
                c.close()
            except Exception:
                pass
            on_close(tid, reason, exited)

    threading.Thread(target=pump, daemon=True).start()
    return {"ok": True, "id": tid, "via": via, "clears": clears}


def term_input(tid, data):
    ent = _TERMS.get(tid)
    if not ent:
        return False
    try:
        ent[1].send(ent[2].encode(data))
        return True
    except Exception:
        return False


# 这条连接开着的 shell 是不是在前台（= 停在提示符上）。每个终端单独一条连接，所以 sshd 底下带终端的子进程就是它；拿不准一律不输出
_AT_PROMPT = r"""P=$PPID; case "$(cat /proc/$P/comm 2>/dev/null)" in sshd*) ;; *) P=$(sed 's/^.*) //' /proc/$P/stat | cut -d' ' -f2);; esac
cat /proc/[0-9]*/stat 2>/dev/null | awk -v P="$P" '{sub(/^.*\) /,""); if($2==P && $5!=0){n++; if($3==$6)k++}} END{if(n==1&&k==1)print "MJIDLE"}'"""


def at_prompt(tid):
    ent = _TERMS.get(tid)
    try:
        return bool(ent) and "MJIDLE" in _run(ent[0], "sh -c " + shlex.quote(_AT_PROMPT), 5)[1]
    except Exception:                                        # noqa: BLE001
        return False


def term_follow_env(alias, sure, ask):
    """换了环境：把开着的终端也换过去。sure = 界面确定闲着的；ask = 敲过字的，先查是不是停在提示符上。返回换了哪些。绝不往正在跑的程序里送字。"""
    line = switch_line(alias)
    if not line:
        return []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(4) as ex:
        ids = list(sure) + [t for t, ok in zip(ask, ex.map(at_prompt, ask)) if ok]
    return [t for t in ids if term_input(t, line + "\r")]


def term_resize(tid, cols, rows):
    ent = _TERMS.get(tid)
    if ent:
        try:
            ent[1].resize_pty(width=max(int(cols), 20), height=max(int(rows), 5))
        except Exception:
            pass
    return True


def term_close(tid):
    ent = _TERMS.get(tid)
    if ent:
        try:
            ent[1].close()
            ent[0].close()
        except Exception:
            pass
    return True


def term_close_alias(alias):
    """关闭指定主机的所有内置交互终端并清理输出缓冲。"""
    alias = (alias or "").strip()
    if not alias:
        return 0
    with _LOCK:
        tids = [tid for tid, ring in list(_TERM_RINGS.items()) if ring.get("alias") == alias]
        ents = []
        for tid in tids:
            ent = _TERMS.pop(tid, None)
            if ent:
                ents.append(ent)
            _TERM_RINGS.pop(tid, None)
    for ent in ents:
        try:
            ent[1].close()
        except Exception:                                    # noqa: BLE001
            pass
        try:
            ent[0].close()
        except Exception:                                    # noqa: BLE001
            pass
    return len(ents)
