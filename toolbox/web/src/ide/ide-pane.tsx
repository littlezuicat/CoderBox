// 一台主机的“VS Code 式”工作区：左边资源管理器，右上编辑器（标签页），下面是终端，中间的分隔线都能拖。
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import KeyboardArrowUpRounded from '@mui/icons-material/KeyboardArrowUpRounded'
import { Box, ButtonBase, CircularProgress, IconButton, Tooltip, Typography } from '@mui/material'
import { lazy, Suspense, useRef, useState } from 'react'

import type { SysInfo } from '../components/sysinfo-bar'
import Explorer, { SidebarToggleIcon } from './explorer'
import type { OpenReq } from './editor-panel'

const EditorPanel = lazy(() => import('./editor-panel'))           // Monaco 比较大，用到时才加载

const initialDockPercentage = 28

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

function Splitter({ dir, onDrag }: { dir: 'v' | 'h'; onDrag: (d: number) => void }) {
  const down = (e: React.MouseEvent) => {
    e.preventDefault()
    let last = dir === 'v' ? e.clientX : e.clientY
    const move = (m: MouseEvent) => { const p = dir === 'v' ? m.clientX : m.clientY; onDrag(p - last); last = p }
    const up = () => { window.removeEventListener('mousemove', move); document.body.style.cursor = '' }
    document.body.style.cursor = dir === 'v' ? 'col-resize' : 'row-resize'
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', up, { once: true })
  }
  return <Box onMouseDown={down} sx={{ flex: dir === 'v' ? '0 0 4px' : '0 0 4px', cursor: dir === 'v' ? 'col-resize' : 'row-resize', bgcolor: 'divider', opacity: 0.5, '&:hover': { bgcolor: 'primary.main', opacity: 1 }, transition: 'background-color .15s' }} />
}

export default function IdePane({ alias, active, dark, info, preview = false, initialFile, renderTerm, onResult }: {
  alias: string; active: boolean; dark: boolean; info?: SysInfo | null; preview?: boolean; initialFile?: string
  renderTerm: (visible: boolean, collapse: () => void, tabsSlot: HTMLElement | null, req: { dir: string; n: number } | null) => React.ReactNode; onResult?: (alias: string, ok: boolean, conn: boolean, err?: string) => void
}) {
  const [exW, setExW] = useState(preview ? 164 : 250)
  const [exOpen, setExOpen] = useState(true)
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
          <Tooltip title="展开文件栏" placement="right">
            <ButtonBase
              aria-label="展开文件栏"
              onClick={() => setExOpen(true)}
              sx={{
                display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
                gap: 0.4, px: 0.5, py: 0.7, borderRadius: 1.5, color: 'text.secondary',
                '&:hover': { color: 'text.primary', bgcolor: 'action.hover' },
              }}
            >
              <SidebarToggleIcon open={false} />
              <Typography sx={{ fontSize: 11, fontWeight: 600, lineHeight: 1.1, whiteSpace: 'nowrap' }}>展开</Typography>
            </ButtonBase>
          </Tooltip>
        </Box>
      )}
      <Box sx={{ flex: `0 0 ${exW}px`, minWidth: 0, borderRight: 0, bgcolor: 'background.paper', display: exOpen ? 'block' : 'none' }}>
        <Explorer alias={alias} compact={preview} startFolder={startFolder} cloudPath={info?.cloudPath} active={active && exOpen} onCollapse={() => setExOpen(false)} onOpen={(p) => setReq({ path: p, n: ++n.current })} onTerm={(d) => { setDockOpen(true); setTermReq({ dir: d, n: ++nt.current }) }} onResult={(ok, conn, err) => onResult?.(alias, ok, conn, err)} />
      </Box>
      {exOpen && <Splitter dir="v" onDrag={(d) => setExW((w) => clamp(w + d, 160, 520))} />}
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
