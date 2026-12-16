// 离线测试 Python 语义分析器（web/src/ide/pysem.ts）：用内存里的假项目 + 假 site-packages，不连任何服务器。
// 运行：cd web && node ../tools/test_pysem.mjs
import { createRequire } from 'module'
import { pathToFileURL } from 'url'
import path from 'path'
import os from 'os'
import fs from 'fs'

const { build } = createRequire(process.cwd() + '/')('esbuild')
const out = path.join(os.tmpdir(), 'pysem.test.bundle.mjs')
await build({ entryPoints: ['src/ide/pysem.ts'], bundle: true, format: 'esm', outfile: out, logLevel: 'error' })
const { PyEngine } = await import(pathToFileURL(out).href)

const FILES = {
  '/proj/train.py': `import torch
from torch import nn
from model import Net
from utils import helper, Config
import utils as U
from typing import Optional


def run(x: Net, cfg: Optional[Config] = None):
    net = Net(10)
    net.forward(x)
    net.parameters()
    c = Config(lr=1)
    c.lr
    helper(3)
    U.helper(4)
    x.fc
    return torch.zeros(2)
`,
  '/proj/model.py': `"""模型定义"""
from torch import nn


class Net(nn.Module):
    """一个小网络。

    第二段。
    """

    def __init__(self, hidden: int = 8):
        super().__init__()
        self.fc = nn.Linear(hidden, 2)
        self.hidden = hidden

    def forward(self, x):
        """前向。"""
        return self.fc(x)

    @property
    def size(self) -> int:
        return self.hidden
`,
  '/proj/utils.py': `class Config:
    lr = 0.1

    def __init__(self, lr=0.1, name="a b"):
        self.lr = lr


def helper(x: int) -> int:
    """帮手函数。"""
    return x + 1
`,
  '/sp/torch/__init__.py': `from . import nn
from .functional import zeros
`,
  '/sp/torch/functional.py': `def zeros(*size, dtype=None):
    """全零张量。"""
`,
  '/sp/torch/nn/__init__.py': `from .modules import *
`,
  '/sp/torch/nn/modules/__init__.py': `from .module import Module
from .linear import Linear
`,
  '/sp/torch/nn/modules/module.py': `class Module:
    """所有网络的基类。"""

    def forward(self, *input):
        raise NotImplementedError

    def parameters(self, recurse=True):
        """返回参数迭代器。"""
`,
  '/sp/torch/nn/modules/linear.py': `from .module import Module


class Linear(Module):
    def __init__(self, in_features, out_features, bias=True):
        super().__init__()
`,
}
const dirs = new Map()
for (const f of Object.keys(FILES)) {
  const parts = f.split('/').filter(Boolean)
  let d = ''
  for (let i = 0; i < parts.length; i++) {
    const parent = d || '/'
    const name = parts[i]
    if (!dirs.has(parent)) dirs.set(parent, new Map())
    dirs.get(parent).set(name, i < parts.length - 1)
    d = (d === '/' ? '' : d) + '/' + name
  }
}
let reads = 0
const io = {
  read: async (p) => { reads++; return FILES[p] ?? null },
  ls: async (d) => dirs.get(d) ?? null,
  pyPaths: async () => ['/sp'],
}
const eng = new PyEngine(io)
let fail = 0
const at = async (file, needle, nth, expect, label) => {
  const text = FILES[file]
  let idx = -1
  for (let i = 0; i <= nth; i++) idx = text.indexOf(needle, idx + 1)
  const before = text.slice(0, idx)
  const line = before.split('\n').length
  const col = idx - before.lastIndexOf('\n') + 1 + 1       // 光标放在词的第二个字符上
  const r = await eng.analyze(file, text, line, col)
  const got = r?.def ? `${r.def.path}:${r.def.line}` : r?.info?.note || 'none'
  const ok = got === expect.def && (!expect.code || (r?.info?.code || '').includes(expect.code)) && (!expect.doc || (r?.info?.doc || '').includes(expect.doc))
  if (!ok) fail++
  console.log(ok ? 'ok  ' : 'FAIL', label.padEnd(34), got, '|', (r?.info?.code || '').split('\n').pop(), '|', (r?.info?.doc || '').slice(0, 14))
}
await at('/proj/train.py', 'Net(10)', 0, { def: '/proj/model.py:5', code: 'class Net(nn.Module)', doc: '一个小网络' }, 'Net(10) 跨文件类')
await at('/proj/train.py', 'forward', 0, { def: '/proj/model.py:16', code: 'def Net.forward(self, x)', doc: '前向' }, 'net.forward 局部变量推断')
await at('/proj/train.py', 'parameters', 0, { def: '/sp/torch/nn/modules/module.py:7', code: 'def Module.parameters', doc: '返回参数迭代器' }, 'net.parameters 继承自 torch')
await at('/proj/train.py', '.lr', 0, { def: '/proj/utils.py:2', code: 'Config.lr' }, 'c.lr 类属性')
await at('/proj/train.py', 'helper(3)', 0, { def: '/proj/utils.py:8', code: 'def helper(x: int) -> int', doc: '帮手函数' }, 'helper 导入的函数')
await at('/proj/train.py', 'helper(4)', 0, { def: '/proj/utils.py:8', code: 'def helper' }, 'U.helper 模块别名')
await at('/proj/train.py', 'fc', 0, { def: '/proj/model.py:13', code: 'self.fc' }, 'x.fc 参数注解 Net')
await at('/proj/train.py', 'zeros', 0, { def: '/sp/torch/functional.py:1', code: 'def zeros(*size, dtype=None)', doc: '全零' }, 'torch.zeros 第三方')
await at('/proj/model.py', 'Module', 0, { def: '/sp/torch/nn/modules/module.py:1', code: 'class Module', doc: '基类' }, 'nn.Module 基类（星号导入）')
await at('/proj/model.py', 'fc(x)', 0, { def: '/proj/model.py:13', code: 'self.fc' }, 'self.fc')
await at('/proj/model.py', 'hidden', 4, { def: '/proj/model.py:14', code: 'self.hidden' }, 'self.hidden（方法里）')
await at('/proj/model.py', 'Linear', 0, { def: '/sp/torch/nn/modules/linear.py:4', code: 'class Linear(Module)' }, 'nn.Linear')
await at('/proj/model.py', 'size', 0, { def: '/proj/model.py:21', code: 'def Net.size', }, 'property 方法')

// ---- 语义着色
const sem = async (file) => {
  const text = FILES[file]
  const toks = await eng.semantic(file, text)
  const lines = text.split('\n')
  return toks.map((k) => `${lines[k.line].slice(k.col, k.col + k.len)}:${k.type}${k.lib ? '*' : ''}`)
}
const expectSem = (label, got, want) => {
  const miss = want.filter((w) => !got.includes(w))
  if (miss.length) { fail++; console.log('FAIL', label, '缺', miss.join(' '), '| 实际', got.join(' ')) } else console.log('ok  ', label, want.join(' '))
}
const trainSem = await sem('/proj/train.py')
expectSem('train.py 语义', trainSem, ['torch:namespace', 'nn:namespace', 'Net:class', 'Optional:class', 'Config:class', 'helper:function', 'U:namespace', 'helper:function', 'zeros:function'])
const modelSem = await sem('/proj/model.py')
expectSem('model.py 语义', modelSem, ['TinyLM:class'.replace('TinyLM', 'Net'), 'nn:namespace', 'Module:class', 'forward:method', 'Embedding:class'.replace('Embedding', 'Linear'), 'super:function*'])
console.log('文件读取次数', reads)
fs.rmSync(out, { force: true })
if (fail) { console.log(`\n${fail} 项失败`); process.exit(1) } else console.log('\n全部通过')
