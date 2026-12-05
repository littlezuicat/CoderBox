# -*- coding: utf-8 -*-
import json
import os


def _path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "MajingToolbox")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")


class Settings:
    """很小的 JSON 设置文件；读写失败都不影响程序。"""

    def __init__(self):
        self.data = {}
        self._mtime = None
        self._reload()

    def _reload(self):
        try:
            self._mtime = os.path.getmtime(_path())
            with open(_path(), encoding="utf-8") as f:
                self.data = json.load(f)
        except Exception:
            pass

    def _sync(self):
        """文件被别的进程（比如命令行 coderland）改过就重新读：界面进程和命令行进程共用这一份设置，互相不覆盖。"""
        try:
            if os.path.getmtime(_path()) != self._mtime:
                self._reload()
        except OSError:
            pass

    def get(self, k, default=None):
        self._sync()
        return self.data.get(k, default)

    def set(self, k, v):
        self._sync()
        self.data[k] = v
        try:
            tmp = _path() + ".tmp"                           # 先写临时文件再替换：中途被杀也不会留下写了一半的设置
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, _path())
            self._mtime = os.path.getmtime(_path())
        except Exception:
            pass


settings = Settings()
