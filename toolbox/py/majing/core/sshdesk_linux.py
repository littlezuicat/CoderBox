# -*- coding: utf-8 -*-
"""Linux 被控端：把 RustDesk 拉起来、设一次性密码、画悬浮栏。"""
import json
import shlex
import time

from . import sshdesk_caller
from majing.core.sshconn import _run_stdin


# 每台 Linux 主机这次运行里一直用同一个随机密码：它的 RustDesk 每次远控结束都重启，新下发的密码还没落盘就会被旧的盖掉，
# 每次都换的话，关了马上再开会报“密码错误”
_LINUX_PW = {}
_LINUX_SUDO = "S=''; [ \"$(id -u)\" = 0 ] || ! sudo -n true 2>/dev/null || S='sudo -n'; "


def _linux_rd_up():
    """对方的 RustDesk 没在跑就替他启动（主机重启过、开机自启被关掉时就是这样），起不来回 RD_STOPPED。
    只 start 不 enable：开机要不要自启是对方自己的设置。"""
    return (
        "if ! pgrep -f '[r]ustdesk --(service|server)' >/dev/null 2>&1; then "
        + _LINUX_SUDO +
        "$S systemctl --no-ask-password start rustdesk >/dev/null 2>&1 && "
        "for i in 1 2 3 4 5 6 7 8 9 10 11 12; do pgrep -f '[r]ustdesk --server' >/dev/null 2>&1 && break; sleep 0.5; done; "
        "pgrep -f '[r]ustdesk --(service|server)' >/dev/null 2>&1 || { echo RD_STOPPED; exit 0; }; sleep 1; fi; "
    )


def _linux_set_pw(pw):
    """下发会话密码的命令。RustDesk 正在重启时设不进去，但退出码照样是 0，只能看它有没有说 Done。
    密码从标准输入交给 sudo 里面的 sh：直接写在 sudo 后面会被记进对方的系统日志。"""
    return (
        "PWOK=0; " + _LINUX_SUDO +
        "for i in 1 2 3 4 5; do O=$(echo %s | $S sh -c 'read -r P; rustdesk --password \"$P\"' 2>&1); "
        "case \"$O\" in *Done*) PWOK=1; break;; *rivilege*) break;; esac; sleep 0.4; done; "
    ) % pw


def _launch_linux_rdesk_hud(c, caller_name, caller_avatar):
    """在远端 Linux X11 桌面后台拉起码境控制悬浮栏并隐藏 RustDesk 原生 --cm 弹窗（零额外安装包、不阻塞连接启动）。"""
    try:
        from majing.core import rdesk_hud
        av_b64, av_sz = sshdesk_caller._local_caller_avatar_rgb(caller_avatar)
        payload = json.dumps({
            "ver": rdesk_hud.LINUX_HUD_VER,
            "info": {
                "name": str(caller_name or "码境用户").strip() or "码境用户",
                "avatar_rgb": av_b64,
                "avatar_size": av_sz,
                "brand_logo_png": rdesk_hud.brand_logo_png_b64(),
                "ts": time.time(),
            },
            "script": rdesk_hud.LINUX_HUD_SCRIPT,
        }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        boot = (
            "import json,os,signal,subprocess,sys; "
            "d=json.loads(sys.stdin.read()); "
            "cd=os.path.join(os.path.expanduser('~'),'.cache'); os.makedirs(cd,exist_ok=True); "
            "ip=os.path.join(cd,'majing_rdesk_hud.json'); sp=os.path.join(cd,'majing_rdesk_hud.py'); pp=os.path.join(cd,'majing_rdesk_hud.pid'); "
            "tp=ip+'.tmp'; open(tp,'w',encoding='utf-8').write(json.dumps(d['info'],ensure_ascii=False)); os.replace(tp,ip); "
            "tag='# MAJING_LINUX_HUD_VER='+str(d['ver']); "
            "need_write=(not os.path.isfile(sp)) or (tag not in open(sp,encoding='utf-8',errors='ignore').read(256)); "
            "need_write and open(sp,'w',encoding='utf-8').write(d['script']); "
            "alive=False\n"
            "if os.path.isfile(pp) and not need_write:\n"
            "  try:\n"
            "    pid=int(open(pp).read().strip()); os.kill(pid,0); alive=True\n"
            "  except Exception: pass\n"
            "if not alive:\n"
            "  subprocess.Popen(['python3',sp],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)\n"
        )
        _run_stdin(c, "python3 -c " + shlex.quote(boot), payload, timeout=10)
    except Exception:                                        # noqa: BLE001
        pass
