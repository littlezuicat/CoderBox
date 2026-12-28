# -*- coding: utf-8 -*-
"""macOS 悬浮栏的 JXA 脚本，发到对方电脑上跑。"""


MAC_HUD_VER = "4"
# 自包含 macOS 原生 Cocoa/AppKit 悬浮控制栏（osascript -l JavaScript / JXA）：
# 1) 零编译、零 PyObjC、零额外依赖，原生兼容 Apple Silicon (arm64) 与 Intel (x86_64)；
# 2) 通过 NSRunningApplication.hide() 实时隐藏 RustDesk 原生 --cm 弹窗（无需辅助功能权限）；
# 3) 在主屏右下角绘制与 Windows/Linux 1:1 一致的深色圆角 NSPanel 控制条（码境官网品牌 LOGO+工具箱+zuicat.cn、主控圆形头像、绿点、用户名、实时计时、断开、贴边小耳朵收回与拖动）。
# 只给「经 SSH 连、对方没开工具箱」的 Mac 用；工具箱自己用 rdesk_hud_mac.py。macOS 27 上这段脚本跑不起来（见 docs\\远程桌面.md）
MAC_HUD_SCRIPT = r'''// MAJING_MAC_HUD_VER=4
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
  fm.createDirectoryAtPathWithIntermediateDirectoriesAttributesError($(cacheDir), true, $(), null);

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
