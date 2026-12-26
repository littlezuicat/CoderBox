// 编辑器的标签条：圆角小块，当前那个有底色；开多了左右滚（滚轮直接滚，滚动条不占高度），当前标签总在看得到的地方；重名的后面带上所在文件夹
import CloseRounded from '@mui/icons-material/CloseRounded'
import ClearAllRounded from '@mui/icons-material/ClearAllRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import TabUnselectedRounded from '@mui/icons-material/TabUnselectedRounded'
import { alpha, Box } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { ActMenu } from './act-menu'
import FileIcon from './file-icon'
import { winPath } from '../pages/ssh/shared'

const base = (p: string) => p.split('/').pop() || p
export type Tab = { path: string; dirty: boolean; gone?: boolean }      // gone：服务器上已经没有这个文件了，名字划掉

export function TabStrip({ tabs, cur, dark, local, onShow, onClose }: { local?: boolean; tabs: Tab[]; cur: string; dark: boolean; onShow: (path: string) => void; onClose: (paths: string[]) => void }) {
  const strip = useRef<HTMLDivElement>(null)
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
      const l = t.offsetLeft - n.offsetLeft, r = l + t.offsetWidth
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
      <Box ref={strip} role="tablist" sx={{ display: 'flex', alignItems: 'center', gap: '3px', px: 0.6, flex: '1 1 0', minWidth: 0, overflow: 'auto hidden', scrollbarWidth: 'none', '&::-webkit-scrollbar': { display: 'none' } }}>
        {tabs.map((t) => {
          const on = t.path === cur, name = base(t.path)
          return (
            <Box key={t.path} className="mj-tab lg-tab-item" role="tab" aria-selected={on} data-cur={on || undefined} title={t.path} onClick={() => onShow(t.path)}
              onMouseDown={(e) => { if (e.button === 1) e.preventDefault() }} onAuxClick={(e) => { if (e.button === 1) onClose([t.path]) }}
              onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); setMenu({ x: e.clientX, y: e.clientY, path: t.path }) }}
              sx={{ display: 'flex', alignItems: 'center', height: 27, pl: 0.9, pr: 0.5, borderRadius: 2, cursor: 'pointer', userSelect: 'none', whiteSpace: 'nowrap', fontSize: 13, flexShrink: 0, transition: 'background-color .12s, color .12s',
                bgcolor: on ? (th) => alpha(th.palette.primary.main, dark ? 0.24 : 0.12) : 'transparent', color: on ? 'text.primary' : 'text.secondary',
                '&:hover': on ? {} : { bgcolor: 'action.hover', color: 'text.primary' }, '&:hover .x, &[data-cur] .x': { opacity: 1 } }}>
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
