// 编辑器：标签页 + Monaco。点开远程文件（经 SFTP 读），Ctrl+S 存回服务器；没保存的标签上有圆点。
import CloseRounded from '@mui/icons-material/CloseRounded'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import CodeRounded from '@mui/icons-material/CodeRounded'
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded'
import TableChartOutlined from '@mui/icons-material/TableChartOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import { Delayed } from './delayed'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import { Alert, Box, Button, CircularProgress, IconButton, Popover, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { getSetting, putSetting, useEvent } from '../hooks'
import { EASE } from '../components/motion'
import { Bubble } from '../components/bubble'
import { notify } from '../components/notice'
import { curEnv, EnvList, envLabel, loadEnv, useEnv } from './env'
import { StatStrip, type SysInfo } from '../components/sysinfo-bar'
import FileIcon from './file-icon'
import { langOf, monaco } from './monaco'
import { getPrefs, monacoOptions, monacoTheme } from './editor-prefs'
import { getCached, isCacheable, isFresh, putCached, readRemote } from './file-cache'
import { installPython, setJumpHandler, warmPython } from './pysem-monaco'
import { CsvView, freePreview, isCsv, isMarkdown, type Loaded, loadPreview, MdView, PreviewView, type PKind, previewKind } from './preview'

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
  rev?: string                // 打开（或上次保存）时的版本号，保存时拿去和服务器上的核对
  error?: string
  loadId?: number
  timer?: number
  applying?: boolean          // 正在把服务器上的新内容套进编辑器（这时的“修改”不是用户改的，不要触发自动保存）
}
// 深色主题：vs-dark 自带的底色是接近纯黑的 #1e1e1e，和界面的深灰蓝（面板色 #282A36）不搭，这里换成面板色
monaco.editor.defineTheme('majing-dark', {
  base: 'vs-dark', inherit: true,
  // 代码配色整体调亮（vs-dark 默认的灰字、深蓝关键字在深灰蓝底上偏暗）
  rules: [
    { token: '', foreground: 'f1f3fa' },
    { token: 'identifier', foreground: 'f1f3fa' },
    { token: 'variable', foreground: 'a9dcff' },
    { token: 'variable.predefined', foreground: 'a9dcff' },
    { token: 'keyword', foreground: '8ccfff' },
    { token: 'keyword.flow', foreground: 'f09bf0' },
    { token: 'operator', foreground: 'e6e9f5' },
    { token: 'delimiter', foreground: 'e6e9f5' },
    { token: 'delimiter.bracket', foreground: 'ffe08a' },
    { token: 'delimiter.parenthesis', foreground: 'ffe08a' },
    { token: 'delimiter.square', foreground: 'ffe08a' },
    { token: 'delimiter.curly', foreground: 'ffe08a' },
    { token: 'string', foreground: 'ffb59a' },
    { token: 'string.escape', foreground: 'ffd68a' },
    { token: 'number', foreground: 'd4f2b8' },
    { token: 'number.float', foreground: 'd4f2b8' },
    { token: 'number.hex', foreground: 'd4f2b8' },
    { token: 'comment', foreground: '9fcb90' },
    { token: 'type', foreground: '6ff0d6' },
    { token: 'type.identifier', foreground: '6ff0d6' },
    { token: 'predefined', foreground: 'ffe08a' },
    { token: 'tag', foreground: '8ccfff' },
    { token: 'attribute.name', foreground: 'a9dcff' },
    { token: 'attribute.value', foreground: 'ffb59a' },
    { token: 'key', foreground: 'a9dcff' },
    { token: 'regexp', foreground: 'ff9fa8' },
  ],
  colors: {
    'editor.foreground': '#f1f3fa',
    'editor.background': '#282A36', 'editorGutter.background': '#282A36', 'editor.lineHighlightBackground': '#ffffff0c', 'editor.lineHighlightBorder': '#00000000',
    'editorLineNumber.foreground': '#8a90a8', 'editorLineNumber.activeForeground': '#e4e7f2', 'editorIndentGuide.background1': '#ffffff14', 'editorIndentGuide.activeBackground1': '#ffffff33',
    'editor.selectionBackground': '#3d5a8a99', 'editor.inactiveSelectionBackground': '#3d5a8a55', 'editorWidget.background': '#2E303D', 'editorSuggestWidget.background': '#2E303D',
  },
})
installPython()          // Python 的 Ctrl+点击跳转（全部在本机分析，只按需读服务器上的文件）
export type OpenReq = { path: string; n: number; line?: number; col?: number; len?: number } | null       // line/col 从 1 起；len = 打开后选中多长

const base = (p: string) => p.split('/').pop() || p

export default function EditorPanel({ alias, req, visible, dark, info, compact = false, onStatus, dockOpen = true, onOpenDock, onRun }: { alias: string; req: OpenReq; visible: boolean; dark: boolean; info?: SysInfo | null; compact?: boolean; onStatus?: (s: string) => void; dockOpen?: boolean; onOpenDock?: () => void; onRun?: (line: string) => void }) {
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
  const [hostStatusAnchor, setHostStatusAnchor] = useState<HTMLElement | null>(null)
  const [pos, setPos] = useState('')
  const [meta, setMeta] = useState('')
  const [mdSrc, setMdSrc] = useState<Set<string>>(new Set())      // Markdown 默认看渲染结果；进了这个集合的文件显示源码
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
    if (f.model && !((isMarkdown(path) || isCsv(path)) && !mdSrcRef.current.has(path))) e.focus()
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
    if (!r.ok) { f.saveErr = r.error || '保存失败'; f.saveAsk = r.conflict ? 'conflict' : r.unencodable ? 'unencodable' : undefined; bump(); say(f.saveErr!); return false }
    f.saved = ver; f.saveErr = ''; f.rev = r.rev; syncTabs(); bump(); say(`已保存 ${base(path)}`)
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
    f.saved = f.model.getAlternativeVersionId(); f.enc = r.encoding || f.enc; f.rev = r.rev; f.saveErr = ''; f.saveAsk = undefined
    if (isCacheable(base(path))) putCached(alias, path, { text: r.text, enc: f.enc, size: r.size ?? r.text.length, mtime: r.mtime ?? 0, rev: r.rev })
    syncTabs(); bump()
  }
  const toUtf8 = (path: string) => { const f = files.current.get(path); if (f) { f.enc = 'utf-8'; saveFile(path) } }
  // 等用户选怎么处理冲突时，自动保存先停下，不然每敲几个字就又弹一次
  const autoSave = (path: string) => { const f = files.current.get(path); if (!f || f.saveAsk) return; window.clearTimeout(f.timer); const p = getPrefs(); if (!p.autoSave) return; f.timer = window.setTimeout(() => saveFile(path), Math.max(300, p.saveDelay * 1000)) }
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

  const close = async (path: string) => {
    const f = files.current.get(path); if (!f) return
    if (f.model && f.model.getAlternativeVersionId() !== f.saved) {
      if (getPrefs().autoSave || window.confirm(`${base(path)} 有没保存的修改，要保存吗？（确定 = 保存，取消 = 不保存）`)) {
        const ok = await saveFile(path)               // 先保存；保存不了才问一句
        if (!ok && !window.confirm(`${base(path)} 保存失败，确定不保存直接关闭吗？`)) return
      }
    }
    window.clearTimeout(f.timer)
    const order = tabs.map((t) => t.path), i = order.indexOf(path)
    files.current.delete(path); f.model?.dispose(); freePreview(f.pv)
    const rest = order.filter((p) => p !== path)
    setTabs((t) => t.filter((x) => x.path !== path))
    if (curRef.current === path) { if (rest.length) show(rest[Math.min(i, rest.length - 1)]); else { ed.current?.setModel(null); setCur('') } }
  }

  useEffect(() => {
    const e = monaco.editor.create(box.current!, {
      theme: monacoTheme(getPrefs(compact).theme, dark), automaticLayout: true, ...monacoOptions(getPrefs(compact), compact),
      scrollBeyondLastLine: false, padding: { top: compact ? 12 : 6 },
    })
    ed.current = e
    // Ctrl+S：不能用 e.addCommand——standalone Monaco 里命令是所有编辑器共用的，开过几台主机就有几个编辑器，
    // 同一个快捷键会落到别的主机那个编辑器的保存函数上（它没打开文件，直接什么都不做，表现为“保存没反应”）。改成只挂在这个编辑器自己的按键事件上。
    e.onKeyDown((ev: any) => {
      if ((ev.ctrlKey || ev.metaKey) && !ev.shiftKey && !ev.altKey && ev.keyCode === monaco.KeyCode.KeyS) { ev.preventDefault(); ev.stopPropagation(); saveRef.current() }
      else if (ev.altKey && !ev.ctrlKey && !ev.shiftKey && (ev.keyCode === monaco.KeyCode.LeftArrow || ev.keyCode === monaco.KeyCode.RightArrow)) { ev.preventDefault(); ev.stopPropagation(); navRef.current(ev.keyCode === monaco.KeyCode.LeftArrow) }
    })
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
  // 设置里改了编辑器选项（字体、字号、主题…）：已经打开的编辑器立刻刷新
  const applyPrefs = () => { const p = getPrefs(compact); box.current?.style.setProperty('--mj-grip', String(p.minimapGrip)); ed.current?.updateOptions(monacoOptions(p, compact)); monaco.editor.setTheme(monacoTheme(p.theme, dark)); files.current.forEach((f) => f.model?.updateOptions({ tabSize: p.tabSize })) }
  useEvent('editor:prefs', applyPrefs)
  useEffect(applyPrefs, [dark])

  const openFile = (path: string, retry = false) => {
    const existing = files.current.get(path)
    if (existing && !retry && existing.kind !== 'error' && existing.kind !== 'lazy') { show(path); return }
    const lid = ++loadSeq.current
    files.current.set(path, { kind: 'loading', enc: '', saved: 0, loadId: lid })
    setTabs((t) => (t.some((x) => x.path === path) ? t : [...t, { path, dirty: false }]))
    show(path); bump(); say(`正在打开 ${base(path)}…`)
    const pk = previewKind(path)
    if (pk) {                                           // 图片 / PDF / 表格：按字节读回来预览
      loadPreview(alias, path, pk).then((r) => {
        const curEntry = files.current.get(path)
        if (!curEntry || curEntry.loadId !== lid) { if ('pv' in r) freePreview(r.pv); return }
        if ('error' in r) {
          files.current.set(path, { kind: 'error', error: r.error || '打不开这个文件', enc: '', saved: 0, loadId: lid })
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
    const build = (text: string, encoding: string, rev?: string) => {
      const model = monaco.editor.createModel(text, langOf(path), monaco.Uri.parse(`remote://${alias}${path}`))
      model.updateOptions({ tabSize: getPrefs().tabSize })
      const f: F = { model, kind: 'text', enc: encoding, saved: model.getAlternativeVersionId(), loadId: lid, rev }
      model.onDidChangeContent(() => { if (files.current.get(path)?.applying) return; syncTabs(); autoSave(path) })
      files.current.set(path, f)
      if (curRef.current === path) show(path)
      bump(); say(`${base(path)} · ${encoding}`)
      if (langOf(path) === 'python') warmPython(alias, path, text)
    }
    const cacheable = isCacheable(base(path))
    const cached = cacheable ? getCached(alias, path) : undefined
    if (cached) {
      // 小文件有缓存：先用缓存秒开，再悄悄读一遍服务器上的最新内容；内容变了而且用户还没改过，就换成新的（光标、滚动位置保留）
      build(cached.text, cached.enc, cached.rev)
      if (isFresh(alias, path)) return
      readRemote(alias, path).then((r: any) => {
        if (!r?.ok || typeof r.text !== 'string') return
        const cur = files.current.get(path)
        // 校对期间用户已经改过、或者已经存过：保留打开时的版本号，真有冲突会在保存时拦下来
        if (!cur?.model || cur.loadId !== lid || cur.rev !== cached.rev || cur.model.getAlternativeVersionId() !== cur.saved) return
        cur.rev = r.rev
        if (r.text === cur.model.getValue()) return
        const isCur = curRef.current === path
        const view = isCur ? ed.current?.saveViewState() : cur.view
        cur.applying = true; cur.model.setValue(r.text); cur.applying = false
        cur.saved = cur.model.getAlternativeVersionId(); cur.enc = r.encoding || cur.enc; syncTabs()
        if (isCur && view) ed.current?.restoreViewState(view); else cur.view = view
      }).catch(() => { /* 校对失败就继续用缓存里的 */ })
      return
    }
    readRemote(alias, path).then((r: any) => {
      const curEntry = files.current.get(path)
      if (!curEntry || curEntry.loadId !== lid) return
      if (!r?.ok) {
        const msg = r?.error || '打不开这个文件'
        files.current.set(path, { kind: 'error', error: msg, enc: '', saved: 0, loadId: lid })
        bump(); say(msg)
        return
      }
      build(r.text, r.encoding, r.rev)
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
    if (isMarkdown(req.path) || isCsv(req.path)) { mdSrcRef.current = new Set(mdSrcRef.current).add(req.path); setMdSrc(mdSrcRef.current) }      // 要定位到某一行，就得看源码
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
  const rich = md || csv
  const mdPreview = md && !mdSrc.has(cur)
  const csvPreview = csv && !mdSrc.has(cur)
  const richPreview = mdPreview || csvPreview
  const textShown = !!f?.model && !richPreview
  const py = !!onRun && !!f?.model && langOf(cur) === 'python'
  const env = useEnv(alias, py && visible)
  const toggleRich = () => { setMdSrc((s) => { const n = new Set(s); n.has(cur) ? n.delete(cur) : n.add(cur); return n }); setTimeout(() => { ed.current?.layout(); ed.current?.focus() }, 30) }

  // 标签栏：开多了就左右滚，滚轮直接滚；滚动条不占高度（占了标签会被压扁）；当前标签总在看得到的地方
  const strip = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const n = strip.current; if (!n) return
    const wheel = (e: WheelEvent) => { if (n.scrollWidth <= n.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return; e.preventDefault(); n.scrollLeft += e.deltaY }
    n.addEventListener('wheel', wheel, { passive: false })
    return () => n.removeEventListener('wheel', wheel)
  }, [])
  useEffect(() => {
    const n = strip.current; if (!n) return
    const seek = () => {
      const t = n.querySelector<HTMLElement>('[data-cur]'); if (!t) return
      const l = t.offsetLeft - n.offsetLeft, r = l + t.offsetWidth
      if (l < n.scrollLeft) n.scrollLeft = l - 24; else if (r > n.scrollLeft + n.clientWidth) n.scrollLeft = r - n.clientWidth + 24
    }
    const ro = new ResizeObserver(seek); ro.observe(n)          // 挂上时就会先跑一次
    return () => ro.disconnect()
  }, [cur, tabs.length])

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <Box sx={{ display: 'flex', flex: '0 0 34px', minWidth: 0, bgcolor: 'background.default', borderBottom: 1, borderColor: 'divider' }}>
      <Box ref={strip} sx={{ display: 'flex', flex: '1 1 0', minWidth: 0, overflow: 'auto hidden', scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' } }}>
        {tabs.map((t) => (
          <Box key={t.path} className="mj-tab" data-cur={t.path === cur || undefined} onClick={() => show(t.path)} title={t.path}
            onMouseDown={(e) => { if (e.button === 1) e.preventDefault() }} onAuxClick={(e) => { if (e.button === 1) close(t.path) }}
            sx={{ display: 'flex', alignItems: 'center', gap: 0.6, pl: 1.4, pr: 0.6, cursor: 'pointer', whiteSpace: 'nowrap', fontSize: 13, borderRight: 1, borderColor: 'divider', flexShrink: 0,
              bgcolor: t.path === cur ? 'background.paper' : 'transparent', borderTop: 2, borderTopColor: t.path === cur ? 'primary.main' : 'transparent', color: t.path === cur ? 'text.primary' : 'text.secondary',
              '&:hover .x': { visibility: 'visible' } }}>
            <FileIcon name={base(t.path)} dark={dark} mr={0.4} />{base(t.path)}
            <Box className="x" onClick={(e) => { e.stopPropagation(); close(t.path) }}
              sx={{ width: 18, height: 18, borderRadius: 0.8, display: 'flex', alignItems: 'center', justifyContent: 'center', visibility: t.dirty ? 'visible' : 'hidden', '&:hover': { bgcolor: 'action.selected' } }}>
              {t.dirty ? <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'text.primary' }} /> : <CloseRounded sx={{ fontSize: 14 }} />}
            </Box>
          </Box>
        ))}
      </Box>
        {py && (
          <Box sx={{ flexShrink: 0, display: 'flex', alignItems: 'center', px: 0.6, bgcolor: 'background.default' }}>
            <Tooltip title={running ? '' : '运行'}><span><IconButton size="small" aria-label="运行" disabled={running} onClick={() => void run(cur)} sx={{ width: 28, height: 28, color: 'success.main' }}>
              {running ? <CircularProgress size={15} color="inherit" /> : <PlayArrowRounded sx={{ fontSize: 22 }} />}
            </IconButton></span></Tooltip>
          </Box>
        )}
        {rich && (
          <Box onClick={toggleRich} title={richPreview ? '看源码（可编辑）' : (csv ? '以表格查看' : '看渲染后的效果')}
            sx={{ display: 'flex', alignItems: 'center', gap: 0.5, px: 1.2, cursor: 'pointer', fontSize: 12.5, color: 'text.secondary', flexShrink: 0, '&:hover': { color: 'text.primary', bgcolor: 'action.hover' } }}>
            {richPreview ? <CodeRounded sx={{ fontSize: 16 }} /> : csv ? <TableChartOutlined sx={{ fontSize: 16 }} /> : <VisibilityRounded sx={{ fontSize: 16 }} />}{richPreview ? '源码' : (csv ? '表格' : '预览')}
          </Box>
        )}
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, position: 'relative', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : 'transparent') }}>
        <div ref={box} style={{ position: 'absolute', inset: 0, visibility: textShown ? 'visible' : 'hidden' }} />
        {mdPreview && <MdView key={cur} text={f!.model.getValue()} dark={dark} />}
        {csvPreview && <CsvView key={cur} text={f!.model.getValue()} path={cur} dark={dark} onMeta={setMeta} />}
        {f && !f.model && f.pv && <PreviewView key={cur} kind={f.kind as PKind} pv={f.pv} dark={dark} onMeta={setMeta} />}
        {cur && f?.kind === 'loading' && (
          <Delayed key={cur}>
            <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.2, px: 3, userSelect: 'none' }}>
              <CircularProgress size={26} />
              <Typography sx={{ fontSize: 14, fontWeight: 600, color: 'text.primary' }}>正在打开 {base(cur)}…</Typography>
              <Typography variant="caption" color="text.secondary" sx={{ maxWidth: 460, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{cur}</Typography>
            </Box>
          </Delayed>
        )}
        {cur && f?.kind === 'error' && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.1, px: 3, userSelect: 'none' }}>
            <ErrorOutlineRounded sx={{ fontSize: 38, color: 'warning.main', opacity: 0.9 }} />
            <Typography sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary' }}>无法打开 {base(cur)}</Typography>
            <Typography sx={{ fontSize: 13.5, color: 'text.secondary', textAlign: 'center', maxWidth: 460, lineHeight: 1.6 }}>{f.error || '读取文件失败'}</Typography>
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
                    <Button size="small" color="inherit" variant="outlined" onClick={() => takeRemote(cur)}>用服务器上的</Button>
                    <Button size="small" color="inherit" onClick={() => saveFile(cur, true)}>用我的覆盖</Button>
                  </> : <Button size="small" color="inherit" variant="outlined" onClick={() => toUtf8(cur)}>改成 UTF-8 保存</Button>}
                </Box>
              )}
            </Alert>
          </Box>
        )}
      </Box>
      <Box sx={{ flex: '0 0 22px', display: 'flex', alignItems: 'center', pl: 1.2, pr: 0.6, fontSize: 11.5, color: 'text.secondary', borderTop: 1, borderColor: 'divider', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: compact ? 1.1 : 2, overflow: 'hidden', '& > span': { flexShrink: 0 } }}>
        <span title={cur || ''} style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flexShrink: 1 }}>{cur}</span>
        {cur && f?.model && (csvPreview ? <><span>{meta}</span><span>{f.enc}</span></> : <><span>{pos}</span><span>{f.enc}</span>{py ? <Box component="span" role="button" tabIndex={0} aria-label="选择解释器" title={curEnv(env)?.exe || env?.error} onClick={(e) => { if (!env?.ok) void loadEnv(alias); setEnvAnchor(e.currentTarget) }} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.click() }}
          sx={{ cursor: 'pointer', px: 0.6, mx: -0.6, borderRadius: 0.8, '&:hover': { color: 'text.primary', bgcolor: 'action.hover' } }}>{envLabel(curEnv(env)) || 'Python'}</Box> : <span>{langOf(cur)}</span>}</>)}
        {cur && f && !f.model && f.pv && <span>{meta}</span>}
        {compact ? info?.ok && (
          <>
            <Button size="small" color="inherit" aria-expanded={!!hostStatusAnchor} onClick={(event) => setHostStatusAnchor(event.currentTarget)}
              sx={{ minWidth: 0, flexShrink: 0, py: 0, px: 0.5, lineHeight: 1.4, fontSize: 'inherit' }}>主机状态</Button>
            <Popover open={visible && !!hostStatusAnchor} anchorEl={hostStatusAnchor} onClose={() => setHostStatusAnchor(null)}
              anchorOrigin={{ vertical: 'top', horizontal: 'right' }} transformOrigin={{ vertical: 'bottom', horizontal: 'right' }}
              slotProps={{ paper: { sx: { px: 1.5, py: 1, fontSize: 12.5 } } }}>
              <StatStrip info={info} stacked />
            </Popover>
          </>
        ) : <StatStrip info={info ?? null} />}
        </Box>
        {/* 终端收起时，终端那一行并进这一行：展开箭头放在最右边，宽度从 0 长出来，左边的文字跟着平滑往左挪 */}
        <Box sx={{ flexShrink: 0, width: !dockOpen && onOpenDock ? 26 : 0, ml: !dockOpen && onOpenDock ? 0.3 : 0, overflow: 'hidden', display: 'flex', justifyContent: 'center', transition: `width .24s ${EASE}, margin .24s ${EASE}` }}>
          <Tooltip title="展开终端"><IconButton size="small" tabIndex={dockOpen ? -1 : 0} onClick={onOpenDock} sx={{ p: 0.15 }}><KeyboardArrowUpRounded sx={{ fontSize: 17 }} /></IconButton></Tooltip>
        </Box>
      </Box>
      <Bubble anchor={visible && py ? envAnchor : null} onClose={() => setEnvAnchor(null)} up width={300} label="解释器">
        <Box sx={{ py: 1.1 }}>
          <Box sx={{ px: 1.75, fontSize: 12, color: 'text.secondary' }}>解释器</Box>
          {env?.ok ? <EnvList alias={alias} info={env} label="解释器" python onPicked={() => setEnvAnchor(null)} /> : <Box sx={{ px: 1.75, py: 0.8, fontSize: 13, color: 'text.secondary' }}>{env ? env.error || '没读到环境信息' : '正在读取…'}</Box>}
        </Box>
      </Bubble>
    </Box>
  )
}
