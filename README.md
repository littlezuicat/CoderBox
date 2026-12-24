<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
  <img src="docs/images/hero-light.webp" alt="码境工具箱：连服务器、改代码、看训练，都在一个窗口里" width="100%">
</picture>

<img src="https://img.shields.io/badge/Windows-10%20%2F%2011-1683f5?style=flat-square" alt="Windows 10 / 11">
<img src="https://img.shields.io/badge/macOS-12%2B-1683f5?style=flat-square" alt="macOS 12+">
<img src="https://img.shields.io/badge/Linux-x86__64-1683f5?style=flat-square" alt="Linux x86_64">
<a href="LICENSE"><img src="https://img.shields.io/badge/许可证-GPL--3.0-172b4c?style=flat-square" alt="许可证 GPL-3.0"></a>

**[下载](https://www.zuicat.cn/download/)** · **[官网](https://www.zuicat.cn)** · **[命令行](#命令行)** · **[参与开发](#参与开发)**

</div>

<br>

码境工具箱把训练机要用的几样东西放进同一个窗口：主机列表、远程文件、编辑器、终端，还有显卡占用和训练进度。不用在 SSH 客户端、传文件的软件、编辑器和网页之间来回切。

## 在远程主机上直接写代码

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/editor-dark.webp">
  <img src="docs/images/editor-light.webp" alt="左边是主机和远程文件，中间是编辑器，下面是终端" width="100%">
</picture>

- 每台主机的文件、打开的标签和终端各自保留，切回来还是原样
- 编辑器有语法高亮、悬停提示、跳转定义和全文搜索
- 文件拖进来就上传，经过跳板机的主机也一样用
- 习惯 VS Code 的话，点一下顶栏图标就用它打开当前文件夹

## 看训练，不用守着日志

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/curves-dark.webp">
  <img src="docs/images/curves-light.webp" alt="loss、学习率、梯度等训练曲线" width="100%">
</picture>

- 自动认出正在跑的训练，显示进度、剩余时间和预计几点结束
- 直接读主机上的 W&B 记录画曲线，能放大、平滑、换横轴，离线模式也能看
- 主机卡片上一直显示显卡负载和显存占用

<table>
<tr>
<td width="50%" valign="top">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/train-dark.webp">
  <img src="docs/images/train-light.webp" alt="两个训练的进度和剩余时间" width="100%">
</picture>

**每个训练一条进度**<br>
同一张卡上跑几个，就分几条显示。

</td>
<td width="50%" valign="top">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/add-dark.webp">
  <img src="docs/images/add-light.webp" alt="添加主机的窗口，粘贴 ssh 命令后自动填好地址、端口和用户名" width="100%">
</picture>

**粘贴命令就能加主机**<br>
地址、端口、用户名自动填好，也支持跳板机。

</td>
</tr>
</table>

## 让别人连这台电脑

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/share-dark.webp">
  <img src="docs/images/share-light.webp" alt="一边正在共享，显示设备 ID 和一次性密码；另一边输入 ID 和密码连过来" width="100%">
</picture>

- 点「开始共享」，把设备 ID 和一次性密码告诉对方，对方就能开终端、传文件、用远程桌面
- 不用公网 IP，也不用设置路由器
- 密码用过就换，每个人连上后限时一小时，随时能结束

## 下载

| 系统 | 要求 | 安装包 |
|---|---|---|
| **Windows** | Windows 10 / 11，64 位 | [直接下载 .exe](https://www.zuicat.cn/toolbox/MajingToolbox.exe) |
| **macOS** | macOS 12 以上，Apple 芯片或 Intel | [去下载页](https://www.zuicat.cn/download/) |
| **Linux** | Ubuntu 22.04 以上、Debian 等，x86_64 | [去下载页](https://www.zuicat.cn/download/) |

<details>
<summary><b>第一次打开被系统拦住怎么办</b></summary>
<br>

安装包没有购买数字签名，系统第一次会提醒。

- **Windows**：点「更多信息」，再点「仍要运行」。
- **macOS**：先双击一次，提示无法验证时点「完成」，再到「系统设置 → 隐私与安全性」最下面点「仍要打开」。

下载页上有 Windows 安装包的 SHA-256，可以自己核对。

</details>

## 命令行

装好后，新开的终端里就有 `coderland` 命令，和界面用同一份主机列表。结果可以输出成 JSON，适合写脚本，也适合交给 Claude Code 这类 Agent 用。

```bash
coderland hosts add gpu4 --cmd "ssh -p 2222 demo@192.0.2.10" --password-env PW   # 加一台主机
coderland exec gpu4 -- nvidia-smi -L                       # 在主机上跑命令
coderland fs upload gpu4 ./dataset /data --resume          # 传文件夹，断了能接着传
coderland exp list --json                                  # 看各台主机上正在跑的训练
coderland guide                                            # 完整教程
```

## 参与开发

界面是 React + MUI，外壳是 pywebview，后端是 Python，远程桌面核心是 Rust。需要 Python 3.11 和 Node 20 以上。

```powershell
git clone https://github.com/littlezuicat/CoderBox.git
cd CoderBox\toolbox
powershell -ExecutionPolicy Bypass -File setup.ps1             # 第一次：装依赖
cd web; npm run build; cd ..                                   # 构建界面
.venv\Scripts\python.exe py\main.py --portable --no-update     # 打开窗口
.venv\Scripts\python.exe tools\run_tests.py                    # 跑测试
```

只改界面时，在 `toolbox\web` 里跑 `npm run dev`，浏览器里就能看，用的是假数据，不用连真主机。

| 目录 | 内容 |
|---|---|
| [`toolbox/py`](toolbox/py) | Python 后端和 `coderland` 命令行 |
| [`toolbox/web`](toolbox/web) | React 界面 |
| [`toolbox/rdesk_core`](toolbox/rdesk_core) | 远程桌面核心 |
| [`toolbox/deploy`](toolbox/deploy) | 服务器侧脚本 |
| [`android`](android) | 安卓版 |
| [`website`](website) | 官网 |
| [`docs`](docs) | 各部分的设计、踩过的坑和当时的原因 |

发现问题或有想法，欢迎提 [Issue](https://github.com/littlezuicat/CoderBox/issues)。

## 许可证

[GPL-3.0](LICENSE)。界面风格参考了 [Clash Verge Rev](https://github.com/clash-verge-rev/clash-verge-rev)，部分前端代码来自它，同样是 GPL-3.0。远程桌面基于 [RustDesk](https://github.com/rustdesk/rustdesk)。
