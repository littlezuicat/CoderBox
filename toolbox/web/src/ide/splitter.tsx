import { Box } from '@mui/material'
import { useState } from 'react'

// 可拖的分隔条。
// onDrag = 每次移动的增量；onDragTotal = 从按下到现在的总位移（做“卡住再拽才收起”用），回调里的 stop() 可以立刻结束这次拖动。
export function Splitter({ dir, className, flush, onDrag, onDragStart, onDragEnd, onDragTotal }: { dir: 'v' | 'h'; className?: string; flush?: 'left' | 'right'; onDrag?: (d: number) => void; onDragStart?: () => void; onDragEnd?: () => void; onDragTotal?: (total: number, stop: () => void, abs: number) => void }) {
  const [dragging, setDragging] = useState(false)
  const down = (e: React.MouseEvent) => {
    e.preventDefault()
    setDragging(true)
    onDragStart?.()
    const at = (m: { clientX: number; clientY: number }) => (dir === 'v' ? m.clientX : m.clientY)
    const start = at(e)
    let last = start
    const stop = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); document.body.style.cursor = ''; setDragging(false); onDragEnd?.() }
    const move = (m: MouseEvent) => { const p = at(m); onDrag?.(p - last); last = p; onDragTotal?.(p - start, stop, p) }
    document.body.style.cursor = dir === 'v' ? 'col-resize' : 'row-resize'
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', stop)
  }
  // 样子仿 VS Code 的 sash：能抓的区域还是 4px 宽，但看上去只是一条 1px 的细线；鼠标滑上去（或正在拖）线变成主色并加粗一点
  const v = dir === 'v'
  const line = (th: any) => (dragging ? th.palette.primary.main : th.palette.divider)
  // flush：竖线贴着分隔条的哪一边画，取底色交界 / 旁边横线起点的那一边。画在正中间的话，会露出一条缝，和横线也接不上
  return (
    <Box className={className} data-dragging={dragging ? '1' : undefined} onMouseDown={down} sx={{
      flex: '0 0 4px', position: 'relative', cursor: v ? 'col-resize' : 'row-resize',
      '&::before': {
        content: '""', position: 'absolute', transition: 'background-color .12s, width .12s, height .12s',
        ...(v ? { top: 0, bottom: 0, ...(flush === 'left' ? { left: 0 } : flush === 'right' ? { right: 0 } : { left: '50%', transform: 'translateX(-50%)' }), width: dragging ? '2px' : '1px' } : { left: 0, right: 0, top: '50%', height: dragging ? '2px' : '1px', transform: 'translateY(-50%)' }),
        bgcolor: line,
      },
      '&:hover::before': { bgcolor: 'primary.main', ...(v ? { width: '2px' } : { height: '2px' }) },
    }} />
  )
}
