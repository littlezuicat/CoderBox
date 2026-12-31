# -*- coding: utf-8 -*-
"""检查更新、安装更新、重启。"""
import logging
import os
import random
import sys
import threading
import time

from majing import APP_VERSION
from majing.core import updater
from majing.settings import settings

ulog = logging.getLogger("majing.update")


class UpdateApi:
    def update_check(self):
        self._thread(self._update_check_once, True)
        return True

    def update_install(self):
        """用户点击更新弹窗中的「立即更新」后开始下载并重启应用。"""
        self._thread(self._update_install_once)
        return True

    _inst_quiet = False        # 后台自动下载：进度不往界面报
    _inst_go = False           # 后台正下着，用户点了更新：下完就重启
    _inst_exe = False          # 放好的是整包，重启前要先换上
    _auto_next = 0.0           # 自动下载失败后，到这个时刻才再试
    AUTO_RETRY = 600
    UPD_POLL = 120             # 隔多久问一次线上有没有新版（秒）
    UPD_FULL = 1800            # macOS / Linux 的整包单独发布，version.json 不会变，隔这么久完整查一次

    def _update_loop(self):
        """启动时查一次，之后一直盯着：发了新版，开着的工具箱两分钟左右就知道，在后台下载放好，下次启动就是新版。不弹窗、不自动重启。
        放好之后也接着盯：一直不重启的，之后又发的新版也要跟上。"""
        time.sleep(2.5)
        while True:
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
            if manual:
                self._inst_quiet = False
            if not self._inst_quiet:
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
        forced = bool(info and updater.is_forced(info, cur))
        force_msg = (getattr(info, "min_message", "") if info else "") or ""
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
                self._emit("update:state", {"state": "download", "text": text, "url": release["release_url"], "version": release["version"], "force": forced, "force_message": force_msg})
                self._mac_update_notified = release["version"]
                if manual or forced:                     # 启动时自动检查只在顶栏版本号处提示；手动检查或强制更新直接弹窗
                    self._emit("update:mac-release", {"text": text, "url": release["release_url"], "version": release["version"], "force": forced, "force_message": force_msg})
                return
            if info or feed_error:
                if forced:
                    d = {"state": "download", "text": "当前版本过旧，请更新到最新版", "url": updater.DOWNLOAD_PAGE, "version": info.version if info else "", "force": True, "force_message": force_msg}
                    self._emit("update:state", d)
                    self._emit("update:mac-release", d)
                    return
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
                self._emit("update:state", {"state": "download", "text": text, "url": release["release_url"], "version": release["version"], "force": forced, "force_message": force_msg})
                self._mac_update_notified = release["version"]
                if manual or forced:                     # 启动时自动检查只在顶栏版本号处提示；手动检查或强制更新直接弹窗
                    self._emit("update:mac-release", {"text": text, "url": release["release_url"], "version": release["version"], "force": forced, "force_message": force_msg})
                return
            if info or feed_error:
                if forced:
                    d = {"state": "download", "text": "当前版本过旧，请更新到最新版", "url": updater.DOWNLOAD_PAGE, "version": info.version if info else "", "force": True, "force_message": force_msg}
                    self._emit("update:state", d)
                    self._emit("update:mac-release", d)
                    return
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
        ulog.info("发现新版本 %s（当前 %s），更新方式：%s，强制：%s", info.version, cur, mode, forced)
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
            "force": forced,
            "force_message": force_msg,
            "text": "有新版 v%s" % info.version,
        }
        if self._update_is_ready():
            payload.update(state="ready", text="v%s 已下载" % info.version)
        auto = not manual and payload["state"] != "ready" and can_install and self._auto_ok(info, mode)
        if forced or not auto:                           # 能自动装的先不提示，放好了再说
            self._emit("update:state", payload)
        if manual or forced:
            self._emit("update:prompt", payload)         # 强制更新或用户手动检查时直接弹窗
        if auto:
            return self._update_auto(info, mode, payload)

    def _update_is_ready(self):
        """最新的那版已经放好，重启就生效。"""
        pend, av = self._update_pending, self._update_available
        return bool(pend and (not av or av[0].version == pend.version))

    def _auto_ok(self, info, mode):
        if time.monotonic() < self._auto_next:
            return False
        if mode == "exe":
            return settings.get("upd_tried") != info.exe_version      # 换过一次没换成的，等用户自己点
        return not updater.failed_before(info.version)

    def _update_auto(self, info, mode, payload):
        """后台下载、放好，不重启也不打扰。没成返回 False，过一会儿再试。"""
        if not self._inst_lock.acquire(blocking=False):
            return False
        self._inst_quiet, self._inst_go, ok = True, False, False
        try:
            self._update_fetch(info, mode)
            ok = True
            ulog.info("新版本 %s 已在后台放好，下次启动生效", info.version)
            self._emit("update:state", {**payload, "state": "ready", "text": "v%s 已下载" % info.version})
        except Exception as e:                               # noqa: BLE001
            ulog.exception("后台下载更新失败")
            self._auto_next = time.monotonic() + self.AUTO_RETRY
            if self._inst_go:
                self._inst_quiet = False
                self._inst("err", updater.why(e))
            else:
                self._emit("update:state", payload)
        finally:
            self._inst_quiet = False
            self._inst_lock.release()
        if ok and self._inst_go:
            self._update_install_once()
        return ok

    def _inst(self, state, text, pct=None):
        """报告安装进度，并记住最后一次：界面重复点了或重新打开弹窗时再报一遍。"""
        self._inst_state = {"state": state, "text": text, **({} if pct is None else {"pct": pct})}
        if not self._inst_quiet:
            self._emit("update:state", self._inst_state)

    def _update_install_once(self):
        """装更新。只和“另一次安装”互斥，不受后台检查影响（原来共用一把锁：启动时的自动检查没收尾，点更新会被悄悄丢掉，界面一直停在“更新中”）。
        不管走到哪一步，最后都要给界面一个结果。"""
        if not self._inst_lock.acquire(blocking=False):
            self._inst_go, self._inst_quiet = True, False    # 后台正好在下：接着报进度，下完就重启
            self._emit("update:state", self._inst_state)
            if not self._inst_lock.acquire(blocking=False):  # 刚好这时下完了就自己接着做
                ulog.info("已经在更新，等它做完")
                return
        try:
            self._inst("busy", "正在准备更新…")
            if self._update_is_ready() or self._update_install_run():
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
        self._update_fetch(info, mode)
        return True

    def _update_fetch(self, info, mode):
        """下载、核对、放好，记成等重启。"""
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
            updater.stage(info, prog)
        self._update_pending, self._inst_exe = info, mode != "payload"

    QUIT_WAIT = 12

    def _update_restart(self):
        while True:                                   # 本机有任务在跑就等做完；别人连着（被控）不等，重启后对方会自动重连
            busy = self.busy_text(share=False)
            if not busy:
                break
            self._inst("busy", "已更新，任务结束后重启", 100)
            time.sleep(2)
        self._inst("busy", "已更新，正在重启", 100)
        if self._inst_exe:
            try:
                updater.apply_staged()
            except Exception:
                self._update_pending = None                   # 要重新下载
                raise
            self._inst_exe = False
        try:
            updater.relaunch(sys.argv[1:])
        except Exception:
            ulog.exception("更新后重启失败")
            self._inst("err", "新版已就位，下次启动生效")
            return
        self._restarting = True                       # 正在共享的话，新程序起来接着算
        t = threading.Thread(target=self._shutdown, daemon=True)
        t.start()
        t.join(self.QUIT_WAIT)                        # 收尾有一步卡住也要退：新程序最多等旧的 20 秒，两个一起开着会互相抢共享和远控
        if t.is_alive():
            ulog.warning("更新后重启：收尾超过 %d 秒，直接退出", self.QUIT_WAIT)
        from majing import tray
        tray.remove()                                 # os._exit 不走清理，托盘图标要先摘掉，不然会残留到鼠标扫过
        os._exit(0)
