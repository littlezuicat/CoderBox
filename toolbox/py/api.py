# -*- coding: utf-8 -*-
"""前端（React）能调用的全部后端功能。pywebview 会把本类的公开方法暴露成 window.pywebview.api.<方法>；
以下划线开头的是内部实现，不会暴露。后端 → 前端的推送统一走 emit(type, data) → window.__emit(type, data)。
这里只有启动、退出和公用的几样；各块功能在 majing/apis/ 下，一块一个文件。"""
import contextlib
import json
import logging
import threading
import time

from majing.apis.chrome import ChromeApi
from majing.apis.desktop import DesktopApi
from majing.apis.deskwin import DesktopWindowApi
from majing.apis.files import RemoteFilesApi
from majing.apis.hosts import HostsApi
from majing.apis.macwin import MacWindowApi
from majing.apis.monitor import MonitorApi
from majing.apis.share import ShareApi
from majing.apis.system import SystemApi
from majing.apis.tools import ToolsApi
from majing.apis.update import UpdateApi
from majing.apis.vscode import VscodeApi
from majing.apis.window import WindowApi
from majing.core import gpumon, pyls, pylsetup, rdesk, sshagent, sshhosts, sshpool, sshserver
from majing.settings import settings


class Api(SystemApi, ChromeApi, MacWindowApi, WindowApi, ToolsApi,
          HostsApi, MonitorApi, RemoteFilesApi, VscodeApi, ShareApi,
          DesktopApi, DesktopWindowApi, UpdateApi):
    def __init__(self):
        self._window = None
        self._linux_frame = None
        self._emit_hook = None            # 测试时可替换：收集事件
        self._busy = {}                   # 名称 -> 提示文字；有任务在跑就非空
        self._vsc_auto = {}               # 主机别名 -> {ok, t}：自动安装 VS Code Server 的结果（失败 30 分钟后才重试）
        self._vsc_lock = contextlib.nullcontext()  # 原来的全局锁会让 Windows 主机的大安装包堵住所有主机；锁挪进 vscserver，按系统类型只锁下载上传那一段
        self._key_auto = {}               # 主机别名 -> {ok, t, run}：连接后后台自动配置通用密钥的记录
        self._key_lock = threading.Lock()
        sshpool.on_session = self._on_ssh_session
        self._ppt_stop = False
        self._cv_jobs = set()
        self._cv_stop = False
        self._pdf_stop = False
        self.mode = "app"                  # app / installer / uninstaller，由 main.py 按启动方式决定
        self._ssh_stop = False
        self._share = sshserver.ShareServer(on_change=lambda i: self._emit("share:state", i), on_ask=self._on_share_ask)
        pyls.emit = self._emit
        pyls.missing = lambda alias: self._thread(self._auto_pyls, alias, True)
        pylsetup.on_ready = pyls.ready
        sshagent.on_change = lambda alias, files, gone: self._emit("fs:chg", {"alias": alias, "files": files, "gone": gone})
        sshagent.on_sub = lambda alias, dirs: self._emit("fs:sub", {"alias": alias, "dirs": dirs})
        sshpool.on_route = lambda alias, info: self._emit("ssh:route", {"alias": alias, **info})       # 长连接自动换到优先级更高的地址
        sshpool.on_sftp_progress = lambda alias, info: self._emit("sftp:progress", {"alias": alias, **info})  # SFTP 自动配置/重连进度
        self._update_pending = None
        self._update_available = None
        self._upd_tag, self._upd_full_t = "", 0.0         # 上次查成功时线上版本文件的标记和时间
        self._mac_update_notified = None
        self._web_index = None            # main.py 填：界面入口文件（划词弹窗要另开一个窗口）
        self._vsc_opening = set()          # 正在“准备环境并打开 VS Code”的主机
        self._upd_lock = threading.Lock()                 # 同一时间只检查一轮
        self._inst_lock = threading.Lock()                # 同一时间只装一次；和检查互不影响
        self._inst_state = {"state": "busy", "text": "正在准备更新…"}
        self._made = set()                # 这个会话里转换生成的输出文件（重新转换时只允许删这些）
        self._dragging = False            # 正在把输出文件拖出窗口
        self._drag_end = 0.0
        self._desk_swap = set()           # 对方正在换桌面密码、等着自动重新打开的主机
        self._rdesk_wins = {}             # alias -> {win, session, hwnd, fs, fs_saved}：独立弹出的远程桌面窗口
        self._rdesk_win_lock = threading.Lock()

    def log_js(self, level, msg):
        """前端把 JS 报错/警告交给后端写日志（源码版看 logs\debug.log）。"""
        import logging
        logging.getLogger("majing.js").log(logging.ERROR if level == "error" else logging.WARNING, "%s", str(msg)[:2000])
        return True

    def _set_window(self, w):
        self._window = w

    def _emit(self, typ, data=None):
        if self._emit_hook:
            self._emit_hook(typ, data)
            return
        w = self._window
        if w is None:
            return
        try:
            w.evaluate_js("window.__emit && window.__emit(%s, %s)" % (json.dumps(typ), json.dumps(data)))
        except Exception:
            pass

    def _thread(self, fn, *a):
        t = threading.Thread(target=fn, args=a, daemon=True)
        t.start()
        return t

    def _start_background(self):
        """窗口加载完成后调用：自动更新。"""
        self._thread(self._update_loop)
        gpumon.monitor.start(self._emit)             # GPU 采样只在界面要求时做（gpu_sample_now），这里只记下事件推送函数
        self._thread(self._drop_account)
        self._thread(self._share.start)              # 先上线，点了「开始共享」才放人进来
        self._thread(rdesk._kill_stray_hosts)
        self._thread(rdesk.start_local_rpc)          # 本机 Session-1 回环桥（支持经 Windows OpenSSH 直接拉起远程桌面）
        self._thread(self._auto_tun_bypass)          # 启动后台静默自动绕过代理 TUN（无需用户点按钮）
        self._thread(self._warmup_rdesk)             # 首次启动后后台预解压内置远程桌面，缩短首次远控等待
        if self.mode == "app" and settings.get("pdf_watch", False):
            self._thread(self._pdf_agent_ensure)     # 划词自动修复组件：让它在运行、是当前版本

    def _pdf_agent_ensure(self):
        from majing.core import pdfagent
        pdfagent.ensure()

    def _auto_tun_bypass(self):
        time.sleep(3)
        r = rdesk.auto_bypass_tun_silent()
        if r.get("bypassed"):
            self._share._changed()

    def _warmup_rdesk(self):
        """启动后先预热网络路由/公网 IP/头像缓存（2 秒），再在 12 秒后静默预解压内置远程桌面组件（仅首次运行），避免首次远控等待。"""
        time.sleep(2)
        try:
            sshhosts.warmup_remote_desktop()
        except Exception:                                    # noqa: BLE001
            pass
        time.sleep(10)
        try:
            if rdesk.available() and not rdesk.is_unpacked():
                rdesk.ensure_binary()
        except Exception:                                    # noqa: BLE001
            pass

    def _shutdown(self):
        try:
            self.rdesk_kbd_grab(False)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            with self._rdesk_win_lock:
                wins = list(self._rdesk_wins.values())
                self._rdesk_wins.clear()
            for rec in wins:
                try:
                    rec["win"].destroy()
                except Exception:                            # noqa: BLE001
                    pass
        except Exception:                                    # noqa: BLE001
            pass
        try:
            self.win_fullscreen(False)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            sshhosts.cleanup_temp_shares(remote=True)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            self._mac_clear_theme_observer()
        except Exception:                                    # noqa: BLE001
            pass
        self._share.stop("工具箱已退出", keep=getattr(self, "_restarting", False))
        rdesk.stop_local_rpc()
        rdesk.stop_host()
        rdesk.stop_all_bridges()
        rdesk.close_all_embedded()
