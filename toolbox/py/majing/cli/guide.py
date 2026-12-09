# -*- coding: utf-8 -*-
"""coderland --help 的总览，和 `coderland guide` 的完整教程（写给 Agent 看的使用手册）。"""

OVERVIEW = """coderland —— 码境工具箱的命令行（给 Agent 和习惯终端的人用）。

和工具箱界面用同一套后端、同一份数据：主机列表（~/.ssh/config）、SSH 连接逻辑（IP 池、跳板、通用密钥）、实验记录、日志、码境账号都是共享的，
所以在界面里加的主机，命令行里马上能用；反过来也一样。

命令一览（每个命令都能加 --help 看参数和示例）：
  主机   hosts   添加 / 列出 / 修改 / 删除 / 检测连通性 / 配 SSH 密钥
         -ssh    连接对方共享的设备（无需密码，支持用户 ID 或用户名）：如 coderland -ssh 482910374
  远程   exec    在主机上执行命令，实时返回输出，退出码原样传回
         fs      远程文件：ls cat write mkdir mv cp rm restore upload download find grep archive extract
         sysinfo 主机的系统信息（CPU / 内存 / 磁盘）
         gpu     各主机显卡的利用率 / 显存 / 温度
  实验   exp     工具箱自动记录的深度学习实验：list / show / log（只读）
  工具   ppt     PPT 定图（每页渲染成图片再装回 PPT）
         convert 视频 / 音频 / 图片格式转换
         ffmpeg  转换组件的安装
         security 设备安全：出口 IP 质量、DNS 泄露、Claude 可用性
  系统   doctor  自检（遇到问题先跑它）
         account 码境账号登录 / 状态
         log     日志：path tail level upload
         feedback 报错反馈：把日志和说明上传给开发者
         settings update self version
  帮助   guide   完整使用教程（建议 Agent 先读一遍：coderland guide）

通用选项（放在命令前后都行）：
  --json   机器可读输出。成功 {"ok":true,...}，失败 {"ok":false,"error":{"code","message","hint"}}
  -q       安静：不打印进度和提示（它们本来就在 stderr，不会混进结果）
  -y       自动确认危险操作（删除等）。非交互调用时不加 --yes 会被拒绝（退出码 3）
  --debug  出错时多打印堆栈

退出码：0 成功 · 1 一般失败 · 2 用法错误 · 3 需要 --yes 确认 · 4 找不到（主机/文件/记录） · 5 连不上或认证失败 · 6 网络/账号/服务器问题 · 124 超时 · 70 工具自身出错
       （exec 例外：远端命令的退出码原样作为本命令的退出码，工具自己出错用 255）
"""

OVERVIEW_EPILOG = """快速上手：
  coderland doctor                                 看看环境缺什么
  coderland hosts add gpu4 --cmd "ssh -p 30046 root@1.2.3.4" --password-env PW
  coderland hosts key gpu4                         配上通用密钥，以后不用密码
  coderland -ssh 482910374                         连接对方共享的设备（支持用户 ID / 用户名）
  coderland exec gpu4 -- nvidia-smi -L             在主机上跑命令
  coderland fs upload gpu4 ./train.py /data/proj   传文件
  coderland --help 看这页；coderland <命令> --help 看某个命令；coderland guide 看完整教程
"""

GUIDE = r"""# coderland 使用教程（给 Agent 和人看）

coderland 是码境工具箱的命令行。装了安装版的码境工具箱就自带，新开一个终端直接敲 `coderland`。
如果提示找不到命令：重开终端（PATH 要新终端才生效），或直接用完整路径 `%LOCALAPPDATA%\Programs\ClaudeToolbox\coderland.exe`。
想看状态：`coderland self status`；重装：`coderland self install`；源码里：`python py\coderland.py ...`。

## 1. 先记住这几条（最省事的用法）

1. **每个命令都加 `--json`**：输出是一行 JSON，好解析。成功 `{"ok":true,...}`，失败 `{"ok":false,"error":{"code","message","hint"}}`。
   也可以设环境变量 `CODERLAND_JSON=1` 一劳永逸。
2. **进度和提示都在 stderr，结果在 stdout**：管道、重定向、解析都不会被污染。`-q` 可以让 stderr 也安静。
3. **看退出码**：0 成功；2 参数写错；3 要加 `--yes`；4 找不到；5 连不上/认证失败；6 网络/账号问题；124 超时；70 工具自己出错。
   `exec` 例外：远端命令的退出码原样传回来，工具自己出错用 255。
4. **出错时看 `hint`（建议）**：每个错误都带“下一步怎么办”，照着做通常就好。
5. **删除类操作必须 `--yes`**：不加会返回退出码 3 和说明，不会误删。`fs rm` 默认还只是“移进回收目录”，可以恢复。
6. **不懂就 `--help`**：`coderland --help`（总览）、`coderland hosts --help`（一组）、`coderland hosts add --help`（一个命令，含示例和 --json 字段）。
7. **在 Git Bash 里调用**（Claude Code 在 Windows 上默认就是它）：Git Bash 会把 `/xxx` 形式的参数自动改写成 `C:/Program Files/Git/xxx` 再传给 Windows 程序。
   coderland 会自动把**远端路径**（fs 的路径参数、`exec --cwd/--env`、`exec` 后面的命令词）还原回去，一般不用管；
   本地路径不受影响。如果某个路径仍然找不到，提示里出现了 `C:/...` 形式的远端路径，就在命令前加 `MSYS_NO_PATHCONV=1`，或把远端路径写成 `//media/data`（双斜杠）。
   PowerShell / cmd 里没有这个问题。

## 2. 主机：所有远程命令都靠“别名”指定主机

```
coderland hosts list --json              # 所有主机和上次的连通状态
coderland hosts list --check             # 先并行检测一遍再列
coderland hosts add gpu4 --cmd "ssh -p 30046 root@183.203.55.195" --password-env GPU4_PW
coderland hosts add n1 --host 10.0.0.5 --user ubuntu --identity ~/.ssh/id_ed25519
coderland hosts add n2 --host 10.1.2.3 --jump worker      # 经跳板主机 worker 连（相当于 ssh -J）
coderland hosts check gpu4                # 是否在线、密钥还是密码登录、耗时
coderland hosts key gpu4                  # 生成/配上“通用密钥”，之后免密码，最稳
coderland hosts edit gpu4 --user ubuntu --port 22022
coderland hosts rm gpu4 --yes
```
- 添加时默认**先测试连接，连上才保存**；连不上会告诉你原因（`E_AUTH` 密码/密钥不对，`E_CONNECT` 连不上）。
  主机暂时不在线但想先存：加 `--save-anyway`。
- **密码别写在命令里**：用 `--password-stdin`（`echo 密码 | coderland hosts add ...`）或 `--password-env 变量名`。`--password` 会留在进程列表和命令记录里。
- 用户名不写默认 `root`。别名不写就用地址。
- **地址池**：`--addr` 可以给备用地址（内网/公网），会优先试内网地址，内网不通再走公网。
- **跳板（--jump）**：目标只允许某台机器（跳板）的 IP 访问时用。你的私钥/密码只在本机用，跳板只转发加密流量。
- 密码用 Windows 账号加密保存（DPAPI）；私钥路径写进 ~/.ssh/config。`hosts show` 不会显示密码。

## 3. 在主机上执行命令：exec

```
coderland exec gpu4 -- nvidia-smi -L
coderland exec gpu4 "ls /data | head"                       # 一个参数 = 整个交给远端 shell，可用管道/&&
coderland exec gpu4 --cwd /data/proj --env CUDA_VISIBLE_DEVICES=0 -- python train.py
coderland exec gpu4 --timeout 30 --json "tail -n 20 train.log"
cat run.sh | coderland exec gpu4 --stdin "bash -s"
```
- **多个参数**会逐个加引号拼成命令（不会被远端 shell 二次解释，安全）；**一个参数**会原样交给远端 shell（可以写管道）。
  参数里以 `-` 开头的务必先写 `--`：`coderland exec gpu4 -- ls -la`。
- 输出实时打印。`--json` 时跑完一次性给出 `{"ok","exit_code","stdout","stderr","seconds","timed_out"}`。
- 默认最多等 600 秒，`--timeout 0` 不限。**长时间训练不要直接 exec 等**：用 `nohup python train.py > train.log 2>&1 &` 放后台，
  再用 `fs cat --tail` 或 `exp` 看进度。
- 不会有交互提示：标准输入默认是空的；要喂数据加 `--stdin`。需要交互式终端请在工具箱界面里开。

## 4. 远程文件：fs

```
coderland fs ls gpu4 /data/proj --json
coderland fs cat gpu4 /data/proj/train.log --tail 100
coderland fs write gpu4 /tmp/hello.txt --text "hi"            # 也可 --file 本地文件 / 管道
coderland fs upload gpu4 ./model.py ./data /data/inbox       # 最后一个参数是远端目录；同名不覆盖，自动加序号
coderland fs upload gpu4 ./dataset /data --resume --parallel 6   # 大批量：6 个文件同时传；中断后原样重跑同一条命令 = 续传
coderland fs download gpu4 /data/out/result.csv --to .        # 默认当前目录
coderland fs download gpu4 /data/ckpt --to D:/backup --resume --parallel 6   # 下载同样支持并发 + 续传
coderland fs find gpu4 /data/proj --name "*.ckpt"
coderland fs grep gpu4 /data/proj "CUDA out of memory" --include "*.log"
coderland fs rm gpu4 /data/old --yes                          # 100MB 以内进回收目录，可 fs restore；--permanent 才永久删
coderland fs mv gpu4 /data/a /data/b     coderland fs cp gpu4 /data/a /backup/a     coderland fs mkdir gpu4 /data/x/y -p
coderland fs archive gpu4 /data/out --tgz     coderland fs extract gpu4 /data/inbox/data.zip   # 在主机上压缩/解压，不经过本机
```
- 路径写**远端的路径**；相对路径从登录目录算。含空格的路径要加引号。
- `find` / `grep` / `cp` / `mkdir -p` 依赖 Linux/macOS 的命令；Windows 主机用 `exec` 跑 PowerShell。
- 对方没开 SFTP 时会提示 `E_NO_SFTP`：工具箱界面里首次访问会自动修；或改用 `exec`。

大批量上传 / 下载（几十 GB、上万个文件）怎么用（`fs upload` 和 `fs download` 的参数完全一样；下载的 `.cl-part` 在本机、符号链接会跟随、远端文件名里 Windows 不能用的字符会换成 `_`）：
- `--parallel N`（默认 4，最多 8）同时传 N 个文件；很多小文件时加速最明显（实测 600 个 0.5MB 文件：单路 45 MB/s、4 路 71、8 路 81）；一个大文件不受影响。
- `--resume`：断点续传。传输中的文件叫 `原名.cl-part`，传完核对大小才改成正式名字，所以**正式名字的文件一定是完整的**。中断（断网、Ctrl+C、进程被杀）后**原样再跑同一条命令加 `--resume`**：
  传完的跳过（远端同名、大小一样、且不比本地旧）；没传完的比对断点前最后 1MB 一致就接着传，对不上从头传；大小不同的覆盖重传。文件夹合并进远端同名文件夹。
- `--skip-existing`：远端已有同名就跳过（不比大小）。`--overwrite`：同名覆盖。都不加 = 同名自动加序号（旧行为）。
- 连接断了自动重连，失败的文件自动重试最多 4 次；最后统一报告失败列表（`--json` 时在 `error.failed` 里），退出码 1。再加 `--resume` 重跑就只补失败的。
- `--connections N`（默认 1，最多 4）：用几条 SSH 连接；单条连接跑不满带宽时再加（实测提升不明显，别一上来就加）。

## 5. 看主机状态：sysinfo / gpu / exp

```
coderland sysinfo gpu4 --json        # CPU 型号/核数/占用、内存、磁盘
coderland gpu --json                 # 所有在线主机的每张卡：利用率、显存、温度（现采一次）
coderland exp list --running --json  # 工具箱自动记录的实验：进度、预计结束、命令、日志路径
coderland exp show fc55              # 编号写前几位就行
coderland exp log fc55 -n 100        # 实验日志最后 100 行
```
- `exp` 数据来自工具箱后台每分钟的自动扫描，所以**工具箱要在运行**（最小化到托盘也行）。它只读：订阅邮件通知、删除记录请在界面里点。
- `gpu` 不写主机 = 所有“上次连得通”的主机；没有 NVIDIA 显卡的会标出来。

## 6. PPT 定图 / 格式转换

```
coderland ppt fix 汇报.pptx --out D:\out              # 每页渲染成 3840 宽图片，装回新 PPT；需要本机装有 PowerPoint 或 WPS
coderland ffmpeg install                               # 音视频转换要先装组件（约 47MB，一次）
coderland convert demo.mov --to mp4
coderland convert a.png b.png --to webp --quality small --scale 1024
coderland convert targets video                        # 看能转成什么
```
- 输出默认在原文件旁边，**同名自动加序号，不会覆盖任何文件**；`--out` 指定目录。
- 这两个都比较慢，Agent 请把自己的命令超时调大。`--json` 的 `results` 里每个文件一条，`failed` 是失败个数，有失败退出码 1。

## 7. 设备安全

```
coderland security check --json
```
检查本机出口 IP 的质量/地区、DNS 泄露、claude.ai 可用性、时区。**会把出口 IP 发给 ip.net.coffee**，所以只在你调用时才跑。
IP 质量数据由对方缓存，同一网段最长约一小时才更新（换节点会立刻变）。WebRTC 泄露命令行测不了，会标“跳过”。

## 8. 账号、日志、反馈

```
coderland account login          # 浏览器授权（会打印网址和授权码；没浏览器就加 --no-browser 把网址转给用户）
coderland account status
coderland log tail -n 50 --grep 握手
coderland log level debug        # off 关闭 / info 日志（默认）/ debug 调试
coderland log upload --note "gpu4 连不上"   # 上传日志（已抹掉密码）给开发者，需要先登录
coderland feedback "fs upload 总卡在 99%"    # 同上，更适合“报错反馈”
```
- 日志在 `%APPDATA%\MajingToolbox\app.log`，工具箱和命令行共用；命令行每次调用也会留一行。
- **遇到错误代码 `E_INTERNAL`（工具自己的错）**：先 `coderland log level debug` 复现一次，再 `coderland feedback "做了什么"`。

## 9. 错误代码速查

| 代码 | 退出码 | 意思 | 怎么办 |
|---|---|---|---|
| E_USAGE | 2 | 参数写错 | 看 `--help` 里的示例 |
| E_NEED_CONFIRM | 3 | 危险操作要确认 | 加 `--yes` |
| E_HOST_NOT_FOUND / E_NOT_FOUND / E_FILE_NOT_FOUND | 4 | 主机/记录/文件不存在 | `hosts list`；`fs ls` 看路径 |
| E_CONNECT | 5 | 连不上 | `hosts check <主机>`；检查网络/代理/端口 |
| E_AUTH | 5 | 密码或密钥不对 | `hosts edit --password-stdin` 或 `hosts key <主机>` |
| E_JUMP | 5 | 跳板连不上或不让转发 | `hosts check <跳板>`；或 `hosts edit --no-jump` |
| E_NO_SFTP | 5 | 对方没开 SFTP | 用 `exec`；或在界面里访问一次让它自动修 |
| E_NETWORK / E_NOT_BOUND / E_SERVER | 6 | 网络/账号/服务器问题 | 检查网络；`account login` |
| E_TIMEOUT | 124 | 超时 | 调大 `--timeout` |
| E_INTERNAL | 70 | 工具自己出错 | `feedback` 反馈 |

## 10. 刻意没做的

- **密码保险库**（vault）：里面是用户的各种账号密码，不暴露给命令行，免得 Agent 误读/外传。
- **共享本机 SSH、内置终端、拖放**：这些依赖运行中的界面进程，命令行不提供。
- **实验记录的订阅/删除、设置里除 download_dir 和 log_level 以外的项**：这些数据同时被界面进程读写，命令行改了会被界面覆盖，请在界面里操作。

## 11. 给 Agent 的建议流程

1. `coderland doctor --json` 看环境；缺什么按提示补。
2. `coderland hosts list --json`；没有目标主机就 `hosts add`，连上后 `hosts key <别名>` 配密钥（后面都免密码）。
3. 用 `exec` / `fs` 干活；长任务放后台，轮询 `fs cat --tail` / `exp list`。
4. 失败先读 `error.hint`；仍然不懂 `coderland log tail --grep <关键词>`；是工具自己的问题就 `coderland feedback`。
"""


def cmd_guide(ctx, a):
    if ctx.json:
        ctx.out({"guide": GUIDE})
    else:
        print(GUIDE)


def register(sub, parent, Fmt):
    q = sub.add_parser("guide", help="完整使用教程（Agent 建议先读一遍）", formatter_class=Fmt, parents=[parent],
                       description="打印完整的使用教程（Markdown）：约定、各命令的用法、错误代码速查、给 Agent 的建议流程。",
                       epilog="示例：coderland guide\n")
    q.set_defaults(func=cmd_guide)
