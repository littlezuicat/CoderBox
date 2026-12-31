// Python 代码分析（服务器上的 basedpyright）接到 Monaco：补全、跳转、找引用、标错、语义着色、悬浮提示。后端见 py/majing/core/pyls.py。
// 没装组件、没连上、出错时一律当作“没有”，跳转退回本机的简易分析（pysem-monaco.ts）。
import { api, on } from '../bridge'
import { getSetting } from '../hooks'
import { readRemote } from './file-cache'
import { monaco } from './monaco'
import { StandaloneServices } from 'monaco-editor/esm/vs/editor/standalone/browser/standaloneServices'
import { ITextModelService } from 'monaco-editor/esm/vs/editor/common/services/resolverService'
import { docAround, docToMd, itemToMd, paramOf, splitHover } from './pydoc'

type M = monaco.editor.ITextModel
type R4 = [number, number, number, number]                    // LSP 的范围：从 0 数
type Doc = { model: M; path: string; ver: number; q: any[]; sent: boolean; typed: number; diag?: any[]; undef?: R4[]; lost?: string }
type Host = { alias: string; sid: number; docs: Map<string, Doc>; opening?: Promise<boolean>; chain: Promise<unknown>; timer: number; offUntil: number; downs: number[] }
const hosts = new Map<string, Host>()
const SETTLE = 350                                             // 停手这么久才把改动送去重新检查；要补全、跳转时马上送

const hostOf = (alias: string) => { let h = hosts.get(alias); if (!h) { h = { alias, sid: 0, docs: new Map(), chain: Promise.resolve(), timer: 0, offUntil: 0, downs: [] }; hosts.set(alias, h) } return h }
export const uriOf = (alias: string, path: string) => monaco.Uri.parse('remote://' + alias).with({ path })
const range = (r: R4) => new monaco.Range(r[0] + 1, r[1] + 1, r[2] + 1, r[3] + 1)
const posOf = (p: monaco.IPosition) => ({ line: p.lineNumber - 1, character: p.column - 1 })

/** 把攒着的改动按顺序送过去。接口调用是并发的，必须一批等一批。 */
function flush(h: Host) {
  window.clearTimeout(h.timer)
  const sid = h.sid
  if (!sid) return h.chain
  h.chain = h.chain.then(async () => {
    if (h.sid !== sid) return
    const msgs: any[] = []
    for (const d of h.docs.values()) {
      if (!d.sent) { d.sent = true; d.q = []; msgs.push({ method: 'textDocument/didOpen', params: { textDocument: { path: d.path, languageId: 'python', version: ++d.ver, text: d.model.getValue(monaco.editor.EndOfLinePreference.LF) } } }) }
      else if (d.q.length) { msgs.push({ method: 'textDocument/didChange', params: { textDocument: { path: d.path, version: ++d.ver }, contentChanges: d.q } }); d.q = [] }
    }
    if (msgs.length) await api.ssh_py_sync(h.alias, sid, msgs)
  }).catch(() => { /* 断了会另外收到 py:down */ })
  return h.chain
}

/** 确保分析在跑、认得这个文件所在的项目 */
function ensure(h: Host, path: string): Promise<boolean> {
  if (h.opening) return h.opening
  if (Date.now() < h.offUntil) return Promise.resolve(false)
  h.opening = Promise.resolve(api.ssh_py_open(h.alias, path, String(getSetting('ide.folder.' + h.alias, '') || ''))).then(async (r: any) => {
    if (!r?.ok) { h.sid = 0; h.offUntil = Date.now() + 60_000; return false }
    if (h.sid !== r.sid) { h.sid = r.sid; h.docs.forEach((d) => { d.sent = false }) }
    const fresh = [...h.docs.values()].some((d) => !d.sent)
    await flush(h)
    if (fresh) semChanged.fire()
    return true
  }).catch(() => false).finally(() => { h.opening = undefined })
  return h.opening
}

/** 打开了一个 Python 文件 */
export function attachPython(alias: string, path: string, model: M) {
  const h = hostOf(alias)
  const d: Doc = { model, path, ver: 0, q: [], sent: false, typed: 0 }
  h.docs.set(path, d)
  model.onDidChangeContent((e) => {
    d.typed = Date.now()
    if (e.isFlush || !d.sent) { d.sent = false; d.q = [] }       // 整份换掉的，重新送全文
    else for (const c of e.changes) d.q.push({ range: { start: { line: c.range.startLineNumber - 1, character: c.range.startColumn - 1 }, end: { line: c.range.endLineNumber - 1, character: c.range.endColumn - 1 } }, text: c.text.replace(/\r\n/g, '\n') })
    window.clearTimeout(h.timer)
    h.timer = window.setTimeout(() => { if (h.sid) void flush(h); else void ensure(h, path) }, SETTLE)
  })
  model.onWillDispose(() => {
    if (h.docs.get(path) !== d) return
    h.docs.delete(path)
    if (h.sid && d.sent) { const sid = h.sid; h.chain = h.chain.then(() => api.ssh_py_sync(alias, sid, [{ method: 'textDocument/didClose', params: { textDocument: { path } } }])).catch(() => { /* */ }) }
  })
  window.setTimeout(() => { if (h.docs.get(path) === d) void ensure(h, path) }, 200)      // 先让文件显示出来
}

const wait = (ms: number) => new Promise<null>((r) => window.setTimeout(() => r(null), ms))
/** 问一次。model 所在的文件没接上、超过 ms 还没起来，返回 null。 */
async function ask(model: M, method: string, params: any, ms = 4000): Promise<any> {
  if (model.uri.scheme !== 'remote') return null
  const h = hosts.get(model.uri.authority), d = h?.docs.get(model.uri.path)
  if (!h || !d || d.model !== model) return null
  if (!h.sid && !(await Promise.race([ensure(h, d.path), wait(ms)]))) return null
  await flush(h)
  if (model.isDisposed()) return null
  const r = await api.ssh_py_ask(h.alias, h.sid, method, { path: d.path, ...params })
  return r?.ok && !model.isDisposed() ? r : null             // 等结果的时候标签被关掉了：当没有
}

export type Loc = { path: string; r: R4 }
/** 跳到定义。有源码就不去 .pyi（只有声明没有实现） */
export async function definition(model: M, pos: monaco.IPosition): Promise<Loc | null> {
  const r = await ask(model, 'textDocument/definition', { position: posOf(pos) }, 1500).catch(() => null)
  const all = (r?.r || []) as Loc[]
  return all.find((x) => !x.path.endsWith('.pyi')) || all[0] || null
}

/** 光标前面最近的、还没配上的左括号前面那个名字（正在调用的函数） */
function calleeAt(model: M, pos: monaco.IPosition): monaco.IPosition | null {
  const from = Math.max(1, pos.lineNumber - 60)
  const s = model.getValueInRange(new monaco.Range(from, 1, pos.lineNumber, pos.column), monaco.editor.EndOfLinePreference.LF)
  for (let i = s.length - 1, d = 0; i >= 0; i--) {
    if (')]}'.includes(s[i])) d++
    else if ('([{'.includes(s[i]) && d-- === 0) {
      if (s[i] !== '(' || !/[\w]$/.test(s.slice(0, i))) return null
      const head = s.slice(0, i - 1).split('\n')
      return { lineNumber: from + head.length - 1, column: head[head.length - 1].length + 1 }
    }
  }
  return null
}
/** 悬浮提示：签名一段、文档一段，内容和 VSCode 里 Pylance 给的一样 */
async function hover(model: M, pos: monaco.IPosition): Promise<monaco.languages.Hover | null> {
  const w = model.getWordAtPosition(pos)
  if (!w) return null
  const r = await ask(model, 'textDocument/hover', { position: posOf(pos) }, 6000)      // 闲置退出后第一次要重新启动，多等几秒
  if (!r?.r || model.isDisposed()) return null
  const { code, doc } = splitHover(r.r), kind = /^\((\w+)\)/.exec(code)?.[1] || ''
  const lines = model.getLinesContent(), at = pos.lineNumber - 1, before = lines[at].slice(0, w.startColumn - 1)
  let sig = code, md = doc
  if (kind === 'parameter') {                                      // 参数：把函数文档里说它的那一条带上
    const inDef = docAround(lines, at, 'def')
    let it = inDef ? paramOf(inDef, w.word) : null
    if (!it && !doc && /^\s*=(?!=)/.test(lines[at].slice(w.endColumn - 1))) {
      const c = calleeAt(model, { lineNumber: pos.lineNumber, column: w.startColumn })
      const f = c && await ask(model, 'textDocument/hover', { position: posOf(c) }, 1500).catch(() => null)
      if (f?.r) it = paramOf(splitHover(f.r).doc, w.word)
    }
    if (!it && doc) it = paramOf('.\n\nArgs:\n    ' + doc.replace(/\n/g, ' '), w.word)
    md = it ? itemToMd(it) + '\n\n---' : doc && docToMd(doc) + '\n\n---'
  } else if (kind === 'variable' && !doc && (/^\s+$/.test(before) || /\bself\.$/.test(before))) {     // 类的字段：类文档里写了就带上
    const it = paramOf(docAround(lines, at, 'class'), w.word)
    if (it) md = itemToMd(it) + '\n\n---'
  } else if (kind === 'constant') {                                // 常量：后面跟上它的值
    const d = await definition(model, pos), m = d && monaco.editor.getModel(uriOf(model.uri.authority, d.path))
    const v = m && /^[^=]*?[^=!<>]=(?!=)\s*(.+?)\s*(?:#[^'"]*)?$/.exec(m.getLineContent(d.r[0] + 1))?.[1]
    const lit = /: Literal\[(.+)\]$/.exec(code)?.[1]
    const val = v || (lit && !lit.includes(', ') ? lit : '')
    if (val) sig += ' = ' + val.replace(/^'([^'"\\]*)'$/, '"$1"')
  } else if (doc) md = '---\n\n' + docToMd(doc)
  return { range: new monaco.Range(pos.lineNumber, w.startColumn, pos.lineNumber, w.endColumn), contents: [{ value: '```pysig\n' + sig + '\n```\n\n' + md, supportHtml: true }] }
}

function showDiag(alias: string, d: Doc) {
  const left = d.typed + 700 - Date.now()                      // 正在打字：半截代码的报错先不标，停手再说
  if (left > 0) { window.setTimeout(() => { if (d.diag && !d.model.isDisposed()) showDiag(alias, d) }, left + 20); return }
  const items = d.diag || []
  d.diag = undefined
  monaco.editor.setModelMarkers(d.model, 'py', items.map((x: any) => {
    const g = range(x.r)
    return { startLineNumber: g.startLineNumber, startColumn: g.startColumn, endLineNumber: g.endLineNumber, endColumn: g.endColumn, message: x.m, code: x.c || undefined, severity: x.s === 1 ? monaco.MarkerSeverity.Error : x.s === 2 ? monaco.MarkerSeverity.Warning : monaco.MarkerSeverity.Hint, tags: x.t }
  }))
}

const K = monaco.languages.CompletionItemKind
// LSP 的种类编号 → Monaco 的
const KIND = [K.Text, K.Text, K.Method, K.Function, K.Constructor, K.Field, K.Variable, K.Class, K.Interface, K.Module, K.Property, K.Unit, K.Value, K.Enum, K.Keyword, K.Snippet, K.Color, K.File, K.Reference, K.Folder, K.EnumMember, K.Constant, K.Struct, K.Event, K.Operator, K.TypeParameter]
const editsOf = (e?: { r: R4; t: string }[]) => e?.map((x) => ({ range: range(x.r), text: x.t }))

// 找引用的预览要用到还没打开的文件：临时读进来，下次再找时换掉
const temps = new Map<string, M>()
/** 要正式打开这个文件了：先把临时的那份让出来 */
export function dropTemp(alias: string, path: string) { const k = uriOf(alias, path).toString(), m = temps.get(k); if (m) { temps.delete(k); m.dispose() } }
async function borrow(alias: string, paths: string[]) {
  const need = new Set(paths.map((p) => uriOf(alias, p).toString()))
  for (const [k, m] of temps) if (!need.has(k)) { temps.delete(k); m.dispose() }
  await Promise.all(paths.filter((p) => !monaco.editor.getModel(uriOf(alias, p))).slice(0, 60).map((p) => lend(alias, p)))
}
async function lend(alias: string, p: string) {
  const r = await readRemote(alias, p).catch(() => null), u = uriOf(alias, p)
  if (r?.ok && typeof r.text === 'string' && !monaco.editor.getModel(u)) temps.set(u.toString(), monaco.editor.createModel(r.text, 'python', u))
}

/** 按住 Ctrl 悬停时，Monaco 要先拿到目标文件才画下划线、出代码预览；没打开过的文件它直接报 Model not found。这里临时读进来 */
function lendModels() {
  const svc: any = StandaloneServices.get(ITextModelService as any), orig = svc.createModelReference.bind(svc)
  svc.createModelReference = async (uri: monaco.Uri) => {
    if (uri.scheme === 'remote' && !monaco.editor.getModel(uri)) {
      const old = [...temps].filter(([, m]) => !m.isAttachedToEditor())
      for (const [k, m] of old.slice(0, Math.max(0, temps.size - 30))) { temps.delete(k); m.dispose() }
      await lend(uri.authority, uri.path)
    }
    // 读不到（没权限、太大、连不上）：给一个空的，它就不画下划线，不当成出错
    return monaco.editor.getModel(uri) || uri.scheme !== 'remote' ? orig(uri) : { object: null, dispose() { /* */ } }
  }
}

// 语义着色的分类（后端已经换算好，顺序和 pyls.py 的 SEM 对应），颜色在 code-theme.ts
const SEM = ['pyclass', 'pyfunc', 'pyvar', 'pyconst', 'pyplain']
/** 没定义的名字分析器不给颜色，分词那层却按变量染了蓝：补一个“普通文字”，和 VSCode 一样是白的 */
function plain(d: Uint32Array, undef: R4[] = []) {
  if (!undef.length) return d
  const all: number[][] = []
  for (let i = 0, line = 0, col = 0; i + 4 < d.length; i += 5) {
    line += d[i]; col = d[i] ? d[i + 1] : col + d[i + 1]
    all.push([line, col, d[i + 2], d[i + 3]])
  }
  for (const r of undef) if (r[0] === r[2] && !all.some((t) => t[0] === r[0] && t[1] === r[1])) all.push([r[0], r[1], r[3] - r[1], 4])
  all.sort((a, b) => a[0] - b[0] || a[1] - b[1])
  return Uint32Array.from(all.flatMap((t, i) => { const p = all[i - 1] || [0, 0]; return [t[0] - p[0], t[0] === p[0] ? t[1] - p[1] : t[1], t[2], t[3], 0] }))
}
/** 和 Pylance 有出入的几处按名字和上下文改过来：f(callback=…) 的参数名、x = lambda 的变量不算函数；只读属性只有全大写的才算常量 */
function tidy(model: M, d: number[]) {
  let line = 0, col = 0
  const vars = new Set<string>()                               // fn = lambda …：后面用到 fn 也按变量
  for (let i = 0; i + 4 < d.length; i += 5) {
    line += d[i]; col = d[i] ? d[i + 1] : col + d[i + 1]
    if (d[i + 3] === 2 || d[i + 3] === 3 || line >= model.getLineCount()) continue
    const s = model.getLineContent(line + 1), end = col + d[i + 2]
    const name = s.slice(col, end)
    if (d[i + 3] === 4) d[i + 3] = /^[A-Z][A-Z0-9_]*$/.test(name) ? 3 : 2
    else if (d[i + 3] === 0) { if (name === '__class__') d[i + 3] = 2 }
    else if (/^\s*=(?!=)/.test(s.slice(end))) { d[i + 3] = 2; if (!s.slice(0, col).trim()) vars.add(name) }
    else if (s[col - 1] !== '.' && vars.has(name)) d[i + 3] = 2
  }
  return Uint32Array.from(d)
}
const semChanged = new monaco.Emitter<void>()          // 分析起来了、换了环境：叫编辑器重新要一次颜色

let installed = false
export function installPyls() {
  if (installed) return
  installed = true
  lendModels()
  on('py:diag', (e: any) => { const h = hosts.get(e.alias), d = h?.docs.get(e.path); if (h && d && h.sid === e.sid) {
    d.diag = e.items; showDiag(e.alias, d)
    const undef = (e.items as any[]).filter((x) => x.c === 'reportUndefinedVariable').map((x) => x.r as R4)
    const lost = JSON.stringify((e.items as any[]).filter((x) => x.c === 'reportMissingImports').map((x) => x.r))     // 装上 / 卸掉包以后，颜色也要重新要
    if (JSON.stringify(undef) !== JSON.stringify(d.undef || []) || lost !== (d.lost || '[]')) { d.undef = undef; d.lost = lost; semChanged.fire() }
  } })
  on('py:down', (e: any) => {
    const h = hosts.get(e.alias)
    if (!h || h.sid !== e.sid) return
    h.sid = 0
    h.docs.forEach((d) => { d.sent = false; d.q = [] })
    h.downs = [...h.downs.filter((t) => Date.now() - t < 60_000), Date.now()]
    if (h.downs.length >= 3) h.offUntil = Date.now() + 300_000   // 一分钟里倒了三次（多半内存不够），先歇着
  })
  for (const ev of ['env:changed', 'py:ready']) on(ev, (e: any) => { const h = hosts.get(e.alias), d = h && [...h.docs.values()][0]; if (h && d) { h.offUntil = 0; window.setTimeout(() => void ensure(h, d.path), 300) } })

  monaco.languages.registerCompletionItemProvider('python', {
    triggerCharacters: ['.'],
    async provideCompletionItems(model, pos, _ctx, token) {
      const r = await ask(model, 'textDocument/completion', { position: posOf(pos), context: { triggerKind: 1 } }, 1500).catch(() => null)
      if (!r || token.isCancellationRequested) return null
      const w = model.getWordUntilPosition(pos), g = new monaco.Range(pos.lineNumber, w.startColumn, pos.lineNumber, w.endColumn)
      return {
        incomplete: !!r.more,
        suggestions: r.r.map((x: any, i: number) => ({
          label: x.d ? { label: x.l, description: x.d } : x.l, kind: KIND[x.k] ?? K.Text, sortText: x.s, insertText: x.t || x.l, range: g, additionalTextEdits: editsOf(x.e), _i: i, _m: model,
        })),
      }
    },
    async resolveCompletionItem(item: any) {
      const h = hosts.get(item._m.uri.authority)
      const r = h?.sid ? await api.ssh_py_ask(h.alias, h.sid, 'completionItem/resolve', { i: item._i, l: typeof item.label === 'string' ? item.label : item.label.label }).catch(() => null) : null
      return r?.ok ? { ...item, detail: r.r.detail || undefined, documentation: r.r.doc || undefined, additionalTextEdits: item.additionalTextEdits || editsOf(r.r.edits) } : item
    },
  })
  monaco.languages.registerDocumentSemanticTokensProvider('python', {
    onDidChange: semChanged.event,
    getLegend: () => ({ tokenTypes: SEM, tokenModifiers: [] }),
    releaseDocumentSemanticTokens() { /* 没有要释放的 */ },
    async provideDocumentSemanticTokens(model) {
      const r = await ask(model, 'textDocument/semanticTokens/full', {}, 6000).catch(() => null)
      if (model.isDisposed()) return null
      if (r) return { data: plain(tidy(model, r.r || []), hosts.get(model.uri.authority)?.docs.get(model.uri.path)?.undef) }
      // 分析在跑，只是这次被更新的请求顶掉了：抛 busy，编辑器会留着原来的颜色等下一次；返回空会把颜色清掉、闪一下
      if (hosts.get(model.uri.authority)?.sid) throw new Error('busy')
      return null
    },
  })
  monaco.languages.registerHoverProvider('python', { provideHover: (model, pos) => hover(model, pos).catch(() => null) })
  monaco.languages.registerReferenceProvider('python', {
    async provideReferences(model, pos, ctx) {
      const r = await ask(model, 'textDocument/references', { position: posOf(pos), context: ctx }).catch(() => null)
      const all = (r?.r || []) as Loc[], alias = model.uri.authority
      await borrow(alias, [...new Set(all.map((x) => x.path))])
      return all.map((x) => ({ uri: uriOf(alias, x.path), range: range(x.r) })).filter((x) => monaco.editor.getModel(x.uri))
    },
  })
  // 找引用弹出来的小预览只看不改：里面的文件没有真的打开，改了也存不下来
  monaco.editor.onDidCreateEditor((e: any) => { if (e.getParentEditor) e.updateOptions({ readOnly: true, domReadOnly: true }) })
}
