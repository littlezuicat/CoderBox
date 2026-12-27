# -*- coding: utf-8 -*-
"""Linux 版省内存：让 Python 主进程少占一些。别的系统什么也不做。要赶在 requests、paramiko 导入之前调 setup()。

不能在这里写新的 import 语句（打包清单按源码扫出来的，多一个名字运行时 id 就变，所有人要重下整包），所以用 __import__。
"""
import ctypes
import sys
import threading
import time

M_MMAP_THRESHOLD, M_ARENA_MAX = -3, -8                  # glibc 的 mallopt 参数号


def setup():
    if not sys.platform.startswith("linux"):
        return
    _defer_invoke()
    _defer_chardet()
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.mallopt(M_ARENA_MAX, 2)                    # 默认每个线程可能各占一块内存池，几十个线程攒下来不少
        libc.mallopt(M_MMAP_THRESHOLD, 128 * 1024)      # 固定住：大块内存（传文件、读大图）用完直接还给系统
    except (OSError, AttributeError):
        return
    threading.Thread(target=_trim_loop, args=(libc,), daemon=True, name="mem-trim").start()


def _trim_loop(libc):
    """已经释放、但还攥在进程手里的内存，隔一阵还给系统。"""
    time.sleep(60)
    while True:
        libc.malloc_trim(0)
        time.sleep(300)


def _stand_in(name, **attrs):
    """在 sys.modules 里放一个占位模块：别人 import 到的是它，真正用到某样东西时才载入本尊。没装这个库就不放。"""
    if name in sys.modules:
        return
    try:
        if __import__("importlib.util", fromlist=["util"]).find_spec(name) is None:
            return
    except Exception:                                   # noqa: BLE001
        return
    stub = type(sys)(name)

    def load(attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if sys.modules.get(name) is stub:
            del sys.modules[name]
        return getattr(__import__(name), attr)

    stub.__dict__.update(attrs, __getattr__=load)
    sys.modules[name] = stub


def _defer_invoke():
    """paramiko 一导入就带上 invoke（连带几十个模块），只有 ssh 配置里写了 Match exec 才用得到。"""
    _stand_in("invoke")


def _defer_chardet():
    """requests 一导入就带上 chardet 的全部语言模型，只有猜网页编码时用得到（我们只读 JSON 和二进制）。"""
    _stand_in("chardet", __version__="5.2.0")             # requests 只检查版本在不在它认的范围里
