// 一台主机的“VS Code 式”工作区：左边资源管理器，右上编辑器（标签页），下面是终端，中间的分隔线都能拖。
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import { alpha, Box, CircularProgress, IconButton, Tooltip } from '@mui/material'
import { lazy, Suspense, useRef, useState } from 'react'

import type { SysInfo } from '../components/sysinfo-bar'
import Explorer from './explorer'
import PanelToggleButton from './panel-toggle'
import type { OpenReq } from './editor-panel'

const EditorPanel = lazy(() => import('./editor-panel'))           // Monaco 比较大，用到时才加载

const initialDockPercentage = 28

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

// 可拖的分隔条（样子仿 VS Code 的 sash）：两条细线夹着中间三个小点，提示“这里可以拽”。
// onDrag = 每次移动的增量；onDragTotal = 从按下到现在的总位移（做“卡住再拽才收起”用），回调里的 stop() 可以立刻结束这次拖动。
function Splitter({ dir, onDrag, onDragStart, onDragTotal }: { dir: 'v' | 'h'; onDrag?: (d: number) => void; onDragStart?: () => void; onDragTotal?: (total: number, stop: () => void) => void }) {
  const down = (e: React.MouseEvent) => {
    e.preventDefault()
    onDragStart?.()
    const at = (m: { clientX: number; clientY: number }) => (dir === 'v' ? m.clientX : m.clientY)
    const start = at(e)
    let last = start
    const stop = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); document.body.style.cursor = '' }
    const move = (m: MouseEvent) => { const p = at(m); onDrag?.(p - last); last = p; onDragTotal?.(p - start, stop) }
    document.body.style.cursor = dir === 'v' ? 'col-resize' : 'row-resize'
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', stop)
  }
  const v = dir === 'v'
  const line = '1px solid'
  return (
    <Box onMouseDown={down} sx={{
      flex: '0 0 8px', position: 'relative', cursor: v ? 'col-resize' : 'row-resize', boxSizing: 'border-box',
      [v ? 'borderLeft' : 'borderTop']: line, [v ? 'borderRight' : 'borderBottom']: line, borderColor: 'divider',
      transition: 'border-color .15s, background-color .15s',
      '& .grip i': { bgcolor: 'text.disabled', transition: 'background-color .15s' },
      '&:hover': { borderColor: 'primary.main', bgcolor: (th) => alpha(th.palette.primary.main, 0.08) },
      '&:hover .grip i': { bgcolor: 'primary.main' },
    }}>
      <Box className="grip" sx={{ position: 'absolute', top: '50%', left: '50%', transform: 'translate(-50%,-50%)', display: 'flex', flexDirection: v ? 'column' : 'row', gap: '3px', pointerEvents: 'none' }}>
        {[0, 1, 2].map((i) => <Box key={i} component="i" sx={{ width: 3, height: 3, borderRadius: '50%' }} />)}
      </Box>
    </Box>
  )
}

const MIN_EX = 160, MAX_EX = 520, COLLAPSE_PULL = 70      // 文件栏最窄 160；再往左拽超过 70 像素才收起（中间是“卡住”的手感）

export default function IdePane({ alias, active, dark, info, preview = false, initialFile, renderTerm, onResult }: {
  alias: string; active: boolean; dark: boolean; info?: SysInfo | null; preview?: boolean; initialFile?: string
  renderTerm: (visible: boolean, collapse: () => void, tabsSlot: HTMLElement | null, req: { dir: string; n: number } | null) => React.ReactNode; onResult?: (alias: string, ok: boolean, conn: boolean, err?: string) => void
}) {
  const [exW, setExW] = useState(preview ? 164 : 250)
  const [exOpen, setExOpen] = useState(true)
  const exStartW = useRef(0)
  const [dockH, setDockH] = useState<number | undefined>(preview ? undefined : 280)
  const [dockOpen, setDockOpen] = useState(true)
  const [req, setReq] = useState<OpenReq>(initialFile ? { path: initialFile, n: 0 } : null)
  const n = useRef(0)
  const [termReq, setTermReq] = useState<{ dir: string; n: number } | null>(null)       // 文件树里“在此打开终端”：展开终端面板，新开一个会话并 cd 过去
  const nt = useRef(0)
  const wrap = useRef<HTMLDivElement>(null)
  const [tabsEl, setTabsEl] = useState<HTMLElement | null>(null)       // 终端会话标签放在面板标题行的右侧

  const startFolder = initialFile?.slice(0, initialFile.lastIndexOf('/'))
  const termVisible = active && dockOpen

  return (
    <Box ref={wrap} sx={{ position: 'absolute', inset: 0, display: active ? 'flex' : 'none', minHeight: 0 }}>
      {!exOpen && (
        <Box sx={{ flex: '0 0 40px', minWidth: 0, borderRight: 1, borderColor: 'divider', bgcolor: 'background.paper', display: 'flex', flexDirection: 'column', alignItems: 'center', pt: 0.6 }}>
          <PanelToggleButton open={false} onClick={() => setExOpen(true)} label="文件栏" placement="right" />
        </Box>
      )}
      <Box sx={{ flex: `0 0 ${exW}px`, minWidth: 0, borderRight: 0, bgcolor: 'background.paper', display: exOpen ? 'block' : 'none' }}>
        <Explorer alias={alias} compact={preview} startFolder={startFolder} cloudPath={info?.cloudPath} active={active && exOpen} onOpen={(p) => setReq({ path: p, n: ++n.current })} onTerm={(d) => { setDockOpen(true); setTermReq({ dir: d, n: ++nt.current }) }} onResult={(ok, conn, err) => onResult?.(alias, ok, conn, err)} />
      </Box>
      {exOpen
        ? <Splitter dir="v" onDragStart={() => { exStartW.current = exW }} onDragTotal={(t, stop) => {
          const raw = exStartW.current + t
          if (raw >= MIN_EX) setExW(Math.min(raw, MAX_EX))
          else if (raw > MIN_EX - COLLAPSE_PULL) setExW(MIN_EX)                  // 卡在最窄，不动
          else { stop(); setExOpen(false) }                                      // 再往左拽过了阈值：收起
        }} />
        : <Splitter dir="v" onDragTotal={(t, stop) => { if (t > COLLAPSE_PULL) { stop(); setExOpen(true) } }} />}
      <Box sx={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <Box sx={{ flex: 1, minHeight: 80, bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : 'transparent') }}>
          <Suspense fallback={<Box sx={{ p: 3, display: 'flex', gap: 1, alignItems: 'center', color: 'text.secondary' }}><CircularProgress size={16} />正在加载编辑器…</Box>}>
            <EditorPanel alias={alias} compact={preview} req={req} visible={active} dark={dark} info={info} />
          </Suspense>
        </Box>
        {dockOpen && <Splitter dir="h" onDrag={(delta) => {
          const workspaceHeight = wrap.current?.clientHeight || 700
          setDockH((height) => clamp((height ?? workspaceHeight * initialDockPercentage / 100) - delta, 90, workspaceHeight - 140))
        }} />}
        <Box sx={{ flexGrow: 0, flexShrink: 0, flexBasis: dockOpen ? (dockH ?? initialDockPercentage + '%') : 30, minHeight: 0, display: 'flex', flexDirection: 'column', borderTop: dockOpen ? 0 : 1, borderColor: 'divider' }}>
          <Box sx={{ flex: '0 0 30px', display: 'flex', alignItems: 'center', px: 0.5 }}>
            <Box onClick={() => setDockOpen(true)} sx={{ px: 1.4, height: '100%', display: 'flex', alignItems: 'center', cursor: 'pointer', fontSize: 12.5, fontWeight: 700, borderBottom: 2, borderColor: 'primary.main' }}>终端</Box>
            <Box sx={{ flex: 1 }} />
            <Box ref={setTabsEl} sx={{ display: 'flex', alignItems: 'center', minWidth: 0, maxWidth: '70%' }} />
            <Tooltip title={dockOpen ? '收起面板' : '展开面板'}><IconButton size="small" onClick={() => setDockOpen((o) => !o)}>{dockOpen ? <KeyboardArrowDownRounded fontSize="small" /> : <KeyboardArrowUpRounded fontSize="small" />}</IconButton></Tooltip>
          </Box>
          <Box sx={{ flex: 1, minHeight: 0, position: 'relative', display: dockOpen ? 'block' : 'none' }}>
            <Box sx={{ position: 'absolute', inset: 0 }}>{renderTerm(termVisible, () => setDockOpen(false), tabsEl, termReq)}</Box>
          </Box>
        </Box>
      </Box>
    </Box>
  )
}
