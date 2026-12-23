import KeyboardArrowLeftRounded from '@mui/icons-material/KeyboardArrowLeftRounded'
import KeyboardArrowRightRounded from '@mui/icons-material/KeyboardArrowRightRounded'
import { Box } from '@mui/material'
import { useState } from 'react'

import { EASE } from '../components/motion'

// 可拖的分隔条。
// onDrag = 每次移动的增量；onDragTotal = 从按下到现在的总位移（做“卡住再拽才收起”用），回调里的 stop() 可以立刻结束这次拖动。
// grip = 正中间的把手：点一下收起/展开左边那一栏，按住拖和拖分隔条一样。
export function Splitter({ dir, onDrag, onDragStart, onDragEnd, onDragTotal, grip }: { dir: 'v' | 'h'; onDrag?: (d: number) => void; onDragStart?: () => void; onDragEnd?: () => void; onDragTotal?: (total: number, stop: () => void, abs: number) => void; grip?: { open: boolean; label: string; onToggle: () => void } }) {
  const [dragging, setDragging] = useState(false)
  const down = (e: React.MouseEvent) => {
    if (e.button !== 0) return
    e.preventDefault()
    const onGrip = !!(e.target as HTMLElement).closest('[data-grip]')
    const at = (m: { clientX: number; clientY: number }) => (dir === 'v' ? m.clientX : m.clientY)
    const start = at(e)
    let last = start, moving = false
    const begin = () => { moving = true; setDragging(true); onDragStart?.(); document.body.style.cursor = dir === 'v' ? 'col-resize' : 'row-resize' }
    const stop = () => {
      window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); document.body.style.cursor = ''
      if (moving) { setDragging(false); onDragEnd?.() } else if (onGrip) grip?.onToggle()
    }
    const move = (m: MouseEvent) => {
      const p = at(m)
      if (!moving) { if (Math.abs(p - start) < 4) return; begin() }           // 按在把手上手抖一两个像素不算拖
      onDrag?.(p - last); last = p; onDragTotal?.(p - start, stop, p)
    }
    if (!onGrip) begin()
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', stop)
  }
  // 样子仿 VS Code 的 sash：能抓的区域还是 4px 宽，但看上去只是一条 1px 的细线；鼠标滑上去（或正在拖）线变成主色并加粗一点
  const v = dir === 'v'
  const line = (th: any) => (dragging ? th.palette.primary.main : th.palette.divider)
  const tip = grip && `${grip.open ? '收起' : '展开'}${grip.label}`
  return (
    <Box onMouseDown={down} sx={{
      flex: '0 0 4px', position: 'relative', cursor: v ? 'col-resize' : 'row-resize', ...(grip && { zIndex: 6 }),
      '&::before': {
        content: '""', position: 'absolute', transition: 'background-color .12s, width .12s, height .12s',
        ...(v ? { top: 0, bottom: 0, left: '50%', width: dragging ? '2px' : '1px', transform: 'translateX(-50%)' } : { left: 0, right: 0, top: '50%', height: dragging ? '2px' : '1px', transform: 'translateY(-50%)' }),
        bgcolor: line,
      },
      '&:hover::before': { bgcolor: 'primary.main', ...(v ? { width: '2px' } : { height: '2px' }) },
    }}>
      {grip && (
        <Box data-grip role="button" tabIndex={0} aria-label={tip} aria-expanded={grip.open} title={tip}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); grip.onToggle() } }}
          sx={(th) => ({ position: 'absolute', top: '50%', left: '50%', width: 13, height: 46, transform: 'translate(-50%, -50%)', borderRadius: '7px', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center',
            border: '1px solid', borderColor: th.palette.mode === 'dark' ? '#4a4e66' : '#cfd2d8', bgcolor: th.palette.mode === 'dark' ? '#373a50' : '#ffffff', color: 'text.secondary', transition: `color .15s, border-color .15s, height .2s ${EASE}`,
            '& svg': { fontSize: 15, mx: '-2px' }, '&:hover, &:focus-visible': { color: 'primary.main', borderColor: 'primary.main', height: 54 } })}>
          {grip.open ? <KeyboardArrowLeftRounded /> : <KeyboardArrowRightRounded />}
        </Box>
      )}
    </Box>
  )
}
