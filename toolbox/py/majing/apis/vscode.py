# -*- coding: utf-8 -*-
"""用本机 VS Code 打开主机，后台装 VS Code Server。"""
import logging
import os
import subprocess
import sys
import time

from majing.core import localhost, sshhosts, vscserver


class VscodeApi:
    def _auto_vsc(self, alias):
        """连上主机后自动在服务器上装 VS Code Server（已经装好的几秒就过）：本机没有 VS Code、不是 Linux、网络不通等都静默跳过，失败 30 分钟后才再试。
        这样服务器上总有 VS Code Remote 需要的东西（还自带 ripgrep，编辑器里的搜索也更快）。进度走 vsc:progress（auto=True），界面只在头部显示一行小字。"""
        if os.environ.get("MAJING_NO_AUTO_VSC") or localhost.is_local(alias):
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
            return {"ok": False, "error": "没找到 VS Code。请先安装 VS Code%s，或把 code 命令加进 PATH。" % ("" if localhost.is_local(alias) else "（并装上 Remote - SSH 扩展）")}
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

        def launch(args):
            from majing.core import winopen
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
            before = winopen.vscode_windows() if sys.platform == "win32" else {}
            # 用干净的环境启动：工具箱进程的 TEMP 有时是 C:\Windows\TEMP（普通用户读不了，Remote-SSH 的连接脚本就报“拒绝访问”），PATH 里还有 PyInstaller 的 _MEI 目录
            cmd = ["cmd", "/c", code, *args] if sys.platform == "win32" else [code, *args]
            with winopen.own_dlls():
                subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, env=winopen.clean_env())
            if sys.platform == "win32":
                self._thread(winopen.focus_vscode, alias, before)       # 打开后自动把 VS Code 窗口切到前台
        try:
            if localhost.is_local(alias):                    # 本机：直接打开文件夹，用不着 Remote-SSH
                try:
                    launch([localhost.real(path) if path else os.path.expanduser("~")])
                except (OSError, ValueError) as e:
                    return finish(False, "启动 VS Code 失败：%s" % e)
                return finish(True)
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
                launch(args)
            except OSError as e:
                finish(False, "启动 VS Code 失败：%s" % e)
                return
            finish(True, uri=uri)
        except Exception as e:                                # noqa: BLE001
            log.exception("打开 VS Code 出错")
            finish(False, str(e))
