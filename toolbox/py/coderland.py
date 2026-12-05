# -*- coding: utf-8 -*-
"""源码里直接跑命令行：python py\\coderland.py <命令> ...（安装版用 coderland.exe，见 majing/cli/setup.py）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from majing.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
