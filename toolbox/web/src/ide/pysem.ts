// Python 代码语义（全部在本机分析，服务器上不装任何东西）：
// 把源码解析成“类 / 函数 / 变量 / 导入”这些符号，Ctrl+点击跳转到定义、鼠标悬停看签名和文档。
// 需要别的文件时（import 进来的模块、父类、第三方库）才通过传进来的 io 去服务器读（SFTP），读到的文件按模块缓存。
// 不依赖 Monaco，可以单独测试（见 tools/test_pysem.mjs）。
//
// 能做到的：项目内跨文件跳转、`import a.b as c` / `from .x import y`（相对导入、__init__ 里的重新导出、`import *`）、
// self.xxx / cls.xxx、继承链上的成员、函数局部变量和参数（按类型注解或 `x = Foo(...)` 推断类型）、
// 第三方库源码（在远端 sys.path 里找，比如 torch.nn.Module）。
// 做不到的：真正的类型推断（运行时才知道的类型、装饰器改写的签名、动态属性），这些情况就老实说“没找到”。

export interface IO {
  read(path: string): Promise<string | null>
  ls(dir: string): Promise<Map<string, boolean> | null>        // 名字 → 是不是文件夹；读不到返回 null
  pyPaths(): Promise<string[]>                                  // 远端 python 的 sys.path
}
export interface Loc { path: string; line: number; col: number; endCol: number }
export interface Info { label: string; code: string; doc?: string; note?: string; where?: Loc }
export interface Result { word: { start: number; end: number }; def: Loc | null; info: Info | null }

type Kind = 'class' | 'def' | 'var' | 'attr' | 'import'
interface Sym {
  name: string; kind: Kind; mod: Mod; line: number; col: number; endLine: number
  sig?: string; ret?: string; doc?: string; bases?: string[]; deco?: string[]
  members?: Sym[]; mmap?: Map<string, Sym>; owner?: Sym
  rhs?: string; ann?: string
  imp?: { lvl: number; mod: string; name?: string; as?: string; whole?: boolean }
}
interface LL { line: number; endLine: number; indent: number; code: string; doc?: string }
interface Mod {
  path: string; lines: string[]; lls: LL[]; top: Sym[]; byName: Map<string, Sym>; scopes: Sym[]
  stars: { lvl: number; mod: string }[]; doc?: string
}
interface T { sym?: Sym; mod?: Mod; inst?: Sym; ext?: string; local?: { name: string; line: number; col: number; text: string; ann?: string; param?: boolean } }

const KEYWORDS = new Set(['False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue', 'def', 'del', 'elif', 'else', 'except', 'finally', 'for', 'from', 'global', 'if', 'import', 'in', 'is', 'lambda', 'nonlocal', 'not', 'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield'])

export type SemType = 'namespace' | 'class' | 'function' | 'method'
export interface SemTok { line: number; col: number; len: number; type: SemType; lib?: boolean }       // line/col 从 0 开始；lib = Python 自带（print、int…）
const BUILTIN_FUNCS = new Set(['print', 'len', 'range', 'enumerate', 'zip', 'map', 'filter', 'sorted', 'reversed', 'sum', 'min', 'max', 'abs', 'round', 'pow', 'divmod', 'isinstance', 'issubclass', 'hasattr', 'getattr', 'setattr', 'delattr', 'callable', 'id', 'hash', 'iter', 'next', 'open', 'input', 'format', 'repr', 'ascii', 'chr', 'ord', 'bin', 'hex', 'oct', 'any', 'all', 'vars', 'dir', 'globals', 'locals', 'eval', 'exec', 'compile', 'super', 'property', 'staticmethod', 'classmethod'])
const BUILTIN_CLASSES = new Set(['int', 'float', 'str', 'bool', 'list', 'dict', 'set', 'tuple', 'frozenset', 'bytes', 'bytearray', 'object', 'type', 'complex', 'slice', 'memoryview', 'Exception', 'BaseException', 'ValueError', 'TypeError', 'KeyError', 'IndexError', 'RuntimeError', 'AttributeError', 'ImportError', 'OSError', 'IOError', 'FileNotFoundError', 'StopIteration', 'NotImplementedError', 'AssertionError', 'ZeroDivisionError', 'KeyboardInterrupt', 'NameError', 'OverflowError', 'MemoryError', 'SystemExit'])

// ---------------------------------------------------------------- 词法：把源码切成“逻辑行”（括号里的换行合并，字符串内容抹掉，三引号字符串单独当文档串）
function scan(text: string): LL[] {
  const lines = text.split(/\r?\n/)
  const out: LL[] = []
  let depth = 0, cur = '', curLine = 0, curIndent = 0
  let triple: string | null = null, tripleBuf = '', tripleStmt = false, docText: string | null = null
  for (let li = 0; li < lines.length; li++) {
    const raw = lines[li]
    if (triple === null && depth === 0 && cur === '') {
      const t = raw.trimStart()
      if (!t || t.startsWith('#')) continue
      curIndent = raw.length - t.length
      curLine = li + 1
    }
    let i = 0, cont = false
    while (i < raw.length) {
      if (triple) {
        const j = raw.indexOf(triple, i)
        if (j < 0) { tripleBuf += raw.slice(i) + '\n'; i = raw.length; break }
        tripleBuf += raw.slice(i, j); i = j + 3
        if (tripleStmt) docText = tripleBuf
        triple = null; cur += '""'
        continue
      }
      const ch = raw[i]
      if (ch === '#') break
      if (ch === '"' || ch === "'") {
        if (raw.startsWith(ch + ch + ch, i)) { tripleStmt = /^[rbuf]*$/i.test(cur.trim()); triple = ch + ch + ch; i += 3; tripleBuf = ''; continue }
        let j = i + 1
        while (j < raw.length && raw[j] !== ch) { if (raw[j] === '\\') j++; j++ }
        cur += '""'; i = j + 1; continue
      }
      if (ch === '(' || ch === '[' || ch === '{') depth++
      else if (ch === ')' || ch === ']' || ch === '}') depth = Math.max(0, depth - 1)
      else if (ch === '\\' && i === raw.length - 1) { cont = true; i++; continue }
      cur += ch; i++
    }
    if (triple) { continue }
    if (depth === 0 && !cont) {
      const code = cur.trim()
      if (code === '""' && docText !== null) out.push({ line: curLine, endLine: li + 1, indent: curIndent, code: '', doc: docText })
      else if (code) out.push({ line: curLine, endLine: li + 1, indent: curIndent, code })
      cur = ''; docText = null; tripleStmt = false
    } else cur += ' '
  }
  if (cur.trim()) out.push({ line: curLine, endLine: lines.length, indent: curIndent, code: cur.trim() })
  return out
}

function cleanDoc(raw: string): string {
  const ls = raw.replace(/\t/g, '    ').split('\n')
  while (ls.length && !ls[0].trim()) ls.shift()
  while (ls.length && !ls[ls.length - 1].trim()) ls.pop()
  if (!ls.length) return ''
  let ind = Infinity
  ls.slice(1).forEach((l) => { if (l.trim()) ind = Math.min(ind, l.length - l.trimStart().length) })
  const out = ls.map((l, i) => (i === 0 ? l.trim() : ind === Infinity ? l.trim() : l.slice(Math.min(ind, l.length - l.trimStart().length))))
  let s = out.join('\n')
  if (s.length > 1200) s = s.slice(0, 1200).replace(/\n[^\n]*$/, '') + '\n…'
  return s
}

// 在 s[open] 这个括号后面找配对的右括号，返回下标（找不到 -1）
function closeOf(s: string, open: number): number {
  const o = s[open], c = o === '(' ? ')' : o === '[' ? ']' : '}'
  let d = 0, q = ''
  for (let i = open; i < s.length; i++) {
    const ch = s[i]
    if (q) { if (ch === '\\') i++; else if (ch === q) q = ''; continue }
    if (ch === '"' || ch === "'") q = ch
    else if (ch === o) d++
    else if (ch === c && --d === 0) return i
  }
  return -1
}
function splitTop(s: string): string[] {
  const out: string[] = []; let d = 0, q = '', last = 0
  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (q) { if (ch === '\\') i++; else if (ch === q) q = ''; continue }
    if (ch === '"' || ch === "'") q = ch
    else if ('([{'.includes(ch)) d++
    else if (')]}'.includes(ch)) d--
    else if (ch === ',' && d === 0) { out.push(s.slice(last, i)); last = i + 1 }
  }
  out.push(s.slice(last))
  return out.map((x) => x.trim()).filter(Boolean)
}

// ---------------------------------------------------------------- 语法：逻辑行 → 符号
function parse(path: string, text: string): Mod {
  const lines = text.split(/\r?\n/)
  const lls = scan(text)
  const mod: Mod = { path, lines, lls, top: [], byName: new Map(), scopes: [], stars: [] }
  const stack: { indent: number; sym: Sym }[] = []
  let deco: string[] = []
  let header: { sym: Sym; k: number } | null = null
  const colOf = (line: number, name: string, marker = '') => {
    const l = lines[line - 1] || ''
    const m = marker ? l.indexOf(marker) : 0
    const i = l.indexOf(name, m < 0 ? 0 : m + marker.length)
    return i < 0 ? 0 : i
  }
  const add = (s: Sym, parent?: Sym) => {
    if (parent) {
      if (!s.owner) s.owner = parent
      ;(parent.members ||= []).push(s)
      const mm = (parent.mmap ||= new Map())
      const old = mm.get(s.name)
      if (!old || (old.kind === 'attr' && s.kind !== 'attr') || (old.kind === 'var' && s.kind === 'def')) mm.set(s.name, s)
    } else {
      mod.top.push(s)
      const old = mod.byName.get(s.name)
      if (!old || old.kind === 'import' || (old.kind === 'var' && s.kind !== 'import')) mod.byName.set(s.name, s)    // 同名多次出现：def/class 盖过变量和导入
    }
  }
  const mk = (name: string, kind: Kind, line: number, col: number, extra: Partial<Sym> = {}): Sym => ({ name, kind, mod, line, col, endLine: line, ...extra })
  for (let k = 0; k < lls.length; k++) {
    const ll = lls[k]
    while (stack.length && ll.indent <= stack[stack.length - 1].indent) { stack.pop()!.sym.endLine = lls[k - 1].endLine }
    const parent = stack[stack.length - 1]?.sym
    if (ll.doc !== undefined) {
      if (header && header.k === k - 1) header.sym.doc = cleanDoc(ll.doc)
      else if (k === 0) mod.doc = cleanDoc(ll.doc)
      continue
    }
    const code = ll.code
    if (code.startsWith('@')) { deco.push(code.slice(1).trim()); continue }
    const joined = lines.slice(ll.line - 1, ll.endLine).join(' ').replace(/\s+/g, ' ').replace(/#.*$/, '').trim()
    let m: RegExpExecArray | null
    if ((m = /^class\s+([A-Za-z_]\w*)\s*(?:\((.*)\))?\s*:/.exec(code))) {
      const bases = m[2] ? splitTop(m[2]).filter((b) => !/^\w+\s*=/.test(b)) : []
      const s = mk(m[1], 'class', ll.line, colOf(ll.line, m[1], 'class '), { bases, deco, owner: undefined })
      if (!parent) add(s); else if (parent.kind === 'class') add(s, parent)
      mod.scopes.push(s); stack.push({ indent: ll.indent, sym: s }); header = { sym: s, k }; deco = []
      continue
    }
    if ((m = /^(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(/.exec(code))) {
      const j = /(?:async\s+)?def\s+[A-Za-z_]\w*\s*\(/.exec(joined)
      let sig = '', ret = ''
      if (j) {
        const open = j.index + j[0].length - 1, close = closeOf(joined, open)
        if (close > 0) {
          sig = joined.slice(open + 1, close).trim()
          const rm = /^\s*->\s*([^:]+?)\s*:/.exec(joined.slice(close + 1)); if (rm) ret = rm[1]
        }
      }
      const owner = parent && parent.kind === 'class' ? parent : undefined
      const s = mk(m[1], 'def', ll.line, colOf(ll.line, m[1], 'def '), { sig, ret, deco, owner })
      if (owner) add(s, owner); else if (!parent) add(s)
      mod.scopes.push(s); stack.push({ indent: ll.indent, sym: s }); header = { sym: s, k }; deco = []
      continue
    }
    deco = []
    if ((m = /^import\s+(.+)$/.exec(code))) {
      for (const part of splitTop(m[1])) {
        const pm = /^([\w.]+)(?:\s+as\s+(\w+))?$/.exec(part); if (!pm) continue
        const nm = pm[2] || pm[1].split('.')[0]
        add(mk(nm, 'import', ll.line, colOf(ll.line, nm, 'import'), { imp: { lvl: 0, mod: pm[2] ? pm[1] : pm[1].split('.')[0], as: pm[2], whole: true } }), parent && parent.kind === 'class' ? parent : undefined)
      }
      continue
    }
    if ((m = /^from\s+(\.*)([\w.]*)\s+import\s+(.+)$/.exec(code))) {
      const lvl = m[1].length, from = m[2]
      let names = m[3].trim()
      if (names.startsWith('(')) names = names.replace(/^\(/, '').replace(/\)\s*$/, '')
      for (const part of splitTop(names)) {
        if (part === '*') { mod.stars.push({ lvl, mod: from }); continue }
        const pm = /^(\w+)(?:\s+as\s+(\w+))?$/.exec(part); if (!pm) continue
        const nm = pm[2] || pm[1]
        add(mk(nm, 'import', ll.line, colOf(ll.line, nm, 'import'), { imp: { lvl, mod: from, name: pm[1], as: pm[2] } }), parent && parent.kind === 'class' ? parent : undefined)
      }
      continue
    }
    // 赋值：顶层 / 类体里 → 变量；方法里的 self.xxx = … → 实例属性
    const inClassBody = parent && parent.kind === 'class'
    const inMethod = parent && parent.kind === 'def' && parent.owner
    if (!parent || inClassBody) {
      if ((m = /^([A-Za-z_]\w*)\s*(?::\s*([^=]+?))?\s*=(?!=)\s*(.*)$/.exec(code))) {
        add(mk(m[1], 'var', ll.line, colOf(ll.line, m[1]), { ann: m[2], rhs: rhsOf(joined, m[1]) }), parent)
        continue
      }
      if ((m = /^([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)+)\s*=(?!=)/.exec(code))) {
        for (const nm of m[1].split(',').map((x) => x.trim())) add(mk(nm, 'var', ll.line, Math.max(0, (lines[ll.line - 1] || '').indexOf(nm))), parent)
        continue
      }
      if (!parent && (m = /^([A-Za-z_]\w*)\s*:\s*[^=]+$/.exec(code))) { add(mk(m[1], 'var', ll.line, colOf(ll.line, m[1]), { ann: code.slice(code.indexOf(':') + 1).trim() })); continue }
    }
    if (inMethod && parent && parent.owner && (m = /^self\.([A-Za-z_]\w*)\s*(?::\s*([^=]+?))?\s*=(?!=)\s*(.*)$/.exec(code))) {
      const owner = parent.owner
      const exist = owner.mmap?.get(m[1])
      if (!exist) {
        const col = Math.max(0, (lines[ll.line - 1] || '').indexOf('self.' + m[1]) + 5)
        add(mk(m[1], 'attr', ll.line, col, { ann: m[2], rhs: rhsOf(joined, 'self.' + m[1]), owner }), owner)
      }
    }
  }
  while (stack.length) stack.pop()!.sym.endLine = lls[lls.length - 1]?.endLine ?? 1
  return mod
}
function rhsOf(joined: string, lhs: string): string {
  const i = joined.indexOf('=', joined.indexOf(lhs) + lhs.length)
  return i < 0 ? '' : joined.slice(i + 1).trim().slice(0, 300)
}

// 把字符串内容和注释换成空格（长度、换行不变），语义着色只看真正的代码
function maskSource(text: string): string[] {
  const out: string[] = []
  let triple: string | null = null
  for (const raw of text.split(/\r?\n/)) {
    let r = '', i = 0
    while (i < raw.length) {
      if (triple) {
        const j = raw.indexOf(triple, i)
        if (j < 0) { r += ' '.repeat(raw.length - i); i = raw.length; break }
        r += ' '.repeat(j + 3 - i); i = j + 3; triple = null; continue
      }
      const ch = raw[i]
      if (ch === '#') { r += ' '.repeat(raw.length - i); break }
      if (ch === '"' || ch === "'") {
        if (raw.startsWith(ch + ch + ch, i)) { triple = ch + ch + ch; r += '   '; i += 3; continue }
        let j = i + 1
        while (j < raw.length && raw[j] !== ch) { if (raw[j] === '\\') j++; j++ }
        const end = Math.min(j + 1, raw.length); r += ' '.repeat(end - i); i = end; continue
      }
      r += ch; i++
    }
    out.push(r)
  }
  return out
}

const dirname = (p: string) => { const i = p.lastIndexOf('/'); return i <= 0 ? '/' : p.slice(0, i) }

// ---------------------------------------------------------------- 引擎
export class PyEngine {
  private mods = new Map<string, { ts: number; p: Promise<Mod | null> }>()
  private lsCache = new Map<string, { ts: number; p: Promise<Map<string, boolean> | null> }>()
  private cur: { path: string; text: string; mod: Mod } | null = null
  private sysPath: Promise<string[]> | null = null
  constructor(private io: IO, private ttl = 45000) {}

  clear() { this.mods.clear(); this.lsCache.clear(); this.sysPath = null }

  private ls(dir: string) {
    const now = Date.now(), c = this.lsCache.get(dir)
    if (c && now - c.ts < this.ttl) return c.p
    const p = this.io.ls(dir).catch(() => null)
    this.lsCache.set(dir, { ts: now, p }); return p
  }
  private loadMod(path: string): Promise<Mod | null> {
    const now = Date.now(), c = this.mods.get(path)
    if (c && now - c.ts < this.ttl) return c.p
    const p = this.io.read(path).then((t) => (t == null || t.length > 1_500_000 ? null : parse(path, t))).catch(() => null)
    this.mods.set(path, { ts: now, p }); return p
  }
  private async roots(fromPath: string): Promise<string[]> {
    const out: string[] = []
    let d = dirname(fromPath)
    for (let i = 0; i < 8; i++) { out.push(d); if (d === '/') break; d = dirname(d) }
    this.sysPath ||= this.io.pyPaths().catch(() => [])
    for (const p of await this.sysPath) if (!out.includes(p)) out.push(p)
    return out
  }
  private async findFile(roots: string[], parts: string[]): Promise<string | null> {
    for (const root of roots) {
      let curDir = root, ok = true
      for (let i = 0; i < parts.length - 1 && ok; i++) {
        const e = await this.ls(curDir)
        if (e?.get(parts[i]) === true) curDir = (curDir === '/' ? '' : curDir) + '/' + parts[i]; else ok = false
      }
      if (!ok) continue
      const last = parts[parts.length - 1], e = await this.ls(curDir)
      if (!e) continue
      const base = curDir === '/' ? '' : curDir
      if (e.get(last + '.py') === false) return `${base}/${last}.py`
      if (e.get(last) === true) {
        const f = await this.ls(`${base}/${last}`)
        if (f?.get('__init__.py') === false) return `${base}/${last}/__init__.py`
      }
      if (e.get(last + '.pyi') === false) return `${base}/${last}.pyi`
    }
    return null
  }
  private async resolveModule(fromPath: string, lvl: number, dotted: string): Promise<Mod | null> {
    const parts = dotted ? dotted.split('.') : []
    let file: string | null = null
    if (lvl > 0) {
      let base = dirname(fromPath)
      for (let i = 1; i < lvl; i++) base = dirname(base)
      file = parts.length ? await this.findFile([base], parts) : `${base === '/' ? '' : base}/__init__.py`
    } else if (parts.length) file = await this.findFile(await this.roots(fromPath), parts)
    return file ? this.loadMod(file) : null
  }

  // ---- 名字 / 成员查找
  private async symInModule(mod: Mod, name: string, depth = 0): Promise<T | null> {
    if (depth > 6) return null
    const s = mod.byName.get(name)
    if (s) return s.kind === 'import' ? this.followImport(mod, s, depth) : this.withType(s)
    for (const st of mod.stars) {
      const m = await this.resolveModule(mod.path, st.lvl, st.mod)
      if (m && m !== mod) { const r = await this.symInModule(m, name, depth + 1); if (r) return r }
    }
    if (/\/__init__\.pyi?$/.test(mod.path)) {            // 包里的子模块：from pkg import submodule
      const dir = dirname(mod.path), f = await this.findFile([dir], [name])
      if (f) { const m = await this.loadMod(f); if (m) return { mod: m } }
    }
    return null
  }
  private async withType(s: Sym): Promise<T> {
    if ((s.kind === 'var' || s.kind === 'attr') && (s.ann || s.rhs)) {
      const t = (s.ann ? await this.fromAnn(s.mod, s.ann) : null) || (s.rhs ? await this.fromRhs(s.mod, s.rhs, 0) : null)
      if (t?.inst) return { sym: s, inst: t.inst }
      if (t?.sym && t.sym.kind === 'class' && s.rhs && !/\(/.test(s.rhs)) return t                    // Net = nn.Module 这种别名：直接当成那个类
    }
    return { sym: s }
  }
  private async followImport(mod: Mod, s: Sym, depth: number): Promise<T | null> {
    const im = s.imp!
    if (im.whole) {
      const m = await this.resolveModule(mod.path, 0, im.mod)
      return m ? { sym: s, mod: m } : { sym: s, ext: im.mod }
    }
    const m = await this.resolveModule(mod.path, im.lvl, im.mod)
    if (m) {
      const r = await this.symInModule(m, im.name!, depth + 1)
      if (r) return r
    }
    const sub = await this.resolveModule(mod.path, im.lvl, im.mod ? im.mod + '.' + im.name : im.name!)
    if (sub) return { sym: s, mod: sub }
    return { sym: s, ext: (im.lvl ? '.'.repeat(im.lvl) : '') + (im.mod ? im.mod + '.' : '') + im.name }
  }
  private async memberOf(cls: Sym, name: string, seen = new Set<Sym>()): Promise<T | null> {
    if (seen.has(cls)) return null
    seen.add(cls)
    const s = cls.mmap?.get(name)
    if (s) return s.kind === 'import' ? this.followImport(cls.mod, s, 0) : this.withType(s)
    for (const b of cls.bases || []) {
      const bt = await this.chain(cls.mod, undefined, b.split('.').map((x) => x.trim()), 0)
      const bc = bt?.sym?.kind === 'class' ? bt.sym : bt?.inst
      if (bc) { const r = await this.memberOf(bc, name, seen); if (r) return r }
    }
    return null
  }
  private async member(t: T, name: string): Promise<T | null> {
    if (t.ext) return { ext: t.ext + '.' + name }
    if (t.mod) return this.symInModule(t.mod, name)
    const cls = t.inst || (t.sym?.kind === 'class' ? t.sym : undefined)
    if (cls) return this.memberOf(cls, name)
    return null
  }

  // ---- 类型推断（够用就行：类型注解、`x = Foo(...)`、别名）
  private async fromAnn(mod: Mod, ann: string): Promise<T | null> {
    let a = ann.trim().replace(/^['"]|['"]$/g, '')
    const w = /^(?:Optional|Union|Type|List|Sequence|Iterable)\[\s*([\w.]+)/.exec(a)
    if (w) a = w[1]
    const m = /^[A-Za-z_][\w.]*/.exec(a); if (!m) return null
    const t = await this.chain(mod, undefined, m[0].split('.'), 0)
    return t?.sym?.kind === 'class' ? { inst: t.sym } : t?.inst ? t : null
  }
  private async fromRhs(mod: Mod, rhs: string, depth: number, scope?: Sym): Promise<T | null> {
    if (depth > 3) return null
    const r = rhs.trim()
    let m = /^([A-Za-z_][\w.]*)\s*\(/.exec(r)
    if (m) {
      const t = await this.chain(mod, scope, m[1].split('.'), depth + 1)
      if (t?.sym?.kind === 'class') return { inst: t.sym }
      if (t?.sym?.kind === 'def' && t.sym.ret) return this.fromAnn(t.sym.mod, t.sym.ret)
      return null
    }
    m = /^[A-Za-z_][\w.]*$/.exec(r)
    if (m) { const t = await this.chain(mod, scope, r.split('.'), depth + 1); return t?.inst ? { inst: t.inst } : t?.sym?.kind === 'class' ? t : null }
    return null
  }

  // ---- 当前作用域（函数里的参数 / 局部变量）
  private enclosing(mod: Mod, line: number): Sym[] {
    return mod.scopes.filter((s) => s.line <= line && line <= s.endLine).sort((a, b) => a.line - b.line)
  }
  private params(def: Sym): { name: string; ann?: string }[] {
    return splitTop(def.sig || '').map((p) => {
      const m = /^\*{0,2}([A-Za-z_]\w*)\s*(?::\s*([^=]+?))?\s*(?:=.*)?$/.exec(p)
      return m ? { name: m[1], ann: m[2]?.trim() } : null
    }).filter(Boolean) as { name: string; ann?: string }[]
  }
  private async local(mod: Mod, scopes: Sym[], name: string, line: number): Promise<T | null> {
    const def = [...scopes].reverse().find((s) => s.kind === 'def')
    if (!def) return null
    const ps = this.params(def)
    const idx = ps.findIndex((p) => p.name === name)
    if (idx === 0 && def.owner && !(def.deco || []).some((d) => /staticmethod/.test(d))) return { sym: def.owner, inst: def.owner }       // self / cls
    if (idx >= 0) {
      const p = ps[idx]
      const t = p.ann ? await this.fromAnn(mod, p.ann) : null
      const dl = mod.lines[def.line - 1] || ''
      return { ...(t || {}), local: { name, line: def.line, col: Math.max(0, dl.indexOf(name)), text: p.ann ? `${name}: ${p.ann}` : name, ann: p.ann, param: true } }
    }
    // 函数体里最近的一次赋值 / for / with / except
    let found: { line: number; rhs?: string; ann?: string; text: string; col: number } | null = null
    for (const ll of mod.lls) {
      if (ll.line <= def.line || ll.line >= line || ll.line > def.endLine) continue
      let m: RegExpExecArray | null
      const lt = mod.lines[ll.line - 1] || ''
      if ((m = new RegExp('^' + name + '\\s*(?::\\s*([^=]+?))?\\s*=(?!=)\\s*(.*)$').exec(ll.code))) found = { line: ll.line, rhs: rhsOf(mod.lines.slice(ll.line - 1, ll.endLine).join(' ').replace(/\s+/g, ' '), name), ann: m[1], text: ll.code.length > 100 ? ll.code.slice(0, 100) + '…' : lt.trim(), col: lt.indexOf(name) }
      else if (new RegExp('^(?:for|with|except)\\b.*\\b' + name + '\\b').test(ll.code)) found = { line: ll.line, text: lt.trim(), col: Math.max(0, lt.indexOf(name)) }
    }
    if (!found) return null
    const t = found.ann ? await this.fromAnn(mod, found.ann) : found.rhs ? await this.fromRhs(mod, found.rhs, 0, def) : null
    return { ...(t || {}), local: { name, line: found.line, col: Math.max(0, found.col), text: found.text, ann: found.ann } }
  }
  private async head(mod: Mod, scopes: Sym[], name: string, line: number): Promise<T | null> {
    if (scopes.length) { const l = await this.local(mod, scopes, name, line); if (l) return l }
    const cls = [...scopes].reverse().find((s) => s.kind === 'class')
    if (cls && scopes[scopes.length - 1] === cls) { const r = await this.memberOf(cls, name); if (r) return r }
    return this.symInModule(mod, name)
  }
  private async chain(mod: Mod, scope: Sym | undefined, parts: string[], line: number): Promise<T | null> {
    const scopes = scope ? [scope] : []
    let t = await this.head(mod, scopes, parts[0], 1 << 30)
    for (let i = 1; t && i < parts.length; i++) t = await this.member(t, parts[i])
    return t
  }

  // ---------------------------------------------------------------- 入口：光标所在位置的符号
  async analyze(path: string, text: string, line: number, col: number): Promise<Result | null> {
    let mod: Mod
    if (this.cur && this.cur.path === path && this.cur.text === text) mod = this.cur.mod
    else { mod = parse(path, text); this.cur = { path, text, mod } }
    const lt = mod.lines[line - 1] ?? ''
    const w = wordAt(lt, col - 1)
    if (!w || /^\d/.test(w.word) || KEYWORDS.has(w.word) || inStringOrComment(lt, w.start)) return null
    const word = { start: w.start + 1, end: w.end + 1 }
    const before = lt.slice(0, w.start)
    const pm = /((?:[A-Za-z_]\w*\s*\.\s*)+)$/.exec(before)
    const prefix = pm ? pm[1].split('.').map((s) => s.trim()).filter(Boolean) : []
    const parts = [...prefix, w.word]
    // 光标就在 def / class 的名字上：就是它自己
    if (!prefix.length) {
      const self = mod.scopes.find((s) => s.line === line && s.name === w.word && Math.abs(s.col - w.start) < 1)
      if (self) return this.result({ sym: self }, mod, word, w.word)
    }
    const scopes = this.enclosing(mod, line)
    let t = await this.head(mod, scopes, parts[0], line)
    for (let i = 1; t && i < parts.length; i++) t = await this.member(t, parts[i])
    if (!t) return { word, def: null, info: null }
    return this.result(t, mod, word, w.word)
  }

  // ---------------------------------------------------------------- 语义着色：库名、类、函数、方法各给一个类型，界面按类型上色
  async semantic(path: string, text: string, budgetMs = 5000): Promise<SemTok[]> {
    let mod: Mod
    if (this.cur && this.cur.path === path && this.cur.text === text) mod = this.cur.mod
    else { mod = parse(path, text); this.cur = { path, text, mod } }
    if (mod.lines.length > 4000) return []
    const masked = maskSource(text)
    const out: SemTok[] = []
    const deadline = Date.now() + budgetMs
    const re = /[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*/g
    const cap = (n: string) => /^[A-Z]/.test(n) && /[a-z]/.test(n)
    for (let li = 0; li < masked.length; li++) {
      const ln = masked[li], lineNo = li + 1
      if (!/[A-Za-z_]/.test(ln)) continue
      const isImport = /^\s*import\s/.test(ln)
      const defM = /^\s*(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)/.exec(ln)
      let scopes: Sym[] | null = null
      let m: RegExpExecArray | null
      re.lastIndex = 0
      while ((m = re.exec(ln))) {
        const start = m.index
        const before = ln.slice(0, start)
        const prev = start > 0 ? ln[start - 1] : ''
        if (prev === '.' && !/^\s*from\s+\.+$/.test(before)) continue          // 接在 ) ] 后面的 .xxx，没法知道是谁的成员
        if (/\d/.test(prev)) continue
        const parts = m[0].split('.')
        if (KEYWORDS.has(parts[0])) continue
        const nextCh = (pos: number) => { let k = pos; while (k < ln.length && ln[k] === ' ') k++; return ln[k] || '' }
        // 函数调用里的关键字参数（f(x=1)）：x 不是变量
        if (parts.length === 1 && nextCh(start + m[0].length) === '=' && ln[ln.indexOf('=', start) + 1] !== '=' && /[(,]\s*$/.test(before)) continue
        const push = (idx: number, type: SemType | null, lib = false) => {
          if (!type) return
          let col = start
          for (let k = 0; k < idx; k++) col += parts[k].length + 1
          out.push({ line: li, col, len: parts[idx].length, type, lib: lib || undefined })
        }
        // import 语句：路径上每一段都是模块；from X import … 的 X 同理
        if (isImport || /^\s*from\s+\.*$/.test(before)) { parts.forEach((_, i) => push(i, 'namespace')); continue }
        // def / class 的名字
        if (defM && defM[2] === parts[0] && start === defM[0].length - defM[2].length) {
          const sc = mod.scopes.find((x) => x.line === lineNo && x.name === defM[2])
          push(0, defM[1] === 'class' ? 'class' : sc?.owner ? 'method' : 'function')
          continue
        }
        const endPos = (i: number) => { let p = start; for (let k = 0; k <= i; k++) p += parts[k].length + (k < i ? 1 : 0); return p }
        const isCall = (i: number) => nextCh(endPos(i)) === '('
        if (Date.now() > deadline) {                                        // 超时了：只认本文件的 import 名字，别再去读服务器
          const im = mod.byName.get(parts[0])
          if (im?.kind === 'import') { push(0, 'namespace'); for (let i = 1; i < parts.length; i++) push(i, isCall(i) ? (cap(parts[i]) ? 'class' : 'function') : cap(parts[i]) ? 'class' : i < parts.length - 1 ? 'namespace' : null) }
          continue
        }
        scopes ||= this.enclosing(mod, lineNo)
        let t = await this.head(mod, scopes, parts[0], lineNo).catch(() => null)
        let lib = false
        if (t) {
          push(0, this.semOf(t, isCall(0)))
          lib = !!(t.ext || (t.mod && (!t.sym || t.sym.kind === 'import')))
        } else {
          if (BUILTIN_FUNCS.has(parts[0])) push(0, 'function', true)
          else if (BUILTIN_CLASSES.has(parts[0])) push(0, 'class', true)
        }
        for (let i = 1; i < parts.length; i++) {
          const nt: T | null = t ? await this.member(t, parts[i]).catch(() => null) : null
          if (nt) { push(i, this.semOf(nt, isCall(i))); t = nt; lib = !!(nt.ext || (nt.mod && (!nt.sym || nt.sym.kind === 'import'))) }
          else if (lib) {                                                    // 库里没找到源码的成员：按写法猜（大写开头=类，后面跟括号=函数，中间的=子模块）
            push(i, isCall(i) ? (cap(parts[i]) ? 'class' : 'function') : cap(parts[i]) ? 'class' : i < parts.length - 1 ? 'namespace' : null)
            t = null
          } else { t = null }
        }
      }
    }
    return out
  }
  private semOf(t: T, call: boolean): SemType | null {
    if (t.ext) {
      const last = t.ext.split('.').pop() || ''
      if (/^[A-Z]/.test(last) && /[a-z]/.test(last)) return 'class'
      return call ? 'function' : 'namespace'
    }
    if (t.mod && (!t.sym || t.sym.kind === 'import')) return 'namespace'
    if (t.local) return null
    const s = t.sym
    if (!s) return null
    if (s.kind === 'class') return 'class'
    if (s.kind === 'def') return s.owner ? 'method' : 'function'
    return null
  }

  private result(t: T, mod: Mod, word: { start: number; end: number }, name: string): Result {
    let def: Loc | null = null
    if (t.local && !t.sym) def = { path: mod.path, line: t.local.line, col: t.local.col + 1, endCol: t.local.col + 1 + t.local.name.length }
    else if (t.mod && (!t.sym || t.sym.kind === 'import')) def = { path: t.mod.path, line: 1, col: 1, endCol: 1 }
    else if (t.sym) {
      const s = t.sym
      def = { path: s.mod.path, line: s.line, col: s.col + 1, endCol: s.col + 1 + s.name.length }
    }
    return { word, def, info: this.describe(t, name) }
  }

  private describe(t: T, name: string): Info | null {
    const where = (s: Sym): Loc => ({ path: s.mod.path, line: s.line, col: s.col + 1, endCol: s.col + 1 + s.name.length })
    const typeNote = t.inst ? `类型：${t.inst.name}` : undefined
    if (t.local && !t.sym) {
      const l = t.local
      return { label: l.param ? '参数' : '局部变量', code: l.text, note: typeNote, where: { path: '', line: l.line, col: l.col + 1, endCol: l.col + 1 + l.name.length } }
    }
    const s = t.sym
    if (s && s.kind === 'class') {
      const init = s.mmap?.get('__init__')
      return { label: '类', code: `class ${s.name}${s.bases?.length ? `(${s.bases.join(', ')})` : ''}`, doc: s.doc || init?.doc, note: init ? `构造：__init__(${trimSig(init.sig)})` : undefined, where: where(s) }
    }
    if (s && s.kind === 'def') {
      const meth = s.owner ? `${s.owner.name}.` : ''
      const dec = (s.deco || []).filter((d) => /^(staticmethod|classmethod|property|abstractmethod)$/.test(d.replace(/^.*\./, '')))
      return { label: s.owner ? '方法' : '函数', code: `${dec.map((d) => '@' + d + '\n').join('')}def ${meth}${s.name}(${trimSig(s.sig)})${s.ret ? ' -> ' + s.ret : ''}`, doc: s.doc, where: where(s) }
    }
    if (s && (s.kind === 'var' || s.kind === 'attr')) {
      const prefix = s.kind === 'attr' ? `self.${s.name}` : s.owner ? `${s.owner.name}.${s.name}` : s.name
      return { label: s.kind === 'attr' ? '实例属性' : s.owner ? '类属性' : '变量', code: `${prefix}${s.ann ? ': ' + s.ann : ''}${s.rhs ? ' = ' + (s.rhs.length > 120 ? s.rhs.slice(0, 120) + '…' : s.rhs) : ''}`, note: typeNote, where: where(s) }
    }
    if (t.mod) return { label: '模块', code: `module ${t.mod.path.replace(/^.*\/(?:site|dist)-packages\//, '').replace(/\/__init__\.pyi?$/, '').replace(/\.pyi?$/, '').replace(/\//g, '.')}`, doc: t.mod.doc, where: { path: t.mod.path, line: 1, col: 1, endCol: 1 } }
    if (s && s.kind === 'import' && t.ext) {
      const im = s.imp!
      return { label: '导入', code: im.whole ? `import ${im.mod}${im.as ? ' as ' + im.as : ''}` : `from ${'.'.repeat(im.lvl)}${im.mod} import ${im.name}${im.as ? ' as ' + im.as : ''}`, note: `${t.ext}：没在服务器上找到源码（没装，或装在别的 Python 环境里）`, where: where(s) }
    }
    if (t.ext) return { label: '外部', code: `${t.ext}`, note: '没在服务器上找到源码' }
    return name ? null : null
  }
}

const trimSig = (s?: string) => { const x = (s || '').replace(/\s+/g, ' '); return x.length > 220 ? x.slice(0, 220) + ' …' : x }

function wordAt(line: string, i: number): { word: string; start: number; end: number } | null {
  if (i < 0) return null
  const isW = (c: string) => /[\w一-龥]/.test(c)
  let s = i, e = i
  if (!isW(line[i] || '') && isW(line[i - 1] || '')) { s = i - 1; e = i - 1 }
  else if (!isW(line[i] || '')) return null
  while (s > 0 && isW(line[s - 1])) s--
  while (e < line.length && isW(line[e])) e++
  const word = line.slice(s, e)
  return /^[A-Za-z_]\w*$/.test(word) ? { word, start: s, end: e } : null
}
function inStringOrComment(line: string, idx: number): boolean {
  let q = ''
  for (let i = 0; i < idx; i++) {
    const c = line[i]
    if (q) { if (c === '\\') i++; else if (c === q) q = ''; continue }
    if (c === '#') return true
    if (c === '"' || c === "'") q = c
  }
  return !!q
}
