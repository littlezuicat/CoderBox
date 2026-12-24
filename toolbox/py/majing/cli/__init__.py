# -*- coding: utf-8 -*-
"""内部提权入口（仅用于 Windows 防火墙放行；内置 coderland 命令行工具已取消）。"""
import sys


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 3 and args[0] == "self" and args[1] == "firewall":
        from majing import firewall
        try:
            firewall.add(args[2:])
            return 0
        except Exception:                                    # noqa: BLE001
            return 1
    sys.stderr.write("码境工具箱已取消内置命令行工具。\n")
    return 1
