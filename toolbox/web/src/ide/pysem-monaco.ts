// 把 pysem 的分析结果接到 Monaco：Ctrl+点击 / F12 跳到定义、鼠标悬停看签名和文档。
// 文件按需通过 SFTP 读（已经打开的标签优先用编辑器里的内容，包括没保存的改动）。
import { api } from '../bridge'
import { monaco } from './monaco'
import { type Info, type IO, type Loc, PyEngine, type SemType } from './pysem'

const engines = new Map<string, PyEngine>()
const openers = new Map<string, (path: string, line: number, col: number) => void>()

const uriOf = (alias: string, path: string) => monaco.Uri.parse(`remote://${alias}${path}`)

function engineOf(alias: string): PyEngine {
  let e = engines.get(alias)
  if (e) return e
  const io: IO = {
    read: async (path) => {
      const m = monaco.editor.getModel(uriOf(alias, path))
      if (m) return m.getValue()
      const r = await api.ssh_read_file(alias, path)
      return r?.ok ? (r.text as string) : null
    },
    ls: async (dir) => {
      const r = await api.ssh_ls(alias, dir)
      return r?.ok ? new Map<string, boolean>((r.entries as { name: string; dir: boolean }[]).map((x) => [x.name, !!x.dir])) : null
    },
    pyPaths: async () => {
      const r = await api.ssh_py_paths(alias)
      return (r?.paths as string[]) || []
    },
  }
  e = new PyEngine(io)
  engines.set(alias, e)
  return e
}

/** 每个编辑器面板注册自己的“打开文件并定位”函数；跳转到别的文件时由它接手 */
export function setJumpHandler(alias: string, fn: (path: string, line: number, col: number) => void) {
  openers.set(alias, fn)
  return () => { if (openers.get(alias) === fn) openers.delete(alias) }
}
export function forgetHost(alias: string) { engines.get(alias)?.clear() }

const rel = (p: string) => p.replace(/^.*\/(?:site|dist)-packages\//, '').replace(/^\/home\/[^/]+\//, '~/')
function markdown(i: Info, here: string): monaco.IMarkdownString {
  const parts = [`*${i.label}*\n\n\`\`\`python\n${i.code}\n\`\`\``]
  if (i.doc) parts.push(i.doc.replace(/\n/g, '  \n'))
  if (i.note) parts.push(`*${i.note}*`)
  if (i.where) {
    const p = i.where.path || here
    parts.push(`<span style="color:var(--vscode-descriptionForeground)">${rel(p)}:${i.where.line}</span>`)
  }
  return { value: parts.join('\n\n'), supportHtml: true }
}

// 语义着色：库名 / 类 / 函数 / 方法各一个类型，颜色在编辑器主题里定（editor-panel.tsx 的 majing-dark / majing-light）
const SEM_TYPES: SemType[] = ['namespace', 'class', 'function', 'method']
const SEM_LEGEND = { tokenTypes: SEM_TYPES as string[], tokenModifiers: ['defaultLibrary'] }

let installed = false
export function installPython() {
  if (installed) return
  installed = true
  const parse = (model: monaco.editor.ITextModel) => ({ alias: model.uri.authority, path: model.uri.path })

  monaco.languages.registerDefinitionProvider('python', {
    async provideDefinition(model, pos) {
      if (model.uri.scheme !== 'remote') return null
      const { alias, path } = parse(model)
      const r = await engineOf(alias).analyze(path, model.getValue(), pos.lineNumber, pos.column).catch(() => null)
      const d: Loc | null | undefined = r?.def
      if (!d) return null
      const p = d.path || path
      return [{ uri: uriOf(alias, p), range: new monaco.Range(d.line, d.col, d.line, d.endCol) }]
    },
  })
  monaco.languages.registerHoverProvider('python', {
    async provideHover(model, pos) {
      if (model.uri.scheme !== 'remote') return null
      const { alias, path } = parse(model)
      const r = await engineOf(alias).analyze(path, model.getValue(), pos.lineNumber, pos.column).catch(() => null)
      if (!r?.info) return null
      return { range: new monaco.Range(pos.lineNumber, r.word.start, pos.lineNumber, r.word.end), contents: [markdown(r.info, path)] }
    },
  })
  monaco.languages.registerDocumentSemanticTokensProvider('python', {
    getLegend: () => SEM_LEGEND,
    async provideDocumentSemanticTokens(model) {
      if (model.uri.scheme !== 'remote') return null
      const { alias, path } = parse(model)
      const toks = await engineOf(alias).semantic(path, model.getValue()).catch(() => [])
      const data: number[] = []
      let pl = 0, pc = 0
      for (const t of toks) {
        const dl = t.line - pl
        data.push(dl, dl === 0 ? t.col - pc : t.col, t.len, SEM_TYPES.indexOf(t.type), t.lib ? 1 : 0)
        pl = t.line; pc = t.col
      }
      return { data: new Uint32Array(data) }
    },
    releaseDocumentSemanticTokens() {},
  })
  // 跳到别的文件：交给编辑器面板（它负责开标签页、定位、记住来路）
  monaco.editor.registerEditorOpener({
    openCodeEditor(_source, resource, sel) {
      if (resource.scheme !== 'remote') return false
      const fn = openers.get(resource.authority)
      if (!fn) return false
      let line = 1, col = 1
      const s = sel as any
      if (s) { if ('startLineNumber' in s) { line = s.startLineNumber; col = s.startColumn } else { line = s.lineNumber; col = s.column } }
      fn(resource.path, line, col)
      return true
    },
  })
}
