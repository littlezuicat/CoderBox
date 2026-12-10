#!/usr/bin/env python3
"""Add the released Apple Silicon and Intel downloads to the toolbox homepage."""
import argparse
import json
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


def manifest(release, version):
    if release["tag_name"] != "v" + version or release.get("draft"):
        raise ValueError("版本号与已发布的 GitHub Release 不一致")
    items = {item["name"]: item for item in release["assets"] if item["state"] == "uploaded"}
    assets = {}
    for arch in ("arm64", "x86_64"):
        name = "CoderBox-%s-macos-%s.dmg" % (version, arch)
        item = items[name]
        digest = (item.get("digest") or "").removeprefix("sha256:")
        size = int(item["size"])
        if not re.fullmatch("[0-9a-f]{64}", digest) or size < 10_000_000:
            raise ValueError("安装包缺少 SHA-256 或文件过小：" + name)
        assets[arch] = {"size": size, "sha256": digest}
    return {"version": version, "assets": assets}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    parser.add_argument("version")
    parser.add_argument("--release-metadata", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if bool(args.release_metadata) != bool(args.manifest):
        parser.error("--release-metadata 和 --manifest 需一起使用")
    if args.release_metadata:
        release = json.loads(args.release_metadata.read_text(encoding="utf-8"))
        data = manifest(release, args.version)
        args.manifest.write_text(json.dumps(data) + "\\n", encoding="utf-8")
    update(args.page, args.version)
