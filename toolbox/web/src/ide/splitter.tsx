import { Box } from '@mui/material'

// 可拖的分隔条。
// onDrag = 每次移动的增量；onDragTotal = 从按下到现在的总位移（做“卡住再拽才收起”用），回调里的 stop() 可以立刻结束这次拖动。
export function Splitter({ dir, onDrag, onDragStart, onDragEnd, onDragTotal }: { dir: 'v' | 'h'; onDrag?: (d: number) => void; onDragStart?: () => void; onDragEnd?: () => void; onDragTotal?: (total: number, stop: () => void, abs: number) => void }) {
  const down = (e: React.MouseEvent) => {
    e.preventDefault()
    onDragStart?.()
    const at = (m: { clientX: number; clientY: number }) => (dir === 'v' ? m.clientX : m.clientY)
    const start = at(e)
    let last = start
    const stop = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); document.body.style.cursor = ''; onDragEnd?.() }
    const move = (m: MouseEvent) => { const p = at(m); onDrag?.(p - last); last = p; onDragTotal?.(p - start, stop, p) }
    document.body.style.cursor = dir === 'v' ? 'col-resize' : 'row-resize'
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', stop)
  }
  return <Box onMouseDown={down} sx={{ flex: '0 0 4px', cursor: dir === 'v' ? 'col-resize' : 'row-resize', bgcolor: 'divider', opacity: 0.5, '&:hover': { bgcolor: 'primary.main', opacity: 1 }, transition: 'background-color .15s' }} />
}

