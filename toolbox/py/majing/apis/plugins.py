# -*- coding: utf-8 -*-
"""算力平台与云服务器插件（.coderland）接口：列表、导入、卸载、登录、同步。"""
import logging
import time

from majing.core import hostcheck, plugins
from majing.settings import settings

log = logging.getLogger("majing.plugins")


class PluginsApi:
    def plugin_list(self):
        """返回插件市场和我的插件列表（不含密码/令牌）。"""
        try:
            return {"ok": True, **plugins.list_all()}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def plugin_pick_file(self):
        """选择要导入的 .coderland 插件包。"""
        import webview
        dlg = getattr(webview, "FileDialog", None)
        mode = dlg.OPEN if dlg else webview.OPEN_DIALOG
        types = ("码境插件包 (*.coderland)", "所有文件 (*.*)")
        r = self._window.create_file_dialog(mode, directory=settings.get("last_dir", ""), allow_multiple=False, file_types=types)
        return (list(r or []) or [""])[0]

    def plugin_import(self, path):
        """导入 .coderland 插件包到本机插件目录。"""
        try:
            p = plugins.import_package(path)
            self._emit("plugins:changed", {"id": p["id"]})
            return {"ok": True, "plugin": p}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "导入插件失败：%s" % e}

    def plugin_remove(self, plugin_id):
        """卸载本机导入的插件（已同步的主机记录保留）。"""
        try:
            plugins.remove_plugin(plugin_id)
            self._emit("plugins:changed", {"id": plugin_id})
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def plugin_login(self, plugin_id, creds):
        """登录插件并立即同步实例（凭据加密保存在本机，不进日志）。"""
        try:
            res = plugins.login(plugin_id, creds)
            self._plugin_after_sync(res)
            return res
        except (ValueError, OSError, RuntimeError) as e:
            self._emit("plugins:changed", {"id": plugin_id})
            return {"ok": False, "error": str(e)}
        except Exception as e:                               # noqa: BLE001
            self._emit("plugins:changed", {"id": plugin_id})
            return {"ok": False, "error": "登录失败：%s" % e}

    def plugin_logout(self, plugin_id):
        """退出插件登录（清除已保存凭据，保留已同步主机）。"""
        try:
            plugins.logout(plugin_id)
            self._emit("plugins:changed", {"id": plugin_id})
            return {"ok": True}
        except (ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    def plugin_sync(self, plugin_id=""):
        """手动同步一个或全部已登录的插件。"""
        ids = [plugin_id] if plugin_id else plugins.logged_in_ids()
        if not ids:
            return {"ok": True, "results": []}
        results, err = [], ""
        for pid in ids:
            try:
                r = plugins.sync(pid)
                self._plugin_after_sync(r)
                results.append(r)
            except Exception as e:                           # noqa: BLE001
                err = err or str(e)
                self._emit("plugins:changed", {"id": pid})
                results.append({"ok": False, "plugin_id": pid, "error": str(e)})
        return {"ok": not err, "error": err, "results": results}

    def _plugin_after_sync(self, res):
        self._emit("plugins:changed", {"id": res.get("plugin_id")})
        changed = res.get("changed_aliases") or []
        if changed or res.get("meta_changed"):
            self._emit("hosts:synced", {})
        for alias in changed:
            self._thread(self._plugin_connect_host, alias)

    def _plugin_connect_host(self, alias):
        """新租或配置变更的算力实例：后台自动配好通用密钥并测通，免手动输密码。"""
        self._key_auto.pop(alias, None)
        try:
            self._auto_setup_key(alias)
        except Exception as e:                               # noqa: BLE001
            log.info("插件主机 %s 自动配密钥跳过：%s", alias, e)
        try:
            hostcheck.check(alias)
        except Exception as e:                               # noqa: BLE001
            log.info("插件主机 %s 自动检测跳过：%s", alias, e)

    def _plugin_sync_loop(self):
        """后台每 2 分钟自动同步已登录的算力平台插件，租到新卡后自动加入并免密连上。"""
        time.sleep(8)
        while True:
            if self._ui_visible():
                for pid in plugins.logged_in_ids(auto_only=True):
                    try:
                        res = plugins.sync(pid)
                        self._plugin_after_sync(res)
                    except Exception as e:                   # noqa: BLE001
                        log.info("后台同步插件 %s 失败：%s", pid, e)
            time.sleep(120)
