# -*- coding: utf-8 -*-
"""被控端右下角悬浮控制栏（类 ToDesk / 向日葵）。
· Windows：由自编译核心 majing_rdesk_core.exe --hud-serve 画（rdesk_core/src/hud.rs，和远控代理共用同一份），
  本模块只负责启动它、经标准输入发「显示/更新/关闭」、从标准输出收「断开」。
· macOS：osascript JXA 原生悬浮栏；Linux：GTK/Cairo 脚本（下方 MAC_HUD_SCRIPT / LINUX_HUD_SCRIPT）。
· 另提供头像工具：build_circle_rgb（主控把头像做成 128px 圆形 RGB 发给被控端）、rgb_to_bmp_bytes 等。
"""
import base64
import ctypes
import io
import json
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.request

_LOCK = threading.Lock()
_HUD = None


_BRAND_PNG_CACHE = {}


def load_brand_logo_png(name="brand_logo_dark.png"):
    """读取内置的码境品牌 LOGO PNG 字节（来自 zuicat.cn，360×80 透明底）。
    Mac/Linux 浮窗用；Windows 浮窗由核心程序按矢量路径直接画（rdesk_core/src/brand_vec.rs）。"""
    if name in _BRAND_PNG_CACHE:
        return _BRAND_PNG_CACHE[name]
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, "..", "assets", name)]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "majing", "assets", name))
    data = b""
    for p in cands:
        ap = os.path.abspath(p)
        if os.path.isfile(ap):
            try:
                data = open(ap, "rb").read()
                break
            except OSError:
                pass
    _BRAND_PNG_CACHE[name] = data
    return data


def brand_logo_png_b64():
    raw = load_brand_logo_png()
    return base64.b64encode(raw).decode("ascii") if raw else ""


_SS = 4                    # 抗锯齿形状的超采样倍数（画 4 倍大再 BOX 缩小）


def _pil():
    from PIL import Image, ImageDraw
    return Image, ImageDraw


def _resample(name):
    Image, _ = _pil()
    return getattr(getattr(Image, "Resampling", Image), name)


def _aa_circle_mask(d, inset=0.0):
    """直径 d 像素的抗锯齿圆形蒙版（L 模式）；inset 为向内收的像素数（可为小数）。"""
    Image, ImageDraw = _pil()
    big = Image.new("L", (d * _SS, d * _SS), 0)
    i = inset * _SS
    ImageDraw.Draw(big).ellipse((i, i, d * _SS - 1 - i, d * _SS - 1 - i), fill=255)
    return big.resize((d, d), _resample("BOX"))


def _avatar_square(img_bytes, size=0, bg_rgb=(0x1E, 0x22, 0x30)):
    """头像图片居中裁成正方形、透明部分垫上浮窗底色，返回 PIL RGB 图（size=0 保持原分辨率，最大 256）。"""
    try:
        Image, _ = _pil()
        im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        w, h = im.size
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        im = im.crop((left, top, left + side, top + side))
        tgt = size or min(side, 256)
        if im.size != (tgt, tgt):
            im = im.resize((tgt, tgt), _resample("LANCZOS"))
        bg = Image.new("RGBA", (tgt, tgt), (bg_rgb[0], bg_rgb[1], bg_rgb[2], 255))
        bg.alpha_composite(im)
        return bg.convert("RGB")
    except Exception:                                        # noqa: BLE001
        return None


AVATAR_SEND_SIZE = 128     # 主控随 /prep 发给被控端的头像边长（足够 44 DIP × 250% 缩放下采样，base64 约 64 KB）


def build_circle_rgb(img_bytes, size=AVATAR_SEND_SIZE, bg_rgb=(0x1E, 0x22, 0x30)):
    """把头像图片居中裁成正方形并用 4 倍超采样的圆形蒙版混合到浮窗底色，返回 top-down RGB24 字节（供本机与远端轻量代理离线绘制）。"""
    sq = _avatar_square(img_bytes, size, bg_rgb)
    if sq is None:
        return None
    try:
        Image, _ = _pil()
        out = Image.new("RGB", (size, size), bg_rgb)
        out.paste(sq, (0, 0), _aa_circle_mask(size))
        return out.tobytes()
    except Exception:                                        # noqa: BLE001
        return None


def fetch_avatar_bytes(url):
    return _fetch_avatar_bytes(url)


def _fetch_avatar_bytes(url):
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(str(url), headers={"User-Agent": "MajingToolbox-HUD/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                data = resp.read(512 * 1024)
                return data if data else None
    except Exception:                                        # noqa: BLE001
        return None
    return None


def rgb_to_bmp_bytes(rgb_bytes, size):
    """将 top-down RGB24 字节打包为标准 24-bit BMP（纯 struct，供 macOS NSImage 零依赖离线加载圆形头像）。"""
    if not rgb_bytes or not size or len(rgb_bytes) < size * size * 3:
        return b""
    row_raw = size * 3
    pad = (4 - (row_raw % 4)) % 4
    stride = row_raw + pad
    img_size = stride * size
    out = bytearray(54 + img_size)
    # BITMAPFILEHEADER (14 bytes) + BITMAPINFOHEADER (40 bytes, negative height = top-down)
    struct.pack_into("<2sIHHI", out, 0, b"BM", 54 + img_size, 0, 0, 54)
    struct.pack_into("<IiiHHIIiiII", out, 14, 40, size, -size, 1, 24, 0, img_size, 2835, 2835, 0, 0)
    pos = 54
    for y in range(size):
        src_off = y * row_raw
        for x in range(size):
            i = src_off + x * 3
            out[pos] = rgb_bytes[i + 2]
            out[pos + 1] = rgb_bytes[i + 1]
            out[pos + 2] = rgb_bytes[i]
            pos += 3
        pos += pad
    return bytes(out)


MAC_HUD_VER = "3"

# 自包含 macOS 原生 Cocoa/AppKit 悬浮控制栏（osascript -l JavaScript / JXA）：
# 1) 零编译、零 PyObjC、零额外依赖，原生兼容 Apple Silicon (arm64) 与 Intel (x86_64)；
# 2) 通过 NSRunningApplication.hide() 实时隐藏 RustDesk 原生 --cm 弹窗（无需辅助功能权限）；
# 3) 在主屏右下角绘制与 Windows/Linux 1:1 一致的深色圆角 NSPanel 控制条（码境官网品牌 LOGO+工具箱+zuicat.cn、主控圆形头像、绿点、用户名、实时计时、断开、贴边小耳朵收回与拖动）。
MAC_HUD_SCRIPT = r'''// MAJING_MAC_HUD_VER=3
ObjC.import('Cocoa');
ObjC.import('Foundation');

(function () {
  var fm = $.NSFileManager.defaultManager;
  var home = ObjC.unwrap($.NSHomeDirectory());
  var cacheDir = home + '/.cache';
  var pidFile = cacheDir + '/majing_rdesk_hud.pid';
  var infoFile = cacheDir + '/majing_rdesk_hud.json';
  var bmpFile = cacheDir + '/majing_rdesk_hud.bmp';
  var brandFile = cacheDir + '/majing_rdesk_brand.png';
  fm.createDirectoryAtPathWithIntermediateDirectoriesAttributesError($(cacheDir), true, null, null);

  function runCmd(bin, args) {
    try {
      var task = $.NSTask.alloc.init;
      task.setLaunchPath($(bin));
      var arr = $.NSMutableArray.array;
      for (var i = 0; i < args.length; i++) arr.addObject($(String(args[i])));
      task.setArguments(arr);
      var pipe = $.NSPipe.pipe;
      task.setStandardOutput(pipe);
      task.setStandardError($.NSPipe.pipe);
      task.launch;
      var data = pipe.fileHandleForReading.readDataToEndOfFile;
      task.waitUntilExit;
      var str = $.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding);
      return str && !str.isNil() ? ObjC.unwrap(str) : '';
    } catch (e) {
      return '';
    }
  }

  // 单实例：停掉旧进程后写入当前 PID
  var myPid = $.NSProcessInfo.processInfo.processIdentifier;
  try {
    var oldStr = $.NSString.stringWithContentsOfFileEncodingError($(pidFile), $.NSUTF8StringEncoding, null);
    if (oldStr && !oldStr.isNil()) {
      var oldPid = parseInt(ObjC.unwrap(oldStr).trim(), 10);
      if (oldPid > 0 && oldPid !== myPid) {
        runCmd('/bin/kill', ['-TERM', String(oldPid)]);
        $.NSThread.sleepForTimeInterval(0.15);
      }
    }
  } catch (e) {}
  $(String(myPid)).writeToFileAtomicallyEncodingError($(pidFile), true, $.NSUTF8StringEncoding, null);

  function nsColor(r, g, b, a) {
    return $.NSColor.colorWithSRGBRedGreenBlueAlpha(r / 255.0, g / 255.0, b / 255.0, a);
  }

  function makeAttrTitle(text, fontSize, bold, r, g, b) {
    var dict = $.NSMutableDictionary.dictionary;
    var font = bold ? $.NSFont.boldSystemFontOfSize(fontSize) : $.NSFont.systemFontOfSize(fontSize);
    var para = $.NSMutableParagraphStyle.alloc.init;
    para.setAlignment($.NSTextAlignmentCenter);
    dict.setObjectForKey(font, $.NSFontAttributeName);
    dict.setObjectForKey(nsColor(r, g, b, 1.0), $.NSForegroundColorAttributeName);
    dict.setObjectForKey(para, $.NSParagraphStyleAttributeName);
    return $.NSAttributedString.alloc.initWithStringAttributes($(text), dict);
  }

  function findRustDeskPids(flag) {
    var out = runCmd('/bin/ps', ['-axo', 'pid=,command=']);
    var res = [];
    if (!out) return res;
    var lines = out.split('\n');
    for (var i = 0; i < lines.length; i++) {
      var ln = lines[i].trim();
      if (!ln) continue;
      var sp = ln.indexOf(' ');
      if (sp <= 0) continue;
      var pid = parseInt(ln.slice(0, sp), 10);
      var cmd = ln.slice(sp + 1).toLowerCase();
      if (!pid || cmd.indexOf('rustdesk') < 0) continue;
      if (cmd.indexOf(flag) < 0) continue;
      if (flag === '--cm' && cmd.indexOf('--tray') >= 0) continue;
      res.push(pid);
    }
    return res;
  }

  function hideCmPids(pids) {
    for (var i = 0; i < pids.length; i++) {
      try {
        var ra = $.NSRunningApplication.runningApplicationWithProcessIdentifier(pids[i]);
        if (ra && !ra.isNil()) {
          if (!ra.isHidden) ra.hide;
        }
      } catch (e) {}
    }
  }

  var app = $.NSApplication.sharedApplication;
  app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);

  var W_EXP = 396, H_EXP = 106, W_COL = 64, H_COL = 62;
  var state = {
    username: '码境用户',
    rpcPort: 0,
    rpcToken: '',
    infoMtime: 0,
    collapsed: false,
    shown: false,
    startTs: Date.now(),
    lastActiveTs: Date.now(),
    cmFirstSeenTs: 0,
    cmEndedSince: 0,
    lastKilledLogSig: '',
    yPos: null
  };

  function cmLogEnded(cmStartMs) {
    var cands = [
      home + '/.local/share/MajingToolbox/rustdesk_home/Library/Logs/RustDesk/cm/rustdesk_rCURRENT.log',
      home + '/Library/Logs/RustDesk/cm/rustdesk_rCURRENT.log'
    ];
    for (var i = 0; i < cands.length; i++) {
      var p = cands[i];
      if (!fm.fileExistsAtPath($(p))) continue;
      try {
        var attrs = fm.attributesOfItemAtPathError($(p), null);
        if (!attrs || attrs.isNil()) continue;
        var mod = attrs.objectForKey($.NSFileModificationDate);
        var mt = mod ? mod.timeIntervalSince1970 : 0;
        var sz = Number(attrs.objectForKey($.NSFileSize) || 0);
        var sig = p + '|' + mt.toFixed(3) + '|' + sz;
        if (sig === state.lastKilledLogSig) continue;
        if (cmStartMs > 0 && mt * 1000 < cmStartMs - 1500) continue;
        var txtObj = $.NSString.stringWithContentsOfFileEncodingError($(p), $.NSUTF8StringEncoding, null);
        if (!txtObj || txtObj.isNil()) continue;
        var txt = ObjC.unwrap(txtObj);
        var b = (txt.match(/ipc task begin/g) || []).length;
        var e = (txt.match(/ipc task end/g) || []).length;
        if (b > 0 && e >= b) return sig;
      } catch (err) {}
    }
    return '';
  }

  var style = $.NSWindowStyleMaskBorderless | $.NSWindowStyleMaskNonactivatingPanel;
  var panel = $.NSPanel.alloc.initWithContentRectStyleMaskBackingDefer(
    $.NSMakeRect(0, 0, W_EXP, H_EXP),
    style,
    $.NSBackingStoreBuffered,
    false
  );
  panel.setLevel($.NSStatusWindowLevel);
  panel.setCollectionBehavior(
    $.NSWindowCollectionBehaviorCanJoinAllSpaces |
    $.NSWindowCollectionBehaviorStationary |
    $.NSWindowCollectionBehaviorFullScreenAuxiliary
  );
  panel.setOpaque(false);
  panel.setBackgroundColor($.NSColor.clearColor);
  panel.setHasShadow(true);
  panel.setHidesOnDeactivate(false);
  panel.setMovableByWindowBackground(true);

  var root = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, W_EXP, H_EXP));
  root.setWantsLayer(true);
  root.layer.setBackgroundColor(nsColor(0x1E, 0x22, 0x30, 0.96).CGColor);
  root.layer.setBorderColor(nsColor(0x34, 0x3A, 0x4F, 1.0).CGColor);
  root.layer.setBorderWidth(1.0);
  root.layer.setCornerRadius(18.0);
  root.layer.setMasksToBounds(true);
  panel.setContentView(root);

  // 展开态子视图（顶部 34px 品牌栏 + 下半区 71px 主控栏）
  var expView = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, W_EXP, H_EXP));
  root.addSubview(expView);

  var hdrView = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 72, W_EXP, 34));
  hdrView.setWantsLayer(true);
  hdrView.layer.setBackgroundColor(nsColor(0x25, 0x2B, 0x3D, 1.0).CGColor);
  expView.addSubview(hdrView);

  var hdrDiv = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 71, W_EXP, 1));
  hdrDiv.setWantsLayer(true);
  hdrDiv.layer.setBackgroundColor(nsColor(0x34, 0x3A, 0x4F, 1.0).CGColor);
  expView.addSubview(hdrDiv);

  var brandImg = $.NSImageView.alloc.initWithFrame($.NSMakeRect(14, 7, 90, 20));
  brandImg.setImageScaling($.NSImageScaleProportionallyUpOrDown);
  brandImg.setHidden(true);
  hdrView.addSubview(brandImg);

  var brandLbl = $.NSTextField.labelWithString($('码境工具箱'));
  brandLbl.setFrame($.NSMakeRect(14, 7, 150, 20));
  brandLbl.setFont($.NSFont.systemFontOfSizeWeight(13.0, $.NSFontWeightSemibold));
  brandLbl.setTextColor(nsColor(0xCB, 0xD5, 0xE1, 1.0));
  hdrView.addSubview(brandLbl);

  var domainLbl = $.NSTextField.labelWithString($('zuicat.cn'));
  domainLbl.setFrame($.NSMakeRect(W_EXP - 106, 8, 92, 18));
  domainLbl.setAlignment($.NSTextAlignmentRight);
  domainLbl.setFont($.NSFont.systemFontOfSize(11.5));
  domainLbl.setTextColor(nsColor(0x64, 0x74, 0x8B, 1.0));
  hdrView.addSubview(domainLbl);

  var avBg = $.NSView.alloc.initWithFrame($.NSMakeRect(14, 14, 44, 44));
  avBg.setWantsLayer(true);
  avBg.layer.setBackgroundColor(nsColor(0x00, 0x7A, 0xFF, 1.0).CGColor);
  avBg.layer.setCornerRadius(22.0);
  avBg.layer.setMasksToBounds(true);
  expView.addSubview(avBg);

  var avInit = $.NSTextField.labelWithString($('M'));
  avInit.setFrame($.NSMakeRect(0, 9, 44, 26));
  avInit.setAlignment($.NSTextAlignmentCenter);
  avInit.setFont($.NSFont.boldSystemFontOfSize(20.0));
  avInit.setTextColor(nsColor(255, 255, 255, 1.0));
  avBg.addSubview(avInit);

  var avImg = $.NSImageView.alloc.initWithFrame($.NSMakeRect(0, 0, 44, 44));
  avImg.setImageScaling($.NSImageScaleProportionallyUpOrDown);
  avImg.setHidden(true);
  avBg.addSubview(avImg);

  var dotExp = $.NSView.alloc.initWithFrame($.NSMakeRect(47, 13, 12, 12));
  dotExp.setWantsLayer(true);
  dotExp.layer.setBackgroundColor(nsColor(0x22, 0xC5, 0x5E, 1.0).CGColor);
  dotExp.layer.setBorderColor(nsColor(0x1E, 0x22, 0x30, 1.0).CGColor);
  dotExp.layer.setBorderWidth(2.0);
  dotExp.layer.setCornerRadius(6.0);
  expView.addSubview(dotExp);

  var nameLbl = $.NSTextField.labelWithString($(state.username));
  nameLbl.setFrame($.NSMakeRect(71, 36, 191, 24));
  nameLbl.setFont($.NSFont.boldSystemFontOfSize(17.0));
  nameLbl.setTextColor(nsColor(255, 255, 255, 1.0));
  nameLbl.setLineBreakMode($.NSLineBreakByTruncatingTail);
  expView.addSubview(nameLbl);

  var subLbl = $.NSTextField.labelWithString($('正在远控 · 00:00'));
  subLbl.setFrame($.NSMakeRect(71, 14, 191, 20));
  subLbl.setFont($.NSFont.monospacedDigitSystemFontOfSizeWeight(13.5, $.NSFontWeightRegular));
  subLbl.setTextColor(nsColor(0x94, 0xA3, 0xB8, 1.0));
  expView.addSubview(subLbl);

  var discBtn = $.NSButton.alloc.initWithFrame($.NSMakeRect(272, 17, 68, 38));
  discBtn.setBordered(false);
  discBtn.setWantsLayer(true);
  discBtn.layer.setBackgroundColor(nsColor(0xEF, 0x44, 0x44, 1.0).CGColor);
  discBtn.layer.setCornerRadius(10.0);
  discBtn.setAttributedTitle(makeAttrTitle('断开', 15.0, true, 255, 255, 255));
  expView.addSubview(discBtn);

  var foldBtn = $.NSButton.alloc.initWithFrame($.NSMakeRect(348, 17, 34, 38));
  foldBtn.setBordered(false);
  foldBtn.setWantsLayer(true);
  foldBtn.layer.setBackgroundColor(nsColor(0x33, 0x41, 0x55, 1.0).CGColor);
  foldBtn.layer.setCornerRadius(10.0);
  foldBtn.setAttributedTitle(makeAttrTitle('›', 20.0, true, 255, 255, 255));
  expView.addSubview(foldBtn);

  // 贴边收回小耳朵子视图
  var colView = $.NSView.alloc.initWithFrame($.NSMakeRect(0, 0, W_COL, H_COL));
  colView.setHidden(true);
  root.addSubview(colView);

  var earArrow = $.NSTextField.labelWithString($('‹'));
  earArrow.setFrame($.NSMakeRect(5, 17, 18, 28));
  earArrow.setAlignment($.NSTextAlignmentCenter);
  earArrow.setFont($.NSFont.boldSystemFontOfSize(20.0));
  earArrow.setTextColor(nsColor(0x94, 0xA3, 0xB8, 1.0));
  colView.addSubview(earArrow);

  var colAvBg = $.NSView.alloc.initWithFrame($.NSMakeRect(24, 15, 32, 32));
  colAvBg.setWantsLayer(true);
  colAvBg.layer.setBackgroundColor(nsColor(0x00, 0x7A, 0xFF, 1.0).CGColor);
  colAvBg.layer.setCornerRadius(16.0);
  colAvBg.layer.setMasksToBounds(true);
  colView.addSubview(colAvBg);

  var colAvInit = $.NSTextField.labelWithString($('M'));
  colAvInit.setFrame($.NSMakeRect(0, 6, 32, 20));
  colAvInit.setAlignment($.NSTextAlignmentCenter);
  colAvInit.setFont($.NSFont.boldSystemFontOfSize(15.0));
  colAvInit.setTextColor(nsColor(255, 255, 255, 1.0));
  colAvBg.addSubview(colAvInit);

  var colAvImg = $.NSImageView.alloc.initWithFrame($.NSMakeRect(0, 0, 32, 32));
  colAvImg.setImageScaling($.NSImageScaleProportionallyUpOrDown);
  colAvImg.setHidden(true);
  colAvBg.addSubview(colAvImg);

  var dotCol = $.NSView.alloc.initWithFrame($.NSMakeRect(46, 14, 10, 10));
  dotCol.setWantsLayer(true);
  dotCol.layer.setBackgroundColor(nsColor(0x22, 0xC5, 0x5E, 1.0).CGColor);
  dotCol.layer.setBorderColor(nsColor(0x1E, 0x22, 0x30, 1.0).CGColor);
  dotCol.layer.setBorderWidth(1.5);
  dotCol.layer.setCornerRadius(5.0);
  colView.addSubview(dotCol);

  var earBtn = $.NSButton.alloc.initWithFrame($.NSMakeRect(0, 0, W_COL, H_COL));
  earBtn.setBordered(false);
  earBtn.setTransparent(true);
  colView.addSubview(earBtn);

  function applyLayout() {
    var scr = $.NSScreen.mainScreen;
    var vf = scr ? scr.visibleFrame : $.NSMakeRect(0, 0, 1440, 900);
    var w = state.collapsed ? W_COL : W_EXP;
    var h = state.collapsed ? H_COL : H_EXP;
    if (state.yPos === null) {
      state.yPos = vf.origin.y + 24;
    } else {
      var curF = panel.frame;
      if (state.shown) state.yPos = curF.origin.y;
    }
    var minY = vf.origin.y + 12;
    var maxY = vf.origin.y + vf.size.height - h - 12;
    if (state.yPos < minY) state.yPos = minY;
    if (state.yPos > maxY) state.yPos = maxY;
    var x = state.collapsed ? (vf.origin.x + vf.size.width - w) : (vf.origin.x + vf.size.width - w - 20);
    panel.setFrameDisplay($.NSMakeRect(x, state.yPos, w, h), true);
    root.setFrame($.NSMakeRect(0, 0, w, h));
    root.layer.setCornerRadius(state.collapsed ? 31.0 : 18.0);
    expView.setHidden(state.collapsed);
    colView.setHidden(!state.collapsed);
  }

  function reloadInfo() {
    try {
      var attrs = fm.attributesOfItemAtPathError($(infoFile), null);
      if (!attrs || attrs.isNil()) return;
      var modDate = attrs.objectForKey($.NSFileModificationDate);
      var mt = modDate ? modDate.timeIntervalSince1970 : 0;
      if (mt === state.infoMtime) return;
      state.infoMtime = mt;
      var txt = $.NSString.stringWithContentsOfFileEncodingError($(infoFile), $.NSUTF8StringEncoding, null);
      if (!txt || txt.isNil()) return;
      var d = JSON.parse(ObjC.unwrap(txt));
      if (d.name) state.username = String(d.name);
      state.rpcPort = Number(d.rpc_port || 0);
      state.rpcToken = String(d.rpc_token || '');
      nameLbl.setStringValue($(state.username));
      var ch = (state.username.slice(0, 1) || 'M').toUpperCase();
      avInit.setStringValue($(ch));
      colAvInit.setStringValue($(ch));
      if (fm.fileExistsAtPath($(brandFile))) {
        var bimg = $.NSImage.alloc.initWithContentsOfFile($(brandFile));
        if (bimg && !bimg.isNil()) {
          brandImg.setImage(bimg);
          brandImg.setHidden(false);
          brandLbl.setStringValue($('工具箱'));
          brandLbl.setFrame($.NSMakeRect(110, 7, 100, 20));
        }
      }
      if (fm.fileExistsAtPath($(bmpFile))) {
        var img = $.NSImage.alloc.initWithContentsOfFile($(bmpFile));
        if (img && !img.isNil()) {
          avImg.setImage(img);
          avImg.setHidden(false);
          avInit.setHidden(true);
          colAvImg.setImage(img);
          colAvImg.setHidden(false);
          colAvInit.setHidden(true);
        }
      }
    } catch (e) {}
  }

  function updateTimerLabel() {
    var el = Math.max(0, Math.floor((Date.now() - state.startTs) / 1000));
    var mm = Math.floor(el / 60);
    var ss = el % 60;
    var hh = Math.floor(mm / 60);
    mm = mm % 60;
    var pad = function (n) { return n < 10 ? '0' + n : '' + n; };
    var ts = hh > 0 ? (hh + ':' + pad(mm) + ':' + pad(ss)) : (pad(mm) + ':' + pad(ss));
    subLbl.setStringValue($('正在远控 · ' + ts));
  }

  var tickCount = 0;
  ObjC.registerSubclass({
    name: 'MajingMacHudCtrl',
    methods: {
      'onTick:': {
        types: ['void', ['id']],
        implementation: function () {
          tickCount++;
          reloadInfo();
          var cmPids = findRustDeskPids('--cm');
          if (cmPids.length > 0) {
            hideCmPids(cmPids);
            if (!state.cmFirstSeenTs) state.cmFirstSeenTs = Date.now();
            var endSig = cmLogEnded(state.cmFirstSeenTs);
            if (endSig) {
              if (!state.cmEndedSince) {
                state.cmEndedSince = Date.now();
              } else if (Date.now() - state.cmEndedSince >= 400) {
                state.lastKilledLogSig = endSig;
                state.cmEndedSince = 0;
                state.cmFirstSeenTs = 0;
                for (var k = 0; k < cmPids.length; k++) {
                  runCmd('/bin/kill', ['-TERM', String(cmPids[k])]);
                }
                if (state.shown) {
                  state.shown = false;
                  panel.orderOut(null);
                }
                return;
              }
            } else {
              state.cmEndedSince = 0;
            }
            state.lastActiveTs = Date.now();
            if (!state.shown) {
              state.shown = true;
              state.collapsed = false;
              state.startTs = Date.now();
              updateTimerLabel();
              applyLayout();
              panel.orderFrontRegardless;
            } else if (tickCount % 4 === 0 && !state.collapsed) {
              updateTimerLabel();
            }
          } else {
            state.cmFirstSeenTs = 0;
            state.cmEndedSince = 0;
            if (state.shown) {
              state.shown = false;
              panel.orderOut(null);
            }
            if (Date.now() - state.lastActiveTs > 120000) {
              app.terminate(null);
            }
          }
        }
      },
      'onDisconnect:': {
        types: ['void', ['id']],
        implementation: function () {
          if (state.rpcPort > 0 && state.rpcToken) {
            runCmd('/usr/bin/curl', [
              '-fsS', '--max-time', '2', '-X', 'POST',
              '-H', 'X-Majing-Token: ' + state.rpcToken,
              'http://127.0.0.1:' + state.rpcPort + '/stop'
            ]);
          }
          var pids = findRustDeskPids('--cm');
          for (var i = 0; i < pids.length; i++) {
            runCmd('/bin/kill', ['-TERM', String(pids[i])]);
          }
          state.shown = false;
          panel.orderOut(null);
        }
      },
      'onFold:': {
        types: ['void', ['id']],
        implementation: function () {
          state.collapsed = true;
          applyLayout();
        }
      },
      'onExpand:': {
        types: ['void', ['id']],
        implementation: function () {
          state.collapsed = false;
          updateTimerLabel();
          applyLayout();
        }
      }
    }
  });

  var ctrl = $.MajingMacHudCtrl.alloc.init;
  discBtn.setTarget(ctrl);
  discBtn.setAction('onDisconnect:');
  foldBtn.setTarget(ctrl);
  foldBtn.setAction('onFold:');
  earBtn.setTarget(ctrl);
  earBtn.setAction('onExpand:');

  reloadInfo();
  applyLayout();
  $.NSTimer.scheduledTimerWithTimeIntervalTargetSelectorUserInfoRepeats(0.25, ctrl, 'onTick:', null, true);
  app.run;
})();
'''


_MAC_HUD_PROC = None


def _show_mac_hud(username, avatar_url="", avatar_rgb=None, avatar_size=0, rpc_port=0, rpc_token=""):
    global _MAC_HUD_PROC
    cache_dir = os.path.join(os.path.expanduser("~"), ".cache")
    os.makedirs(cache_dir, exist_ok=True)
    info_path = os.path.join(cache_dir, "majing_rdesk_hud.json")
    bmp_path = os.path.join(cache_dir, "majing_rdesk_hud.bmp")
    brand_path = os.path.join(cache_dir, "majing_rdesk_brand.png")
    script_path = os.path.join(cache_dir, "majing_rdesk_hud.js")
    brand_raw = load_brand_logo_png()
    if brand_raw:
        try:
            tmp_br = brand_path + ".tmp"
            with open(tmp_br, "wb") as f:
                f.write(brand_raw)
            os.replace(tmp_br, brand_path)
        except OSError:
            pass
    if not avatar_rgb and avatar_url:
        raw = _fetch_avatar_bytes(avatar_url)
        if raw:
            avatar_rgb = build_circle_rgb(raw, size=AVATAR_SEND_SIZE)
            avatar_size = AVATAR_SEND_SIZE if avatar_rgb else 0
    if avatar_rgb and avatar_size > 0:
        bmp = rgb_to_bmp_bytes(avatar_rgb, int(avatar_size))
        if bmp:
            try:
                tmp_b = bmp_path + ".tmp"
                with open(tmp_b, "wb") as f:
                    f.write(bmp)
                os.replace(tmp_b, bmp_path)
            except OSError:
                pass
    try:
        tmp_i = info_path + ".tmp"
        with open(tmp_i, "w", encoding="utf-8") as f:
            json.dump({
                "name": str(username or "码境用户").strip() or "码境用户",
                "rpc_port": int(rpc_port or 0),
                "rpc_token": str(rpc_token or ""),
                "ts": time.time(),
            }, f, ensure_ascii=False)
        os.replace(tmp_i, info_path)
    except OSError:
        pass
    tag = "// MAJING_MAC_HUD_VER=" + MAC_HUD_VER
    need_write = True
    try:
        if os.path.isfile(script_path) and tag in open(script_path, encoding="utf-8", errors="ignore").read(128):
            need_write = False
    except OSError:
        pass
    if need_write:
        try:
            with open(script_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(MAC_HUD_SCRIPT)
        except OSError:
            return
    with _LOCK:
        if _MAC_HUD_PROC is not None and _MAC_HUD_PROC.poll() is None and not need_write:
            return
        try:
            _MAC_HUD_PROC = subprocess.Popen(
                ["/usr/bin/osascript", "-l", "JavaScript", script_path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            _MAC_HUD_PROC = None


def _hide_mac_hud():
    global _MAC_HUD_PROC
    with _LOCK:
        p = _MAC_HUD_PROC
        _MAC_HUD_PROC = None
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except OSError:
            pass
    pid_path = os.path.join(os.path.expanduser("~"), ".cache", "majing_rdesk_hud.pid")
    if os.path.isfile(pid_path):
        try:
            pid = int(open(pid_path).read().strip())
            if pid > 0:
                os.kill(pid, 15)  # SIGTERM
        except Exception:
            pass


class _CoreHud:
    """Windows：用 majing_rdesk_core.exe --hud-serve 子进程显示悬浮窗（画法与远控代理同一份 Rust 代码）。"""

    def __init__(self):
        self.proc = None
        self.on_disconnect = None
        self.avatar_url = ""
        self.gen = 0               # 每次显示/关闭 +1，晚到的远程头像不会贴到下一次的浮窗上

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _spawn(self):
        from majing.core import rdesk
        exe = rdesk.embedded_core_exe()
        if not exe:
            _log("hud: 找不到 majing_rdesk_core，悬浮窗不显示")
            return False
        try:
            self.proc = subprocess.Popen(
                [exe, "--hud-serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=0x08000000)   # CREATE_NO_WINDOW
        except Exception as e:                               # noqa: BLE001
            _log("hud: 启动核心失败 %r" % (e,))
            self.proc = None
            return False
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True, name="rdesk-hud-ev").start()
        return True

    def _reader(self, proc):
        try:
            for line in proc.stdout:
                try:
                    ev = json.loads(line.decode("utf-8", "replace")).get("ev")
                except Exception:                            # noqa: BLE001
                    continue
                if ev == "disconnect":
                    cb = self.on_disconnect
                    if cb is not None and proc is self.proc:
                        threading.Thread(target=cb, daemon=True, name="rdesk-hud-disc").start()
        except Exception:                                    # noqa: BLE001
            pass

    def _send(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
            return True
        except Exception:                                    # noqa: BLE001
            return False

    def show(self, username, avatar_url="", on_disconnect=None, avatar_rgb=None, avatar_size=0):
        if on_disconnect is not None:
            self.on_disconnect = on_disconnect
        if not self._alive():
            self.gen += 1
            self.avatar_url = ""
            if not self._spawn():
                return
        msg = {"op": "show", "name": str(username or "").strip()}
        n = int(avatar_size or 0)
        if avatar_rgb and n > 0 and len(avatar_rgb) == n * n * 3:
            msg.update(rgb=base64.b64encode(bytes(avatar_rgb)).decode("ascii"), size=n)
        if not self._send(msg):
            return
        url = (avatar_url or "").strip()
        if "rgb" not in msg and url and url != self.avatar_url:
            self.avatar_url = url
            threading.Thread(target=self._load_avatar, args=(url, msg["name"], self.gen), daemon=True,
                             name="rdesk-hud-avatar").start()

    def _load_avatar(self, url, name, gen):
        """只有头像地址时：本机下载做成圆形 RGB 再发给核心。"""
        rgb = None
        data = _fetch_avatar_bytes(url)
        if data:
            rgb = build_circle_rgb(data, size=AVATAR_SEND_SIZE)
        with _LOCK:
            if rgb and gen == self.gen and self._alive():
                self._send({"op": "show", "name": name, "rgb": base64.b64encode(rgb).decode("ascii"),
                            "size": AVATAR_SEND_SIZE})

    def hide(self):
        self.gen += 1
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.write(b'{"op":"hide"}\n')
            proc.stdin.flush()
            proc.stdin.close()                  # 核心读到结束就收起浮窗并退出
        except Exception:                                    # noqa: BLE001
            pass

        def _reap():
            try:
                proc.wait(3)
            except Exception:                                # noqa: BLE001
                try:
                    proc.kill()
                except Exception:                            # noqa: BLE001
                    pass
        threading.Thread(target=_reap, daemon=True, name="rdesk-hud-reap").start()


def _log(msg):
    try:
        import logging
        logging.getLogger("majing.rdesk").info(msg)
    except Exception:                                        # noqa: BLE001
        pass


def show_hud(username, avatar_url="", on_disconnect=None, avatar_rgb=None, avatar_size=0, rpc_port=0, rpc_token=""):
    """在被控 Windows / macOS 右下角显示/更新码境远控悬浮栏。"""
    global _HUD
    if sys.platform == "darwin":
        _show_mac_hud(username, avatar_url=avatar_url, avatar_rgb=avatar_rgb, avatar_size=avatar_size, rpc_port=rpc_port, rpc_token=rpc_token)
        return
    if sys.platform != "win32":
        return
    with _LOCK:
        if _HUD is None:
            _HUD = _CoreHud()
        _HUD.show(username, avatar_url, on_disconnect=on_disconnect, avatar_rgb=avatar_rgb, avatar_size=avatar_size)


def hide_hud():
    """关闭右下角悬浮控制栏。"""
    if sys.platform == "darwin":
        _hide_mac_hud()
        return
    with _LOCK:
        if _HUD is not None:
            _HUD.hide()


LINUX_HUD_VER = "3"

# 自包含 Linux X11 被控端悬浮控制栏（GTK3 + Cairo + PangoCairo + libX11）：
# 1) 零额外安装包依赖（直接复用 Ubuntu/Debian/Fedora 桌面自带 python3-gi / cairo / libX11.so.6）；
# 2) 自动识别图形会话的 DISPLAY / XAUTHORITY，隐藏 RustDesk 原生 --cm 弹窗（XWithdrawWindow）；
# 3) 在右下角绘制与 Windows 端 1:1 一致的码境控制悬浮栏（官网品牌 LOGO+工具箱+zuicat.cn + 主控圆形头像 + 用户名 + 实时计时 + 断开 + 贴边收回小耳朵 + 上下拖动）。
LINUX_HUD_SCRIPT = r'''# -*- coding: utf-8 -*-
# MAJING_LINUX_HUD_VER=3
import base64
import ctypes
import glob
import io
import json
import math
import os
import signal
import sys
import time

CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache")
PID_FILE = os.path.join(CACHE_DIR, "majing_rdesk_hud.pid")
INFO_FILE = os.path.join(CACHE_DIR, "majing_rdesk_hud.json")


def _detect_x11_env():
    if os.environ.get("DISPLAY") and os.environ.get("XAUTHORITY"):
        return
    cands = []
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cmd = open(p + "/cmdline", "rb").read().decode("utf-8", "ignore")
            prio = -1
            if "rustdesk" in cmd and ("--cm" in cmd or "--server" in cmd):
                prio = 0
            elif any(k in cmd for k in ("gnome-shell", "plasmashell", "xfce4-session", "cinnamon", "mate-session", "lxqt-session")):
                prio = 1
            elif "Xorg" in cmd:
                prio = 2
            if prio < 0:
                continue
            env_raw = open(p + "/environ", "rb").read().decode("utf-8", "ignore").split("\0")
            kv = {}
            for item in env_raw:
                if "=" in item:
                    k, v = item.split("=", 1)
                    if k in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
                        kv[k] = v
            if kv.get("DISPLAY"):
                cands.append((prio, kv))
        except Exception:
            pass
    cands.sort(key=lambda x: x[0])
    if cands:
        for k, v in cands[0][1].items():
            if not os.environ.get(k):
                os.environ[k] = v
    if not os.environ.get("DISPLAY"):
        os.environ["DISPLAY"] = ":0"
    if not os.environ.get("XAUTHORITY"):
        for xa in (
            os.path.join(os.environ.get("XDG_RUNTIME_DIR") or ("/run/user/%d" % os.getuid()), "gdm", "Xauthority"),
            os.path.expanduser("~/.Xauthority"),
        ):
            if os.path.isfile(xa):
                os.environ["XAUTHORITY"] = xa
                break


def _find_rustdesk_pids(mode="--cm"):
    out = set()
    for p in glob.glob("/proc/[0-9]*"):
        try:
            cl = open(p + "/cmdline", "rb").read().decode("utf-8", "ignore")
            if "rustdesk" in cl and mode in cl:
                if mode == "--cm" and "--tray" in cl:
                    continue
                out.add(int(os.path.basename(p)))
        except Exception:
            pass
    return out


class _X11Suppressor:
    def __init__(self):
        self.x11 = None
        self.dpy = None
        self.root = 0
        self.screen = 0
        self.atom_pid = 0
        self.atom_list = 0
        try:
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
            x11.XDefaultScreen.restype = ctypes.c_int
            x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            x11.XDefaultRootWindow.restype = ctypes.c_ulong
            x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
            x11.XInternAtom.restype = ctypes.c_ulong
            x11.XGetWindowProperty.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            x11.XGetWindowProperty.restype = ctypes.c_int
            x11.XQueryTree.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint),
            ]
            x11.XQueryTree.restype = ctypes.c_int
            x11.XWithdrawWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int]
            x11.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XFree.argtypes = [ctypes.c_void_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            disp = (os.environ.get("DISPLAY") or ":0").encode("utf-8")
            dpy = x11.XOpenDisplay(disp)
            if dpy:
                self.x11 = x11
                self.dpy = dpy
                self.screen = x11.XDefaultScreen(dpy)
                self.root = x11.XDefaultRootWindow(dpy)
                self.atom_pid = x11.XInternAtom(dpy, b"_NET_WM_PID", 0)
                self.atom_list = x11.XInternAtom(dpy, b"_NET_CLIENT_LIST", 0)
        except Exception:
            self.x11 = None

    def _prop_u32s(self, win, atom):
        atype = ctypes.c_ulong()
        afmt = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bafter = ctypes.c_ulong()
        prop = ctypes.c_void_p()
        rc = self.x11.XGetWindowProperty(
            self.dpy, win, atom, 0, 1024, 0, 0,
            ctypes.byref(atype), ctypes.byref(afmt),
            ctypes.byref(nitems), ctypes.byref(bafter), ctypes.byref(prop),
        )
        if rc != 0 or not prop.value:
            return []
        try:
            if afmt.value == 32:
                arr = (ctypes.c_ulong * nitems.value).from_address(prop.value)
                return list(arr)
            return []
        finally:
            self.x11.XFree(prop)

    def hide_pids(self, pids):
        if not self.x11 or not self.dpy or not pids:
            return False
        hid = False
        try:
            seen = set()
            wins = self._prop_u32s(self.root, self.atom_list)
            r, p = ctypes.c_ulong(), ctypes.c_ulong()
            ch = ctypes.POINTER(ctypes.c_ulong)()
            n = ctypes.c_uint()
            if self.x11.XQueryTree(self.dpy, self.root, ctypes.byref(r), ctypes.byref(p), ctypes.byref(ch), ctypes.byref(n)):
                for i in range(n.value):
                    wins.append(ch[i])
                if ch:
                    self.x11.XFree(ch)
            for w in wins:
                if w in seen:
                    continue
                seen.add(w)
                wpids = self._prop_u32s(w, self.atom_pid)
                if wpids and wpids[0] in pids:
                    self.x11.XWithdrawWindow(self.dpy, w, self.screen)
                    self.x11.XUnmapWindow(self.dpy, w)
                    hid = True
            if hid:
                self.x11.XFlush(self.dpy)
        except Exception:
            pass
        return hid

    def close(self):
        if self.x11 and self.dpy:
            try:
                self.x11.XCloseDisplay(self.dpy)
            except Exception:
                pass
            self.dpy = None


def _round_rect(cr, x, y, w, h, r_tl, r_tr, r_br, r_bl):
    cr.new_sub_path()
    cr.arc(x + w - r_tr, y + r_tr, r_tr, -math.pi / 2.0, 0.0)
    cr.arc(x + w - r_br, y + h - r_br, r_br, 0.0, math.pi / 2.0)
    cr.arc(x + r_bl, y + h - r_bl, r_bl, math.pi / 2.0, math.pi)
    cr.arc(x + r_tl, y + r_tl, r_tl, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def _main():
    _detect_x11_env()
    os.makedirs(CACHE_DIR, exist_ok=True)
    # 停掉旧实例，确保单实例运行
    if os.path.isfile(PID_FILE):
        try:
            old_pid = int(open(PID_FILE).read().strip())
            if old_pid and old_pid != os.getpid():
                os.kill(old_pid, signal.SIGTERM)
                time.sleep(0.15)
        except Exception:
            pass
    try:
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo
    import cairo

    sup = _X11Suppressor()

    class HudApp:
        W_EXP = 396
        H_EXP = 106
        HDR_H = 34
        W_COL = 64
        H_COL = 62

        def __init__(self):
            self.username = "码境用户"
            self.av_surf = None
            self.av_buf = None
            self.av_size = 0
            self.brand_surf = None
            self.info_mtime = 0.0
            self.collapsed = False
            self.hover = ""
            self.shown = False
            self.start_ts = time.monotonic()
            self.last_active_ts = time.monotonic()
            self.cm_first_seen = 0.0
            self.cm_ended_since = 0.0
            self.last_killed_sig = None
            self.drag_y_off = None
            self.drag_moved = False
            self.y_pos = None

            self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
            self.win.set_title("MajingRdeskHud")
            self.win.set_decorated(False)
            self.win.set_resizable(False)
            self.win.set_keep_above(True)
            self.win.set_skip_taskbar_hint(True)
            self.win.set_skip_pager_hint(True)
            self.win.set_accept_focus(False)
            self.win.set_type_hint(Gdk.WindowTypeHint.UTILITY)
            self.win.stick()
            self.win.set_app_paintable(True)
            vis = self.win.get_screen().get_rgba_visual()
            if vis is not None:
                self.win.set_visual(vis)

            self.da = Gtk.DrawingArea()
            self.da.add_events(
                Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
                | Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
            )
            self.da.connect("draw", self._on_draw)
            self.da.connect("motion-notify-event", self._on_motion)
            self.da.connect("leave-notify-event", self._on_leave)
            self.da.connect("button-press-event", self._on_press)
            self.da.connect("button-release-event", self._on_release)
            self.win.add(self.da)
            self.da.show()

            self._reload_info()
            self._apply_size_pos()

            GLib.timeout_add(80, self._poll_cm)
            GLib.timeout_add(1000, self._tick_timer)

        def _workarea(self):
            try:
                disp = Gdk.Display.get_default()
                mon = disp.get_primary_monitor() or disp.get_monitor(0)
                if mon:
                    wa = mon.get_workarea()
                    return wa.x, wa.y, wa.width, wa.height
            except Exception:
                pass
            scr = self.win.get_screen()
            return 0, 0, scr.get_width(), scr.get_height()

        def _cur_size(self):
            return (self.W_COL, self.H_COL) if self.collapsed else (self.W_EXP, self.H_EXP)

        def _apply_size_pos(self):
            w, h = self._cur_size()
            wx, wy, ww, wh = self._workarea()
            if self.y_pos is None:
                self.y_pos = wy + wh - h - 24
            self.y_pos = max(wy + 12, min(wy + wh - h - 12, self.y_pos))
            x = (wx + ww - w) if self.collapsed else (wx + ww - w - 20)
            self.da.set_size_request(w, h)
            self.win.resize(w, h)
            self.win.move(int(x), int(self.y_pos))

        def _reload_info(self):
            try:
                st = os.stat(INFO_FILE)
                if st.st_mtime == self.info_mtime:
                    return
                self.info_mtime = st.st_mtime
                d = json.loads(open(INFO_FILE, encoding="utf-8", errors="replace").read())
                name = str(d.get("name") or "").strip()
                if name:
                    self.username = name
                b_logo = str(d.get("brand_logo_png") or "").strip()
                if b_logo and self.brand_surf is None:
                    try:
                        self.brand_surf = cairo.ImageSurface.create_from_png(io.BytesIO(base64.b64decode(b_logo)))
                    except Exception:
                        self.brand_surf = None
                b64 = str(d.get("avatar_rgb") or "").strip()
                sz = int(d.get("avatar_size") or 0)
                if b64 and sz > 0:
                    rgb = base64.b64decode(b64)
                    if len(rgb) >= sz * sz * 3:
                        n = sz * sz
                        bgra = bytearray(n * 4)
                        for i in range(n):
                            bgra[i * 4] = rgb[i * 3 + 2]
                            bgra[i * 4 + 1] = rgb[i * 3 + 1]
                            bgra[i * 4 + 2] = rgb[i * 3]
                            bgra[i * 4 + 3] = 255
                        self.av_buf = bgra
                        self.av_size = sz
                        self.av_surf = cairo.ImageSurface.create_for_data(
                            self.av_buf, cairo.FORMAT_ARGB32, sz, sz, sz * 4
                        )
                self.da.queue_draw()
            except Exception:
                pass

        def _btn_rects(self, w, h):
            body_y = self.HDR_H + 1
            body_h = h - body_y
            bh = 38
            by = body_y + (body_h - bh) / 2.0
            fold_w = 34
            fold_x = w - 14 - fold_w
            disc_w = 68
            disc_x = fold_x - 8 - disc_w
            return (disc_x, by, disc_w, bh), (fold_x, by, fold_w, bh)

        def _hit(self, x, y):
            w, h = self._cur_size()
            if self.collapsed:
                return "ear"
            dr, fr = self._btn_rects(w, h)
            if dr[0] <= x <= dr[0] + dr[2] and dr[1] <= y <= dr[1] + dr[3]:
                return "disc"
            if fr[0] <= x <= fr[0] + fr[2] and fr[1] <= y <= fr[1] + fr[3]:
                return "fold"
            return ""

        def _draw_pango(self, cr, text, x, y, max_w, size_pt, bold, rgb, align_center=False, h_box=0):
            layout = PangoCairo.create_layout(cr)
            fd = Pango.FontDescription()
            fd.set_family("Sans")
            fd.set_absolute_size(size_pt * Pango.SCALE)
            fd.set_weight(Pango.Weight.BOLD if bold else Pango.Weight.NORMAL)
            layout.set_font_description(fd)
            layout.set_text(text, -1)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            if max_w > 0:
                layout.set_width(int(max_w * Pango.SCALE))
            if align_center:
                layout.set_alignment(Pango.Alignment.CENTER)
            _, ext = layout.get_pixel_extents()
            dy = (h_box - ext.height) / 2.0 - ext.y if h_box > 0 else 0.0
            cr.set_source_rgb(*rgb)
            cr.move_to(x, y + dy)
            PangoCairo.show_layout(cr, layout)

        def _draw_avatar(self, cr, ax, ay, sz):
            cx, cy, r = ax + sz / 2.0, ay + sz / 2.0, sz / 2.0
            cr.save()
            cr.arc(cx, cy, r, 0, 2.0 * math.pi)
            cr.clip()
            if self.av_surf is not None and self.av_size > 0:
                cr.translate(ax, ay)
                sc = sz / float(self.av_size)
                cr.scale(sc, sc)
                cr.set_source_surface(self.av_surf, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint()
            else:
                cr.set_source_rgb(0.0, 0.478, 1.0)
                cr.paint()
                ch = (self.username[:1] or "M").upper()
                self._draw_pango(cr, ch, ax, ay, sz, sz * 0.48, True, (1.0, 1.0, 1.0), align_center=True, h_box=sz)
            cr.restore()
            # 在线绿点
            ds = 12.0
            dx, dy = ax + sz - ds / 2.0 - 1.0, ay + sz - ds / 2.0 - 1.0
            cr.arc(dx, dy, ds / 2.0 + 1.8, 0, 2.0 * math.pi)
            cr.set_source_rgb(0x1E / 255.0, 0x22 / 255.0, 0x30 / 255.0)
            cr.fill()
            cr.arc(dx, dy, ds / 2.0, 0, 2.0 * math.pi)
            cr.set_source_rgb(0x22 / 255.0, 0xC5 / 255.0, 0x5E / 255.0)
            cr.fill()

        def _on_draw(self, _widget, cr):
            w, h = self._cur_size()
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)

            if self.collapsed:
                _round_rect(cr, 0.5, 0.5, w - 0.5, h - 1.0, 31.0, 0.0, 0.0, 31.0)
            else:
                _round_rect(cr, 0.5, 0.5, w - 1.0, h - 1.0, 18.0, 18.0, 18.0, 18.0)
            cr.set_source_rgba(0x1E / 255.0, 0x22 / 255.0, 0x30 / 255.0, 0.96)
            cr.fill_preserve()
            cr.set_source_rgb(0x34 / 255.0, 0x3A / 255.0, 0x4F / 255.0)
            cr.set_line_width(1.0)
            cr.stroke()

            if self.collapsed:
                if self.hover == "ear":
                    _round_rect(cr, 2.0, 2.0, w - 2.0, h - 4.0, 29.0, 0.0, 0.0, 29.0)
                    cr.set_source_rgb(0x33 / 255.0, 0x41 / 255.0, 0x55 / 255.0)
                    cr.fill()
                col = (1.0, 1.0, 1.0) if self.hover == "ear" else (0x94 / 255.0, 0xA3 / 255.0, 0xB8 / 255.0)
                self._draw_pango(cr, "‹", 6, 0, 18, 20, True, col, align_center=True, h_box=h)
                self._draw_avatar(cr, 24, (h - 32) / 2.0, 32)
                return False

            # 顶部 34px 品牌栏
            cr.save()
            _round_rect(cr, 1.0, 1.0, w - 2.0, h - 2.0, 17.5, 17.5, 17.5, 17.5)
            cr.clip()
            cr.set_source_rgb(0x25 / 255.0, 0x2B / 255.0, 0x3D / 255.0)
            cr.rectangle(0, 0, w, self.HDR_H)
            cr.fill()
            cr.set_source_rgb(0x34 / 255.0, 0x3A / 255.0, 0x4F / 255.0)
            cr.rectangle(0, self.HDR_H, w, 1.0)
            cr.fill()
            cr.restore()

            if self.brand_surf is not None and self.brand_surf.get_width() > 0:
                cr.save()
                cr.translate(14.0, (self.HDR_H - 20.0) / 2.0)
                cr.scale(90.0 / float(self.brand_surf.get_width()), 20.0 / float(self.brand_surf.get_height()))
                cr.set_source_surface(self.brand_surf, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.paint()
                cr.restore()
                self._draw_pango(cr, "工具箱", 110, 0, 100, 13.0, True, (0xCB / 255.0, 0xD5 / 255.0, 0xE1 / 255.0), h_box=self.HDR_H)
            else:
                self._draw_pango(cr, "码境工具箱", 14, 0, 150, 13.5, True, (1.0, 1.0, 1.0), h_box=self.HDR_H)
            self._draw_pango(cr, "zuicat.cn", w - 92, 0, 78, 11.5, False, (0x64 / 255.0, 0x74 / 255.0, 0x8B / 255.0), h_box=self.HDR_H)

            body_y = self.HDR_H + 1.0
            body_h = h - body_y
            self._draw_avatar(cr, 14, body_y + (body_h - 44.0) / 2.0, 44)
            dr, fr = self._btn_rects(w, h)
            tx = 71.0
            tw = max(40.0, dr[0] - tx - 10.0)
            self._draw_pango(cr, self.username, tx, body_y + 12, tw, 17.0, True, (1.0, 1.0, 1.0))

            el = max(0, int(time.monotonic() - self.start_ts))
            mm, ss = divmod(el, 60)
            hh, mm = divmod(mm, 60)
            ts = ("%d:%02d:%02d" % (hh, mm, ss)) if hh else ("%02d:%02d" % (mm, ss))
            self._draw_pango(cr, "正在远控 · %s" % ts, tx, body_y + 38, tw, 13.5, False, (0x94 / 255.0, 0xA3 / 255.0, 0xB8 / 255.0))

            # 断开按钮
            _round_rect(cr, dr[0], dr[1], dr[2], dr[3], 10.0, 10.0, 10.0, 10.0)
            if self.hover == "disc":
                cr.set_source_rgb(0xDC / 255.0, 0x26 / 255.0, 0x26 / 255.0)
            else:
                cr.set_source_rgb(0xEF / 255.0, 0x44 / 255.0, 0x44 / 255.0)
            cr.fill()
            self._draw_pango(cr, "断开", dr[0], dr[1], dr[2], 15.0, True, (1.0, 1.0, 1.0), align_center=True, h_box=dr[3])

            # 收回按钮
            _round_rect(cr, fr[0], fr[1], fr[2], fr[3], 10.0, 10.0, 10.0, 10.0)
            if self.hover == "fold":
                cr.set_source_rgb(0x47 / 255.0, 0x55 / 255.0, 0x69 / 255.0)
            else:
                cr.set_source_rgb(0x33 / 255.0, 0x41 / 255.0, 0x55 / 255.0)
            cr.fill()
            self._draw_pango(cr, "›", fr[0], fr[1] - 1, fr[2], 21.0, True, (1.0, 1.0, 1.0), align_center=True, h_box=fr[3])
            return False

        def _on_motion(self, _w, ev):
            if self.drag_y_off is not None:
                ny = int(ev.y_root - self.drag_y_off)
                if abs(ny - (self.y_pos or 0)) > 2:
                    self.drag_moved = True
                self.y_pos = ny
                self._apply_size_pos()
                return True
            h = self._hit(ev.x, ev.y)
            if h != self.hover:
                self.hover = h
                gdk_win = self.da.get_window()
                if gdk_win:
                    cur = Gdk.Cursor.new_from_name(gdk_win.get_display(), "pointer" if h else "default")
                    gdk_win.set_cursor(cur)
                self.da.queue_draw()
            return False

        def _on_leave(self, _w, _ev):
            if self.hover:
                self.hover = ""
                self.da.queue_draw()
            return False

        def _on_press(self, _w, ev):
            if ev.button != 1:
                return False
            self.drag_moved = False
            hit = self._hit(ev.x, ev.y)
            if hit in ("disc", "fold"):
                return True
            _, wy = self.win.get_position()
            self.drag_y_off = ev.y_root - wy
            return True

        def _disconnect_remote(self):
            # 终止当前远程会话：停掉 --cm 并重启用户态 --server（rustdesk --service 会自动拉起全新空闲 --server）
            for flag in ("--cm", "--server"):
                for pid in _find_rustdesk_pids(flag):
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except Exception:
                        pass
            self.shown = False
            self.win.hide()

        def _on_release(self, _w, ev):
            if ev.button != 1:
                return False
            moved = self.drag_moved
            self.drag_y_off = None
            self.drag_moved = False
            if moved:
                return True
            hit = self._hit(ev.x, ev.y)
            if hit == "disc":
                self._disconnect_remote()
            elif hit == "fold":
                self.collapsed = True
                self.hover = ""
                self._apply_size_pos()
                self.da.queue_draw()
            elif hit == "ear":
                self.collapsed = False
                self.hover = ""
                self._apply_size_pos()
                self.da.queue_draw()
            return True

        def _cm_log_ended(self):
            for p in (
                os.path.expanduser("~/.local/share/logs/RustDesk/cm/rustdesk_rCURRENT.log"),
                os.path.expanduser("~/.local/share/MajingToolbox/rustdesk_home/.local/share/logs/RustDesk/cm/rustdesk_rCURRENT.log"),
            ):
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                sig = (p, int(st.st_mtime_ns), int(st.st_size))
                if sig == self.last_killed_sig:
                    continue
                if self.cm_first_seen > 0 and st.st_mtime < (self.cm_first_seen - 1.5):
                    continue
                try:
                    txt = open(p, encoding="utf-8", errors="ignore").read()
                except OSError:
                    continue
                b = txt.count("ipc task begin")
                e = txt.count("ipc task end")
                if b > 0 and e >= b:
                    return sig
            return None

        def _poll_cm(self):
            self._reload_info()
            cm_pids = _find_rustdesk_pids("--cm")
            if cm_pids:
                sup.hide_pids(cm_pids)
                if not self.cm_first_seen:
                    self.cm_first_seen = time.time()
                end_sig = self._cm_log_ended()
                if end_sig is not None:
                    now_m = time.monotonic()
                    if not self.cm_ended_since:
                        self.cm_ended_since = now_m
                    elif (now_m - self.cm_ended_since) >= 0.4:
                        self.last_killed_sig = end_sig
                        self.cm_ended_since = 0.0
                        self.cm_first_seen = 0.0
                        for pid in cm_pids:
                            try:
                                os.kill(pid, signal.SIGTERM)
                            except Exception:
                                pass
                        if self.shown:
                            self.shown = False
                            self.win.hide()
                        return True
                else:
                    self.cm_ended_since = 0.0
                self.last_active_ts = time.monotonic()
                if not self.shown:
                    self.shown = True
                    self.collapsed = False
                    self.start_ts = time.monotonic()
                    self._apply_size_pos()
                    self.win.show_all()
                    self.win.set_keep_above(True)
                    self.da.queue_draw()
            else:
                self.cm_first_seen = 0.0
                self.cm_ended_since = 0.0
                if self.shown:
                    self.shown = False
                    self.win.hide()
                if time.monotonic() - self.last_active_ts > 120.0:
                    Gtk.main_quit()
                    return False
            return True

        def _tick_timer(self):
            if self.shown and not self.collapsed:
                self.da.queue_draw()
            return True

    def _on_sig(*_a):
        Gtk.main_quit()

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

    HudApp()
    try:
        Gtk.main()
    finally:
        sup.close()
        try:
            if os.path.isfile(PID_FILE) and open(PID_FILE).read().strip() == str(os.getpid()):
                os.remove(PID_FILE)
        except Exception:
            pass


if __name__ == "__main__":
    _main()
'''
