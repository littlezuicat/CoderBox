# -*- coding: utf-8 -*-
"""划词修复的回收站：改之前的原件收在工具箱自己的数据目录里，页面上能找回、能删掉。

每个原件两个文件：<编号>.pdf 和 <编号>.json（原来在哪、什么时候改的）。后台组件往里放，界面往外拿，
两个进程不共用索引文件，踩不到对方。keep.json 记着“找回过的”：只有界面写，后台组件看到它就不再改。
"""
import contextlib
import hashlib
import json
import logging
import os
import stat
import time
import uuid

log = logging.getLogger("majing.pdfrecycle")


@contextlib.contextmanager
def writable(path):
    """文件是“只读”属性的：这一段里先摘掉，出来放回去。只读只在打开、替换的那一刻查，拿到的写句柄之后照样能写。"""
    readonly = os.path.isfile(path) and not os.stat(path).st_mode & stat.S_IWRITE
    if readonly:
        os.chmod(path, stat.S_IWRITE)
    try:
        yield
    finally:
        if readonly:
            os.chmod(path, stat.S_IREAD)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _put(path, data):
    with open(path, "wb") as f:
        f.write(data)
    if os.path.getsize(path) != len(data):
        raise OSError("磁盘空间不够")


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _rm_quiet(path):
    try:
        os.remove(path)
    except OSError:
        pass


class Recycle:
    def __init__(self, folder):
        self.folder = folder

    def _file(self, item_id, ext):
        if not str(item_id).isalnum():                      # 编号是界面传回来的，不能拿它拼出别处的路径
            raise ValueError("编号不对")
        return os.path.join(self.folder, "%s.%s" % (item_id, ext))

    def add(self, path, data, mtime_ns, new_data=b""):
        """收一份原件，返回编号。new_data 是即将写回原处的新版。写不下抛 OSError。"""
        os.makedirs(self.folder, exist_ok=True)
        item_id = uuid.uuid4().hex
        try:
            _put(self._file(item_id, "pdf"), data)
            _save(self._file(item_id, "json"), {"name": os.path.basename(path), "path": os.path.abspath(path), "time": int(time.time()),
                                                "mtime_ns": mtime_ns, "size": len(data), "new_sha": _sha(new_data) if new_data else ""})
        except OSError:
            self.delete(item_id)
            raise
        return item_id

    def items(self):
        """新的在前。"""
        out = []
        try:
            names = os.listdir(self.folder)
        except OSError:
            return out
        for n in names:
            if not n.endswith(".json") or n == "keep.json":
                continue
            item_id = n[:-5]
            meta = _load(os.path.join(self.folder, n), None)
            if meta and os.path.isfile(os.path.join(self.folder, item_id + ".pdf")):
                out.append({"id": item_id, "name": meta.get("name", ""), "path": meta.get("path", ""), "time": meta.get("time", 0), "size": meta.get("size", 0)})
        return sorted(out, key=lambda x: (x["time"], x["id"]), reverse=True)

    def delete(self, item_id):
        for ext in ("pdf", "json"):
            _rm_quiet(self._file(item_id, ext))

    def clear(self):
        for item in self.items():
            self.delete(item["id"])

    def kept(self, path, data):
        """这个位置上的这份内容是从回收站找回来的：别再改它。"""
        return _load(os.path.join(self.folder, "keep.json"), {}).get(_key(path)) == _sha(data)

    def _keep(self, path, sha):
        os.makedirs(self.folder, exist_ok=True)
        f = os.path.join(self.folder, "keep.json")
        kept = _load(f, {})
        if sha:
            kept[_key(path)] = sha
        else:
            kept.pop(_key(path), None)
        _save(f, kept)

    def restore(self, item_id):
        """原件放回原来的位置，成功就从回收站拿掉。返回出错原因，成功返回空串。"""
        meta = _load(self._file(item_id, "json"), None)
        if not meta:
            return "回收站里没有这一项了。"
        target, saved, tmp = meta["path"], "", ""
        try:
            data = _read(self._file(item_id, "pdf"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if os.path.isfile(target):
                now = _read(target)
                # 那个位置上的已经不是我们改出来的那一版（改完又批注过、换了别的文件）：先收进回收站，别弄丢
                if _sha(now) not in (meta.get("new_sha"), _sha(data)):
                    saved = self.add(target, now, os.stat(target).st_mtime_ns)
            self._keep(target, _sha(data))                   # 要赶在文件出现之前记上，后台组件一看到就会查
            tmp = os.path.join(os.path.dirname(target), ".~clpdf_r%d.tmp" % os.getpid())
            _put(tmp, data)
            os.utime(tmp, ns=(time.time_ns(), meta.get("mtime_ns") or time.time_ns()))
            with writable(target):
                os.replace(tmp, target)
        except OSError as e:
            if saved:
                self.delete(saved)
            if tmp:
                _rm_quiet(tmp)
            try:
                self._keep(target, "")
            except OSError:
                pass
            log.warning("找回失败 %s：%s", meta.get("name"), e)
            return "文件正开着，关掉再找回。" if isinstance(e, PermissionError) else "没找回：%s" % e
        self.delete(item_id)
        return ""
