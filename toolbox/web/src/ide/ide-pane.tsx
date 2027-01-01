// 一台主机的“VS Code 式”工作区：左边资源管理器，右上编辑器（标签页），下面是终端，中间的分隔线都能拖。
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import { Box, ButtonBase, CircularProgress, IconButton, Tooltip } from '@mui/material'
import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react'

import { EASE, MOVE, quiet, still } from '../components/motion'
import type { SysInfo } from '../components/sysinfo-bar'
import { ErrorBoundary } from '../components/error-boundary'
import { elsewhere, inTerm, match } from '../shortcuts'
import Explorer from './explorer'
import PanelToggleButton from './panel-toggle'
import { Splitter } from './splitter'
import type { OpenReq } from './editor-panel'
import LogPane from './log-pane'
import CurvesPane from './curves-pane'
import { useEvent, useStable } from '../hooks'
import { emitLocal } from '../bridge'
import SearchPanel from './search-panel'
import type { TermReq } from '../pages/ssh/term-pane'
import { useWorkspaceZoom } from './workspace-zoom'

const EditorPanel = lazy(() => import('./editor-panel'))           // Monaco 比较大，用到时才加载

const initialDockPercentage = 28

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

const MIN_EX = 160, MAX_EX = 520, COLLAPSE_PULL = 70      // 文件栏最窄 160；再往左拽超过 70 像素才收起（中间是“卡住”的手感）

export default function IdePane({ alias, active, connected, dark, info, preview = false, initialFile, renderTerm, onResult }: {
  alias: string; active: boolean; connected: boolean; dark: boolean; info?: SysInfo | null; preview?: boolean; initialFile?: string
  renderTerm: (shown: boolean, active: boolean, collapse: () => void, tabsSlot: HTMLElement | null, req: TermReq) => React.ReactNode; onResult?: (alias: string, ok: boolean, conn: boolean, err?: string) => void
}) {
  const [exW, setExW] = useState(preview ? 164 : 250)
  const [exOpen, setExOpen] = useState(true)
  const exOpenRef = useRef(true)
  const [dockH, setDockH] = useState<number | undefined>(preview ? undefined : 280)
  const [dockOpen, setDockOpenRaw] = useState(true)
  // 展开/收起的那一小会儿，终端面板浮在编辑器上面整块滑动，编辑器的高度只改一次；一帧帧改高度的话编辑器和终端每帧都要重排，会卡
  const [dockAnim, setDockAnim] = useState(false)
  const dockOpenRef = useRef(true)
  const setDockOpen = (v: boolean | ((o: boolean) => boolean)) => {
    const next = typeof v === 'function' ? v(dockOpenRef.current) : v
    if (next === dockOpenRef.current) return
    dockOpenRef.current = next; setDockAnim(!still()); setDockOpenRaw(next)
  }
  const dock = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const n = dock.current
    if (!dockAnim || !n) return
    if (!n.offsetHeight) { setDockAnim(false); return }      // 这台主机没显示着
    quiet()
    const shut = { transform: 'translateY(100%)' }, open = { transform: 'none' }
    const a = n.animate(dockOpen ? [shut, open] : [open, shut], { duration: MOVE.exit, easing: EASE, fill: 'forwards' })
    a.onfinish = () => setDockAnim(false)
    return () => a.cancel()
  }, [dockAnim, dockOpen])
  const [req, setReq] = useState<OpenReq>(initialFile ? { path: initialFile, n: 0 } : null)
  const n = useRef(0)
  const [termReq, setTermReq] = useState<TermReq>(null)       // 文件树里“在此打开终端”（dir）、编辑器里点「运行」（run）：展开终端面板再交给它
  const nt = useRef(0)
  const wrap = useRef<HTMLDivElement>(null)
  const [tabsEl, setTabsEl] = useState<HTMLElement | null>(null)       // 终端会话标签放在面板标题行的右侧
  const zoom = preview ? 1 : useWorkspaceZoom()
  const zoomRef = useRef(zoom); zoomRef.current = zoom

  exOpenRef.current = exOpen
  // 拖分隔条时直接改元素尺寸，松手才交给 React：每移动一像素都让文件树、编辑器整个重算的话会跟不上鼠标
  const exBox = useRef<HTMLDivElement>(null), liveEx = useRef(0), liveDock = useRef(0)
  const exFlex = (w: number) => `0 0 ${Math.round(w * zoom)}px`
  const showEx = (w: number) => { liveEx.current = w; if (exBox.current) exBox.current.style.flex = exFlex(w) }
  const exDragEnd = () => { const w = liveEx.current; liveEx.current = 0; if (w) setExW(w) }
  const dockDrag = (delta: number) => {
    const total = wrap.current?.clientHeight || 700, h = clamp((liveDock.current || dockH || total * initialDockPercentage / 100) - delta, 90, total - 140)
    liveDock.current = h
    if (dock.current) dock.current.style.flexBasis = `${h}px`
  }
  const dockDragEnd = () => { const h = liveDock.current; liveDock.current = 0; if (h) setDockH(h) }
  // 拖分隔条改文件栏宽度：鼠标位置（减去面板左边）就是想要的宽度。
  // 宽度 ≥ 160 跟着鼠标走；比 160 窄但没超过 70 像素的“卡住”区保持 160；再往左就收起。
  // 收起后按住分隔条往右拽，拽出一点就弹出来，接着往外拽还能一路拉宽（不用松手）。
  const exDrag = (abs: number) => {
    const w = (abs - (wrap.current?.getBoundingClientRect().left ?? 0)) / (zoomRef.current || 1)
    if (w >= MIN_EX) { if (!exOpenRef.current) { exOpenRef.current = true; setExOpen(true) } showEx(Math.min(w, MAX_EX)) }
    else if (w > MIN_EX - COLLAPSE_PULL) { if (!exOpenRef.current) { exOpenRef.current = true; setExOpen(true) } showEx(MIN_EX) }
    else if (exOpenRef.current) { exOpenRef.current = false; setExOpen(false) }
  }

  const openAt = (path: string, line?: number, col?: number, len?: number) => { setLog(null); setCurves(null); setReq({ path, line, col, len, n: ++n.current }) }
  // 顶栏「训练」里点了日志：占用编辑区，关掉或打开别的文件就回到原来的代码
  const [log, setLog] = useState<{ path: string; name: string } | null>(null)
  useEvent('ide:log', (d: any) => { if (d.alias === alias) { setCurves(null); setLog({ path: d.path, name: d.name }) } })
  // 顶栏「曲线」：同样占用编辑区。on 不给就是开关；path = 指定看哪次训练
  const [curves, setCurves] = useState<{ path?: string } | null>(null)
  useEvent('ide:curves', (d: any) => { if (d.alias === alias) { setLog(null); setCurves((c) => (d.on === false || (d.on === undefined && c) ? null : { path: d.path })) } })
  useEffect(() => { emitLocal('ide:curves:state', { alias, on: !!curves }) }, [!!curves])
  const [searching, setSearching] = useState(0)             // 0 = 文件树；大于 0 = 搜索面板（每次按快捷键加一，让输入框重新获得焦点）
  const openSearch = () => { exOpenRef.current = true; setExOpen(true); setSearching((v) => v + 1) }
  useEffect(() => {
    if (!active || preview) return
    const h = (e: KeyboardEvent) => {
      const id = match(e)
      if (!id || !['search', 'sidebar', 'terminal', 'newTerminal'].includes(id) || elsewhere(e) || (inTerm(e) && id !== 'terminal' && id !== 'newTerminal')) return
      e.preventDefault(); e.stopPropagation()
      if (e.repeat) return
      if (id === 'search') openSearch()
      else if (id === 'sidebar') { exOpenRef.current = !exOpenRef.current; setExOpen(exOpenRef.current) }
      else if (id === 'terminal' && dockOpenRef.current && inTerm(e)) {      // 在终端里按：收起来，光标回编辑器
        setDockOpen(false); wrap.current?.querySelector<HTMLElement>('.monaco-editor textarea, .monaco-editor .native-edit-context')?.focus()
      } else { setDockOpen(true); setTermReq({ focus: id === 'terminal', n: ++nt.current }) }      // 不带 dir / run 的请求就是新开一个会话
    }
    window.addEventListener('keydown', h, true)
    return () => window.removeEventListener('keydown', h, true)
  }, [active, preview])

  const startFolder = initialFile?.slice(0, initialFile.lastIndexOf('/'))
  const showTerm = useStable((d: string) => { setDockOpen(true); setTermReq({ dir: d, n: ++nt.current }) }), runLine = useStable((line: string) => { setDockOpen(true); setTermReq({ run: line, n: ++nt.current }) })
  const openFile = useStable(openAt), findIn = useStable(openSearch), openDock = useStable(() => setDockOpen(true)), told = useStable((ok: boolean, conn: boolean, err?: string) => onResult?.(alias, ok, conn, err))
  const linux = document.documentElement.dataset.platform === 'linux'
  const showRestore = linux && !dockOpen
  const termVisible = dockOpen || dockAnim          // 收起途中内容跟着一起滑下去，滑完再藏

  return (
    <Box ref={wrap} sx={{ position: 'absolute', inset: 0, display: 'flex', minHeight: 0 }}>
      {!exOpen && (
        <Box sx={{ flex: '0 0 40px', zoom, minWidth: 0, borderRight: 1, borderColor: 'divider', bgcolor: 'background.paper', display: 'flex', flexDirection: 'column', alignItems: 'center', pt: 0.6 }}>
          <PanelToggleButton open={false} onClick={() => setExOpen(true)} label="文件栏" placement="right" />
        </Box>
      )}
      <Box ref={exBox} style={{ flex: exFlex(liveEx.current || exW) }} sx={{ minWidth: 0, borderRight: 0, bgcolor: 'background.paper', display: exOpen ? 'block' : 'none', overflow: 'hidden' }}>
        <Box sx={{ height: '100%', zoom, display: searching ? 'none' : 'block' }}>
          <Explorer alias={alias} compact={preview} startFolder={startFolder} cloudPath={info?.cloudPath} active={active && exOpen} connected={connected} onOpen={openFile} onSearch={preview ? undefined : findIn} onTerm={showTerm} onResult={told} />
        </Box>
        {searching > 0 && <Box sx={{ height: '100%', zoom }}><SearchPanel alias={alias} dark={dark} focusKey={searching} onOpen={openAt} onClose={() => setSearching(0)} /></Box>}
      </Box>
      <Splitter dir="v" flush="right" onDragTotal={(_t, _stop, abs) => exDrag(abs)} onDragEnd={exDragEnd} />
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', position: 'relative', overflow: 'hidden' }}>
        <Box sx={{ flex: 1, minHeight: 80, position: 'relative', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : 'transparent') }}>
          <ErrorBoundary name="编辑器"><Suspense fallback={<Box sx={{ p: 3, display: 'flex', gap: 1, alignItems: 'center', color: 'text.secondary' }}><CircularProgress size={16} />正在加载编辑器…</Box>}>
            <EditorPanel alias={alias} compact={preview} req={req} visible={active} connected={connected} dark={dark} dockOpen={dockOpen} onOpenDock={linux ? undefined : openDock} onRun={preview ? undefined : runLine} />
          </Suspense></ErrorBoundary>
          {/* Linux 的恢复按钮放在工作区，日志和曲线也要给它留出状态栏。 */}
          {log && <Box sx={{ position: 'absolute', inset: 0, bottom: showRestore ? 22 : 0, zoom }}><LogPane alias={alias} path={log.path} name={log.name} active={active} onClose={() => setLog(null)} /></Box>}
          {curves && <Box sx={{ position: 'absolute', inset: 0, bottom: showRestore ? 22 : 0, zoom }}><ErrorBoundary name="曲线"><CurvesPane alias={alias} path={curves.path} active={active} onClose={() => setCurves(null)} /></ErrorBoundary></Box>}
          {showRestore && (
            <ButtonBase aria-label="展开终端" onClick={openDock} sx={{ position: 'absolute', right: 6, bottom: 1, zoom, height: 20, width: 60, borderRadius: 1, fontSize: 12, fontWeight: 600, color: 'primary.main', bgcolor: 'action.selected', '&:hover, &:focus-visible': { bgcolor: 'action.focus' } }}>
              终端<KeyboardArrowUpRounded sx={{ fontSize: 17 }} />
            </ButtonBase>
          )}
        </Box>
        {dockOpen && !dockAnim && <Splitter dir="h" onDrag={dockDrag} onDragEnd={dockDragEnd} />}
        <Box ref={dock} inert={!dockOpen} style={dockAnim ? { height: dockH ?? initialDockPercentage + '%' } : { flexBasis: dockOpen ? (liveDock.current || (dockH ?? initialDockPercentage + '%')) : 0 }} sx={{ flexGrow: 0, flexShrink: 0, minHeight: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column',
          ...(dockAnim ? { position: 'absolute', left: 0, right: 0, bottom: 0, zIndex: 6, bgcolor: 'background.paper', borderTop: 1, borderColor: 'divider' } : {}) }}>
          <Box sx={{ flex: '0 0 30px', zoom, display: 'flex', alignItems: 'center', px: 0.5 }}>
            <Box onClick={() => setDockOpen(true)} sx={{ px: 1.4, height: '100%', display: 'flex', alignItems: 'center', cursor: 'pointer', fontSize: 12.5, fontWeight: 700, borderBottom: 2, borderColor: 'primary.main' }}>终端</Box>
            <Box sx={{ flex: 1 }} />
            <Box ref={setTabsEl} sx={{ display: 'flex', alignItems: 'center', minWidth: 0, maxWidth: '70%' }} />
            <Tooltip title={dockOpen ? '收起面板' : '展开面板'}><IconButton size="small" onClick={() => setDockOpen((o) => !o)}>{dockOpen ? <KeyboardArrowDownRounded fontSize="small" /> : <KeyboardArrowUpRounded fontSize="small" />}</IconButton></Tooltip>
          </Box>
          <Box sx={{ flex: 1, minHeight: 0, position: 'relative', display: dockOpen || dockAnim ? 'block' : 'none' }}>
            <Box sx={{ position: 'absolute', inset: 0 }}><ErrorBoundary name="终端">{renderTerm(termVisible, active && dockOpen, () => setDockOpen(false), tabsEl, termReq)}</ErrorBoundary></Box>
          </Box>
        </Box>
      </Box>
    </Box>
  )
}
