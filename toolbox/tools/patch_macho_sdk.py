#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""原地无损升级 Mach-O 主可执行文件的 LC_BUILD_VERSION.sdk 版本号。

背景：
  PyInstaller 打包 macOS .app 时会按 Python.framework 的构建 SDK（通常为 macOS 15.x）重写
  主可执行文件的 LC_BUILD_VERSION.sdk 字段。macOS 26 (Tahoe) / macOS 27 WindowServer
  检测到可执行文件 sdk < 26.0 时，会强制开启旧版兼容模式（扁平哑光红绿灯、旧版小窗口圆角等）。

实现说明：
  仅原地覆写 LC_BUILD_VERSION load command 中 4 字节的 sdk 字段（uint32），
  文件总字节数及所有段/节与 PyInstaller 尾部 PKG archive 偏移 1 字节不变。
  修改后须重新执行 codesign 签名。
"""
import argparse
import os
import struct
import sys

MH_MAGIC_64 = 0xFEEDFACF
MH_CIGAM_64 = 0xCFFAEDFE
FAT_MAGIC = 0xCAFEBABE
FAT_CIGAM = 0xBEBAFECA
FAT_MAGIC_64 = 0xCAFEBABF
FAT_CIGAM_64 = 0xBFBAFECA

LC_BUILD_VERSION = 0x32
LC_VERSION_MIN_MACOSX = 0x24          # 旧格式：PyInstaller 的 Intel 引导程序用的是这个
PLATFORM_MACOS = 1


def parse_version(text: str) -> int:
    parts = [int(p) for p in text.strip().split(".")]
    if not (1 <= len(parts) <= 3) or any(p < 0 or p > 255 for p in parts):
        raise ValueError(f"非法 SDK 版本号: {text!r}")
    major = parts[0]
    minor = parts[1] if len(parts) > 1 else 0
    patch = parts[2] if len(parts) > 2 else 0
    return (major << 16) | (minor << 8) | patch


def fmt_version(val: int) -> str:
    major = (val >> 16) & 0xFFFF
    minor = (val >> 8) & 0xFF
    patch = val & 0xFF
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


def iter_macho_slices(buf: bytearray):
    if len(buf) < 32:
        raise ValueError("文件太小，不是有效的 Mach-O")
    magic_be = struct.unpack_from(">I", buf, 0)[0]
    if magic_be in (FAT_MAGIC, FAT_MAGIC_64):
        nfat = struct.unpack_from(">I", buf, 4)[0]
        off = 8
        for _ in range(nfat):
            if magic_be == FAT_MAGIC:
                _, _, slice_off, slice_size, _ = struct.unpack_from(">IIIII", buf, off)
                off += 20
            else:
                _, _, slice_off, slice_size, _, _ = struct.unpack_from(">IIQQII", buf, off)
                off += 32
            yield slice_off, slice_size
        return
    yield 0, len(buf)


def patch_slice(buf: bytearray, slice_off: int, slice_size: int, target_sdk: int, only_upgrade: bool) -> list[tuple[str, str]]:
    magic_le = struct.unpack_from("<I", buf, slice_off)[0]
    if magic_le == MH_MAGIC_64:
        endian = "<"
    elif magic_le == MH_CIGAM_64:
        endian = ">"
    else:
        raise ValueError(f"不支持的 Mach-O magic: 0x{magic_le:08x} (offset {slice_off})")

    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from(f"{endian}IIIIIIII", buf, slice_off)
    cmd_off = slice_off + 32
    cmd_end = min(slice_off + slice_size, cmd_off + sizeofcmds)
    changes: list[tuple[str, str]] = []

    for _ in range(ncmds):
        if cmd_off + 8 > cmd_end:
            break
        cmd, cmdsize = struct.unpack_from(f"{endian}II", buf, cmd_off)
        if cmdsize < 8 or cmd_off + cmdsize > cmd_end:
            break
        sdk_off = 0
        if cmd == LC_BUILD_VERSION and cmdsize >= 24:
            if struct.unpack_from(f"{endian}I", buf, cmd_off + 8)[0] == PLATFORM_MACOS:
                sdk_off = cmd_off + 16
        elif cmd == LC_VERSION_MIN_MACOSX and cmdsize >= 16:
            sdk_off = cmd_off + 12
        if sdk_off:
            old_sdk = struct.unpack_from(f"{endian}I", buf, sdk_off)[0]
            if only_upgrade and old_sdk >= target_sdk:
                changes.append((fmt_version(old_sdk), fmt_version(old_sdk)))
            else:
                struct.pack_into(f"{endian}I", buf, sdk_off, target_sdk)
                changes.append((fmt_version(old_sdk), fmt_version(target_sdk)))
        cmd_off += cmdsize
    return changes


def patch_file(path: str, sdk_str: str = "26.0", only_upgrade: bool = True) -> list[tuple[str, str]]:
    target_sdk = parse_version(sdk_str)
    with open(path, "rb") as f:
        orig = f.read()
    buf = bytearray(orig)
    all_changes: list[tuple[str, str]] = []
    for s_off, s_size in iter_macho_slices(buf):
        all_changes.extend(patch_slice(buf, s_off, s_size, target_sdk, only_upgrade))
    if not all_changes:
        raise RuntimeError(f"{path} 里没有 macOS 的 SDK 标记（LC_BUILD_VERSION / LC_VERSION_MIN_MACOSX）")
    if bytes(buf) != orig:
        assert len(buf) == len(orig), "原地补丁不应改变文件长度"
        with open(path, "r+b") as f:
            f.seek(0)
            f.write(buf)
            f.flush()
            os.fsync(f.fileno())
    return all_changes


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="原地升级 Mach-O LC_BUILD_VERSION.sdk 以启用 macOS 26+ 原生 Liquid Glass 窗体外观")
    ap.add_argument("binary", help="目标 Mach-O 可执行文件路径")
    ap.add_argument("--sdk", default="26.0", help="目标 SDK 版本号（默认 26.0）")
    ap.add_argument("--force", action="store_true", help="即使当前 sdk >= 目标版本也强制覆写")
    args = ap.parse_args(argv)
    changes = patch_file(args.binary, sdk_str=args.sdk, only_upgrade=not args.force)
    summary = ", ".join(f"{old} -> {new}" for old, new in changes)
    print(f"Mach-O SDK patch ({args.binary}): {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
