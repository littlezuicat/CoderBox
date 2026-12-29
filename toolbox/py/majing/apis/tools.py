# -*- coding: utf-8 -*-
"""小工具：PPT 定图、格式转换、PDF 划词修复（含后台自动修复），把输出文件拖出窗口。"""
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from majing.apis.common import _unique_out
from majing.core import ffsetup, media, ppt_engine
from majing.settings import _path as _settings_path, settings


class ToolsApi:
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
                except ppt_engine.Cancelled:
                    self._emit("ppt:file", {"idx": idx, "state": "cancel"})
                except Exception as e:
                    self._emit("ppt:file", {"idx": idx, "state": "err", "error": str(e)})
        finally:
            eng.close()
            if pythoncom:
                pythoncom.CoUninitialize()
            self._busy.pop("ppt", None)
            self._emit("ppt:done", None)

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
                return
            self._made.add(out)
            self._emit("cv:file", {"idx": idx, "state": "done", "output": out, "size": os.path.getsize(out)})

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

    # ---- 新 PDF 自动修复 ----
    def _pdf_backup_dir(self):
        from majing.core import pdfwatch
        return os.path.join(self.download_dir(), pdfwatch.BACKUP_NAME)

    def _pdf_watch_dirs(self):
        return list(settings.get("pdf_watch_dirs") or []) or [self.download_dir()]

    def _pdf_watch_apply(self):
        """按设置开或停后台盯文件夹。"""
        from majing.core import pdfwatch
        if self._pdf_watcher is None:
            state = os.path.join(os.path.dirname(_settings_path()), "pdfwatch.json")
            self._pdf_watcher = pdfwatch.Watcher(self._pdf_backup_dir, state, lambda: self._emit("pdf:watch", self.pdf_watch_info()))
        if settings.get("pdf_watch", False):
            self._pdf_watcher.set_dirs(self._pdf_watch_dirs())
            self._pdf_watcher.start()
        else:
            self._pdf_watcher.stop(forget=True)

    def pdf_watch_info(self):
        w = self._pdf_watcher
        return {"on": bool(settings.get("pdf_watch", False)), "dirs": self._pdf_watch_dirs(), "backup": self._pdf_backup_dir(), "has_backup": os.path.isdir(self._pdf_backup_dir()),
                "fixed": w.fixed if w else 0, "last": w.last if w else "", "problem": w.problem if w else ""}

    def pdf_watch_set(self, on):
        if on:
            settings.set("pdf_watch_dirs", self._pdf_watch_dirs())      # 记下来：以后改下载位置不会悄悄换了盯的地方
        settings.set("pdf_watch", bool(on))
        self._pdf_watch_apply()
        return self.pdf_watch_info()

    def pdf_watch_add_dir(self):
        import webview
        dlg = getattr(webview, "FileDialog", None)
        r = self._window.create_file_dialog(dlg.FOLDER if dlg else webview.FOLDER_DIALOG, directory=self.download_dir())
        if not r:
            return self.pdf_watch_info()
        d = os.path.abspath(r if isinstance(r, str) else r[0])
        if os.path.dirname(d) == d:
            return {**self.pdf_watch_info(), "problem": "不能选整个盘。"}
        dirs = self._pdf_watch_dirs()
        if os.path.normcase(d) not in [os.path.normcase(x) for x in dirs]:
            settings.set("pdf_watch_dirs", dirs + [d])
            self._pdf_watch_apply()
        return self.pdf_watch_info()

    def pdf_watch_remove_dir(self, path):
        dirs = [d for d in self._pdf_watch_dirs() if d != path]
        settings.set("pdf_watch_dirs", dirs)
        if not dirs:
            settings.set("pdf_watch", False)                         # 一个文件夹都不盯了就关掉
        self._pdf_watch_apply()
        return self.pdf_watch_info()
