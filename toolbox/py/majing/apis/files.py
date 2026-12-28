# -*- coding: utf-8 -*-
"""主机上的文件：列目录、读写、搜索、压缩、传输、拖出，编辑器的代码分析，终端。"""
import logging
import sys
import time

from majing.core import fswatch, pyls, sshhosts


class RemoteFilesApi:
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

    def ssh_symlink(self, alias, paths, dest):
        """在 dest 目录里为 paths 创建符号链接（同名自动加序号）。"""
        return sshhosts.fs_symlink(alias, paths, dest)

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

    def ssh_upload(self, alias, paths, remote_dir):
        return self._ssh_transfer("up", alias, lambda emit, cancelled: sshhosts.upload(alias, paths, remote_dir, emit, cancelled))

    def ssh_download(self, alias, items):
        dest = self.download_dir()
        return self._ssh_transfer("down", alias, lambda emit, cancelled: {**sshhosts.download(alias, items, dest, emit, cancelled), "dest": dest})

    def ssh_copy_across(self, alias, src, items, dest):
        """把 src 主机上复制的 items 粘贴到这台（alias）的 dest 文件夹里，数据经本机内存中转。进度和结果同上传下载，kind = copy。"""
        from majing.core import hostcopy
        return self._ssh_transfer("copy", alias, lambda emit, cancelled: hostcopy.copy(src, items, alias, dest, emit, cancelled))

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
