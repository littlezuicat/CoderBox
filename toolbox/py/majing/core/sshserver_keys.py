# -*- coding: utf-8 -*-
"""共享用到的本机数据：成员名单、更新重启接着共享、临时公钥、设备 ID、主机密钥。"""
import json
import logging
import os
import secrets
import subprocess
import sys
import time
import paramiko

from majing.core import sharetunnel


NOWIN = 0x08000000 if sys.platform == "win32" else 0


def _gen_temp_pw():
    """6 位数字，好念好输。只有一百万种，全靠 ShareServer.join_pw_done 限制试错次数，别单独拿去用。"""
    return "%06d" % secrets.randbelow(1000000)


log = logging.getLogger("majing.share")
_KEY_TYPES = ("ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
              "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")
RESUME_SECS = 300             # 更新重启最多隔这么久还接着共享


def _approved_path():
    return os.path.join(_data_dir(), "share_approved.json")


def _clear_approved_file():
    """删掉旧版存在硬盘上的已授权名单（现在授权只在内存里）。"""
    try:
        os.remove(_approved_path())
    except OSError:
        pass


def _members_path():
    return os.path.join(_data_dir(), "share_members.json")


def _load_members():
    """长期成员 {uid: {uid, name, ts}}：在这台电脑上点过「加为成员」的人，一直能连，直到被移除。
    2.1 及以前按账号记的（uid 不是公钥哈希）认不出是哪台电脑，不再算。"""
    try:
        with open(_members_path(), encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): v for k, v in d.items() if str(k).startswith("k:") and isinstance(v, dict) and v.get("name")}
    except FileNotFoundError:
        return {}
    except Exception as e:                                   # noqa: BLE001
        log.warning("成员名单读不出来，这次当作没有成员：%s", e)
        return {}


def _save_members(d):
    p = _members_path()
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def _resume_path():
    return os.path.join(_data_dir(), "share_resume.json")


def _take_resume():
    """更新重启前存下的共享状态，读一次就删。隔太久才启动的不算：不能过了半天一打开就悄悄在共享。"""
    try:
        with open(_resume_path(), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        d = None
    try:
        os.remove(_resume_path())
    except OSError as e:                                     # 删不掉就不用：不然下次启动又会恢复一遍
        log.warning("共享状态文件删不掉，这次不恢复共享：%s", e)
        return None
    try:
        return d if 0 <= time.time() - float(d["t"]) <= RESUME_SECS else None
    except (TypeError, KeyError, ValueError):
        return None


def _drop_unattended_password():
    """旧版的长期密码（知道就能一直连进来）已经取消，把留在硬盘上的那份删掉。"""
    try:
        os.remove(os.path.join(_data_dir(), "share_unattended.json"))
        log.info("长期密码已取消，已删除旧版保存的长期密码")
    except OSError:
        pass


def _kill_tree(p):
    """结束一条命令和它带起来的子进程。"""
    if p.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=8, creationflags=NOWIN)
        else:
            os.killpg(p.pid, 9)                              # 别人的命令用 start_new_session 启动，进程组号就是它的 pid
    except Exception:                                        # noqa: BLE001
        pass
    try:
        p.kill()
    except OSError:
        pass


def _auth_keys_path():
    d = os.environ.get("CLAUDE_SSH_DIR") or os.path.join(os.path.expanduser("~"), ".ssh")
    return os.path.join(d, "authorized_keys")


def _temp_keys_state_path():
    return os.path.join(_data_dir(), "share_temp_keys.json")


def _extract_key_blob(line):
    """从 authorized_keys 一行里提取 "<类型> <base64>"；注释/空行返回 None。"""
    s = (line or "").lstrip("\ufeff").strip()
    if not s or s.startswith("#"):
        return None
    parts = s.split()
    for i, tok in enumerate(parts):
        if tok in _KEY_TYPES and i + 1 < len(parts):
            return "%s %s" % (tok, parts[i + 1])
    return None


def _authorized_blobs():
    p = _auth_keys_path()
    out = set()
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                b = _extract_key_blob(line)
                if b:
                    out.add(b)
    except OSError:
        pass
    return out


def _snapshot_auth_keys():
    """开始共享时记录原有的 authorized_keys 快照，结束/崩溃恢复时只删除共享期间新增的公钥，绝不动用户原有的密钥。
    只在有临时的人在的时候记（见 _approve_locked）：一直记着的话，用户自己平时加的公钥会被一起删掉。"""
    p = _auth_keys_path()
    state = {"existed": os.path.exists(p), "base_blobs": sorted(_authorized_blobs())}
    sp = _temp_keys_state_path()
    tmp = sp + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, sp)
    except OSError as e:
        log.warning("保存共享密钥快照失败：%s", e)


def cleanup_temp_keys():
    """删除本次共享期间写入 authorized_keys 的临时公钥（保留开启共享前已有的公钥）。返回删除条数。"""
    sp = _temp_keys_state_path()
    if not os.path.exists(sp):
        return 0
    try:
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:                                        # noqa: BLE001
        st = None
    removed = 0
    if isinstance(st, dict):
        existed = bool(st.get("existed"))
        base = set(st.get("base_blobs") or [])
        ak = _auth_keys_path()
        if os.path.exists(ak):
            try:
                with open(ak, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                kept = []
                for line in lines:
                    b = _extract_key_blob(line)
                    if b is not None and b not in base:
                        removed += 1
                    else:
                        kept.append(line)
                if removed:
                    if not existed and not any(x.strip() for x in kept):
                        os.remove(ak)
                    else:
                        tmp = ak + ".tmp-share"
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.writelines(kept)
                        os.replace(tmp, ak)
                    log.info("共享关闭：已自动删除 %d 把临时配置的 SSH 公钥", removed)
            except OSError as e:
                log.warning("清理共享临时公钥失败：%s", e)
    try:
        os.remove(sp)
    except OSError:
        pass
    return removed


def get_device_id():
    """获取（必要时自动生成）本机的固定 9 位数字用户 ID，设置页与共享页共用。"""
    return sharetunnel.device_id(_host_key())


def _data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return d


def _host_key():
    """固定的主机密钥（别人第一次连时记住指纹，之后不会因为重开服务而报“指纹变了”）。"""
    path = os.path.join(_data_dir(), "share_host_ed25519")
    if not os.path.exists(path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
        k = ed25519.Ed25519PrivateKey.generate()
        with open(path, "wb") as f:
            f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        from majing.core import sshhosts
        sshhosts._lock_down(path)
    return paramiko.PKey.from_path(path)
