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

// 和 py/majing/cli/c_hosts.py 用同一组例子（tests/ssh_cmds.json），两边规则不能走样
const { readFileSync } = await import('node:fs')
for (const [cmd, want] of JSON.parse(readFileSync('../tests/ssh_cmds.json', 'utf8'))) assert.deepEqual(parseSshCmd(cmd), want, cmd)
assert.equal(parseShareTarget('coderland -ssh 482910374'), '482910374')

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
console.log('全部通过')
