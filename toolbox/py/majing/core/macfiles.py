"""Finder clipboard and drag sessions for the WKWebView backend."""
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

from . import sshhosts

log = logging.getLogger("majing.macfiles")
_types = None


def _cocoa():
    return __import__("AppKit"), __import__("Foundation"), __import__("PyObjCTools.AppHelper", fromlist=["callAfter"])


def _on_main(fn):
    _, _, helper = _cocoa()
    if threading.current_thread() is threading.main_thread():
        return fn()
    from concurrent.futures import Future
    result = Future()

    def call():
        if result.set_running_or_notify_cancel():
            try:
                result.set_result(fn())
            except Exception as exc:
                result.set_exception(exc)

    helper.callAfter(call)
    try:
        return result.result(timeout=10)
    finally:
        result.cancel()


def _validate(items):
    if not items:
        raise ValueError("没有选中文件。")
    for item in items:
        name = item["name"]
        if not name or name in (".", "..") or "/" in name or "\\x00" in name:
            raise ValueError("无效的文件名。")


_clip = None               # 剪贴板上现在这份（系统不一定替我们留着引用）
_quitting = False


class _Clip:
    """一次“复制”。只记下要哪些文件；访达来取第一个的时候才开始下，下过一次再粘贴就直接用。"""

    def __init__(self, alias, items, emit, stopped):
        self.alias, self.items, self.emit, self.stopped = alias, [dict(x) for x in items], emit, stopped
        self.lock, self.state, self.paths, self.done = threading.Lock(), "", {}, threading.Event()

    def start(self):
        with self.lock:
            if self.state in ("run", "ok"):
                return
            self.state, self.paths, self.done = "run", {}, threading.Event()
        threading.Thread(target=self._run, args=(self.done,), daemon=True).start()

    def _run(self, done):
        stage, err = None, ""
        self.emit("ssh:paste", {"alias": self.alias, "count": len(self.items)})
        try:
            stage = _new_stage()
            for i, item in enumerate(self.items):
                folder = stage / str(i)
                folder.mkdir()
                r = sshhosts.download(self.alias, [item], str(folder), lambda d: self.emit("ssh:progress", {**d, "kind": "paste"}), self.stopped)
                if not r.get("ok"):
                    raise OSError("已取消。" if r.get("cancelled") else r.get("error") or "下载失败。")
                self.paths[i] = str(folder / item["name"])
        except Exception as e:                                    # noqa: BLE001
            err = str(e) or type(e).__name__
            log.warning("粘贴到访达时下载失败：%s", err)
            if stage:
                shutil.rmtree(stage, ignore_errors=True)
        self.state = "" if err else "ok"                          # 没下成的，再粘贴一次会重新下
        done.set()
        self.emit("ssh:done", {"ok": not err, "error": err, "count": len(self.items), "kind": "paste", "alias": self.alias})

    def path(self, i):
        """等第 i 个下好，返回本机路径，没下成返回 None。在主线程里等，边等边转事件循环，窗口不会卡死。"""
        _, foundation, _ = _cocoa()
        self.start()
        done = self.done
        while i not in self.paths and not done.is_set():
            foundation.NSRunLoop.currentRunLoop().runMode_beforeDate_(foundation.NSDefaultRunLoopMode, foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05))
        return self.paths.get(i)


def _new_stage():
    root = Path.home() / "Library/Caches/MajingToolbox/FinderClipboard"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for entry in root.iterdir():                                  # 访达拷完就用不着了，留一天给反复粘贴的
        if entry.name.startswith("copy-") and entry.is_dir() and time.time() - entry.stat().st_mtime > 86400:
            shutil.rmtree(entry, ignore_errors=True)
    return Path(tempfile.mkdtemp(prefix="copy-", dir=root))


def _clip_types(appkit, foundation, helper):
    global _clip_cls
    if _clip_cls is None:
        objc = __import__("objc")

        class CoderBoxClipItem(foundation.NSObject, protocols=[objc.protocolNamed("NSPasteboardItemDataProvider")]):
            def pasteboard_item_provideDataForType_(self, pasteboard, item, kind):
                # 工具箱还在最前面就来读的，是盯着剪贴板的程序（ToDesk、剪贴板管理工具，实测 0.08 秒就来），不是用户在粘贴
                # 不给之后这一项就作废了，要马上重新挂上；这样挂剪贴板编号不变，它们不会再来读一遍
                if _quitting:                                     # 退出时系统会把没给的数据都要一遍，别在这时候开始下载
                    return
                if appkit.NSApp.isActive():
                    helper.callAfter(item.setDataProvider_forTypes_, self, [kind])
                    return
                path = self.clip.path(self.index)
                if path:
                    item.setString_forType_(foundation.NSURL.fileURLWithPath_(path).absoluteString(), kind)

            def quitting_(self, note):
                global _quitting
                _quitting = True
                pb = appkit.NSPasteboard.generalPasteboard()
                if _clip and pb.changeCount() == _clip.count:
                    pb.clearContents()

        _clip_cls = CoderBoxClipItem
        watcher = _clip_cls.watcher = CoderBoxClipItem.alloc().init()
        foundation.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(watcher, "quitting:", appkit.NSApplicationWillTerminateNotification, None)
    return _clip_cls


_clip_cls = None


def copy_remote(alias, items, emit=lambda t, d: None, stopped=lambda: False):
    """⌘C：剪贴板上只放一份“以后再给”的文件地址，本机什么都不下；访达里 ⌘V 的那一刻系统才来要，这时才从服务器下。"""
    _validate(items)
    appkit, foundation, helper = _cocoa()

    def publish():
        global _clip
        cls = _clip_types(appkit, foundation, helper)
        clip = _Clip(alias, items, emit, stopped)
        rows = []
        for i in range(len(items)):
            provider = cls.alloc().init()
            provider.clip, provider.index = clip, i
            row = appkit.NSPasteboardItem.alloc().init()
            row.setDataProvider_forTypes_(provider, ["public.file-url"])
            rows.append(row)
        pb = appkit.NSPasteboard.generalPasteboard()
        pb.prepareForNewContentsWithOptions_(1)                   # 只留在这台 Mac：不然“通用剪贴板”会马上来读，等于一复制就下载
        ok = pb.writeObjects_(rows)
        clip.count = pb.changeCount()
        _clip = clip
        return ok

    if not _on_main(publish):
        raise OSError("写入剪贴板失败。")


def _drag_types(appkit, foundation):
    global _types
    if _types is not None:
        return _types
    objc = __import__("objc")

    class CoderBoxDragSource(foundation.NSObject, protocols=[objc.protocolNamed("NSDraggingSource")]):
        def draggingSession_sourceOperationMaskForDraggingContext_(self, session, context):
            return appkit.NSDragOperationCopy if context == appkit.NSDraggingContextOutsideApplication else appkit.NSDragOperationNone

        def draggingSession_endedAtPoint_operation_(self, session, point, operation):
            self.done()

    class CoderBoxFilePromise(foundation.NSObject, protocols=[objc.protocolNamed("NSFilePromiseProviderDelegate")]):
        def filePromiseProvider_fileNameForType_(self, provider, file_type):
            return self.item["name"]

        def operationQueueForFilePromiseProvider_(self, provider):
            return self.queue

        def filePromiseProvider_writePromiseToURL_completionHandler_(self, provider, url, complete):
            error = None
            try:
                target = Path(url.path())
                with tempfile.TemporaryDirectory(prefix=".coderbox-", dir=target.parent) as temp:
                    result = sshhosts.download(self.alias, [self.item], temp, lambda _: None, lambda: False)
                    if not result.get("ok"):
                        raise OSError(result.get("error") or "下载失败。")
                    if target.exists() or target.is_symlink():
                        raise FileExistsError("Finder 目标已存在：" + target.name)
                    os.rename(Path(temp) / self.item["name"], target)
            except Exception as exc:
                log.warning("下载拖入 Finder 的文件失败：%s", exc)
                error = foundation.NSError.errorWithDomain_code_userInfo_(
                    "cn.zuicat.coderbox.file-promise", 1, {foundation.NSLocalizedDescriptionKey: str(exc)})
            complete(error)

    _types = CoderBoxDragSource, CoderBoxFilePromise
    return _types


def start_drag(window, done, *, paths=(), alias="", items=()):
    if not paths:
        _validate(items)
    appkit, foundation, _ = _cocoa()

    def begin():
        from webview.platforms.cocoa import BrowserView

        if not appkit.NSEvent.pressedMouseButtons() & 1:
            return False
        browser = BrowserView.instances.get(window.uid)
        if not browser or not browser.window:
            return False
        native = browser.window
        view = browser.webview
        local_point = native.mouseLocationOutsideOfEventStream()
        event = appkit.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
            appkit.NSEventTypeLeftMouseDragged, local_point, 0, foundation.NSProcessInfo.processInfo().systemUptime(),
            native.windowNumber(), None, 0, 1, 1.0)
        if event is None:
            return False
        drag_type, promise_type = _drag_types(appkit, foundation)
        source = drag_type.alloc().init()
        source.promises = []
        writers = [foundation.NSURL.fileURLWithPath_(os.path.abspath(path)) for path in paths]
        if items:
            queue = foundation.NSOperationQueue.alloc().init()
            queue.setMaxConcurrentOperationCount_(2)
            for item in items:
                delegate = promise_type.alloc().init()
                delegate.alias, delegate.item, delegate.queue = alias, item, queue
                file_type = "public.folder" if item["dir"] else "public.data"
                provider = appkit.NSFilePromiseProvider.alloc().initWithFileType_delegate_(file_type, delegate)
                # userInfo is retained by the provider after the drag session finishes.
                provider.setUserInfo_(delegate)
                source.promises.append(delegate)
                writers.append(provider)
        x, y = view.convertPoint_fromView_(local_point, None)
        drag_items = []
        for writer, name in zip(writers, [os.path.basename(path) for path in paths] or [item["name"] for item in items]):
            drag = appkit.NSDraggingItem.alloc().initWithPasteboardWriter_(writer)
            icon = appkit.NSWorkspace.sharedWorkspace().iconForFileType_(os.path.splitext(name)[1][1:] or "public.data")
            drag.setDraggingFrame_contents_(((x - 18, y - 18), (36, 36)), icon)
            drag_items.append(drag)

        def finish():
            browser._coderbox_drag_source = None
            done()

        source.done = finish
        browser._coderbox_drag_source = source
        try:
            if view.beginDraggingSessionWithItems_event_source_(drag_items, event, source):
                return True
        except Exception:
            browser._coderbox_drag_source = None
            raise
        browser._coderbox_drag_source = None
        return False

    return _on_main(begin)
