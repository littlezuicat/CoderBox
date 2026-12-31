// 编辑器：标签页 + Monaco。点开远程文件（经 SFTP 读），Ctrl+S 存回服务器；没保存的标签上有圆点。
import LayersOutlined from '@mui/icons-material/LayersOutlined'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import CodeRounded from '@mui/icons-material/CodeRounded'
import ArticleOutlined from '@mui/icons-material/ArticleOutlined'
import FileDownloadOutlined from '@mui/icons-material/FileDownloadOutlined'
import UnarchiveOutlined from '@mui/icons-material/UnarchiveOutlined'
import TableChartOutlined from '@mui/icons-material/TableChartOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import { elsewhere, inTerm, match, type ShortcutId, tip, useShortcuts } from '../shortcuts'
import { Delayed } from './delayed'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import { Alert, Box, Button, CircularProgress, IconButton, Tooltip, Typography } from '@mui/material'
import { lazy, memo, Suspense, useEffect, useRef, useState } from 'react'

import { api, emitLocal } from '../bridge'
import { getSetting, putSetting, useEvent } from '../hooks'
import { EASE } from '../components/motion'
import { Bubble } from '../components/bubble'
import { notify } from '../components/notice'
import { curEnv, EnvList, envLabel, loadEnv, useEnv } from './env'
import { TabStrip } from './tab-strip'
import { LOCAL } from '../pages/ssh/shared'
import { ARC } from './explorer'
import FileIcon from './file-icon'
import { langOf, monaco } from './monaco'
import { getPrefs, monacoOptions, monacoTheme, SAVE_DELAY } from './editor-prefs'
import { getCached, isCacheable, isFresh, putCached, readRemote } from './file-cache'
import { EDITOR_DARK } from './code-theme'
import './python-lang'
import { attachPython, dropTemp } from './pyls'
import { installPython, setJumpHandler, warmPython } from './pysem-monaco'
import { CsvView, freePreview, isCsv, isMarkdown, isNotebook, type Loaded, loadPreview, MdView, PreviewView, type PKind, previewKind } from './preview'
import { useWorkspaceZoom } from './workspace-zoom'

// 文本文件有 Monaco 模型；图片/PDF/表格没有模型，只有 pv；打开过程与打不开的报错也占一个标签，直接在编辑器中间展示
type F = {
  model?: any
  kind: 'text' | PKind | 'loading' | 'error' | 'lazy'      // lazy：上次开着的标签，点到它才真的去读
  pv?: Loaded
  enc: string
  saved: number
  view?: any
  saving?: boolean
  saveErr?: string
  saveAsk?: 'conflict' | 'unencodable'      // 保存被拦下来，等用户选：服务器上的文件被改过 / 原编码存不下新字符
  mtime?: number              // 上次读到或存下时，服务器上的修改时间
  rev?: string                // 打开（或上次保存）时的版本号，保存时拿去和服务器上的核对
  error?: string
  why?: string                // 打不开的原因：big 太大、bin 不是文本、view 预览不了（都还能下载）；空 = 没读到
  gone?: boolean              // 服务器上已经没有这个文件了
  loadId?: number
  timer?: number
  applying?: boolean          // 正在把服务器上的新内容套进编辑器（这时的“修改”不是用户改的，不要触发自动保存）
}
const NotebookView = lazy(() => import('./notebook-view'))
const hasView = (p: string) => isMarkdown(p) || isCsv(p) || isNotebook(p)      // 是文本，但默认看渲染后的样子
installPython()          // Python 的 Ctrl+点击跳转、补全、找引用、标错
export type OpenReq = { path: string; n: number; line?: number; col?: number; len?: number } | null       // line/col 从 1 起；len = 打开后选中多长

const base = (p: string) => p.split('/').pop() || p

const EDITOR_KEYS: ShortcutId[] = ['run', 'save', 'closeTab', 'nextTab', 'prevTab', 'back', 'forward']

const EditorPanel = memo(function EditorPanel({ alias, req, visible, connected, dark, compact = false, onStatus, dockOpen = true, onOpenDock, onRun }: { alias: string; req: OpenReq; visible: boolean; connected: boolean; dark: boolean; compact?: boolean; onStatus?: (s: string) => void; dockOpen?: boolean; onOpenDock?: () => void; onRun?: (line: string) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const ed = useRef<any>(null)
  const files = useRef<Map<string, F>>(new Map())
  const curRef = useRef('')
  const mdSrcRef = useRef<Set<string>>(new Set())
  const [tabs, setTabs] = useState<{ path: string; dirty: boolean }[]>([])
  const [cur, setCur] = useState('')
  const [, setVer] = useState(0)
  const loadSeq = useRef(0)
  const gotoRef = useRef<Map<string, { line: number; col: number; len?: number }>>(new Map())       // 跳转过来、等文件打开后要定位的位置
  const navBack = useRef<{ path: string; line: number; col: number }[]>([])         // Alt+← 回到的位置
  const navFwd = useRef<{ path: string; line: number; col: number }[]>([])
  const [pos, setPos] = useState('')
  const [meta, setMeta] = useState('')
  const [mdSrc, setMdSrc] = useState<Set<string>>(new Set())      // Markdown 默认看渲染结果；进了这个集合的文件显示源码
  const zoom = compact ? 1 : useWorkspaceZoom()
  const zoomRef = useRef(zoom); zoomRef.current = zoom
  const tabsRef = useRef(tabs); tabsRef.current = tabs
  curRef.current = cur
  mdSrcRef.current = mdSrc

  const bump = () => setVer((v) => v + 1)
  const syncTabs = () => setTabs((t) => t.map((x) => { const f = files.current.get(x.path); return { ...x, dirty: !!f?.model && f.model.getAlternativeVersionId() !== f.saved } }))
  const say = (s: string) => { onStatus?.(s) }

  const show = (path: string) => {
    const e = ed.current; if (!e) return
    if (files.current.get(path)?.kind === 'lazy') { openFile(path); return }
    const old = files.current.get(curRef.current); if (old?.model) old.view = e.saveViewState()
    const f = files.current.get(path); if (!f) return
    setMeta(''); setPos('')
    if (f.model) {
      e.setModel(f.model)
      if (f.view) e.restoreViewState(f.view)
      const p = e.getPosition()
      if (p) setPos(`行 ${p.lineNumber}，列 ${p.column}`)
    } else {
      e.setModel(null)
    }
    curRef.current = path
    setCur(path)
    const g = gotoRef.current.get(path)
    if (g && f.model) {
      gotoRef.current.delete(path)
      const p = { lineNumber: Math.min(g.line, f.model.getLineCount()), column: g.col }
      if (g.len) e.setSelection({ startLineNumber: p.lineNumber, startColumn: p.column, endLineNumber: p.lineNumber, endColumn: p.column + g.len }); else e.setPosition(p)
      e.revealPositionInCenter(p)
      setTimeout(() => e.focus(), 40)          // 跳转过来就是要看/改这里；等编辑区显示出来再给焦点（还藏着时 focus 无效）
    }
    if (f.model && !(hasView(path) && !mdSrcRef.current.has(path))) e.focus()
  }
  // 保存某个文件。改完停一会儿自动保存（SSH 主机上的文件不弹“没保存”确认），Ctrl+S 立刻保存
  // force：用户已经选了“仍然覆盖”，不再核对版本
  const saveFile = async (path: string, force = false): Promise<boolean> => {
    const f = files.current.get(path)
    if (!f || !f.model) return true
    window.clearTimeout(f.timer)
    if (f.saving) return false
    const ver = f.model.getAlternativeVersionId()
    if (ver === f.saved && !force) return true
    f.saving = true; f.saveErr = ''; f.saveAsk = undefined; bump(); say('正在保存…')
    let r: any
    const text = f.model.getValue()
    try { r = await api.ssh_write_file(alias, path, text, f.enc, force ? '' : f.rev || '') } catch (e) { r = { ok: false, error: String(e) } }
    f.saving = false
    if (!r.ok) { f.saveErr = r.error || '保存失败'; f.saveAsk = r.conflict ? 'conflict' : r.unencodable ? 'unencodable' : undefined; if (r.why === 'gone') f.gone = true; bump(); say(f.saveErr!); return false }
    f.saved = ver; f.saveErr = ''; f.gone = false; f.rev = r.rev; f.mtime = r.mtime; syncTabs(); bump(); say(`已保存 ${base(path)}`)
    if (isCacheable(base(path))) putCached(alias, path, { text, enc: f.enc, size: text.length, mtime: r.mtime ?? 0, rev: r.rev })
    if (files.current.get(path) === f && f.model.getAlternativeVersionId() !== f.saved) { f.timer = window.setTimeout(() => saveFile(path), 600) }      // 保存的过程中又改了
    return true
  }
  // 冲突时放弃自己的修改，换成服务器上的内容（Ctrl+Z 还能找回自己改的）
  const takeRemote = async (path: string) => {
    const f = files.current.get(path); if (!f?.model) return
    const r: any = await api.ssh_read_file(alias, path).catch((e: any) => ({ ok: false, error: String(e) }))
    if (files.current.get(path) !== f) return
    if (!r?.ok) { f.saveErr = r?.error || '读取失败'; bump(); return }
    f.applying = true; f.model.pushEditOperations([], [{ range: f.model.getFullModelRange(), text: r.text }], () => null); f.applying = false
    f.saved = f.model.getAlternativeVersionId(); f.enc = r.encoding || f.enc; f.rev = r.rev; f.mtime = r.mtime; f.saveErr = ''; f.saveAsk = undefined
    if (isCacheable(base(path))) putCached(alias, path, { text: r.text, enc: f.enc, size: r.size ?? r.text.length, mtime: r.mtime ?? 0, rev: r.rev })
    syncTabs(); bump()
  }
  // 重读服务器上的内容；内容变了而且用户没改过，就换成新的（光标、滚动位置保留）。
  // 期间用户改过、存过的：保留打开时的版本号，真有冲突会在保存时拦下来
  const recheck = async (path: string) => {
    const f = files.current.get(path), rev = f?.rev
    const r: any = await readRemote(alias, path).catch(() => null)          // 没读到就继续用手上的
    const same = () => files.current.get(path) === f && f?.model && f.rev === rev && !f.saving && f.model.getAlternativeVersionId() === f.saved
    if (f && files.current.get(path) === f && (r?.ok || r?.why === 'gone') && !!f.gone !== !r.ok) { f.gone = !r.ok; bump() }
    if (!r?.ok || typeof r.text !== 'string' || !f || !same()) return
    f.rev = r.rev; f.mtime = r.mtime
    if (r.text === f.model.getValue()) return
    const isCur = curRef.current === path
    const view = isCur ? ed.current?.saveViewState() : f.view
    f.applying = true; f.model.setValue(r.text); f.applying = false
    f.saved = f.model.getAlternativeVersionId(); f.enc = r.encoding || f.enc; syncTabs()
    if (isCur && view) ed.current?.restoreViewState(view); else f.view = view
  }
  // 盯着开着的文件：服务器上变了（训练脚本改写、别处编辑）就跟着更新；自己存的那次不算
  useEvent('fs:chg', (d: any) => {
    if (d?.alias !== alias) return
    for (const [path, mtime, size] of (d.files || []) as [string, number, number][]) {
      const f = files.current.get(path)
      if (!f || f.saving) continue
      if (size === -1) { if (!f.gone) { f.gone = true; bump() } continue }
      if (f.gone) {                                        // 又有了
        f.gone = false; bump()
        if (f.kind === 'error') { if (curRef.current === path) openFile(path, true); else f.kind = 'lazy'; continue }
      }
      if (f.model) { if (f.mtime !== mtime && f.model.getAlternativeVersionId() === f.saved) void recheck(path) }
      else if (f.kind === 'image') void loadPreview(alias, path, 'image').then((r) => {
        if (files.current.get(path) !== f || !('pv' in r)) { if ('pv' in r) freePreview(r.pv); return }
        const old = f.pv; f.pv = r.pv; bump(); window.setTimeout(() => freePreview(old), 1000)
      }).catch(() => {})
    }
  })
  const live = (p: string) => { const f = files.current.get(p); return !!f?.model || f?.kind === 'image' }
  const eyes = visible && connected ? [...tabs.filter((t) => live(t.path)), ...tabs.filter((t) => !live(t.path))].map((t) => t.path).join('\n') : ''      // 开着内容的排前面（盯的个数有上限）；没点开过的也盯，删掉了要划掉
  useEffect(() => {
    if (!eyes) return
    const go = () => { if (!document.hidden) void api.ssh_watch(alias, null, eyes.split('\n')).catch(() => {}) }
    go()
    const t = window.setInterval(go, 20000)
    return () => clearInterval(t)
  }, [alias, eyes])
  useEffect(() => { if (!eyes) return; return () => { void api.ssh_watch(alias, null, []).catch(() => {}) } }, [alias, !eyes])
  const toUtf8 = (path: string) => { const f = files.current.get(path); if (f) { f.enc = 'utf-8'; saveFile(path) } }
  // 等用户选怎么处理冲突时，自动保存先停下，不然每敲几个字就又弹一次
  const autoSave = (path: string) => { const f = files.current.get(path); if (!f || f.saveAsk) return; window.clearTimeout(f.timer); const p = getPrefs(); if (!p.autoSave) return; f.timer = window.setTimeout(() => saveFile(path), SAVE_DELAY * 1000) }
  const save = () => saveFile(curRef.current)
  // 运行 Python：先存盘，再问后端要命令（用哪个解释器、在哪个目录跑），送进下面的终端
  const [running, setRunning] = useState(false)
  const [envAnchor, setEnvAnchor] = useState<HTMLElement | null>(null)
  const run = async (path: string) => {
    if (running || !onRun) return
    setRunning(true)
    try {
      for (let i = 0; i < 300 && files.current.get(path)?.saving; i++) await new Promise((r) => setTimeout(r, 50))
      if (!(await saveFile(path))) return                // 没存上：编辑器里已经有报错
      const r = await api.ssh_run_line(alias, path)
      if (r.ok) onRun(r.line); else notify(r.error || '运行不了')
    } catch (e) { notify(String(e)) } finally { setRunning(false) }
  }
  const saveRef = useRef(save); saveRef.current = save
  // 快捷键。不能用 e.addCommand：standalone Monaco 里命令是所有编辑器共用的，开过几台主机就有几个编辑器，会落到别的主机头上。
  // 挂在窗口上、只有眼前这个工作区接：焦点在文件树、终端里（只有“运行”）也能用
  const cmd = useRef<(id: ShortcutId) => void>(() => {})
  useShortcuts()
  useEffect(() => {
    if (!visible) return
    const h = (ev: KeyboardEvent) => {
      const id = match(ev)
      if (!id || !EDITOR_KEYS.includes(id) || elsewhere(ev) || (inTerm(ev) && id !== 'run')) return
      ev.preventDefault(); ev.stopPropagation()
      if (!ev.repeat || !['run', 'save', 'closeTab'].includes(id)) cmd.current(id)
    }
    window.addEventListener('keydown', h, true)
    return () => window.removeEventListener('keydown', h, true)
  }, [visible])

  const close = async (path: string) => {
    const f = files.current.get(path); if (!f) return
    if (f.model && f.model.getAlternativeVersionId() !== f.saved) {
      if (getPrefs().autoSave || window.confirm(`${base(path)} 有没保存的修改，要保存吗？（确定 = 保存，取消 = 不保存）`)) {
        const ok = await saveFile(path)               // 先保存；保存不了才问一句
        if (!ok && !window.confirm(`${base(path)} 保存失败，确定不保存直接关闭吗？`)) return
      }
    }
    window.clearTimeout(f.timer)
    const order = tabsRef.current.map((t) => t.path), i = order.indexOf(path)
    files.current.delete(path); f.model?.dispose(); freePreview(f.pv)
    const rest = order.filter((p) => p !== path)
    tabsRef.current = tabsRef.current.filter((x) => x.path !== path); setTabs((t) => t.filter((x) => x.path !== path))
    if (curRef.current === path) { if (rest.length) show(rest[Math.min(i, rest.length - 1)]); else { ed.current?.setModel(null); curRef.current = ''; setCur('') } }
  }
  const closeAll = async (paths: string[]) => {
    const keep = tabsRef.current.find((t) => !paths.includes(t.path))
    if (keep && paths.includes(curRef.current) && paths.length > 1) show(keep.path)      // 关一批时先切到留下的那个，免得挨个闪一遍
    for (const p of paths) await close(p)
  }

  const scaledMonaco = (p: ReturnType<typeof getPrefs>, z: number) => {
    const baseOpts = monacoOptions(p, compact)
    const fs = Math.max(9, Math.round(baseOpts.fontSize * z))
    return { ...baseOpts, fontSize: fs, lineHeight: Math.round(fs * 1.6) }
  }
  useEffect(() => {
    const e = monaco.editor.create(box.current!, {
      theme: monacoTheme(dark), automaticLayout: true, 'semanticHighlighting.enabled': true, ...scaledMonaco(getPrefs(compact), zoomRef.current),
      scrollBeyondLastLine: false, padding: { top: compact ? 12 : 6 },
    })
    ed.current = e
    // 恢复上次开着的标签：当前那个马上打开，其余的点到再读
    if (!compact) {
      const last = getSetting('ide.tabs.' + alias, null) as { paths?: string[]; cur?: string } | null
      const paths = (last?.paths || []).filter((p) => typeof p === 'string' && !files.current.has(p))
      for (const p of paths) files.current.set(p, { kind: 'lazy', enc: '', saved: 0 })
      if (paths.length) { setTabs((t) => [...t, ...paths.filter((p) => !t.some((x) => x.path === p)).map((path) => ({ path, dirty: false }))]); if (last?.cur && !req) openFile(last.cur) }
    }
    e.onDidChangeCursorPosition((ev: any) => setPos(`行 ${ev.position.lineNumber}，列 ${ev.position.column}`))
    return () => { e.dispose(); files.current.forEach((f) => { f.model?.dispose(); freePreview(f.pv) }); files.current.clear() }
  }, [])
  // 设置里改了编辑器选项（字体、字号、主题…）或按 Cmd+/- 缩放工作区：已经打开的编辑器立刻刷新并重新 layout
  const applyPrefs = () => {
    const p = getPrefs(compact)
    ed.current?.updateOptions(scaledMonaco(p, zoomRef.current))
    monaco.editor.setTheme(monacoTheme(dark))
    ed.current?.layout()
  }
  useEvent('editor:prefs', applyPrefs)
  useEffect(applyPrefs, [dark, zoom])

  const openFile = (path: string, retry = false) => {
    const existing = files.current.get(path)
    if (existing && !retry && existing.kind !== 'error' && existing.kind !== 'lazy') { show(path); return }
    const lid = ++loadSeq.current
    files.current.set(path, { kind: 'loading', enc: '', saved: 0, loadId: lid, gone: existing?.gone })
    setTabs((t) => (t.some((x) => x.path === path) ? t : [...t, { path, dirty: false }]))
    show(path); bump(); say(`正在打开 ${base(path)}…`)
    const pk = previewKind(path)
    if (pk) {                                           // 图片 / PDF / 表格：按字节读回来预览
      loadPreview(alias, path, pk).then((r) => {
        const curEntry = files.current.get(path)
        if (!curEntry || curEntry.loadId !== lid) { if ('pv' in r) freePreview(r.pv); return }
        if ('error' in r) {
          files.current.set(path, { kind: 'error', error: r.error || '打不开这个文件', why: r.why, gone: r.why === 'gone', enc: '', saved: 0, loadId: lid })
          bump(); say(r.error || '打不开')
          return
        }
        files.current.set(path, { kind: pk, pv: r.pv, enc: '', saved: 0, loadId: lid })
        if (curRef.current === path) show(path)
        bump(); say(base(path))
      }).catch((err) => {
        const curEntry = files.current.get(path)
        if (!curEntry || curEntry.loadId !== lid) return
        const msg = String(err || '读取失败')
        files.current.set(path, { kind: 'error', error: msg, enc: '', saved: 0, loadId: lid })
        bump(); say(msg)
      })
      return
    }
    const build = (text: string, encoding: string, rev?: string, mtime?: number) => {
      dropTemp(alias, path)
      const model = monaco.editor.createModel(text, langOf(path), monaco.Uri.parse(`remote://${alias}${path}`))
      model.updateOptions({ tabSize: 4 })
      const f: F = { model, kind: 'text', enc: encoding, saved: model.getAlternativeVersionId(), loadId: lid, rev, mtime }
      model.onDidChangeContent(() => { if (files.current.get(path)?.applying) return; syncTabs(); autoSave(path) })
      files.current.set(path, f)
      if (curRef.current === path) show(path)
      bump(); say(`${base(path)} · ${encoding}`)
      if (langOf(path) === 'python') { warmPython(alias, path, text); attachPython(alias, path, model) }
    }
    const cacheable = isCacheable(base(path))
    const cached = cacheable ? getCached(alias, path) : undefined
    if (cached) {
      // 小文件有缓存：先用缓存秒开，再悄悄读一遍服务器上的最新内容；内容变了而且用户还没改过，就换成新的（光标、滚动位置保留）
      build(cached.text, cached.enc, cached.rev, cached.mtime)
      if (existing?.gone) { files.current.get(path)!.gone = true; bump() }
      if (isFresh(alias, path)) return
      void recheck(path)
      return
    }
    readRemote(alias, path).then((r: any) => {
      const curEntry = files.current.get(path)
      if (!curEntry || curEntry.loadId !== lid) return
      if (!r?.ok) {
        const msg = r?.error || '打不开这个文件'
        files.current.set(path, { kind: 'error', error: msg, why: r?.why, gone: r?.why === 'gone', enc: '', saved: 0, loadId: lid })
        bump(); say(msg)
        return
      }
      build(r.text, r.encoding, r.rev, r.mtime)
    }).catch((err: any) => {
      const curEntry = files.current.get(path)
      if (!curEntry || curEntry.loadId !== lid) return
      const msg = String(err || '读取失败')
      files.current.set(path, { kind: 'error', error: msg, enc: '', saved: 0, loadId: lid })
      bump(); say(msg)
    })
  }

  // 代码跳转（Ctrl+点击 / F12）：记下来路，打开目标文件并定位；Alt+← / Alt+→ 前后走
  const here = () => { const p = ed.current?.getPosition(); return { path: curRef.current, line: p?.lineNumber || 1, col: p?.column || 1 } }
  const jumpTo = (path: string, line: number, col: number, record = true, len?: number) => {
    if (record && curRef.current) { navBack.current.push(here()); navFwd.current = [] }
    gotoRef.current.set(path, { line, col, len })
    const f = files.current.get(path)
    if (f?.model) show(path); else openFile(path)
  }
  const jumpRef = useRef(jumpTo); jumpRef.current = jumpTo
  useEffect(() => setJumpHandler(alias, (p, l, c) => jumpRef.current(p, l, c)), [alias])
  const navStep = (back: boolean) => {
    const from = back ? navBack.current : navFwd.current
    const to = from.pop(); if (!to) return
    ;(back ? navFwd.current : navBack.current).push(here())
    jumpTo(to.path, to.line, to.col, false)
  }
  const navRef = useRef(navStep); navRef.current = navStep

  // 外面（文件树）要求打开某个文件
  useEffect(() => {
    if (!req) return
    if (!req.line) { openFile(req.path); return }
    if (hasView(req.path)) { mdSrcRef.current = new Set(mdSrcRef.current).add(req.path); setMdSrc(mdSrcRef.current) }      // 要定位到某一行，就得看源码
    jumpTo(req.path, req.line, req.col || 1, true, req.len)
  }, [req])
  // 记住开着哪些标签（下次启动恢复）
  useEffect(() => {
    if (compact) return
    const t = window.setTimeout(() => putSetting('ide.tabs.' + alias, { paths: tabs.map((x) => x.path).slice(-20), cur }), 800)
    return () => window.clearTimeout(t)
  }, [tabs.map((x) => x.path).join('\n'), cur])

  useEffect(() => { if (visible) setTimeout(() => ed.current?.layout(), 30) }, [visible])
  const f = files.current.get(cur)
  const md = !!f?.model && isMarkdown(cur)
  const csv = !!f?.model && isCsv(cur)
  const nb = !!f?.model && isNotebook(cur)
  const rich = md || csv || nb
  const mdPreview = md && !mdSrc.has(cur)
  const csvPreview = csv && !mdSrc.has(cur)
  const nbPreview = nb && !mdSrc.has(cur)
  const richPreview = mdPreview || csvPreview || nbPreview
  const textShown = !!f?.model && !richPreview
  const py = !!onRun && !!f?.model && langOf(cur) === 'python'
  const env = useEnv(alias, connected && visible)
  cmd.current = (id) => {
    const path = curRef.current
    if (id === 'back' || id === 'forward') { navRef.current(id === 'back'); return }
    if (!path) return
    if (id === 'save') saveRef.current()
    else if (id === 'closeTab') void closeAll([path])
    else if (id === 'run') { if (py) void run(path); else if (onRun) notify('只能运行 Python 文件') }
    else {
      const order = tabsRef.current.map((t) => t.path), n = order.length
      if (n > 1) { show(order[(order.indexOf(path) + (id === 'nextTab' ? 1 : n - 1)) % n]); window.setTimeout(() => ed.current?.focus(), 30) }
    }
  }
  const toggleRich = () => { setMdSrc((s) => { const n = new Set(s); n.has(cur) ? n.delete(cur) : n.add(cur); return n }); setTimeout(() => { ed.current?.layout(); ed.current?.focus() }, 30) }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <Box className="lg-tab-bar" sx={{ display: 'flex', flex: '0 0 36px', zoom, minWidth: 0, bgcolor: 'background.default', borderBottom: 1, borderColor: 'divider' }}>
        <TabStrip local={alias === LOCAL} tabs={tabs.map((t) => ({ ...t, gone: files.current.get(t.path)?.gone }))} cur={cur} dark={dark} onShow={show} onClose={(ps) => void closeAll(ps)} onOrder={(ps) => setTabs((t) => [...t].sort((a, b) => ps.indexOf(a.path) - ps.indexOf(b.path)))} />
        {py && (
          <Box sx={{ flexShrink: 0, display: 'flex', alignItems: 'center', px: 0.6, bgcolor: 'background.default' }}>
            <Tooltip title={running ? '' : tip('运行', 'run')}><span><IconButton size="small" aria-label="运行" disabled={running} onClick={() => void run(cur)} sx={{ width: 28, height: 28, color: 'success.main' }}>
              {running ? <CircularProgress size={15} color="inherit" /> : <PlayArrowRounded sx={{ fontSize: 22 }} />}
            </IconButton></span></Tooltip>
          </Box>
        )}
        {rich && (
          <Box onClick={toggleRich} sx={{ display: 'flex', alignItems: 'center', gap: 0.5, px: 1.2, cursor: 'pointer', fontSize: 12.5, color: 'text.secondary', flexShrink: 0, '&:hover': { color: 'text.primary', bgcolor: 'action.hover' } }}>
            {richPreview ? <CodeRounded sx={{ fontSize: 16 }} /> : csv ? <TableChartOutlined sx={{ fontSize: 16 }} /> : <VisibilityRounded sx={{ fontSize: 16 }} />}{richPreview ? '源码' : (csv ? '表格' : nb ? '笔记本' : '预览')}
          </Box>
        )}
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : cur ? EDITOR_DARK : 'transparent') }}>
        <div ref={box} style={{ position: 'absolute', inset: 0, visibility: textShown ? 'visible' : 'hidden' }} />
        {mdPreview && <Box sx={{ position: 'absolute', inset: 0, zoom }}><MdView key={cur} alias={alias} path={cur} text={f!.model.getValue()} dark={dark} /></Box>}
        {csvPreview && <Box sx={{ position: 'absolute', inset: 0, zoom }}><CsvView key={cur} text={f!.model.getValue()} path={cur} dark={dark} onMeta={setMeta} /></Box>}
        {nbPreview && <Box sx={{ position: 'absolute', inset: 0, zoom }}><Suspense fallback={null}><NotebookView key={cur} text={f!.model.getValue()} dark={dark} onMeta={setMeta} /></Suspense></Box>}
        {f && !f.model && f.pv && <Box sx={{ position: 'absolute', inset: 0, zoom }}><PreviewView key={cur} alias={alias} path={cur} kind={f.kind as PKind} pv={f.pv} dark={dark} onMeta={setMeta} /></Box>}
        {cur && f?.kind === 'loading' && (
          <Delayed key={cur}>
            <Box sx={{ position: 'absolute', inset: 0, zoom, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.2, px: 3, userSelect: 'none' }}>
              <CircularProgress size={26} />
              <Typography sx={{ fontSize: 14, fontWeight: 600, color: 'text.primary' }}>正在打开 {base(cur)}…</Typography>
              <Typography variant="caption" color="text.secondary" sx={{ maxWidth: 460, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{cur}</Typography>
            </Box>
          </Delayed>
        )}
        {cur && f?.kind === 'error' && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.1, px: 3, userSelect: 'none' }}>
            <FileIcon name={base(cur)} dark={dark} size={52} mr={0} />
            <Typography sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary', maxWidth: 460, wordBreak: 'break-all', textAlign: 'center', textDecoration: f.gone ? 'line-through' : 'none' }}>{base(cur)}</Typography>
            <Typography sx={{ fontSize: 13.5, color: 'text.secondary', textAlign: 'center', maxWidth: 460, lineHeight: 1.6 }}>{f.error || '读取文件失败'}</Typography>
            {f.why && !f.gone && <Box sx={{ mt: 0.6, display: 'flex', gap: 1, '& button': { borderRadius: 2 } }}>
              {f.why === 'big' && <Button size="small" variant="outlined" startIcon={<ArticleOutlined />} onClick={() => emitLocal('ide:log', { alias, path: cur, name: base(cur) })}>看末尾</Button>}
              {ARC.test(cur) && <Button size="small" variant="outlined" startIcon={<UnarchiveOutlined />} onClick={() => emitLocal('ide:file', { alias, path: cur, act: 'extract' })}>解压</Button>}
              <Button size="small" variant="outlined" startIcon={<FileDownloadOutlined />} onClick={() => emitLocal('ide:file', { alias, path: cur, act: 'download' })}>下载</Button>
            </Box>}
          </Box>
        )}
        {cur && f?.model && f.saveErr && (
          <Box sx={{ position: 'absolute', top: 14, left: '50%', transform: 'translateX(-50%)', zIndex: 20, maxWidth: 'min(480px, 90%)' }}>
            <Alert
              severity={f.saveAsk ? 'warning' : 'error'}
              onClose={f.saveAsk ? undefined : () => { f.saveErr = ''; bump() }}
              action={f.saveAsk ? undefined : <Button size="small" color="inherit" onClick={() => saveFile(cur)} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>重试</Button>}
              sx={{ borderRadius: 2, boxShadow: 3, py: 0.3 }}
            >
              {f.saveErr}
              {f.saveAsk && (
                <Box sx={{ display: 'flex', gap: 1, mt: 0.6, '& button': { fontWeight: 700, whiteSpace: 'nowrap' } }}>
                  {f.saveAsk === 'conflict' ? <>
                    {!f.gone && <Button size="small" color="inherit" variant="outlined" onClick={() => takeRemote(cur)}>用服务器上的</Button>}
                    <Button size="small" color="inherit" variant={f.gone ? 'outlined' : 'text'} onClick={() => saveFile(cur, true)}>{f.gone ? '重新保存' : '用我的覆盖'}</Button>
                  </> : <Button size="small" color="inherit" variant="outlined" onClick={() => toUtf8(cur)}>改成 UTF-8 保存</Button>}
                </Box>
              )}
            </Alert>
          </Box>
        )}
      </Box>
      <Box sx={{ flex: '0 0 22px', zoom, display: 'flex', alignItems: 'center', pl: 1.2, pr: 0.6, fontSize: 11.5, color: 'text.secondary', borderTop: 1, borderColor: 'divider', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: compact ? 1.1 : 2, overflow: 'hidden', '& > span': { flexShrink: 0 } }}>
        <span title={cur || ''} style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flexShrink: 1 }}>{cur}</span>
        {cur && f?.model && (csvPreview || nbPreview ? <><span>{meta}</span><span>{f.enc}</span></> : <><span>{pos}</span><span>{f.enc}</span><span>{langOf(cur)}</span></>)}
        {cur && f && !f.model && f.pv && <span>{meta}</span>}
        {(connected || env) && (
          <Box component="span" role="button" tabIndex={0} aria-label="切换环境" title={curEnv(env)?.exe || env?.error} onClick={(e) => { if (!env?.ok) void loadEnv(alias); setEnvAnchor(e.currentTarget) }} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.click() }}
            sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, height: 18, cursor: 'pointer', px: 0.7, borderRadius: 1, color: envAnchor ? 'primary.main' : 'text.primary', '&:hover': { bgcolor: 'action.hover' } }}>
            <LayersOutlined sx={{ fontSize: 14, color: 'primary.main' }} />{envLabel(curEnv(env)) || '环境'}
          </Box>
        )}
        </Box>
        {/* 终端收起时，终端那一行并进这一行：展开箭头放在最右边，宽度从 0 长出来，左边的文字跟着平滑往左挪 */}
        <Box sx={{ flexShrink: 0, width: dockOpen ? 0 : onOpenDock ? 26 : 64, ml: dockOpen ? 0 : 0.3, overflow: 'hidden', display: 'flex', justifyContent: 'center', transition: `width .24s ${EASE}, margin .24s ${EASE}` }}>
          {onOpenDock && <Tooltip title="展开终端"><IconButton size="small" tabIndex={dockOpen ? -1 : 0} onClick={onOpenDock} sx={{ p: 0.15 }}><KeyboardArrowUpRounded sx={{ fontSize: 17 }} /></IconButton></Tooltip>}
        </Box>
      </Box>
      <Bubble anchor={visible ? envAnchor : null} onClose={() => setEnvAnchor(null)} up width={310} label="环境">
        <Box sx={{ py: 0.8 }}>
          {env?.ok ? <EnvList alias={alias} info={env} onPicked={() => setEnvAnchor(null)} /> : <Box sx={{ px: 1.75, py: 0.8, fontSize: 13, color: 'text.secondary' }}>{env ? env.error || '没读到环境信息' : '正在读取…'}</Box>}
        </Box>
      </Bubble>
    </Box>
  )
})
export default EditorPanel
