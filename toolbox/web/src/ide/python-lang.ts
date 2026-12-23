// Python 的分词，替换 Monaco 自带那份（它把所有关键字算一类，字符串里的格式符、正则也不分）。
// 分类照 VSCode 的语法文件加 Pylance 的结果：没有代码分析的服务器上只有这一层，有分析的再由语义着色（pyls.ts）修正变量、函数、类。
import { monaco } from './monaco'

const FLOW = 'import|from|as|return|for|if|elif|else|while|try|except|finally|with|assert|raise|del|yield|await|pass|break|continue'
const WORDS = 'def|class|lambda|global|nonlocal|async|and|or|not|in|is|True|False|None'
const TYPES = 'int float str bool list dict set tuple bytes bytearray complex frozenset memoryview object type range enumerate zip map filter slice super property staticmethod classmethod reversed '
  + 'BaseException Exception ArithmeticError AssertionError AttributeError BufferError EOFError FileExistsError FileNotFoundError FloatingPointError GeneratorExit IOError ImportError IndentationError IndexError KeyError KeyboardInterrupt LookupError MemoryError ModuleNotFoundError NameError NotImplementedError OSError OverflowError PermissionError RecursionError RuntimeError RuntimeWarning StopIteration StopAsyncIteration SyntaxError SystemError SystemExit TabError TimeoutError TypeError UnboundLocalError UnicodeDecodeError UnicodeEncodeError UnicodeError UserWarning ValueError Warning ZeroDivisionError ConnectionError DeprecationWarning FutureWarning'
const ID = '[A-Za-z_\\u0080-\\uffff][\\w\\u0080-\\uffff]*'
const NUM = '(?:\\d[\\d_]*\\.?[\\d_]*|\\.\\d[\\d_]*)(?:[eE][+-]?\\d[\\d_]*)?'
const NAME = { cases: { '@flow': 'keyword.flow', '@words': 'keyword', '@types': 'pyclass', 'NotImplemented|Ellipsis': 'pyvar', '[A-Z][A-Z0-9_]+': 'pyconst', '[A-Z].*[a-z].*': 'pyclass', '@default': 'pyvar' } }
const re = (s: string, f = '') => new RegExp(s, f)

const tokenizer: Record<string, any[]> = {
  root: [
    [re(`^(\\s*)(from)(\\s+)`), ['white', 'keyword.flow', { token: 'white', next: '@module' }]],
    [re(`^(\\s*)(import)(?=\\s)`), ['white', { token: 'keyword.flow', next: '@module' }]],
    [/^(\s*)(@)(?=\s*[A-Za-z_])/, ['white', { token: 'pyfunc', next: '@decorator' }]],
    [/^(\s*)(case)(\s+)(_)(?=\s*:)/, ['white', 'keyword.flow', 'white', 'pyplain']],
    [/^(\s*)(match|case)(?=\s+[^\s=.,:)\]][^#]*:\s*(?:$|#|\S))/, ['white', 'keyword.flow']],
    [/^(\s*)([uU]?)("""|''')/, ['white', 'keyword', { cases: { '"""': { token: 'string', next: '@doc_d' }, '@default': { token: 'string', next: '@doc_s' } } }]],
    { include: '@code' },
  ],
  module: [
    [/^/, { token: '', next: '@pop' }],
    [/\bimport\b/, { token: 'keyword.flow', next: '@pop' }],
    [/\bas\b/, 'keyword.flow'],
    [re(ID), 'pyclass'],
    [/[.,]/, 'delimiter'],
    [/\s+/, 'white'],
    [/(?=.)/, { token: '', next: '@pop' }],
  ],
  decorator: [
    [/^/, { token: '', next: '@pop' }],
    [re(ID), { cases: { '@types': 'pyclass', '@default': 'pyfunc' } }],
    [/\./, 'delimiter'],
    [/(?=.)/, { token: '', next: '@pop' }],
  ],
  // for 到 in 之间：这个 in 是循环的一部分，和判断用的 in 颜色不同
  target: [
    [/\bin\b/, { token: 'keyword.flow', next: '@pop' }],
    [/(?=:|#)/, { token: '', next: '@pop' }],
    { include: '@code' },
  ],
  code: [
    [/\s+/, 'white'],
    [/#/, { token: 'comment', next: '@comment' }],
    [re(`(def)(\\s+)(${ID})`), ['keyword', 'white', 'pyfunc']],
    [re(`(class)(\\s+)(${ID})`), ['keyword', 'white', 'pyclass']],
    { include: '@strings' },
    [/(0[xX])([\da-fA-F_]+)/, ['number.unit', 'number']],
    [/(0[bB])([01_]+)/, ['number.unit', 'number']],
    [/(0[oO])([0-7_]+)/, ['number.unit', 'number']],
    // 紧跟在数、名字、括号后面的减号是运算符（a-1）；别处紧挨着数字的是负号，和数字同色。分词器看不到前一个字，只能连着前面的一起认
    [re(`(${NUM})(-)(?=[\\d.])`), ['number', 'operator']],
    [re(`(\\.)(${ID})(-)(?=[\\d.])`), ['delimiter', 'pyplain', 'operator']],
    [re(`(${ID})(-)(?=[\\d.])`), [NAME, 'operator']],
    [/([)\]}])(-)(?=[\d.])/, ['@brackets', 'operator']],
    [re(`(-?${NUM})([jJ]?)`), ['number', 'number.unit']],
    [/\.\.\.|->/, 'delimiter'],
    [re(`(\\.)(\\s*)(${ID})`), ['delimiter', 'white', 'pyplain']],
    [/\bfor\b/, { token: 'keyword.flow', next: '@target' }],
    [re(`${ID}(?=\\s*\\()`), { cases: { '@flow': 'keyword.flow', '@words': 'keyword', '@types': 'pyclass', '[A-Z].*[a-z].*': 'pyclass', '@default': 'pyfunc' } }],
    [re(ID), NAME],
    [/[()[\]{}]/, '@brackets'],
    [/:=|[=+\-*/%@&|^~<>!]+/, 'operator'],
    [/[,:;.]/, 'delimiter'],
  ],
  comment: [
    [/^/, { token: '', next: '@pop' }],
    [/\b(?:NOTE|XXX|HACK|FIXME|BUG|TODO)\b/, 'keyword'],
    [/[A-Za-z_]\w*|[^A-Za-z_]+/, 'comment'],
  ],
  strings: [],
}

// 每种引号 × 每种前缀各一组状态。单行字符串没收尾时到行末为止，不把后面的代码全染成字符串
const PCT = /%(?:\([\w\s]*\))?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsab%]/
const BRACE = /\{\{|\}\}|\{\w*(?:\.[A-Za-z_]\w*|\[[^\]'"]+\])*(?:![rsa])?(?::[^{}'"\n]*)?\}/
const ESC = /\\(?:x[\da-fA-F]{2}|u[\da-fA-F]{4}|U[\da-fA-F]{8}|N\{[\w\s-]+\}|[0-7]{1,3}|[\\"'abfnrtv])/
for (const [q, k] of [['"""', 'd3'], ["'''", 's3'], ['"', 'd'], ["'", 's']] as const) {
  const long = q.length === 3, c = q[0]
  const cut = long ? [] : [[/^/, { token: '', next: '@popall' }]]
  const plain = (extra: string) => re(`[^\\\\${c}%{}\\n${extra}]+`)
  const start = (prefix: string, kind: string, tok = 'string') => tokenizer.strings.push([re(`(${prefix})(${q})`), ['keyword', { token: tok, next: `@${kind}_${k}` }]])
  start('[fF][rR]?|[rR][fF]', 'f')
  start('r[bB]?|[bB]r', 'r', 'regexp')
  start('R[bB]?|[bB]R', 'raw')
  start('[uUbB]?', 'str')
  const line = (kind: string, tok: string) => long ? [] : [[/\\$/, { token: tok, next: `@${kind}_${k}_next` }]]
  const body: Record<string, any[]> = {
    str: [[re(q), { token: 'string', next: '@pop' }], ...line('str', 'string.fmt'), [ESC, 'string.escape'], [PCT, 'string.fmt'], [BRACE, 'string.fmt'], [plain(''), 'string'], [/./, 'string']],
    raw: [[re(q), { token: 'string', next: '@pop' }], ...line('raw', 'string'), [/\\./, 'string'], [PCT, 'string.fmt'], [BRACE, 'string.fmt'], [plain(''), 'string'], [/./, 'string']],
    f: [[re(q), { token: 'string', next: '@pop' }], ...line('f', 'string.fmt'), [ESC, 'string.escape'], [/\{\{|\}\}/, 'fmt'], [/\{/, { token: 'delimiter.curly', next: `@expr_${k}` }], [plain(''), 'string'], [/./, 'string']],
    r: [[re(q), { token: 'regexp', next: '@pop' }], ...line('r', 'regexp'),
      [/(\()(\?P?<\w+>|\?P=\w+)/, ['regexp.group', 'regexp.name']], [/\((?:\?(?:[:=!]|<[=!]))?|\)/, 'regexp.group'],
      [/\[\^?\]?/, { token: 'regexp.group', next: `@set_${k}` }], [/[*+?]\??|\{\d*,?\d*\}\??/, 'regexp.quant'], [/\|/, 'regexp.or'],
      [/\\[A-Za-z\d]/, 'regexp'], [/\\./, 'regexp.escape'], [re(`[^\\\\${c}()[*+?{|]+`), 'regexp'], [/./, 'regexp']],
  }
  for (const kind in body) {
    tokenizer[`${kind}_${k}`] = [...cut, ...body[kind]]
    if (!long) tokenizer[`${kind}_${k}_next`] = [[re(q), { token: kind === 'r' ? 'regexp' : 'string', next: '@popall' }], ...body[kind].slice(1).filter((x) => String(x[0]) !== String(/\\$/)), [/\\$/, 'string.fmt']]
  }
  tokenizer[`set_${k}`] = [...cut, [/\]/, { token: 'regexp.group', next: '@pop' }], [/\\[A-Za-z\d]/, 'regexp'], [/\\./, 'regexp.escape'], [re(`[^\\]\\\\${c}]+`), 'regexp'], [re(`(?=${q})`), { token: '', next: '@pop' }], [/./, 'regexp']]
  // f 字符串的花括号里是代码；圆括号、方括号、字典里的冒号不算格式说明
  const quit = [re(q), { token: 'string', next: '@popall' }]
  tokenizer[`expr_${k}`] = [...cut, quit, [/\}/, { token: 'delimiter.curly', next: '@pop' }], [/=(?=\s*[}!:])/, 'fmt'], [/![rsa](?=[}:])/, 'fmt'], [/:(?!=)/, { token: 'fmt', switchTo: `@spec_${k}` }], [/[([{]/, { token: '@brackets', next: `@nest_${k}` }], { include: '@code' }]
  tokenizer[`nest_${k}`] = [...cut, quit, [/[)\]}]/, { token: '@brackets', next: '@pop' }], [/[([{]/, { token: '@brackets', next: `@nest_${k}` }], { include: '@code' }]
  tokenizer[`spec_${k}`] = [...cut, quit, [/\{/, { token: 'delimiter.curly', next: `@expr_${k}` }], [/\}/, { token: 'delimiter.curly', next: '@pop' }], [re(`[^{}${c}]+`), 'fmt']]
}
for (const [q, k] of [['"', 'd'], ["'", 's']]) {
  tokenizer['doc_' + k] = [[re(q.repeat(3)), { token: 'string', next: '@pop' }], [ESC, 'string.escape'], [/^(\s*)(>>>|\.\.\.)(?=\s)/, ['string', 'keyword.flow']], [re(`[^\\\\${q}]+`), 'string'], [/./, 'string']]
}

monaco.languages.setMonarchTokensProvider('python', {
  defaultToken: '', tokenPostfix: '.python', unicode: true,
  flow: FLOW.split('|'), words: WORDS.split('|'), types: TYPES.split(' '),
  brackets: [{ open: '{', close: '}', token: 'delimiter.curly' }, { open: '[', close: ']', token: 'delimiter.square' }, { open: '(', close: ')', token: 'delimiter.parenthesis' }],
  tokenizer,
} as any)

// 悬浮提示里的示例代码：同一套分词，但和 VSCode 一样不猜名字——只有内置的函数、类型有颜色
monaco.languages.register({ id: 'pycode' })
const BUILTIN = 'print|len|open|isinstance|issubclass|enumerate|zip|range|map|filter|sorted|reversed|sum|min|max|abs|any|all|repr|round|iter|next|getattr|setattr|hasattr|delattr|callable|id|hash|vars|dir|input|format|eval|exec|compile|chr|ord|hex|oct|bin|pow|divmod|locals|globals'
const LITE = { cases: { '@flow': 'keyword.flow', '@words': 'keyword', '@builtin': 'pyfunc', '@types': 'pyclass', 'self|cls': 'keyword', '@default': 'pyplain' } }
const code = tokenizer.code.filter((r) => !(String(r[0]).includes('(?=\\s*\\()'))).map((r) => (r[1] === NAME ? [r[0], LITE] : Array.isArray(r[1]) && r[1][0] === NAME ? [r[0], [LITE, 'operator']] : r))
monaco.languages.setMonarchTokensProvider('pycode', {
  defaultToken: '', unicode: true, flow: FLOW.split('|'), words: WORDS.split('|'), types: TYPES.split(' '), builtin: BUILTIN.split('|'),
  brackets: [{ open: '{', close: '}', token: 'delimiter.curly' }, { open: '[', close: ']', token: 'delimiter.square' }, { open: '(', close: ')', token: 'delimiter.parenthesis' }],
  tokenizer: {
    ...tokenizer,
    root: [[/^(\s*)(>>>|\.\.\.)(?=\s|$)/, ['white', 'operator']], [/^(\s*)(from|import)(?=\s)/, ['white', 'keyword.flow']], [/\s+/, 'white'], { include: '@code' }],
    code: [[re(`${ID}(?==[^=])`), 'pyvar'], ...code],
  },
} as any)

// 悬浮提示里的签名：VSCode 用的是它的语法文件，不带语义，所以颜色和正文不完全一样（冒号后的类型是类色，变量名也是类色），照着来
monaco.languages.register({ id: 'pysig' })
const SIG_TYPES = TYPES.split(' ').concat('Any')
monaco.languages.setMonarchTokensProvider('pysig', {
  defaultToken: '', unicode: true, types: SIG_TYPES, words: WORDS.split('|'),
  tokenizer: {
    root: [
      [re(`^(\\((?:function|method)\\) )(?!def )(${ID})`), ['pyplain', 'pyclass']],
      [/^\((?:function|method)\)/, { token: 'pyplain', next: '@func' }],
      [/^(?=(?:async )?def )/, { token: '', next: '@func' }],
      [/^(class)( )(enumerate|zip|map|filter|reversed|range)(?=\()/, ['keyword', '', { token: 'pyfunc', next: '@cls' }]],
      [re(`^(class)( )(${ID})`), ['keyword', '', { token: 'pyclass', next: '@cls' }]],
      [re(`^(\\([^)]*\\) )(def )(${ID})`), ['pyplain', 'keyword', { token: 'pyfunc', next: '@func' }]],
      [/^\(module\) .*/, 'pyplain'],
      [re(`^(\\([^)]*\\) )(${ID})`), ['pyplain', 'pyclass']],
      [/\] =| =(?= )/, 'pyplain'],
      [re(`(\\()(${ID})(?=:)`), ['pyplain', 'pyvar']],
      { include: '@rest' },
    ],
    func: [
      [/^(?=class )/, { token: '', next: '@pop' }],
      [re(`(def)( )(${ID})`), ['keyword', '', 'pyfunc']],
      [re(`${ID}(?=:)`), 'pyvar'],
      { include: '@rest' },
    ],
    cls: [
      [/^(?=(?:class|def) )/, { token: '', next: '@pop' }],
      [re(`${ID}(?= = )`), 'pyvar'],
      [re(`${ID}\\[[^\\]]*\\]`), 'pyplain'],
      [re(`${ID}(?=:)`), 'pyclass'],
      { include: '@rest' },
    ],
    rest: [
      [/"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'/, 'string'],
      [/->|\.\.\./, 'pyplain'],
      [/(Self)(@)/, ['pyclass', 'pyplain']],
      [re(`-?${NUM}`), 'number'],
      [re(ID), { cases: { '@words': 'keyword', '@types': 'pyclass', '[A-Z]\\w*': 'pyclass', '@default': 'pyplain' } }],
      [/[=|*\/@+-]+/, 'operator'],
      [/[()[\]{},:.]/, 'pyplain'],
      [/\s+/, ''],
    ],
  },
} as any)
