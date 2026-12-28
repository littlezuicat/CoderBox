# -*- coding: utf-8 -*-
"""安装卸载、下载位置、设置、日志、选文件、打开文件、这台电脑的名字。"""
import logging
import os
import sys

from majing import APP_VERSION, installer
from majing.apis.common import _reveal, _system_downloads
from majing.core import media, myname, noaccount, ppt_engine, sshhosts
from majing.settings import settings


class SystemApi:
    def autostart_get(self):
        return installer.autostart_get()

    def autostart_set(self, enable):
        return installer.autostart_set(bool(enable))

    def app_info(self):
        info = {"version": APP_VERSION, "platform": sys.platform, "settings": {k: v for k, v in settings.data.items() if k != "lit_key"}, "mode": self.mode,
                "installed": installer.is_installed_run(), "remote": {}}
        if self._linux_frame is not None:
            info["linux_frame"] = self._linux_frame.ready
        if sys.platform == "darwin":
            info["system_dark"] = self._mac_system_dark()
        return info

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

    def log_info(self):
        from majing import log as mlog
        from majing.core import logsave
        try:
            n = logsave.size()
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

    def log_save(self):
        """把最近的日志（已打码）存到下载位置，并在文件夹里选中它。"""
        from majing.core import logsave
        r = logsave.save(APP_VERSION, self.download_dir())
        if r.get("ok"):
            self.reveal(r["path"])
        return r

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

    def pick_ssh_file(self, kind="key", current=""):
        """选择 SSH 私钥或公钥/证书文件，默认打开 ~/.ssh 目录。"""
        import webview
        types = (("公钥 / 证书 (*.pub;*.crt;*.cer;*.pem)", "所有文件 (*.*)")
                 if kind == "pub"
                 else ("所有文件 (*.*)", "私钥文件 (*.pem;*.key;*.ppk)"))
        start = ""
        cur = os.path.expanduser(str(current or "").strip())
        if cur:
            d = cur if os.path.isdir(cur) else os.path.dirname(cur)
            if d and os.path.isdir(d):
                start = d
        if not start:
            start = sshhosts.ssh_dir()
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.OPEN if dlg else webview.OPEN_DIALOG
        r = self._window.create_file_dialog(mode, directory=start, allow_multiple=False, file_types=types)
        return (list(r or []) or [""])[0]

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
        n = len(self._share.sessions)
        if n:
            t.append("有 %d 个人正通过 SSH 连着这台电脑" % n)
        return t

    def my_name(self):
        """连别人、别人连过来时显示的名字。"""
        return myname.get()

    def my_name_set(self, name=""):
        """改名字；空的就随机换一个。返回现在的名字。"""
        return myname.put(name)

    def _drop_account(self):
        if noaccount.run():
            self._emit("hosts:synced", {})
