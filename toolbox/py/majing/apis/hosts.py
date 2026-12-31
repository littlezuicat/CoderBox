# -*- coding: utf-8 -*-
"""主机列表：增删改、检测、连接后自动配密钥。"""
import logging
import os
import sys
import time

from majing.core import hostcheck, lanpath, localhost, pylsetup, sshhosts, wallmon


class HostsApi:
    def ssh_hosts(self):
        """主机列表（和 ~/.ssh/config 同步）+ 通用密钥状态 + “自动配置密钥”开关。"""
        try:
            hosts = sshhosts.list_hosts()
            try:
                for h in hosts:
                    h["self_host"] = lanpath.is_self_host(h)     # 本机自己，不显示
            except Exception as e:                           # noqa: BLE001
                logging.getLogger("majing.ssh").warning("主机列表标注失败：%s", e)
            known = sshhosts.load_os()
            for h in hosts:
                h["os"] = known.get(h["alias"])              # {family, name}；没认出来过是 None
            me = localhost.entry()                           # 第一个固定是本机
            me["os"] = known.get(me["alias"]) or me["os"]
            hosts = [me] + [h for h in hosts if h["alias"] != me["alias"]]
            return {"ok": True, "hosts": hosts, "key": sshhosts.key_status(), "status": {**sshhosts.load_status(), me["alias"]: localhost.status()},
                    "config": os.path.join(sshhosts.ssh_dir(), "config")}
        except Exception as e:
            return {"ok": False, "error": "读取 ssh 配置失败：%s" % e}

    def ssh_password(self, alias):
        """编辑主机时显示已保存的密码（用户要求能反复看到）。"""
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
        ent = sshhosts._POOL.get(alias)
        via = getattr(ent[0], "tb_via", None) if ent else None
        self._maybe_auto_key(alias, via)
        self._thread(self._auto_pyls, alias)

    def _auto_pyls(self, alias, again=False):
        """本机和连得上的 Linux / Mac 主机都在后台装好代码分析组件；别人临时共享的电脑不装。"""
        h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
        if localhost.is_local(alias) or (h and not h.get("temp_share")):
            pylsetup.auto(alias, again)

    @staticmethod
    def _key_fixable(h):
        """能不能替这台主机配通用密钥：没配密钥的，或者用的就是通用密钥的。用户自己指定的私钥、证书、临时共享的都不碰。"""
        return bool(h) and not h.get("temp_share") and not h.get("cert") and (not h.get("identity") or bool(h.get("common_key")))

    def _maybe_auto_key(self, alias, via=None):
        """每次连上都看一眼密钥还好不好使：配过通用密钥却是用密码才登上的，说明对方不认它了（换了机器、重装过），补配一次。"""
        if not alias or via == "key":
            return
        h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
        if not self._key_fixable(h) or (h.get("identity") and via != "password"):
            return
        self._thread(self._auto_setup_key, alias)

    def _auto_setup_key(self, alias):
        """用密码连接成功后，静默在后台配好本机的通用 SSH 密钥（不打扰用户，且绝不覆盖已有密钥）。"""
        alias = (alias or "").strip()
        if not alias:
            return
        h = next((x for x in sshhosts.list_hosts() if x["alias"] == alias), None)
        if not self._key_fixable(h):
            return
        now = time.time()
        target = (h.get("user"), h.get("jump"), tuple((a["host"], a["port"]) for a in h["addrs"]))      # 换了地址就是另一台机器，上次的结果不算数
        st = self._key_auto.get(alias)
        if st and st.get("run"):
            return
        if st and st.get("target") != target:
            st = None
        fails = st["fails"] if st else 0
        # 配不上的（对方不许用密钥等）越隔越久再试；刚配好的一小时内不重来（配好之前建的长连接还会报“密码登录”，不能每次定时检测都再连一遍）
        if st and now - st["t"] < (min(86400, 600 * 4 ** (fails - 1)) if fails else 3600):
            return
        self._key_auto[alias] = {"target": target, "t": now, "run": True, "fails": fails}
        with self._key_lock:
            try:
                r = sshhosts.setup_key_for(alias)
                ok = bool(r and r.get("ok"))
                self._key_auto[alias] = {"target": target, "t": time.time(), "run": False, "fails": 0 if ok else fails + 1}
                if ok:
                    self._emit("ssh:keyauto", {"alias": alias, "ok": True})
            except Exception as e:                           # noqa: BLE001
                logging.getLogger("majing.ssh").info("自动配置通用密钥 %s 跳过：%s", alias, e)
                self._key_auto[alias] = {"target": target, "t": time.time(), "run": False, "fails": fails + 1}

    def ssh_save(self, h, old_alias=None):
        def login(alias):
            try:
                p = sshhosts._params(alias)
            except ConnectionError:
                return None
            return [p.get(k) for k in ("addrs", "host", "port", "user", "password", "identity", "cert", "jump")]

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
                hostcheck.forget(a)
                wallmon.wall.forget(a)
                pylsetup.forget(a)
        else:
            if old_alias and old_alias != saved.get("alias"):
                hostcheck.forget(old_alias)
                wallmon.wall.forget(old_alias)
            if saved.get("alias") and wallmon.wall.state(saved["alias"]) == "error":
                hostcheck.forget(saved["alias"])
                wallmon.wall.forget(saved["alias"])
        note = ""
        self._key_auto.pop(saved.get("alias") or "", None)
        if old_alias and old_alias != saved.get("alias"):
            self._key_auto.pop(old_alias, None)
        if saved.get("alias") and not saved.get("temp_share") and not saved.get("identity") and not saved.get("cert") and saved.get("has_password"):
            self._thread(self._auto_setup_key, saved["alias"])
        return {"ok": True, "host": saved, "note": note}

    def ssh_delete(self, alias):
        cur = next((h for h in sshhosts.list_hosts() if h["alias"] == alias), None)
        if cur and cur.get("temp_share"):
            sshhosts.disconnect_temp_share(alias, remote=True)
            hostcheck.forget(alias)
            wallmon.wall.forget(alias)
            return True
        sshhosts.delete_host(alias)
        hostcheck.forget(alias)
        wallmon.wall.forget(alias)
        return True

    def ssh_delete_batch(self, aliases):
        """批量删除多台主机。没删掉的放在 failed 里，error 是第一个原因。"""
        done, failed, err = [], [], ""
        for al in (aliases or []):
            s = str(al or "").strip()
            if not s:
                continue
            try:
                self.ssh_delete(s)
                done.append(s)
            except Exception as e:                           # noqa: BLE001
                logging.getLogger("majing.api").exception("删除主机 %s 失败", s)
                failed.append(s)
                err = err or ("ssh 配置文件正被别的程序占用" if isinstance(e, PermissionError) else str(e))
        return {"ok": not failed, "deleted": done, "failed": failed, "error": err}

    def ssh_set_remark(self, alias, remark=""):
        """设置或清空主机的显示备注。"""
        try:
            saved = sshhosts.set_remark(alias, remark)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "host": saved}

    def ssh_set_pinned(self, alias, pinned=True):
        """置顶或取消置顶主机。"""
        try:
            saved = sshhosts.set_pinned(alias, bool(pinned))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "host": saved}
