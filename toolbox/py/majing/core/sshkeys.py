# -*- coding: utf-8 -*-
"""通用密钥：生成、写到对方、验证免密登录。
对外统一从 majing.core.sshhosts 引用。"""
import base64
import logging
import os
import re
import shlex
import socket
import subprocess
import sys

import paramiko
from majing.core.sshconf import KEY_NAME, clear_password, key_path, list_hosts, set_identity
from majing.core.sshconn import NeedLoginError, _params, _run, bind_relay_key, connect, detect_os, is_share_relay, share_state

log = logging.getLogger("majing.ssh")


# ------------------------------------------------------------------ 通用密钥
def key_status():
    kp = key_path()
    if not (os.path.isfile(kp) and os.path.isfile(kp + ".pub")):
        return {"exists": False, "path": kp}
    try:
        pk = paramiko.PKey.from_path(kp)
        fp = "SHA256:" + __import__("base64").b64encode(__import__("hashlib").sha256(pk.asbytes()).digest()).decode().rstrip("=")
    except Exception:
        fp = ""
    return {"exists": True, "path": kp, "fingerprint": fp}


def _my_sid():
    """当前用户的 SID。用 SID 授权最稳：用户名和电脑名相同（比如都叫 zuicat）时，按名字授权会授给电脑账户。"""
    r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, creationflags=0x08000000, timeout=15)
    m = re.search(r'S-1-[0-9-]+', r.stdout)
    return m.group(0) if m else None


def _lock_down(path):
    """私钥只让当前用户读写（OpenSSH 要求；Windows 上去掉继承、只授权给自己，POSIX 上 chmod 600）。"""
    try:
        if sys.platform == "win32":
            sid = _my_sid()
            if not sid:
                return
            flags = 0x08000000
            subprocess.run(["icacls", path, "/grant:r", "*%s:F" % sid], capture_output=True, creationflags=flags, timeout=15)
            subprocess.run(["icacls", path, "/inheritance:r"], capture_output=True, creationflags=flags, timeout=15)
            try:
                with open(path, "rb") as f:
                    f.read(1)
            except OSError:                        # 收紧后自己都读不了：恢复默认权限，宁可宽一点也别把密钥锁死
                subprocess.run(["icacls", path, "/reset"], capture_output=True, creationflags=flags, timeout=15)
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def ensure_key():
    """没有通用密钥就生成一对（私钥 + .pub 两个文件）；已有就原样返回。每台设备各用各的，不同步。"""
    st = key_status()
    if st["exists"]:
        return st
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    k = ed25519.Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    comment = re.sub(r"[^A-Za-z0-9._-]", "", "claude-toolbox@" + socket.gethostname())
    kp = key_path()
    with open(kp, "wb") as f:
        f.write(priv)
    _lock_down(kp)
    with open(kp + ".pub", "w", encoding="ascii", newline="\n") as f:
        f.write("%s %s\n" % (pub, comment))
    return key_status()


def _pub_line():
    with open(key_path() + ".pub", encoding="ascii") as f:
        return f.read().strip()


_SH = ("umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys; "
       "if [ -s ~/.ssh/authorized_keys ] && [ -n \"$(tail -c1 ~/.ssh/authorized_keys)\" ]; then echo >> ~/.ssh/authorized_keys; fi; "
       "grep -qxF '{k}' ~/.ssh/authorized_keys || echo '{k}' >> ~/.ssh/authorized_keys")
# sshd 的 AuthorizedKeysFile 不是默认位置时（Featurize 等云平台指到 ~/work/.ssh/authorized_keys，重装系统盘也留得住），公钥写在 ~/.ssh 里 sshd 根本不读。
# 读 sshd 配置里第一条 AuthorizedKeysFile（sshd 也是第一条生效），把公钥补写到家目录下的那几个文件里；只写家目录下的，别的路径不碰。
_SH_AKF = (r"""umask 077; H=$(cd ~ && pwd); U=$(id -un); """
           r"""L=$( (cat /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config 2>/dev/null; /usr/sbin/sshd -T 2>/dev/null | sed 's/^authorizedkeysfile /AuthorizedKeysFile /') """
           r"""| grep -iE '^[[:space:]]*AuthorizedKeysFile[[:space:]]' | head -n1 | sed -E 's/^[[:space:]]*[Aa]uthorized[Kk]eys[Ff]ile[[:space:]]+//' ); """
           r"""for f in $L; do f=$(printf '%s' "$f" | sed "s|%h|$H|g; s|%u|$U|g; s|%%|%|g"); case "$f" in /*) ;; *) f="$H/$f";; esac; """
           r"""case "$f" in "$H"/*) ;; *) continue;; esac; [ "$f" = "$H/.ssh/authorized_keys" ] && continue; """
           r"""d=$(dirname "$f"); [ -d "$d" ] || { mkdir -p "$d" && chmod 700 "$d"; }; touch "$f"; chmod 600 "$f"; """
           r"""if [ -s "$f" ] && [ -n "$(tail -c1 "$f")" ]; then echo >> "$f"; fi; """
           r"""grep -qxF '{k}' "$f" || echo '{k}' >> "$f"; echo "AKF:$f"; done""")
_PS = ("$k='{k}'; $d=Join-Path $env:USERPROFILE '.ssh'; New-Item -ItemType Directory -Force $d | Out-Null; "
       "$f=Join-Path $d 'authorized_keys'; if(-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch -Pattern $k -Quiet)) {{ Add-Content -Path $f -Value $k -Encoding ascii }}")
_PS_ADMIN = ("$k='{k}'; $f='C:\\ProgramData\\ssh\\administrators_authorized_keys'; "
             "if(-not (Test-Path $f) -or -not (Select-String -Path $f -SimpleMatch -Pattern $k -Quiet)) {{ Add-Content -Path $f -Value $k -Encoding ascii }}; "
             "icacls $f /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null")


def _ps_cmd(script):
    """把 PowerShell 脚本做成 -EncodedCommand：不管对方默认 shell 是 cmd 还是 PowerShell，都不会被引号/变量展开搞坏
    （以前直接拼 -Command "..."，对方默认 shell 是 PowerShell 时 $k 等变量先被外层展开，脚本变成乱码并卡住等输入）。"""
    import base64
    return "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + base64.b64encode(("$ErrorActionPreference='Stop'; " + script).encode("utf-16-le")).decode("ascii")


def _install_pub(c, pub, os_name):
    if os_name != "Windows":
        code, _, err = _run(c, _SH.format(k=pub))
        if code != 0:
            raise ConnectionError("写入对方 authorized_keys 失败：%s" % (err.strip() or code))
        return
    code, out, err = _run(c, _ps_cmd(_PS.format(k=pub)), 40)
    log.info("  Windows 写 authorized_keys：code=%s out=%r err=%r", code, out.strip()[:200], err.strip()[:300])
    if code != 0:
        raise ConnectionError("写入对方 authorized_keys 失败：%s" % (err.strip() or code))


_SH_WHERE = (r"""H=$(cd ~ && pwd); U=$(id -un); """
             r"""L=$( (cat /etc/ssh/sshd_config.d/*.conf /etc/ssh/sshd_config 2>/dev/null; /usr/sbin/sshd -T 2>/dev/null | sed 's/^authorizedkeysfile /AuthorizedKeysFile /') """
             r"""| grep -iE '^[[:space:]]*AuthorizedKeysFile[[:space:]]' | head -n1 | sed -E 's/^[[:space:]]*[Aa]uthorized[Kk]eys[Ff]ile[[:space:]]+//' ); """
             r"""for f in .ssh/authorized_keys $L; do f=$(printf '%s' "$f" | sed "s|%h|$H|g; s|%u|$U|g; s|%%|%|g"); case "$f" in /*) ;; *) f="$H/$f";; esac; """
             r"""case "$f" in "$H"/*) ;; *) continue;; esac; grep -qF '{k}' "$f" 2>/dev/null && echo "AKF:$f"; done; true""")
# 先写临时文件核对行数再整体替换；File.Replace 保留原文件的权限，administrators_authorized_keys 权限一变 sshd 就不认了
_PS_REMOVE = ("$k='{k}'; foreach($f in @((Join-Path $env:USERPROFILE '.ssh\\authorized_keys'),'C:\\ProgramData\\ssh\\administrators_authorized_keys')){{ "
              "try{{ if(-not (Test-Path $f)){{ continue }}; $a=@([IO.File]::ReadAllLines($f)); $b=@($a | Where-Object {{ $_.IndexOf($k) -lt 0 }}); "
              "if($b.Count -eq $a.Count){{ continue }}; $t=$f+'.mjtmp'; [IO.File]::WriteAllLines($t,[string[]]$b); "
              "if(@([IO.File]::ReadAllLines($t)).Count -ne $b.Count){{ throw 'short' }}; [IO.File]::Replace($t,$f,[NullString]::Value) }}catch{{ [Console]::Error.WriteLine($_) }} }}")


def _remove_pub(c, blob, os_name):
    """从对方的 authorized_keys 里去掉本机这把公钥那一行，别的行原样不动。"""
    if os_name == "Windows":
        _, _, err = _run(c, _ps_cmd(_PS_REMOVE.format(k=blob)), 30)
        if err.strip():
            log.info("  Windows 去掉公钥：%s", err.strip()[:300])
        return
    from majing.core.sshfs import _read_all, _safe_write
    paths = {x[4:] for x in _run(c, _SH_WHERE.replace("{k}", blob), 15)[1].splitlines() if x.startswith("AKF:")}
    if not paths:
        return
    sftp = c.open_sftp()
    try:
        for path in sorted(paths):
            old = _read_all(sftp, path, sftp.stat(path).st_size)
            _safe_write(sftp, path, b"".join(x for x in old.splitlines(True) if blob.encode() not in x))
    finally:
        sftp.close()


def revoke_key(p):
    """撤掉本机在这台主机上的免密登录（p 是 _params 的结果）。必须先能用密码登录才撤：不然自己以后也进不去了。没撤成就抛 ConnectionError。"""
    if not p.get("password"):
        raise ConnectionError("没有保存密码，撤掉密钥就再也登不上了")
    blob = _pub_line().split()[1]
    c, _ = connect(p, timeout=8, use_key=False)
    try:
        _remove_pub(c, blob, detect_os(c))
        if _verify_key({**p, "addrs": [c.tb_addr]}):
            raise ConnectionError("去掉公钥后仍然能用密钥登录")
    except ConnectionError:
        raise
    except Exception as e:                                   # noqa: BLE001
        raise ConnectionError(str(e) or type(e).__name__)
    finally:
        c.close()
    log.info("已撤掉本机在 %s 上的免密登录", p.get("alias"))


def _verify_key(p):
    q = {**p, "password": ""}
    q["identity"] = key_path()
    try:
        c, via = connect(q, timeout=8, use_password=False)
        c.close()
        return via == "key"
    except ConnectionError as e:
        log.info("  验证通用密钥登录：不行（%s）", e)
        return False


def setup_key_for(alias, on_step=None):
    """给一个主机配上通用密钥：写公钥、验证能用密钥登录、把 ssh config 里的 IdentityFile 指向它。返回 {ok, error, note}。"""
    log.info("配置通用密钥 [%s] 开始", alias)
    p = _params(alias)
    st = ensure_key()
    log.info("  通用密钥：%s 指纹 %s；该主机地址池 %s，当前 identity=%r", st.get("path"), st.get("fingerprint"), [(x["host"], x["port"]) for x in p.get("addrs", [])], p.get("identity"))
    if on_step:
        on_step("key_login")
    try:
        c, via = connect(p, timeout=10)
    except ConnectionError as e:
        log.warning("  第1步 用现有凭据登录失败：%s", e)
        return {"ok": False, "error": "先要能登录这台主机才能配密钥：%s" % e}
    log.info("  第1步 已用 %s 登录（走 %s:%s）", via, c.tb_addr["host"], c.tb_addr["port"])
    p = {**p, "addrs": [c.tb_addr]}            # 后面的验证只走刚才连上的这个地址，不再重复等内网超时
    relay_conn = is_share_relay(c.tb_addr["host"], c.tb_addr["port"])
    try:
        os_name = detect_os(c)
        log.info("  第2步 对方系统：%s", os_name)
        if relay_conn:
            b = bind_relay_key(key_path())
            log.info("  第2b步 公钥已绑定到工具箱账号 %s", b.get("username") or "")
        pub = _pub_line()
        key_added = False
        # 对方把我加成了成员：公钥绑到账号上就能登，不用往他那边写
        if (via == "key" or (relay_conn and share_state(c).get("member"))) and _verify_key(p):
            log.info("  通用密钥本来就能登录，跳过写入")
        else:
            if on_step:
                on_step("key_write")
            _install_pub(c, pub, os_name)
            key_added = True
            log.info("  第3步 公钥已写入 authorized_keys")
            if on_step:
                on_step("key_verify")
            ok = _verify_key(p)
            if not ok and os_name == "Windows" and not relay_conn:
                code, out, err = _run(c, _ps_cmd(_PS_ADMIN.format(k=pub)), 40)
                log.info("  第3b步 Windows 管理员组：写 administrators_authorized_keys code=%s out=%r err=%r", code, out.strip()[:200], err.strip()[:300])
                ok = _verify_key(p)
            if not ok and os_name != "Windows" and not relay_conn:
                code, out, err = _run(c, "sh -c " + shlex.quote(_SH_AKF.replace("{k}", pub)), 20)
                paths = [x[4:] for x in out.splitlines() if x.startswith("AKF:")]
                log.info("  第3c步 sshd 指定的 AuthorizedKeysFile：补写 %s code=%s err=%r", paths, code, err.strip()[:200])
                if paths:
                    ok = _verify_key(p)
            if not ok:
                log.warning("  第4步 写入后用通用密钥仍然登录不上")
                return {"ok": False, "error": "公钥已写入，但用密钥登录没成功。对方 sshd 可能不允许公钥登录，或目录权限不对。"}
            log.info("  第4步 用通用密钥登录验证通过")
    except NeedLoginError as e:
        log.warning("  配置密钥需先登录：%s", e)
        return {"ok": False, "need_login": True, "error": str(e)}
    except ConnectionError as e:
        log.warning("  配置过程出错：%s", e)
        return {"ok": False, "error": str(e)}
    except Exception as e:
        log.exception("  配置过程异常")
        return {"ok": False, "error": "配置出错：%s" % e}
    finally:
        c.close()
    ident = "~/.ssh/" + KEY_NAME
    if p.get("identity") != ident:
        set_identity(alias, ident)
        log.info("  第5步 ssh config 里的 IdentityFile 改为 %s", ident)
    if relay_conn:
        clear_password(alias)
        log.info("  第5b步 已清除共享一次性密码（改用密钥登录）")
    log.info("配置通用密钥 [%s] 完成", alias)
    return {"ok": True, "key_added": key_added}


def setup_key_all(progress=None):
    """给所有已配置的主机配同一把密钥。主机没密码又连不上的会跳过。返回 [{alias, ok, error}]。"""
    st = ensure_key()
    out = []
    hosts = list_hosts()
    for i, h in enumerate(hosts):
        if progress:
            progress(i, len(hosts), h["alias"])
        r = setup_key_for(h["alias"])
        out.append({"alias": h["alias"], "ok": r["ok"], "error": r.get("error", "")})
    return {"key": st, "results": out}
