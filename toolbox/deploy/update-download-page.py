#!/usr/bin/env python3
"""Add the released Apple Silicon and Intel downloads to the toolbox homepage."""
import argparse
import os
from pathlib import Path
import re
import shutil
import tempfile

RELEASE = "https://github.com/littlezuicat/CoderBox/releases/download"
MARKER = r"    <!-- macOS downloads -->.*?    <!-- /macOS downloads -->\n"


def update(page, version):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("版本号无效")
    base = "%s/v%s/CoderBox-%s-macos-" % (RELEASE, version, version)
    block = f"""    <!-- macOS downloads -->
    <div class="get-body" style="grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:center;gap:.6rem">
      <span class="get-meta">macOS · v{version}</span>
      <a class="btn" href="{base}arm64.dmg"><span class="zh">Apple 芯片</span><span class="en">Apple Silicon</span></a>
      <a class="btn" href="{base}x86_64.dmg">Intel</a>
    </div>
    <!-- /macOS downloads -->
"""
    original = page.read_text(encoding="utf-8")
    current = re.sub(MARKER, "", original, count=1, flags=re.S)
    anchor = re.compile(r'^    <a class="btn" id="tb-dl"[^\n]*</a>\n', re.M)
    current, count = anchor.subn(lambda match: match[0] + block, current, count=1)
    if count != 1:
        raise ValueError("下载页面缺少 Windows 下载入口")
    if current == original:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=page.parent, encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        out.write(current)
    try:
        shutil.copymode(page, tmp)
        os.replace(tmp, page)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    update(args.page, args.version)
