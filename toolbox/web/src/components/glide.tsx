// 两个公用动画：选中块在几个选项之间滑过去（Glide），列表换顺序 / 删掉一项时其余的平滑移过去（useFlip）
import { Box, type SxProps, type Theme } from '@mui/material'
import { useLayoutEffect, useRef, type ReactNode } from 'react'

import { EASE, MOVE, SLIDE, still } from './motion'

const spots = new Map<string, number[]>()        // memo → 上次停的位置

/** 里面选中的那一项加 data-on="1"，它下面会垫一块底色（pill 定颜色和圆角），换选中时底色滑过去。选项自己不要再画选中底色。
 * memo：同一条选项栏在几个页面里各画了一份（文件页的子标签），给同一个名字，换页时从上一份停的位置接着滑。 */
export function Glide({ children, pill, sx, ms = MOVE.exit, memo, ...rest }: { memo?: string; children: ReactNode; pill: SxProps<Theme>; sx?: SxProps<Theme>; ms?: number; className?: string; role?: string; 'aria-label'?: string }) {
  const box = useRef<HTMLElement | null>(null), bar = useRef<HTMLElement | null>(null)
  const last = useRef('')
  const place = (move: boolean) => {
    const b = bar.current, el = box.current?.querySelector<HTMLElement>('[data-on="1"]')
    if (!b) return
    if (!el || !el.offsetWidth) { b.style.opacity = '0'; last.current = ''; return }      // 没有选中的，或者整块还没显示出来
    const at = [el.offsetLeft, el.offsetTop, el.offsetWidth, el.offsetHeight], k = at.join()
    if (k === last.current) return
    const from = !last.current && memo ? spots.get(memo) : undefined
    if (from && move) { b.style.transition = 'none'; b.style.transform = `translate(${from[0]}px, ${from[1]}px)`; b.style.width = `${from[2]}px`; void b.offsetWidth }
    b.style.transition = move && (last.current || from) && !still() ? `transform ${ms}ms ${EASE}, width ${ms}ms ${EASE}, height ${ms}ms ${EASE}` : 'none'
    b.style.transform = `translate(${at[0]}px, ${at[1]}px)`; b.style.width = `${at[2]}px`; b.style.height = `${at[3]}px`; b.style.opacity = '1'
    last.current = k
    if (memo) spots.set(memo, at)
  }
  useLayoutEffect(() => place(true))
  useLayoutEffect(() => {
    const ro = new ResizeObserver(() => place(false))        // 字体加载完、窗口变宽、从隐藏变显示：直接到位，不滑
    ro.observe(box.current!)
    return () => ro.disconnect()
  }, [])
  return (
    <Box ref={box} sx={[{ position: 'relative', '& [data-on]': { zIndex: 1 } }, ...(Array.isArray(sx) ? sx : [sx])]} {...rest}>
      <Box ref={bar} aria-hidden sx={[{ position: 'absolute', left: 0, top: 0, opacity: 0, pointerEvents: 'none' }, ...(Array.isArray(pill) ? pill : [pill])]} />
      {children}
    </Box>
  )
}

/** 放在列表容器的 ref 上（容器要有 position: relative），直接子元素加 data-flip={唯一名字}；order 变了（换顺序、删掉一项）才动，单纯变高不动。
 * cur：选中的是哪一项。选中项里放一个铺满的 data-mark 当底色，换选中时它从上一项滑过来；底色画在选中项自己里面，所以那一项变高、挪位置时都跟着，不用追。
 * ms：其余的移过去用多久；axis：横着排的列表给 'x'。正被鼠标拖着的那一项（data-drag）不管。 */
export function useFlip<T extends HTMLElement = HTMLDivElement>(order: string, { cur = '', axis = 'y', ms = MOVE.exit }: { cur?: string; axis?: 'x' | 'y'; ms?: number } = {}) {
  const box = useRef<T | null>(null), was = useRef({ order, cur, at: new Map<string, number[]>() })
  const scrolled = axis === 'x' && was.current.order !== order ? box.current?.scrollLeft ?? 0 : 0      // 滚到头时关掉一项，浏览器会自己往回滚一截，要在它滚之前记下来
  useLayoutEffect(() => {
    const n = box.current, at = new Map<string, number[]>(), w = was.current
    was.current = { order, cur, at }
    if (!n?.offsetParent) return
    const items = (Array.from(n.children) as HTMLElement[]).filter((c) => c.dataset.flip)
    for (const c of items) at.set(c.dataset.flip!, [c.offsetLeft, c.offsetTop, c.offsetWidth, c.offsetHeight])
    if (still()) return
    const moved = w.order !== order, dx = moved && axis === 'x' ? n.scrollLeft - scrolled : 0
    if (moved) for (const c of items) {
      const now = at.get(c.dataset.flip!)!, old = w.at.get(c.dataset.flip!)
      const d = !old || c.dataset.drag ? 0 : axis === 'x' ? old[0] - now[0] + dx : old[1] - now[1]
      if (d) c.animate([{ transform: axis === 'x' ? `translateX(${d}px)` : `translateY(${d}px)` }, { transform: 'none' }], { duration: ms, easing: EASE })
    }
    if (!cur || !w.cur || cur === w.cur) return
    const before = (k: string) => (moved ? w.at.get(k) || at.get(k) : at.get(k) || w.at.get(k))      // 没换顺序就用此刻的位置：中间可能有卡片变高过
    const from = before(w.cur), to = before(cur), mark = items.find((c) => c.dataset.flip === cur)?.querySelector<HTMLElement>(':scope > [data-mark]')
    if (from && to && mark && to[2] && to[3]) mark.animate([{ transformOrigin: '0 0', transform: `translate(${from[0] - to[0]}px, ${from[1] - to[1]}px) scale(${from[2] / to[2]}, ${from[3] / to[3]})` }, { transformOrigin: '0 0', transform: 'none' }], { duration: SLIDE, easing: EASE })
  })
  return box
}

/** 完成的对勾：圆先亮起来，勾再画出来。 */
export function DoneTick({ size = 22, label = '完成' }: { size?: number; label?: string }) {
  return (
    <svg className="mj-tick" width={size} height={size} viewBox="0 0 24 24" role="img" aria-label={label} style={{ display: 'block', flexShrink: 0 }}>
      <circle cx="12" cy="12" r="10" fill="currentColor" />
      <path d="M7.4 12.4l3.1 3.1 6.1-6.4" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" pathLength={1} />
    </svg>
  )
}
