// Ctrl+点击 / F12 跳到定义（用户要求去掉悬停提示和语义着色）：先问服务器上的分析（pyls.ts），没有或者没找到再用本机的 pysem。
// 文件按需通过 SFTP 读（已经打开的标签优先用编辑器里的内容，包括没保存的改动）。
import { api } from '../bridge'
import { getCached, isFresh, readRemote } from './file-cache'
import { monaco } from './monaco'
import { definition, installPyls } from './pyls'
import { type IO, type Loc, PyEngine } from './pysem'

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
      const c = getCached(alias, path)
      if (c && isFresh(alias, path)) return c.text
      const r = await readRemote(alias, path)
      if (r?.ok) return r.text as string
      if (r?.conn) throw new Error(r.error)               // 没连上，不等于没有这个文件
      return null
    },
    ls: async (dir) => {
      const r = await api.ssh_ls(alias, dir)
      if (r?.conn) throw new Error(r.error)
      return r?.ok ? new Map<string, boolean>((r.entries as { name: string; dir: boolean }[]).map((x) => [x.name, !!x.dir])) : null
    },
    find: async (roots, parts) => {
      const r = await api.ssh_find_module(alias, roots, parts)
      if (r?.conn) throw new Error(r.error)
      return r?.ok ? (r.path as string | null) : undefined
    },
    // 问一次解释器要等登录脚本跑完（几秒）：先用上次问到的，后台再问新的
    pyPaths: async () => {
      const k = 'py.paths.' + alias
      const ask = Promise.resolve(api.ssh_py_paths(alias)).then((r: any) => { const p = (r?.paths as string[]) || []; if (p.length) localStorage.setItem(k, JSON.stringify(p)); return p })
      try { const had = JSON.parse(localStorage.getItem(k) || '[]') as string[]; if (had.length) { ask.catch(() => { /* 下次再问 */ }); return had } } catch { /* 存坏了就等新的 */ }
      return ask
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
/** 打开 Python 文件时，后台先把它导入的模块找好、读好，Ctrl+点击时就不用等 */
export function warmPython(alias: string, path: string, text: string) { window.setTimeout(() => { void engineOf(alias).warm(path, text).catch(() => { /* 点的时候再找 */ }) }, 150) }
export function forgetHost(alias: string) { engines.get(alias)?.clear() }

let installed = false
export function installPython() {
  if (installed) return
  installed = true
  installPyls()
  const parse = (model: monaco.editor.ITextModel) => ({ alias: model.uri.authority, path: model.uri.path })

  monaco.languages.registerDefinitionProvider('python', {
    async provideDefinition(model, pos) {
      if (model.uri.scheme !== 'remote') return null
      const { alias, path } = parse(model)
      const s = await definition(model, pos)
      if (model.isDisposed()) return null
      if (s) return [{ uri: uriOf(alias, s.path), range: new monaco.Range(s.r[0] + 1, s.r[1] + 1, s.r[2] + 1, s.r[3] + 1) }]
      const r = await engineOf(alias).analyze(path, model.getValue(), pos.lineNumber, pos.column).catch(() => null)
      const d: Loc | null | undefined = r?.def
      if (!d) return null
      const p = d.path || path
      return [{ uri: uriOf(alias, p), range: new monaco.Range(d.line, d.col, d.line, d.endCol) }]
    },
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
