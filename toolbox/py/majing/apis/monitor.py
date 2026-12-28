# -*- coding: utf-8 -*-
"""显卡采样、监控模式、训练进度和曲线。"""
import subprocess
import sys
import time

from majing.core import gpumon, wallmon, wandbcurves


class MonitorApi:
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

    def wall_tick(self, aliases):
        """监控页每 3 秒要一次数：返回各主机最近一次的结果，同时让后台去取下一次。窗口看不见时不取，过一会儿后台自己收掉。"""
        if not self._ui_visible():
            return {"skipped": True, "samples": {}}
        self._stay_awake()
        return {"samples": wallmon.wall.tick(aliases)}

    def wall_stop(self):
        """退出监控页：马上收掉各主机上的采样。"""
        wallmon.wall.stop()

    def _stay_awake(self):
        """监控页挂着时屏幕不熄：每次要数都把系统的空闲计时清零，不要数了就恢复原样，不用另外撤销。"""
        try:
            if sys.platform == "win32":
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x1 | 0x2)          # 系统、屏幕
            elif time.time() - getattr(self, "_awake_at", 0) > 20:
                self._awake_at = time.time()
                import subprocess
                cmd = ["caffeinate", "-d", "-t", "30"] if sys.platform == "darwin" else ["xdg-screensaver", "reset"]
                p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._thread(p.wait)
        except OSError:
            pass

    def gpu_training_now(self, alias):
        """刷新正在查看的主机的 W&B 训练进度。"""
        gpumon.monitor.sample_training_now(alias)

    def ssh_curve_runs(self, alias, root=""):
        """「曲线」里能选的训练：正在跑的，加上打开的文件夹里找到的 W&B 本地记录。只读。"""
        return wandbcurves.list_runs(alias, root, gpumon.monitor.wandb_dirs(alias))

    def ssh_curve_read(self, alias, path, rev="", view=None):
        """读一次训练记下的全部数值；more=True 表示还没读完，接着再调；rev 没变只回 same。view = 横轴、分多少段、只要哪个指标、放大的范围。"""
        return wandbcurves.read_run(alias, path, rev, view)
