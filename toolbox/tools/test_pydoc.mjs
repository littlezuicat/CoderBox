// 离线测试悬浮提示的排版（web/src/ide/pydoc.ts）。期望值取自 VSCode + Pylance 的实际显示。运行：cd web && node ../tools/test_pydoc.mjs
import assert from 'assert'
import fs from 'fs'
import { createRequire } from 'module'
import os from 'os'
import path from 'path'
import { pathToFileURL } from 'url'

const { build } = createRequire(process.cwd() + '/')('esbuild')
const out = path.join(os.tmpdir(), `pydoc.test.${process.pid}.mjs`)
await build({ entryPoints: ['src/ide/pydoc.ts'], bundle: true, format: 'esm', outfile: out, logLevel: 'error' })
const { docAround, docToMd, inline, paramOf, splitHover } = await import(pathToFileURL(out).href)
fs.unlinkSync(out)
let n = 0
const eq = (a, b, msg) => { n++; assert.deepStrictEqual(a, b, msg) }

// 签名和文档分开
eq(splitHover('(module) os\n\nOS routines'), { code: '(module) os', doc: 'OS routines' })
eq(splitHover("(function) def f(\n    a: str = '(',\n    b: int\n) -> int\n\ndef 开头的说明"), { code: "(function) def f(\n    a: str = '(',\n    b: int\n) -> int", doc: 'def 开头的说明' })
eq(splitHover('class int(\n    x: A = 0\n): ...\n\nclass int(\n    y: B\n): ...\n\n\n\nint([x]) -> integer'), { code: 'class int(\n    x: A = 0\n): ...\n\nclass int(\n    y: B\n): ...\n\n', doc: 'int([x]) -> integer' })
eq(splitHover('(variable) x: int'), { code: '(variable) x: int', doc: '' })

// google
const g = docToMd('一句话。\n\n说明 `code` 和 *强调*，a_b_c x < y。\n\nArgs:\n    a (int, optional): 第一个，\n        接着说。\n    b: 第二个\n    *args: 其它\n\nReturns:\n    torch.Tensor: 形状 (N, C)\n\nNote:\n    注意')
eq(g, ['<p>一句话。</p>', '<p>说明 <code>code</code> 和 <em>强调</em>，a_b_c x &lt; y。</p>', '<h2>Args</h2>', '<ul><p><strong>a</strong> : <em>int, optional</em><br>第一个，\n接着说。</p></ul>', '<ul><p><strong>b</strong><br>第二个</p></ul>',
  '<ul><p>*<strong>args</strong><br>其它</p></ul>', '<h2>Returns</h2>', '<ul><p><strong>torch.Tensor</strong><br>形状 (N, C)</p></ul>', '<p>Note:</p>', '<ul><p>注意</p></ul>'].join('\n\n'))
eq(docToMd('X.\n\nArgs:\n    dtype (:class:`torch.dtype`, optional): the :attr:`~a.b.size`'), '<p>X.</p>\n\n<h2>Args</h2>\n\n<ul><p><strong>dtype</strong> : <em>torch.dtype, optional</em><br>the <code>size</code></p></ul>')

// numpy
const np = docToMd('Mean.\n\nParameters\n----------\nx : array_like\n    Input data.\n\nReturns\n-------\nout : ndarray\n    The result.\n\nSee Also\n--------\nmedian : Median.\n\nExamples\n--------\n>>> f(1)\n1.5')
eq(np, '<p>Mean.</p>\n\n<h2>Parameters</h2>\n\n<ul><p><strong>x</strong> : <em>array_like</em><br>Input data.</p></ul>\n\n<h2>Returns</h2>\n\n<ul><p><strong>out</strong> : <em>ndarray</em><br>The result.</p></ul>\n\n<h2>See Also</h2>\n\n<ul><p>median : Median.</p></ul>\n\n<h2>Examples</h2>\n\n```pycode\n>>> f(1)\n1.5\n```')

// sphinx
eq(docToMd('T.\n\n.. note::\n    careful\n\n:param x: in\n:type x: int\n:param int y: other\n:returns: res\n:rtype: float\n:raises KeyError: bad'),
  '<p>T.</p>\n\n<p><strong><em>note</em></strong></p>\n\n<ul><p>careful</p></ul>\n\n<h2>Parameters</h2>\n\n<ul><p><strong>x</strong> : <em>int</em><br>in</p></ul>\n\n<ul><p><strong>y</strong> : <em>int</em><br>other</p></ul>\n\n<h2>Returns</h2>\n\n<ul><p><strong>float</strong><br>res</p></ul>\n\n<h2>Raises</h2>\n\n<ul><p><strong>KeyError</strong><br>bad</p></ul>')

// :: 后面是代码，列表，纯文本保留换行
eq(docToMd('Example::\n\n    >>> a = 1\n\n* one\n* two ``x``'), '<p>Example:</p>\n\n```pycode\n    >>> a = 1\n```\n\n<ul><li><p>one</p></li><li><p>two <code>x</code></p></li></ul>')
eq(docToMd('This module\ndefined by C.\n\nitem\n    more'), '<p>This module<br>defined by C.</p>\n\n<p>item</p>\n\n<ul><p>more</p></ul>')
eq(inline('<script> `a<b>` https://x.cn/a. *args and **kw'), '&lt;script&gt; <code>a&lt;b&gt;</code> <a href="https://x.cn/a">https://x.cn/a</a>. *args and **kw')

// 参数说明、就近取文档
eq(paramOf('X\n\nArgs:\n    a, b (int): 两个', 'b').html, '两个')
eq(paramOf('X', 'b'), null)
const src = 'class A(B):\n    """类\n\n    Args:\n        w (int): 宽\n    """\n    w: int = 3\n\n    def f(self, x=(1, 2)):\n        """函数"""\n        return x'.split('\n')
eq(docAround(src, 6, 'class'), '类\n\nArgs:\n    w (int): 宽\n')
eq(docAround(src, 8, 'def'), '函数')
eq(docAround(src, 10, 'def'), '函数')
eq(docAround(src, 10, 'class').slice(0, 1), '类')
console.log(`悬浮提示排版：${n} 项通过`)
