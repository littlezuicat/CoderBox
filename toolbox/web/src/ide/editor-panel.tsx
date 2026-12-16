// 编辑器：标签页 + Monaco。点开远程文件（经 SFTP 读），Ctrl+S 存回服务器；没保存的标签上有圆点。
import CloseRounded from '@mui/icons-material/CloseRounded'
import CodeRounded from '@mui/icons-material/CodeRounded'
import ErrorOutlineRounded from '@mui/icons-material/ErrorOutlineRounded'
import TableChartOutlined from '@mui/icons-material/TableChartOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import { Alert, Box, Button, CircularProgress, Popover, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { StatStrip, type SysInfo } from '../components/sysinfo-bar'
import FileIcon from './file-icon'
import { langOf, monaco } from './monaco'
import { installPython, setJumpHandler } from './pysem-monaco'
import { CsvView, freePreview, isCsv, isMarkdown, type Loaded, loadPreview, MdView, PreviewView, type PKind, previewKind } from './preview'

// 文本文件有 Monaco 模型；图片/PDF/表格没有模型，只有 pv；打开过程与打不开的报错也占一个标签，直接在编辑器中间展示
type F = {
  model?: any
  kind: 'text' | PKind | 'loading' | 'error'
  pv?: Loaded
  enc: string
  saved: number
  view?: any
  saving?: boolean
  saveErr?: string
  error?: string
  loadId?: number
  timer?: number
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
    // 语义着色（Python）：库名青色、类琥珀色、函数/方法紫色；Python 自带的 print/int 等稍微换个色
    { token: 'namespace', foreground: '4fd8ee' },
    { token: 'class', foreground: 'f5c76f' },
    { token: 'function', foreground: 'c3a9ff' },
    { token: 'method', foreground: 'c3a9ff' },
    { token: 'function.defaultLibrary', foreground: 'e0b4ff' },
    { token: 'class.defaultLibrary', foreground: 'f5c76f' },
  ],
  colors: {
    'editor.foreground': '#f1f3fa',
    'editor.background': '#282A36', 'editorGutter.background': '#282A36', 'editor.lineHighlightBackground': '#ffffff0c', 'editor.lineHighlightBorder': '#00000000',
    'editorLineNumber.foreground': '#8a90a8', 'editorLineNumber.activeForeground': '#e4e7f2', 'editorIndentGuide.background1': '#ffffff14', 'editorIndentGuide.activeBackground1': '#ffffff33',
    'editor.selectionBackground': '#3d5a8a99', 'editor.inactiveSelectionBackground': '#3d5a8a55', 'editorWidget.background': '#2E303D', 'editorSuggestWidget.background': '#2E303D',
  },
})
installPython()          // Python 的跳转 / 悬停提示（全部在本机分析，只按需读服务器上的文件）
monaco.editor.defineTheme('majing-light', {
  base: 'vs', inherit: true,
  rules: [
    { token: 'namespace', foreground: '0b7285' },
    { token: 'class', foreground: 'b45f06' },
    { token: 'function', foreground: '6f42c1' },
    { token: 'method', foreground: '6f42c1' },
    { token: 'function.defaultLibrary', foreground: '8250df' },
    { token: 'class.defaultLibrary', foreground: 'b45f06' },
  ],
  colors: {},
})
const themeOf = (dark: boolean) => (dark ? 'majing-dark' : 'majing-light')
export type OpenReq = { path: string; n: number } | null

const base = (p: string) => p.split('/').pop() || p

export default function EditorPanel({ alias, req, visible, dark, info, compact = false, onStatus }: { alias: string; req: OpenReq; visible: boolean; dark: boolean; info?: SysInfo | null; compact?: boolean; onStatus?: (s: string) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const ed = useRef<any>(null)
  const files = useRef<Map<string, F>>(new Map())
  const curRef = useRef('')
  const mdSrcRef = useRef<Set<string>>(new Set())
  const [tabs, setTabs] = useState<{ path: string; dirty: boolean }[]>([])
  const [cur, setCur] = useState('')
  const [, setVer] = useState(0)
  const loadSeq = useRef(0)
  const gotoRef = useRef<Map<string, { line: number; col: number }>>(new Map())       // 跳转过来、等文件打开后要定位的位置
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
      e.setPosition(p); e.revealPositionInCenter(p)
    }
    if (f.model && !((isMarkdown(path) || isCsv(path)) && !mdSrcRef.current.has(path))) e.focus()
  }
  // 保存某个文件。改完停一会儿自动保存（SSH 主机上的文件不弹“没保存”确认），Ctrl+S 立刻保存
  const saveFile = async (path: string): Promise<boolean> => {
    const f = files.current.get(path)
    if (!f || !f.model) return true
    window.clearTimeout(f.timer)
    if (f.saving) return false
    const ver = f.model.getAlternativeVersionId()
    if (ver === f.saved) return true
    f.saving = true; f.saveErr = ''; bump(); say('正在保存…')
    let r: any
    try { r = await api.ssh_write_file(alias, path, f.model.getValue(), f.enc) } catch (e) { r = { ok: false, error: String(e) } }
    f.saving = false
    if (!r.ok) { f.saveErr = r.error || '保存失败'; bump(); say(f.saveErr); return false }
    f.saved = ver; f.saveErr = ''; syncTabs(); bump(); say(`已保存 ${base(path)}`)
    if (files.current.get(path) === f && f.model.getAlternativeVersionId() !== f.saved) { f.timer = window.setTimeout(() => saveFile(path), 600) }      // 保存的过程中又改了
    return true
  }
  const autoSave = (path: string) => { const f = files.current.get(path); if (!f) return; window.clearTimeout(f.timer); f.timer = window.setTimeout(() => saveFile(path), 1200) }
  const save = () => saveFile(curRef.current)
  const saveRef = useRef(save); saveRef.current = save

  const close = async (path: string) => {
    const f = files.current.get(path); if (!f) return
    if (f.model && f.model.getAlternativeVersionId() !== f.saved) {
      const ok = await saveFile(path)                 // 先自动保存；保存不了才问一句
      if (!ok && !window.confirm(`${base(path)} 保存失败，确定不保存直接关闭吗？`)) return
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
      theme: themeOf(dark), automaticLayout: true, fontSize: compact ? 13 : 15, lineHeight: compact ? 20 : 24, fontFamily: 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", "PingFang SC", "Microsoft YaHei UI", monospace',
      'semanticHighlighting.enabled': true, wordWrap: compact ? 'on' : 'off', minimap: { enabled: false }, scrollBeyondLastLine: false, renderWhitespace: 'selection', smoothScrolling: true, padding: { top: compact ? 12 : 6 },
    })
    ed.current = e
    // Ctrl+S：不能用 e.addCommand——standalone Monaco 里命令是所有编辑器共用的，开过几台主机就有几个编辑器，
    // 同一个快捷键会落到别的主机那个编辑器的保存函数上（它没打开文件，直接什么都不做，表现为“保存没反应”）。改成只挂在这个编辑器自己的按键事件上。
    e.onKeyDown((ev: any) => {
      if ((ev.ctrlKey || ev.metaKey) && !ev.shiftKey && !ev.altKey && ev.keyCode === monaco.KeyCode.KeyS) { ev.preventDefault(); ev.stopPropagation(); saveRef.current() }
      else if (ev.altKey && !ev.ctrlKey && !ev.shiftKey && (ev.keyCode === monaco.KeyCode.LeftArrow || ev.keyCode === monaco.KeyCode.RightArrow)) { ev.preventDefault(); ev.stopPropagation(); navRef.current(ev.keyCode === monaco.KeyCode.LeftArrow) }
    })
    e.onDidChangeCursorPosition((ev: any) => setPos(`行 ${ev.position.lineNumber}，列 ${ev.position.column}`))
    return () => { e.dispose(); files.current.forEach((f) => { f.model?.dispose(); freePreview(f.pv) }); files.current.clear() }
  }, [])
  useEffect(() => { monaco.editor.setTheme(themeOf(dark)) }, [dark])

  const openFile = (path: string, retry = false) => {
    const existing = files.current.get(path)
    if (existing && !retry && existing.kind !== 'error') { show(path); return }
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
    api.ssh_read_file(alias, path).then((r: any) => {
      const curEntry = files.current.get(path)
      if (!curEntry || curEntry.loadId !== lid) return
      if (!r?.ok) {
        const msg = r?.error || '打不开这个文件'
        files.current.set(path, { kind: 'error', error: msg, enc: '', saved: 0, loadId: lid })
        bump(); say(msg)
        return
      }
      const model = monaco.editor.createModel(r.text, langOf(path), monaco.Uri.parse(`remote://${alias}${path}`))
      const f: F = { model, kind: 'text', enc: r.encoding, saved: model.getAlternativeVersionId(), loadId: lid }
      model.onDidChangeContent(() => { syncTabs(); autoSave(path) })
      files.current.set(path, f)
      if (curRef.current === path) show(path)
      bump(); say(`${base(path)} · ${r.encoding}`)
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
  const jumpTo = (path: string, line: number, col: number, record = true) => {
    if (record && curRef.current) { navBack.current.push(here()); navFwd.current = [] }
    gotoRef.current.set(path, { line, col })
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
    openFile(req.path)
  }, [req])

  useEffect(() => { if (visible) setTimeout(() => ed.current?.layout(), 30) }, [visible])
  const f = files.current.get(cur)
  const md = !!f?.model && isMarkdown(cur)
  const csv = !!f?.model && isCsv(cur)
  const rich = md || csv
  const mdPreview = md && !mdSrc.has(cur)
  const csvPreview = csv && !mdSrc.has(cur)
  const richPreview = mdPreview || csvPreview
  const textShown = !!f?.model && !richPreview
  const toggleRich = () => { setMdSrc((s) => { const n = new Set(s); n.has(cur) ? n.delete(cur) : n.add(cur); return n }); setTimeout(() => { ed.current?.layout(); ed.current?.focus() }, 30) }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <Box sx={{ display: 'flex', flex: '0 0 34px', overflowX: 'auto', bgcolor: 'background.default', borderBottom: 1, borderColor: 'divider' }}>
        {tabs.map((t) => (
          <Box key={t.path} onClick={() => show(t.path)} onAuxClick={(e) => { if (e.button === 1) close(t.path) }} title={t.path}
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
        <Box sx={{ flex: 1 }} />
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
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.2, px: 3, userSelect: 'none' }}>
            <CircularProgress size={26} />
            <Typography sx={{ fontSize: 14, fontWeight: 600, color: 'text.primary' }}>正在打开 {base(cur)}…</Typography>
            <Typography variant="caption" color="text.secondary" sx={{ maxWidth: 460, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{cur}</Typography>
          </Box>
        )}
        {cur && f?.kind === 'error' && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.1, px: 3, userSelect: 'none' }}>
            <ErrorOutlineRounded sx={{ fontSize: 38, color: 'warning.main', opacity: 0.9 }} />
            <Typography sx={{ fontSize: 15, fontWeight: 700, color: 'text.primary' }}>无法打开 {base(cur)}</Typography>
            <Typography sx={{ fontSize: 13.5, color: 'text.secondary', textAlign: 'center', maxWidth: 460, lineHeight: 1.6 }}>{f.error || '读取文件失败'}</Typography>
          </Box>
        )}
        {cur && f?.model && (f.saveErr || f.saving) && (
          <Box sx={{ position: 'absolute', top: 14, left: '50%', transform: 'translateX(-50%)', zIndex: 20, maxWidth: 'min(480px, 90%)' }}>
            {f.saveErr ? (
              <Alert
                severity="error"
                onClose={() => { f.saveErr = ''; bump() }}
                action={<Button size="small" color="inherit" onClick={() => saveFile(cur)} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>重试</Button>}
                sx={{ borderRadius: 2, boxShadow: 3, py: 0.3 }}
              >
                {f.saveErr}
              </Alert>
            ) : (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.8, px: 1.6, py: 0.6, borderRadius: 99, bgcolor: 'background.paper', border: 1, borderColor: 'divider', boxShadow: 2 }}>
                <CircularProgress size={13} />
                <Typography sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.secondary' }}>正在保存…</Typography>
              </Box>
            )}
          </Box>
        )}
        {!cur && (
          <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', color: 'text.disabled', userSelect: 'none' }}>
            <Typography sx={{ fontSize: 15 }}>点左边的文件，在这里打开</Typography>
          </Box>
        )}
      </Box>
      <Box sx={{ flex: '0 0 22px', display: 'flex', alignItems: 'center', gap: compact ? 1.1 : 2, px: 1.2, fontSize: 11.5, color: 'text.secondary', borderTop: 1, borderColor: 'divider', whiteSpace: 'nowrap', overflow: 'hidden', '& > span': { flexShrink: 0 } }}>
        <span title={cur || ''} style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', flexShrink: 1 }}>{cur}</span>
        {cur && f?.model && (csvPreview ? <><span>{meta}</span><span>{f.enc}</span></> : <><span>{pos}</span><span>{f.enc}</span><span>{langOf(cur)}</span></>)}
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
    </Box>
  )
}
