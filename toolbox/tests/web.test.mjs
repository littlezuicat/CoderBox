// 前端里不依赖界面的小工具：ssh 命令解析、模糊匹配。用 esbuild（vite 自带）现编译再跑。
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
const esbuild = createRequire(pathToFileURL(process.cwd() + '/package.json'))('esbuild')
const load = async (f) => {
  const r = await esbuild.build({ entryPoints: [f], bundle: true, format: 'esm', write: false })
  return import('data:text/javascript;base64,' + Buffer.from(r.outputFiles[0].text).toString('base64'))
}
const { parseSshCmd, parseShareTarget } = await load('src/pages/ssh/parse.ts')
const { matchFiles, score } = await load('src/ide/fuzzy.ts')

// 例子都在 tests/ssh_cmds.json
const { readFileSync } = await import('node:fs')
for (const [cmd, want] of JSON.parse(readFileSync('../tests/ssh_cmds.json', 'utf8'))) assert.deepEqual(parseSshCmd(cmd), want, cmd)
assert.equal(parseShareTarget('coderland -ssh 482910374'), '482910374')
assert.equal(parseShareTarget(' 482 910 374 '), '482910374')
for (const bad of ['zhangsan', 'coderland -ssh zhangsan', '012345678', '10.0.0.5', '']) assert.equal(parseShareTarget(bad), null, bad)

// 分享主机：认分享码、挑出能分享的
const { findHostCode, pickShare, pushResult } = await load('src/pages/ssh/host-share.ts')
assert.deepEqual([{ saved: ['a', 'b'], updated: ['c'], failed: 1 }, { saved: ['a'] }, { same: ['a'] }, {}].map(pushResult), ['新增 2 台，更新 1 台，1 台没存上', '新增 1 台', '对方已有', '已发送'])
for (const ok of ['K7M2R8', ' k7m2r8\n', 'K7M 2R8', 'k7m-2r8', '分享码：K7M2R8，一小时内有效', '分享码：k7m-2r8', '分享码 K7M 2R8 快用', '用 K7M2R8 导入 K7M2R8']) assert.equal(findHostCode(ok), 'K7M2R8', ok)
for (const bad of ['', '234567', 'ABCDEF', 'K7M2R', 'K7M2R88', 'K7M2R8Q5', 'K7M2R8 A2B3C4', 'ssh root@10.0.0.8']) assert.equal(findHostCode(bad), '', bad)
{
  const H = (alias, x = {}) => ({ alias, user: 'u', host: alias, port: 22, addrs: [{ host: alias, port: 22, ...x.addr }], ...x })
  const list = [H('edge'), H('mid', { jump: 'edge' }), H('gpu', { addr: { via: 'mid' } }), H('dev', { device: true }), H('odd', { addr: { user: 'x' } }), H('lan', { jump: 'edge', addr: { via: '' } })]
  const pick = (...n) => { const r = pickShare(list, n, (h) => !!h.device); return [r.send.map((h) => h.alias), r.skip.map((x) => x.host.alias)] }
  assert.deepEqual(pick('edge', 'gpu'), [['gpu'], ['edge']])
  assert.deepEqual(pick('edge'), [['edge'], []])
  assert.deepEqual(pick('mid', 'dev', 'odd'), [['mid'], ['dev', 'odd']])
}

const files = ['src/model.py', 'src/data/my_model_utils.py', 'configs/model/base.yaml', 'README.md', 'train.py', 'tools/test_remote_save.py']
assert.equal(matchFiles(files, 'model', 9)[0], 'src/model.py')
assert.equal(matchFiles(files, 'trs', 9)[0], 'tools/test_remote_save.py')
assert.equal(matchFiles(files, 'readme', 9)[0], 'README.md')
assert.deepEqual(matchFiles(files, 'zzz', 9), [])
assert.equal(score('abc', 'acb'), -1)
const many = Array.from({ length: 30000 }, (_, i) => `dir${i % 97}/sub${i % 13}/file_${i}.py`)
const t = performance.now(); matchFiles(many, 'file299', 60); const ms = performance.now() - t
assert.ok(ms < 300, `3 万个文件过滤用了 ${ms.toFixed(0)} 毫秒`)
// 看日志：颜色码去掉，进度条只留最后一次刷新
const { cleanLog } = await load('src/ide/log-text.ts')
assert.equal(cleanLog('\x1b[32mepoch 1\x1b[0m\n 10%|#  \r 20%|## \r 30%|###\r\nloss 0.1\r\n'), 'epoch 1\n 30%|###\nloss 0.1\n')
// 点「运行」时能不能复用上次那个终端：停在提示符上才行
const { atPrompt } = await load('src/ide/term-idle.ts')
const cmd = 'cd /w/sr && /mc/bin/python t.py'
const idle = (p, cur, more = []) => atPrompt([p + cmd, ...more, cur], cmd, cur)
assert.ok(idle('(sr) root@gpu:~# ', '(sr) root@gpu:/w/sr# '))
assert.ok(idle('root@gpu:~# ', 'root@gpu:/w/sr# ', ['loss 0.1']))
assert.ok(idle('➜  ~ ', '➜  sr git:(main) ✗ '))
assert.ok(atPrompt(['(sr) C:\\Users\\a>x', '(sr) D:\\w>'], 'x', '(sr) D:\\w>'))
assert.ok(!idle('root@gpu:~# ', ' 12%|#2   | 12/100 [00:01<00:10, 9.1it/s]'))
assert.ok(!idle('root@gpu:~# ', ''))
assert.ok(!idle('root@gpu:~# ', '>>> '))
assert.ok(!idle('root@gpu:~# ', 'root@gpu:~# ' + cmd))
assert.ok(!atPrompt(['loss 0.1', 'root@gpu:~# '], cmd, 'root@gpu:~# '))
// 训练曲线：刻度、数字写法、平滑、分组
const { ticks, tick, num, dur, timeUnit, twema, inner, logTicks, clockTicks, clock, matcher, nearest, groupSeries, shortName } = await load('src/ide/curve-math.ts')
assert.deepEqual(ticks(0, 1000, 4), [0, 500, 1000])
assert.deepEqual(ticks(0.13, 0.41, 3), [0.2, 0.3, 0.4])
assert.deepEqual(ticks(-3, 3, 3), [-2, 0, 2])
assert.deepEqual(ticks(5, 5, 3), [5])
assert.deepEqual([tick(100000), tick(2.5e6), tick(9000), tick(2e-4)], ['100K', '2.5M', '9,000', '2e-4'])
assert.deepEqual(ticks(1, 1800, 3), [500, 1000, 1500])
assert.deepEqual([0, 0.42, 1234567, 12000, 0.00015, 25.8218, 104710.4, -3.5, null, NaN].map((v) => num(v)), ['0', '0.42', '1.23e6', '12,000', '1.5e-4', '25.82', '104710.4', '-3.5', '—', '—'])
assert.deepEqual([dur(45), dur(3700), dur(200000), dur(null)], ['45 秒', '1 小时 1 分', '2 天 7 小时', ''])
assert.equal(timeUnit(9000)[1], '小时')
const xs = Array.from({ length: 101 }, (_, i) => i), noisy = xs.map((i) => 10 + (i % 2 ? 1 : -1))
assert.ok(twema(xs, xs.map(() => 5), 0.9).every((v) => Math.abs(v - 5) < 1e-9))            // 平的线平滑完还是平的，开头不会被拉向 0
assert.deepEqual(twema(xs, noisy, 0), noisy)
assert.ok(Math.abs(twema(xs, noisy, 0.99)[100] - 10) < 0.2)
const dense = Array.from({ length: 1001 }, (_, i) => i / 10), ramp = (v) => twema(v, v, 0.99).at(-1)
assert.ok(Math.abs(ramp(xs) - ramp(dense)) < 1)                                             // 点密十倍，平滑程度差不多
assert.deepEqual(inner([...Array(99).fill(1), 1000]), [1, 1])
assert.deepEqual(inner(xs), [0, 100])                                                       // 一路往上走的线，开头和最新一段都要在
assert.deepEqual([logTicks(0.002, 50, 5), logTicks(0.2, 0.9, 3)], [[0.01, 0.1, 1, 10], [0.2, 0.4, 0.6, 0.8]])
const day0 = new Date(2026, 11, 23).getTime() / 1000
assert.deepEqual(clockTicks(day0 + 60, day0 + 7 * 3600, 3).map((t) => t.label), ['03:00', '06:00'])
assert.deepEqual(clockTicks(day0 - 60, day0 + 3 * 86400, 4).map((t) => t.label), ['12-23', '12-24', '12-25', '12-26'])
assert.deepEqual(clockTicks(day0 + 6 * 3600 + 60, day0 + 10 * 3600 - 60, 3).map((t) => t.label), ['07:00', '08:00', '09:00'])
assert.equal(clock(day0 + 3661), '12-23 01:01')
assert.deepEqual(['train/loss', 'val/psnr'].map(matcher('^val|LOSS')), [true, true])
assert.deepEqual(['a(b', 'ab'].map(matcher('a(')), [true, false])
assert.deepEqual([nearest([0, 10, 20], 14), nearest([0, 10, 20], 16), nearest([0, 10, 20], 99), nearest([3], 0)], [1, 2, 2, 0])
const one = (key, min = 0, max = 1, bad = 0) => ({ key, x: [], t: [], y: [], n: 5, min, max, bad, bad_step: null })
const g = groupSeries([one('epoch'), one('val/psnr'), one('train/lr'), one('train/loss'), one('total', 7, 7), one('valid_img/p10'), one('valid_img/p2'), one('flat', 1, 1, 2)])
assert.deepEqual(g.groups.map((x) => [x.name, x.list.map((s) => s.key)]), [['train', ['train/loss', 'train/lr']], ['val', ['val/psnr']], ['valid_img', ['valid_img/p2', 'valid_img/p10']], ['', ['epoch', 'flat']]])
assert.deepEqual(g.still.map((s) => s.key), ['total'])
assert.deepEqual([shortName('train/loss'), shortName('epoch'), shortName('/x')], ['loss', 'epoch', '/x'])
// 监控页：一页几台、网速单位、哪些算异常
const w = await load('src/pages/monitor/plan.ts')
const lay = (n, a, b) => { const p = w.plan(n, a, b); return [p.cols, p.rows, p.pages] }
assert.deepEqual([lay(6, 1260, 690), lay(18, 1900, 1010), lay(18, 980, 550), lay(1, 1900, 1010), lay(0, 1900, 1010), lay(3, 300, 200)], [[3, 2, 1], [4, 3, 2], [2, 2, 5], [1, 1, 1], [1, 1, 1], [1, 1, 3]])
for (let n = 1; n < 40; n++) for (const [a, b] of [[400, 300], [1260, 690], [1900, 1010], [3820, 2080]]) { const p = w.plan(n, a, b); assert.ok(p.pages * p.per >= n && (p.pages - 1) * p.per < n && p.per <= 12, `${n} 台`) }
assert.deepEqual([0, 5000, 1.5e6, 12e6, 3e9].map(w.rate), ['0 KB/s', '4.9 KB/s', '1.4 MB/s', '11 MB/s', '2.8 GB/s'])
assert.deepEqual([w.rate(w.top(0)), w.rate(w.top(3e6)), w.rate(w.top(1.3e8))], ['100 KB/s', '5.0 MB/s', '200 MB/s'])
const dk = (mount, used, nominal) => ({ kind: 'mount', mount, used, total: 100, nominal }), ok = { n: 1, t: 1, state: 'ok' }
assert.equal(w.fullest([dk('/', 100, true), dk('/a', 40), dk('/b', 60)]).mount, '/b')
assert.deepEqual([w.trouble(ok), w.trouble({ ...ok, disks: [dk('/', 90)] }), w.trouble({ ...ok, disks: [dk('/', 91)], gpus: [{ temp: 86 }] }), w.trouble({ ...ok, disks: [dk('/', 100, true)] }),
  w.trouble({ ...ok, state: 'error', error: '连接 10.0.0.8:22 超时' }), w.trouble({ ...ok, state: 'error', error: '认证失败：密码不对' })], ['', '', '硬盘快满 · 显卡 86°C', '', '连不上', '登录不上'])
assert.deepEqual([w.releasedHidden(0, 100000), w.releasedHidden(100000 - 1800, 100000), w.releasedHidden(100000 - 43199, 100000), w.releasedHidden(100000 - 43200, 100000)], [false, false, false, true])
assert.deepEqual([w.amount(172 * 2 ** 30, 320 * 2 ** 30), w.amount(2.7 * 2 ** 40, 4 * 2 ** 40), w.amount(2 ** 30, 16 * 2 ** 30)], ['172/320G', '2.7/4.0T', '1.0/16G'])
const nv = (...l) => w.cards(l.map((x) => 'NVIDIA ' + x))
assert.deepEqual([nv('GeForce RTX 4090', 'GeForce RTX 4090'), nv('GeForce GTX 1080 Ti'), nv(...Array(8).fill('A100-SXM4-80GB')), nv('A100 80GB PCIe'), nv('H100 80GB HBM3'), nv('RTX A5000'), nv('RTX 6000 Ada Generation'),
  nv('GeForce RTX 5050 Laptop GPU'), nv('TITAN RTX'), w.cards(['Tesla V100-SXM2-32GB', 'Tesla T4']), nv('GeForce RTX 4090', 'GeForce RTX 3090', 'GeForce RTX 4090'), nv('RTX PRO 6000 Blackwell Workstation Edition')],
  ['2×4090', '1080 Ti', '8×A100', 'A100', 'H100', 'A5000', '6000 Ada', '5050', 'TITAN RTX', 'V100+T4', '2×4090+3090', 'PRO 6000'])
// ---- 大屏掉线：连不上满一分钟才拿掉，登录被拒不算，连回来就放回去
{
  const lost = { n: 1, t: 1000, state: 'error', error: '连接超时', since: 1000 }, ok = { n: 2, t: 1100, state: 'ok' }
  assert.equal(w.offline([], ['a'], { a: lost }, 1059), null)
  assert.deepEqual(w.offline([], ['a', 'b'], { a: lost, b: ok }, 1060), ['a'])
  assert.equal(w.offline(['a'], ['a'], { a: lost }, 2000), null)
  assert.equal(w.offline(['a'], ['a'], {}, 2000), null)
  assert.deepEqual(w.offline(['a'], ['a'], { a: ok }, 2000), [])
  assert.equal(w.offline([], ['a'], { a: { ...lost, error: '认证失败：密码或密钥不对。' } }, 5000), null)
  assert.equal(w.trouble({ ...lost, error: '认证失败' }), '登录不上')
}
console.log('全部通过')
