// 编辑器的标签条：圆角小块，当前那个有底色；按住左右拖换位置；开多了左右滚（滚轮直接滚，滚动条不占高度），当前标签总在看得到的地方；重名的后面带上所在文件夹
import CloseRounded from '@mui/icons-material/CloseRounded'
import ClearAllRounded from '@mui/icons-material/ClearAllRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import TabUnselectedRounded from '@mui/icons-material/TabUnselectedRounded'
import { alpha, Box } from '@mui/material'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'

import { ActMenu } from './act-menu'
import FileIcon from './file-icon'
import { useFlip } from '../components/glide'
import { EASE, SLIDE, still } from '../components/motion'
import { winPath } from '../pages/ssh/shared'

const base = (p: string) => p.split('/').pop() || p
export type Tab = { path: string; dirty: boolean; gone?: boolean }      // gone：服务器上已经没有这个文件了，名字划掉

export function TabStrip({ tabs: all, cur, dark, local, onShow, onClose, onOrder }: { local?: boolean; tabs: Tab[]; cur: string; dark: boolean; onShow: (path: string) => void; onClose: (paths: string[]) => void; onOrder: (paths: string[]) => void }) {
  const [order, setOrder] = useState<string[] | null>(null)          // 拖动途中的临时顺序，松手才交给外面
  const rank = (p: string) => { const i = order!.indexOf(p); return i < 0 ? 1e9 : i }
  const tabs = order ? [...all].sort((a, b) => rank(a.path) - rank(b.path)) : all
  const strip = useFlip(tabs.map((t) => t.path).join('\n'), { cur, axis: 'x', ms: SLIDE })
  const drag = useRef<{ path: string; place: () => void } | null>(null)
  useLayoutEffect(() => drag.current?.place())                       // 旁边的让了位，拖着的那个还要停在鼠标底下
  const stopDrag = useRef<() => void>(() => {})
  useEffect(() => () => stopDrag.current(), [])
  // 拖动：被拖的跟着鼠标走（直接改样式，不重画），前沿压过旁边那个的一半就换位；拖到两头会自己滚
  const grab = (e: React.MouseEvent<HTMLElement>, path: string) => {
    if (e.button !== 0 || all.length < 2 || (e.target as HTMLElement).closest('.x')) return
    const n = strip.current!, el = e.currentTarget, x0 = e.clientX, left0 = el.offsetLeft, scroll0 = n.scrollLeft, zoom = n.getBoundingClientRect().width / n.offsetWidth || 1
    let x = x0, raf = 0, now: string[] | null = null
    const others = () => (Array.from(n.children) as HTMLElement[]).filter((c) => c !== el)
    const want = () => {
      const last = n.lastElementChild as HTMLElement
      return Math.max(0, Math.min(last.offsetLeft + last.offsetWidth - el.offsetWidth, left0 + (x - x0) / zoom + n.scrollLeft - scroll0))
    }
    const place = () => { el.style.translate = `${want() - el.offsetLeft}px 0` }
    const step = () => {
      raf = 0
      if (!el.isConnected) { stop(); return }
      const r = n.getBoundingClientRect(), push = x < r.left + 24 ? -8 : x > r.right - 24 ? 8 : 0, was = n.scrollLeft
      if (push) n.scrollLeft += push
      const l = want(), next = others().filter((c) => (c.offsetLeft < el.offsetLeft ? c.offsetLeft + c.offsetWidth / 2 < l : c.offsetLeft + c.offsetWidth / 2 < l + el.offsetWidth)).length
      const list = now!.filter((p) => p !== path); list.splice(next, 0, path)
      if (list.join('\n') !== now!.join('\n')) { now = list; flushSync(() => setOrder(list)) }
      place()
      if (n.scrollLeft !== was) raf = requestAnimationFrame(step)
    }
    const move = (m: MouseEvent) => {
      x = m.clientX
      if (!(m.buttons & 1)) { stop(); return }                       // 在窗口外面松的手
      if (!now) {
        if (Math.abs(x - x0) < 5) return
        now = all.map((t) => t.path); el.dataset.drag = '1'; drag.current = { path, place }
        flushSync(() => { setOrder(now); onShow(path) })
      }
      if (!raf) raf = requestAnimationFrame(step)
    }
    const stop = () => {
      window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); cancelAnimationFrame(raf); stopDrag.current = () => {}
      if (!now) return
      const at = el.style.translate
      drag.current = null; delete el.dataset.drag; el.style.translate = ''
      if (el.isConnected && !still()) el.animate([{ translate: at }, { translate: '0px 0' }], { duration: SLIDE, easing: EASE })
      onOrder(now); setOrder(null)
    }
    stopDrag.current = stop
    window.addEventListener('mousemove', move); window.addEventListener('mouseup', stop)
  }
  const [menu, setMenu] = useState<{ x: number; y: number; path: string } | null>(null)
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
      const l = t.offsetLeft, r = l + t.offsetWidth
      if (l < n.scrollLeft) n.scrollLeft = l - 24; else if (r > n.scrollLeft + n.clientWidth) n.scrollLeft = r - n.clientWidth + 24
    }
    const ro = new ResizeObserver(seek); ro.observe(n)          // 挂上时就会先跑一次
    return () => ro.disconnect()
  }, [cur, tabs.length])
  const seen = new Map<string, number>()
  tabs.forEach((t) => seen.set(base(t.path), (seen.get(base(t.path)) || 0) + 1))
  const others = menu ? tabs.filter((t) => t.path !== menu.path).map((t) => t.path) : []
  return (
    <>
      <Box ref={strip} role="tablist" sx={{ position: 'relative', display: 'flex', alignItems: 'center', gap: '3px', px: 0.6, flex: '1 1 0', minWidth: 0, overflow: 'auto hidden', scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' } }}>
        {tabs.map((t) => {
          const on = t.path === cur, name = base(t.path)
          return (
            <Box key={t.path} className="mj-tab lg-tab-item" role="tab" aria-selected={on} data-cur={on || undefined} data-flip={t.path} title={t.path} onClick={() => onShow(t.path)}
              onMouseDown={(e) => { if (e.button === 1) e.preventDefault(); else grab(e, t.path) }} onAuxClick={(e) => { if (e.button === 1) onClose([t.path]) }}
              onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); setMenu({ x: e.clientX, y: e.clientY, path: t.path }) }}
              sx={{ position: 'relative', isolation: 'isolate', display: 'flex', alignItems: 'center', height: 27, pl: 0.9, pr: 0.5, borderRadius: 2, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap', fontSize: 13, flexShrink: 0, transition: 'background-color .12s, color .12s',
                bgcolor: 'transparent', '&[data-drag]': { bgcolor: 'background.default', zIndex: 2 }, color: on ? 'text.primary' : 'text.secondary',
                '&:hover': on ? {} : { bgcolor: 'action.hover', color: 'text.primary' }, '&:hover .x, &[data-cur] .x': { opacity: 1 } }}>
              {on && <Box data-mark aria-hidden sx={{ position: 'absolute', inset: 0, zIndex: -1, borderRadius: 2, pointerEvents: 'none', bgcolor: (th) => alpha(th.palette.primary.main, dark ? 0.24 : 0.12) }} />}
              <FileIcon name={name} dark={dark} mr={0.6} />
              <Box component="span" sx={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', textDecoration: t.gone ? 'line-through' : 'none' }}>{name}</Box>
              {(seen.get(name) || 0) > 1 && <Box component="span" sx={{ ml: 0.7, maxWidth: 110, overflow: 'hidden', textOverflow: 'ellipsis', fontSize: 11.5, color: 'text.disabled' }}>{t.path.split('/').slice(-2, -1)[0]}</Box>}
              <Box className="x" role="button" aria-label="关闭" onClick={(e) => { e.stopPropagation(); onClose([t.path]) }}
                sx={{ ml: 0.4, width: 18, height: 18, borderRadius: 1.2, display: 'flex', alignItems: 'center', justifyContent: 'center', opacity: t.dirty ? 1 : 0, transition: 'opacity .12s', '& .c': { display: t.dirty ? 'none' : 'block' }, '&:hover': { bgcolor: 'action.selected', '& .c': { display: 'block' }, '& .d': { display: 'none' } } }}>
                {t.dirty && <Box className="d" sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: 'primary.main' }} />}
                <CloseRounded className="c" sx={{ fontSize: 14 }} />
              </Box>
            </Box>
          )
        })}
      </Box>
      <ActMenu at={menu} onClose={() => setMenu(null)} groups={[
        [{ icon: CloseRounded, label: '关闭', run: () => onClose([menu!.path]) }, { icon: TabUnselectedRounded, label: '关闭其他', disabled: !others.length, run: () => onClose(others) }, { icon: ClearAllRounded, label: '全部关闭', run: () => onClose([...others, menu!.path]) }],
        [{ icon: ContentCopyRounded, label: '复制路径', run: () => void navigator.clipboard?.writeText(local ? winPath(menu!.path) : menu!.path) }],
      ]} />
    </>
  )
}
