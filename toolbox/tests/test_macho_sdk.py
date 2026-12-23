# -*- coding: utf-8 -*-
"""Mac 打包时改 SDK 标记：苹果芯片版用新格式，Intel 版用旧格式，两种都要改到，别的字节不能动。"""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import patch_macho_sdk as m                                  # noqa: E402

V = lambda a, b=0: a << 16 | b << 8                          # noqa: E731
OTHER = struct.pack("<IIII", 0x1B, 16, 7, 7)                 # 一条不相干的命令，不能动
NEW = lambda sdk: struct.pack("<IIIIII", 0x32, 24, 1, V(11), sdk, 0)      # noqa: E731
OLD = lambda sdk: struct.pack("<IIII", 0x24, 16, V(10, 13), sdk)          # noqa: E731


def run(cmd, sdk="26.0"):
    head = struct.pack("<IIIIIIII", m.MH_MAGIC_64, 0x01000007, 3, 2, 2, len(OTHER + cmd), 0, 0)
    fd, p = tempfile.mkstemp()
    os.write(fd, head + OTHER + cmd + b"tail" * 8)
    os.close(fd)
    try:
        got = m.patch_file(p, sdk)
        return got, open(p, "rb").read() == head + OTHER + CMD(V(26)) + b"tail" * 8
    finally:
        os.remove(p)


for CMD, name in ((NEW, "新格式"), (OLD, "旧格式")):
    assert run(CMD(V(12, 1))) == ([("12.1", "26.0")], True), name
    assert run(CMD(V(26))) == ([("26.0", "26.0")], True), name + "：已经够新就不动"
try:
    run(struct.pack("<IIII", 0x2A, 16, 0, 0))
    raise SystemExit("没有标记时应该报错")
except RuntimeError:
    pass
print("ok")
