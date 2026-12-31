# 克劳德工具箱（码境工具箱）— 开发交接

源码、打包、测试都在这台 Windows 上，项目在 `toolbox\`；服务器（用户的 Linux 主机，域名 www.zuicat.cn）**只负责分发**。
你是接手的 Claude：回复用中文，简洁，先说结论。本文件只放规则和地图；**动某一块之前，先读 `docs\` 里对应的那份**，里面是踩过的坑和当时的原因。

## 它是什么
Windows 桌面软件（也支持 macOS，另有安卓端和官网）：React（Vite + MUI，Clash Verge Rev 风格）+ pywebview（WebView2）外壳 + Python 后端，GPL-3.0。
主界面就是主机页（SSH、文件、编辑器、终端、远程桌面、显卡和训练），顶栏是当前主机的图标；左下角头像菜单里有共享、小工具（PPT 定图 / 格式转换 / 网页工具）、设置，都以弹窗打开。
exe 本身就是安装包；**开发自测一律加 `--portable`**，否则进安装面板。

## 细节在哪
| 要改的 | 先读 |
|---|---|
| 打包、负载包、自动更新、签名 | `docs\打包与更新.md` |
| 窗口、标题栏、全屏、托盘、开屏、动画、编辑器设置 | `docs\窗口与界面.md` |
| 主机列表、文件树、编辑器、搜索、终端、VS Code | `docs\主机页与编辑器.md` |
| 显卡采样、训练进度识别 | `docs\训练进度.md` |
| 大屏模式（原监控模式） | `docs\监控模式.md` |
| SSH 连接策略、大文件传输、日志 | `docs\命令行与日志.md` |
| 远程桌面、画质延迟、被控悬浮窗、剪贴板 | `docs\远程桌面.md` |
| 共享设备、端到端加密、系统 sshd | `docs\共享与同步.md` |
| PPT / 转换、文献翻译（已关闭） | `docs\文件处理与文献.md` |
| macOS、安卓、官网 | `docs\其它平台与官网.md` |

新踩的坑写进对应的 docs，不要写回这里；这里只在规则或结构变了时改。

## 目录
```
toolbox\
  py\main.py  py\api.py      入口；api.py 只把 py\majing\apis\ 里的各块拼成一个 Api
  py\majing\apis\            暴露给前端的接口，按功能分文件（hosts / files / desktop / share / update…）；公开方法 = window.pywebview.api.*，_ 开头是内部，self._emit(type,data) 推事件
  py\boot.py                 打包后的引导程序，不能 import majing/api/main
  py\majing\core\            后端。SSH 部分按职责分在 sshconf / sshconn / sshpool / sshkeys / sshfs / sshterm / sshsys / sshenv / sshshare / sshdesk / sshagent（服务器端只读小助手，看文件夹和开文件用），revpeer（内网远控加密时对方那头，也会原样发到 Linux / Mac 主机上跑），localhost（列表第一个的“本机”，进程内 SSH，不开端口），pyls 是 Python 代码分析（pylsetup 负责自动装到主机上），
                             对外统一从 sshhosts 引用；hostcheck 管检测节奏，wallmon 是监控模式的采样，updatesig 管更新签名
  py\majing\cli\             只剩防火墙提权入口和旧版 coderland 命令的清理（命令行 2.1.64 已取消）
                             大块再往下拆：sshfs_*（base 公用、列目录、增删改移、压缩包、读写、搜索、传输）、sshdesk_*（走哪条路、各系统准备）、sshserver_*（会话、本机数据）、rdesk_*（base 公用和共享状态、主控 client、被控 host、内网直连 bridge、网络 net…）。
                             sshfs / sshdesk / sshserver / rdesk 本身是出口或总流程；跨文件用“模块.名字”访问，测试打桩打在名字所在的文件上；ssh 新拆的文件要加进 sshhosts 的 _PARTS；模块开头的 import 不许绕圈，共用的放 *_base（有测试）
  rdesk_core\                远程桌面核心（Rust），编译结果放 py\majing\bin\
  web\src\pages\ssh.tsx      主机页，各部分在 pages\ssh\；工作区（文件树、编辑器、搜索、终端面板）在 ide\
  web\src\pages\monitor.tsx  监控模式，排版和换算在 pages\monitor\plan.ts
  web\src\components\remote-desktop-pane.tsx  远程桌面画面，配套的在 rdesk-*（统计条、按键表、编解码识别、掉线恢复、覆盖层、渲染）
  web\src\components\        公用组件：notice（失败提示条）、error-boundary（错误隔离）、glide（滑动色块、列表移动动画）、reveal（内容平滑展开收起）…
  web\src\api-types.ts       由 tools\gen_api_types.py 生成，不要手改；mock.ts 是浏览器里调界面用的假后端（会进公开官网，别放真实信息）
  tests\                     离线测试；tools\run_tests.py 一次跑完
  deploy\                    服务器侧脚本和说明（改线上服务要用户授权）
android\  website\  docs\
```

## 日常命令（在 toolbox\ 里）
```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1                # 第一次：依赖（Python 3.11、Node 20+）
.venv\Scripts\python.exe tools\run_tests.py                       # 全部离线测试（约 35 秒）
.venv\Scripts\python.exe tools\gen_api_types.py                   # 改了接口（majing\apis\）后重新生成接口类型
cd web; npx tsc --noEmit -p .                                     # 类型检查
cd web; npm run dev                                               # 浏览器里调界面（假后端，localhost:5190）
.venv\Scripts\python.exe py\main.py --portable --no-update        # 真窗口（先 cd web; npm run build）
.\release.ps1 -Bump -Notes "一句话更新说明"                         # 测试 → 版本号 +1 → 打包 → 签名 → 发布 → 提交并推送
```

## 发布规矩（用户明确要求）
- **每做完一处改动就 `git commit`**，中文一句话说清改了什么，别攒着。开源仓库 https://github.com/littlezuicat/CoderBox 。
- **改了功能就发布新版本**，不用等用户点头，但先自己跑通能跑的验证。发布后确认 `git status -sb` 不显示 ahead；没推上去就在 Bash 工具里 `git push origin main`。
- **绝不入库**：`release.config.json`、日志、`stage/ dist/ build/`、签名私钥、用户的密码/令牌/私钥、SakuraFrp 令牌、服务器凭证。
- **运维信息和别人的信息也不入库**（仓库是公开的）：服务器登录方式、内外网 IP、端口、隧道编号、备份位置、别人的设备 ID / IP、没发表的实验和项目名，一律写进本机的 `~\.majing-release\ops\`；仓库里要举例就用 `192.0.2.x`、`example.com`。
- **更新包签名**：私钥在 `~\.majing-release\update_ed25519.pem`，只在这台电脑上，不进仓库、不上服务器；公钥写在 `updatesig.py`。丢了私钥，旧客户端就收不到更新了。和 Windows 数字签名无关（那个**不做**，用户已决定）。
- 新增第三方依赖或新的标准库导入会让运行时 id 变，所有人要重下 94 MB 整包；能用已有导入就别加新的（`tools\build_payload.py` 会打印 id）。
- 服务器只做分发：别动它的 nginx、防火墙、服务，需要时告诉用户、拿到授权再做。

## 写代码时要守的
- **改远程文件一律走 `sshfs._safe_write`**（临时文件写完核对大小再替换）。paramiko 的管道写入（`set_pipelined`）遇到磁盘满**不会抛异常**，写完必须核对大小。
- **后台不要反复新建 SSH 连接**：定时检测走 `hostcheck.check(auto=True)`。失败登录攒多了，对方 sshd 会把来源 IP 拉黑，经跳板时连累后面所有主机。
- paramiko 的 `SFTPClient` 不能多线程共用，用 `sshpool._lease(alias)` 借通道。
- ssh 命令解析在 `web\src\pages\ssh\parse.ts`，测试用例是 `tests\ssh_cmds.json`。
- **绝不要写会自动替换本机通用密钥的规则**（出过事故，见 `docs\共享与同步.md`）。
- 出错要让用户看得到：前端用 `notify()` 弹右上角提示条；日常成功的操作不弹。

## 用户定过的事（别改回去）
- **界面不放教人怎么用的小字**（“点这里…”“会自动…”“转换好的文件会出现在这里”这类）。只留状态、报错、结果，以及涉及密码、权限、删除的后果提醒，一句话说完。
- **主机列表第一个固定是本机**（2026-12-26 用户要求），能像别的主机一样用文件、编辑器、终端；不能编辑、分享、删除，没有远控。
- 主机列表：不显示地址；默认宽度是最窄；每次启动都展开；卡片不显示温度和显存用量文字。主机名旁边不放小字。
- 顶栏只放图标；始终三列，小功能从图标冒弹窗，大功能（日志、曲线）占用编辑区；主机列表没有刷新按钮，添加和收起按钮在 LOGO 右边，分隔线上不放把手。小弹窗点外面就收，那一下照常生效（切主机不用点两次）。
- **训练只显示（进度、日志、曲线），任何地方都不提供结束训练的按钮**；硬盘也只显示。
- **大屏模式**（2026-12-26 用户定的样子，2026-12-31 从「监控模式」改名）：入口叫「大屏模式」，是主机栏第一项（不要放成顶栏小图标，也不要单独占一行按钮）；每台五个圆环 CPU、GPU、显存、内存、硬盘，加一条往左走的网速曲线，不要一排色块；一页几台按窗口大小自动算，最多 12 台；右上角显示年月日和时间。连不上的卡片不写地址。异常只红灯、红字、红圆环，不铺红底。
- 下载和小工具的输出默认存到系统的「下载」文件夹（Windows、macOS、Linux 都是），不放桌面。
- 编辑器设置只留字体、字号、自动保存，别的写死；代码配色始终跟随界面主题，不给选。
- 编辑器：代码颜色和悬浮提示照 VSCode 做，要改就拿 VSCode 实测比对，别自己挑颜色；不用 shiki；缩略图不许变宽（别用 `minimap.scale`）；不批量预读小文件（鼠标停在哪个文件上，提前读那一个可以）；不显示“正在保存”。
- 弹窗在右上角用叉关，底下不放「取消」；别人请求连接时的「拒绝 / 允许」除外。
- 二选一的弹窗里默认那个是蓝底，两个按钮别同一个颜色。
- 动画：不要切页淡入、文件树滑入；弹窗遮罩不要过渡（会和原生标题栏不同步）。
- 文件栏没有收起按钮，靠拖；文件树紧凑。
- 新版本在后台自动下载放好，下次启动就是新版（2026-12-31 用户要求）；只在版本号处提示，不弹窗、不自动重启；设置页没有“关于”。
- 远程桌面用原版 RustDesk 的窗口（2026-12-23 用户决定，只有 Windows 主控；macOS / Linux 主控还是内嵌画面）；被控悬浮窗是 3B 白卡，叫「码境远控」。
- 让别人连这台电脑要自己点「开始共享」，给 6 位数字一次性密码（用掉一次就自动换，不能手动换，输错太多就停用）；共享只有开和关，不在被控端显示倒计时，每个人连上后各用一小时、到点只断他自己；更新重启后接着共享、剩下的时间接着算（自己退出就全清）；能一直连的只有在这台电脑上一个个点「加为成员」的人（2026-12-24 用户要求，实验室多人共用）。不要加长期密码或“一直允许”。限时连接在主控的主机卡片上显示剩余时间。
- 安装必须管理员确认一次（放行防火墙），不确认就不装；老用户没放行过的，打开时确认，拒绝就退出（没人理会的不退，见 `docs\打包与更新.md`）。
- **没有账号，也没有任何同步**（2026-12-24 用户要求，为了 SSH 信息的安全）：SSH 信息默认只留在本机，不要再做登录、云端同步、同账号设备。仅允许用户主动用 8 位字母数字一次性分享码端到端分享目标主机和已存密码，不需要设备 ID，不传私钥或跳板机，中转不存分享内容。每台电脑只有随机的四字中文名（能改，只用来显示）和设备 ID；**连别人只认 9 位设备 ID，不能用名字连**。
- **内网里的远控也必须加密**（2026-12-26 用户要求），不许为了快退回明文直连，也不再迁就旧版（旧版来连只能走设备 ID 那条加密的路）。
- **日志里不许有密码、剪贴板和文件内容**：接口新加的参数按名字打码（`log.py` 的 `_SECRET` / `_BODY`），密码类参数名要带 password / token / secret / pw。
- 连别人的电脑是两台之间直接加密，中转只搬字节；一次性密码同时用来核对对方身份。不填密码就等对方点「允许」，**不显示核对码**（用户去掉的）。私钥永远不离开本机。
- 主机密码加密存放（2026-12-26 用户要求，改掉了以前的明文保存），编辑时照样能看到；系统 sshd 的密码登录保持开着。“开启系统 SSH”功能已去掉，别加回来。
- 安全检测、PDF 修复（含划词自动修复，2026-12-29）已下架，别加回来。
- 文献翻译、密码保险库、实验页都已关闭或删除；训练结束提醒暂时不做。

## 测试时要守的
- **别碰用户正在用的工具箱**：不要用 `FindWindow(标题)` 找窗口；测试实例把 `APPDATA` 指到临时目录、单独的 `WEBVIEW2_USER_DATA_FOLDER`，测完只关自己起的。
- 别抢用户的鼠标键盘；往 622、worker 桌面注入输入前先截图确认（用户可能正在用）。
- 不拿真实设备和线上中转做破坏性测试；真服务器上只读，要写就写在自己建的 `/tmp` 临时目录里，测完删掉。
- 真窗口调试用 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222` + CDP。
- 源码版日志在 `toolbox\logs\debug.log`，已装版在 `%APPDATA%\MajingToolbox\app.log`。

## 用户偏好
- 追求界面好看、操作少；文案简短，中文。小功能先做出来给他看，他自己做真人测试。
- 不要把他在聊天里贴的密码、密钥写进任何文件。
