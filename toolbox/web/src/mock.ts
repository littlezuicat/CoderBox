// 浏览器里没有 Python 时的模拟后端：只为了开发和截图，行为尽量贴近真实接口。
import { emitLocal } from './bridge'
import type { Sample } from './components/gpu-board'

const experimentFolder = '/home/demo/projects/llm-train'
export const previewExperiment = {
  host: 'a100-lab',
  folder: experimentFolder,
  file: experimentFolder + '/train.py',
}
if (new URLSearchParams(location.search).get('hosts') === '0') setTimeout(() => { S.hosts = [] })      // 看新用户首屏
if (new URLSearchParams(location.search).get('many')) setTimeout(() => { for (let i = 1; i <= 12; i++) S.hosts.push({ alias: `node-${i}`, host: `10.0.1.${i}`, user: 'demo', port: 22, identity: '', has_password: true, managed: true, os: { family: 'linux', name: 'Ubuntu 22.04' } }) })      // 主机很多、列表出滚动条
const windowsPreview = new URLSearchParams(location.search).get('preview') === 'windows'
const terminalPrompts = new Map<string, string>()

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const S: any = {
  settings: {}, busy: false, autoKey: true, key: { exists: false },
  hosts: [
    { alias: 'nas', host: '192.168.1.20', user: 'demo', port: 22, identity: '', has_password: true, managed: true, os: { family: 'linux', name: 'Debian 12' } },
    { alias: 'workstation', host: '192.168.1.50', user: 'demo', port: 22, identity: '~/.ssh/id_ed25519', has_password: false, managed: false, same_account: true, os: { family: 'windows', name: 'Windows 11' } },
    { alias: 'cloud-hk', host: 'hk.example.com', user: 'root', port: 2222, identity: '', has_password: true, managed: true },
    { alias: 'a100-lab', host: '10.0.0.8', user: 'demo', port: 22, identity: '', has_password: true, managed: true, os: { family: 'linux', name: 'Ubuntu 22.04' } },
    { alias: '4090-box', host: '10.0.0.9', user: 'demo', port: 22, identity: '', has_password: false, managed: true, os: { family: 'linux', name: 'Ubuntu 24.04' } },
  ],
}
let remoteState: any = { ev: 'state', id: '799093', has_password: false, allow: false, confirm: true, online: false }


// ---- GPU 假数据
const jit = (v: number, r: number, lo = 0, hi = 100) => Math.max(lo, Math.min(hi, Math.round(v + (Math.random() - 0.5) * r)))
const GB = 1024
function mockSamples(): Record<string, Sample> {
  const t = Math.floor(Date.now() / 1000)
  const sample = (
    model: string,
    vram: number,
    gpuPrefix: string,
    jobs: { name: string; progress: number; secondsLeft: number; utilization: number; memory: number; temperature: number; also?: { name: string; progress: number; secondsLeft: number } }[],
  ): Sample => ({
    t,
    state: 'ok',
    os: 'linux',
    gpus: jobs.map((job, index) => ({
      index,
      uuid: gpuPrefix + index,
      name: model,
      util: jit(job.utilization, 6, 70),
      mem_used: job.memory * GB,
      mem_total: vram * GB,
      temp: job.temperature,
    })),
    training: Object.fromEntries(jobs.map((job, index) => [
      gpuPrefix + index,
      [{ name: job.name, fraction: job.progress / 100, eta: t + job.secondsLeft, pid: 4100 + index, log: '/home/demo/projects/train.log', curve: '/home/demo/projects/llm-train/wandb/offline-run-20261223_081000-a1b2c3/run-a1b2c3.wandb' }, ...(job.also ? [{ name: job.also.name, fraction: job.also.progress / 100, eta: t + job.also.secondsLeft, pid: 4200 + index, log: '' }] : [])],
    ])),
  })

  return {
    'a100-lab': sample('NVIDIA A100-SXM4-80GB', 80, 'GPU-a', [
      { name: 'GPT Mini · baseline', progress: 72, secondsLeft: 2640, utilization: 92, memory: 58, temperature: 68 },
      { name: 'GPT Mini · warmup', progress: 58, secondsLeft: 3960, utilization: 89, memory: 54, temperature: 64 },
    ]),
    '4090-box': sample('NVIDIA GeForce RTX 4090', 24, 'GPU-b', [
      { name: 'SRConvNet', progress: 64, secondsLeft: 1860, utilization: 87, memory: 16, temperature: 66 },
      { name: 'ConvIR', progress: 46, secondsLeft: 3060, utilization: 90, memory: 18, temperature: 70, also: { name: 'ConvIR · no-prior', progress: 21, secondsLeft: 14400 } },
    ]),
    workstation: { t, state: 'nogpu', gpus: [] },
    nas: { t, state: 'nogpu', gpus: [] },
    // 刚添加的主机：空闲的四卡机
    ...Object.fromEntries(S.hosts.filter((h: any) => h.added).map((h: any) => [h.alias, { t, state: 'ok', os: 'linux', training: {}, gpus: [0, 1, 2, 3].map((index) => ({ index, uuid: `GPU-${h.alias}-${index}`, name: 'NVIDIA H100 80GB HBM3', util: 0, mem_used: 0.5 * GB, mem_total: 80 * GB, temp: 34 })) }])),
  }
}

const mockSshStatus = (alias: string) => alias === 'cloud-hk'
  ? { ok: false, error: '连接 hk.example.com:2222 超时，请检查 IP、端口和网络。' }
  : { ok: true, via: alias === 'workstation' || S.key.exists ? 'key' : 'password', ms: 20 + Math.floor(Math.random() * 80), ...((window as any).__mockLeft?.[alias] ? { share_until: Date.now() / 1000 + (window as any).__mockLeft[alias] } : {}) }      // __mockLeft：调试时在控制台设成 { workstation: 600 }，看限时共享的倒计时

// ---- 虚拟文件系统：路径 → {dir, text?}
type VNode = { dir: boolean; text?: string; size?: number; mtime?: number }
const VFS = new Map<string, VNode>()
const vfsNorm = (p: string) => { const r = '/' + p.split('/').filter((x) => x && x !== '.').join('/'); return r }
const vfsDel = (p: string) => { const l = [...VFS.keys()].filter((k) => k === p || k.startsWith(p + '/')); l.forEach((k) => VFS.delete(k)); setTimeout(() => S.hosts.forEach((h: any) => emitLocal('fs:chg', { alias: h.alias, files: l.map((k) => [k, 0, -1]), gone: [] })), 300) }
;(() => {
  const d = (p: string) => VFS.set(p, { dir: true })
  const f = (p: string, text: string) => VFS.set(p, { dir: false, text, mtime: 1762300000 })
  ;['/', '/home', '/home/demo', '/home/demo/projects', '/home/demo/projects/llm-train', '/home/demo/projects/llm-train/configs', '/home/demo/projects/llm-train/logs', '/home/demo/backup'].forEach(d)
  f('/home/demo/notes.txt', '本周计划\n- 把 baseline 在 4090 上复现\n- A100 上跑 7B 的长上下文实验\n- 周五前把结果整理成表\n')
  f('/home/demo/run.sh', '#!/bin/bash\ncd ~/projects/llm-train\nbash run.sh\n')
  VFS.set('/home/demo/dataset.tar.gz', { dir: false, size: 3_250_000_000, mtime: 1760000000 })
  // 代码跳转 / 悬停提示的演示：三个互相引用的 Python 文件
  f('/home/demo/projects/llm-train/model.py', `"""模型定义。"""
from torch import nn


class TinyLM(nn.Module):
    """一个很小的语言模型。

    hidden 是隐层宽度。
    """

    def __init__(self, vocab_size: int, hidden: int = 256):
        super().__init__()
        self.embed = nn.Embedding(vocab_size, hidden)
        self.head = nn.Linear(hidden, vocab_size)
        self.hidden = hidden

    def forward(self, tokens):
        """前向计算，返回每个位置的 logits。"""
        return self.head(self.embed(tokens))
`)
  f('/home/demo/projects/llm-train/utils.py', `class Config:
    """训练配置。"""
    lr = 3e-4

    def __init__(self, lr=3e-4, steps=1000):
        self.lr = lr
        self.steps = steps


def seed_everything(seed: int = 42) -> int:
    """固定随机种子，返回用到的种子。"""
    return seed
`)
  f('/home/demo/projects/llm-train/semantic_demo.py', `from model import TinyLM
from utils import Config, seed_everything


def main(cfg: Config):
    seed_everything(7)
    model = TinyLM(32000, hidden=512)
    logits = model.forward([1, 2, 3])
    print(cfg.lr, cfg.steps, model.hidden)
    return logits


if __name__ == "__main__":
    main(Config(steps=200))
`)
  f(previewExperiment.file, `import argparse
from pathlib import Path

import torch
from torch import nn
import yaml


class TokenPredictor(nn.Module):
    def __init__(self, vocab_size, hidden_size):
        super().__init__()
        self.layers = nn.Sequential(
            nn.Embedding(vocab_size, hidden_size),
            nn.Linear(hidden_size, vocab_size),
        )

    def forward(self, tokens):
        return self.layers(tokens)


def train(config):
    torch.manual_seed(config["seed"])
    device = torch.device("cuda")
    vocab_size = config["vocab_size"]
    model = TokenPredictor(
        vocab_size, config["hidden_size"]
    ).to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=config["learning_rate"]
    )

    for step in range(1, config["steps"] + 1):
        # Synthetic sequence task for this demo.
        tokens = torch.randint(
            vocab_size, (config["batch_size"], 128), device=device
        )
        targets = (tokens + 1) % vocab_size
        logits = model(tokens)
        loss = nn.functional.cross_entropy(
            logits.flatten(0, 1), targets.flatten()
        )

        optimizer.zero_grad()
        loss.backward()
        optimizer.step()

        if step % 100 == 0:
            print(f"Step {step}/{config['steps']}  loss={loss.item():.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="configs/base.yaml")
    args = parser.parse_args()
    train(yaml.safe_load(Path(args.config).read_text(encoding="utf-8")))
`)
  f(experimentFolder + '/configs/base.yaml', "learning_rate: 0.0003\nbatch_size: 64\nvocab_size: 4096\nhidden_size: 256\nsteps: 20000\nseed: 42\n")
  f(experimentFolder + '/configs/warmup.yaml', "learning_rate: 0.0002\nbatch_size: 64\nvocab_size: 4096\nhidden_size: 256\nsteps: 20000\nseed: 17\n")
  f(experimentFolder + '/README.md', "# GPT Mini · 实验演示\n\n使用 PyTorch 训练一个小型 token 预测模型，配置位于 configs/，示例训练日志位于 logs/。\n两个进程各使用一张显卡，分别运行 baseline 和 warmup 配置。\n\n运行命令见 run.sh。\n")
  f(experimentFolder + '/run.sh', "CUDA_VISIBLE_DEVICES=0 python train.py --config configs/base.yaml > logs/baseline.log &\nCUDA_VISIBLE_DEVICES=1 python train.py --config configs/warmup.yaml > logs/warmup.log &\nwait\n")
  ;[['pics/架构图.png', 120000], ['pics/photo.jpg', 340000], ['report.xlsx', 18000], ['paper.pdf', 2300000]].forEach(([n, z]) => VFS.set('/home/demo/projects/llm-train/' + n, { dir: false, size: z as number, mtime: 1762300000 }))
  d('/home/demo/projects/llm-train/pics')
  f(experimentFolder + '/logs/baseline.log', 'Step 14200/20000  loss=0.0821\nStep 14300/20000  loss=0.0804\nStep 14400/20000  loss=0.0788\n')
  f(experimentFolder + '/logs/warmup.log', 'Step 11400/20000  loss=0.1192\nStep 11500/20000  loss=0.1163\nStep 11600/20000  loss=0.1140\n')
})()

const mockRev = (t: string) => `${t.length}:${[...t].reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 7)}`
// 工具箱账号：登录前是随机名，登录后是演示账号
S.nick = 'happypotato27'
let A: any = { username: 'demo', bio: '', pw: true, links: { phone: '138****0000', coderland: 'demo' } }
const maskTo = (k: string, t: string) => (k === 'phone' ? `${t.slice(0, 3)}****${t.slice(-4)}` : t.replace(/^(..).*(@.*)$/, '$1****$2'))
const acctStatus = () => (S.acct ? { bound: true, name: A.username, username: A.username, avatar: '' } : { bound: false, name: S.nick })
const acctView = () => ({ ok: true, ...acctStatus(), bio: A.bio, has_password: A.pw, need_old: A.pw, links: A.links })
const tellAcct = () => emitLocal('account:event', { state: 'ok', status: acctStatus(), skipped: [] })
const enter = (a: any) => { if (a) A = { bio: '', ...a }; S.acct = true; tellAcct(); emitLocal('hosts:synced', {}); setTimeout(() => emitLocal('hostsync:ask', {}), 900); return { ok: true, status: acctStatus() } }

export const mock: any = {
  autostart_get: () => ({ enabled: !!S.autostart, supported: true, exe: 'C:\\Users\\demo\\AppData\\Local\\Programs\\ClaudeToolbox\\ClaudeToolbox.exe' }),
  autostart_set: (on: boolean) => { S.autostart = !!on; return { ok: true, enabled: !!S.autostart, supported: true } },
  app_info: () => {
    const q = new URLSearchParams(location.search)
    const pf = q.get('platform') || (q.get('glass') === '1' ? 'darwin' : 'win32')
    return { version: '2.0.0', platform: pf, settings: S.settings, remote: {}, mode: q.get('mode') || 'app', installed: false }
  },
  installer_state: () => ({ mode: new URLSearchParams(location.search).get('mode') || 'installer', version: '2.0.0', default_dir: 'C:\\Users\\demo\\AppData\\Local\\Programs\\ClaudeToolbox', existing: new URLSearchParams(location.search).get('existing') ? { dir: 'C:\\Users\\demo\\AppData\\Local\\Programs\\ClaudeToolbox', version: '1.4.2' } : null }),
  installer_pick_dir: () => 'D:\\软件\\ClaudeToolbox',
  installer_run: async () => { ;(async () => { for (let k = 1; k <= 10; k++) { await sleep(250); emitLocal('inst:progress', { pct: k * 10, text: k < 9 ? '正在复制程序文件…' : '创建桌面快捷方式…' }) } emitLocal('inst:done', { ok: true, exe: 'C:\\x\\ClaudeToolbox.exe' }) })(); return true },
  uninstall_run: async () => { ;(async () => { for (let k = 1; k <= 5; k++) { await sleep(300); emitLocal('inst:progress', { pct: k * 20, text: '删除程序文件…' }) } emitLocal('inst:done', { ok: true }) })(); return true },
  installer_launch: () => true, installer_exit: () => true,
  settings_set: (k: string, v: any) => { S.settings[k] = v; return true },
  pick_files: () => [],
  pick_folder: () => 'C:\\Users\\demo\\Downloads',
  history_list: (kind: string) => (S.history || (S.history = [
    { id: 'a1', kind: 'ppt', name: '期末答辩.pptx', output: 'C:\\Users\\demo\\Downloads\\期末答辩_定图.pptx', ok: true, detail: '32 页 · 3840×2160', size: 48_300_000, time: 1795270000, exists: true },
    { id: 'a2', kind: 'ppt', name: '损坏的文件.pptx', output: '', ok: false, detail: '无法打开演示文稿', size: 0, time: 1795260000, exists: false },
    { id: 'b1', kind: 'convert', name: '会议录像.mov', output: 'C:\\Users\\demo\\Downloads\\会议录像.mp4', ok: true, detail: '转成 MP4', size: 120_000_000, time: 1795250000, exists: true },
  ])).filter((e: any) => e.kind === kind),
  history_remove: (id: string) => { S.history = (S.history || []).filter((e: any) => e.id !== id); emitLocal('history:changed', {}); return true },
  history_clear: (kind: string) => { S.history = (S.history || []).filter((e: any) => e.kind !== kind); emitLocal('history:changed', {}); return true },
  reveal: () => true, start_drag: () => true,
  open_url: (u: string) => { window.open(u, '_blank'); return true },
  file_info: (paths: string[], kind: string) => paths.filter((p) => kind === 'any' || (kind === 'ppt' ? /\.(pptx?|ppsx)$/i.test(p) : kind === 'pdf' ? /\.pdf$/i.test(p) : /\.(mp4|mp3|wav|png|jpg)$/i.test(p))).map((p) => ({ path: p, name: p.split(/[\\/]/).pop(), size: kind === 'pdf' ? 2_450_000 : 48_000_000, kind: kind === 'ppt' ? 'ppt' : kind === 'pdf' ? 'pdf' : kind === 'media' ? (/\.(mp3|wav)$/i.test(p) ? 'audio' : /\.(png|jpg)$/i.test(p) ? 'image' : 'video') : 'file' })),
  busy_text: () => [],
  ppt_detect: () => 'Microsoft PowerPoint',
  ppt_start: async (files: any[]) => {
    ;(async () => {
      for (let i = 0; i < files.length; i++) {
        emitLocal('ppt:file', { idx: i, state: 'run' })
        for (let k = 1; k <= 10; k++) { await sleep(150); emitLocal('ppt:progress', { idx: i, i: k, n: 10 }) }
        emitLocal('ppt:file', { idx: i, state: 'done', output: String(files[i]?.path || files[i]).replace(/\.\w+$/, '_定图.pptx'), pages: 10, w: 3840, h: 2160 })
      }
      emitLocal('ppt:done')
    })()
    return true
  },
  ppt_stop: () => true,
  convert_targets: () => ({
    video: [{ key: 'mp4', label: 'MP4（H.264，兼容最好）' }, { key: 'mp4-h265', label: 'MP4（H.265，体积小）' }, { key: 'webm', label: 'WebM' }, { key: 'mp3', label: '只要声音 · MP3' }],
    audio: [{ key: 'mp3', label: 'MP3' }, { key: 'flac', label: 'FLAC' }, { key: 'wav', label: 'WAV' }],
    image: [{ key: 'jpg', label: 'JPG' }, { key: 'png', label: 'PNG' }, { key: 'webp', label: 'WebP' }],
  }),
  ff_status: () => ({ ready: true }),
  ff_download: () => true,
  convert_start: async (items: any[]) => {
    ;(async () => {
      for (let i = 0; i < items.length; i++) {
        emitLocal('cv:file', { idx: i, state: 'run' })
        for (let k = 1; k <= 8; k++) { await sleep(120); emitLocal('cv:progress', { idx: i, f: k / 8, eta: 8 - k }) }
        emitLocal('cv:file', { idx: i, state: 'done', output: String(items[i].path).replace(/\.\w+$/, '.' + items[i].target), size: 5_000_000 })
      }
      emitLocal('cv:done')
    })()
    return true
  },
  convert_stop: () => true,
  pdf_inspect: async (paths: string[]) => Object.fromEntries(paths.map((p) => [p, { ok: true, pages: 12, fixed: /fixed|已修/i.test(p), encrypted: false }])),
  pdf_fix_start: async (files: string[]) => {
    ;(async () => {
      for (let i = 0; i < files.length; i++) {
        const path = files[i]
        emitLocal('pdf:file', { idx: i, path, state: 'run' })
        if (/fixed|已修/i.test(path)) {
          await sleep(180)
          emitLocal('pdf:file', { idx: i, path, state: 'skip', reason: 'already_fixed', pages: 12, size: 2_450_000 })
          continue
        }
        for (let k = 1; k <= 8; k++) { await sleep(140); emitLocal('pdf:progress', { idx: i, path, i: k, n: 8 }) }
        const out = path.replace(/\.pdf$/i, '_划词修复.pdf')
        emitLocal('pdf:file', { idx: i, path, output: out, state: 'done', pages: 12, coverage: 99.4, seconds: 1.6, size: 3_120_000, old_size: 2_450_000, errors: [] })
      }
      emitLocal('pdf:done')
    })()
    return true
  },
  pdf_fix_stop: () => true,
  ssh_hosts: () => ({ ok: true, hosts: S.hosts.map((h: any) => ({ ...h, same_account: !!S.acct && !!h.same_account, synced: !!S.acct && (h.synced || !!h.same_account) })), key: S.key, auto_key: !!S.autoKey, status: windowsPreview ? Object.fromEntries(S.hosts.map(({ alias }: { alias: string }) => [alias, mockSshStatus(alias)])) : undefined, config: 'C:\\Users\\demo\\.ssh\\config' }),
  ssh_extract: async (_a: string, parent: string, names: string[], here: boolean) => { await sleep(1200); return { ok: true, count: names.length, created: here ? [] : names.map((n) => parent + '/' + n.replace(/\.(zip|tar\.gz|tgz|7z|rar)$/i, '')) } },
  ssh_archive: async (_a: string, parent: string, names: string[], kind: string) => { await sleep(1200); VFS.set(vfsNorm(parent + '/' + (names.length === 1 ? names[0].replace(/\.[^.]+$/, '') : '压缩包') + (kind === 'zip' ? '.zip' : '.tar.gz')), { dir: false, size: 12345 }); return { ok: true, count: names.length, created: [parent + '/' + (names.length === 1 ? names[0].replace(/\.[^.]+$/, '') : '压缩包') + (kind === 'zip' ? '.zip' : '.tar.gz')] } },
  ssh_check: async (alias: string) => { await sleep(300 + Math.random() * 900); return mockSshStatus(alias) },
  vsc_install: (alias: string) => { ;(async () => { const P = (step: string, pct: number, text: string) => emitLocal('vsc:progress', { alias, step, pct, text }); P('check', 30, '本机 VS Code 1.146.0，正在连接 ' + alias + '…'); await sleep(700)
    for (let k = 0; k <= 10; k++) { P('download', k * 10, `正在下载 ${(k * 5.8).toFixed(1)} MB / 58.0 MB`); await sleep(220) }
    for (let k = 0; k <= 10; k++) { P('upload', k * 10, `正在上传 ${(k * 5.8).toFixed(1)} / 58.0 MB`); await sleep(220) }
    P('extract', 0, '正在服务器上解压…'); await sleep(1200)
    emitLocal('vsc:done', { alias, ok: true, text: `已在 ${alias} 上装好 VS Code Server（1.146.0）。回到 VS Code 重新连接就行。` }) })(); return { ok: true } },
  // ---- GPU 总览（浏览器里调界面用的假数据）：只在打开页面/点刷新时采样一次
  gpu_state: () => ({ samples: mockSamples() }),
  gpu_sample_now: () => { const m = mockSamples(); setTimeout(() => { for (const a of Object.keys(m)) emitLocal('gpu:sample', { alias: a, sample: m[a] }) }, 300); return { ok: true, busy: false } },
  clip_poll: async (_since?: number) => ({ seq: 1 }),
  clip_set: async (_text: string) => ({ ok: true, seq: 2 }),
  ssh_password: async (_alias: string) => ({ ok: true, password: 'demo-pass-123' }),
  ssh_test: async (h: any) => { await sleep(500); return h.password === 'bad' ? { ok: false, error: '认证失败：密码或密钥不对。' } : { ok: true, via: h.password ? 'password' : 'key', os: 'Linux' } },
  ssh_save: (h: any, old?: string) => {
    const i = S.hosts.findIndex((x: any) => x.alias === (old || h.alias))
    const n = { alias: h.alias, host: h.addrs?.[0]?.host || h.host, user: h.user, port: h.addrs?.[0]?.port || h.port || 22, identity: h.identity || '', has_password: !!h.password || (i >= 0 && S.hosts[i].has_password), managed: true, ...(i >= 0 ? {} : { added: true, synced: !!S.acct, os: { family: 'linux', name: 'Ubuntu 24.04' } }) }
    if (i >= 0) S.hosts[i] = { ...S.hosts[i], ...n }; else { S.hosts.push(n); void mock.gpu_sample_now() }
    return { ok: true, host: n, note: S.autoKey ? '已自动配置密钥。' : '' }
  },
  ssh_delete: (a: string) => { S.hosts = S.hosts.filter((x: any) => x.alias !== a); return true },
  ssh_delete_batch: (aliases: string[]) => { const s = new Set(aliases || []); S.hosts = S.hosts.filter((x: any) => !s.has(x.alias)); return { ok: true, deleted: [...s] } },
  ssh_set_remark: (a: string, remark: string) => { const h = S.hosts.find((x: any) => x.alias === a); if (h) (h as any).remark = (remark || '').trim(); return { ok: true, host: h } },
  ssh_set_pinned: (a: string, pinned: boolean) => { const h = S.hosts.find((x: any) => x.alias === a); if (h) { (h as any).pinned = !!pinned; (h as any).pinned_at = pinned ? Math.floor(Date.now() / 1000) : 0 } return { ok: true, host: h } },
  ssh_share_send: (aliases: string[], target: string) => ({ ok: true, to_user: target, to_name: target, online_devices: 1, count: (aliases || []).length }),
  ssh_key_all: async () => {
    for (let i = 0; i < S.hosts.length; i++) { emitLocal('ssh:keyprogress', { i, n: S.hosts.length, alias: S.hosts[i].alias }); await sleep(400) }
    S.key = { exists: true, path: 'C:\\Users\\demo\\.ssh\\claude_toolbox_ed25519', fingerprint: 'SHA256:q3fQ0m8mT2yX1nB7cJz9L4v5R6s8wKpA2dEh0uYtGgI' }
    S.hosts.forEach((h: any) => { h.identity = '~/.ssh/claude_toolbox_ed25519' })
    return { ok: true, key: S.key, results: S.hosts.map((h: any, i: number) => (i === 2 ? { alias: h.alias, ok: false, error: '认证失败：密码或密钥不对。' } : { alias: h.alias, ok: true, error: '' })) }
  },
  ssh_key_info: () => ({ exists: true, path: 'C:\\Users\\demo\\.ssh\\claude_toolbox_ed25519', fingerprint: 'SHA256:demo' }),
  ssh_key_export: () => ({ ok: true }),
  download_dir_info: () => ({ path: S.dl || 'C:\\Users\\demo\\Downloads', custom: !!S.dl }),
  download_dir_pick: () => { S.dl = 'D:\\文件\\下载'; return { path: S.dl, custom: true } },
  download_dir_reset: () => { S.dl = ''; return { path: 'C:\\Users\\demo\\Downloads', custom: false } },
  open_path: () => true,
  ssh_auto_key: (on: boolean) => { S.autoKey = on; return true },
  // 虚拟文件系统（所有主机共用一份，浏览器里调界面用）
  ssh_ls: (alias: string, path: string) => {
    const defaultFolder = windowsPreview && alias === previewExperiment.host ? previewExperiment.folder : '/home/demo'
    const p = vfsNorm(path || defaultFolder)
    if (!VFS.has(p) || !VFS.get(p)!.dir) return { ok: false, error: '没有这个文件夹：' + p }
    const pre = p === '/' ? '/' : p + '/'
    const entries = [...VFS.entries()].filter(([k]) => k !== p && k.startsWith(pre) && !k.slice(pre.length).includes('/'))
      .map(([k, v]) => ({ name: k.slice(pre.length), dir: v.dir, size: v.dir ? 4096 : v.size ?? (v.text || '').length, mtime: v.mtime || 1762000000 }))
    return { ok: true, path: p, entries }
  },
  ssh_find_module: async () => ({ ok: false, error: '' }),
  ssh_py_paths: async () => ({ ok: true, paths: [] }),
  ssh_py_open: async () => ({ ok: false }),
  ssh_py_sync: async () => ({ ok: false }),
  ssh_py_ask: async () => ({ ok: false }),
  ssh_mkdir: (_a: string, dir: string, name: string) => { VFS.set(vfsNorm(dir + '/' + name), { dir: true }); return { ok: true } },
  ssh_rename: (_a: string, dir: string, from: string, to: string) => {
    const a = vfsNorm(dir + '/' + from), b = vfsNorm(dir + '/' + to)
    for (const [k, v] of [...VFS.entries()]) if (k === a || k.startsWith(a + '/')) { VFS.delete(k); VFS.set(b + k.slice(a.length), v) }
    return { ok: true }
  },
  ssh_trash: (_a: string, dir: string, n: string[]) => { n.forEach((x) => vfsDel(vfsNorm(dir + '/' + x))); return { ok: true, count: n.length, big: false, pairs: n.map((x) => [dir + '/' + x, '/home/u/.local/share/Trash/files/' + x]) } },
  ssh_rm: (_a: string, dir: string, n: string[]) => { n.forEach((x) => vfsDel(vfsNorm(dir + '/' + x))); return { ok: true, count: n.length } },
  paperdl_health: async () => ({ ok: true, jobs: 3, pending: 0, s2_key: true }),
  paperdl_search: async (t: string) => ({ ok: true, items: [
    { title: 'DEA-Net: Single Image Dehazing Based on Detail-Enhanced Convolution', year: 2023, venue: 'IEEE Transactions on Image Processing', citations: 960, doi: '10.1109/TIP.2024.3354108', provider: 'ieee', is_oa: false },
    { title: 'Wavelet-based diffusion transformer for image dehazing', year: 2026, venue: 'Pattern Recognition Letters', citations: 2, doi: '10.1016/j.patrec.2026.01.016', provider: 'elsevier', is_oa: false },
    { title: 'A comprehensive survey on image dehazing for different scenes', year: 2023, venue: 'Multimedia Tools and Applications', citations: 41, doi: '10.1007/s11042-023-17292-8', provider: 'springer', is_oa: false },
  ] }),
  paperdl_submit: async (doi: string, title?: string) => ({ ok: true, job_id: 'mock-' + Date.now(), doi, provider: doi.includes('10.1109') ? 'ieee' : doi.includes('10.1016') ? 'elsevier' : 'springer' }),
  paperdl_status: async (id: string) => ({ ok: true, id, status: 'running', bytes: null }),
  paperdl_download: async (id: string) => ({ ok: true, path: 'C:////Users////demo////AppData////Roaming////MajingToolbox////papers////' + id + '.pdf' }),
  paperdl_open_folder: async () => ({ ok: true, path: 'papers' }),
  paperdl_open_file: async (p: string) => ({ ok: true, path: p }),
  // 实验记录的示例数据（浏览器里调界面用）
  ssh_env: async (alias: string) => {
    await sleep(700)
    if (alias === 'cloud-hk') return { ok: false, error: '连接超时，请检查网络。' }
    const conda = alias !== 'nas'
    const envs = [['system', '系统环境', '3.10.12', ''], ...(conda ? [['base', 'base', '3.11.7', ''], ['llm', 'llm', '3.11.9', '2.6.0'], ['sr', 'sr', '3.10.13', '2.1.0'], ['mamba', 'mamba', '3.10.18', '2.1.1'], ['data', 'data', '3.12.1', ''], ['old', 'old', '3.8.18', '1.12.1'], ['eval', 'eval', '3.10.13', '2.3.0'], ['notebook', 'notebook', '3.11.4', '']] : [])].map(([id, name, py, torch]) => ({ id: id === 'system' ? id : `/home/demo/miniconda3/envs/${id}`, name, py, torch, exe: id === 'system' ? '/usr/bin/python3' : `/home/demo/miniconda3/envs/${id}/bin/python` }))
    return { ok: true, can: true, cur: S.envs?.[alias] || envs[conda ? 1 : 0].id, envs }
  },
  ssh_curve_runs: async (alias: string) => {
    await sleep(500)
    const now = Date.now() / 1000, mk = (id: string, name: string, started: string, live = false) => ({ path: `/home/demo/projects/llm-train/wandb/offline-run-${started.replace(/[-:]/g, '').replace(' ', '_')}00-${id}/run-${id}.wandb`, id, name, dir: '/home/demo/projects/llm-train/wandb', started, mtime: now - (live ? 20 : 90000), size: 9e6, live })
    return { ok: true, runs: alias === 'nas' ? [] : [mk('a1b2c3', 'llama-lora-r16', '2026-12-23 08:10', true), mk('d4e5f6', 'llama-lora-r8', '2026-12-21 21:35'), mk('x7y8z9', 'baseline', '2026-12-20 10:02')] }
  },
  ssh_curve_read: async (_a: string, path: string, rev = '', view: any = {}) => {
    await sleep(view.cached ? 80 : 350)
    const { axis = 'auto', points = 300, only, lo, hi } = view, W = window as any
    const live = path.includes('a1b2c3'), t0 = (W.__curve0 ??= Date.now()), first = !rev && !view.cached && live && !W.__curveSeen
    const N = live ? (first ? 700 : 1800 + Math.floor((Date.now() - t0) / 1000) * 2) : 4000, now = `${N}:${axis}`
    if (first) W.__curveSeen = true
    const seed = path.length + path.charCodeAt(path.length - 8), epoch = (i: number) => +(i / 180).toFixed(3)
    const rnd = (i: number, k: number) => { const v = Math.sin(i * 12.9898 + k * 78.233 + seed) * 43758.5453; return v - Math.floor(v) - 0.5 }
    const make = (key: string, every: number, f: (i: number, k: number) => number, k: number, bad = 0) => {
      const ax = axis === 'auto' ? (key.startsWith('val') ? 'epoch' : 'step') : axis === key ? 'step' : axis
      let pts: [number, number][] = []
      for (let i = every; i <= N; i += every) pts.push([ax === 'step' ? i : ax === 'epoch' ? epoch(i) : i * 7.3 + (ax === 'wall' ? Math.floor(t0 / 1000) - 14000 : 0), +f(i, k).toPrecision(6)])
      const ys = pts.map((p) => p[1]), info = { key, axis: ax, n: ys.length, min: Math.min(...ys), max: Math.max(...ys), bad, bad_step: bad ? 1210 : null }
      if (lo != null) pts = pts.filter((p) => p[0] >= lo && p[0] <= hi)
      if (pts.length <= 1000) return { ...info, x: pts.map((p) => p[0]), y: pts.map((p) => p[1]) }
      const out: number[][] = [], w = (pts[pts.length - 1][0] - pts[0][0]) / points; let at = -1
      for (const [x, y] of pts) { const b = Math.min(points - 1, Math.floor((x - pts[0][0]) / w)); if (b !== at) { out.push([x, y, y, y]); at = b } else { const t = out[out.length - 1]; t[0] = x; t[1] = y; t[2] = Math.min(t[2], y); t[3] = Math.max(t[3], y) } }
      return { ...info, x: out.map((t) => t[0]), y: out.map((t) => t[1]), lo: out.map((t) => t[2]), hi: out.map((t) => t[3]) }
    }
    const loss = (a: number, b: number) => (i: number, k: number) => a * Math.exp(-i / 500) + b + rnd(i, k) * 0.35 * (0.3 + Math.exp(-i / 700))
    const psnr = (top: number) => (i: number, k: number) => top - 9 * Math.exp(-i / 600) + rnd(i, k) * 0.5
    const base = { ok: true, rev: now, more: first, got: first ? 3.4e6 : 9e6, size: 9e6, finished: !live, state: live ? '' : path.includes('x7y8z9') ? 'failed' : 'finished', name: '', note: '', step: N }
    if (rev === now && !only) return { ...base, same: true }
    const series = [make('train/loss', 1, loss(2.6, 0.42), 1), make('train/pixel_loss', 1, loss(1.1, 0.2), 2), make('train/grad_norm', 1, (i, k) => 1.2 + Math.abs(rnd(i, k)) * (i % 300 < 4 ? 14 : 1.6), 3, 3), make('train/lr', 1, (i) => 3e-4 * (i < 200 ? i / 200 : 0.5 + 0.5 * Math.cos((i / 5000) * Math.PI)), 4),
      make('val/loss', 100, loss(2.4, 0.5), 5), make('val/psnr', 100, psnr(31.4), 6), make('val/ssim', 100, (i, k) => 0.93 - 0.3 * Math.exp(-i / 600) + rnd(i, k) * 0.012, 7),
      ...['img001', 'img002', 'img010'].map((n, j) => make('val_per_image/psnr_' + n, 100, psnr(28 + j * 2), 8 + j)), make('epoch', 1, epoch, 0), make('samples', 1, (i) => i * 64, 0), make('train/weight_decay', 1, () => 0.01, 0), make('total_epoch', 1, () => 28, 0)]
    return { ...base, axes: ['epoch', 'samples'], series: only ? series.filter((s) => s.key === only) : series }
  },
  ssh_run_line: async (alias: string, path: string) => { await sleep(250); const i = path.lastIndexOf('/'), id = S.envs?.[alias] || '/home/demo/miniconda3/envs/base'; return { ok: true, line: `cd ${path.slice(0, i)} && ${id === 'system' ? '/usr/bin/python3' : id + '/bin/python'} ${path.slice(i + 1)}` } },
  ssh_set_env: async (alias: string, env: string) => { await sleep(80); S.envs = { ...S.envs, [alias]: env }; return { ok: true, cur: env } },
  ssh_sysinfo: async (alias: string) => ({ ok: true, hasDesktop: alias !== 'nas', family: 'linux', name: 'Ubuntu 22.04.4 LTS', arch: 'x86_64', container: true, gpus: 2, cloudPath: windowsPreview && alias === previewExperiment.host ? previewExperiment.folder : '/home/demo/projects', cpu: { model: 'AMD EPYC 7763 64-Core Processor', cores: 128, usage: 23 }, mem: { total: 268435456000, used: 98000000000 }, disks: [{ kind: 'system', mount: '/', total: 214748364800, used: 70000000000, nominal: true }, { kind: 'mount', mount: '/data0', total: 210000000000, used: 200000000 }, { kind: 'cloud', mount: '/cloud', total: 1073741824000, used: 457000000000 }] }),
  ssh_tail: async (_a: string, path: string, offset?: number | null) => {
    const line = (k: number) => `[epoch ${Math.floor(k / 20) + 1}/100][${(k % 20) * 50}/1000] loss ${(0.9 / Math.sqrt(k + 1) + 0.01).toFixed(4)}  psnr ${(31.6 - 9 / Math.sqrt(k + 1)).toFixed(2)} dB`
    const from = offset ?? 0, to = offset == null ? 400 : offset + 1
    return { ok: true, fresh: offset == null, cut: offset == null, offset: to, size: to, text: Array.from({ length: to - from }, (_, i) => line(from + i) + '\n').join(''), path }
  },
  ssh_read_file: async (_a: string, path: string) => {
    await sleep(150)
    const f = VFS.get(vfsNorm(path))
    if (!f) return { ok: false, error: '文件不存在', why: 'gone' }
    if (f.dir) return { ok: false, error: '这是文件夹。' }
    if (f.text === undefined) return { ok: false, error: '这种文件没法预览', why: 'bin' }
    return { ok: true, text: f.text, encoding: 'utf-8', size: f.text.length, mtime: f.mtime || 0, rev: mockRev(f.text) }
  },
  // 预览用：按扩展名现生成一份字节（PNG 用画布画、PDF 手写最小文件、表格临时用 xlsx 库生成）
  term_follow_env: async (_a: string, sure: string[], ask: string[]) => ({ ok: true, ids: [...sure, ...ask] }),
  ssh_arc_list: async () => { await sleep(300); const items: [string, number, boolean][] = [['data/', 0, true], ['data/train/', 0, true], ...Array.from({ length: 12 }, (_, i) => [`data/train/${String(i + 1).padStart(4, '0')}.png`, 480000 + i * 9100, false] as [string, number, boolean]), ['data/readme.txt', 812, false], ['data/meta.json', 20480, false]]; return { ok: true, items, count: 14, total: items.reduce((a, x) => a + x[1], 0), more: false, size: 5400000 } },
  ssh_read_bytes: async (_a: string, path: string) => {
    await sleep(200)
    const p = vfsNorm(path), ext = p.split('.').pop()!.toLowerCase()
    const f = VFS.get(p)
    if (!f) return { ok: false, error: '文件不存在', why: 'gone' }
    const enc = (u: Uint8Array) => { let t = ''; for (let i = 0; i < u.length; i++) t += String.fromCharCode(u[i]); return btoa(t) }
    if (ext === 'png' || ext === 'jpg') {
      const c = document.createElement('canvas'); c.width = 640; c.height = 360
      const g = c.getContext('2d')!; const gr = g.createLinearGradient(0, 0, 640, 360); gr.addColorStop(0, '#4f8cff'); gr.addColorStop(1, '#ff7ac8'); g.fillStyle = gr; g.fillRect(0, 0, 640, 360)
      g.fillStyle = '#fff'; g.font = '48px sans-serif'; g.fillText('预览 ' + p.split('/').pop(), 40, 190)
      return { ok: true, b64: c.toDataURL(ext === 'png' ? 'image/png' : 'image/jpeg').split(',')[1], size: 1, mtime: 0 }
    }
    if (ext === 'xlsx') {
      const X = await import('xlsx')
      const wb = X.utils.book_new()
      X.utils.book_append_sheet(wb, X.utils.aoa_to_sheet([['模型', '参数量', 'Loss', '日期'], ['base', 1.3e9, 0.912, new Date(2026, 10, 1)], ['large', 7e9, 0.731, new Date(2026, 10, 8)], ['xl', 13e9, 0.655, new Date(2026, 10, 15)]], { cellDates: true }), '实验结果')
      X.utils.book_append_sheet(wb, X.utils.aoa_to_sheet([['step', 'lr'], [0, 0.0003], [100, 0.00029]]), '学习率')
      return { ok: true, b64: X.write(wb, { type: 'base64', bookType: 'xlsx' }), size: 1, mtime: 0 }
    }
    if (ext === 'pdf') {
      const NP = 5, objs: string[] = ['<</Type/Catalog/Pages 2 0 R>>', '<</Type/Pages/Kids[' + Array.from({ length: NP }, (_, i) => (3 + i * 2) + ' 0 R').join(' ') + ']/Count ' + NP + '>>']
      for (let i = 0; i < NP; i++) {
        const t = 'BT /F1 24 Tf 40 200 Td (Page ' + (i + 1) + ' Hello PDF) Tj 0 -40 Td (search me ' + (i + 1) + ') Tj ET'
        objs.push('<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents ' + (4 + i * 2) + ' 0 R/Resources<</Font<</F1 ' + (3 + NP * 2) + ' 0 R>>>>>>')
        objs.push('<</Length ' + t.length + '>>stream' + String.fromCharCode(10) + t + String.fromCharCode(10) + 'endstream')
      }
      objs.push('<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>')
      const pdf = '%PDF-1.4' + String.fromCharCode(10) + objs.map((o, i) => (i + 1) + ' 0 obj' + o + 'endobj').join(String.fromCharCode(10)) + String.fromCharCode(10) + 'trailer<</Root 1 0 R/Size ' + (objs.length + 1) + '>>' + String.fromCharCode(10) + '%%EOF'
      return { ok: true, b64: btoa(pdf), size: pdf.length, mtime: 0 }
    }
    return { ok: true, b64: enc(new TextEncoder().encode(f.text || '')), size: 1, mtime: 0 }
  },
  ssh_search_files: async (_a: string, root: string) => {
    await sleep(250)
    const r = vfsNorm(root).replace(/\/$/, '') + '/'
    return { ok: true, files: [...VFS].filter(([p, n]) => !n.dir && p.startsWith(r)).map(([p]) => p.slice(r.length)), limitHit: false }
  },
  ssh_search_text: async (_a: string, root: string, q: string, regex: boolean, cs: boolean, word: boolean) => {
    await sleep(350)
    const r = vfsNorm(root).replace(/\/$/, '') + '/', matches: any[] = []
    let rx: RegExp
    try { rx = new RegExp((word ? '\\b' : '') + (regex ? q : q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) + (word ? '\\b' : ''), cs ? '' : 'i') } catch { return { ok: false, error: '正则表达式写得不对。' } }
    for (const [p, n] of VFS) if (!n.dir && n.text && p.startsWith(r)) n.text.split('\n').forEach((t, i) => { if (rx.test(t)) matches.push({ path: p.slice(r.length), line: i + 1, text: t }) })
    return { ok: true, matches, limitHit: false }
  },
  ssh_write_file: async (_a: string, path: string, text: string, enc = 'utf-8', baseRev = '') => {
    await sleep(200)
    const p = vfsNorm(path), old = VFS.get(p)
    if (baseRev === 'new' ? old : baseRev && (!old || mockRev(old.text || '') !== baseRev)) return { ok: false, conflict: true, error: old && baseRev !== 'new' ? '这个文件在服务器上被改过了，和你打开时的不一样。' : baseRev === 'new' ? '已经有同名文件了。' : '这个文件在服务器上已经被删除或改名了。' }
    VFS.set(p, { dir: false, text, mtime: Date.now() / 1000 })
    return { ok: true, size: text.length, mtime: Date.now() / 1000, rev: mockRev(text) }
  },
  ssh_key_one: async () => { await sleep(800); return { ok: true } },
  log_js: () => true,
  log_info: () => ({ level: S.logLevel || 'off', path: 'C:\\Users\\demo\\AppData\\Roaming\\MajingToolbox\\app.log', size: 183000 }),
  log_set_level: (v: string) => { S.logLevel = v; return { ok: true, level: v, path: 'C:\\Users\\demo\\AppData\\Roaming\\MajingToolbox\\app.log', size: 183000 } },
  log_upload: async () => { await sleep(1200); return { ok: true, id: 'demo-20261205-1', chars: 183000 } },
  log_open: () => true,
  devsec_exit_ips: async () => { await sleep(500); return { ok: true, data: { cn: { ip: '203.0.113.8', source: 'ip138' }, cf: { ip: '198.51.100.7', loc: 'jp' }, claude: { ip: '198.51.100.7', loc: 'jp', ms: 180 } } } },
  devsec_geoip: async () => { await sleep(300); return { ok: true, data: { country: 'Japan', region: 'Tokyo', city: 'Tokyo', isp: 'Example ISP', country_code: 'jp' } } },
  devsec_risk: async () => { await sleep(900); return { ok: true, data: { countryCode: 'jp', country: 'Japan', region: 'Tokyo', city: 'Tokyo', timezone: 'Asia/Tokyo', trust_score: 72, isResidential: true, is_vpn: false, is_proxy: false, is_tor: false, is_crawler: false, is_abuser: false, asn: 64500, asOrganization: 'Example ISP' } } },
  devsec_fix: async () => { await sleep(1200); S.dnsFixed = true; return { ok: true, data: { msg: '已修复（演示）。', changed: true } } },
  devsec_dns: async () => { await sleep(2500); return { ok: true, data: { servers: new URLSearchParams(location.search).get('leak') && !S.dnsFixed ? [{ ip: '203.0.113.53', isp: 'Example DNS', country_code: 'cn' }] : [], resolved: ['198.18.0.5'] } } },
  devsec_avail: async () => { await sleep(1200); return { ok: true, data: { sites: [{ name: 'claude.ai', ok: true, ms: 210 }, { name: 'anthropic.com', ok: true, ms: 320 }], status: 'none' } } },
  ssh_mv_paths: (_a: string, pairs: any[]) => { pairs.forEach(([x, y]: string[]) => { const a = vfsNorm(x), b = vfsNorm(y); for (const [k, v] of [...VFS.entries()]) if (k === a || k.startsWith(a + '/')) { VFS.delete(k); VFS.set(b + k.slice(a.length), v) } }); return { ok: true, count: pairs.length, pairs } },
  ssh_restore: (_a: string, pairs: any[]) => ({ ok: true, count: pairs.length }),
  ssh_rm_paths: (_a: string, p: any[]) => { p.forEach((x: string) => vfsDel(vfsNorm(x))); return { ok: true, count: p.length } },
  ssh_rmdir: () => ({ ok: true }),
  ssh_watch: () => ({ ok: true }),
  ssh_move: async (alias: string, paths: string[], dest: string) => {
    const t = (window as any).__mockMv || {}; await sleep(t.ms ?? 60); if (t.error) return { ok: false, error: t.error, pairs: [], dirs: {} }          // 测试用：慢、失败
    const nameOf = (p: string) => p.split('/').pop()!, pairs = paths.map((p) => [p, dest + '/' + nameOf(p)])
    pairs.forEach(([x, y]) => { const a = vfsNorm(x), b = vfsNorm(y); for (const [k, v] of [...VFS.entries()]) if (k === a || k.startsWith(a + '/')) { VFS.delete(k); VFS.set(b + k.slice(a.length), v) } })
    const dirs: Record<string, any> = {}
    for (const d of new Set([dest, ...paths.map((p) => p.slice(0, p.lastIndexOf('/')) || '/')])) dirs[d] = (mock as any).ssh_ls(alias, d).entries
    return { ok: true, count: paths.length, pairs, dirs }
  },
  ssh_cp: (_a: string, parent: string, names: string[], dest: string) => {
    names.forEach((x) => { const a = vfsNorm(parent + '/' + x), b = vfsNorm(dest + '/' + x); for (const [k, v] of [...VFS.entries()]) if (k === a || k.startsWith(a + '/')) VFS.set(b + k.slice(a.length), { ...v }) })
    return { ok: true, count: names.length, created: names.map((x) => dest + '/' + x) }
  },
  ssh_drag: async () => ({ ok: true }),
  ssh_clip_copy: async (_alias: string, items?: any[]) => ({ ok: true, count: items?.length || 0 }),
  ssh_upload: async (alias: string, paths: string[] = [], dir = '') => { const names = paths.map((p) => p.split(/[\\/]/).pop()!); ;(async () => { for (let k = 1; k <= 8; k++) { await sleep(250); emitLocal('ssh:progress', { kind: 'up', sent: k * 4e6, total: 32e6, speed: 16e6, file: names[0] || 'demo.mp4' }) } if (dir) names.forEach((n) => VFS.set(vfsNorm(dir + '/' + n), { dir: false, size: 32e6, mtime: Math.floor(Date.now() / 1000) })); emitLocal('ssh:done', { ok: true, kind: 'up', alias, count: names.length || 1, secs: 2 }) })(); return { ok: true } },
  ssh_download: async (alias: string, _items?: any) => { ;(async () => { for (let k = 1; k <= 8; k++) { await sleep(250); emitLocal('ssh:progress', { kind: 'down', sent: k * 4e6, total: 32e6, speed: 16e6, file: 'notes.txt' }) } emitLocal('ssh:done', { ok: true, kind: 'down', alias, count: 1, secs: 2, dest: 'C:\\Users\\demo\\Downloads' }) })(); return { ok: true } },
  share_device_id: () => ({ ok: true, id: '100200300' }),
  share_info: () => S.share || {
    on: true, port: 41873, user: 'demo', device_id: '100200300', device_code: '100200300',
    enabled_pref: true, sharing: false, temp_pw: '',
    public: { host: 'code.zuicat.cn', port: 41764, user: '100200300', code: '100200300', username: S.acct ? 'demo' : '' },
    rdesk: { available: true, host_running: false, tun_active: false, tun_bypassed: true, phys_alias: 'WLAN', server: 'todesk.zuicat.cn', version: '1.5.5' },
    approved: [], pending: [], sessions: [],
  },
  share_open: () => {
    S.share = { ...mock.share_info(), sharing: true, temp_pw: '483920' }
    setTimeout(() => emitLocal('share:state', S.share), 20)
    return { ok: true, ...S.share }
  },
  share_close: () => {
    const stay = (l: any[] = []) => l.filter((x: any) => x.member)
    S.share = { ...mock.share_info(), sharing: false, temp_pw: '', approved: stay(S.share?.approved), pending: [], sessions: stay(S.share?.sessions) }
    setTimeout(() => emitLocal('share:state', S.share), 20)
    return { ok: true, ...S.share }
  },
  share_set_auto: (on: boolean) => ({ ok: true, ...(S.share || {}), enabled_pref: !!on }),
  rdesk_status: () => (S.share?.rdesk) || { available: true, host_running: false, tun_active: false, tun_bypassed: true, phys_alias: 'WLAN', server: 'todesk.zuicat.cn', version: '1.5.5' },
  rdesk_open: async (alias: string) => {
    if ((window as any).__mockSetup) return { ok: false, need_setup: true, alias, ...(window as any).__mockSetup }      // 调试时在控制台设成 { platform: 'windows', installed: false }，看安装提示
    emitLocal('rdesk:progress', { alias, pct: 18, text: `正在通过 SSH 连接 ${alias}…`, done: false }); await sleep(260)
    emitLocal('rdesk:progress', { alias, pct: 48, text: `正在 ${alias} 上初始化远程桌面（首次连接需解压组件，请稍候）…`, done: false }); await sleep(360)
    emitLocal('rdesk:progress', { alias, pct: 82, text: '正在探测内网直连 / P2P 通道…', done: false }); await sleep(240)
    emitLocal('rdesk:progress', { alias, pct: 95, text: '正在打开远程桌面窗口（P2P 直连）…', done: false }); await sleep(180)
    emitLocal('rdesk:progress', { alias, pct: 100, text: '', done: true })
    return { ok: true, alias, mode: 'p2p', target: '1262178629', tun_bypassed: true, ...((window as any).__mockDesk ? { embed: true, ws_url: 'ws://127.0.0.1:9/' } : {}) }      // __mockDesk：调试时在控制台打开，看远控视图的布局
  },
  rdesk_setup: async (alias: string) => {
    emitLocal('rdesk:setup', { alias, pct: 30, text: '正在下载码境工具箱 (31.0 / 89.8 MB)' }); await sleep((window as any).__mockSetup ? 2500 : 400)
    if ((window as any).__mockSetup?.fail) return { ok: false, error: (window as any).__mockSetup.fail }
    emitLocal('rdesk:setup', { alias, pct: 85, text: '正在启动码境工具箱…' }); await sleep(400)
    return { ok: true, alias, mode: 'p2p', target: '82370191', tun_bypassed: true }
  },
  rdesk_connect_share: async (code: string, alias = '', pw = '') => {
    const r = await mock.ssh_connect_share(code, alias, pw)
    if (!r.ok) return r
    emitLocal('ssh:sharestep', { step: 'rdesk' })
    const rd = await mock.rdesk_open(r.alias)
    return { ...r, rdesk: rd }
  },
  share_respond: (id: string, allow: boolean) => {
    const pend = (S.share?.pending || []) as any[]
    const req = pend.find((x) => x.id === id)
    const rest = pend.filter((x) => x.id !== id)
    const approved = [...(S.share?.approved || [])]
    if (allow && req && !approved.some((u) => u.uid === req.uid)) approved.push({ uid: req.uid, username: req.username, name: req.name, avatar: req.avatar, ts: Date.now() / 1000 })
    S.share = { ...(S.share || {}), pending: rest, approved }
    setTimeout(() => emitLocal('share:state', S.share), 20)
    return { ok: true, ...S.share }
  },
  share_revoke: (uid: string) => {
    S.share = { ...(S.share || {}), approved: (S.share?.approved || []).filter((u: any) => u.uid !== uid), sessions: (S.share?.sessions || []).filter((s: any) => s.uid !== uid) }
    setTimeout(() => emitLocal('share:state', S.share), 20)
    return { ok: true, ...S.share }
  },
  share_member_add: (uid: string) => {
    const on = (l: any[] = []) => l.map((x: any) => (x.uid === uid ? { ...x, member: true } : x))
    S.share = { ...(S.share || {}), approved: on(S.share?.approved), sessions: on(S.share?.sessions) }
    setTimeout(() => emitLocal('share:state', S.share), 20)
    return { ok: true, ...S.share }
  },
  share_member_risk: () => ({ logged_in: !!S.acct, passwords: 3 }),
  share_kick: () => true,
  ssh_connect_share: async (code: string, alias = '', _pw = '') => {
    if (!S.acct) return { ok: false, need_login: true, error: '连别人的电脑要先登录。' }
    emitLocal('ssh:sharestep', { step: 'approve' }); await sleep(600)
    if (_pw === '000000') return { ok: false, error: '密码不对，还能再试 4 次' }      // 看密码错的样子
    if (/reject/.test(location.search) && !_pw) { await sleep(6000); return { ok: false, error: '对方拒绝了连接申请' } }      // 看等待/被拒绝的样子
    emitLocal('ssh:sharestep', { step: 'save' }); await sleep(200)
    emitLocal('ssh:sharestep', { step: 'key' }); await sleep(500)
    const al = alias.trim() || code
    const h = { alias: al, host: 'code.zuicat.cn', user: code, port: 41764, identity: '~/.ssh/claude_toolbox_ed25519', has_password: false, common_key: true, managed: true }
    S.hosts = [...S.hosts.filter((x: any) => x.alias !== al), h]
    return { ok: true, host: h, alias: al, code, account: 'demo', key_ok: true, key_error: '', note: `已连接并配好免密密钥，可直接 ssh ${al}` }
  },
  ssh_cancel: () => true,
  term_open: async (alias: string) => {
    const W = window as any
    W.__mockEmit = emitLocal                                   // 调试用：在控制台里模拟 term:close 等事件
    if (W.__termFail > 0) { W.__termFail--; await sleep(100); return { ok: false, error: '连接超时', conn: true } }
    const id = 't' + Math.random().toString(36).slice(2, 6)
    const prompt = 'demo@' + alias + ':~$ '
    terminalPrompts.set(id, prompt)
    setTimeout(() => emitLocal('term:data', { id, data: 'Ubuntu 24.04 LTS\r\n\r\n' + prompt }), 200)
    ;(window as any).__tid = id
    return { ok: true, id, via: 'key' }
  },
  term_input: (id: string, data: string) => {
    if (data.length > 1 && data.endsWith('\r')) { emitLocal('term:data', { id, data: data.replace(/[\x15\x1b\r]/g, '') + '\r\n' }); if (/python/.test(data)) { setTimeout(() => emitLocal('term:data', { id, data: 'epoch 1/2  loss 0.412\r\nepoch 2/2  loss 0.287\r\n' }), 600); setTimeout(() => emitLocal('term:data', { id, data: terminalPrompts.get(id) ?? '$ ' }), 1500) } return true }
    emitLocal('term:data', { id, data: data === '\r' ? '\r\n' + (terminalPrompts.get(id) ?? '$ ') : data })
    return true
  },
  term_resize: () => true,
  term_close: (id: string) => { terminalPrompts.delete(id); return true },
  remote_send: async (cmd: any) => {
    await sleep(200)
    if (cmd.cmd === 'set_password') { remoteState = { ...remoteState, has_password: true, password: cmd.password }; setTimeout(() => emitLocal('remote:event', remoteState), 50); return { ok: true } }
    if (cmd.cmd === 'set') { remoteState = { ...remoteState, ...('allow' in cmd ? { allow: cmd.allow, online: cmd.allow } : {}), ...('confirm' in cmd ? { confirm: cmd.confirm } : {}) }; setTimeout(() => emitLocal('remote:event', remoteState), 50); return { ok: true } }
    if (cmd.cmd === 'connect') {
      setTimeout(() => emitLocal('remote:event', { ev: 'sessions', out: [{ target: cmd.target, name: '对方电脑', alias: 'coderland-' + cmd.target, since: Date.now() / 1000 }], in: [{ from: '654321', name: '小王', sid: 's1', since: Date.now() / 1000, conns: 2 }] }), 100)
      return { ok: true, alias: 'coderland-' + cmd.target, name: '对方电脑' }
    }
    return { ok: true }
  },
  open_terminal: () => ({ ok: true }),
  win_fs: () => !!(window as any).__mockFs,
  win_fullscreen: (on: boolean) => { (window as any).__mockFs = !!on; return !!on },
  open_vscode: async (alias: string, _path?: string) => {
    ;(async () => {
      const steps: [string, number, string][] = [['check', 0, '正在检查 ' + alias + ' 的环境…'], ['check', 30, '本机 VS Code 1.150.0，正在连接 ' + alias + '…'],
        ['download', 0, '正在下载（x64）…'], ['download', 50, '正在下载 95 / 190 MB'], ['download', 100, '正在下载 190 / 190 MB'],
        ['upload', 0, '正在上传到 ' + alias + '…'], ['upload', 60, '正在上传 114 / 190 MB'], ['extract', 0, '正在服务器上解压…'], ['verify', 90, '正在确认服务端能运行…'], ['launch', 100, '环境没问题，正在打开 VS Code…']]
      for (const [step, pct, text] of steps) { emitLocal('vsc:progress', { alias, step, pct, text }); await sleep(800) }
      emitLocal('vsc:open', { alias, ok: true })
    })()
    return { ok: true, pending: true }
  },
  update_check: () => true,
  set_titlebar: () => true,
  win_dim: () => true,
  win_splash: () => true,
  win_glass_rects: () => false,
  account_status: () => acctStatus(),
  account_providers: () => ({ ok: true, phone: true, email: true, coderland: true, github: true, google: true }),
  account_register: async (u: string, p: string) => (/^[A-Za-z][\w.-]{2,31}$/.test(u.trim()) ? enter({ username: u.trim(), pw: !!p, links: {} }) : { ok: false, error: '用户名要 3–32 位，字母开头，只能用字母、数字、点、横线和下划线。' }),
  account_signin: async (_u: string, p: string) => { await sleep(400); return p === 'wrong' ? { ok: false, error: '账号或密码不对。' } : enter(null) },
  account_code_send: async (_k: string, _t: string) => { await sleep(500); return { ok: true, expires_in: 300, resend_in: 60 } },
  account_code_signin: async (k: string, t: string, c: string) => { await sleep(400); return c === '123456' ? enter({ username: 'happypotato27', pw: false, links: { [k]: maskTo(k, t) } }) : { ok: false, error: '验证码不对，还能试 4 次。' } },
  account_web: async (p: string, bind?: boolean) => {
    S.webJob = window.setTimeout(() => {
      if (bind) { A.links = { ...A.links, [p]: 'demo' }; tellAcct() } else enter(null)
    }, 4000)
    return { ok: true, user_code: p === 'coderland' ? 'K7XM-4P9Q' : '', url: 'https://example.com' }
  },
  account_cancel: () => { window.clearTimeout(S.webJob); return true },
  account_detail: async () => { await sleep(250); return acctView() },
  account_nickname: async (n?: string) => { S.nick = n || ['happypotato27', 'cleverotter58', 'sleepycat316', 'jollypanda42'].filter((x) => x !== S.nick)[Math.floor(Math.random() * 3)]; tellAcct(); return { ok: true } },
  account_set_username: async (n: string) => { A.username = n.trim(); tellAcct(); return acctView() },
  account_set_bio: async (b: string) => { A.bio = b.trim(); return acctView() },
  account_set_password: async (old: string, _p: string) => { if (A.pw && old === 'wrong') return { ok: false, error: '旧密码不对。' }; A.pw = true; return acctView() },
  account_link: async (k: string, t: string, c: string) => { await sleep(300); if (c !== '123456') return { ok: false, error: '验证码不对，还能试 4 次。' }; A.links = { ...A.links, [k]: maskTo(k, t) }; return acctView() },
  account_unlink: async (k: string) => { const { [k]: _, ...rest } = A.links; if (!A.pw && !Object.keys(rest).length) return { ok: false, error: '这是唯一的登录方式，先设个密码再解绑。' }; A.links = rest; return acctView() },
  account_avatar_pick: async () => acctView(),
  account_leaving: () => S.hosts.filter((h: any) => h.synced).map((h: any) => ({ alias: h.alias, name: h.remark || h.alias })),
  account_unbind: async (wipe?: boolean) => { await sleep(wipe ? 1200 : 200); if (wipe) S.hosts = S.hosts.filter((h: any) => !h.synced); S.acct = false; S.localOnly = []; tellAcct(); emitLocal('hosts:synced', {}); return { ok: true, left: [], jumps: [], keys: [] } },
  host_sync_pending: () => (S.acct ? S.hosts.filter((h: any) => !h.synced && !h.same_account && !(S.localOnly || []).includes(h.alias)).map((h: any) => ({ alias: h.alias, name: h.remark || h.alias })) : []),
  host_sync_choose: (aliases: string[], up: boolean) => { if (up) S.hosts = S.hosts.map((h: any) => (aliases.includes(h.alias) ? { ...h, synced: true } : h)); else S.localOnly = [...(S.localOnly || []), ...aliases]; emitLocal('hosts:synced', {}); return { ok: true, aliases } },
}
setTimeout(() => emitLocal('remote:event', remoteState), 500)
