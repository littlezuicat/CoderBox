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


def copy_remote(alias, items):
    _validate(items)
    appkit, foundation, _ = _cocoa()
    root = Path.home() / "Library/Caches/MajingToolbox/FinderClipboard"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Finder reads the files after Cmd+V. Keep past copies available for seven days.
    for entry in root.iterdir():
        if entry.name.startswith("copy-") and entry.is_dir() and time.time() - entry.stat().st_mtime > 7 * 86400:
            shutil.rmtree(entry, ignore_errors=True)
    stage = Path(tempfile.mkdtemp(prefix="copy-", dir=root))
    try:
        paths = []
        for i, item in enumerate(items):
            folder = stage / str(i)
            folder.mkdir()
            result = sshhosts.download(alias, [item], str(folder), lambda _: None, lambda: False)
            if not result.get("ok"):
                raise OSError(result.get("error") or "下载失败。")
            paths.append(str(folder / item["name"]))

        def publish():
            pb = appkit.NSPasteboard.generalPasteboard()
            pb.clearContents()
            return pb.writeObjects_([foundation.NSURL.fileURLWithPath_(path) for path in paths])

        if not _on_main(publish):
            raise OSError("写入 Finder 剪贴板失败。")
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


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
