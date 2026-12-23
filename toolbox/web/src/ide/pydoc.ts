// 悬浮提示的内容：把分析器给的“签名 + 原始文档字符串”排成 VSCode（Pylance）那样。不依赖 Monaco，离线测试 tools/test_pydoc.mjs。
// 规则是拿 VSCode 实际显示的结果逐个对出来的（2026-12-23）：小标题 h2、参数名加粗、类型斜体、说明换行缩进，.. note:: 加粗斜体，>>> 和 :: 后面的是代码。
export type Item = { name: string; type: string; html: string; more: Block[] }
type Block = { h: string } | { code: string }

const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
const indentOf = (s: string) => s.length - s.trimStart().length
export function dedent(lines: string[]) {
  const n = Math.min(...lines.filter((x) => x.trim()).map(indentOf), 999)
  const out = lines.map((x) => x.slice(Math.min(n, indentOf(x))))
  while (out.length && !out[0].trim()) out.shift()
  while (out.length && !out[out.length - 1].trim()) out.pop()
  return out
}

const INLINE = /``(.+?)``|:[\w:+-]+:`([^`]+)`|`([^`<]+?)\s*<(https?:[^>\s]+)>`_{0,2}|`([^`]+)`_{0,2}|(https?:\/\/[^\s<>"'`)\]]*[^\s<>"'`)\].,;:])|(?<![\w*])\*\*([^\s*](?:[^*]*[^\s*])?)\*\*(?![\w*])|(?<![\w*])\*([^\s*](?:[^*]*[^\s*])?)\*(?![\w*])/gs
const link = (u: string, t: string) => `<a href="${esc(u).replace(/"/g, '&quot;')}">${esc(t)}</a>`
/** 一段文字里的行内标记 */
export function inline(s: string): string {
  let out = '', at = 0
  for (const m of s.matchAll(INLINE)) {
    out += esc(s.slice(at, m.index).replace(/\\([*_`\\])/g, '$1'))
    at = m.index! + m[0].length
    const [, lit, role, text, url, tick, bare, bold, em] = m
    if (lit !== undefined) out += `<code>${esc(lit)}</code>`
    else if (role !== undefined) out += `<code>${esc(role[0] === '~' ? role.slice(role.lastIndexOf('.') + 1).replace(/^~/, '') : role)}</code>`
    else if (url) out += link(url, text)
    else if (tick !== undefined) out += `<code>${esc(tick)}</code>`
    else if (bare) out += link(bare, bare)
    else out += bold !== undefined ? `<strong>${esc(bold)}</strong>` : `<em>${esc(em)}</em>`
  }
  return out + esc(s.slice(at).replace(/\\([*_`\\])/g, '$1'))
}

const TITLE: Record<string, string> = { example: 'Examples', return: 'Returns', yield: 'Yields', raise: 'Raises', attribute: 'Attributes' }
const ITEMS = /^(args|arguments|parameters|params|other parameters|keyword args|keyword arguments|attributes|returns?|yields?|raises?|warns|receives)$/i
const TYPED = /^(returns?|yields?|raises?|warns)$/i                      // 这几节里冒号前面是类型
const GOOGLE = /^(args|arguments|parameters|params|attributes|returns?|yields?|raises?|examples?)\s*:$/i
const FIELD = /^:(param|parameter|arg|argument|key|keyword|type|returns?|rtype|raises?|except|exception|var|ivar|cvar|vartype)\b\s*([^:]*?)\s*:(?!`)\s*(.*)$/
const BULLET = /^(?:[-*+•]|\d+[.)])\s+(?=\S)/
const CODE_DIR = /^(code|code-block|sourcecode|testcode|doctest|highlight|ipython)$/

/** 往里收一层：连着的几段放进同一个 ul（代码块不能放进去） */
const inset = (bs: Block[]) => bs.reduce<Block[]>((o, b) => {
  const last = o[o.length - 1]
  if ('code' in b) o.push(b); else if (last && 'h' in last) last.h = last.h.slice(0, -5) + b.h + '</ul>'; else o.push({ h: `<ul>${b.h}</ul>` })
  return o
}, [])
const para = (lines: string[]) => `<p>${inline(lines.map((x) => x.trim()).join('\n'))}</p>`
function itemBlocks(it: Item): Block[] {
  const stars = /^\*+/.exec(it.name)?.[0] || ''
  const head = `<p>${stars}<strong>${esc(it.name.slice(stars.length))}</strong>${it.type ? ` : <em>${esc(it.type)}</em>` : ''}${it.html ? '<br>' + it.html : ''}</p>`
  return [{ h: `<ul>${head}</ul>` }, ...inset(it.more)]
}
const plainType = (s: string) => s.replace(/:[\w:]+:`~?([^`]+)`/g, '$1').replace(/`+/g, '')

/** name (type): 说明；括号里可能还有冒号和括号，得配对着找 */
function googleHead(s: string): [string, string, string] | null {
  const m = /^(\*{0,2}[A-Za-z_][\w.]*(?:\s*,\s*\*{0,2}[A-Za-z_][\w.]*)*)\s*/.exec(s)
  if (!m) return null
  let i = m[0].length, type = ''
  if (s[i] === '(') {
    let d = 0, j = i
    for (; j < s.length; j++) { if (s[j] === '(') d++; else if (s[j] === ')' && !--d) break }
    if (j >= s.length) return null
    type = s.slice(i + 1, j); i = j + 1
  }
  const r = /^\s*:(?!:)\s*(.*)$/.exec(s.slice(i))
  return r ? [m[1], plainType(type), r[1]] : null
}

/** 一节里的条目。numpy 写法说明在下一行缩进，google 写法说明跟在冒号后面 */
function items(body: string[], title: string, numpy: boolean, got: Item[]): Block[] {
  const lines = dedent(body), out: Block[] = []
  for (let i = 0; i < lines.length;) {
    if (!lines[i].trim()) { i++; continue }
    let j = i + 1
    while (j < lines.length && (!lines[j].trim() || indentOf(lines[j]) > 0)) j++
    const first = lines[i].trim(), rest = dedent(lines.slice(i + 1, j))
    i = j
    let name = '', type = '', desc = ''
    if (numpy) {
      const m = /^(.+?)\s+:\s*(.*)$/.exec(first) || /^(\S+?):\s+(.*)$/.exec(first)
      if (m) [name, type] = [m[1], plainType(m[2])]
      else if (rest.length || /^[\w.*]+$/.test(first)) name = plainType(first)
    } else if (TYPED.test(title)) {
      const m = /^([^\s:][^:]{0,60}?):\s+(.+)$/.exec(first.replace(/:[\w:]+:`~?([^`]+)`/g, '$1'))
      if (m && m[1].split(' ').length <= 4) [name, desc] = [plainType(m[1]), m[2]]
      else if (/^returns?$/i.test(title)) [name, desc] = ['out', first]
    } else {
      const g = googleHead(first)
      if (g) [name, type, desc] = g
    }
    if (!name) {                                                  // 就是一段话
      out.push(...inset(render([first, ...rest], [])))
      continue
    }
    let k = 0
    while (k < rest.length && rest[k].trim() && !BULLET.test(rest[k]) && !/^(\.\. |>>>)/.test(rest[k]) && !/::$/.test(rest[k])) k++
    const it: Item = { name, type, html: inline([desc, ...rest.slice(0, k).map((x) => x.trim())].filter(Boolean).join('\n')), more: render(rest.slice(k), []) }
    got.push(it)
    out.push(...itemBlocks(it))
  }
  return out
}

/** 从 i 开始，取比 base 缩进更深的一整块（中间可以有空行） */
function block(lines: string[], i: number, base = 0) {
  let j = i
  while (j < lines.length && (!lines[j].trim() || indentOf(lines[j]) > base)) j++
  while (j > i && !lines[j - 1].trim()) j--
  return j
}
const special = (lines: string[], i: number) => {
  const s = lines[i]
  return /^(>>>|\.\. )/.test(s) || FIELD.test(s) || BULLET.test(s) || GOOGLE.test(s.trim()) || (/^[-=~]{3,}\s*$/.test(lines[i + 1] || '') && s.trim().length > 1)
}

export function render(src: string[], got: Item[]): Block[] {
  const lines = dedent(src), out: Block[] = []
  const nextIndented = (i: number) => { let j = i; while (j < lines.length && !lines[j].trim()) j++; return j < lines.length && indentOf(lines[j]) > 0 }
  for (let i = 0; i < lines.length;) {
    const s = lines[i], t = s.trim()
    if (!t) { i++; continue }
    if (/^>>>/.test(t)) {
      let j = i
      while (j < lines.length && lines[j].trim()) j++
      out.push({ code: dedent(lines.slice(i, j)).join('\n') }); i = j; continue
    }
    if (indentOf(s) > 0) {
      const j = block(lines, i)
      out.push(...inset(render(lines.slice(i, j), got))); i = j; continue
    }
    const d = /^\.\.\s+([\w:-]+)::\s*(.*)$/.exec(t)
    if (d) {
      const j = block(lines, i + 1), body = dedent(lines.slice(i + 1, j)); i = j
      while (body.length && (/^:[\w-]+:(\s|$)/.test(body[0]) || !body[0].trim())) body.shift()                  // 指令的选项
      if (CODE_DIR.test(d[1])) { out.push({ code: body.join('\n') }); continue }
      if (/^(autosummary|toctree|currentmodule|module|autofunction|autoclass|index)$/.test(d[1])) continue
      if (/^(py:)?(function|method|class|attribute|data)$/.test(d[1])) { out.push({ h: para([d[2]]) }, ...render(body, got)); continue }
      out.push({ h: `<p><strong><em>${esc(d[1])}</em></strong></p>` }, ...inset(render([...(d[2] ? [d[2]] : []), ...body], got))); continue
    }
    if (/^\.\.(\s|$)/.test(t)) { i = block(lines, i + 1); continue }        // rst 注释、锚点
    if (FIELD.test(t)) {
      const P = new Map<string, Item>(), V = new Set<string>(), R: Item[] = [], X: Item[] = []
      let ret: Item | undefined
      const mk = (name = '', type = ''): Item => ({ name, type, html: '', more: [] })
      while (i < lines.length) {
        const m = FIELD.exec(lines[i].trim())
        if (!m) break
        const j = block(lines, i + 1), text = inline([m[3], ...lines.slice(i + 1, j).map((x) => x.trim())].filter(Boolean).join('\n'))
        i = j
        while (i < lines.length && !lines[i].trim() && FIELD.test((lines[i + 1] || '').trim())) i++
        const words = m[2].split(/\s+/), name = words.pop() || '', type = words.join(' ')
        const p = () => { let it = P.get(name); if (!it) P.set(name, it = mk(name)); return it }
        if (/^(type|vartype)$/.test(m[1])) p().type = plainType(m[3])
        else if (/^returns?$/.test(m[1])) (ret ||= mk()).html = text
        else if (m[1] === 'rtype') (ret ||= mk()).name = plainType(m[3])
        else if (/^(raises?|except|exception)$/.test(m[1])) X.push({ ...mk(name), html: text })
        else { const it = p(); it.html = text; if (type) it.type = type; if (/var$/.test(m[1])) V.add(name) }
      }
      if (ret) R.push(ret.name ? ret : { ...ret, name: 'out' })
      got.push(...P.values())
      for (const [h, list] of [['Parameters', [...P.values()].filter((x) => !V.has(x.name))], ['Attributes', [...P.values()].filter((x) => V.has(x.name))], ['Returns', R], ['Raises', X]] as [string, Item[]][]) if (list.length) out.push({ h: `<h2>${h}</h2>` }, ...list.flatMap(itemBlocks))
      continue
    }
    if (/^[-=~]{3,}\s*$/.test(lines[i + 1] || '') && t.length > 1) {        // numpy 的小节
      let j = i + 2
      while (j < lines.length && !(lines[j].trim() && indentOf(lines[j]) === 0 && /^[-=~]{3,}\s*$/.test(lines[j + 1] || ''))) j++
      const body = lines.slice(i + 2, j); i = j
      out.push({ h: `<h2>${esc(t)}</h2>` }, ...(ITEMS.test(t) ? items(body, t, true, got) : /^see also$/i.test(t) ? inset(render(body, [])) : render(body, got)))
      continue
    }
    if (GOOGLE.test(t) && nextIndented(i + 1)) {
      const j = block(lines, i + 1), name = t.replace(/\s*:$/, ''), body = lines.slice(i + 1, j); i = j
      out.push({ h: `<h2>${TITLE[name.toLowerCase()] || name}</h2>` }, ...(ITEMS.test(name) ? items(body, name, false, got) : render(body, got)))
      continue
    }
    if (BULLET.test(s)) {
      const li: string[] = []
      while (i < lines.length) {
        const m = BULLET.exec(lines[i])
        if (!m) break
        const j = block(lines, i + 1), body = render([' '.repeat(m[0].length) + lines[i].slice(m[0].length), ...lines.slice(i + 1, j)], [])
        li.push(`<li>${body.map((b) => ('code' in b ? `<p><code>${esc(b.code).replace(/\n/g, '<br>').replace(/ {2}/g, '&nbsp;&nbsp;')}</code></p>` : b.h)).join('')}</li>`)
        i = j
        while (i < lines.length && !lines[i].trim() && BULLET.test(lines[i + 1] || '')) i++
      }
      out.push({ h: `<ul>${li.join('')}</ul>` }); continue
    }
    let j = i + 1
    while (j < lines.length && lines[j].trim() && indentOf(lines[j]) === 0 && !special(lines, j) && !/::$/.test(lines[j - 1].trim())) j++
    const p = lines.slice(i, j), last = p[p.length - 1].trim()
    i = j
    if (/::$/.test(last)) {
      p[p.length - 1] = last.slice(0, -1)
      if (p.join('').trim() !== ':') out.push({ h: para(p) })
      if (nextIndented(i)) { while (!lines[i].trim()) i++; const e = block(lines, i); out.push({ code: lines.slice(i, e).join('\n') }); i = e }
    } else out.push({ h: para(p) })
  }
  return out
}

/** 没有标记的文档：换行、缩进照原样；整块缩进的往里收一层，里面隔了空行的再收一层 */
function plain(src: string[]): Block[] {
  const lines = dedent(src), out: Block[] = []
  const br = (l: string[]) => l.map((x) => '&nbsp;'.repeat(indentOf(x)) + esc(x.trim().replace(/^- /, '\u00a0').replace(/\\\\/g, '\\'))).join('<br>')
  for (let i = 0; i < lines.length;) {
    if (!lines[i].trim()) { i++; continue }
    if (indentOf(lines[i]) > 0) { const j = block(lines, i); out.push(...inset(plain(lines.slice(i, j)))); i = j; continue }
    let j = i
    if (/^>>>/.test(lines[i])) { while (j < lines.length && lines[j].trim()) j++; out.push({ code: lines.slice(i, j).join('\n') }); i = j; continue }
    const deep = block(lines, i + 1)
    // 单独一个名字，下面缩进着说明（标准库的参数就这么写）；或者说明里还隔了空行
    if (deep > i + 1 && lines[i + 1].trim() && (/^\*{0,2}\w+$/.test(lines[i].trim()) || lines.slice(i + 1, deep).some((x) => !x.trim()))) { out.push({ h: `<p>${br([lines[i]])}</p>` }, ...inset(plain(lines.slice(i + 1, deep)))); i = deep; continue }
    while (j < lines.length && lines[j].trim() && !/^\s*>>>/.test(lines[j])) j++
    if (j > i) out.push({ h: `<p>${br(lines.slice(i, j))}</p>` })
    i = j
    if (j < lines.length && /^\s+>>>/.test(lines[j])) { let k = j; while (k < lines.length && lines[k].trim()) k++; out.push({ code: lines.slice(j, k).join('\n') }); i = k }
  }
  return out
}

const MARKED = /``|:\w+:`|^\s*\.\. |^\s*:(param|returns?|type|raises?)\b|`[^`\n]+`|::\s*$/m
/** 整段文档 → 可以直接放进 Monaco 悬浮框的 Markdown（里面用 HTML 排版）。没有任何标记的（标准库多半这样）按原来的换行和缩进显示 */
export function docToMd(doc: string, got: Item[] = []): string {
  const lines = dedent(doc.replace(/\r/g, '').replace(/\t/g, '    ').split('\n'))
  const formatted = MARKED.test(doc) || lines.some((x, i) => GOOGLE.test(x.trim()) || (/^\s*-{3,}\s*$/.test(x) && i > 0 && !!lines[i - 1].trim()))
  let blocks: Block[]
  if (formatted) blocks = render(lines, got)
  else {
    blocks = plain(lines)
  }
  return blocks.map((b) => ('code' in b ? '```pycode\n' + b.code + '\n```' : b.h.replace(/\n\s*\n/g, '\n'))).join('\n\n')
}
export const itemToMd = (it: Item) => itemBlocks(it).map((b, i) => ('code' in b ? '```pycode\n' + b.code + '\n```' : i ? b.h : b.h.replace(/^<ul>|<\/ul>$/g, ''))).join('\n\n')
/** 文档里关于某个参数的说明 */
export function paramOf(doc: string, name: string): Item | null {
  const got: Item[] = []
  docToMd(doc, got)
  return got.find((x) => x.name.replace(/^\*+/, '').split(/\s*,\s*/).includes(name)) || null
}

/** 分析器给的纯文本前半是签名、后半是文档，中间没有记号：从头按括号配对读完签名（重载有好几段） */
export function splitHover(text: string): { code: string; doc: string } {
  let i = 0
  const stmt = () => {                                              // 读到这一句结束的换行
    let d = 0, q = ''
    for (; i < text.length; i++) {
      const c = text[i]
      if (q) { if (c === '\\') i++; else if (c === q || c === '\n') q = '' } else if (c === '"' || c === "'") q = c
      else if ('([{'.includes(c)) d++
      else if (')]}'.includes(c)) d--
      else if (c === '\n' && d <= 0) return
    }
  }
  const over = /^\((function|method)\)\n/.exec(text)
  if (over) i = over[0].length
  stmt()
  for (;;) {
    const m = /^\n+(?=(?:async def|def|class) [\w]+\()/.exec(text.slice(i))
    if (!m || !/\.\.\.$/.test(text.slice(0, i))) break
    i += m[0].length; stmt()
  }
  const gap = /^\n*/.exec(text.slice(i))![0].length
  return { code: text.slice(0, i) + '\n'.repeat(Math.max(0, gap - 2)), doc: text.slice(i + gap).trimEnd() }
}

/** 光标所在的函数（或类）的文档字符串，直接从代码里取 */
export function docAround(lines: string[], line: number, word: 'def' | 'class'): string {
  const re = word === 'def' ? /^\s*(?:async\s+)?def\s/ : /^\s*class\s/
  let lim = 999
  for (let i = line; i >= 0; i--) {
    const s = lines[i]
    if (!s.trim()) continue
    const n = indentOf(s)
    if (re.test(s) && (i === line || n < lim)) {
      const text = lines.slice(i, i + 400).join('\n')
      let d = 0, k = 0
      for (; k < text.length; k++) { const c = text[k]; if ('([{'.includes(c)) d++; else if (')]}'.includes(c)) d--; else if (c === ':' && !d) break }
      const m = /^:[^\S\n]*(?:#.*)?\n\s*[rRuU]?("""|''')([\s\S]*?)\1/.exec(text.slice(k))
      if (!m) return ''
      const [head, ...rest] = m[2].split('\n')
      return [head.trim(), ...dedent2(rest)].join('\n')
    }
    if (i !== line || word === 'class') lim = Math.min(lim, n || (re.test(s) ? 999 : lim))
  }
  return ''
}
const dedent2 = (l: string[]) => { const n = Math.min(...l.filter((x) => x.trim()).map(indentOf), 999); return l.map((x) => x.slice(Math.min(n, indentOf(x)))) }
