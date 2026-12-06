# 交接摘要（给接手的 AI 助手）— 克劳德工具箱 / coderland

> 写于 2026-12-06，由上一个 Claude 会话整理。**详细的开发交接在仓库里的 `CLAUDE.md`（先读它）**，本文只是这个会话做了什么、现在到哪、还差什么。回复用户一律用简体中文，先说结论。

## 项目
- 克劳德工具箱（原码境工具箱）：Windows 桌面软件，React(Vite+MUI) + pywebview(WebView2) 外壳，Python 后端，PyInstaller 单文件 exe，GPL-3.0 开源。仓库 `C:\Users\zuicat\Documents\ClaudeWork`（项目在 `toolbox\`），远程 https://github.com/littlezuicat/CoderBox 。
- 功能：PPT 定图、格式转换、SSH 管理（主机/SFTP/终端/GPU 总览/实验记录/共享本机）、设备安全检测等。服务器只负责分发（www.zuicat.cn/toolbox/）。
- 日常命令都在 `CLAUDE.md` 的「日常命令」一节（打包 `release.ps1`、类型检查、真窗口调试方法）。

## 这个会话做了什么（线上版本 2.0.103 → 2.0.121，均已发布并推送）
| 版本 | 内容 |
|---|---|
| 2.0.103–2.0.105 | 隐藏图书馆页；设备安全复测问题修复；SSH 支持跳板（ProxyJump） |
| 2.0.106–2.0.111 | 添加主机对话框重做（单页、命令粘贴、高级模式、默认 root） |
| 2.0.112 | 日志档位（关/日志/调试）+ 上传日志；服务器新增 `/api/toolbox/log`（经用户授权已部署，补丁在 `deploy\account-api\patch_logs.py`） |
| 2.0.113 | **新增 `coderland` 命令行**（给 Agent 用）：hosts/exec/fs/sysinfo/gpu/exp/ppt/convert/security/doctor/account/log/feedback/settings/update/self/guide；随安装版自动装（安装目录里的控制台版 exe 拷贝 + 用户 PATH）；`--json`、退出码、每个错误带 hint；`coderland guide` 是完整教程 |
| 2.0.114–2.0.117 | 解决“新开终端找不到 coderland”：这台机器的资源管理器环境停在旧的（重启资源管理器也没用）。最终方案：PowerShell 的 profile.ps1 里自动补 PATH + 按需弹一次 UAC 在 `C:\Windows` 放 `coderland.cmd` 转发文件（`self admin-shim`，设置项 `cli_shim_tried` 控制只弹一次）。设置页按钮做过又按用户要求删掉 |
| 2.0.118 | 修 Git Bash（MSYS）把 `/xxx` 改写成 `C:/Program Files/Git/xxx`：按 `mount` 挂载表还原远端路径（含 `/tmp`）；非真控制台输出统一 UTF-8 |
| 2.0.119 | `fs upload`：多文件并发 `--parallel`、断点续传 `--resume`（`原名.cl-part` 传完才改名）、`--skip-existing`/`--overwrite`、失败重试、汇总失败列表。新模块 `py\majing\core\xfer.py`（只给命令行用） |
| 2.0.120 | `fs download` 同样支持并发+续传；传输时不接受“抢先连上的备用地址”（`xfer._connect_best`） |
| 2.0.121 | 借鉴 LocalSend（Apache-2.0，**只借思路没搬代码**）：文件名清理补全、终端输出清掉远端字符串里的控制字符、共享本机 SSH 服务加连接数限制；管道输出行尾改 LF |

## 当前状态
- `main` 与 `origin/main` 同步，工作区干净（本文件是未提交的新文件，可删）。线上最新 2.0.121。
- 刚修过 `CLAUDE.md`：之前我用 Python 写文档时转义出错，把 `py\boot.py`、`core\xfer.py` 等路径写坏了，已改正并推送。

## 关键事实 / 容易踩的坑
- **发布**：`cd toolbox; .\release.ps1 -Bump -Notes "一句话"`（版本号加一→打包→上传→服务器发布→自动提交推送）。只改 py/web 只发约 3.6MB 负载包；改了第三方库/标准库导入/boot.py 才会连整包（37MB）发。发布前用户要求自己先跑通能跑的验证；每次改动都要 `git commit`，用户明确要求。
- **发布偶发失败**：ssh/scp 到 `worker`（192.168.1.105:22，也是发布服务器）常报 `kex_exchange_identification` / banner 读取失败，重试几次就过。失败后**不要再加 `-Bump`**（版本号已经加过），直接 `.\release.ps1 -Notes "..."` 重跑；先看线上 `https://www.zuicat.cn/toolbox/version.json` 确认有没有真发出去。
- **间歇性传输变慢的根因（已查到，仅在传输模块里规避）**：`sshhosts.connect` 同时去连地址池里所有地址、谁先连上用谁；worker 的内网地址握手偶尔被对方 sshd 掐掉，备用地址 `ssh.zuicat.cn:22222`（经 Clash 代理，慢）抢先赢，整次传输只有 ~3MB/s（10 次里有 2 次）。`xfer._connect_best` 在首选地址 TCP 仍通时重连（最多 4 次）。**界面用的共享 `sshhosts.connect` 没改**。被掐的原因推测是 worker sshd 的 MaxStartups（公网端口被扫描、未认证连接占满），**这是推测，没验证**。
- **Claude Code 的 Bash 工具会把命令里的 `\\` 吞成 `\`**，导致 Python 字符串转义出错（我就这样写坏过文档）。需要反斜杠或控制字符时：用 Write 工具写文件，或在脚本里用 `chr(92)` 构造。
- 测试规矩：**只用自己起的测试实例**（临时 APPDATA/LOCALAPPDATA、`MAJING_NO_AUTO_VSC=1`），别动用户正在运行的工具箱和他的数据文件；别拿真实码境用户名测公网中转；服务器的 nginx/防火墙/服务不要改，改服务器代码要用户明确授权（先备份）；不要把用户贴的密码/密钥写进文件。
- Git Bash 里测 coderland 时**别加** `MSYS_NO_PATHCONV=1`（会掩盖路径改写问题）。

## 没做 / 待决定
1. **共享 `sshhosts.connect` 的连接策略**：地址错开 0.5 秒再试、首选地址握手被掐时先重试一次；后台检测（每分钟，经 worker 跳板的 msh* 等主机也会连 worker）限并发。另一个会话提过，用户还没确认。
2. `fs upload/download` 的 `--verify`（传完远端校验和）、`--pack`（tar 流式传小文件）没做。
3. cmd.exe 里的 PATH 没处理（只做了 PowerShell profile + C:\Windows 转发文件）。
4. 用户决定**不做**局域网互传功能（LocalSend 的协议分析已写进 `CLAUDE.md`，想做可直接用）。
5. 用户一贯偏好：界面好看、操作少、文案简短；只做 Windows；不做数字签名。

## 没验证过的（别当成已验证）
- 自动 UAC（`auto_fix_shell`）的真实触发路径（用户手动按钮版本验证成功过，自动触发只用桩测了 5 个分支）；
- 从安装包安装 → 自动装 coderland → 新终端直接敲命令的整条链路；
- 共享本机连接数限制在真实 SSH 连接下的表现（只测了限制器逻辑）；
- `ppt fix`、`hosts add/edit/rm` 对真实 `~/.ssh/config` 的写入、`fs extract`、`account login` 真授权、`feedback` 真上传、打包版 exe 里的实际写日志/上传；
- `mintty`/`winpty` 下的中文乱码修复（只确认了逻辑）。

## 其他 Claude 会话的情况
- 另有一个会话「数据集转 MP4 输出」想往 worker 传约 290GB 的数据集（SCI1K 数据集、yuv 视频、压缩后的数据），**还没开始传**，等用户在它那边确认；它提过的提速需求里续传和并发已做完。用户有一次把给它的话发到了本会话（要把数据集整理成 3 个文件夹），已说明发错，未动任何文件。
