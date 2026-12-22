// 两个公用动画：选中块在几个选项之间滑过去（Glide），列表换顺序 / 删掉一项时其余的平滑移过去（useFlip）
import { Box, type SxProps, type Theme } from '@mui/material'
import { useLayoutEffect, useRef, type ReactNode } from 'react'

const spots = new Map<string, number[]>()        // memo → 上次停的位置
const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/** 里面选中的那一项加 data-on="1"，它下面会垫一块底色（pill 定颜色和圆角），换选中时底色滑过去。选项自己不要再画选中底色。
 * memo：同一条选项栏在几个页面里各画了一份（文件页的子标签），给同一个名字，换页时从上一份停的位置接着滑。 */
export function Glide({ children, pill, sx, ms = 260, memo, ...rest }: { memo?: string; children: ReactNode; pill: SxProps<Theme>; sx?: SxProps<Theme>; ms?: number; role?: string; 'aria-label'?: string }) {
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
    b.style.transition = move && (last.current || from) && !still() ? `transform ${ms}ms cubic-bezier(.3,1.2,.4,1), width ${ms}ms cubic-bezier(.3,1.2,.4,1), height ${ms}ms` : 'none'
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

/** 放在列表容器的 ref 上，直接子元素加 data-flip={唯一名字}；order 变了（换顺序、删掉一项）才动，单纯变高不动。 */
export function useFlip<T extends HTMLElement = HTMLDivElement>(order: string) {
  const box = useRef<T | null>(null), was = useRef({ order, top: new Map<string, number>() })
  useLayoutEffect(() => {
    const n = box.current, top = new Map<string, number>()
    if (!n?.offsetParent) { was.current = { order, top }; return }
    const move = was.current.order !== order && !still()
    for (const c of Array.from(n.children) as HTMLElement[]) {
      const k = c.dataset.flip
      if (!k) continue
      top.set(k, c.offsetTop)
      const old = was.current.top.get(k)
      if (move && old !== undefined && old !== c.offsetTop) c.animate([{ transform: `translateY(${old - c.offsetTop}px)` }, { transform: 'none' }], { duration: 260, easing: 'cubic-bezier(.2,.8,.2,1)' })
    }
    was.current = { order, top }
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
