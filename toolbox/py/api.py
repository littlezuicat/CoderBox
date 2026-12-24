# -*- coding: utf-8 -*-
"""前端（React）能调用的全部后端功能。pywebview 会把本类的公开方法暴露成 window.pywebview.api.<方法>；
以下划线开头的是内部实现，不会暴露。后端 → 前端的推送统一走 emit(type, data) → window.__emit(type, data)。"""
import json
import os
import random
import subprocess
import sys
import contextlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from majing import APP_VERSION, history, installer
from majing.core import account, clashfix, devsec, ffsetup, fswatch, gpumon, hostcheck, media, ppt_engine, pyls, pylsetup, rdesk, sshagent, sshhosts, sshpool, sshserver, updater, vscserver, wandbcurves
from majing.core.remote_agent import RemoteAgent
from majing.settings import settings

import logging
ulog = logging.getLogger("majing.update")


def _reveal(path):
    from majing.core import winopen
    return winopen.reveal(path)


def _system_downloads():
    """系统的“下载”文件夹，没有就建一个；建不了用主目录。"""
    d = installer.downloads_dir()
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return os.path.expanduser("~")


def _unique_out(src, ext, used, out_dir=""):
    base = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0]) if out_dir else os.path.splitext(src)[0]
    p = "%s.%s" % (base, ext)
    k = 2
    while os.path.exists(p) or p in used or os.path.normcase(p) == os.path.normcase(src):
        p = "%s (%d).%s" % (base, k, ext)
        k += 1
    used.add(p)
    return p


_MI = None


def _monitorinfo_cls():
    """MONITORINFO 结构体只定义一次：user32 的函数对象是全局共用的，各处各定义一个同名类再给 argtypes 赋值会互相覆盖，调用就报参数类型错。"""
    global _MI
    if _MI is None:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        _MI = MONITORINFO
    return _MI


class Api:
    def __init__(self):
        self._window = None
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
        self._agent = RemoteAgent()
        self._agent.on_event = lambda ev: self._emit("remote:event", ev)
        self._update_pending = None
        self._update_available = None
        self._upd_tag, self._upd_full_t = "", 0.0         # 上次查成功时线上版本文件的标记和时间
        self._mac_update_notified = None
        self._web_index = None            # main.py 填：界面入口文件（划词弹窗要另开一个窗口）
        self._vsc_opening = set()          # 正在“准备环境并打开 VS Code”的主机
        self._upd_lock = threading.Lock()                 # 同一时间只检查一轮
        self._inst_lock = threading.Lock()                # 同一时间只装一次；和检查互不影响
        self._inst_state = {"state": "busy", "text": "正在准备更新…"}
        self._acct_code = None
        self._made = set()                # 这个会话里转换生成的输出文件（重新转换时只允许删这些）
        self._dragging = False            # 正在把输出文件拖出窗口
        self._drag_end = 0.0
        self._desk_swap = set()           # 对方正在换桌面密码、等着自动重新打开的主机
        self._rdesk_wins = {}             # alias -> {win, session, hwnd, fs, fs_saved}：独立弹出的远程桌面窗口
        self._rdesk_win_lock = threading.Lock()
        self._share_in_lock = threading.Lock()            # 分享来的主机一份一份导入

    # ------------------------------------------------------------------ 内部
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
        """窗口加载完成后调用：自动更新。（旧的“设备 ID 远程连接”组件不再随工具箱启动，被连功能改为 SSH 管理里的“共享本机 SSH”。）"""
        self._thread(self._update_loop)
        gpumon.monitor.start(self._emit)             # GPU 采样只在界面要求时做（gpu_sample_now），这里只记下事件推送函数
        try:
            from majing.core import hostsync
            hostsync.monitor.start(self._emit)       # 登录工具箱账号后全自动三端同步 SSH 设备（无感后台运行）
        except Exception:                                    # noqa: BLE001
            pass
        self._thread(self._share.start, 0)           # 共享默认常开（弹窗授权 / 可选无人值守密码，不支持关闭）
        try:
            from majing.core import devdisco

            def _emit_devdisco(typ, data=None):
                if typ == "hostshare:offer":
                    self._thread(self._take_share, data)
                else:
                    self._emit(typ, data)

            devdisco.monitor.start(_emit_devdisco, self._share)   # 同账号设备自动发现 + 跨账号主机分享推送
        except Exception:                                    # noqa: BLE001
            pass
        self._thread(rdesk._kill_stray_hosts)
        self._thread(rdesk.start_local_rpc)          # 本机 Session-1 回环桥（支持经 Windows OpenSSH 直接拉起远程桌面）
        self._thread(self._auto_tun_bypass)          # 启动后台静默自动绕过代理 TUN（无需用户点按钮）
        self._thread(self._warmup_rdesk)             # 首次启动后后台预解压内置远程桌面，缩短首次远控等待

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
        self._share.stop("工具箱已退出")
        rdesk.stop_local_rpc()
        rdesk.stop_host()
        rdesk.stop_all_bridges()
        rdesk.close_all_embedded()
        self._agent.stop()
    # ------------------------------------------------------------------ 通用
    # ---------------- 论文检索/下载（paperdl-service） ----------------
    @staticmethod
    def _papers_dir():
        import os as _os
        base = _os.environ.get("APPDATA") or _os.path.join(_os.path.expanduser("~"), ".config")
        d = _os.path.join(base, "MajingToolbox", "papers")
        _os.makedirs(d, exist_ok=True)
        return d

    def paperdl_health(self):
        """服务健康检查：返回 {ok, jobs, pending}"""
        try:
            from majing.core import paperdl as _p
            return {"ok": True, **_p.health()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def paperdl_search(self, title, limit=12):
        """按文章名检索：S2 检索 + 出版商分类（ieee/elsevier/springer/…）"""
        try:
            from majing.core import paperdl as _p
            return {"ok": True, "items": _p.search(title, limit=int(limit or 12))}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def paperdl_submit(self, doi=None, title=None):
        """建下载任务，返回 job_id"""
        try:
            from majing.core import paperdl as _p
            return {"ok": True, **_p.submit(doi=doi, title=title)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def paperdl_status(self, job_id):
        """任务状态：pending / running / done / failed"""
        try:
            from majing.core import paperdl as _p
            return {"ok": True, **_p.status(job_id)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def paperdl_download(self, job_id, save_dir=None):
        """任务完成后把 PDF 拉到本地，返回路径"""
        try:
            from majing.core import paperdl as _p
            target = save_dir or self._papers_dir()
            path = _p.download(job_id, target)
            return {"ok": True, "path": path}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def paperdl_open_folder(self):
        """打开论文保存目录"""
        _reveal(self._papers_dir())
        return {"ok": True, "path": self._papers_dir()}

    def paperdl_open_file(self, path):
        """在资源管理器中定位到某篇 PDF"""
        if path and os.path.exists(path):
            _reveal(path)
            return {"ok": True}
        return {"ok": False, "error": "文件不存在"}

    def autostart_get(self):
        return installer.autostart_get()

    def autostart_set(self, enable):
        return installer.autostart_set(bool(enable))

    def app_info(self):
        info = {"version": APP_VERSION, "platform": sys.platform, "settings": {k: v for k, v in settings.data.items() if k != "lit_key"}, "mode": self.mode,
                "installed": installer.is_installed_run(), "remote": {}}
        if sys.platform == "darwin":
            info["system_dark"] = self._mac_system_dark()
        return info

    # ------------------------------------------------------------------ 安装 / 卸载面板
    def installer_state(self):
        return {"mode": self.mode, "version": APP_VERSION, "default_dir": installer.default_dir(), "existing": installer.existing_install()}

    def installer_pick_dir(self, cur=""):
        import webview
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.FOLDER if dlg else webview.FOLDER_DIALOG
        start = cur if cur and os.path.isdir(cur) else os.path.dirname(cur) if cur and os.path.isdir(os.path.dirname(cur)) else os.path.expanduser("~")
        r = self._window.create_file_dialog(mode, directory=start)
        if not r:
            return None
        d = r if isinstance(r, str) else r[0]
        return d if os.path.basename(d).lower() == "claudetoolbox" else os.path.join(d, installer.APP_ID)     # 选了一个已有文件夹就在里面建专用子目录，别把文件散在别人的目录里

    def installer_run(self, opts):
        def run():
            r = installer.install(dict(opts), lambda p, t: self._emit("inst:progress", {"pct": p, "text": t}))
            self._emit("inst:done", r)
        self._thread(run)
        return True

    def uninstall_run(self, opts):
        def run():
            r = installer.uninstall(dict(opts), lambda p, t: self._emit("inst:progress", {"pct": p, "text": t}))
            self._emit("inst:done", r)
        self._thread(run)
        return True

    def installer_launch(self, exe):
        installer.launch(exe)
        return True

    def installer_exit(self):
        try:
            self._window.destroy()
        except Exception:
            os._exit(0)
        return True

    # ------------------------------------------------------------------ 下载位置
    def download_dir(self):
        """所有输出（PPT 定图、格式转换、SSH 下载、导出密钥）默认存到这里：设置里改过就用设置的，否则是系统的“下载”文件夹。"""
        d = settings.get("download_dir", "") or ""
        if d:
            try:
                os.makedirs(d, exist_ok=True)
                return d
            except OSError:
                pass
        return _system_downloads()

    def download_dir_info(self):
        d = self.download_dir()
        return {"path": d, "custom": bool(settings.get("download_dir", ""))}

    def download_dir_pick(self):
        import webview
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.FOLDER if dlg else webview.FOLDER_DIALOG
        r = self._window.create_file_dialog(mode, directory=self.download_dir())
        if not r:
            return self.download_dir_info()
        settings.set("download_dir", r if isinstance(r, str) else r[0])
        return self.download_dir_info()

    def download_dir_reset(self):
        settings.set("download_dir", "")
        return self.download_dir_info()

    def settings_set(self, key, value):
        settings.set(key, value)
        return True

    # ------------------------------------------------------------------ 日志（设置 → 日志）
    def log_info(self):
        from majing import log as mlog
        from majing.core import logupload
        try:
            n = logupload.size()
        except OSError:
            n = 0
        return {"level": mlog.current_level(), "path": mlog.log_path(), "size": n}

    def log_set_level(self, level):
        """切换调试日志：off / debug，立即生效。"""
        from majing import log as mlog
        level = mlog.normalize_level(level)
        if level not in mlog.LEVELS:
            return {"ok": False, "error": "不认识的档位。"}
        logging.getLogger("majing").info("日志档位：%s → %s", mlog.current_level(), level)
        settings.set("log_level", level)
        mlog.apply_level(level)
        return {"ok": True, **self.log_info()}

    def log_upload(self):
        """把最近的日志（已打码）上传到服务器。需要登录；点按钮才上传。"""
        from majing.core import logupload
        return logupload.upload(APP_VERSION)

    def log_open(self):
        from majing import log as mlog
        return self.open_path(os.path.dirname(mlog.log_path()))

    def pick_files(self, kind="any"):
        import webview
        types = {"ppt": ("演示文稿 (*.pptx;*.ppt;*.pptm;*.ppsx;*.pps;*.potx;*.pot;*.odp;*.dps;*.dpt)", "所有文件 (*.*)"),
                 "pdf": ("PDF 文件 (*.pdf)", "所有文件 (*.*)"),
                 "media": ("音视频和图片 (*.*)",), "any": ("所有文件 (*.*)",)}.get(kind, ("所有文件 (*.*)",))
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.OPEN if dlg else webview.OPEN_DIALOG
        r = self._window.create_file_dialog(mode, directory=settings.get("last_dir", ""), allow_multiple=True, file_types=types)
        files = list(r or [])
        if files:
            settings.set("last_dir", os.path.dirname(files[0]))
        return files

    def pick_folder(self):
        import webview
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.FOLDER if dlg else webview.FOLDER_DIALOG
        r = self._window.create_file_dialog(mode, directory=self.download_dir())
        return r[0] if r else None

    def open_path(self, path):
        """用系统默认程序打开文件，或直接打开文件夹（带多级兜底）。"""
        from majing.core import winopen
        return winopen.open_path(path)

    def reveal(self, path):
        return bool(_reveal(path))

    def open_url(self, url):
        import webbrowser
        if url.startswith(("http://", "https://")):
            webbrowser.open(url)
        return True

    def file_info(self, paths, kind="any"):
        """把路径变成 [{path,name,size,kind}]；文件夹展开一层（快传里递归）。kind: ppt / media / any"""
        out = []

        def add(p, recurse=False):
            if os.path.isdir(p):
                if recurse:
                    for root, _d, fs in os.walk(p):
                        for f in sorted(fs):
                            add(os.path.join(root, f))
                else:
                    for f in sorted(os.listdir(p)):
                        fp = os.path.join(p, f)
                        if os.path.isfile(fp):
                            add(fp)
                return
            if not os.path.isfile(p) or os.path.basename(p).startswith("~$"):
                return
            k = None
            if kind == "ppt":
                if os.path.splitext(p)[1].lower() not in ppt_engine.PPT_EXTS:
                    return
                k = "ppt"
            elif kind == "pdf":
                if os.path.splitext(p)[1].lower() != ".pdf":
                    return
                k = "pdf"
            elif kind == "media":
                k = media.kind_of(p)
                if not k:
                    return
            out.append({"path": p, "name": os.path.basename(p), "size": os.path.getsize(p), "kind": k or "file"})
        for p in paths:
            add(p, recurse=(kind == "any"))
        return out

    def busy_text(self, share=True):
        """正在进行的任务。share=False 只看本机自己的任务（PPT/转换/传文件等），不管别人是否连着这台电脑。"""
        t = [v for v in self._busy.values() if v]
        if not share:
            return t
        # 同账号自己的设备（别的电脑上的工具箱后台取 GPU/系统信息、内网直连）常驻连着，不算“有人在用”，否则更新永远等不到重启
        n = sum(1 for v in list(self._share.sessions.values()) if not self._share._is_self(v))
        if n:
            t.append("有 %d 个人正通过 SSH 连着这台电脑" % n)
        return t

    # ------------------------------------------------------------------ 无标题栏窗口（顶部功能栏当标题栏用）
    def _hwnd(self):
        """本进程自己的主窗口句柄。不能按标题全局找（FindWindow）：电脑上同时开着别的实例（比如用户正在用的那个）时会操作到别人的窗口。"""
        import ctypes
        from ctypes import wintypes
        from majing import APP_NAME
        u = ctypes.windll.user32
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        me, found = os.getpid(), []
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, _):
            pid = wintypes.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if pid.value == me and u.IsWindowVisible(h):
                buf = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(h, buf, 256)
                if buf.value == APP_NAME:
                    found.append(h)
            return True
        u.EnumWindows(CB(cb), 0)
        if found:
            return found[0]
        try:                                                 # 窗口还藏着（启动时先藏着、页面画好再显示）：EnumWindows 只认可见窗口，直接用窗体自己的句柄
            return int(self._window.native.Handle.ToInt64())
        except Exception:                                    # noqa: BLE001
            return None

    @staticmethod
    def _is_win11():
        try:
            return sys.platform == "win32" and sys.getwindowsversion().build >= 22000
        except Exception:                                    # noqa: BLE001
            return False

    @staticmethod
    def _dpi_for_window(hwnd):
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetDpiForWindow.argtypes = [wintypes.HWND]
            u.GetDpiForWindow.restype = wintypes.UINT
            return int(u.GetDpiForWindow(hwnd) or 96)
        except Exception:                                    # noqa: BLE001
            return 96

    @staticmethod
    def _extend_frame_win10(hwnd, top_px):
        """Win10 无标题栏模式：向客户区扩展 1px 顶部边框，保留原生阴影与细边而不触发系统标题栏绘制。"""
        try:
            import ctypes
            from ctypes import wintypes

            class _MARGINS(ctypes.Structure):
                _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                            ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]
            fn = ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea
            fn.argtypes = [wintypes.HWND, ctypes.POINTER(_MARGINS)]
            m = _MARGINS(0, 0, int(top_px), 0)
            fn(hwnd, ctypes.byref(m))
        except Exception:                                    # noqa: BLE001
            pass

    def _run_on_ui(self, fn):
        """在 WinForms 主界面线程同步执行（跨线程调 SetWindowLongPtr/SetWindowPos/RedrawWindow 易与窗体初始化竞态）。"""
        form = getattr(self._window, "native", None) if self._window is not None else None
        if form is None:
            return fn()
        need_invoke = False
        try:
            need_invoke = bool(getattr(form, "InvokeRequired", False))
        except Exception:                                    # noqa: BLE001
            need_invoke = False
        if not need_invoke:
            return fn()
        box, err = {}, []
        try:
            from System import Action

            def _wrap():
                try:
                    box["v"] = fn()
                except Exception as e:                       # noqa: BLE001
                    err.append(e)
            form.Invoke(Action(_wrap))
        except Exception:                                    # noqa: BLE001
            return fn()
        if err:
            raise err[0]
        return box.get("v")

    def _install_nc_hook(self, hwnd):
        """子类化窗口过程，做“客户区铺满整个窗口、顶栏当标题栏”的自绘标题栏：
        - Win11：保留 WS_CAPTION（留 4px 顶边缩放把手），命中测试返回系统 HTMINBUTTON/HTMAXBUTTON/HTCLOSE，悬停最大化弹原生贴靠布局。
        - Win10：去掉 WS_CAPTION（保留 WS_THICKFRAME/WS_SYSMENU/WS_MINBOX/WS_MAXBOX 以保留拖边贴靠/阴影/动画），
          WM_NCCALCSIZE 顶部归零（top+0）并返回 0，彻底杜绝 Win10 DWM 回退画出双层白色标题栏与系统三键；顶边 4px 交给 WM_NCHITTEST 负责上边缘缩放。
        - 网页的 WebView2 子窗口盖住整个客户区，所以给它设“挖掉右上角三个按钮（及顶栏空白拖动区）”的窗口区域（SetWindowRgn），按钮自己用 GDI 画。"""
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        is_win11 = self._is_win11()

        class NCSP(ctypes.Structure):
            _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.CallWindowProcW.restype = ctypes.c_ssize_t
        u.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.IsZoomed.argtypes = [wintypes.HWND]
        class TME(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD)]
        u.TrackMouseEvent.argtypes = [ctypes.POINTER(TME)]
        u.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        old = u.GetWindowLongPtrW(hwnd, -4)

        class MMI(ctypes.Structure):
            _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT), ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT), ("ptMaxTrackSize", wintypes.POINT)]

        MONITORINFO = _monitorinfo_cls()
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        self._frame_px = 10

        def proc(h, msg, wp, lp):
            if not getattr(self, "_nc_on", False):
                return u.CallWindowProcW(old, h, msg, wp, lp)
            # 标题栏三个按钮（最小化/最大化/关闭）是我们自己画的，但命中测试按系统标题栏按钮返回（HTMINBUTTON/HTMAXBUTTON/HTCLOSE）：
            # Win11 据此在鼠标悬停最大化按钮时弹出“贴靠布局”浮层；点击/悬停/按下的状态自己管
            if msg == 0x0084:                                                              # WM_NCHITTEST
                if getattr(self, "_fs_on", False):
                    return 1                                                               # 全屏态不挖系统标题栏/按钮区
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                hole = getattr(self, "_hole", None)
                if r == 1 and hole:
                    pt = wintypes.POINT(ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value)
                    u.ScreenToClient(h, ctypes.byref(pt))
                    if not is_win11 and not u.IsZoomed(h):
                        grip = self._top_grip(h)
                        if 0 <= pt.y < grip:
                            cr = wintypes.RECT()
                            u.GetClientRect(h, ctypes.byref(cr))
                            edge = max(8, grip * 2)
                            if pt.x < edge:
                                return 13                                                  # HTTOPLEFT
                            if pt.x >= cr.right - edge:
                                return 14                                                  # HTTOPRIGHT
                            return 12                                                      # HTTOP
                    if hole[0] <= pt.x < hole[2] and hole[1] <= pt.y < hole[3]:
                        return (8, 9, 20)[min(2, (pt.x - hole[0]) * 3 // max(1, hole[2] - hole[0]))]
                    bl = getattr(self, "_blank_hole", None)
                    if bl and bl[0] <= pt.x < bl[2] and bl[1] <= pt.y < bl[3]:
                        return 2                                                           # HTCAPTION：真正的系统标题栏拖动（贴边、顶端布局条、双击最大化、右键系统菜单）
                return r
            if msg == 0x00A0:                                                              # WM_NCMOUSEMOVE
                code = wp if wp in (8, 9, 20) else 0
                if code != getattr(self, "_cap_hover", 0):
                    self._cap_hover = code
                    self._paint_caption(h)
                    if code:
                        tme = TME(ctypes.sizeof(TME), 0x2 | 0x10, h, 0)                    # TME_LEAVE | TME_NONCLIENT：鼠标移出才会收到 WM_NCMOUSELEAVE
                        u.TrackMouseEvent(ctypes.byref(tme))
                if not is_win11 and wp in (8, 9, 20):
                    return 0                                                               # Win10 吞掉按钮区非客户区移动，避免 DefWindowProc 重绘经典按钮
            elif msg == 0x02A2:                                                            # WM_NCMOUSELEAVE
                if getattr(self, "_cap_hover", 0) or getattr(self, "_cap_press", 0):
                    self._cap_hover = self._cap_press = 0
                    self._paint_caption(h)
            elif msg == 0x00A1 and wp in (8, 9, 20):                                       # WM_NCLBUTTONDOWN：吞掉（系统没有真的按钮），松开时才执行
                self._cap_press = wp
                self._paint_caption(h)
                return 0
            elif msg == 0x00A2 and wp in (8, 9, 20):                                       # WM_NCLBUTTONUP
                pressed, self._cap_press = getattr(self, "_cap_press", 0), 0
                self._paint_caption(h)
                if pressed == wp:
                    self._thread(lambda: self.win_cmd({8: "min", 9: "toggle", 20: "close"}[wp]))
                return 0
            elif msg == 0x0086 and not is_win11:                                           # WM_NCACTIVATE：Win10 传 lParam=-1 抑制焦点切换时的系统非客户区重绘
                r = u.CallWindowProcW(old, h, msg, wp, -1)
                self._paint_caption(h)
                return r
            elif msg == 0x000F:                                                            # WM_PAINT：系统画完后在挖开的区域上画按钮
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                self._paint_caption(h)
                return r
            if msg == 0x0083 and wp:                                                        # WM_NCCALCSIZE（wParam=TRUE）
                if getattr(self, "_fs_on", False):
                    return 0                                                               # 全屏态零边框，客户区铺满整块屏幕
                prm = ctypes.cast(lp, ctypes.POINTER(NCSP)).contents
                top, left = prm.rgrc[0].top, prm.rgrc[0].left
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                if u.IsZoomed(h):
                    prm.rgrc[0].top = top + (prm.rgrc[0].left - left)                       # 最大化：窗口比屏幕大一圈边框，客户区从屏幕顶开始（不留标题栏）
                elif is_win11:
                    prm.rgrc[0].top = top + self._top_grip(h)                               # Win11：盖住标题栏，留几像素当上边缘缩放把手
                else:
                    prm.rgrc[0].top = top                                                   # Win10：顶部彻底归零，杜绝 DWM 回退画系统标题栏
                    return 0
                return r
            if msg == 0x0024:                                                              # WM_GETMINMAXINFO：系统最大化时占满“工作区”，不盖任务栏
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                try:
                    mm = ctypes.cast(lp, ctypes.POINTER(MMI)).contents
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))
                    if not u.IsZoomed(h):                                                  # 最大化前量一下系统给这扇窗留的边框宽度（随缩放变）
                        wr, pt = wintypes.RECT(), wintypes.POINT(0, 0)
                        u.GetWindowRect(h, ctypes.byref(wr))
                        u.ClientToScreen(h, ctypes.byref(pt))
                        if 0 < pt.x - wr.left < 40:
                            self._frame_px = pt.x - wr.left
                    f, w = self._frame_px, mi.rcWork
                    if getattr(self, "_fs_on", False):
                        m = mi.rcMonitor
                        mm.ptMaxPosition.x, mm.ptMaxPosition.y = 0, 0
                        mm.ptMaxSize.x, mm.ptMaxSize.y = m.right - m.left, m.bottom - m.top
                        mm.ptMaxTrackSize.x, mm.ptMaxTrackSize.y = mm.ptMaxSize.x, mm.ptMaxSize.y
                    else:
                        mm.ptMaxPosition.x, mm.ptMaxPosition.y = w.left - mi.rcMonitor.left - f, w.top - mi.rcMonitor.top - f
                        mm.ptMaxSize.x, mm.ptMaxSize.y = w.right - w.left + 2 * f, w.bottom - w.top + 2 * f
                        mm.ptMaxTrackSize.x, mm.ptMaxTrackSize.y = mm.ptMaxSize.x, mm.ptMaxSize.y
                except Exception:                                                          # noqa: BLE001
                    pass
                return r
            if msg in (0x0047, 0x0005, 0x02E0):                                            # WM_WINDOWPOSCHANGED / WM_SIZE / WM_DPICHANGED：窗口变了，重新挖按钮区
                r = u.CallWindowProcW(old, h, msg, wp, lp)
                self._apply_caption_hole(h)
                return r
            return u.CallWindowProcW(old, h, msg, wp, lp)
        cb = WNDPROC(proc)
        self._nc_hook = cb                              # 留着引用，别被回收
        self._nc_hwnd = hwnd
        u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(cb, ctypes.c_void_p).value)

    def _apply_caption_hole(self, hwnd):
        """给网页控件设窗口区域：整个控件减去右上角三个按钮的矩形（46×46 DIP 一个），露出下面的窗体，按钮由 _paint_caption 画。返回按钮区宽度（物理像素）。"""
        import ctypes
        from ctypes import wintypes
        if not getattr(self, "_nc_on", False):
            return 0
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        try:
            wv = int(self._window.native.webview.Handle.ToInt64())
        except Exception:                                  # noqa: BLE001
            return 0
        u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
        if getattr(self, "_fs_on", False):
            u.SetWindowRgn(wv, None, True)
            self._hole = None
            self._blank_hole = None
            return 0
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.IsZoomed.argtypes = [wintypes.HWND]
        g.CreateRectRgn.restype = wintypes.HANDLE
        g.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
        g.CombineRgn.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE, ctypes.c_int]
        g.DeleteObject.argtypes = [wintypes.HANDLE]
        cr = wintypes.RECT()
        if not u.GetClientRect(wv, ctypes.byref(cr)) or cr.right < 300:
            return 0
        bw = int(round(46 * self._dpi_for_window(hwnd) / 96.0))
        hole = (cr.right - 3 * bw, 0, cr.right, bw)
        top_cut = 0 if (self._is_win11() or u.IsZoomed(hwnd)) else self._top_grip(hwnd)     # Win10 顶边留出 4px 给窗体接管 HTTOP 缩放
        full = g.CreateRectRgn(0, top_cut, cr.right, cr.bottom)
        cut = g.CreateRectRgn(*hole)
        g.CombineRgn(full, full, cut, 4)                                                    # RGN_DIFF
        g.DeleteObject(cut)
        self._blank_hole = None
        bk = getattr(self, "_blank", None)                                                  # 网页报来的顶栏空白区（导航和版本号之间）：也挖掉，让系统把它当真正的标题栏
        if bk and bk[2] - bk[0] > 8 and bk[3] > bk[1]:
            bl = (max(0, bk[0]), max(top_cut, bk[1]), min(hole[0], bk[2]), min(cr.bottom, bk[3]))
            if bl[2] - bl[0] > 8 and bl[3] > bl[1]:
                cut = g.CreateRectRgn(*bl)
                g.CombineRgn(full, full, cut, 4)
                g.DeleteObject(cut)
                self._blank_hole = bl
        u.SetWindowRgn(wv, full, True)                                                      # 系统接管 full，不要再 DeleteObject
        self._hole = hole
        self._repaint_webview()
        return 3 * bw

    def _repaint_webview(self):
        """改了窗口区域或顶栏底色之后，强制网页控件整块重画。不然顶上那一截可能还是旧画面（比如弹窗的遮罩没盖上去）。"""
        try:
            import ctypes
            from ctypes import wintypes
            form = self._window.native
            wv = int(form.webview.Handle.ToInt64())
            u = ctypes.windll.user32
            u.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT]
            u.RedrawWindow.restype = wintypes.BOOL
            # RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW；在界面线程里做（跨线程直接发消息容易卡住）
            self._run_on_ui(lambda: u.RedrawWindow(wv, None, None, 0x0001 | 0x0080 | 0x0100))
        except Exception:                                  # noqa: BLE001
            pass

    def _paint_caption(self, hwnd):
        """在挖开的区域里画 最小化/最大化(还原)/关闭 三个按钮（Segoe Fluent Icons 字形，和系统按钮一样的图标），悬停/按下有底色，关闭悬停红底。"""
        hole = getattr(self, "_hole", None)
        if not hole or not getattr(self, "_nc_on", False):
            return
        import ctypes
        from ctypes import wintypes
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        try:
            u.GetDC.argtypes = [wintypes.HWND]
            u.GetDC.restype = wintypes.HDC
            u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            u.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
            u.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
            u.IsZoomed.argtypes = [wintypes.HWND]
            g.CreateSolidBrush.restype = wintypes.HBRUSH
            g.CreateSolidBrush.argtypes = [wintypes.DWORD]
            g.CreateFontW.restype = wintypes.HFONT
            g.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
            g.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
            g.SelectObject.restype = wintypes.HANDLE
            g.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
            g.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
            g.DeleteObject.argtypes = [wintypes.HANDLE]

            def rgb(r, gg, b):
                return r | (gg << 8) | (b << 16)
            dark = getattr(self, "_cap_dark", False)
            bg = rgb(*self._cap_bg())
            hov = rgb(63, 65, 77) if dark else rgb(230, 230, 230)
            prs = rgb(80, 82, 94) if dark else rgb(217, 217, 217)
            fg = rgb(255, 255, 255) if dark else rgb(0x1F, 0x1F, 0x1F)
            keep = self._cap_keep()

            def half(c):                                     # 弹窗压暗时：悬停/按下底色和图标按网页遮罩同样的比例压暗
                return int((c & 0xFF) * keep) | int(((c >> 8) & 0xFF) * keep) << 8 | int(((c >> 16) & 0xFF) * keep) << 16
            if keep < 1:
                hov, prs, fg = half(hov), half(prs), half(fg)
            hover, press = getattr(self, "_cap_hover", 0), getattr(self, "_cap_press", 0)
            zoomed = bool(u.IsZoomed(hwnd))
            scale = self._dpi_for_window(hwnd) / 96.0
            hdc = u.GetDC(hwnd)
            if not hdc:
                return
            font = g.CreateFontW(-int(round(10 * scale)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe Fluent Icons" if self._is_win11() else "Segoe MDL2 Assets")     # CLEARTYPE_QUALITY
            old_font = g.SelectObject(hdc, font)
            g.SetBkMode(hdc, 1)
            bw = (hole[2] - hole[0]) // 3
            for i, (code, glyph) in enumerate(((8, "\uE921"), (9, "\uE923" if zoomed else "\uE922"), (20, "\uE8BB"))):
                rc = wintypes.RECT(hole[0] + i * bw, hole[1], hole[0] + (i + 1) * bw, hole[3])
                col, color_fg = bg, fg
                if press == code and hover == code:
                    col, color_fg = (rgb(0xC4, 0x2B, 0x1C), rgb(255, 255, 255)) if code == 20 else (prs, fg)
                elif hover == code and not press:
                    col, color_fg = (rgb(0xE8, 0x11, 0x23), rgb(255, 255, 255)) if code == 20 else (hov, fg)
                if code == 20 and col != bg and getattr(self, "_cap_dim", False):
                    col, color_fg = half(col), half(rgb(255, 255, 255))
                br = g.CreateSolidBrush(col)
                u.FillRect(hdc, ctypes.byref(rc), br)
                g.DeleteObject(br)
                g.SetTextColor(hdc, color_fg)
                u.DrawTextW(hdc, glyph, 1, ctypes.byref(rc), 0x1 | 0x4 | 0x20)                                          # DT_CENTER | DT_VCENTER | DT_SINGLELINE
            g.SelectObject(hdc, old_font)
            g.DeleteObject(font)
            if sys.getwindowsversion().build >= 22000:
                # Win11：DWM 会把“标题栏颜色”那 1px 以相加方式叠在客户区第一行上（实测 = 窗体底色 + 标题栏色，逐通道相加），
                # 只在没有网页盖着的原生挖洞区（空白拖动区 + 三个按钮）看得见：暗色下是一条细亮线，弹窗压暗时更扎眼。
                # 先把这一行涂黑，相加之后正好等于标题栏色（标题栏色跟着压暗，见 _apply_caption_color）。
                blk = g.CreateSolidBrush(0)
                rows = [(hole[0], hole[1], hole[2], hole[1] + 1)]
                bh = getattr(self, "_blank_hole", None)
                if bh:
                    rows.append((bh[0], bh[1], bh[2], bh[1] + 1))
                for rr in rows:
                    rc = wintypes.RECT(*rr)
                    u.FillRect(hdc, ctypes.byref(rc), blk)
                g.DeleteObject(blk)
            u.ReleaseDC(hwnd, hdc)
        except Exception:                                  # noqa: BLE001
            pass

    def _apply_caption_color(self, hwnd):
        """DWM 的标题栏色（DWMWA_CAPTION_COLOR=35）= 顶栏底色，弹窗压暗时一起压暗，不然上边缘那几像素的把手和顶栏对不上。Win11 才有。"""
        try:
            import ctypes
            if sys.getwindowsversion().build < 22000:
                return
            r, g, b = self._cap_bg()
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(r | (g << 8) | (b << 16))), 4)
        except Exception:                                  # noqa: BLE001
            pass

    def _border_rgb(self):
        """窗口边框色（DWMWA_BORDER_COLOR）：暗色用黑；浅色用灰边，但弹窗压暗时也用黑——浅色灰边相加到被压暗的页面上会变成一条亮线，而且外圈也该跟着压暗。"""
        if getattr(self, "_cap_dark", False) or getattr(self, "_cap_dim", False):
            return 0
        return 0xB8 | (0xBC << 8) | (0xC4 << 16)

    def _apply_border_color(self, hwnd):
        try:
            import ctypes
            if sys.getwindowsversion().build >= 22000:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_int(self._border_rgb())), 4)
        except Exception:                                  # noqa: BLE001
            pass

    def allow_clipboard_read(self):      # 名字沿用，实际放行所有权限
        """VS Code 的右键菜单要读剪贴板（判断“粘贴”能不能点），WebView2 会为此弹“想要查看复制到剪贴板的文本和图像”。
        页面只加载本机自己的界面，所有权限请求（剪贴板、通知、麦克风…）一律直接放行，不弹窗。"""
        if sys.platform != "win32" or getattr(self, "_perm_hooked", False):
            return False
        try:
            from System import Action
            form = self._window.native
            wv = form.webview

            def hook():
                from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState

                def on_perm(_sender, args):
                    args.State = CoreWebView2PermissionState.Allow          # 全放行：页面只加载本机自己的界面，不需要任何权限提示
                wv.CoreWebView2.PermissionRequested += on_perm
                self._perm_hooked = True
            form.Invoke(Action(hook))
            return bool(getattr(self, "_perm_hooked", False))
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("allow_clipboard_read 失败: %r", e)
            return False

    def win_native_drag(self):
        """打开 WebView2 的“非客户区区域”支持：网页里 CSS 标成 app-region: drag 的地方交给系统当标题栏。"""
        if sys.platform != "win32":
            return False
        try:
            form = self._window.native
            wv = form.webview
            from System import Action
            res = {}

            def f():
                s = wv.CoreWebView2.Settings
                s.IsNonClientRegionSupportEnabled = True
                res["ok"] = bool(s.IsNonClientRegionSupportEnabled)
            form.Invoke(Action(f))
            self._native_drag = bool(res.get("ok"))
            return self._native_drag
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("win_native_drag 失败: %r", e)
            return False

    def win_blank(self, rect):
        """网页告诉我们顶栏空白处（导航和版本号之间）在客户区里的位置（物理像素 [左,上,右,下]）。这一块从网页控件上挖掉，命中测试返回 HTCAPTION。"""
        try:
            self._blank = tuple(int(v) for v in rect) if rect else None
        except (TypeError, ValueError):
            self._blank = None
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._apply_caption_hole(hwnd)
            self._paint_caption(hwnd)
        return True

    def _cap_bg(self):
        """顶栏底色（RGB）：跟随深浅主题；网页弹出对话框时压暗一半，和网页的遮罩（黑色 50%）一致。"""
        base = (0x28, 0x2A, 0x36) if getattr(self, "_cap_dark", False) else (0xF5, 0xF5, 0xF5)      # = 主题里 background.paper（顶栏的网页底色）
        a = float(getattr(self, "_cap_splash", 0) or 0)
        if a > 0 and getattr(self, "_cap_dark", False):
            # 开屏动画盖着页面时底色是 #2E303D（比顶栏浅）：原生那几块也得用它；动画淡出的 0.28 秒里，网页顶栏是“开屏色 × 透明度 + 顶栏色”的混合色，原生块跟着同比例混合
            sp = (0x2E, 0x30, 0x3D)
            base = tuple(int(round(b + (c - b) * min(1.0, a))) for b, c in zip(base, sp))
        keep = self._cap_keep()
        return tuple(int(v * keep) for v in base) if keep < 1 else base

    def _cap_keep(self):
        """网页被遮罩压暗后剩下的亮度（1 = 没压暗；一层 MUI 遮罩 0.5，弹窗里再弹确认框两层叠加 0.25）。"""
        if not getattr(self, "_cap_dim", False):
            return 1.0
        return getattr(self, "_cap_level", 0.5)

    def _set_form_back(self):
        """窗体底色 = 顶栏底色：按钮区下面露出的就是它（网页的 WebView 被挖掉了这一块）。"""
        try:
            from System.Drawing import Color
            form = self._window.native
            r, g, b = self._cap_bg()
            c = Color.FromArgb(r, g, b)
            self._run_on_ui(lambda: setattr(form, "BackColor", c))
        except Exception:                                  # noqa: BLE001
            pass

    def win_splash(self, on):
        """开屏动画盖着页面的程度：True / 1 = 完全盖着，False / 0 = 已撤掉，中间的数 = 淡出过程中的不透明度。原生顶栏那几块（空白拖动区、右上角三个按钮）按它在开屏底色和顶栏底色之间取色。"""
        if sys.platform != "win32":
            return False
        self._cap_splash = 1.0 if on is True else 0.0 if on in (False, None) else max(0.0, min(1.0, float(on)))      # 数字 = 开屏当前的不透明度（淡出时前端每帧报一次）
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._set_form_back()
            self._apply_caption_color(hwnd)
            self._paint_caption(hwnd)
        return True

    def win_dim(self, on):
        """网页弹出对话框（遮罩打开）时，顶栏里不是网页画的那一块（原生区域）和右上角按钮也压暗，不然会是一块亮的、对不上的颜色。
        on：False = 不压暗；True = 压暗一半（旧前端）；0~1 的数 = 网页被压暗后剩下的亮度（几层遮罩叠加时更暗）。"""
        if sys.platform != "win32":
            return False
        level = 0.5 if on is True else (on if isinstance(on, (int, float)) and not isinstance(on, bool) else (0.5 if on else 1.0))
        try:
            level = min(1.0, max(0.0, float(level)))
        except (TypeError, ValueError):
            level = 0.5
        self._cap_dim = level < 0.995
        self._cap_level = level
        hwnd = self._hwnd()
        if hwnd and getattr(self, "_nc_on", False):
            self._set_form_back()
            self._apply_caption_color(hwnd)
            self._apply_border_color(hwnd)
            self._paint_caption(hwnd)
            self._repaint_webview()
        return True

    def _top_grip(self, hwnd):
        """窗口上边缘可拖着缩放的那条（物理像素，随缩放）。客户区一直铺到窗口最顶的话，网页子窗口盖住了整条边，上边缘就抓不到了。"""
        try:
            return max(3, int(round(4 * self._dpi_for_window(hwnd) / 96.0)))
        except Exception:                                    # noqa: BLE001
            return 4

    def _mac_run_on_ui(self, fn):
        """macOS：把 AppKit / NSWindow 操作安全切到主线程执行（所有 macOS 框架动态导入以保护 Windows runtime.txt）。"""
        if sys.platform != "darwin":
            return fn()
        if __import__("Foundation").NSThread.isMainThread():
            return fn()
        try:
            app_helper = __import__("PyObjCTools.AppHelper", fromlist=["callAfter"])
            done = threading.Event()
            box = {"res": None, "err": None}

            def _run():
                try:
                    box["res"] = fn()
                except Exception as exc:                     # noqa: BLE001
                    box["err"] = exc
                finally:
                    done.set()

            app_helper.callAfter(_run)
            done.wait(2.5)
        except Exception:                                    # noqa: BLE001
            return None                                      # 别退回当前线程直接跑：在后台线程动 AppKit 会让整个程序崩掉
        if box["err"] is not None:
            raise box["err"]
        return box["res"]

    def _mac_apply_glass(self, on):
        """macOS 26/27 Liquid Glass 窗口壳层：Full-Size Content View + 透明统一标题栏 + 底层 NSVisualEffectView 实时透底材质。
        所有 AppKit / WebKit 操作动态导入，失败时优雅降级为纯 CSS 液态玻璃。"""
        appkit = __import__("AppKit")
        nswin = getattr(self._window, "native", None)
        if nswin is None:
            return False

        def _apply():
            NSFullSize = getattr(appkit, "NSWindowStyleMaskFullSizeContentView", 1 << 15)
            mask = int(nswin.styleMask())
            # 查找 pywebview 管理的 WKWebView 实例
            wv = getattr(self, "_mac_wk", None)
            if wv is None:
                try:
                    cocoa = __import__("webview.platforms.cocoa", fromlist=["BrowserView"])
                    inst = cocoa.BrowserView.instances.get(self._window.uid)
                    if inst is not None:
                        wv = inst.webview
                        self._mac_wk = wv
                except Exception:                            # noqa: BLE001
                    wv = None
            if wv is None:
                cv = nswin.contentView()
                if cv is not None and cv.__class__.__name__ in ("WebKitHost", "WKWebView"):
                    wv = cv
                    self._mac_wk = wv

            native_glass = False
            if on:
                nswin.setStyleMask_(mask | NSFullSize)
                nswin.setTitlebarAppearsTransparent_(True)
                nswin.setTitleVisibility_(getattr(appkit, "NSWindowTitleHidden", 1))
                # 挂透明统一 NSToolbar，使原生红绿灯垂直居中于顶部 52px 工具栏安全区
                try:
                    if getattr(self, "_mac_tb", None) is None:
                        tb = appkit.NSToolbar.alloc().initWithIdentifier_("MajingLiquidGlassToolbar")
                        tb.setShowsBaselineSeparator_(False)
                        self._mac_tb = tb
                    self._mac_watch_fullscreen(nswin)
                    if not self._mac_is_fullscreen(nswin) and nswin.toolbar() is None:
                        nswin.setToolbar_(self._mac_tb)
                    if hasattr(nswin, "setToolbarStyle_"):
                        nswin.setToolbarStyle_(getattr(appkit, "NSWindowToolbarStyleUnified", 3))
                except Exception:                            # noqa: BLE001
                    pass
                # 清除 pywebview 默认给标题栏父视图染上的不透明底色（防止顶部出现不透明灰/黑条）
                try:
                    cv = nswin.contentView()
                    sv = cv.superview() if cv is not None else None
                    if sv is not None:
                        for sub in list(sv.subviews()):
                            if sub is not cv and hasattr(sub, "setBackgroundColor_"):
                                try:
                                    sub.setBackgroundColor_(appkit.NSColor.clearColor())
                                except Exception:            # noqa: BLE001
                                    pass
                except Exception:                            # noqa: BLE001
                    pass
                # 底层原生实时透底材质（NSVisualEffectMaterialSidebar）+ WKWebView 透明绘制
                if wv is not None:
                    try:
                        host = getattr(self, "_mac_vfx", None)
                        if host is None:
                            bounds = nswin.contentView().bounds()
                            host = appkit.NSVisualEffectView.alloc().initWithFrame_(bounds)
                            host.setAutoresizingMask_(appkit.NSViewWidthSizable | appkit.NSViewHeightSizable)
                            host.setBlendingMode_(getattr(appkit, "NSVisualEffectBlendingModeBehindWindow", 0))
                            mat = getattr(appkit, "NSVisualEffectMaterialSidebar", 7)
                            host.setMaterial_(mat)
                            host.setState_(getattr(appkit, "NSVisualEffectStateFollowsWindowActiveState", 0))
                            wv.removeFromSuperview()
                            wv.setFrame_(host.bounds())
                            wv.setAutoresizingMask_(appkit.NSViewWidthSizable | appkit.NSViewHeightSizable)
                            host.addSubview_(wv)
                            nswin.setContentView_(host)
                            self._mac_vfx = host
                        else:
                            host.setHidden_(False)
                        wv.setValue_forKey_(False, "drawsBackground")
                        nswin.setOpaque_(False)
                        nswin.setBackgroundColor_(appkit.NSColor.clearColor())
                        nswin.setHasShadow_(True)
                        native_glass = True
                    except Exception:                        # noqa: BLE001
                        native_glass = False
                has_glass_view = bool(native_glass and hasattr(appkit, "NSGlassEffectView"))
                return {"ok": True, "native_glass": native_glass, "native_pills": has_glass_view}
            else:
                self._mac_clear_glass_views()
                self._mac_tb = None
                nswin.setStyleMask_(mask & ~NSFullSize)
                nswin.setTitlebarAppearsTransparent_(False)
                nswin.setTitleVisibility_(getattr(appkit, "NSWindowTitleVisible", 0))
                try:
                    nswin.setToolbar_(None)
                except Exception:                            # noqa: BLE001
                    pass
                if wv is not None:
                    try:
                        wv.setValue_forKey_(True, "drawsBackground")
                    except Exception:                        # noqa: BLE001
                        pass
                nswin.setOpaque_(True)
                nswin.setBackgroundColor_(appkit.NSColor.windowBackgroundColor())
                nswin.setHasShadow_(True)
                return {"ok": True, "native_glass": False, "native_pills": False}

        return self._mac_run_on_ui(_apply)

    @staticmethod
    def _mac_is_fullscreen(nswin):
        return bool(int(nswin.styleMask()) & (1 << 14))      # NSWindowStyleMaskFullScreen

    def _mac_watch_fullscreen(self, nswin):
        """macOS：跟着系统的全屏通知走。点绿色按钮、菜单、快捷键进全屏时不经过 win_fullscreen，只有系统通知知道。
        全屏时必须摘掉那条透明 NSToolbar：系统会把它单独放进一个不透明的窗口盖在屏幕顶上，整条顶栏都看不见；退出时再挂回去。"""
        if getattr(self, "_mac_fs_obs", None):
            return
        center = __import__("Foundation").NSNotificationCenter.defaultCenter()

        def _enter(_note):
            self._fs_on = True
            if nswin.toolbar() is not None:
                nswin.setToolbar_(None)

        def _exit(_note):
            self._fs_on = False
            tb = getattr(self, "_mac_tb", None)
            if tb is not None and nswin.toolbar() is None:
                nswin.setToolbar_(tb)

        # 进：动画开始前就摘；出：动画开始时就改状态（网页随窗口变小会来问），工具栏等退完再挂
        self._mac_fs_obs = [center.addObserverForName_object_queue_usingBlock_(n, nswin, None, f) for n, f in (
            ("NSWindowWillEnterFullScreenNotification", _enter),
            ("NSWindowDidEnterFullScreenNotification", _enter),
            ("NSWindowWillExitFullScreenNotification", lambda _n: setattr(self, "_fs_on", False)),
            ("NSWindowDidExitFullScreenNotification", _exit),
        )]

    def _mac_toggle_fullscreen(self, want):
        """不用 pywebview 的 toggle_fullscreen：它自己记状态，和绿色按钮混着用会记反，退出后还会让绿色按钮不能再进全屏。"""
        nswin = self._window.native

        def _go():
            if self._mac_is_fullscreen(nswin) != want:
                nswin.setCollectionBehavior_(1 << 7)         # NSWindowCollectionBehaviorFullScreenPrimary
                nswin.toggleFullScreen_(None)
        self._mac_run_on_ui(_go)

    def _mac_system_dark(self):
        """macOS：直接从 NSGlobalDomain 读取系统真实深浅色外观，不受 NSWindow 显式 setAppearance 锁定影响。"""
        if sys.platform != "darwin":
            return False
        try:
            foundation = __import__("Foundation")
            dom = foundation.NSUserDefaults.standardUserDefaults().persistentDomainForName_("NSGlobalDomain")
            style = dom.get("AppleInterfaceStyle") if dom else None
            return bool(style and "dark" in str(style).lower())
        except Exception:                                    # noqa: BLE001
            return False

    def _mac_ensure_theme_observer(self):
        """macOS：监听系统深浅色切换通知，实时推送 theme:system 给前端（解决选择“系统”时同步响应系统外观切换）。"""
        if sys.platform != "darwin" or getattr(self, "_mac_theme_obs", None) is not None:
            return
        try:
            foundation = __import__("Foundation")
            dnc = foundation.NSDistributedNotificationCenter.defaultCenter()

            def _on_change(_note):
                # 通知在主线程来，evaluate_js 要等主线程，直接推会互相等死
                self._thread(self._emit, "theme:system", {"dark": self._mac_system_dark()})

            self._mac_theme_obs = dnc.addObserverForName_object_queue_usingBlock_(
                "AppleInterfaceThemeChangedNotification", None, None, _on_change
            )
        except Exception:                                    # noqa: BLE001
            pass

    def _mac_clear_theme_observer(self):
        obs = getattr(self, "_mac_theme_obs", None)
        if obs is None:
            return
        self._mac_theme_obs = None
        try:
            foundation = __import__("Foundation")
            foundation.NSDistributedNotificationCenter.defaultCenter().removeObserver_(obs)
        except Exception:                                    # noqa: BLE001
            pass

    def _mac_clear_glass_views(self):
        """移除已创建的原生 NSGlassEffectView 胶囊视图。"""
        views = getattr(self, "_mac_glass_views", None) or []
        for gv in views:
            try:
                gv.removeFromSuperview()
            except Exception:                                # noqa: BLE001
                pass
        self._mac_glass_views = []

    def win_glass_rects(self, rects):
        """macOS 26+：在 WKWebView 正下方、NSVisualEffectView 正上方精准定位原生 AppKit.NSGlassEffectView 液态玻璃胶囊。
        rects：[{x, y, w, h, r?}, ...]（窗口 CSS 逻辑像素坐标，原点在左上角）。非 macOS 26+ 返回 False 并由前端优雅降级。"""
        if sys.platform != "darwin":
            return False
        try:
            appkit = __import__("AppKit")
            glass_cls = getattr(appkit, "NSGlassEffectView", None)
            host = getattr(self, "_mac_vfx", None)
            wv = getattr(self, "_mac_wk", None)
            nswin = getattr(self._window, "native", None)
            if glass_cls is None or host is None or wv is None or nswin is None:
                return False
            items = []
            if isinstance(rects, (list, tuple)):
                for it in rects[:16]:
                    if not isinstance(it, dict):
                        continue
                    w = float(it.get("w", 0) or 0)
                    h = float(it.get("h", 0) or 0)
                    if w < 10 or h < 10:
                        continue
                    items.append((
                        float(it.get("x", 0) or 0),
                        float(it.get("y", 0) or 0),
                        w,
                        h,
                        float(it.get("r", 0) or (h / 2.0)),
                    ))

            def _sync():
                pool = getattr(self, "_mac_glass_views", None)
                if pool is None:
                    pool = []
                    self._mac_glass_views = pool
                host_h = float(host.bounds().size.height)
                app = nswin.appearance()
                while len(pool) < len(items):
                    gv = glass_cls.alloc().initWithFrame_(appkit.NSMakeRect(0, 0, 0, 0))
                    if hasattr(gv, "setStyle_"):
                        gv.setStyle_(0)                      # NSGlassEffectViewStyleRegular
                    gv.setAppearance_(app)
                    gv.setAutoresizingMask_(appkit.NSViewMinYMargin)          # 贴着顶边走：窗口变高（进全屏）而网页里位置没变时，前端不会重发
                    host.addSubview_positioned_relativeTo_(gv, appkit.NSWindowBelow, wv)
                    pool.append(gv)
                for idx, (x, y, w, h, r) in enumerate(items):
                    gv = pool[idx]
                    gv.setFrame_(appkit.NSMakeRect(x, host_h - y - h, w, h))
                    if hasattr(gv, "setCornerRadius_"):
                        gv.setCornerRadius_(min(r, h / 2.0))
                    gv.setAppearance_(app)
                    gv.setHidden_(False)
                for idx in range(len(items), len(pool)):
                    pool[idx].setHidden_(True)
                return True

            return bool(self._mac_run_on_ui(_sync))
        except Exception:                                    # noqa: BLE001
            return False

    def win_borderless(self, on):
        """新布局：客户区铺满窗口、顶部功能栏当标题栏。Win11 保留系统标题栏样式以支持贴靠布局浮层；
        Win10 去掉 WS_CAPTION 并将 WM_NCCALCSIZE 顶部归零，彻底杜绝双层标题栏与系统按钮重影；
        macOS 启用 Full-Size Content View + 透明统一标题栏 + 底层原生玻璃材质（Liquid Glass）。
        返回 {w, h}（Windows 按钮区）或 {ok, native_glass}（macOS）；关闭返回 False。"""
        if sys.platform == "darwin":
            try:
                return self._mac_apply_glass(bool(on))
            except Exception as e:                           # noqa: BLE001
                import logging
                logging.getLogger("majing.api").warning("macOS Liquid Glass 窗口设置失败: %r", e)
                return {"ok": False, "native_glass": False}
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            def _apply():
                u = ctypes.windll.user32
                hwnd = self._hwnd()
                if not hwnd:
                    return False
                is_win11 = self._is_win11()
                GWL_STYLE = -16
                WS_CAPTION, WS_THICKFRAME, WS_SYSMENU, WS_MINBOX, WS_MAXBOX = 0x00C00000, 0x00040000, 0x00080000, 0x00020000, 0x00010000
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
                self._nc_on = bool(on)
                cur_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
                if on and not is_win11:
                    style = (cur_style & ~WS_CAPTION) | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                else:
                    style = cur_style | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                u.SetWindowLongPtrW(hwnd, GWL_STYLE, style)
                if on and (not getattr(self, "_nc_hook", None) or getattr(self, "_nc_hwnd", None) != hwnd):
                    self._install_nc_hook(hwnd)
                if not is_win11:
                    self._extend_frame_win10(hwnd, 1 if on else 0)
                if not on:
                    try:
                        u.SetWindowRgn(int(self._window.native.webview.Handle.ToInt64()), None, True)       # 还原网页控件的完整区域
                    except Exception:                                                                       # noqa: BLE001
                        pass
                u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)         # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
                if not on:
                    return False
                self._set_form_back()
                w = self._apply_caption_hole(hwnd)
                self._paint_caption(hwnd)
                return {"w": 138, "h": 46} if w else False

            return self._run_on_ui(_apply)
        except Exception as e:                               # noqa: BLE001
            import logging
            logging.getLogger("majing.api").warning("win_borderless 失败: %r", e)
            return False

    def _win_geom(self, hwnd):
        """返回 (窗口矩形, 所在显示器的工作区（不含任务栏）, (左,上,右,下 各自的非客户区宽度))，都是物理像素。"""
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32

        MONITORINFO = _monitorinfo_cls()
        u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        wr, cr, mi, pt = wintypes.RECT(), wintypes.RECT(), MONITORINFO(), wintypes.POINT(0, 0)
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        u.GetWindowRect(hwnd, ctypes.byref(wr))
        u.GetClientRect(hwnd, ctypes.byref(cr))
        u.ClientToScreen(hwnd, ctypes.byref(pt))
        u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
        nc = (pt.x - wr.left, pt.y - wr.top, wr.right - (pt.x + cr.right), wr.bottom - (pt.y + cr.bottom))
        return (wr.left, wr.top, wr.right, wr.bottom), (mi.rcWork.left, mi.rcWork.top, mi.rcWork.right, mi.rcWork.bottom), nc

    def _win_zoomed(self, hwnd):
        import ctypes
        from ctypes import wintypes
        ctypes.windll.user32.IsZoomed.argtypes = [wintypes.HWND]
        return bool(ctypes.windll.user32.IsZoomed(hwnd))

    def win_cmd(self, cmd):
        """min / max / restore / toggle / close。用系统自带的最大化/还原（有 Windows 的放大动画），范围由钩子里的 WM_GETMINMAXINFO 限制在工作区。
        close 发 WM_CLOSE，会照常走“有任务在跑要确认”的关闭流程。返回是否处于最大化。"""
        if sys.platform == "darwin":
            try:
                nswin = getattr(self._window, "native", None)
                if nswin is None:
                    return False

                def _do():
                    if cmd == "min":
                        nswin.miniaturize_(None)
                    elif cmd == "close":
                        nswin.performClose_(None)
                    elif cmd in ("toggle", "max", "restore"):
                        nswin.performZoom_(None)
                    return bool(nswin.isZoomed())

                return bool(self._mac_run_on_ui(_do))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        if cmd == "close":
            u.PostMessageW(hwnd, 0x0010, 0, 0)
            return False
        zoomed = self._win_zoomed(hwnd)
        self._snap_rect = None
        if cmd == "toggle":
            cmd = "restore" if zoomed else "max"
        if cmd == "min":
            u.ShowWindow(hwnd, 6)
        elif cmd == "max" and not zoomed:
            self._normal_rect = self._win_geom(hwnd)[0]          # 最大化前的位置和大小
            u.ShowWindow(hwnd, 3)
        elif cmd == "restore" and zoomed:
            u.ShowWindow(hwnd, 9)
            self._fix_restored(hwnd)
        return self._win_zoomed(hwnd)

    def _fix_restored(self, hwnd, rect=None):
        """系统还原后，WinForms 会按“窗口还带着标题栏”的算法重算尺寸（每最大化/还原一轮宽 +2、高 +46），所以还原完立刻把大小设回最大化前记下的。"""
        import ctypes
        from ctypes import wintypes
        n = rect or getattr(self, "_normal_rect", None)
        if not n:
            return
        u = ctypes.windll.user32
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos(hwnd, None, n[0], n[1], n[2] - n[0], n[3] - n[1], 0x0004 | 0x0010)

    def win_fs(self):
        """现在是不是全屏（F11 / 远程桌面全屏共用同一个状态）。"""
        return bool(getattr(self, "_fs_on", False))

    def win_fullscreen(self, on):
        """远程桌面全屏切换：盖住整块显示器（含任务栏与标题栏），退出时精准还原窗口位置/最大化状态与自定义标题栏挖孔。"""
        want = bool(on)
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            try:
                cur = bool(getattr(self, "_fs_on", False))
                if want != cur and self._window is not None:
                    if sys.platform == "darwin":
                        self._mac_toggle_fullscreen(want)
                    else:
                        self._window.toggle_fullscreen()
                    self._fs_on = want
                return bool(getattr(self, "_fs_on", False))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            def _apply():
                u = ctypes.windll.user32
                hwnd = self._hwnd()
                if not hwnd:
                    return False
                cur = bool(getattr(self, "_fs_on", False))
                if want == cur:
                    return cur
                GWL_STYLE = -16
                CHROME = 0x00CF0000                          # WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINBOX | WS_MAXBOX
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
                MONITORINFO = _monitorinfo_cls()
                u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                u.MonitorFromWindow.restype = wintypes.HANDLE
                u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
                u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

                if want:
                    was_zoomed = self._win_zoomed(hwnd)
                    cur_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
                    wr = wintypes.RECT()
                    u.GetWindowRect(hwnd, ctypes.byref(wr))
                    self._fs_saved = (was_zoomed, cur_style, (wr.left, wr.top, wr.right, wr.bottom))
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
                    self._fs_on = True
                    # 不再先 SW_RESTORE：那样会先缩回普通大小（界面按小窗口重排一次）、再放大到全屏，肉眼可见闪两下。
                    # _fs_on 已置位，WM_GETMINMAXINFO 钩子会放行整块显示器的大小，所以最大化状态下直接铺满即可，一步到位。
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, cur_style & ~CHROME)
                    try:
                        u.SetWindowRgn(int(self._window.native.webview.Handle.ToInt64()), None, True)
                    except Exception:                        # noqa: BLE001
                        pass
                    self._hole = None
                    self._blank_hole = None
                    m = mi.rcMonitor
                    u.SetWindowPos(hwnd, None, m.left, m.top, m.right - m.left, m.bottom - m.top, 0x0020 | 0x0040)
                    return True

                saved = getattr(self, "_fs_saved", None)
                self._fs_on = False
                self._fs_saved = None
                if saved:
                    was_zoomed, old_style, rect = saved
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
                    if was_zoomed:
                        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
                        u.ShowWindow(hwnd, 3)                # SW_MAXIMIZE
                    else:
                        u.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], 0x0004 | 0x0020)
                if getattr(self, "_nc_on", False):
                    self._apply_caption_hole(hwnd)
                    self._paint_caption(hwnd)
                return False

            return bool(self._run_on_ui(_apply))
        except Exception:                                    # noqa: BLE001
            self._fs_on = False
            return False

    def clip_poll(self, since=None):
        """远程桌面剪贴板同步：本机剪贴板变了（计数和 since 不同）才带回文本或图片。"""
        from majing.core import clip
        return clip.poll(since)

    def clip_set(self, text):
        """远程桌面剪贴板同步：把被控端复制的文本写进本机剪贴板。"""
        from majing.core import clip
        return clip.set_text(text)

    def clip_set_image(self, kind, data_b64, width=0, height=0):
        """远程桌面剪贴板同步：把被控端复制的图片（PNG/RGBA）写进本机剪贴板。"""
        from majing.core import clip
        return clip.set_image(kind, data_b64, width, height)

    def rdesk_kbd_grab(self, on):
        """Windows 远程桌面激活聚焦时挂接低级键盘钩子（WH_KEYBOARD_LL），仅拦截系统保留组合键（Win+E/R/D/Tab/X/I/方向键、Alt+Tab、Alt+Esc、Ctrl+Esc、PrintScreen 等）转发给远端桌面，避免误触发本机资源管理器/开始菜单；普通打字与中文输入法完全不经过钩子。"""
        want = bool(on)
        if sys.platform != "win32":
            return {"ok": True, "active": False}
        lock = getattr(self, "_kbd_lock", None)
        if lock is None:
            lock = self._kbd_lock = threading.Lock()
        with lock:
            cur_tid = getattr(self, "_kbd_tid", 0)
            if not want:
                self._kbd_enabled = False
                if cur_tid:
                    try:
                        import ctypes
                        ctypes.windll.user32.PostThreadMessageW(int(cur_tid), 0x0012, 0, 0)  # WM_QUIT
                    except Exception:                        # noqa: BLE001
                        pass
                    self._kbd_tid = 0
                return {"ok": True, "active": False}

            self._kbd_enabled = True
            if cur_tid:
                return {"ok": True, "active": True}

            import queue
            q = queue.SimpleQueue()
            self._kbd_q = q

            def _emit_loop():
                while True:
                    item = q.get()
                    if item is None:
                        break
                    try:
                        target_hwnd = item.pop("_hwnd", 0) if isinstance(item, dict) else 0
                        target_win = self._find_rdesk_win_by_hwnd(target_hwnd) if target_hwnd else None
                        if target_win is not None:
                            target_win.evaluate_js("window.__emit && window.__emit(%s, %s)" % (json.dumps("rdesk:llkey"), json.dumps(item)))
                        else:
                            self._emit("rdesk:llkey", item)
                    except Exception:                        # noqa: BLE001
                        pass

            threading.Thread(target=_emit_loop, daemon=True, name="rdesk-llkey-emit").start()

            def _hook_loop():
                import ctypes
                from ctypes import wintypes
                u = ctypes.windll.user32
                k32 = ctypes.windll.kernel32
                WH_KEYBOARD_LL = 13
                WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
                LLKHF_INJECTED = 0x10

                class KBDLLHOOKSTRUCT(ctypes.Structure):
                    _fields_ = [
                        ("vkCode", wintypes.DWORD),
                        ("scanCode", wintypes.DWORD),
                        ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t),
                    ]

                HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
                u.SetWindowsHookExW.restype = wintypes.HANDLE
                u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
                u.CallNextHookEx.restype = ctypes.c_ssize_t
                u.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
                u.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
                u.GetForegroundWindow.restype = wintypes.HWND
                u.GetAsyncKeyState.argtypes = [ctypes.c_int]
                u.GetAsyncKeyState.restype = ctypes.c_short
                u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
                k32.GetCurrentThreadId.restype = wintypes.DWORD

                win_held = set()
                swallowed = set()
                hhook = None

                def _cb(nCode, wParam, lParam):
                    if nCode == 0 and getattr(self, "_kbd_enabled", False):
                        try:
                            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                            if not (kb.flags & LLKHF_INJECTED):
                                vk = int(kb.vkCode)
                                down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                                up = wParam in (WM_KEYUP, WM_SYSKEYUP)
                                if down or up:
                                    fg = int(u.GetForegroundWindow() or 0)
                                    my_hwnd = int(self._hwnd() or 0)
                                    rd_hwnds = self._rdesk_win_hwnds()
                                    in_fg = bool(fg and (fg == my_hwnd or fg in rd_hwnds))
                                    # 始终放行松开时已经吞掉的按键，避免远端或本机卡键
                                    if up and vk in swallowed:
                                        swallowed.discard(vk)
                                        win_held.discard(vk)
                                        ctrl = bool(u.GetAsyncKeyState(0x11) & 0x8000)
                                        alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
                                        shift = bool(u.GetAsyncKeyState(0x10) & 0x8000)
                                        q.put({"vk": vk, "down": False, "win": bool(win_held), "ctrl": ctrl, "alt": alt, "shift": shift, "_hwnd": fg})
                                        return 1
                                    if in_fg:
                                        ctrl = bool(u.GetAsyncKeyState(0x11) & 0x8000)
                                        alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
                                        shift = bool(u.GetAsyncKeyState(0x10) & 0x8000)
                                        is_win = vk in (0x5B, 0x5C)
                                        intercept = (
                                            is_win
                                            or bool(win_held)
                                            or (alt and vk in (0x09, 0x1B, 0x20))   # Alt+Tab / Alt+Esc / Alt+Space
                                            or (ctrl and vk == 0x1B)                 # Ctrl+Esc
                                            or vk == 0x2C                            # PrintScreen
                                        )
                                        if intercept:
                                            if down:
                                                swallowed.add(vk)
                                                if is_win:
                                                    win_held.add(vk)
                                            else:
                                                swallowed.discard(vk)
                                                win_held.discard(vk)
                                            q.put({"vk": vk, "down": down, "win": bool(win_held), "ctrl": ctrl, "alt": alt, "shift": shift, "_hwnd": fg})
                                            return 1
                                    elif up:
                                        win_held.discard(vk)
                        except Exception:                    # noqa: BLE001
                            pass
                    return u.CallNextHookEx(hhook, nCode, wParam, lParam)

                cb = HOOKPROC(_cb)
                tid = int(k32.GetCurrentThreadId())
                hhook = u.SetWindowsHookExW(WH_KEYBOARD_LL, cb, None, 0)
                if not hhook:
                    with lock:
                        if getattr(self, "_kbd_tid", 0) == tid:
                            self._kbd_tid = 0
                    q.put(None)
                    return
                with lock:
                    if not getattr(self, "_kbd_enabled", False):
                        u.UnhookWindowsHookEx(hhook)
                        q.put(None)
                        return
                    self._kbd_tid = tid
                msg = wintypes.MSG()
                while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    pass
                u.UnhookWindowsHookEx(hhook)
                # 退出钩子前把仍处于按下态的拦截键补发松开事件，防远端卡住 Win 键
                for vk in list(swallowed):
                    q.put({"vk": vk, "down": False, "win": False, "ctrl": False, "alt": False, "shift": False})
                q.put(None)
                with lock:
                    if getattr(self, "_kbd_tid", 0) == tid:
                        self._kbd_tid = 0

            threading.Thread(target=_hook_loop, daemon=True, name="rdesk-llkey-hook").start()
            return {"ok": True, "active": True}

    def win_front(self):
        """把窗口叫到最前面（从托盘叫回来、收到授权弹窗、或第二次启动时用）：最小化着就还原。"""
        if sys.platform == "darwin":
            try:
                def front():
                    n = getattr(self._window, "native", None)
                    if n is not None:
                        if n.isMiniaturized():
                            n.deminiaturize_(None)
                        __import__("AppKit").NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                        n.makeKeyAndOrderFront_(None)

                __import__("PyObjCTools.AppHelper", fromlist=["callAfter"]).callAfter(front)
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform.startswith("linux"):
            try:
                GLib = __import__("gi.repository", fromlist=["GLib"]).GLib

                def _front_gtk():
                    n = getattr(self._window, "native", None)
                    if n is not None:
                        try:
                            n.deiconify()
                        except Exception:                    # noqa: BLE001
                            pass
                        try:
                            n.present()
                        except Exception:                    # noqa: BLE001
                            pass
                    return False

                GLib.idle_add(_front_gtk)
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False
        for fn, at in (("IsIconic", [wintypes.HWND]), ("ShowWindow", [wintypes.HWND, ctypes.c_int]), ("SetForegroundWindow", [wintypes.HWND]), ("BringWindowToTop", [wintypes.HWND])):
            getattr(u, fn).argtypes = at
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        return True

    def win_zoomed(self):
        if sys.platform == "darwin":
            try:
                nswin = getattr(self._window, "native", None)
                return bool(nswin and self._mac_run_on_ui(lambda: bool(nswin.isZoomed())))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        hwnd = self._hwnd()
        return bool(hwnd and self._win_zoomed(hwnd))

    def win_drag(self):
        """按住顶部栏空白处拖动窗口：后端直接读鼠标的物理坐标，不受 150% 这类缩放影响，也不用网页一直发消息。松开左键就结束。
        还原：最大化或贴边状态下，鼠标动了几个像素就还原成原来的大小，并让鼠标留在窗口里按比例对应的位置，接着往下拖（和系统标题栏一样）。
        贴边（Win11 Snap）：鼠标顶到屏幕左/右边缘停一会儿出半透明预览，松开就贴成半屏；顶到上边缘预览全屏，松开就最大化。"""
        if sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                nswin = getattr(self._window, "native", None)
                if nswin is None:
                    return False

                def _drag():
                    ev = appkit.NSApp().currentEvent()
                    if ev is not None:
                        nswin.performWindowDragWithEvent_(ev)
                        return True
                    return False

                return bool(self._mac_run_on_ui(_drag))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        import ctypes
        from ctypes import wintypes
        from majing.core.snap import Overlay
        u = ctypes.windll.user32
        hwnd = self._hwnd()
        if not hwnd:
            return False

        class WP(ctypes.Structure):
            _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("ptMinPosition", wintypes.POINT),
                        ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", wintypes.RECT), ("rcDevice", wintypes.RECT)]
        MONITORINFO = _monitorinfo_cls()
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WP)]
        u.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WP)]
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromPoint.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        zoomed = self._win_zoomed(hwnd)
        r = self._win_geom(hwnd)[0]
        snapped = (not zoomed) and getattr(self, "_snap_rect", None) == r          # 还停在上次贴的位置上
        if not zoomed and not snapped:
            self._normal_rect = r                                                   # 普通状态：记下大小，贴边/最大化后拖开要还原成它
        p0 = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(p0))
        scale = self._dpi_for_window(hwnd) / 96.0

        def snap_target(p):
            """鼠标当前顶着哪条边：返回 (动作, 预览矩形, 贴边后的窗口矩形)，没顶着返回 None。"""
            mon = u.MonitorFromPoint(p, 2)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            u.GetMonitorInfoW(mon, ctypes.byref(mi))
            m, w = mi.rcMonitor, mi.rcWork
            th, gap = max(2, int(3 * scale)), int(8 * scale)
            mid = (w.left + w.right) // 2
            if p.y <= m.top + th:
                return "max", (w.left + gap, w.top + gap, w.right - gap, w.bottom - gap), None
            if p.x <= m.left + th or p.x >= m.right - 1 - th:
                left = p.x <= m.left + th
                prev = (w.left + gap, w.top + gap, mid - gap // 2, w.bottom - gap) if left else (mid + gap // 2, w.top + gap, w.right - gap, w.bottom - gap)
                nc = self._win_geom(hwnd)[2]                                        # 窗口矩形比“看得见的窗口”四边各大一圈（不可见的缩放边）
                win = (w.left - nc[0], w.top, mid + nc[2], w.bottom + nc[3]) if left else (mid - nc[0], w.top, w.right + nc[2], w.bottom + nc[3])
                return "left" if left else "right", prev, win
            return None

        def loop():
            nonlocal p0, r
            p = wintypes.POINT()
            if zoomed or snapped:
                while u.GetAsyncKeyState(0x01) & 0x8000:
                    u.GetCursorPos(ctypes.byref(p))
                    if abs(p.x - p0.x) + abs(p.y - p0.y) > 6 * scale:
                        break
                    time.sleep(0.01)
                else:
                    return                                    # 没拖就松手了（单击/双击），不还原
                wr, work, _nc = self._win_geom(hwnd)
                nr = getattr(self, "_normal_rect", None)
                if nr is None:
                    return
                nw, nh = nr[2] - nr[0], nr[3] - nr[1]                 # 用记下的大小（系统记的那份会被 WinForms 放大）
                ratio = min(1.0, max(0.0, (p.x - wr[0]) / float(max(1, wr[2] - wr[0]))))
                left = int(p.x - nw * ratio)
                top = int(p.y - 22 * scale)                   # 鼠标留在顶栏中间的高度
                if zoomed:
                    pl = WP()
                    pl.length = ctypes.sizeof(WP)
                    u.GetWindowPlacement(hwnd, ctypes.byref(pl))
                    pl.showCmd = 1                            # SW_SHOWNORMAL：直接还原到我们指定的位置，不先跳回旧位置
                    pl.rcNormalPosition = wintypes.RECT(left, top, left + nw, top + nh)
                    u.SetWindowPlacement(hwnd, ctypes.byref(pl))
                self._fix_restored(hwnd, (left, top, left + nw, top + nh))
                self._snap_rect = None
                time.sleep(0.03)
                r = self._win_geom(hwnd)[0]
                p0 = wintypes.POINT(p.x, p.y)
            ov = Overlay()
            target, since = None, 0.0
            try:
                while u.GetAsyncKeyState(0x01) & 0x8000:
                    u.GetCursorPos(ctypes.byref(p))
                    u.SetWindowPos(hwnd, None, r[0] + p.x - p0.x, r[1] + p.y - p0.y, 0, 0, 0x0001 | 0x0004 | 0x0010)     # NOSIZE|NOZORDER|NOACTIVATE
                    t = snap_target(p)
                    key = (t[0], t[1]) if t else None
                    if key != (target[0], target[1]) if target else key is not None:
                        target, since = t, time.time()
                        ov.hide()
                    elif t and time.time() - since > 0.2:
                        ov.show(t[1])                                   # 停满 0.2 秒才出预览（路过屏幕边缘/跨显示器不触发）
                    ov.pump()
                    time.sleep(0.008)
                if target and ov.shown:                                 # 松手时预览还在 = 贴边
                    ov.hide()
                    if target[0] == "max":
                        self._normal_rect = getattr(self, "_normal_rect", None) or r
                        u.ShowWindow(hwnd, 3)
                    else:
                        w = target[2]
                        u.SetWindowPos(hwnd, None, w[0], w[1], w[2] - w[0], w[3] - w[1], 0x0004 | 0x0010)
                        self._snap_rect = self._win_geom(hwnd)[0]
            finally:
                ov.close()
        self._thread(loop)
        return True

    def set_titlebar(self, mode):
        """Win11：把系统标题栏染成和页面同色；macOS：切换原生 NSWindow 深浅色外观（'system' 清除显式锁定以真正跟随系统）。"""
        if sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                self._mac_ensure_theme_observer()
                n = getattr(self._window, "native", None)
                if n is not None:
                    def _apply():
                        if mode == "system":
                            app = None
                        else:
                            name = "NSAppearanceNameDarkAqua" if mode == "dark" else "NSAppearanceNameAqua"
                            app = appkit.NSAppearance.appearanceNamed_(name)
                        n.setAppearance_(app)
                        vfx = getattr(self, "_mac_vfx", None)
                        if vfx is not None:
                            vfx.setAppearance_(app)
                        for gv in getattr(self, "_mac_glass_views", None) or []:
                            gv.setAppearance_(app)
                        return True

                    ok = bool(self._mac_run_on_ui(_apply))
                    if mode == "system":
                        self._emit("theme:system", {"dark": self._mac_system_dark()})
                    return ok
                return True
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            hwnd = self._hwnd()
            if not hwnd:
                return False
            dark = mode == "dark"
            self._cap_dark = dark
            if getattr(self, "_nc_on", False):
                self._set_form_back()
                self._paint_caption(hwnd)

            def put(attr, val):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(ctypes.c_int(val)), 4)

            def rgb(r, g, b):
                return r | (g << 8) | (b << 16)
            bg = rgb(0x28, 0x2A, 0x36) if dark else rgb(0xF5, 0xF5, 0xF5)
            put(20, 1 if dark else 0)                     # 深色标题栏按钮
            put(35, rgb(*self._cap_bg()) if getattr(self, "_nc_on", False) else bg)       # 标题栏底色（弹窗压暗时一起压暗）
            put(36, rgb(255, 255, 255) if dark else rgb(0, 0, 0))   # 标题文字
            # 窗口边框色：DWM 会把它以“相加”的方式再叠到客户区最外一列像素上（暗色下 #5A5E72 + 页面底色 = 一条亮白线），
            # 所以暗色用黑：外圈是一条深色细边（和桌面区分开），里面那一列相加后正好等于页面底色，看不出线。浅色相加会饱和成白，和 #F5F5F5 差别很小，保持灰边。
            put(34, self._border_rgb())
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------ PPT
    def ppt_detect(self):
        return ppt_engine.detect()

    def _drop_old(self, paths):
        """重新转换前，删掉这个会话里上一次生成的输出（只删自己生成过的），免得每调一次参数桌面上就多一份“xxx (2)”。"""
        for p in paths or []:
            if p in self._made:
                self._made.discard(p)
                try:
                    if os.path.isfile(p):
                        os.remove(p)
                except OSError:
                    pass

    def start_drag(self, paths):
        """把输出文件从窗口里用鼠标拖出去（拖到资源管理器、桌面、聊天窗口都行）：在窗口线程上发起系统拖放，只允许复制。前端在鼠标按下并移动后调用。"""
        paths = [p for p in (paths or []) if isinstance(p, str) and os.path.isfile(p)]
        if not paths or self._dragging or self._window is None:
            return False
        if sys.platform == "darwin":
            return self._mac_drag(paths=paths)["ok"]
        if sys.platform != "win32":
            return False
        import logging
        lg = logging.getLogger("majing.drag")
        try:
            import clr  # noqa: F401
            from System import Action
            from System.Collections.Specialized import StringCollection
            from System.Windows.Forms import DataObject, DragDropEffects
            form = self._window.native
        except Exception as e:                                # noqa: BLE001
            lg.warning("没法发起拖放：%s", e)
            return False

        def go():
            self._dragging = True
            try:
                sc = StringCollection()
                for p in paths:
                    sc.Add(p)
                d = DataObject()
                d.SetFileDropList(sc)
                r = form.DoDragDrop(d, DragDropEffects.Copy)
                lg.info("拖出 %s → %s", paths, r)
            except Exception as e:                            # noqa: BLE001
                lg.warning("拖放出错：%s", e)
            finally:
                self._drag_end = time.time()
                self._dragging = False
        try:
            form.BeginInvoke(Action(go))
        except Exception as e:                                # noqa: BLE001
            lg.warning("发起拖放失败：%s", e)
            return False
        return True

    def drag_active(self):
        """正在拖出，或刚拖完不久：窗口收到的 drop 要忽略（不然拖出去又落回自己窗口，输出文件会被当成新输入）。"""
        return self._dragging or (time.time() - self._drag_end) < 1.0

    def ppt_start(self, files, opts):
        if "ppt" in self._busy:
            return False
        self._drop_old(opts.get("replace"))
        self._ppt_stop = False
        self._busy["ppt"] = "PPT 还在转换"
        self._thread(self._ppt_run, list(files), dict(opts))
        return True

    def ppt_stop(self):
        self._ppt_stop = True
        return True

    def _ppt_run(self, files, o):
        pythoncom = None
        if sys.platform == "win32":
            import pythoncom
            pythoncom.CoInitialize()
        opt = ppt_engine.PptOptions(width=int(o.get("width", 3840)), jpeg=bool(o.get("jpeg")), notes=bool(o.get("notes", True)), skip_hidden=bool(o.get("skipHidden", True)), out_dir=self.download_dir())
        eng = ppt_engine.make_engine()
        try:
            try:
                eng.start()
                self._emit("ppt:engine", eng.name or "")
            except Exception as e:
                for i in range(len(files)):
                    self._emit("ppt:file", {"idx": i, "state": "err", "error": str(e)})
                return
            for idx, path in enumerate(files):
                if self._ppt_stop:
                    self._emit("ppt:file", {"idx": idx, "state": "cancel"})
                    continue
                self._emit("ppt:file", {"idx": idx, "state": "run"})
                try:
                    r = eng.convert(path, opt, lambda i, n, idx=idx: self._emit("ppt:progress", {"idx": idx, "i": i, "n": n}), lambda: self._ppt_stop)
                    self._made.add(r.output)
                    self._emit("ppt:file", {"idx": idx, "state": "done", "output": r.output, "pages": r.pages, "w": r.img_w, "h": r.img_h, "warning": r.warning})
                    self._log("ppt", path, r.output, True, "%s 页 · %s×%s%s" % (r.pages, r.img_w, r.img_h, (" · " + r.warning) if r.warning else ""))
                except ppt_engine.Cancelled:
                    self._emit("ppt:file", {"idx": idx, "state": "cancel"})
                except Exception as e:
                    self._emit("ppt:file", {"idx": idx, "state": "err", "error": str(e)})
                    self._log("ppt", path, "", False, str(e))
        finally:
            eng.close()
            if pythoncom:
                pythoncom.CoUninitialize()
            self._busy.pop("ppt", None)
            self._emit("ppt:done", None)

    # ------------------------------------------------------------------ 转换历史（长期保存）
    def _log(self, kind, src, output, ok, detail):
        return        # 2.0.5 起关闭转换历史：不再记录（history_* 接口保留，旧数据不动）
        try:
            size = os.path.getsize(output) if output and os.path.exists(output) else 0
            detail = str(detail).split("：(")[0].split("\n")[0][:120]          # 去掉 COM 原始报错元组，历史里只留人话
            history.add(kind, os.path.basename(src), src, output, ok, detail, size)
            self._emit("history:changed", {"kind": kind})
        except Exception:
            pass

    # ------------------------------------------------------------------ 格式转换
    def convert_targets(self):
        def lab(k):
            return {"mp4": "MP4（H.264，兼容最好）", "mp4-h265": "MP4（H.265，体积小）", "webm": "WebM", "mkv": "MKV", "mov": "MOV", "avi": "AVI",
                    "flv": "FLV", "wmv": "WMV", "mpg": "MPG", "ts": "TS", "gif": "GIF 动图", "ico": "ICO 图标"}.get(k, k.upper())
        return {"video": [{"key": k, "label": lab(k)} for k in media.VIDEO_OUT] + [{"key": k, "label": "只要声音 · " + k.upper()} for k in media.AUDIO_OUT],
                "audio": [{"key": k, "label": lab(k)} for k in media.AUDIO_OUT],
                "image": [{"key": k, "label": lab(k)} for k in media.IMAGE_OUT]}

    def ff_status(self):
        d = ffsetup.find()
        if d:
            media.set_ffmpeg_dir(d)
        return {"ready": bool(d)}

    def ff_download(self):
        if "ff" in self._busy:
            return False
        self._busy["ff"] = "正在下载转换组件"

        def run():
            try:
                ffsetup.download(lambda g, t: self._emit("ff:progress", {"got": g, "total": t}))
                self._emit("ff:done", {"error": ""})
            except Exception as e:
                self._emit("ff:done", {"error": str(e) or e.__class__.__name__})
            finally:
                self._busy.pop("ff", None)
        self._thread(run)
        return True

    def convert_start(self, items, quality="balanced", vscale="orig", iscale="orig", replace=None):
        """items: [{path, kind, target}]；replace：上一次生成的输出路径（重新转换前删掉）"""
        if "cv" in self._busy:
            return False
        self._drop_old(replace)
        d = ffsetup.find()
        if not d:
            return False
        media.set_ffmpeg_dir(d)
        self._cv_stop = False
        self._busy["cv"] = "格式转换还在进行"
        self._thread(self._cv_run, list(items), quality, vscale, iscale)
        return True

    def convert_stop(self):
        self._cv_stop = True
        for job in list(self._cv_jobs):
            media.cancel(job)
        return True

    def _cv_run(self, items, quality, vscale, iscale):
        """音视频一个个转（ffmpeg 自己会用满 CPU）；图片每张只用一个核，几张一起转。"""
        used, lock = set(), threading.Lock()

        def one(idx, it):
            if self._cv_stop:
                self._emit("cv:file", {"idx": idx, "state": "cancel"})
                return
            kind, target = it["kind"], it["target"]
            spec = media.target_spec(kind, target)
            if not spec:
                self._emit("cv:file", {"idx": idx, "state": "err", "error": "不支持的目标格式"})
                return
            with lock:                                       # 同名的要错开，不能两张同时占一个名字
                out = _unique_out(it["path"], spec[1], used, self.download_dir())
            job = media.Job(it["path"], out, kind, target, quality, {"video": vscale, "image": iscale}.get(kind, "orig"))
            self._cv_jobs.add(job)
            self._emit("cv:file", {"idx": idx, "state": "run"})
            err = "已取消" if self._cv_stop else media.run_job(job, lambda f, eta: self._emit("cv:progress", {"idx": idx, "f": f, "eta": eta}))
            self._cv_jobs.discard(job)
            if err:
                self._emit("cv:file", {"idx": idx, "state": "cancel" if err == "已取消" else "err", "error": err})
                if err != "已取消":
                    self._log("convert", it["path"], "", False, str(err))
                return
            self._made.add(out)
            self._emit("cv:file", {"idx": idx, "state": "done", "output": out, "size": os.path.getsize(out)})
            self._log("convert", it["path"], out, True, "转成 " + str(target).upper())

        try:
            with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as ex:
                imgs = [ex.submit(one, i, it) for i, it in enumerate(items) if it["kind"] == "image"]
                for i, it in enumerate(items):
                    if it["kind"] != "image":
                        one(i, it)
                for f in imgs:
                    f.result()
        finally:
            self._busy.pop("cv", None)
            self._emit("cv:done", None)

    # ------------------------------------------------------------------ PDF 划词修复（输出新文件）
    def pdf_inspect(self, paths):
        """批量预检 PDF：返回 {path: {ok, pages, fixed, encrypted, error?}}，避免对已修复文件重复处理。"""
        from majing.core import pdffix
        out = {}
        for p in paths or []:
            out[p] = pdffix.inspect_pdf(p)
        return out

    def pdf_fix_start(self, files, opts=None):
        if "pdf" in self._busy:
            return False
        self._pdf_stop = False
        self._busy["pdf"] = "PDF 划词修复还在进行"
        self._thread(self._pdf_run, list(files))
        return True

    def pdf_fix_stop(self):
        self._pdf_stop = True
        return True

    def _pdf_run(self, files):
        from majing.core import pdffix
        out_dir = self.download_dir()
        used = set()
        try:
            for idx, path in enumerate(files):
                if self._pdf_stop:
                    self._emit("pdf:file", {"idx": idx, "path": path, "state": "cancel"})
                    continue
                self._emit("pdf:file", {"idx": idx, "path": path, "state": "run"})
                try:
                    r = pdffix.fix_pdf(
                        path,
                        out_dir=out_dir,
                        used=used,
                        on_progress=lambda i, n, idx=idx, path=path: self._emit("pdf:progress", {"idx": idx, "path": path, "i": i, "n": n}),
                        is_cancelled=lambda: self._pdf_stop,
                    )
                    if r["status"] == "skipped":
                        self._emit("pdf:file", {"idx": idx, "path": path, "state": "skip", "reason": r["reason"], "pages": r.get("pages", 0), "size": r.get("size", 0)})
                    else:
                        self._made.add(r["output"])
                        self._emit("pdf:file", {
                            "idx": idx, "path": path, "output": r["output"], "state": "done",
                            "pages": r["pages"], "coverage": r["coverage"], "seconds": r["seconds"],
                            "size": r["size"], "old_size": r["old_size"], "errors": r["errors"],
                        })
                except pdffix.Cancelled:
                    self._emit("pdf:file", {"idx": idx, "path": path, "state": "cancel"})
                except Exception as e:                           # noqa: BLE001
                    self._emit("pdf:file", {"idx": idx, "path": path, "state": "err", "error": pdffix.friendly_error(e)})
        finally:
            self._busy.pop("pdf", None)
            self._emit("pdf:done", None)

    # ------------------------------------------------------------------ SSH 管理（主机 / 两端直连传输 / 内嵌命令行）
    def ssh_hosts(self):
        """主机列表（和 ~/.ssh/config 同步）+ 通用密钥状态 + “自动配置密钥”开关。"""
        try:
            hosts = sshhosts.list_hosts()
            try:
                from majing.core import devdisco
                devdisco.annotate_hosts(hosts)               # self_host：本机自己（不显示）；same_account：同账号设备（排最前，图标上有个小人）
                from majing.core import hostsync
                hostsync.annotate(hosts)                     # synced：在账号里的，和只在本机的分两组
            except Exception as e:                           # noqa: BLE001
                logging.getLogger("majing.ssh").warning("主机列表标注失败：%s", e)
            known = sshhosts.load_os()
            for h in hosts:
                h["os"] = known.get(h["alias"])              # {family, name}；没认出来过是 None
            return {"ok": True, "hosts": hosts, "key": sshhosts.key_status(), "status": sshhosts.load_status(),
                    "config": os.path.join(sshhosts.ssh_dir(), "config")}
        except Exception as e:
            return {"ok": False, "error": "读取 ssh 配置失败：%s" % e}

    def ssh_password(self, alias):
        """编辑主机时显示已保存的密码（明文保存，用户要求能反复看到）。"""
        return {"ok": True, "password": sshhosts.get_password(alias)}

    def ssh_test(self, h):
        """测试一组参数（可以是还没保存的）。已保存的主机编辑时不改密码，就用保存的那个。"""
        p = dict(h)
        if not p.get("password") and p.get("old_alias"):
            try:
                p["password"] = sshhosts._load_pw().get(p["old_alias"], "")
            except Exception:
                pass
        p.setdefault("port", 22)
        return sshhosts.test(p)

    def _ui_visible(self):
        """窗口是不是真的开在屏幕上（没缩到托盘、没最小化）。界面的定时轮询在看不见时没有意义，直接跳过。"""
        if sys.platform != "win32":
            return True
        now = time.time()
        t, v = getattr(self, "_vis_cache", (0, True))
        if now - t < 2:
            return v
        try:
            import ctypes
            u = ctypes.WinDLL("user32")
            h = ctypes.c_void_p(self._hwnd() or 0)
            v = not h.value or bool(u.IsWindowVisible(h) and not u.IsIconic(h))
        except Exception:                                    # noqa: BLE001
            v = True
        self._vis_cache = (now, v)
        return v

    def ssh_check(self, alias, auto=False):
        """测一台主机。auto=True：界面定时复测，窗口看不见时不测，看得见时按 hostcheck 的规则复用连接、失败退避。"""
        if auto and not self._ui_visible():
            return {"ok": False, "skipped": True}
        r = hostcheck.check(alias, bool(auto))
        if r and r.get("ok") and not r.get("cached"):
            self._maybe_auto_key(alias, r.get("via"))
            self._thread(self._auto_pyls, alias)
        return r

    def _on_ssh_session(self, alias):
        self._thread(self._auto_vsc, alias)
        self._thread(self._auto_setup_key, alias)
        self._thread(self._auto_pyls, alias)

    def _auto_pyls(self, alias, again=False):
        """连得上的 Linux 主机都在后台装好代码分析组件；别人临时共享的电脑不装。"""
        h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
        if h and not h.get("temp_share"):
            pylsetup.auto(alias, again)

    def _maybe_auto_key(self, alias, via=None):
        if not alias:
            return
        if via == "key":
            h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
            if not h or h.get("common_key") or h.get("auto") or h.get("temp_share"):
                return
        self._thread(self._auto_setup_key, alias)

    def _auto_setup_key(self, alias):
        """主机连接成功后静默配好本机的 SSH 密钥（不打扰用户）。同步只带密码不带私钥，新电脑就靠这里自己配上。"""
        alias = (alias or "").strip()
        if not alias:
            return
        h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
        if not h or h.get("auto") or h.get("temp_share"):
            return
        now = time.time()
        st = self._key_auto.get(alias)
        if st and (st.get("run") or (st.get("ok") and h.get("common_key")) or now - st.get("t", 0) < min(86400, 600 * 4 ** (st.get("fails", 1) - 1))):      # 配不上的（对方不许用密钥等）越隔越久再试
            return
        if h.get("common_key"):
            last_st = sshhosts.load_status().get(alias) or {}
            if last_st.get("ok") and last_st.get("via") == "key":
                self._key_auto[alias] = {"ok": True, "t": now, "run": False}
                return
        fails = (st or {}).get("fails", 0)
        self._key_auto[alias] = {"ok": False, "t": now, "run": True, "fails": fails + 1}
        with self._key_lock:
            try:
                r = sshhosts.setup_key_for(alias)
                ok = bool(r and r.get("ok"))
                self._key_auto[alias] = {"ok": ok, "t": time.time(), "run": False, "fails": 0 if ok else fails + 1}
                if ok:
                    self._emit("ssh:keyauto", {"alias": alias, "ok": True})
            except Exception as e:                           # noqa: BLE001
                logging.getLogger("majing.ssh").info("自动配置通用密钥 %s 跳过：%s", alias, e)
                self._key_auto[alias] = {"ok": False, "t": time.time(), "run": False, "fails": fails + 1}

    def _auto_vsc(self, alias):
        """连上主机后自动在服务器上装 VS Code Server（已经装好的几秒就过）：本机没有 VS Code、不是 Linux、网络不通等都静默跳过，失败 30 分钟后才再试。
        这样服务器上总有 VS Code Remote 需要的东西（还自带 ripgrep，编辑器里的搜索也更快）。进度走 vsc:progress（auto=True），界面只在头部显示一行小字。"""
        if os.environ.get("MAJING_NO_AUTO_VSC"):
            return
        now = time.time()
        st = self._vsc_auto.get(alias)
        if st and (st["ok"] or st.get("run") or now - st["t"] < 1800):
            return
        st = self._vsc_auto[alias] = {"ok": False, "t": now, "run": True}
        log = logging.getLogger("majing.vsc")
        last = [None, -1, 0.0]                               # 限频：上传回调每 32KB 一次，界面不需要那么多；步骤/百分比变了且距上次 ≥1 秒才发

        def prog(step, pct, msg):
            now = time.time()
            if (step, pct) != (last[0], last[1]) and (step != last[0] or now - last[2] >= 1.0 or pct in (0, 100)):
                last[0], last[1], last[2] = step, pct, now
                self._emit("vsc:progress", {"alias": alias, "step": step, "pct": pct, "text": msg, "auto": True})
        with self._vsc_lock:
            try:
                text = vscserver.install(alias, prog, allow_windows=False)         # 自动只管 Linux；Windows 主机（安装包 200MB+）等用户点“在 VSCode 打开”才装
                st["ok"] = True
                log.info("自动安装 %s：%s", alias, text)
                self._emit("vsc:done", {"alias": alias, "ok": True, "text": text, "auto": True})
            except Exception as e:                           # noqa: BLE001
                log.info("自动安装 %s 没成功（静默）：%s", alias, e)
                self._emit("vsc:done", {"alias": alias, "ok": False, "text": str(e), "auto": True})
            finally:
                st["run"] = False; st["t"] = time.time()

    # ------------------------------------------------------------------ GPU 总览（只在打开页面或点刷新时采样一次，不定时）
    def gpu_state(self):
        """拿最近一次的采样结果（各主机）。"""
        return gpumon.monitor.state()

    def gpu_sample_now(self):
        """采样一次所有已连接的主机，结果走 gpu:sample 事件推给界面。同一时间只跑一轮；窗口缩到托盘或最小化时不采。"""
        if not self._ui_visible():
            return {"ok": True, "busy": False, "skipped": True}
        if getattr(self, "_gpu_running", False):
            return {"ok": True, "busy": True}
        self._gpu_running = True

        def run():
            try:
                gpumon.monitor.sample_all()
            finally:
                self._gpu_running = False
        self._thread(run)
        return {"ok": True, "busy": False}

    def gpu_training_now(self, alias):
        """刷新正在查看的主机的 W&B 训练进度。"""
        gpumon.monitor.sample_training_now(alias)

    def ssh_curve_runs(self, alias, root=""):
        """「曲线」里能选的训练：正在跑的，加上打开的文件夹里找到的 W&B 本地记录。只读。"""
        return wandbcurves.list_runs(alias, root, gpumon.monitor.wandb_dirs(alias))

    def ssh_curve_read(self, alias, path, rev="", view=None):
        """读一次训练记下的全部数值；more=True 表示还没读完，接着再调；rev 没变只回 same。view = 横轴、分多少段、只要哪个指标、放大的范围。"""
        return wandbcurves.read_run(alias, path, rev, view)

    def ssh_save(self, h, old_alias=None):
        def login(alias):
            try:
                p = sshhosts._params(alias)
            except ConnectionError:
                return None
            return [p.get(k) for k in ("addrs", "host", "port", "user", "password", "identity", "jump")]

        before = login(old_alias or (h or {}).get("alias") or "")
        new = not old_alias and before is None
        try:
            saved = sshhosts.save_host(h, old_alias)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except OSError as e:
            return {"ok": False, "error": "写入 ssh 配置失败：%s" % e}
        if before is not None and login(saved.get("alias") or "") != before:
            for a in {old_alias, saved.get("alias")} - {None, ""}:
                sshhosts.host_changed(a)
                pylsetup.forget(a)
        note = ""
        self._key_auto.pop(saved.get("alias") or "", None)
        if old_alias and old_alias != saved.get("alias"):
            self._key_auto.pop(old_alias, None)
        if saved.get("alias") and not saved.get("auto") and not saved.get("temp_share") and not saved.get("common_key"):
            self._thread(self._auto_setup_key, saved["alias"])
        try:
            from majing.core import hostsync
            if not saved.get("auto"):                        # 自动发现的同账号设备不上云，也不留墓碑
                if old_alias and old_alias != saved.get("alias"):
                    hostsync.mark_host_renamed(old_alias, saved["alias"])
                elif saved.get("alias"):
                    hostsync.mark_host_updated(saved["alias"], new=new)
        except Exception:
            pass
        return {"ok": True, "host": saved, "note": note}

    def ssh_delete(self, alias):
        cur = next((h for h in sshhosts.list_hosts() if h["alias"] == alias), None)
        if cur and cur.get("temp_share"):
            sshhosts.disconnect_temp_share(alias, remote=True)
            return True
        sshhosts.delete_host(alias)
        if cur and cur.get("auto"):                          # 自动发现的同账号设备：按设备 ID 记删除标记，经云同步让所有同账号设备都删掉、不再加回
            from majing.core import devdisco
            try:
                from majing.core import hostsync
                hostsync.mark_device_deleted(devdisco.device_of_host(cur))
            except Exception:
                pass
            devdisco.monitor.wake()
            return True
        try:
            from majing.core import hostsync
            hostsync.mark_host_deleted(alias)
        except Exception:
            pass
        return True

    def ssh_delete_batch(self, aliases):
        """批量删除多台主机，并触发多端云同步。"""
        done = []
        for al in (aliases or []):
            s = str(al or "").strip()
            if not s:
                continue
            try:
                self.ssh_delete(s)
                done.append(s)
            except Exception:                                # noqa: BLE001
                pass
        return {"ok": True, "deleted": done}

    def ssh_set_remark(self, alias, remark=""):
        """设置或清空主机的显示备注，并同步到同账号其他设备。"""
        try:
            saved = sshhosts.set_remark(alias, remark)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        try:
            from majing.core import hostsync
            if not saved.get("auto"):
                hostsync.mark_host_updated(saved["alias"])
        except Exception:                                    # noqa: BLE001
            pass
        return {"ok": True, "host": saved}

    def ssh_set_pinned(self, alias, pinned=True):
        """置顶或取消置顶主机，并同步到同账号其他设备。"""
        try:
            saved = sshhosts.set_pinned(alias, bool(pinned))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        try:
            from majing.core import hostsync
            if not saved.get("auto"):
                hostsync.mark_host_updated(saved["alias"])
        except Exception:                                    # noqa: BLE001
            pass
        return {"ok": True, "host": saved}

    def ssh_share_send(self, aliases, target):
        """把选中的主机（地址、密码、跳板）发给目标用户名或码境设备 ID，对方不用确认，直接出现在他的主机列表里。
        只发密码不发私钥，对方的工具箱连上后配他自己的。"""
        from majing.core import devdisco
        target = str(target or "").strip()
        if not target:
            return {"ok": False, "error": "请输入对方的 ID 或用户名。"}
        try:
            exported = sshhosts.export_share_hosts(aliases)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "读取主机配置失败：%s" % e}
        r = devdisco.hostshare_req({"action": "send", "target": target, "hosts": exported}, timeout=20)
        return r

    def _take_share(self, offer):
        """别人分享来的主机：不用确认，收到就领取并加进主机列表，再同步到本账号所有设备（几台设备同时在线时，先领到的那台处理）。"""
        from majing.core import devdisco, hostsync
        log = logging.getLogger("majing.ssh")
        oid = str(offer.get("id") or "")
        lost = False                                         # 上一次请求没收到回应：服务器可能已经算领走了
        for wait in (0, 3, 10, 30):
            time.sleep(wait)
            r = devdisco.hostshare_req({"action": "respond", "id": oid, "decision": "accept"}, timeout=15)
            if not r.get("offline"):
                break
            lost = True
        if r.get("ok"):
            offer = r.get("offer") or offer
        elif not (lost and r.get("gone")):
            if not r.get("gone"):                            # 没领到的留在服务器上，下次连上再领；gone 是别的设备已经处理了
                log.warning("领取分享来的主机失败：%s", r.get("error"))
            return
        try:
            with self._share_in_lock:
                had = {h["alias"] for h in sshhosts.list_hosts()}
                res = sshhosts.import_shared_hosts(offer.get("hosts") or [], from_user=str(offer.get("from_user") or ""),
                                                    on_save=lambda a: hostsync.mark_host_updated(a, new=a not in had))
        except Exception as e:                               # noqa: BLE001
            log.exception("导入分享来的主机失败")
            res = {"error": str(e)}
        touched = res.get("aliases") or []
        if touched:
            try:
                hostsync.monitor.trigger_now()
            except Exception:                                # noqa: BLE001
                pass
            self._emit("hosts:synced", {"count": len(touched), "from_share": True})
            pws = sshhosts._load_pw()
            for al in res.get("added") or []:                # 用对方给的密码连上去，配好本机自己的密钥（窗口没开着也配）
                if pws.get(al):
                    self._thread(self._auto_setup_key, al)
        log.info("收到 %s 分享的主机：新增 %s，合并 %s，已有 %s", offer.get("from_user"), res.get("added"), res.get("merged"), res.get("skipped"))
        while not self._ui_visible():                        # 窗口在托盘里就等打开了再提示，不然用户不知道主机是谁发来的
            time.sleep(2)
        self._emit("hostshare:added", {"from": offer.get("from_name") or offer.get("from_user") or "码境用户", "error": res.get("error") or "",
                                       **{k: res.get(k) or [] for k in ("added", "merged", "skipped", "failed")}})

    def ssh_ls(self, alias, path="", deep=False):
        """列目录。deep：顺带把下一层子文件夹也读好，读到后推 fs:sub {alias, dirs}。"""
        return sshhosts.fs_list(alias, path, bool(deep))

    def ssh_find_module(self, alias, roots, parts):
        """编辑器代码跳转用：在 roots 里依次找 Python 模块的源文件。"""
        return sshhosts.fs_find_module(alias, roots or [], parts or [])

    def ssh_py_paths(self, alias):
        """编辑器代码跳转用：远端 python 的 sys.path。"""
        return sshhosts.py_paths(alias)

    def ssh_mkdir(self, alias, parent, name):
        return sshhosts.fs_mkdir(alias, parent, name)

    def ssh_rename(self, alias, parent, old, new):
        return sshhosts.fs_rename(alias, parent, old, new)

    def ssh_rm(self, alias, parent, names):
        return sshhosts.fs_delete(alias, parent, names)

    def ssh_trash(self, alias, parent, names):
        return sshhosts.fs_trash(alias, parent, names)

    def ssh_restore(self, alias, pairs):
        return sshhosts.fs_restore(alias, pairs)

    def ssh_move(self, alias, paths, dest):
        """移到 dest 里。返回 {ok, count, pairs, dirs: {目录: 现在的内容}, error?}，移了一半出错也带着 pairs 和 dirs。"""
        return sshhosts.fs_move_to(alias, paths, dest)

    def ssh_watch(self, alias, dirs=None, files=None):
        """盯着这些文件夹和文件（隔 20 秒报一次到，不报就停）。有变化推 fs:sub / fs:chg {alias, files: [[路径, mtime, 大小]], gone}。"""
        fswatch.watch(alias, dirs, files)
        return {"ok": True}

    def ssh_cp(self, alias, parent, names, dest):
        return sshhosts.fs_copy(alias, parent, names, dest)

    def ssh_mv_paths(self, alias, pairs):
        return sshhosts.fs_move_paths(alias, pairs)

    def ssh_rm_paths(self, alias, paths):
        return sshhosts.fs_rm_paths(alias, paths)

    def ssh_sysinfo(self, alias):
        """主机的系统、CPU、内存、系统盘（型号和占用）。界面点开主机或点刷新时调用一次，不定时。"""
        return sshhosts.sysinfo(alias)

    def ssh_env(self, alias):
        """主机的环境：有哪些 conda 环境、现在用哪个。只读。"""
        return sshhosts.env_info(alias)

    def ssh_set_env(self, alias, env):
        """终端和运行脚本用哪个环境（只记在本机，不改服务器）。"""
        r = sshhosts.set_env(alias, env)
        if r.get("ok"):
            pyls.stop(alias)                                     # 分析要跟着换环境
        return r

    def ssh_py_open(self, alias, path, folder=""):
        """编辑器代码分析：确保服务器上的分析在跑（没装组件返回 ok=False）。"""
        return pyls.open_(alias, path, folder)

    def ssh_py_sync(self, alias, sid, msgs):
        """编辑器代码分析：按顺序送去打开 / 改动 / 关闭文件。"""
        return pyls.sync(alias, sid, msgs)

    def ssh_py_ask(self, alias, sid, method, params):
        """编辑器代码分析：补全、跳转、找引用。"""
        return pyls.ask(alias, sid, method, params)

    def ssh_run_line(self, alias, path):
        """编辑器里点「运行」：用选中的环境跑这个 Python 脚本该敲的命令。只返回命令，由界面送进内置终端。"""
        return sshhosts.run_line(alias, path)

    def ssh_read_file(self, alias, path):
        """编辑器打开远程文本文件：返回 text / encoding（utf-8、utf-8-sig、gb18030…）。
        读的过程中推 ssh:readprogress {alias, path, got, total}，编辑器据此画进度条。"""
        return sshhosts.fs_read_text(
            alias, path,
            lambda got, total: self._emit("ssh:readprogress", {"alias": alias, "path": path, "got": got, "total": total}))

    def ssh_tail(self, alias, path, offset=None):
        """看训练日志：第一次读末尾一段，之后带上 offset 只取新增的。只读。"""
        return sshhosts.fs_tail(alias, path, offset)

    def ssh_write_file(self, alias, path, text, encoding="utf-8", base_rev=None):
        """编辑器保存。base_rev = 打开时的版本号（对不上返回 conflict）；"new" = 新建，已有同名文件就拒绝；不给 = 直接覆盖。"""
        return sshhosts.fs_write_text(alias, path, text, encoding, base_rev)

    # --- VS Code 工作台的文件系统（ide\workbench.ts 里的 ssh:// 提供者）

    def ssh_read_bytes(self, alias, path, limit=None):
        return sshhosts.fs_read_bytes(alias, path, limit)

    def ssh_read_image(self, alias, path, limit=None):
        """浏览器不认的图片（tif、tga、ppm…）：读回来转成 PNG 再给界面。"""
        return sshhosts.fs_read_image(alias, path, limit)

    def ssh_arc_list(self, alias, path):
        """压缩包里有哪些文件：items 每项是 [名字, 大小, 是不是文件夹]。"""
        return sshhosts.fs_arc_list(alias, path)

    def ssh_search_files(self, alias, root):
        return sshhosts.fs_search_files(alias, root)

    def ssh_search_text(self, alias, root, pattern, regex=False, case=False, word=False, includes=None, excludes=None):
        return sshhosts.fs_search_text(alias, root, pattern, bool(regex), bool(case), bool(word), includes or [], excludes or [])

    def ssh_extract(self, alias, parent, names, here=False):
        """右键“解压”：在服务器上解 zip/tar/7z/rar 等（默认解到同名新文件夹，不覆盖）。"""
        return sshhosts.fs_extract(alias, parent, names, bool(here))

    def ssh_archive(self, alias, parent, names, kind="zip"):
        """右键“压缩”：在服务器上把所选压成 zip 或 tar.gz。"""
        return sshhosts.fs_archive(alias, parent, names, kind if kind in ("zip", "tgz") else "zip")

    def ssh_rmdir(self, alias, path):
        return sshhosts.fs_rmdir(alias, path)

    def ssh_upload(self, alias, paths, remote_dir):
        return self._ssh_transfer("up", alias, lambda emit, cancelled: sshhosts.upload(alias, paths, remote_dir, emit, cancelled))

    def ssh_download(self, alias, items):
        dest = self.download_dir()
        return self._ssh_transfer("down", alias, lambda emit, cancelled: {**sshhosts.download(alias, items, dest, emit, cancelled), "dest": dest})

    def _mac_drag(self, **kwargs):
        from majing.core import macfiles

        def done():
            self._drag_end = time.time()
            self._dragging = False

        self._dragging = True
        started = False
        try:
            started = macfiles.start_drag(self._window, done, **kwargs)
            if started:
                return {"ok": True}
            return {"ok": False, "error": "请按住鼠标左键拖出文件。"}
        except Exception as e:
            return {"ok": False, "error": "拖放失败：%s" % e}
        finally:
            if not started:
                self._dragging = False

    def ssh_clip_copy(self, alias, items):
        """“复制”服务器上的文件到 Windows 剪贴板：只在剪贴板上放一份“虚拟文件”清单（vclip），本机什么都不下载；
        到资源管理器/桌面里 Ctrl+V 粘贴的那一刻，系统才来读文件内容，这时才从服务器读，资源管理器自己弹出复制进度框。items 同下载：[{path, name, dir}]。"""
        if not items:
            return {"ok": False, "error": "没有选中文件。"}
        if sys.platform == "darwin":
            from majing.core import macfiles
            try:
                def emit(kind, d):
                    if kind == "ssh:paste":
                        self._ssh_stop = False
                    self._emit(kind, d)
                macfiles.copy_remote(alias, items, emit, lambda: self._ssh_stop)
                return {"ok": True, "count": len(items)}
            except Exception as e:
                return {"ok": False, "error": "复制到访达失败：%s" % e}
        if sys.platform != "win32":                           # Linux 桌面没有“虚拟文件”剪贴板：只在工具箱里能粘贴
            return {"ok": True, "count": len(items)}
        from majing.core import vclip
        ok, err = vclip.offer(sshhosts.ClipSource(alias, items))
        return {"ok": True, "count": len(items)} if ok else {"ok": False, "error": err}

    def open_vscode(self, alias, path=""):
        """用本机的 VS Code（Remote-SSH 扩展）打开这台主机：`code --folder-uri vscode-remote://ssh-remote+别名/路径`。
        主机别名就是 ~/.ssh/config 里的 Host（工具箱的主机列表和它同步），所以连接方式、密钥都沿用。path 为空就打开主目录。
        **打开之前先修复环境**：确认这台主机上有本机 VS Code 对应版本的 VS Code Server、并且真的能跑起来（Windows 主机、连不上外网的服务器不然会卡在
        “下载 VS Code 服务器失败”）。准备工作放后台线程，进度走 vsc:progress，结束（成功启动 VS Code 或失败）走 vsc:open，立刻返回 {ok, pending}。"""
        import shutil
        alias = (alias or "").strip()
        if not alias:
            return {"ok": False, "error": "没有选中主机。"}
        code = shutil.which("code") or shutil.which("code.cmd")
        if not code and sys.platform == "darwin":
            for c in ("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
                      os.path.expanduser("~/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
                      "/usr/local/bin/code", "/opt/homebrew/bin/code"):
                if os.path.exists(c):
                    code = c
                    break
        if not code and sys.platform == "win32":
            for base in (os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
                for rel in (("Programs", "Microsoft VS Code", "bin", "code.cmd"), ("Microsoft VS Code", "bin", "code.cmd")):
                    c = os.path.join(base, *rel)
                    if base and os.path.exists(c):
                        code = c
                        break
                if code:
                    break
        if not code:
            return {"ok": False, "error": "没找到 VS Code。请先安装 VS Code（并装上 Remote - SSH 扩展），或把 code 命令加进 PATH。"}
        if alias in self._vsc_opening:
            return {"ok": True, "pending": True}
        self._vsc_opening.add(alias)
        self._thread(self._open_vscode_run, alias, (path or "").strip(), code)
        return {"ok": True, "pending": True}

    def _open_vscode_run(self, alias, path, code):
        import subprocess
        log = logging.getLogger("majing.vscode")
        last = [None, -1, 0.0]

        def prog(step, pct, msg):
            now = time.time()
            if (step, pct) != (last[0], last[1]) and (step != last[0] or now - last[2] >= 0.8 or pct in (0, 100)):
                last[0], last[1], last[2] = step, pct, now
                self._emit("vsc:progress", {"alias": alias, "step": step, "pct": pct, "text": msg})

        def finish(ok, err="", uri=""):
            self._vsc_opening.discard(alias)
            self._emit("vsc:open", {"alias": alias, "ok": ok, "error": err, "uri": uri})
        try:
            prog("check", 0, "正在检查 %s 的环境…" % alias)
            plat = "linux"
            # 告诉 Remote-SSH 这台主机是什么系统，省得它每次问“选择远程主机的系统”（写进 VS Code 用户设置 remote.SSH.remotePlatform）
            try:
                from majing.core import vscset
                uname = sshhosts.detect_os(sshhosts.exec_client(alias))
                plat = "windows" if uname == "Windows" else "macOS" if uname == "Darwin" else "linux"
                if not vscset.set_platform(alias, plat):
                    log.info("没改 VS Code 设置（settings.json 结构看不懂）")
            except Exception as e:                            # noqa: BLE001  探测/写设置失败不影响打开，最多它自己再问一次
                log.info("设置 remotePlatform 失败：%s", e)
            # 修复环境：装好并确认服务端能运行；失败就不打开 VS Code（它打开了也只会报“无法建立连接”），把原因告诉用户
            if plat in ("linux", "windows"):
                with self._vsc_lock:
                    try:
                        text = vscserver.install(alias, prog)
                        log.info("打开 VS Code 前准备 %s：%s", alias, text)
                    except Exception as e:                    # noqa: BLE001
                        log.warning("打开 VS Code 前准备 %s 失败：%s", alias, e)
                        finish(False, "没能准备好服务器环境：%s" % e)
                        return
            p = path
            if not p:
                r = sshhosts.fs_list(alias, "")
                p = r.get("path") if r.get("ok") else ""
            from urllib.parse import quote
            uri = "vscode-remote://ssh-remote+%s%s" % (alias, quote(p if p.startswith("/") else "/" + p if p else "", safe="/"))      # 路径里有中文/空格要转义
            args = ["--folder-uri", uri] if p else ["--remote", "ssh-remote+" + alias]
            prog("launch", 100, "环境没问题，正在打开 VS Code…")
            try:
                from majing.core import winopen
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
                before = winopen.vscode_windows() if sys.platform == "win32" else {}
                # 用干净的环境启动：工具箱进程的 TEMP 有时是 C:\Windows\TEMP（普通用户读不了，Remote-SSH 的连接脚本就报“拒绝访问”），PATH 里还有 PyInstaller 的 _MEI 目录
                subprocess.Popen(["cmd", "/c", code, *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, env=winopen.clean_env())
                if sys.platform == "win32":
                    self._thread(winopen.focus_vscode, alias, before)       # 打开后自动把 VS Code 窗口切到前台
            except OSError as e:
                finish(False, "启动 VS Code 失败：%s" % e)
                return
            finish(True, uri=uri)
        except Exception as e:                                # noqa: BLE001
            log.exception("打开 VS Code 出错")
            finish(False, str(e))

    def ssh_drag(self, alias, items):
        """把服务器上选中的文件从窗口里拖出去（拖到资源管理器/桌面）：虚拟文件，拖的时候不下载，放下的那一刻系统才来读，资源管理器自己出进度框。
        前端在文件树里按下并移动后调用（此时左键还按着）。"""
        if not items or self._dragging:
            return {"ok": False, "error": "没有选中文件。" if not items else "正在拖放。"}
        if sys.platform == "darwin":
            return self._mac_drag(alias=alias, items=items)
        if sys.platform != "win32":
            return {"ok": False, "error": "Linux 上不能直接拖出去，请用右键里的「下载」。"}
        from majing.core import vclip
        self._dragging = True

        def done(hr, eff):
            self._drag_end = time.time()
            self._dragging = False
            import logging
            logging.getLogger("majing.drag").info("拖出服务器文件 %d 项：hr=%s effect=%s", len(items), hr, eff)
        try:
            from System import Action
            form = self._window.native

            def ui_invoke(fn):
                form.BeginInvoke(Action(fn))
        except Exception as e:                                # noqa: BLE001
            self._dragging = False
            return {"ok": False, "error": "没法发起拖放：%s" % e}
        ok, err = vclip.drag(sshhosts.ClipSource(alias, items), ui_invoke, done)
        if not ok:
            self._dragging = False
            return {"ok": False, "error": err}
        return {"ok": True}

    def _ssh_transfer(self, kind, alias, fn):
        if "ssh" in self._busy:
            return {"ok": False, "error": "已有文件在传输，请等它结束。"}
        self._busy["ssh"] = "文件还在传"
        self._ssh_stop = False
        t0 = time.time()

        def run():
            try:
                r = fn(lambda d: self._emit("ssh:progress", {**d, "kind": kind}), lambda: self._ssh_stop)
            except Exception as e:
                r = {"ok": False, "error": "传输失败：%s" % e}
            finally:
                self._busy.pop("ssh", None)
            self._emit("ssh:done", {**r, "kind": kind, "alias": alias, "secs": time.time() - t0})
        self._thread(run)
        return {"ok": True}

    # --- 共享本机 SSH（别人连这台电脑）
    def _wake_window(self):
        """有连接授权请求时把窗口唤起（从托盘显示/最小化还原/置顶），避免用户错过授权弹窗。"""
        w = self._window
        if w is None:
            return
        cb = getattr(self, "_reveal_cb", None)
        if cb:
            try:
                cb()
            except Exception:                                # noqa: BLE001
                pass
        try:
            w.show()
        except Exception:                                    # noqa: BLE001
            pass
        try:
            self.win_front()
        except Exception:                                    # noqa: BLE001
            pass

    def _on_share_ask(self, req):
        self._emit("share:ask", req)
        self._thread(self._wake_window)

    def share_device_id(self):
        return {"ok": True, "id": self._share.device_id()}

    def share_info(self):
        return self._share.info()

    def share_open(self):
        """「开始共享」：别人可以连进来，直到点「结束共享」；每个人连上后各用一小时，密码用掉一次就换。"""
        return self._share.open_share()

    def share_close(self):
        return self._share.close_share()

    def share_respond(self, req_id, allow):
        return self._share.respond(req_id, bool(allow))

    def share_revoke(self, uid):
        """断开某个用户的全部连接并取消授权（成员也从名单里去掉），下次他再连要重新点允许。"""
        return self._share.revoke(uid) if str(uid or "").strip() else {"ok": False, "error": "没有指定用户。"}

    def share_member_add(self, uid):
        """把已经连上的人留成长期成员：随时能连，直到被移除。"""
        return self._share.add_member(uid)

    def share_member_risk(self):
        """加成员前要让用户知道的：这台电脑登没登录账号、存着几台主机的密码（成员能开终端，都看得到）。"""
        return {"logged_in": bool(account.token()), "passwords": sum(1 for h in sshhosts.list_hosts() if h.get("has_password"))}

    def rdesk_mac_perms(self):
        return rdesk.mac_permissions()

    def rdesk_open_mac_privacy(self, kind="screen"):
        return rdesk.open_mac_privacy(str(kind or "screen"))

    def rdesk_open(self, alias, force_relay=False, reconnect=False):
        """对主机列表里任意一台带有图形桌面环境的已授权主机一键打开内置远程桌面。"""
        quiet = bool(reconnect)
        try:
            return self._follow_viewer(alias, sshhosts.open_remote_desktop(
                alias,
                bool(force_relay),
                on_progress=None if quiet else (lambda pct, text: self._emit("rdesk:progress", {"alias": alias, "pct": pct, "text": text, "done": False})),
                reconnect=quiet,
            ))
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "打开远程桌面失败：%s" % e}
        finally:
            if not quiet:
                self._emit("rdesk:progress", {"alias": alias, "pct": 100, "text": "", "done": True})

    def _follow_viewer(self, alias, r):
        """画面开在原版窗口里时，窗口一关就告诉界面。"""
        s = rdesk.viewer_session(alias) if r and r.get("native") else None
        if s is not None:
            def run():
                code = s.wait()
                if alias in self._desk_swap:                 # 对方在换密码，马上会自己重新打开
                    return
                if rdesk.viewer_session(alias) is None:      # 关了又马上重开的，别把新的标成断开
                    rdesk.close_embedded_client(alias)
                    self._thread(sshhosts.desk_bye, alias)
                    self._emit("rdesk:win-closed", {"alias": alias, "failed": bool(code), "by_peer": s.by_peer})
            threading.Thread(target=run, daemon=True).start()
            if r.get("desk_swap"):
                self._thread(sshhosts.desk_watch, alias, r["desk_swap"], lambda: s.poll() is None,
                             lambda: self._desk_leave(alias, s), lambda: self._desk_back(alias, s, r.get("mode") == "relay"))
        return r

    def _desk_leave(self, alias, s):
        """别人用完了，对方要换桌面密码：旧窗口先收掉，不然它会拿旧密码一直重连。"""
        if s.poll() is not None:
            return False
        if s.others() and not s.on_kick:                     # 和别的主机合在一个窗口、又不走桥：没法只关这一个标签
            self._emit("rdesk:swap", {"alias": alias, "stuck": True})
            return False
        self._desk_swap.add(alias)
        self._emit("rdesk:swap", {"alias": alias})
        s.terminate()
        return True

    def _desk_back(self, alias, s, relay):
        """对方换好了：凭自己的授权拿新密码重新打开。到点的那个人没有授权，走到这里也打不开。"""
        r = {}
        try:
            s.wait(3)
        except subprocess.TimeoutExpired:
            s.code = 0                                       # 窗口还没出来就要收：当它关了，别让它回头把新窗口关掉
        for i in range(3):
            if alias not in self._desk_swap:                 # 等的时候用户关掉了
                break
            r = self.rdesk_open(alias, relay, True)
            if r.get("ok"):
                break
            logging.getLogger("majing.rdesk").info("换密码后重新打开 %s 的桌面，第 %d 次没成：%s", alias, i + 1, r.get("error"))
            time.sleep(1.5)
        kept = alias in self._desk_swap
        self._desk_swap.discard(alias)
        if r.get("ok") and kept:
            return
        rdesk.close_embedded_client(alias)
        self._thread(sshhosts.desk_bye, alias)
        self._emit("rdesk:win-closed", {"alias": alias, "error": (r.get("error") or "没能重新打开远程桌面") if kept else ""})

    def rdesk_show(self, alias):
        """把这台主机的原版远控窗口拿到最前面。"""
        if alias in self._desk_swap:
            return {"ok": True}
        s = rdesk.viewer_session(alias)
        return {"ok": bool(s and s.show())}

    def _rdesk_win_hwnds(self):
        with self._rdesk_win_lock:
            return {int(r.get("hwnd") or 0) for r in self._rdesk_wins.values() if r.get("hwnd")}

    def _find_rdesk_win_by_hwnd(self, hwnd):
        if not hwnd:
            return None
        with self._rdesk_win_lock:
            for r in self._rdesk_wins.values():
                if int(r.get("hwnd") or 0) == int(hwnd):
                    return r.get("win")
        return None

    def _rdesk_app_icon_path(self):
        here = os.path.dirname(os.path.abspath(__file__))
        base = getattr(sys, "_MEIPASS", here)
        for p in (os.path.join(here, "res", "app.ico"), os.path.join(base, "res", "app.ico")):
            if os.path.isfile(p):
                return os.path.abspath(p)
        return ""

    def _apply_rdesk_win_chrome(self, w, dark):
        """给独立远控窗口设置码境图标（标题栏 + 任务栏）、深浅色标题栏与 WebView2 剪贴板权限。"""
        hwnd = 0
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                from System import Action
                from System.Drawing import Color
                Icon = getattr(__import__("System.Drawing", fromlist=["Icon"]), "Icon", None)
                form = getattr(w, "native", None)
                if form is None:
                    return 0
                hwnd = int(form.Handle.ToInt64())
                ico_path = self._rdesk_app_icon_path()
                bg_col = Color.FromArgb(0x28, 0x2A, 0x36) if dark else Color.FromArgb(0xF5, 0xF5, 0xF5)

                def _ui():
                    try:
                        if ico_path and Icon is not None:
                            form.Icon = Icon(ico_path)
                    except Exception:                        # noqa: BLE001
                        pass
                    try:
                        if getattr(form, "webview", None) is not None:
                            form.webview.DefaultBackgroundColor = bg_col
                    except Exception:                        # noqa: BLE001
                        pass
                    try:
                        wv = getattr(form, "webview", None)
                        core = getattr(wv, "CoreWebView2", None) if wv is not None else None
                        if core is not None and not getattr(form, "_mj_perm_hooked", False):
                            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState
                            core.PermissionRequested += lambda _s, args: setattr(args, "State", CoreWebView2PermissionState.Allow)
                            form._mj_perm_hooked = True
                    except Exception:                        # noqa: BLE001
                        pass

                form.Invoke(Action(_ui))
                if ico_path and hwnd:
                    u = ctypes.windll.user32
                    u.LoadImageW.restype = wintypes.HANDLE
                    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                    h_big = u.LoadImageW(None, ico_path, 1, 32, 32, 0x0010)    # IMAGE_ICON | LR_LOADFROMFILE
                    h_sm = u.LoadImageW(None, ico_path, 1, 16, 16, 0x0010)
                    if h_big:
                        u.SendMessageW(hwnd, 0x0080, 1, h_big)                 # WM_SETICON ICON_BIG
                    if h_sm:
                        u.SendMessageW(hwnd, 0x0080, 0, h_sm)                  # WM_SETICON ICON_SMALL
                if hwnd:
                    dwm = ctypes.windll.dwmapi
                    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1 if dark else 0)), 4)
                    bg_rgb = (0x28 | (0x2A << 8) | (0x36 << 16)) if dark else (0xF5 | (0xF5 << 8) | (0xF5 << 16))
                    dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(bg_rgb)), 4)
                    fg_rgb = (255 | (255 << 8) | (255 << 16)) if dark else 0
                    dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(ctypes.c_int(fg_rgb)), 4)
            except Exception:                                # noqa: BLE001
                pass
        elif sys.platform == "darwin":
            try:
                appkit = __import__("AppKit")
                n = getattr(w, "native", None)
                if n is not None:
                    name = appkit.NSAppearanceNameDarkAqua if dark else appkit.NSAppearanceNameAqua
                    n.setAppearance_(appkit.NSAppearance.appearanceNamed_(name))
            except Exception:                                # noqa: BLE001
                pass
        return hwnd

    def _focus_rdesk_win(self, rec):
        w = rec.get("win")
        hwnd = int(rec.get("hwnd") or 0)
        if sys.platform == "win32":
            try:
                from System import Action
                form = getattr(w, "native", None) if w is not None else None
                if form is not None and form.IsHandleCreated:
                    if not hwnd:
                        hwnd = int(form.Handle.ToInt64())
                        rec["hwnd"] = hwnd

                    def _bring():
                        try:
                            form.Show()
                            form.BringToFront()
                            form.Activate()
                        except Exception:                    # noqa: BLE001
                            pass
                    form.Invoke(Action(_bring))
            except Exception:                                # noqa: BLE001
                pass
            if hwnd:
                try:
                    import ctypes
                    u = ctypes.windll.user32
                    if u.IsIconic(hwnd):
                        u.ShowWindow(hwnd, 9)                # SW_RESTORE
                    else:
                        u.ShowWindow(hwnd, 5)                # SW_SHOW
                    # 临时置顶再取消置顶，可靠穿透最大化主窗口与关闭弹窗后的焦点回抢
                    SWP = 0x0001 | 0x0002 | 0x0040           # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
                    u.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, SWP)
                    u.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, SWP)
                    u.SetForegroundWindow(hwnd)
                    return
                except Exception:                            # noqa: BLE001
                    pass
        try:
            if w is not None:
                w.restore()
        except Exception:                                    # noqa: BLE001
            pass

    def _rdesk_base_url(self):
        # 优先读 pywebview 主窗口已启动的内置 HTTP 地址（零跨线程开销，且绝不把 ?query 拼到 file:// 本地路径上）
        for cand in (
            getattr(self._window, "real_url", None) if self._window is not None else None,
            getattr(getattr(self._window, "_server", None), "address", None) if self._window is not None else None,
        ):
            s = str(cand or "").strip()
            if s.startswith("http://") or s.startswith("https://"):
                if s.endswith("/"):
                    return s + "index.html"
                return s.split("#", 1)[0].split("?", 1)[0]
        try:
            if self._window is not None:
                cur = str(self._window.get_current_url() or "").strip()
                if cur.startswith("http://") or cur.startswith("https://"):
                    return cur.split("#", 1)[0].split("?", 1)[0]
        except Exception:                                    # noqa: BLE001
            pass
        return ""

    def rdesk_open_window(self, alias, session_info=None):
        """在独立原生窗口中弹出远程桌面（带码境图标），若已存在则聚焦并刷新会话。"""
        import webview
        alias = str(alias or "").strip()
        if not alias:
            return {"ok": False, "error": "缺少主机名"}
        info = dict(session_info or {})
        info["alias"] = alias
        display_name = str(info.get("display_name") or alias).strip() or alias
        info["display_name"] = display_name
        dark = bool(getattr(self, "_cap_dark", False))
        if not dark:
            t_pref = str(settings.get("theme", "light") or "light")
            dark = (t_pref == "dark")

        with self._rdesk_win_lock:
            existing = self._rdesk_wins.get(alias)
        if existing is not None and existing.get("win") is not None:
            existing["session"].update(info)
            try:
                existing["win"].evaluate_js(
                    "window.__emit && window.__emit(%s, %s)" % (json.dumps("rdesk:win-update"), json.dumps(existing["session"]))
                )
            except Exception:                                # noqa: BLE001
                pass
            self._focus_rdesk_win(existing)
            return {"ok": True, "reused": True}

        base_url = self._rdesk_base_url()
        enc_alias = "".join(
            ch if (ch.isascii() and (ch.isalnum() or ch in "-_.~")) else "".join("%%%02X" % b for b in ch.encode("utf-8"))
            for ch in alias
        )
        qs = "rdesk_win=1&alias=%s&t=%s&nosplash=1" % (enc_alias, "dark" if dark else "light")
        if base_url:
            sep = "&" if "?" in base_url else "?"
            url = "%s%s%s" % (base_url, sep, qs)
        elif callable(self._web_index):
            # 兜底：若主窗口还没拿到 http 地址，走本地入口并用 hash/resolve 避免 file:// 把 ? 转义成 %3F
            url = self._web_index()
        else:
            return {"ok": False, "error": "无法定位界面入口"}
        win_w, win_h = 1280, 800
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                wr = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wr), 0):  # SPI_GETWORKAREA
                    work_w = max(800, wr.right - wr.left)
                    work_h = max(600, wr.bottom - wr.top)
                    win_w = min(1360, max(900, work_w - 80))
                    win_h = min(860, max(600, work_h - 80))
            except Exception:                                # noqa: BLE001
                pass

        title = "%s · 码境远程桌面" % display_name
        bg_hex = "#1E2028" if dark else "#F5F5F5"
        rec = {"win": None, "session": info, "hwnd": 0, "fs": False, "fs_saved": None}
        with self._rdesk_win_lock:
            self._rdesk_wins[alias] = rec
        try:
            # 预先写入码境图标到 pywebview 全局状态：不仅创建瞬间即带码境图标，还能绕过 pywebview
            # 在 64 位 Windows 上对 ExtractIconW 返回句柄做 Int32(...) 强转可能抛 OverflowError 的坑
            ico_path = self._rdesk_app_icon_path()
            if ico_path and isinstance(getattr(webview, "_state", None), dict):
                webview._state["icon"] = ico_path
            w = webview.create_window(
                title, url, js_api=self, width=int(win_w), height=int(win_h),
                min_size=(680, 440), resizable=True, background_color=bg_hex, text_select=True,
                focus=True,
            )
        except Exception as e:                               # noqa: BLE001
            logging.getLogger("majing.rdesk").exception("rdesk_open_window 创建窗口异常: alias=%s url=%s", alias, url)
            with self._rdesk_win_lock:
                if self._rdesk_wins.get(alias) is rec:
                    self._rdesk_wins.pop(alias, None)
            return {"ok": False, "error": "创建远程桌面窗口失败：%s: %s" % (type(e).__name__, e)}
        if w is None:
            with self._rdesk_win_lock:
                if self._rdesk_wins.get(alias) is rec:
                    self._rdesk_wins.pop(alias, None)
            return {"ok": False, "error": "未能创建远程桌面窗口"}
        rec["win"] = w

        def _setup_chrome():
            t0 = time.time()
            while time.time() - t0 < 8.0:
                if sys.platform != "win32":
                    break
                try:
                    f = getattr(w, "native", None)
                    if f is not None and f.IsHandleCreated:
                        break
                except Exception:                            # noqa: BLE001
                    pass
                time.sleep(0.03)
            hwnd = self._apply_rdesk_win_chrome(w, dark)
            if hwnd:
                rec["hwnd"] = hwnd
            self._focus_rdesk_win(rec)
            # WebView2 CoreWebView2 异步初始化完成后补挂一次剪贴板权限放行并确保在主窗口最前
            time.sleep(0.5)
            hwnd2 = self._apply_rdesk_win_chrome(w, dark)
            if hwnd2:
                rec["hwnd"] = hwnd2
            self._focus_rdesk_win(rec)

        def _on_loaded():
            hwnd = self._apply_rdesk_win_chrome(w, dark)
            if hwnd:
                rec["hwnd"] = hwnd
            if not base_url:
                try:
                    w.evaluate_js("location.hash = %s" % json.dumps("#" + qs))
                except Exception:                            # noqa: BLE001
                    pass
            self._focus_rdesk_win(rec)

        def _on_closed():
            with self._rdesk_win_lock:
                cur = self._rdesk_wins.get(alias)
                if cur is rec:
                    self._rdesk_wins.pop(alias, None)
                remaining = len(self._rdesk_wins)
            try:
                rdesk.close_embedded_client(alias)
            except Exception:                                # noqa: BLE001
                pass
            if remaining == 0:
                try:
                    self.rdesk_kbd_grab(False)
                except Exception:                            # noqa: BLE001
                    pass
            self._emit("rdesk:win-closed", {"alias": alias})

        w.events.loaded += _on_loaded
        w.events.closed += _on_closed
        threading.Thread(target=_setup_chrome, daemon=True, name="rdesk-win-chrome").start()
        return {"ok": True}

    def rdesk_get_win_session(self, alias):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
            sess = dict(rec["session"]) if rec else None
        return {"ok": bool(sess), "session": sess}

    def rdesk_update_win_session(self, alias, patch=None):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
            if rec and isinstance(patch, dict):
                rec["session"].update(patch)
        return {"ok": True}

    def rdesk_close_window(self, alias):
        alias = str(alias or "").strip()
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
        if rec is not None:
            try:
                rec["win"].destroy()
            except Exception:                                # noqa: BLE001
                pass
        try:
            rdesk.close_embedded_client(alias)
        except Exception:                                    # noqa: BLE001
            pass
        return {"ok": True}

    def rdesk_win_fullscreen(self, alias, on):
        """切换独立远程桌面窗口的全屏状态。"""
        alias = str(alias or "").strip()
        want = bool(on)
        with self._rdesk_win_lock:
            rec = self._rdesk_wins.get(alias)
        if rec is None:
            return False
        w = rec["win"]
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            try:
                if want != bool(rec.get("fs")):
                    w.toggle_fullscreen()
                    rec["fs"] = want
                return bool(rec.get("fs"))
            except Exception:                                # noqa: BLE001
                return False
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            from System import Action
            form = getattr(w, "native", None)
            if form is None:
                return False
            box = {"res": bool(rec.get("fs"))}

            def _apply():
                u = ctypes.windll.user32
                hwnd = int(form.Handle.ToInt64())
                if not hwnd:
                    return
                cur = bool(rec.get("fs"))
                if want == cur:
                    box["res"] = cur
                    return
                GWL_STYLE = -16
                CHROME = 0x00CF0000
                u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
                u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
                u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                MONITORINFO = _monitorinfo_cls()
                u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                u.MonitorFromWindow.restype = wintypes.HANDLE
                u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
                u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
                if want:
                    was_zoomed = self._win_zoomed(hwnd)
                    cur_style = u.GetWindowLongPtrW(hwnd, GWL_STYLE)
                    wr = wintypes.RECT()
                    u.GetWindowRect(hwnd, ctypes.byref(wr))
                    rec["fs_saved"] = (was_zoomed, cur_style, (wr.left, wr.top, wr.right, wr.bottom))
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
                    rec["fs"] = True
                    if was_zoomed:
                        u.ShowWindow(hwnd, 9)
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, cur_style & ~CHROME)
                    m = mi.rcMonitor
                    u.SetWindowPos(hwnd, None, m.left, m.top, m.right - m.left, m.bottom - m.top, 0x0020 | 0x0040)
                    box["res"] = True
                    return
                saved = rec.get("fs_saved")
                rec["fs"] = False
                rec["fs_saved"] = None
                if saved:
                    was_zoomed, old_style, rect = saved
                    u.SetWindowLongPtrW(hwnd, GWL_STYLE, old_style)
                    if was_zoomed:
                        u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
                        u.ShowWindow(hwnd, 3)
                    else:
                        u.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1], 0x0004 | 0x0020)
                box["res"] = False

            form.Invoke(Action(_apply))
            return bool(box["res"])
        except Exception:                                    # noqa: BLE001
            rec["fs"] = False
            return False

    def rdesk_close(self, alias, stop_remote=False, disconnect_temp=False):
        """关闭指定主机的远程桌面通道与独立窗口（保留主机在主机列表，不删除配置与密钥）。"""
        try:
            self._desk_swap.discard(alias)
            self.rdesk_close_window(alias)
            return {"ok": True}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def rdesk_setup(self, alias):
        """给对方电脑一键装好（或更新、启动）码境工具箱，再打开远程桌面。"""
        try:
            return self._follow_viewer(alias, sshhosts.setup_remote_desktop(
                alias,
                on_progress=lambda pct, text: self._emit("rdesk:setup", {"alias": alias, "pct": pct, "text": text}),
            ))
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "安装失败：%s" % e}

    def share_connect_cancel(self, code=""):
        """取消正在等待对方授权的共享连接申请。"""
        return sshhosts.cancel_share_connect(code)

    def rdesk_connect_share(self, code, alias="", password="", force_relay=False):
        """共享设备主控页一键连接（同时启动 SSH 与内嵌远程桌面）。"""
        if rdesk.is_being_controlled():
            return {"ok": False, "loopback": True, "error": "本机当前正被远程桌面控制，暂不允许远控其他主机（SSH 仍可正常使用）"}
        r = self.ssh_connect_share(code, alias, password)
        if not r.get("ok"):
            return r
        self._emit("ssh:sharestep", {"step": "rdesk"})
        rd = self.rdesk_open(r["alias"], bool(force_relay))
        if isinstance(rd, dict):
            if "share_mode" not in rd and r.get("share_mode"):
                rd["share_mode"] = r["share_mode"]
            if "temp_share" not in rd:
                rd["temp_share"] = bool(r.get("temp_share"))
        return {**r, "rdesk": rd}

    def ssh_connect_share(self, code, alias="", password=""):
        """主控连接共享设备（coderland -ssh <ID或用户名>）：校验码境登录 → 请求对方点击允许（或并行密码直连）→ 保存备注 → 自动配置密钥。"""
        try:
            had = {h["alias"] for h in sshhosts.list_hosts()}
            r = sshhosts.connect_share(code, alias, password, on_step=lambda s: self._emit("ssh:sharestep", {"step": s}))
            if r and r.get("ok") and not r.get("temp_share"):
                try:
                    from majing.core import hostsync
                    if r.get("alias"):
                        hostsync.mark_host_updated(r["alias"], new=r["alias"] not in had)
                except Exception:                            # noqa: BLE001
                    pass
            return r
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "连接失败：%s" % e}

    def ssh_cancel(self):
        self._ssh_stop = True
        return True

    def term_open(self, alias, cols, rows):
        r = sshhosts.term_open(alias, cols, rows, lambda i, d: self._emit("term:data", {"id": i, "data": d}),
                               lambda i, why, exited=False: self._emit("term:close", {"id": i, "reason": why, "exited": exited}))
        if r and r.get("ok"):
            self._maybe_auto_key(alias, r.get("via"))
        return r

    def term_input(self, tid, data):
        return sshhosts.term_input(tid, data)

    def term_follow_env(self, alias, sure, ask):
        """换了环境，已经开着的终端也跟着换；只动停在提示符上的，返回换了哪些。"""
        return {"ok": True, "ids": sshhosts.term_follow_env(alias, sure or [], ask or [])}

    def term_resize(self, tid, cols, rows):
        return sshhosts.term_resize(tid, cols, rows)

    def term_close(self, tid):
        return sshhosts.term_close(tid)

    # ------------------------------------------------------------------ 远程连接

    def ssh_exe(self):
        if sys.platform != "win32":
            return "ssh"
        w = os.environ.get("WINDIR", "C:\\Windows")
        for p in (os.path.join(w, "System32", "OpenSSH", "ssh.exe"), os.path.join(w, "Sysnative", "OpenSSH", "ssh.exe")):
            if os.path.exists(p):
                return p
        return None

    # ------------------------------------------------------------------ 自动更新
    # ------------------------------------------------------------------ 设备安全（出口 IP / IP 质量 / DNS 泄露 / 可用性）
    def _dev(self, fn, *a):
        try:
            return {"ok": True, "data": fn(*a)}
        except Exception as e:                           # noqa: BLE001
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    def devsec_exit_ips(self):
        return self._dev(devsec.exit_ips)

    def devsec_geoip(self, ip):
        return self._dev(devsec.geoip, ip)

    def devsec_risk(self, ip):
        return self._dev(devsec.iprisk, ip)

    def devsec_dns(self):
        return self._dev(devsec.dns_leak)

    def host_sync_now(self):
        from majing.core import hostsync
        try:
            return hostsync.sync_now()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def devsec_fix(self, kind):
        """一键修复 DNS / WebRTC 泄露（改本机 Clash Verge 的配置，会先备份）。"""
        try:
            return {"ok": True, "data": clashfix.fix(kind)}
        except clashfix.ClashFixError as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:                           # noqa: BLE001
            logging.getLogger("majing.api").exception("一键修复失败")
            return {"ok": False, "error": "修复失败：%s" % e}

    def devsec_avail(self):
        return self._dev(devsec.avail)

    # ------------------------------------------------------------------ 工具箱账号
    def account_status(self):
        return account.status(APP_VERSION)

    def account_providers(self):
        """服务器现在开着哪些登录方式：{phone, email, coderland, github, google}。"""
        return account.providers(APP_VERSION)

    def _acct_tell(self, r, entered=False):
        """账号有变化：告诉界面各处；刚登录的话让同步、设备发现、中转马上用上新账号。"""
        if not r.get("ok"):
            return r
        st = r.get("status") or {k: r.get(k) for k in ("bound", "name", "username", "avatar")}
        self._emit("account:event", {"state": "ok", "status": st, "created": bool(r.get("created")), "skipped": r.get("skipped") or [], "entered": entered})
        if entered:
            self._thread(self._acct_entered)
        return r

    def _acct_entered(self):
        if self._share.on and not self._share.sessions:
            self._share.refresh_tunnel()
        try:
            from majing.core import hostsync, devdisco
            hostsync.monitor.trigger_now()
            devdisco.monitor.wake()
        except Exception:                                    # noqa: BLE001
            pass

    def account_register(self, username, password):
        return self._acct_tell(account.register(APP_VERSION, username, password), True)

    def account_signin(self, username, password):
        return self._acct_tell(account.login(APP_VERSION, username, password), True)

    def account_code_send(self, kind, target):
        """发验证码。kind 是 phone 或 email。"""
        return account.code_send(APP_VERSION, kind, target)

    def account_code_signin(self, kind, target, code):
        """验证码登录；没有账号就自动建一个。"""
        return self._acct_tell(account.code_login(APP_VERSION, kind, target, code), True)

    def account_web(self, provider, bind=False):
        """在浏览器里授权：provider 是 coderland / github / google，bind 表示绑到当前账号。结果通过 account:event 推给前端。"""
        cl = provider == "coderland"
        r = account.start(APP_VERSION) if cl else account.oauth_start(APP_VERSION, provider, bind)
        if not r.get("ok"):
            return r
        self._acct_job = job = object()
        self.open_url(r["url"])
        self._thread(self._account_wait, job, r, cl, bool(bind))
        return {"ok": True, "user_code": r.get("user_code", ""), "url": r["url"]}

    def account_cancel(self):
        self._acct_job = None
        return True

    def _account_wait(self, job, rec, cl, bind):
        def alive():
            return getattr(self, "_acct_job", None) is job
        if cl:
            end, r = time.time() + rec["expires_in"], {"state": "expired"}
            while alive() and time.time() < end:
                time.sleep(2)
                p = account.poll(rec["device_code"], APP_VERSION, bind) if alive() else {"state": "cancel"}
                if p["state"] != "pending":
                    r = p
                    break
        else:
            r = account.oauth_wait(rec, APP_VERSION, alive)
        if r["state"] == "ok":
            self._acct_tell(r, not bind)                     # 已经登录进去了，就算同时点了取消也要告诉界面
        elif alive():
            self._emit("account:event", r)
        if alive():
            self._acct_job = None

    def account_unbind(self, wipe=False):
        """退出登录。wipe：把账号里的主机从本机删掉（云端还在）。返回里 left / jumps 是没删的，keys 是免密登录没撤成的。"""
        from majing.core import signout
        with self._key_lock:                                 # 后台正给哪台配密钥就等它配完；排在后面的，等轮到时主机已经不在了
            r = signout.leave(APP_VERSION, bool(wipe))
        for a in r["gone"]:
            self._key_auto.pop(a, None)
        if self._share.on:
            self._share.refresh_tunnel()
        self._emit("hosts:synced", {"gone": r["gone"]})
        self._acct_tell(r)
        return r

    def account_leaving(self):
        """退出登录时可以从本机删掉的主机：[{alias, name}]。"""
        from majing.core import signout
        return signout.summary()

    def host_sync_pending(self):
        """本机有、账号里没有、还没问过用户的主机：[{alias, name}]。"""
        from majing.core import hostsync
        return [{"alias": h["alias"], "name": h.get("remark") or h["alias"]} for h in hostsync.pending()]

    def host_sync_choose(self, aliases, up):
        """用户答了这几台本机主机要不要同步到云端；选了只留在本机的以后不再问。"""
        from majing.core import hostsync
        done = hostsync.choose(aliases, bool(up))
        self._emit("hosts:synced", {})
        return {"ok": True, "aliases": done}

    def account_detail(self):
        return account.detail(APP_VERSION)

    def account_nickname(self, name=None):
        """没登录时的名字：给了 name 就改成它，没给就随机换一个。"""
        account.set_guest_name(name) if name is not None else account.roll_guest_name()
        return self._acct_tell({"ok": True, "status": account.status(APP_VERSION)})

    def account_set_username(self, name):
        r = self._acct_tell(account.set_username(APP_VERSION, name))
        if r.get("ok") and self._share.on and not self._share.sessions:
            self._share.refresh_tunnel()
        return r

    def account_set_bio(self, bio):
        return account.set_bio(APP_VERSION, bio)

    def account_set_password(self, old, new):
        return account.set_password(APP_VERSION, old, new)

    def account_link(self, kind, target, code):
        """把手机号或邮箱绑到当前账号（已有的会换掉）。"""
        return account.link(APP_VERSION, kind, target, code)

    def account_unlink(self, kind):
        return account.unlink(APP_VERSION, kind)

    def account_avatar_pick(self):
        """弹出选图片对话框，选好就上传当头像。"""
        import webview
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.OPEN if dlg else webview.OPEN_DIALOG
        r = self._window.create_file_dialog(mode, file_types=("图片 (*.png;*.jpg;*.jpeg;*.webp;*.bmp)",))
        if not r:
            return {"ok": False, "code": "cancel", "error": ""}
        return self._acct_tell(account.set_avatar(APP_VERSION, r if isinstance(r, str) else r[0]))

    def update_check(self):
        self._thread(self._update_check_once, True)
        return True

    def update_install(self):
        """用户点击更新弹窗中的「立即更新」后开始下载并重启应用。"""
        self._thread(self._update_install_once)
        return True

    UPD_POLL = 120             # 隔多久问一次线上有没有新版（秒）
    UPD_FULL = 1800            # macOS / Linux 的整包单独发布，version.json 不会变，隔这么久完整查一次

    def _update_loop(self):
        """启动时查一次，之后一直盯着：发了新版，开着的工具箱两分钟左右就知道。只在顶栏版本号处提示，不弹窗、不自动下载。"""
        time.sleep(2.5)
        while not self._update_pending:
            try:
                self._update_watch()
            except Exception:                                # noqa: BLE001
                ulog.exception("自动检查更新出错")
            time.sleep(self.UPD_POLL * random.uniform(0.85, 1.15))      # 错开，别让所有人同一秒来问

    def _update_watch(self):
        """线上的版本文件变了才真正检查。没查成（断网、正好在装更新）就不记下标记，下一轮再来。"""
        try:
            tag = updater.feed_tag(self._upd_tag)
        except Exception as e:                               # noqa: BLE001
            ulog.debug("没连上更新服务器：%s", e)
            return
        now = time.monotonic()
        if tag == self._upd_tag and (sys.platform == "win32" or now - self._upd_full_t < self.UPD_FULL):
            return
        if self._update_check_once(False):
            self._upd_tag, self._upd_full_t = tag, now

    def _update_check_once(self, manual=False):
        """检查有没有新版本，不自动下载；查成了返回 True。用户点的检查要等到结果，不能因为后台正好也在查就没下文。"""
        if self._inst_lock.locked():                         # 正在装：把进度再报一次就行
            self._emit("update:state", self._inst_state)
            return False
        if not self._upd_lock.acquire(timeout=25 if manual else 0):
            ulog.info("已经有一轮检查在进行，这次忽略")
            if manual:
                self._emit("update:state", {"state": "err", "text": "检查更新失败"})
            return False
        try:
            return self._update_check_run(manual=manual) is not False
        finally:
            self._upd_lock.release()

    def _update_check_run(self, manual=False):
        """没查成返回 False。"""
        cur = os.environ.get("MAJING_FAKE_VERSION") or APP_VERSION
        try:
            info = updater.check(cur)
            feed_error = False
        except Exception:
            info = None
            feed_error = True
        mode = updater.plan(info, cur) if info else None
        if sys.platform == "darwin" and mode != "payload":
            try:
                release = updater.mac_release(cur)
            except Exception:
                ulog.exception("获取 macOS 整包版本失败")
                if manual:
                    self._emit("update:state", {"state": "err", "text": "检查 macOS 整包更新失败"})
                return False
            if release:
                text = "macOS 新版 v%s 可下载" % release["version"]
                self._emit("update:state", {"state": "download", "text": text, "url": release["release_url"], "version": release["version"]})
                self._mac_update_notified = release["version"]
                if manual:                               # 启动时自动检查只在顶栏版本号处提示；用户点“检查更新”才弹
                    self._emit("update:mac-release", {"text": text, "url": release["release_url"]})
                return
            if info or feed_error:
                if manual:
                    self._emit("update:state", {"state": "ok", "text": "暂无可下载的 macOS 新版"})
                return not feed_error
        if sys.platform.startswith("linux") and mode != "payload":
            try:
                release = updater.linux_release(cur)
            except Exception:
                ulog.exception("获取 Linux 整包版本失败")
                if manual:
                    self._emit("update:state", {"state": "err", "text": "检查 Linux 整包更新失败"})
                return False
            if release:
                text = "Linux 新版 v%s 可下载" % release["version"]
                self._emit("update:state", {"state": "download", "text": text, "url": release["release_url"], "version": release["version"]})
                self._mac_update_notified = release["version"]
                if manual:                               # 启动时自动检查只在顶栏版本号处提示；用户点“检查更新”才弹
                    self._emit("update:mac-release", {"text": text, "url": release["release_url"]})
                return
            if info or feed_error:
                if manual:
                    self._emit("update:state", {"state": "ok", "text": "暂无可下载的 Linux 新版"})
                return not feed_error
        if feed_error:
            if manual:
                self._emit("update:state", {"state": "err", "text": "检查更新失败"})
            return False
        if not info:
            self._update_available = None
            self._emit("update:state", {"state": "ok", "text": "最新"})
            return
        can_install = bool(updater.exe_path())
        if can_install and mode is None:
            self._update_available = None
            self._emit("update:state", {"state": "ok", "text": "最新"})
            return
        ulog.info("发现新版本 %s（当前 %s），更新方式：%s，等待用户确认", info.version, cur, mode)
        self._update_available = (info, mode)
        if self._inst_lock.locked():                         # 查的时候用户已经点了更新：别用“有新版”盖掉下载进度
            return
        size = int(info.payload["size"]) if (mode == "payload" and info.payload) else int(info.size or 0)
        payload = {
            "state": "available",
            "version": info.version,
            "current": cur,
            "notes": info.notes or "",
            "mode": mode or "payload",
            "size": size,
            "can_install": can_install,
            "text": "有新版 v%s" % info.version,
        }
        self._emit("update:state", payload)
        if manual:
            self._emit("update:prompt", payload)         # 启动时自动检查只在版本号那里提示，不弹窗；用户自己点“检查更新”才弹

    def _inst(self, state, text, pct=None):
        """报告安装进度，并记住最后一次：界面重复点了或重新打开弹窗时再报一遍。"""
        self._inst_state = {"state": state, "text": text, **({} if pct is None else {"pct": pct})}
        self._emit("update:state", self._inst_state)

    def _update_install_once(self):
        """装更新。只和“另一次安装”互斥，不受后台检查影响（原来共用一把锁：启动时的自动检查没收尾，点更新会被悄悄丢掉，界面一直停在“更新中”）。
        不管走到哪一步，最后都要给界面一个结果。"""
        if not self._inst_lock.acquire(blocking=False):
            ulog.info("已经在更新，忽略重复的安装请求")
            self._emit("update:state", self._inst_state)
            return
        try:
            self._inst("busy", "正在准备更新…")
            if self._update_pending or self._update_install_run():
                self._update_restart()
        except Exception as e:                               # noqa: BLE001
            ulog.exception("更新失败")
            self._inst("err", updater.why(e))
        finally:
            self._inst_lock.release()

    def _update_install_run(self):
        """下载并放好新版。成功返回 True；没成功的原因已经报给界面。"""
        cur = os.environ.get("MAJING_FAKE_VERSION") or APP_VERSION
        if not updater.exe_path():
            self._inst("err", "源码开发模式不支持自动安装")
            return False
        # 每次都重新问最新版：提示可能是很久以前查到的，那个版本的更新包也许已经从服务器上清掉了
        info = updater.retry(lambda: updater.check(cur))
        mode = updater.plan(info, cur) if info else None
        self._update_available = (info, mode) if mode else None
        if not info or mode is None:
            self._inst("ok", "最新")
            return False
        ulog.info("用户确认更新至 %s（当前 %s），方式：%s", info.version, cur, mode)
        self._inst("busy", "正在下载更新 0%", 0)
        last = [-1]

        def prog(g, t):
            pct = g * 100 // max(1, t)
            if pct != last[0]:
                last[0] = pct
                self._inst("busy", "更新中 %d%%" % pct, pct)
        if mode == "payload":
            updater.download_payload(info, prog)
        else:
            f = updater.download(info, prog)
            updater.replace(f, updater.exe_path())
        self._update_pending = info
        return True

    QUIT_WAIT = 12

    def _update_restart(self):
        while True:                                   # 本机有任务在跑就等做完；别人连着（被控）不等，重启后对方会自动重连
            busy = self.busy_text(share=False)
            if not busy:
                break
            self._inst("busy", "已更新，任务结束后重启", 100)
            time.sleep(2)
        self._inst("busy", "已更新，正在重启", 100)
        try:
            updater.relaunch(sys.argv[1:])
        except Exception:
            ulog.exception("更新后重启失败")
            self._inst("err", "新版已就位，下次启动生效")
            return
        t = threading.Thread(target=self._shutdown, daemon=True)
        t.start()
        t.join(self.QUIT_WAIT)                        # 收尾有一步卡住也要退：新程序最多等旧的 20 秒，两个一起开着会互相抢共享和远控
        if t.is_alive():
            ulog.warning("更新后重启：收尾超过 %d 秒，直接退出", self.QUIT_WAIT)
        from majing import tray
        tray.remove()                                 # os._exit 不走清理，托盘图标要先摘掉，不然会残留到鼠标扫过
        os._exit(0)
