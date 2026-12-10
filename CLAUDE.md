# 克劳德工具箱（原码境工具箱）— 开发交接

从 2026-11-22 起，**源码、打包、测试都在这台 Windows 上**，服务器（用户的 Linux 主机，域名 www.zuicat.cn）**只负责分发**。
项目在 `toolbox\`（本目录下）。你是接手的 Claude：先读完本文件，再动手。回复用中文，简洁，先说结论。

## 它是什么
Windows 桌面软件，React(Vite+MUI，Clash Verge Rev 风格，GPL-3.0) + pywebview(WebView2) 外壳，Python 后端，PyInstaller 打成单文件 exe。功能页：
- **PPT定图**：每页渲染成高清图片再装回 PPT（真 PowerPoint/WPS COM 导出），备注保留、可跳过隐藏页。
- **格式转换**：视频/音频/图片互转（ffmpeg，组件约 76MB，页面右上角一键安装，从服务器 `ffmpeg-8.1-win64.zip` 下）。
- **SSH管理**：主机列表同步 ~/.ssh/config、通用密钥、SFTP、内嵌终端(xterm.js)、IP 池、「共享本机」(内置 SSH 服务)。
- **密码**（本机加密保险库，`py\majing\core\vault.py`；密钥由 Windows DPAPI 保护，日常不上锁，复制后 15 秒清剪贴板；后续：导入 Bitwarden、同步到服务器、浏览器扩展）。
- **在线工具**（外链卡片）、**设置**（主题/下载目录/关于）。PPT 和格式转换页下有**转换历史**（长期保存，%APPDATA%\MajingToolbox\history.json）。
- exe 本身就是**安装包**（旁边没有 install.json 时出安装面板，装到 %LOCALAPPDATA%\Programs\ClaudeToolbox，免管理员）。开发自测一律加 `--portable`，否则会进安装面板。

## 目录
```
toolbox\
  py\main.py            入口（窗口、拖放 drop 处理器、更新、安装/卸载模式）
  py\api.py             暴露给前端的 API（公开方法 = window.pywebview.api.*；_ 开头是内部；后端→前端用 self._emit(type,data)）
  py\majing\            __init__.py(APP_NAME/APP_VERSION) settings.py history.py installer.py core\(ppt_engine media ffsetup sshhosts sshserver updater ...)
  py\res\               app.ico、base.pptx、majing-remote.exe(已不随启动，保留)
  web\src\              pages\(ppt convert ssh online settings installer) components\ bridge.ts(api 代理，浏览器里走 mock.ts) hooks.ts
  brand\                LOGO 素材（M 标 + “码境”字标）
  deploy\server-publish.sh   服务器端发布脚本的副本（线上那份在服务器 /home/zuicat/toolbox-release/publish.sh）
  extension\            Chrome/Edge 密码自动填充扩展（MV3，见其 README.md）；原生主机 py\nmhost.py，注册 py\majing\core\nmreg.py（打包版主机未做）
  deploy\vault-sync\    密码保险库同步服务（服务器侧脚本+部署说明；已部署在服务器 vaultsync.service，改它要用户授权）
  setup.ps1  release.ps1  MajingToolbox.spec  requirements.txt  release.config.example.json
```

## 日常命令（在 toolbox\ 里）
```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1                     # 第一次：venv + 依赖 + 前端依赖（需要 Python 3.11、Node 20+）
.venv\Scripts\python.exe py\main.py --portable --no-update              # 跑真窗口（先 cd web; npm run build，py 读 web\dist）
cd web; npm run dev                                                     # 浏览器里调界面（mock 后端，localhost:5190）
cd web; npx tsc --noEmit -p .                                           # 类型检查
.\release.ps1 -NoUpload                                                 # 只打包（dist\MajingToolbox.exe），先自己试
.\release.ps1 -Bump -Notes "一句话更新说明"                              # 版本号+1 → 打包 → 上传服务器发布 → 工具箱自动更新
```

## 两层打包与增量更新（2026-11-22 起）
- exe = **运行时**（Python + 第三方库 + 引导程序 `py\boot.py`，约 34 MB，很少变）+ 内置的**负载包**（我们自己的 py 源码 + web/dist，约 0.5 MB，每次改功能都变）。`boot.py` 是 PyInstaller 入口，**不能 import majing/api/main**（否则会被冻进 exe）。
- 负载包解压到 `%LOCALAPPDATA%\MajingToolbox\payload\<版本>\`（`py\`、`web\dist\` 和源码布局一样）；启动时 boot.py 选最新的、运行时 id 对得上的那份。上次启动没走到“界面加载完成”（有 `.launching` 没有 `.verified`）就自动退回更老的一份。
- `tools\build_payload.py` 生成 `stage\`：`payload-<版本>.zip`、`runtime.txt`（运行时 id = requirements.lock/txt + spec + boot.py + 用到的模块清单的哈希）、`hiddenimports.json`（spec 用它补我们代码的 import，因为不再被冻进 exe）。**新增第三方依赖/标准库模块 → 运行时 id 变 → release.ps1 自动连整包一起发**；id 不变只发负载包。
- 更新器（`updater.py` + `api._update_once`）：version.json 里 `payload.runtime` 和本 exe 的运行时 id 一致 → 只下负载包（约 0.5 MB）；否则下整包。顶层 `exe/size/sha256` 永远是线上整包（老版本只认这些）。启动另一个自己要用 `updater.fresh_env()`（清 `_PYI*` 并设 `PYINSTALLER_RESET_ENVIRONMENT=1`），否则新进程共用旧进程的 _MEI 目录，旧进程一退出就报找不到 WebView2 dll。
- 本地测增量更新：`MAJING_UPDATE_BASE=http://127.0.0.1:端口/` 指到自己起的 http.server（放 version.json、payload/payload-x.y.z.zip），`LOCALAPPDATA/APPDATA` 指到临时目录，`MAJING_PORTABLE=1`。打包后 `dist\MajingToolbox.exe --selftest=文件` 会把负载包所有模块 import 一遍（release.ps1 自动跑）。
- `deploy\server-publish.sh` 是服务器脚本的源（release.ps1 每次发布先 scp 覆盖线上那份）；用 `WEBROOT=… SUDO=` 可以在本地测。release.ps1 用 `-Ffmpeg` 才会上传 `stage\ffmpeg\ffmpeg-8.1-win64.tar.xz`。
- ffmpeg 组件现在是 `.tar.xz`（`tools\pack_ffmpeg.py` 重新压：x86 BCJ + LZMA2，47 MB，原 zip 79.5 MB），进入工具箱自动下载；`MAJING_FFMPEG_URL` 可指到本地服务器测试。
- 源码版（没打包）自动写详细日志 `toolbox\logs\debug.log`（`py\majing\log.py`），排查问题先看它。

## 发布规矩（用户明确要求）
- **开源 + 每次改动都提交 git（2026-11-27 起，用户明确要求）**：代码以 GPL-3.0 开源（根目录 `LICENSE`、`README.md`）。**每做完一处改动就 `git commit`**（发布新版本时 release 的版本号改动也一起提交），提交信息用中文一句话说清改了什么；别把一堆改动攒着不提交。远程仓库是 https://github.com/littlezuicat/CoderBox（`origin/main`，2026-11-27 已推送）；`release.ps1` 发布后会自动提交并 `git push`，手动提交的也记得 `git push`。（Claude 的 PowerShell 工具里没有交互凭据，release.ps1 里的 push 会失败并提示“没成功”；这时在 Bash 工具里 `git push origin main` 就能推上去，每次发布后都要确认 `git status -sb` 不再显示 ahead。）**绝不入库**：`release.config.json`、日志、`stage/ dist/ build/`、用户的密码/令牌/私钥、SakuraFrp 令牌、服务器上的凭证；提交前 `git status` 看一眼有没有不该进的文件。
- **改了功能就发布新版本**，让已装的工具箱检测到后自动更新；用户自己测试，不要等他点头再发（但先自己跑通能跑的验证）。
- 版本号在 `py\majing\__init__.py` 的 APP_VERSION，必须比线上新（release.ps1 -Bump 自动加）。**不做数字签名**（用户已决定）。
- 发布 = 把 exe 传到服务器，由服务器脚本检查（是 exe、>20MB、版本更高）→ 备份旧版到 `/var/www/toolbox/_prev/MajingToolbox-<旧版>.exe` + `version-<旧版>.json` → 写 `/var/www/toolbox/version.json`
  `{"version","exe":"MajingToolbox.exe","size","sha256","notes"}`。客户端 `majing\core\updater.py` 查 `https://www.zuicat.cn/toolbox/version.json`，校验大小和 SHA-256，替换自己重启。
- 回滚：服务器上把 `_prev` 里的旧 exe 放回 `/var/www/toolbox/MajingToolbox.exe`，并把 version.json 改回旧版本号/大小/sha256（让用户在服务器那边的 Claude 做，或手动）。
- 上传通道：`release.config.json`（从 example 复制，已被 .gitignore）里填服务器 ssh 信息；用户说他的 Windows 能 ssh 到服务器。**服务器没有别的东西要你动**：别改服务器的 nginx/防火墙/服务，需要时告诉用户。
- 下载页 www.zuicat.cn/toolbox/ 的文案在服务器上，不在本项目里。

## 测试方法与踩过的坑（都是真机踩出来的）
- **拖放**：不要给 pywebview 登记 `dragover` DOM 处理器（`events.dragover +=`）——它每次都把整个事件序列化发给 Python，真实拖放时把页面主线程占满（定时器停摆、框不变色、入队慢数秒）。现在 main.py 只登记 `drop`（要靠它拿 `pywebviewFullPath`），放行拖放由 `web\src\App.tsx` 的 window dragover preventDefault 做。
- 真窗口调试：启动前设 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222`（再配独立的 `WEBVIEW2_USER_DATA_FOLDER`），然后用 CDP（Python websocket-client / puppeteer-core）读 DOM、调 `pywebview.api.*`、截图。隐藏页也在 DOM 里，点按钮要限定可见页。用户锁屏时 captureScreenshot 会超时。测试时把 APPDATA 指到临时目录，别污染用户的设置/历史。
- 布局：`pageGrid` 必须 `minmax(0,1fr)`、左列 `minWidth:0`，否则长文字把右侧“输出设置”挤出窗口。
- 文字渲染：关 hinting 的 QSS 时代结论已不适用（现在是 WebView2 原生 ClearType）。
- **多显示器缩放不同时文字发糊（2026-11-24 修）**：pywebview 的 winforms 后端启动时调 `SetProcessDPIAware()`（系统级 DPI 感知，只认主屏缩放）。用户主屏是 2560×1600@150%、外接 1920×1080@100%，窗口放到 1080P 屏上时页面仍按 150% 渲染再被系统缩小 → 糊。`py\main.py` 最顶部在 import webview 之前先调 `SetProcessDpiAwarenessContext(-4)`（每显示器 V2；进程 DPI 感知只能设一次，pywebview 之后那次就无效）。实测：修复前窗口在 100% 屏上 `devicePixelRatio=1.5`、窗口 DPI=144；修复后 1 / 96。浏览器预览（Claude 桌面应用里的）本来就是每显示器感知，所以预览清晰、真窗口糊。注意窗口最小尺寸（840×600）是创建时按当时显示器换算成物理像素的，换到低缩放屏后最小宽度仍是那个物理值。**打包版（exe）还没验证**。
- **别用 `FindWindow(标题)` 找窗口**：电脑上可能同时开着用户自己的工具箱，同名窗口会被误操作（2026-11-24 测试时就把用户正在用的窗口关了）。`api._hwnd()` 现在用 EnumWindows 只找**本进程**的窗口；做真窗口测试脚本时，启动前先检查有没有同名窗口，有就中止，别碰。
- **新布局没有系统标题栏**（顶部功能栏当标题栏）：`api.win_borderless(on)` 去掉 `WS_CAPTION`、保留 `WS_THICKFRAME`（四边仍能拖着缩放、有 Win11 圆角阴影），前端 `App.tsx` 按“新布局”开关调它。最小化/最大化/关闭是顶栏右边的网页按钮 → `api.win_cmd('min'|'toggle'|'close')`（close 发 WM_CLOSE，走正常的关闭确认）。**最大化/还原用系统原生的**（`ShowWindow`，有 Windows 的放大/还原动画）；无标题栏窗口系统默认的最大化会盖住任务栏，所以在窗口钩子里处理 `WM_GETMINMAXINFO`，把最大位置/大小限制成所在显示器的工作区（边框宽度每次最大化前现量，随缩放变）。**WinForms 的坑**：它以为窗口还带标题栏，系统还原后会按这个算法把窗口放大（每轮宽 +2、高 +46），所以 `win_cmd` 最大化前记下 `_normal_rect`，还原后 `_fix_restored` 立刻设回去。**`user32` 函数对象是全局共用的**：别在不同地方各定义一个同名结构体（如 MONITORINFO）再给同一个函数设 argtypes，会互相覆盖、调用报错且被钩子里的 try/except 吞掉（表现为最大化盖住任务栏）——结构体统一用 `_monitorinfo_cls()`。
  - 拖动：顶栏空白处按下 → `api.win_drag()`，后端线程读鼠标物理坐标 + `SetWindowPos`，松左键结束；**最大化时按住往下拖会还原成原大小并跟着鼠标走**（和系统标题栏一样，鼠标在窗口里的横向比例不变），不受缩放影响（pywebview 自带的 drag-region 用网页像素，150% 缩放会错位，所以没用）；双击空白处最大化/还原。已在真窗口验证（样式、最大化=工作区、两轮还原不漂移、拖动距离精确、关闭）；**贴边分屏（2026-11-24 补）**：自己实现的，见下一条。
  - **顶部白边（已修）**：去掉 `WS_CAPTION` 后客户区仍比窗口矩形往下缩 10px（物理像素，150% 缩放时；这是完全可见的系统上边框，Win11 上显示成一条白边）。`api._install_nc_hook` 用 `SetWindowLongPtr(GWLP_WNDPROC)` 子类化主窗口，处理 `WM_NCCALCSIZE`（wParam=TRUE）：先让系统算，再把 `rgrc[0].top` 还原成窗口顶；被系统最大化时（IsZoomed）不处理。上边缘缩放（2026-11-24 补，新方案下同样适用）：客户区上沿比窗口顶低 `_top_grip()`（3 DIP，150% 时 6px）当缩放把手，其中最外 2px 是 DWM 灰边，剩下的是页面底色；没有这几个像素的话网页子窗口盖住整条上边，抓不到。四边的非客户区宽度现在不对称，所以 `_win_geom` 返回 (左,上,右,下) 各自的宽度，最大化矩形按它算。
  - **灰色外框（2026-11-24）**：窗口化时最外一圈灰边 = DWM 边框色（`DWMWA_BORDER_COLOR`=34，`api.set_titlebar` 里设：浅色 #B8BCC4、深色 #5A5E72），以前设成和面板同色所以看着是白边。左/右/下 8px 是系统留的不可见缩放边，不会画出来。
  - **顶栏右上角原生区的细白线 / 弹窗时先白后灰 / 开屏闪一下（2026-11-26 修）**：Win11 的 DWM 会把“标题栏色”（`DWMWA_CAPTION_COLOR`=35）那 1px **逐通道相加**叠在客户区第一行上，只在没有网页盖着的原生挖洞区（空白拖动区 + 三个按钮）看得见 → 暗色下一条亮线。对策：`_paint_caption` 把洞第一行涂黑（相加后正好 = 标题栏色），标题栏色用 `_apply_caption_color` 跟着 `_cap_bg()`（弹窗压暗时一起压暗）；`theme.ts` 里 `.MuiBackdrop-root` 关了过渡动画（网页遮罩和原生区同一帧压暗），`App.tsx` 按遮罩真实 opacity 判断是否压暗（rAF 合并）。开屏：`main.py` 给页面地址带 `?t=dark|light`（包装 `window._resolve_url`），`index.html` 优先用它决定开屏深浅色（以前按系统深浅色猜，设置是深色而系统是浅色时开屏先亮一下）；`reveal()` 在显示前就调 `api.set_titlebar`，不然界面就绪前顶部两行是系统默认白。验证方法：`PrintWindow` 抓自己窗口逐帧取像素（不用屏幕抓取，不受别的窗口遮挡）。Win10 没有这套 DWM 属性，黑行只在 build≥22000 涂。
  - **窗口右/左/下边缘的亮线（2026-11-26）**：同样是 DWM 相加——边框色（34）会再叠到客户区最外一列像素上（暗色 #5A5E72 + 页面底色 #2E303D = 一条 (136,142,175) 亮线）。暗色边框色改成黑（相加后 = 页面底色，外圈剩 2px 深色细边）；浅色相加饱和成 255 对 245，几乎看不出，保留灰边。测法：窗口前置后用 `ImageGrab` 取屏幕像素（PrintWindow 画不出 DWM 的边框，不可信）。
  - **弹窗压暗时（2026-11-26）**：原生三个按钮的悬停/按下底色、图标、关闭红也压暗一半（`_paint_caption` 里 `_cap_dim`）；边框色压暗时一律用黑（`_border_rgb`/`_apply_border_color`，在 `win_dim` 里设）——浅色的灰边相加到被压暗的页面上会变成亮线，外圈也该跟着变暗。
  - **原生拖动 / 贴边 / 贴靠布局（2026-11-24，最终方案）**：窗口保留 `WS_CAPTION` 等样式，钩子里 `WM_NCCALCSIZE` 让客户区盖住标题栏（最大化时从屏幕顶开始，上边缘留 `_top_grip()` 缩放把手）。①**顶栏空白处（导航和版本号之间，前端 `blankRef` 量出来经 `api.win_blank` 报给后端）**：和按钮一样从 WebView 控件上挖掉，钩子里 `WM_NCHITTEST` 返回 `HTCAPTION`——这是**真正的系统标题栏拖动**：贴边、**拖到屏幕顶端弹出的布局条（Win11 原生）**、双击最大化、右键系统菜单全有（只靠 WebView2 的 app-region 拖动区时顶端布局条不出来，别退回去）。其余顶栏区域（logo、版本号）仍用 `api.win_native_drag()` 打开 WebView2 `CoreWebView2Settings.IsNonClientRegionSupportEnabled`，前端顶栏 CSS `-webkit-app-region: drag`（按钮/导航 `no-drag`）→ 拖动、双击最大化、拖到屏幕边缘贴边（Win11 原生预览）、顶到上沿最大化并弹布局浮层、最大化/贴边后下拖还原，全是系统的。②**右上角三个按钮**：WebView 子窗口盖住整个客户区，系统拿不到命中，所以 `_apply_caption_hole` 给 WebView 控件 `SetWindowRgn` 挖掉右上角 3×46 DIP，露出窗体（底色=顶栏色，`_set_form_back`），`_paint_caption` 用 GDI 画 Segoe Fluent Icons 字形（Win10 退到 Segoe MDL2 Assets），钩子里 `WM_NCHITTEST` 返回 `HTMINBUTTON/HTMAXBUTTON/HTCLOSE`、`WM_NCMOUSEMOVE/LEAVE/NCLBUTTONDOWN/UP` 自己管悬停/按下/点击 → **悬停最大化按钮时 Win11 原生贴靠布局浮层会弹出**。`api.win_borderless()` 返回 `{w,h}`（按钮区 CSS 像素），前端 `cap` 状态据此右侧留位、不再渲染网页按钮。③`api.win_drag()`（自写拖动 + `majing\core\snap.py` 自绘预览）只是 `win_native_drag` 失败时的后备。**试过但不行的**：`ReleaseCapture`+`WM_NCLBUTTONDOWN(HTCAPTION)`（鼠标被 WebView 子窗口捕获，没反应）；客户区盖住标题栏后让 DWM 画原生按钮（`DwmExtendFrameIntoClientArea`、窗体涂黑当透明、`DwmDefWindowProc`）——按钮不出来，所以自己画。没做：Win+方向键（系统自带，没测）、四角 1/4 分屏浮层以外的细节。最小窗口 840×600（2560@150% 屏半屏贴得下）；窄于 940px 顶栏版本号隐藏。真窗口里已验证（2026-11-24 用户验收通过）：拖到顶端弹出布局条（截图）、拖动位移精确、拖到左边缘贴成半屏、从贴边拖开还原原大小、顶到上沿最大化、最大化下拖还原、悬停最大化弹出贴靠布局浮层（截图）、点击最大化/还原、深浅色边框、上边缘缩放。
- PowerPoint 导出：COM 引擎在 `majing\core\ppt_engine.py`；“打不开文件”的 COM 原始报错元组在历史里会被截掉（api._log）。
- **PPT 定图保存的容错（2026-11-28，有用户反馈处理完保存失败）**：`pptx_writer.save_robust` 依次试 设置的输出目录 → 原文件旁边 → 桌面 → 文档 → 系统临时目录，哪个写得进去就用，并把“没存到首选位置+原因+实际位置”写进结果的 `warning`（界面卡片的小字里显示）；全失败才报错，列出每个位置的原因（`friendly_error` 翻成人话：磁盘满/被占用/没权限/路径太长）。写入本身：`.part` 失败必清理、写完用 `_check_pptx` 打开校验（合法 zip、首尾页都在）、`os.replace` 被杀毒/网盘短暂占用时重试 8 次、不再先删旧文件、文件名里的非法字符替换并在整条路径超过 240 时截短标题。测试脚本不在库里（假目录/超长路径/占用重试/磁盘满/坏文件/同名编号 7 项都通过）。用户那次的真实报错原文没拿到，原因是推测的。
- 无控制台 exe 里 `subprocess.Popen` 必须给 `stdin/stdout/stderr=DEVNULL`；cmd 里 `if ... & x` 的 `&` 属于 if 分支要加括号；for 变量命令行写 `%i`。
- Windows 用户名=电脑名(zuicat)时 icacls 按名字授权会授给电脑账户 → 必须用 SID。
- 自动更新测试：`--fake-version=1.0.0` 在副本上测（会下载线上最新版）。
- 不要用 HTML5 拖放做应用内排序（IP 池已改成 mousedown/mousemove 自写）。
- 用正则批量改 tsx 的 `info=` 属性会吃掉后面的 `header=`，这类批量改动要看 diff。
- 依赖：pywebview 6.2.1；pywinpty 打包要 `collect_all('winpty')`（见 spec）；PyQt5 版已弃用。

## GPU 总览 + 实验记录（2026-11-24，未发布）
- SSH管理第三个标签「GPU 总览」（`web\src\components\gpu-board.tsx`）：每台主机一张卡片（每张卡利用率/显存/温度 + 谁在跑什么），选中该标签时左侧主机列表变成双条。独立页「实验记录」（`pages\experiments.tsx`）。
- 后端 `py\majing\core\gpumon.py`（采样、任务识别、现场资料、Haiku）+ `py\majing\experiments.py`（%APPDATA%\MajingToolbox\experiments.json）。复用 `sshhosts._session` 的长连接跑 `nvidia-smi` + `ps`；页面可见 5 秒一次，后台监控 60 秒一次（设置 `gpu_monitor`），AI 备注开关 `gpu_ai`。Windows 主机只显示显卡，看不到进程。
- 任务 = 同用户+同目录+同命令（去掉 --local_rank）；连续两次采样都在或已跑 90 秒才建记录；连续 3 次没看到才算结束；结束后同命令再跑=新记录。新记录排队让 `claude -p --model haiku --tools ""`（prompt 走 stdin，临时空目录当 cwd）写 JSON 备注；采集的资料（脚本/配置/日志/目录/git）只读，疑似密钥打码后才发给 claude。
- AI 备注已精简成一句话（≤40 字，只存 `note`；`title/kind` 留空，旧记录有标题的照旧显示）。卡片里显存列在前、更醒目，不再显示“显存余量”。
- **claude 命令要先 `claude auth login`**（桌面应用的登录和命令行是两套，开发机上命令行没登录；界面有“登录 Claude”按钮 → `gpumon.open_login()`）。没登录时记录标“备注没写成”，登录后自动重试失败的。
- 测试方法：`MAJING_CLAUDE_BIN` 指到桩脚本即可不用真 claude；真 Linux 验证用 WSL(Ubuntu-24.04) + 假 nvidia-smi（测完 `wsl --terminate`）。测试脚本在会话 scratchpad，没入库。**真 Haiku 调用、真 GPU 服务器都还没验证过。**

## SSH 编辑器的文件预览（2026-11-28）
- 点开文件时按扩展名分流（`web\src\ide\preview.tsx`，接在 `editor-panel.tsx` 的标签页里）：图片（png/jpg/gif/webp/bmp/svg/ico/avif，滚轮缩放、双击切换适应/原始大小）、PDF（`ide\pdf-view.tsx`：pdf.js 官方 PDFViewer 组件 + 自己的 VS Code 式工具栏——缩略图、上下页/页码、缩放、搜索；文字可选、链接可点。用户要“vscode-pdf 插件那样”的界面；**没直接搬 vscode-pdf 的 lib**：它带的是 2021 年的老 pdf.js（有已知的字体漏洞 CVE-2024-4367，PDF 来自服务器、页面里有 pywebview 的 api，不能冒险），所以用最新版 pdfjs-dist 自己搭。worker 用 `?worker` 打成 .js，cmaps 放在 `web\public\pdfjs\cmaps`；开发时 vite 第一次碰到新依赖会重新优化导致 React 重复，要 `npx vite --force` 重启）、Excel（xlsx/xlsm/xlsb/xls/ods，SheetJS，只渲染前 2000 行 × 80 列，多工作表底部切换；库在打开表格时才动态加载）、Markdown（仍是文本文件，默认看渲染，标签栏右侧「源码/预览」切换；marked + DOMPurify，只放行 http(s) 链接，相对路径图片不加载）。图片/PDF/表格没有 Monaco 模型（`F.model` 为空），读字节走 `api.ssh_read_bytes(alias, path, limit)`（图片 60MB、PDF 150MB、表格 40MB 上限）。
- **Pylance 没法嵌**：它是微软闭源组件，许可只允许在微软自家的 VS Code 里用，不能放进别的程序；要 Pylance 就用头部的「VS Code」按钮。要的话以后可以考虑接开源的 Pyright（MIT）做轻量的 Python 提示。
- 浏览器 mock（`mock.ts`）里有示例文件：projects/llm-train 下的 report.xlsx、paper.pdf、pics/*.png|jpg、README.md。**没验证**：真服务器上的大文件预览、打包版 exe。

## 实验页（2026-11-28，顶栏「实验」）
- 自动记录各台 Linux+NVIDIA 服务器上正在占显存的深度学习训练，**不调用任何模型**：`py\majing\core\expmon.py`（采集、合并、归档，后台每分钟一轮，`api.exp_*`，事件 `exp:update`）+ `logprog.py`（纯规则的日志进度解析）+ `web\src\pages\experiments.tsx`。记录存 `%APPDATA%\MajingToolbox\experiments.json`。
- **发现进程**：一条 ssh 命令里 `nvidia-smi` + `find /proc/[0-9]*/fd -lname '/dev/nvidia[0-9]*'`（容器里 nvidia-smi 的 compute-apps 给的是宿主 PID，容器内不存在，所以以 /proc 的 fd 为准）；取用户、cwd、cmdline（换行/制表符要换成空格，否则 bash -c 带多行脚本时会把输出行劈开）、已运行秒数、stdout/stderr 重定向的文件、`CUDA_VISIBLE_DEVICES`。只留 python/torchrun 一类，排除 ipykernel/jupyter 等。同一用户+目录+命令（去掉 local_rank）合成一个实验；跑满 2 分钟或连续两次采样都在才入库；连续 2 次没看到进程才算结束，结束后再读一次日志判 完成/出错/中断。GPU 归属：compute-apps 的 uuid → 否则进程的 CUDA_VISIBLE_DEVICES → 否则整台机只有一个任务时按显存有占用的卡推；实在不知道就显示“GPU ?”。
- **找日志**：优先 stdout/stderr 重定向到的文件（有这个就不再去目录里找，否则同一个脚本目录下多个实验会串日志）；没有再在 cwd / 脚本目录 / 命令里的 --save_dir 等目录下找最近改过的 *.log *.txt nohup* 等。配置文件（`-opt`/`-c`/`--config`）也读，并跟着 `__include__` / `_base_` 往下读（RT-DETR、mmdet 的总轮数在被引用的文件里）。
- **进度解析（logprog.analyze）**：不认仓库格式，从每行抽 `epoch n/N`、`Iter [n/N]`、`step :n/N`、`update n/N`、tqdm 条、`epoch: x, iter: y`、HF 的小数 epoch、eta；总数优先取日志里的 `n/N`，再取命令/配置/日志开头参数（`--epochs`、`total_iter`、`epoches`、CycleGAN 的 n_epochs+decay）；判断轮内计数器是否每轮归零来区分“全局 iter”和“轮内 batch”；验证用的进度条不算。预计结束：日志自带 eta（先判断它是整个训练的还是只算当前一轮的，后者按“每轮耗时×剩余轮数”推算）> 日志时间戳速度 > 采样历史速度 > 启动以来平均速度（粗估）。认不出就老实显示“没认出进度”。离线测试 `tools\test_logprog.py`（27 组：BasicSR、MMagic、mmcv、tqdm、Lightning、FFA-Net、KAIR、CycleGAN、HF、RT-DETR 等）。
- 版式（2026-11-28 改成 Clash Verge「连接」页那样的一张表）：顶部 运行中/已结束 切换 + 过滤框，表头可点击排序，斑马纹行，同主机连续行只写一次主机名；列 = 主机 | 显卡（GPU0 胶囊+型号+利用率·显存）| 实验（名字+阶段+一句话说明）| 进度条+说明 | % | 开始 | 预计结束（已结束页：结束）；点一行展开命令/目录/日志。
- 真服务器验证过（只读）：shang 上的 RT-DETR（总轮数在 include 的配置里，按每轮 eta 推算）、msh3/msh4 上的自定义 dehaze.py（每机 2 个实验、各自 cwd 和日志、GPU 归属、`update n/N`）。WSL 假 nvidia-smi 也跑通。**没验证**：多用户裸机（非 root 读不到别人的 fd，靠 compute-apps）、Windows 主机（直接跳过）、torchrun 多卡、真实 BasicSR/MMagic 日志。
- **一句话实验说明（可选模型，2026-11-28）**：进度仍不用模型；每个实验提取成功一次说明就存进记录（`note`），不再重复提取，失败按 15 分钟×次数退避、最多 8 次。页头「说明：xxx」菜单选 Haiku（`claude -p --model haiku --effort low --tools ""`）/ GPT-6-Luna（`codex exec -m gpt-6-luna -c model_reasoning_effort="low" --ignore-user-config -s read-only --ephemeral -o 文件`）/ 关闭（设置项 `exp_ai`，默认 haiku）；选的命令行没装就自动换另一个。代码 `py\majing\core\expnote.py`（提示构造、密钥打码、找命令行、自动加 PATH、清理输出）+ expmon 的 `_note_loop`（一次只跑一个）。**省 token**：提示只有 命令（路径缩短）/启动器/目录末两级/配置（去注释、有信息的键优先，≤1000 字）/日志开头（去时间戳、警告、进度条、重复，≤700 字），约 250 字符；claude 调用带环境变量 `CLAUDE_CODE_DISABLE_AUTO_MEMORY / DISABLE_CLAUDE_MDS / DISABLE_NONESSENTIAL_TRAFFIC`（默认开销约 1170→650 token），codex 带 `--ignore-user-config`；在临时空目录里跑、不存会话。**命令行找不到**：先查 PATH，再查 npm 全局目录、~/.local/bin、VS Code/Cursor 的 Codex 扩展目录等，找到就把目录加进当前进程 PATH 并写进用户环境变量 PATH（HKCU\Environment，广播 WM_SETTINGCHANGE）。限制 50 字以内（用户 2026-11-28 定）：模型写超 `MAX_LEN`(50) 就让它自己压缩重写一次，不做硬截断（截出半句很难看），界面一行放不下自动省略；提示词改了要加 `expmon.NOTE_V`，旧说明才会重新生成。真验证：msh4 上两个真实实验，Haiku 约 6 秒、GPT-6-Luna 约 20 秒，重复扫描不再提取。**没验证**：真实注册表写入（测试用假 winreg）、命令行没登录时的界面提示、打包版 exe。

- **订阅 + 邮件通知、账号编辑（2026-11-28）**：实验表最右一列是铃铛，点开确认框（「订阅这个实验？」）→ `api.exp_subscribe(id,on)`，订阅时先查码境账号有已验证邮箱（没有就提示去设置绑定）。实验结束（`_finish`）时若 `rec["sub"]`，排进 `_mail_loop` 调 `account.notify_experiment` → 码境服务器 `POST /api/notify/experiment` 给账号已验证邮箱发固定模板邮件；记录里 `mail`=pending/sent/failed、`mail_err`，已结束的行铃铛位置显示邮件状态；`no_email/email_unverified/unbound/unsupported/...` 不重试，网络/限频/服务器错误按 1/5/15/30/60/120 分钟重试最多 6 次；工具箱重启后 pending 的会接着发（服务器按实验 id 去重，不会重复）。只有工具箱在运行（含托盘）时才会发。设置页码境账号卡片多了「编辑」：头像（本机裁成 256 正方形压到 300KB）、用户名、签名、邮箱（发验证码→输入验证码），全部用 CoderLand 现成接口（`account.py` 的 `detail/set_username/set_bio/set_avatar/email_send/email_verify`）。**服务器侧只新增了 `/api/notify/experiment`**（`/opt/coderland/server.py`，补丁、接口约定和回滚见 `deploy\account-api\`；2026-11-28 经用户授权直接在服务器上改并重启了 coderland 服务，备份 `server.py.bak-expnotify`，git 工作区在改动前是干净的、改动没提交到服务器 git）。真验证过：真账号读详情、真发一封测试邮件、重复 id 去重、非法参数 400；订阅流程用桩测了 成功/不可重试/可重试/重启补发。**没验证**：真实实验结束触发邮件（要等一个订阅的实验真的跑完）、头像上传、改用户名/邮箱的真服务器调用、打包版 exe。

## 日志档位 + 上传日志（2026-12-05，2.0.112）
- 设置 → 日志：档位 关闭/日志/调试（设置项 `log_level`，立即生效不用重启；`majing\log.py` 的 `apply_level`）。**打包版默认「日志」(INFO)，源码版默认调试**；写 `%APPDATA%\MajingToolbox\app.log`（3MB×2 份旧的），源码版写 `toolbox\logs\debug.log`。`wrap_api` 现在打包版也套：调试档记每次接口调用，任何档位下 ok:false 和异常都记。SSH 握手被掐断这类偶发错误（banner/negotiation/WinError）在「日志」档就记（带第几次尝试、是否经跳板）。
- 上传：`py\majing\core\logupload.py`（点按钮才传；取最近约 2MB → 再打码一遍 password/token/私钥块 → gzip+base64 ≤190KB → `account._call POST /api/toolbox/log`，要登录码境账号）。API：`log_info / log_set_level / log_upload / log_open`。
- **服务器侧（2026-12-05 经用户授权，已部署并重启 coderland）**：`deploy\account-api\patch_logs.py`（备份 `/opt/coderland/server.py.bak-toolboxlog`；回滚=放回备份重启）。日志存 `/opt/coderland/data/toolbox-logs/<用户名>-<账号id>/<时间>-v<版本>-<档位>.log.gz`（0600，每账号留最近 40 份，限频每小时 12 次）。**看日志**：`ssh worker 'zcat /opt/coderland/data/toolbox-logs/*/<文件>'`。真联调通过（用户真账号上传一条测试内容、服务器核对后已删）；**没验证**：打包版 exe 里的实际写日志/上传、真实 SSH 握手被掐断时日志里的样子。
- 注意：新增了 gzip/glob/platform 等标准库导入，运行时 id 变了，2.0.112 是连整包一起发的（37MB）。

## coderland 命令行（2026-12-05，2.0.113，给 Agent 用）
- 安装版工具箱自带 `coderland` 命令（新开终端生效）；源码里 `python py\coderland.py <命令>`。**入口**：`py\coderland.py`（源码）、`boot.py`（exe 名以 coderland 开头或第一个参数是 `--cli` 就走 `majing.cli.main`，且不写 `.launching` 标记）。代码在 `py\majing\cli\`：`__init__.py`（argparse 中文化、`_Parser`、`_parse`、错误统一输出）、`base.py`（CliError/EXIT/Ctx/表格/unwrap）、`c_hosts.py c_remote.py c_exp.py c_tools.py c_sys.py`（各命令组）、`guide.py`（总览 + 完整教程 `coderland guide`）、`setup.py`（装/卸 coderland.exe + PATH）。
- **为什么要单独的 exe**：onefile 打包的 GUI exe 在终端里没有输出、也不能等它结束。安装目录里放 `coderland.exe` = 同一个 exe 的拷贝，只把 PE 可选头的 Subsystem（偏移 +68）改成 3（控制台）；旁边 `coderland.stamp` 记来源 exe 的大小/mtime，对不上就重做。装的时机：`installer.install` 末尾、每次启动安装版（main.py 后台线程 `cli_setup.ensure()`，更新换了 exe 后跟着重做）。PATH 写 HKCU\Environment（免管理员）并广播 WM_SETTINGCHANGE；`coderland self uninstall` 或设置项 `cli_enabled=false` 关掉；卸载工具箱时 `installer.uninstall` 也会清。**boot.py 改了 → 运行时 id 变 → 这版是整包发布。**
- **输出约定**：结果在 stdout、进度/提示在 stderr；`--json`（或环境变量 CODERLAND_JSON=1）出一行 JSON，失败 `{"ok":false,"error":{code,message,hint}}`；退出码 0 成功 / 2 用法 / 3 要 `--yes` / 4 找不到 / 5 连接认证 / 6 网络账号服务器 / 124 超时 / 70 自身错误；`exec` 例外：远端退出码原样传回、自身错误 255。每个错误都带 hint。argparse 的坑：①`nargs='*'` 位置参数会吞后面的词 → `exec` 用 `_norm_exec` 整理成 `选项 主机 -- 命令`；其它命令用 `parse_intermixed_args`（选项和位置参数可混写）；②`parse_intermixed_args` 内部 `format_usage()[7:]` 去 "usage: " 前缀，中文前缀只有 3 字会吃掉 prog 开头，所以解析前先把 `cur.usage` 定死。
- **覆盖的功能**：hosts（list/show/add/edit/rm/check/key，支持 `--cmd "ssh -p …"`、`--jump`、密码走 `--password-stdin/-env`）、exec、fs（ls cat write mkdir mv cp rm restore upload download find grep archive extract；rm 默认进回收目录、要 `--yes`）、sysinfo、gpu、exp（list/show/log，**只读**，数据来自工具箱后台扫描）、ppt fix、convert/ffmpeg、security check/fix、doctor、account、log（path tail level upload）、feedback（上传日志+说明）、settings（只开放 download_dir/log_level）、update check、self、version、guide。**刻意没做**：密码保险库（不让 Agent 读密码）、实验订阅/改记录（界面进程在用同一份 experiments.json）、共享本机、IP 池编辑、WebRTC 检测（要浏览器环境）。`settings.py` 现在按文件 mtime 重读，界面进程和命令行进程互不覆盖。
- **PATH 对旧进程不生效（2026-12-05 用户踩到，在他机器上实测）**：资源管理器的环境和注册表对不上——改了用户 PATH 后广播 WM_SETTINGCHANGE 没用，**重启资源管理器也没用**（新进程连用户 PATH 都没有，只有 18 项系统目录），所以 Win+R/开始菜单开的终端找不到 coderland（Claude 应用里的 pwsh7 是单独刷新的所以能用）。唯一在这台机器上验证有效的是在终端里手动 `$env:Path = Machine + ';' + User`。因此 `setup.add_profile` 在两个 PowerShell 的 `profile.ps1`（Windows PowerShell 5.1：`Documents\WindowsPowerShell`，7：`Documents\PowerShell`；Documents 取已知文件夹，可能被重定向）里写一小块，两头有标记：每次开 PowerShell 时“PATH 里没有安装目录就补上”。只追加、不改用户已有内容（保留 BOM/CRLF），幂等，没装的 PowerShell（目录都没有）不凭空建，非 ASCII 的安装路径不写（5.1 读无 BOM 文件按系统编码）；卸载/`self uninstall` 时只删这一块。**cmd 不受影响**（没做）。另外 `setup.link_shim` 在 `WindowsApps` 放了个硬链接——对这台机器的旧环境没用（它的 PATH 里没有 WindowsApps），对别的机器是无害保险。探测“资源管理器进程里的 PATH”要读 PEB（`NtQueryInformationProcess`+`ReadProcessMemory`，偏移 +0x20→+0x80/+0x3F0），`explorer.exe 文件` 是在自己进程里执行，测不准。 **转发文件修复（2026-12-05，用户实测有效；先做过设置页按钮，用户嫌多余，改成自动）**：`setup.run_admin_shim` 用 `ShellExecuteExW("runas")` 拉起 UAC，以管理员身份跑本程序的 `--cli self admin-shim`（GUI exe 窗口隐藏，等最多 90 秒取退出码，取消 UAC 返回 `cancelled`），在 `C:\Windows` 写 `coderland.cmd`（`setup.shim_cmd_text`：`if not exist` 目标就报 9009，否则转调安装目录里的 coderland.exe，装在默认位置用 `%LOCALAPPDATA%` 形式，更新不会过期）。C:\Windows 在任何终端的 PATH 里，所以已打开的终端也立刻可用、不用重启。**自动触发**：`main.py` 启动线程里 `ensure()` 之后 `setup.auto_fix_shell()`——等 8 秒（界面出来后）、仅当“转发文件没有/不是最新 **且** `env_stale()`（资源管理器进程的 PATH 里没有安装目录，读 PEB 判断）**且**设置项 `cli_shim_tried` 没记过”才弹一次管理员确认，弹之前先记 `cli_shim_tried=True`，所以拒绝/失败后不再自动弹；环境没问题的机器不会被打扰。想重试：管理员终端里 `coderland self admin-shim`，或删掉 `cli_shim_tried` 重启工具箱。卸载工具箱时尝试删转发文件（没管理员权限就留着，里面有“找不到就提示”）。**UAC 这一步没法自动测**（安全桌面，我点不了；用户手动点按钮版本验证成功过），触发条件用桩测过 5 个分支。 `coderland self admin-shim [--remove]` 是同一功能的命令行入口。**UAC 这一步没法自动测**（安全桌面，我点不了），转发文件本身在 5.1/cmd 里测过（输出、退出码、找不到时的 9009）。
- **Git Bash（MSYS）会改写 /xxx 参数（2026-12-05，别的 Claude 会话反馈）**：coderland.exe 是原生 Windows 程序，从 Git Bash 调用时 `/media/x` 会变成 `C:/Program Files/Git/media/x`，`/tmp/x` 变成 `C:/Users/xx/AppData/Local/Temp/x`（`/tmp` 是单独的挂载点，不在 Git 根目录下），远端 Linux 找不到。`base.fix_msys_args`（在 `_parse` 末尾调，只对 `fs`/`exec`，且只在有环境变量 `MSYSTEM` 时）按 `mount` 命令输出建反向表还原**远端路径参数**（path/src/dst/paths/remote/remote_dir/root/cwd、exec 的命令词和 `--env` 值）；本地路径（upload 的本地文件、download --to、write --file）不动；盘符挂载（/c）不收；根目录之下的子挂载（/bin）不收（按根目录还原得到 /usr/bin/x 才准）。注意 `EXEPATH` 可能带 `\bin` 后缀，不能直接当根目录。还原后仍是盘符形式的远端路径找不到时，报错里带上收到的路径并提示 `MSYS_NO_PATHCONV=1` 或双斜杠写法。同一反馈里的中文乱码：stdout/stderr/stdin **不是真控制台**（GetConsoleMode 失败：管道、mintty、winpty）就一律 UTF-8，原先用 isatty 判断，Git Bash 的伪终端会被当成终端而按 GBK 输出。测试时在 Git Bash 里**别加** `MSYS_NO_PATHCONV=1`（那会掩盖这个问题）。
- **`fs upload` 的并发与续传（2026-12-05，另一个 Claude 会话要传 290GB 数据集提的需求，用户确认要做续传和并发）**：新模块 `py\majing\core\xfer.py`（只给命令行用，界面仍用 `sshhosts.upload`）。一次上传复用连接（`_Conns`，串行建连，断了自动重连），每个 worker 线程独占一条 SFTP 通道（`--parallel` 1~8，默认 4；`--connections` 1~4，默认 1）；每个文件先写 `原名.cl-part`，传完 `stat` 核对大小再 `posix_rename`，所以正式名字一定完整。`--resume`：远端同名且大小一样且远端 mtime ≥ 本地 mtime-2s → 跳过；否则读 `.cl-part`，断点前最后 1MB 与本地一致才从断点接着写（`r+` 打开 + seek），不一致从头；`--skip-existing`/`--overwrite`/默认 rename（同名加序号，文件夹也加序号）。规划阶段每个远端目录只 `listdir_attr` 一次（不逐文件 stat）；写请求 128KB（paramiko 默认 32KB，`SFTPFile.MAX_REQUEST_SIZE`），刚开始就遇到无 errno 的 IOError 退回 32KB；失败重试 4 次（本地读错/远端拒绝不重试），最后汇总失败列表 → `E_REMOTE`（`error.failed`），退出码 1。**实测**（Win11 Wi-Fi → worker 千兆）：全新上传 150MB 约 94 MB/s；续传 130MB 约 72–76 MB/s；600 个 0.5MB 文件单路 45、4 路 71、8 路 81 MB/s；`--connections 2` 没有额外提升；真实中断（强杀进程）后续传 md5 一致；断点处数据被破坏会自动从头重传。**观察到但没查清**：测试中出现过两次持续的极慢（~3 MB/s，一次 145MB 后卡住、一次续传 214MB 用了 71 秒），随后又恢复正常，和代码路径无关（同一路径复测正常），疑似网络（Wi-Fi）或 worker 磁盘写回的偶发停顿。**下载同样支持（同一天做的）**：`xfer.download` 复用同一套驱动 `_run`（并发、重试、进度、汇总都共用），`_plan_down` 规划（远端目录树用一条 `find -L -printf` 列完，失败退回逐层 `listdir_attr`；本地文件名过 `_safe_name`：非法字符换 `_`、去结尾点和空格、避开 CON/NUL 等保留名；`rename` 模式同名加序号），`_get` 用 paramiko 的 `prefetch(size, max_concurrent_requests=max(64, 512//parallel))` 并发读、写本地 `.cl-part`、核对大小后 `os.replace`；续传先比对本地 `.cl-part` 断点前最后 1MB 与远端同段。实测：单个 400MB 文件 100 MB/s；强杀后续传 204MB 用 2.3 秒、md5 一致；600 个 0.5MB 文件 `--parallel 1/4/8` 约 15 秒 / 7.6 秒 / 5.0 秒；Windows 非法文件名（`a:b?c.txt`→`a_b_c.txt`、`CON.txt`→`_CON.txt`、`trail. `→`trail`）正常。**间歇性极慢的真正原因（2026-12-05 查到）**：`sshhosts.connect` 同时去连地址池里所有地址、谁先连上用谁；worker 的首选地址（内网 192.168.1.105:22）握手偶尔被对方 sshd 掐掉（`Error reading SSH protocol banner`，与另一个会话看到的 `drop connection ... past MaxStartups` 吻合），备用地址 `ssh.zuicat.cn:22222`（对端 IP 198.18.x = Clash 假 IP，绕代理）就抢先赢了，之后整次传输只有 ~3 MB/s——连续建连 10 次里有 2 次是这样。`xfer._connect_best`：赢的不是首选地址、而首选地址 TCP 还连得通就关掉重连（最多 4 次），修复后连续 14 次都走内网。**这个问题在共享的 `sshhosts.connect` 里没改**（界面也受影响；建议：地址错开 0.5 秒再试、首选地址握手被掐时先重试一次；还有后台检测限并发——别的会话提的 item 6，用户没确认，等决定）。没做：`--verify`（传完远端校验和）、`--pack`（tar 流式小文件）、共享 `connect` 的连接策略（见上）——对方会话提过，用户只确认了续传和并发。
- **借鉴 LocalSend 的思路（2026-12-05，用户要求“下载源码、分析、只借鉴思路”，没有搬代码）**：LocalSend（https://github.com/localsend/localsend，Apache-2.0；Rust 核心 `packages/core` 实现协议 v2.2/v3，Flutter 界面，Rust CLI）的局域网互传协议：UDP 组播 224.0.0.167:53317 广播 JSON（alias/version "2.2"/deviceModel/deviceType/fingerprint/port/protocol/download，重复 3 次，间隔 100/500/2000ms，UDP 上不回应，回应是对广播者发 HTTP `POST /api/localsend/v2/register`）；HTTPS 53317，设备自签 RSA-2048 证书，指纹=证书 DER 的 SHA-256 大写十六进制，对方按指纹认人；`prepare-upload`（files: id/fileName/size/fileType/sha256?/preview?/metadata{modified,accessed}）→`{sessionId, files{id→token}}`→按文件 `upload?sessionId&fileId&token`→`cancel`；403 拒绝、409 占线、401/429 PIN（每 IP 连错 3 次锁）；浏览器收发用 `assets/web` 的 HTML。它**没有**协议层的断点续传（没有 Range）和并发策略。用户决定不做互传功能，只借鉴三点：①`xfer._safe_name` 按它的 `util/filename.rs` 补全（NFC 归一、所有控制字符、结尾点/空格→`_`、保留名加前缀、255 字节截断并给 `.cl-part` 留余量、空名→untitled）；②`base.clean_line/clean_text`（借自 `cli/src/sanitize.rs`）：远端来的字符串打到终端前去掉控制字符（ESC、DEL、C1），套在 `table`/`kv`、`fs find`/`grep`、`exp log` 的文本输出里；`exec`/`fs cat` 是原样输出不动，`--json` 不受影响；③`sshserver._Limiter`（借自 `connection_limit.rs`）：共享本机的 SSH 服务同时连接总数 ≤64、同一来源 ≤8，回环地址（中转的访客都从 127.0.0.1 进来）只计总数。另外顺手：管道输出行尾改成 `\n`（原来 Windows 的 `\r\n` 在 Git Bash 里给 cut/awk 带 `^M`）。源码在会话暂存目录里，没入库。
- **SSH 连接策略改为内网优先、内网不行再公网（2026-12-06，2.0.122）**：共享的 `sshhosts.connect` 不再把内网和公网同时竞速，而是按 `ordered_addrs`（RFC1918 内网 IP 在前、其余保持原顺序）先直连内网（不做单独的 TCP 探测——Clash/Mihomo TUN 会对任何 IP 假 connect 成功 10ms 然后挂起 5s 才 FIN，且真在内网时会给 sshd 多造一条未认证连接），TCP/banner 超时收短到 2 秒（经跳板时放宽）；握手被 sshd 瞬间掐断（`<1s`，如 MaxStartups）快速重试最多 4 次（间隔 0.35/0.7/1.05s），等满超时（不在内网或 Clash TUN 挂起）不重试、~2s 立刻切公网；多个公网地址之间仍竞速；内网认证失败时仍会再试公网（防别的局域网同 IP 误判），公网也不通才报认证错。`probe_all` 同样内网优先且收短内网 banner 超时；`_explain` 把 banner 超时翻译成“连接超时”；`xfer._connect_best` 去掉会被 Clash TUN 误判的 `_tcp_ok` 环回重试，直接复用 `sshhosts.connect`。实测：不在内网+Clash TUN 下 `worker` / `xfer` ~2.47s 切公网、`msh4` 经跳板 2.85s；真局域网 IP 0.09s 直连不碰公网、连续 2 次握手被掐 1.06s 内仍重连内网成功。
- 命令行的调用也写进工具箱日志（密码参数打码）；意外异常 → `E_INTERNAL`，提示 `coderland feedback`。
- **验证过**（2026-12-05）：源码版对真主机 worker 的 hosts/exec（超时、cwd、env、stdin、退出码）/fs 全部子命令/sysinfo/gpu；exp list、convert（图片）、security check、doctor、log、settings、update check、account status、各组 --help；打包版 `coderland.exe` 控制台输出、管道、退出码、启动约 1.1 秒；PATH 增删可完全还原。**没验证**：真实安装包→安装→自动装 coderland→新终端里直接敲命令的整条链路、ppt fix、hosts add/edit/rm 对真 ~/.ssh/config 的写入、`fs extract`、`account login` 的真授权、`feedback` 真上传。

## 一键装 VS Code Server（2026-11-24，未发布）
SSH管理右上角 `</>` 按钮 → `py\majing\core\vscserver.py`：读本机 `code --version` 的提交号 → 本机下载 `update.code.visualstudio.com/commit:<提交>/server-linux-<架构>/stable`（缓存在 %APPDATA%\MajingToolbox\vscode-server）→ SFTP 上传 → 服务器解压到 `~/.vscode-server/bin/<提交>/` 并清掉卡住的安装锁。只支持 Linux 主机。事件 `vsc:progress` / `vsc:done`。测试用 `MAJING_VSC_URL` 指到本地 http 服务 + WSL。真微软下载、真服务器未验证。本机 VS Code 更新后提交号会变，要再点一次。

## SSH 文件页压缩/解压、命令行多会话、中文乱码（2026-11-24，未发布）
- 文件页右键：压缩为 ZIP / TAR.GZ、解压到“同名文件夹”/当前文件夹（`sshhosts.fs_archive/fs_extract`，在服务器上做）。zip 优先用服务器的 python3 解/压：解时按 cp437→UTF-8/GB18030 还原没有 UTF-8 标志的 GBK 文件名并防 zip-slip，压时给中文名打 UTF-8 标志（Info-ZIP 在 POSIX 语言环境下不打，Windows 里会乱码）。解压不覆盖已有内容，可 Ctrl+Z 撤销。
- 命令行：一台主机可开多个会话（`TermPane` 管标签、`TermSession` 各自一个 xterm + 一条 SSH 通道，最多 8 个）。
- 中文乱码三处：① 终端按登录 shell 的 `locale charmap` 选解码（GBK→gb18030；POSIX 无语言→开 shell 时要求 LANG=C.UTF-8，服务器拒绝环境变量就补发 export）；② paramiko 严格按 UTF-8 解文件名，GBK 名字会让整个目录读不出来 → `_patch_paramiko_names` 改成 GB18030 兜底显示 + `_RAW` 记原始字节，路径还原成原字节，重命名/删除/下载照常；③ 上面的 zip 处理。
- Windows 主机终端乱码（“鍏”“鎴”那种）：exec 通道里 `chcp` 报的代码页（常 936）≠ 交互 shell 实际输出（ConPTY 常是 UTF-8）。`_TermCodec` 在第一次出现非 ASCII 字节时判一次：合法 UTF-8 就按 UTF-8，否则按代码页，之后固定；输入也用同一个编码。Linux 不猜。
- 测试：WSL Ubuntu 真 Linux 跑通（含 GBK 命名的 zip、zip-slip、重名序号、坏包）。真服务器、真终端里 locale 为 GBK/POSIX 的场景没验证。

## 服务器没有 SFTP 的一键修复（2026-11-24，未发布）
- 现象：命令行/GPU 采样正常，文件页报 “EOF during negotiation”。msh2/msh3 是 Ubuntu 20.04 容器 + 自编译 sshd（/usr/local/openssh），`Subsystem sftp /usr/lib/openssh/sftp-server` 指向的文件不存在。
- `sshhosts._session` 开 SFTP 失败但连接还活着 → **自动**静默修复（`_auto_fix_sftp`，用户要求不要按钮不要提示；同一台 10 分钟内只自动试一次）→ 修好就重连；修不好抛 `NoSftp`，文件页只显示一条带原因的普通错误。（`ssh_fix_sftp` 接口还在，界面没用。）脚本：从 sshd 主进程找 sshd 程序和配置文件 → 找得到 sftp-server 就指过去，找不到就用 `internal-sftp`（不装任何包）→ 备份配置 → 在第一个 Match 之前写入 → `sshd -t` 与 `sshd -T` 校验（不过就还原）→ `kill -HUP` 主进程 → 再试一次真开 SFTP。要 root（或免密 sudo）。
- GPU 采样等只跑命令的地方用 `sshhosts.exec_client`（不开 SFTP），所以没 SFTP 的主机也能采样。
- 测试：WSL + 假 sshd 跑通 4 个分支；真服务器上的修复**没跑过**（要用户在文件页点按钮）。

## 新布局 demo：顶部功能栏 + VS Code 式工作区（2026-11-24，未发布，试用）
- 设置 → 外观 →「新布局（试用）」切「顶部栏」（设置项 `layout_demo`；浏览器里调试用 `?layout=ide` / `?layout=side`）。现在**默认就是顶部栏**（`layout_demo` 没设或为 true），设置里可切回侧边栏；顶部栏里每项只显示两个字（`App.tsx` 的 `SHORT`，悬停显示全名）。`App.tsx` 里 `top` 为真时渲染顶部一行导航 + 整块内容区，SSH 页收到 `ide` 属性。
- **SSH 页新布局（2026-11-27 定型）**：试过把整块 VS Code 工作台（monaco-vscode-api）嵌进来，bug 太多（搜索服务把远程目录整棵索引拖慢展开、状态栏/标题栏布局、拖出下载等），**已整体撤掉**，回到自己的轻量方案：`web/src/ide/`（`ide-pane.tsx` 一台主机一份：左资源管理器 `explorer.tsx`、右上 Monaco 编辑器标签页 `editor-panel.tsx`、右下停靠终端；`monaco.ts` 是 monaco-editor 0.52 的装配，`file-icon.tsx`+`seti/` 是文件图标）。要用完整 VS Code 就点主机头部蓝色「VS Code」按钮 → `api.open_vscode(alias)` 调本机 `code --folder-uri vscode-remote://ssh-remote+<别名>`（走本机 Remote-SSH，别名来自 ~/.ssh/config，所以要先同步过）。主机头部：别名、`SysInfoBadge`、说明、`SysInfoBar`（CPU/内存/硬盘/数据卷）、VS Code 按钮、系统终端按钮。左边主机列表宽 244。
- **这几个文件是从 Claude 会话记录里重放 Write/Edit 恢复的**（撤销嵌入时本地没有旧版副本），可能和撤销前最后一版有细微出入。**没验证**：VS Code 按钮真点击、上传按钮/拖入上传、Monaco 打开-编辑-Ctrl+S、打包版 exe。拖出下载的后端（`api.ssh_drag` / `vclip.drag`：`DoDragDrop` 必须在界面线程、数据对象建在专用 STA 线程用 `CoMarshalInterThreadInterfaceInStream` 带过去、`ClipSource.prefetch` 用一条 `find -printf` 提前列清单）还在，**前端没接**，单文件验证过，文件夹没查清。
- **教训（嵌入 VS Code 时踩的）**：`monaco-vscode-search-service-override` 的默认搜索服务启动时递归索引整个工作区，在远程主机上瞬间几千次 `ssh_ls` 占满 SFTP 通道；定位方法：CDP `Debugger.enable` + `setAsyncCallStackDepth(128)` + 在 `pywebview.api.ssh_ls` 包装里写 `debugger;`，看 `Debugger.paused` 的 `asyncStackTrace`。**并发坑仍适用**：paramiko 的 `SFTPClient` 不能被多线程同时用，`sshhosts._lease(alias)` 每次借一条独立的 SFTP 通道（最多借 4、缓存 2，因为 sshd 默认 `MaxSessions=10`）。WebView2 的权限请求全部放行（`api.allow_clipboard_read` 里的 `PermissionRequested` 处理器，不弹任何权限框）。
- **VS Code Server 自动安装 + 镜像（2026-11-26）**：连上主机后（`sshhosts.on_session` 回调，长连接第一次建好）后台自动装（`api._auto_vsc` → `vscserver.install`，已装好的几秒就过；非 Linux/本机没有 VS Code/失败都静默，失败 30 分钟后重试，一次只装一台；测试用 `MAJING_NO_AUTO_VSC=1` 关掉），主机头部有一行小字显示进度，手动安装按钮已删。服务器装好后自带 ripgrep，搜索更快（路径随版本变：旧版 `node_modules/@vscode/ripgrep/bin/rg`，1.148 起是 `@vscode/ripgrep-universal/bin/linux-x64/rg`，`fs_search_text` 的探测两种都认）。2026-11-26 在 msh4 上完整跑通过：镜像下载→上传→解压→校验，128 秒，占 692MB。下载：先 `https://www.zuicat.cn/toolbox/vscode-server/<提交>/vscode-server-linux-<架构>.tar.gz`（码境服务器预取的镜像），404 就回退微软；支持断点续传和自动重试（`.part`，跨源通用），装完清掉旧版本缓存。**镜像在码境服务器（`ssh worker` 主机名就是 zuicat，与发布通道是同一台）**：`deploy/vsc-mirror/`（vsc-mirror.py + systemd timer `tb-vsc-mirror`，每天 04:30 预取最新稳定版 x64+arm64，保留 4 个版本，**是服务器主动预取不是按请求触发**；用户的 VS Code 版本不在里面就回退微软，可手动 `vsc-mirror.py commit <40位提交号>` 补）。nginx 没改（`/toolbox/` 本来就是静态 alias）。**该服务器的 Clash（Clash Verge Rev，mihomo+TUN）此前把 4 个 VS Code 下载域名指到代理，2026-11-26 已改直连**：改的是 Clash Verge Rev 的 profile 覆写（rules 覆写，持久）和运行时 `clash-verge.yaml`，经 `PUT /configs?force=true`（unix socket `/tmp/verge/verge-mihomo.sock`）热加载；备份是同目录 `*.bak-20261126-msdirect`；服务器到微软从 ~0.13 提到 ~0.4MB/s（校园网出口上限）。国内没有 VS Code Server 的镜像（阿里/清华/腾讯/npmmirror 探测都是 404；Azure 中国 CDN 在这台电脑上连不上）。
- **上传速度（2026-11-26）**：`sshhosts._connect_one` 连上后把 TCP 发送缓冲 `SO_SNDBUF` 设成 8MB。Windows 默认缓冲下 paramiko 上传（本机→服务器）只有 ~28MB/s（CPU 只用三成、在等对端；`sftp.put`/pipelined/NODELAY 都没用），放大后 622 实测 2GB 用 23 秒≈89MB/s（和原生 scp 一致）。上传在 SSH 页资源管理器里（`ide/explorer.tsx` 的上传按钮 + 拖文件进窗口的 `files:ssh` 事件）。测上传用 622 的 `/D:/Desktop/_uptest`，测完要删。
- 主机列表：连得通的在上，其中按总显存从大到小排（`ssh.tsx` 的 `vram`）；**不显示地址**（用户明确不要），每项只有名字/徽章、显卡型号、GPU 和显存两条（字号比最初大约 +1px）。

## 托盘 + 单实例 + 启动动画（2026-11-24，未发布）
- **关闭窗口 = 缩到托盘继续运行，托盘右键“退出”才真退出**（`py\majing\tray.py` + `main.py`）。托盘是 ctypes 自写的：独立线程里一个隐藏的顶层窗口（类名 `MajingToolboxTray`，不能用 HWND_MESSAGE，它收不到 `TaskbarCreated`，资源管理器重启后要重新加图标）；左键=打开，右键=原生菜单（打开/退出）。`main.py` 的 `closing` 处理器：`window.hide()` 并返回 False；第一次会弹气泡提示（设置项 `tray_tip_shown`）。托盘没起来（`tray_icon._added` 为假）就退回老行为（有任务在跑才确认）。退出（`really_quit`）：有任务在跑先把窗口叫出来确认 → `tray.remove()` → `window.destroy()`；`webview.start` 返回后 **`os._exit(0)`**（不然后台线程会拖住进程约 10 秒，期间托盘窗口还在，再点开会叫不回来）。更新重启路径 `api._update_once` 在 `os._exit` 前也调 `tray.remove()`。
- **单实例**：命名互斥量 `Local\MajingToolbox-<key>`，key = sha1(APPDATA + 程序目录)，所以测试时把 APPDATA 指到临时目录就不会和用户正在用的那个冲突。第二次启动 → `signal_existing` 给托盘窗口发注册消息 `MajingToolbox.Show` → 旧窗口 show + `api.win_front()`，自己退出；`--after-update` 启动最多等旧进程 15 秒释放互斥量。
- **启动动画**：`web\index.html` 里 `#splash`（内联 SVG + CSS，页面 JS 加载前就显示）。图形来自 `brand\SVG-02.svg`（前 4 个 path 是 LOGO 四块，飞入拼合；后 7 个是“码境”，从左往右擦出）；SVG-05 的字是 CODERLAND，别用。生成脚本不在库里：改动画直接改 index.html 里的 CSS。`App.tsx` 在界面就绪后、且动画已放满 1.1 秒（从 `window.__splashT0` 算）再淡出并 `remove()`，同时按真实主题校正深浅色（先按系统深浅色猜）；`?nosplash=1` 可跳过（浏览器调试）。只在启动时出现，从托盘叫回不会重放。**启动时不闪系统标题栏（2026-11-24）**：`create_window(hidden=True)` 先藏着创建；`main.py` 的 `reveal_when_ready` 线程等窗体句柄和 WebView 控件建好，先 `api.win_borderless(True)`（`_hwnd()` 在窗口还藏着时退到 `window.native.Handle`）、把 WebView 的 `DefaultBackgroundColor` 设成开屏底色，再 `window.show()`。试过“全透明（Opacity=0）显示→渲染好再不透明”：不行，WebView2 把透明窗口当被遮挡、不出画面；也别让动画等后端触发（`__splashGo` 在页面里立刻调；曾因 `location.protocol` 判断写错，动画在窗口还藏着时就放完，用户只看到后半段）。**测开屏动画别拿窗口左上角抓屏**：LOGO 在窗口正中（约 y=585 物理像素），抓错区域会误以为动画没出来；用 CDP 读 `#splash` 状态 + `performance.timeOrigin` 对齐屏幕帧最可靠。`main.py` 的 `_dark_theme()` 让窗口初始底色与动画一致，避免深色主题启动时先闪一下白。
- 测试：真窗口里验证了——关闭→窗口隐藏进程还在；第二次启动→退出码 0 且叫回窗口；托盘右键菜单出现（3 项）、选“退出”→进程约 2 秒内结束、托盘窗口消失；动画帧截图（拼合→码境擦出→副标题）。**没验证**：托盘图标在任务栏里的真实样子、气泡提示、鼠标真点菜单（测试里是给菜单窗口发消息选的）、有任务在跑时退出的确认框、打包版 exe、资源管理器重启后图标恢复。注意别用键盘事件测托盘菜单（会发给前台的别的窗口），向菜单窗口 `#32768` 发消息即可。

## 共享设备：9 位用户 ID / 用户名双路由 + 无密码弹窗授权 + 长期开启记忆（2026-12-10 升级，原 2026-11-25）
- **用户 ID（设置页可见可复制）**：每台设备由持久化 Ed25519 主机密钥 `%APPDATA%\MajingToolbox\share_host_ed25519` 推导固定 9 位数字用户 ID（`100000000–999999999`，重启不变、无法冒充，公式客户端与 `tb-relay` 一致；兼容旧版 `d`+8hex）。`web\src\pages\settings.tsx` 的 `UserIdCard` 随时展示并提供一键复制（`api.share_device_id()`）。
- **角色拆分与弹窗**：点共享图标弹出「共享设备」双页签（`web\src\pages\ssh.tsx`：`ShareDialog`）：**我是被控** / **我是主控**。
  - **我是被控**（无密码、免登录）：短说明 + 「开启共享」按钮 + 一次确认弹窗，确认后显示固定远控命令 `coderland -ssh <用户ID>`（登录码境账号时同时显示 `coderland -ssh <用户名>`），底部有「长期开启」开关（`share_auto_start`）和「已授权用户」列表（支持一键「取消授权」`api.share_revoke`）。
  - **我是主控**：输入对方用户 ID、码境用户名或 `coderland -ssh <ID/用户名>` + 填主机备注（无需密码）→ `api.ssh_connect_share` 校验码境登录（未登录时弹窗内提供「去登录」一键跳浏览器授权，授权后自动续连）→ 触发被控端弹窗授权 → 保存备注 → 自动配置免密密钥。
  - **添加主机彩蛋**：`HostDialog` 的「SSH 命令」输入框（不写提示）静默兼容完整 `coderland -ssh <ID或用户名>`，识别后下面只显示「主机备注」（无密码框），连上后自动保存备注并配好免密密钥。
- **无密码 + 弹窗确认授权 + 长期开启例外**：
  - `tb-relay`（`deploy\share-relay\relay.py`，已备份并部署在 `worker` 的 `tb-relay.service`）核验主控码境凭证（`/api/auth/me`）拿到真实 `uid / username / display_name / avatar_url`：
    - 主动连接（`\x00cl2\x00<token>`，由 `connect_share` 发起，`auth_timeout=75`）转发 `relay-ask` 给被控端；后台检测/常规复用（`\x00cl2c\x00<token>`，`allow_ask=False`）仅已授权放行、**绝不弹窗**。
    - 被控端 `ShareServer._auth_relay_ask` 若该 `uid` 尚未授权，发出 `share:ask` 事件并由 `api._wake_window` 唤起窗口，全局 `ShareApprovalDialog`（`components/share-people.tsx`，挂在 `App.tsx` 最外层）弹出显示主控**头像与用户名**等待点击「允许连接 / 拒绝」（60 秒超时；并发同用户请求自动合并）。
    - 点击允许后，本次共享期间该用户不再弹窗，自动配置免密密钥（`_bindkey` 绑定公钥到主控码境账号 + 写 `~/.ssh/authorized_keys` + 同步 `[code.zuicat.cn]:41764` 到 `~/.ssh/known_hosts`），工具箱、原生 `ssh <备注>`、VS Code、Claude 均可免密直连。
    - **关闭后自动删除密钥 & 重开需重授权**：关闭共享 / 退出工具箱 / 崩溃恢复时，`cleanup_temp_keys()` **总是**删除 `~/.ssh/authorized_keys` 中共享期间新增的公钥（保留本机原有公钥）；未开「长期开启」时同时清空已授权列表，下次重开仍需重新点击授权。开启「长期开启」时，已授权用户及其已验证公钥持久化存在 `%APPDATA%\MajingToolbox\share_approved.json`，工具箱重启或重开后无需再次弹窗授权（取消授权或关闭「长期开启」时立即清除）。
- **被控双路由（ID / 用户名均可连）**：`ShareTunnel` 以 `_device` + 主机密钥公钥认证上线，并在 `tcpip-forward` 附带可选的本机码境凭证（`j:{"s":secret,"t":token}`）；未登录时只注册 9 位用户 ID，已登录时中转核实后同时注册码境用户名别名（两台电脑登录同一账号时互不顶掉各自的 9 位 ID 连接）。
- **`coderland -ssh <ID或用户名>` 命令行**（`py\majing\cli\__init__.py` + `c_hosts.py`）：主控在终端运行后自动检查码境登录（未登录提示并 3 秒后自动跳浏览器授权），交互填主机备注（无需密码），等待对方点击允许后自动保存 `~/.ssh/config` 并配好免密密钥（支持 `--alias`/`--shell`）。
- **验证过（2026-12-10）**：本地隔离中转 12 项端到端测试全通（免登录固定 9 位用户 ID、未登录拦截、静默检测不弹窗、弹窗收到真实用户名和头像、点击拒绝拦截、点击允许自动配免密密钥 + 原生 Windows `ssh.exe` `StrictHostKeyChecking=yes` 直连、已授权不再弹窗、关闭删临时密钥保留原有密钥且重开需重授权、被控登录码境后 ID 与用户名双路由均可连、长期开启退出清 `authorized_keys` 且重启后免重授权直连、单个用户取消授权立即生效、`coderland -ssh` CLI 端到端）；`worker` 线上 `tb-relay` 已备份并重启验证运行正常。**没验证**：公网经 SakuraFrp 隧道两台真机互连、打包版 exe 里的弹窗真机点击。
- 公网入口：SakuraFrp 节点 46 的 TCP 隧道 `tb_share_ssh`（code.zuicat.cn:41764 → 服务器 127.0.0.1:22301，systemd 服务 `natfrp-share`，启动脚本 `/root/frpc/natfrp-share-start.sh` 复制 natfrp-ssh 的写法）。SakuraFrp 账号令牌在服务器的 ini/进程参数里，**别打印、别写进仓库**（API `https://api.natfrp.com/v4/*`，Bearer 令牌）。
- 限制：不支持 `ssh -L/-J`（设备端内置 SSH 不支持端口转发）；中转处会解开会话再转发，不是端到端加密。
- **别拿真实设备/线上中转做破坏性测试**：本地测试一律用独立 `LISTEN_PORT` 的本地 `relay.py` + 临时 `APPDATA`/`USERPROFILE`/`CLAUDE_SSH_DIR` + 打桩 `AUTH_ME_URL`。
- **中转泄漏教训（2026-11-25，仍适用）**：`relay.serve` 必须用 `try/finally` 无条件关闭 `iface.up_tr` 和 `t`；公钥认证阶段必须等 `t.is_authenticated()` 后才进入会话循环，且探测阶段复用 `self.up_tr` 避免 OpenSSH 两阶段探测重复建连。
- 共享图标右下角有人数角标（`PeopleBadge`）；有新的人连上，`App.tsx` 里全局的 `ShareToast`（`components/share-people.tsx`）在右上角弹提示“码境用户 xxx 连上了你的电脑”。
- 添加主机对话框顶部有「使用命令添加」：粘贴 `ssh -p 端口 用户@主机`（解析函数 `parseSshCmd`），并静默兼容 `coderland -ssh <设备码>` 彩蛋（`parseCoderlandShare`）。
- 旧的“设备 ID 中转”（`/opt/claude-gate`、`majing-remote.exe`）已不用；组件仍保留在 `py\res`，不随程序启动、不进负载包。
- 本机经 Clash 虚拟网卡时，对任何远端端口 `connect` 都会先成功，“端口开着”的探测结果不可信，要读到真实 banner 才算数。

## 文献翻译（工具页「文献」卡片，2026-11-27）
- **2026-11-27 用户要求暂时关闭、不接入发布**：2.0.71/2.0.72 曾发布过，之后用总开关关掉了——`litrans.ENABLED = False`（不注册热键、已开过的也会撤掉）+ `online.tsx` 的 `LIT_ENABLED = false`（卡片不显示）。代码和文档都留着；恢复就把这两个开关改成 True。以下是功能本身的说明。
- 移植自开源项目 FlashTrans（chai1220，MIT，许可证放在 `web\LICENSE-FlashTrans-MIT`）的**在线 API 路径**：输入即译工作台 + 全局划词热键 + 鼠标旁弹窗。**没移植**本地模型（NLLB/GGUF）、截图 OCR、对话、F2 打字弹窗。用户自己填接口地址/模型/密钥（默认 `api.deepseek.com` / `deepseek-flash`）。
- 后端 `py\majing\core\litrans.py`：`Translator`（requests.Session 复用连接、DeepSeek 域名带 `thinking:disabled`、SSE 按字节切行再转 UTF-8、LRU 缓存 200 条、失败重试一次、warmup 预热 TLS）；`Hotkey`（独立线程 RegisterHotKey + 消息循环）；`grab_selection`（keybd_event 模拟 Ctrl+C，用 `GetClipboardSequenceNumber` 判断复制完成）；弹窗定位/置顶/不抢焦点的 ctypes 辅助（**用自己的 `ctypes.WinDLL` 句柄**，不和别处的 user32 函数对象互相覆盖 argtypes）。
- **密钥**：用 `account._protect`（DPAPI）加密后存在设置文件的 `lit_key`，`app_info` 不把它发给前端；前端只知道 `has_key`。别把用户在聊天里贴的密钥写进任何文件。
- 弹窗是 `api._lit_popup_win` 懒创建的第二个 pywebview 窗口（无边框、置顶、`focus=False`，再补 WS_EX_NOACTIVATE|TOOLWINDOW 和 Win11 圆角），藏着备用；地址 = 主窗口 `real_url` 去掉查询再加 `?lit=popup`，`main.tsx` 看到它只渲染 `pages\lit-popup.tsx`。**不能先建窗再改地址**：`create_window` 在非主线程一调用就开始加载了。退出时 `_shutdown` 要销毁弹窗窗口，不然 `webview.start` 不返回。`_hwnd()` 按标题 `码境工具箱` 找主窗口，弹窗标题叫“文献翻译”，互不干扰。
- 前端 `pages\literature.tsx`（工作台+设置），`online.tsx` 里第一张卡片切换到它；`mock.ts` 有 `lit_*` 的模拟。
- 测试：假 SSE 服务（流式、汉字被劈开、缓存、401、密钥不明文落盘）已跑通；真窗口里（临时 APPDATA + CDP + `win_front` 把自己的窗口放前台，再用 keybd_event 发 Ctrl+Alt+F9）验证了：热键触发→弹窗在鼠标旁出现（置顶、不抢焦点、不进任务栏）→流式译文→`lit_popup_hide`。**测热键前必须先让自己的窗口在前台**，否则 Ctrl+C 会落到别的程序。**没验证**：真 DeepSeek 接口、真划词（在浏览器/PDF 阅读器里）、停留秒数自动收起、热键被别的程序占用时的提示、打包版 exe。

## 文件处理合并入口 + PDF 划词修复（2026-12-10）
- 顶栏/侧栏原先独立的「PPT定图」和「格式转换」与新增的「PDF划词修复」合并为单个入口 **「文件处理」（顶栏简写「文件」）**：前端 `web\src\pages\files.tsx`（顶部 3 标签保活切换，记忆 `files_tab`，拖入文件按扩展名自动切到对应子页：PDF→`files:pdf`、PPT→`files:ppt`、音视频图片→`files:convert`）。
- **PDF 划词修复**（`web\src\pages\pdffix.tsx` + `py\majing\core\pdffix.py` + `py\majing\core\wpsfix.py`）：
  - `wpsfix.py` 原样独立存放，后续有新版脚本直接覆盖即可；`pdffix.py` 负责封装（只读打开源 PDF，按页回报进度、支持取消、校验页数后原子落盘到下载目录 `<原名>_划词修复.pdf`，不修改源文件，WPS 正在打开原文件也能正常修复）。
  - 依赖：`pymupdf==1.27.2.3`（零额外依赖；不要升到 2.x，否则会拉入 onnxruntime/numpy 等近百 MB）+ `fonttools`；`MajingToolbox.spec` 已补充 `collect_submodules` 收全 `fontTools.ttLib.tables` 等按表名动态 import 的子模块。新增依赖会使运行时 id 变化，发布需连整包一起发。
  - **已修复检测与界面**：预检及运行前扫各页字体资源，出现 `WOV*`（或 `OverlayTT/OverlayCID`）自动跳过；无文字层（扫描件）或全部字体不支持时跳过。界面与 PPT 定图/格式转换完全统一（全部沿用 Clash Verge Rev 模板 MUI 图标与主题配色，左侧上输入→箭头→下输出可拖出，右侧单句黑字说明 + 默认开启的「完成时自动打开」直接用默认程序打开新生成的 PDF）。PPT 定图（`ppt_auto_open`）和格式转换（`cv_auto_open`）均提供默认开启的「完成时打开位置」开关。
  - **鲁棒打开/定位**（`py\majing\core\winopen.py`）：`api.reveal` 改用三级降级（独立 STA 线程调用 Win32 `SHOpenFolderAndSelectItems` 兼容逗号/长路径并前置窗口 → `explorer.exe /select,"<path>"` + `DEVNULL` → 打开父目录）；`api.open_path` 按 `os.startfile` → `ShellExecuteW(None)` → `reveal` 兜底，解决部分设备自动打开文件位置失效问题。

## 内置远程桌面 + 常开共享 + 开机自启（2026-12-10）
- **定位与入口**：合并到现有「共享设备」与主机列表，继续共用固定 9 位用户 ID / 码境用户名。工具箱启动常开共享（不再提供手动关闭共享按钮，也不显示 `coderland -ssh` 远控命令及灰字提示；「我是被控」面板仅展示 `用户 ID` 和自动生成的 6 位**临时密码**——每次连接结束自动更新并支持手动刷新）。有人连接时全局弹窗显示对方码境头像与用户名，点击「允许」才放行，另支持在「我是被控」里设置可选**长期密码**（PBKDF2-HMAC-SHA256 存 `%APPDATA%\MajingToolbox\share_unattended.json`）；主控填临时密码或长期密码均经 `tb-relay` 的 `\x00cl2p\x00` 校验，免弹窗直连。「我是主控」顺序为：第 1 行「被控备注」→ 第 2 行「用户 ID / 用户名」→ 第 3 行「密码（选填）」。
- **内置 RustDesk 1.5.5（AGPL-3.0）**（`py\majing\core\rdesk.py` + `NOTICE-RUSTDESK.txt`）：
  - `stage\rustdesk\rustdesk-1.5.5-x86_64.exe`（25 MB，`.gitignore` 不入库）在 `MajingToolbox.spec` 进运行时层（`sys._MEIPASS\rustdesk\`），不进日常负载包；运行时隔离在 `%LOCALAPPDATA%\MajingToolbox\rustdesk_home\`（覆盖 `USERPROFILE/APPDATA/LOCALAPPDATA`），不触碰用户原有 RustDesk 配置。
  - **纯便携零管理员（已取消系统服务模式）**：被控端空闲时 0 进程；主控经已授权 SSH 通道发内部指令 `__MAJING_RDESK_PREP__`（在 `sshserver.py._exec` 直接拦截）时按需隐藏拉起 `rustdesk.exe --server`，生成随机一次性会话密码写进隔离 `RustDesk.toml` 并只经加密 SSH 返回给主控，零二次密码。撤销授权或退出工具箱时立刻停进程并清空临时密码。
  - **兼容局域网 Windows OpenSSH 与 Linux 工作站**：工具箱启动后在 Session-1 监听本机回环桥 `127.0.0.1:<随机端口>`（纯 socket 实现，`%LOCALAPPDATA%\MajingToolbox\rdesk_local.json` 随机密钥保护），支持经 Windows OpenSSH 直连的局域网主机（如 `622`）直接唤醒桌面会话并走局域网直连；对装有 RustDesk 的 Linux 工作站（如 `worker`），`sshhosts.open_remote_desktop` 自动回退读取远端 `rustdesk --get-id`、局域网 IP 与公网出口 IP 拉起内置客户端。
- **自建中控（`jing`，`todesk.zuicat.cn` / `82.157.113.47`）**：
  - `rustdesk-hbbs.service`（21115/21116，P2P/直连完全不限并发）、`rustdesk-hbbr.service`（内部 21127）、`rustdesk-relay-guard.service`（`/opt/rustdesk-server/relay-guard.py`，监听 21117 转发到 `10.2.0.6:21127`，`MAX_RELAY_SESSIONS=1` 单路中转并发锁保 5 Mbps 满速，并复用 `:21117` 提供 `GET /myip` 回显客户端真实出口 IP；注意 `hbbr` 把 `127.0.0.1` 当内部管理口，所以转发目标必须走非回环地址 `10.2.0.6`）。
- **静默自动绕过 Clash/Mihomo TUN 热修复（公网 P2P 打洞关键）**：
  - 客户端用 AliDNS（`223.5.5.5`）直解 `todesk.zuicat.cn` 拿到真实 IP 避开 Fake-IP（`198.18.x.x`）；启动 3 秒后后台静默检测（无界面按钮），若开启了 TUN 且尚未绕过则自动触发 Windows UAC 临时写入 `ActiveStore` `/32` 物理网卡路由（中控 IP + 对端公网 IP，不改 Clash 配置、重启失效）；同时自动清理 `peers/<ID>.toml` 里可能残留的 `force-always-relay` 标记。
- **开机自启**（`py\majing\installer.py` + `py\main.py` + `web\src\pages\settings.tsx`）：设置页「常规与外观」提供开关（默认关闭），写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\ClaudeToolbox` = `"<exe>" --autostart`，开机静默驻留托盘（点托盘或收到连接授权弹窗时自动唤起），卸载时自动清理。

## 状态（2.0.4，2026-11-22 已发布）
已验证：PPT 真 PowerPoint 导出、格式转换、SSH 管理、安装→运行→卸载、自动更新替换重启、真实资源管理器拖放（框变色、入队正常）、转换历史写入/重启保留、长文件名下布局无横向滚动。
**没验证**：WPS 引擎、共享本机时有人来连的审批弹窗、SmartScreen 行为、公网访问共享本机（需网关开端口，用户未决定）、码境账号完整授权链路（2026-11-24 起设置页已显示，`SHOW_ACCOUNT`；服务器 device/start 实测可用，网页授权点“授权”这一步还没走过）。

## 平台范围
- **只做 Windows，不支持 macOS/Linux 桌面（2026-11-28 用户决定，嫌麻烦）**。评估过：pywebview 本身能在 macOS 跑，但窗口钩子、托盘、DPAPI 保险库、PowerPoint COM、pywinpty、安装器/更新器、剪贴板拖出等约 20 个文件、120 处用了 Windows 接口，要加整层平台适配，还涉及签名公证；没有 Mac 也没法真测。不要再主动提 macOS 兼容，除非用户重新提起。

## 用户偏好
- 追求界面好看、操作少；文案简短，中文。小功能先做出来给他看。
- 他自己做真人测试；你要做真机验证时别抢他的鼠标/键盘太久，别留后台进程（测完 kill 自己起的测试实例，别动他正在用的那个）。
- 不要把他在聊天里贴的密码/密钥写进文件。
