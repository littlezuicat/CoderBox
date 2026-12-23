// 从一个按钮里冒出来的小面板：像水滴一样从按钮的位置长出来，点别处或再点一下按钮就缩回去。顶栏图标和左下角头像都用它。
// 开着的时候不挡外面：点别处那一下照常生效（比如直接切主机），不用点两次（用户定的）
// 这个动画是用户挑定的，不跟 motion.tsx 的「展开」走：试过展开、加快、放柔三版都不如它，别再改
import { Grow, Popover, type PopoverActions, type PopoverProps, type SxProps, type Theme } from '@mui/material'
import { useEffect, useRef, type ReactNode } from 'react'

import { quiet } from './motion'

// 单独放一个容器：弹窗组件会把同一容器里的其他内容标成对读屏软件隐藏，放在 body 下整个界面都会被标上
let layer: HTMLElement | null = null
const bubbleLayer = () => layer || (layer = document.body.appendChild(document.createElement('div')))

export function Bubble({ anchor, onClose, up = false, align = 'center', width, sx, label, children }: {
  anchor: HTMLElement | null; onClose: () => void; up?: boolean; align?: 'left' | 'center'; width?: number; sx?: SxProps<Theme>; label: string; children: ReactNode
}) {
  const act = useRef<PopoverActions>(null)
  // 开着的时候顶栏图标可能增减（远控连上、出现新版本），跟着按钮挪
  useEffect(() => {
    if (!anchor) return
    const ro = new ResizeObserver(() => act.current?.updatePosition())
    for (let el = anchor.closest('[role=toolbar]'); el && el !== document.body && el.clientHeight < 80; el = el.parentElement) for (const c of [el, ...(el.parentElement?.children || [])]) ro.observe(c)
    return () => ro.disconnect()
  }, [anchor])
  const close = useRef(onClose); close.current = onClose
  useEffect(() => {
    if (!anchor) return
    const inApp = (t: EventTarget | null) => t instanceof Node && !!document.getElementById('root')?.contains(t)      // 面板里再弹出来的菜单不在 #root 里，不算点外面
    const down = (e: PointerEvent) => { if (inApp(e.target) && !anchor.contains(e.target as Node)) close.current() }
    // 再点一下按钮是收起：这一下不再传给按钮，不然它又给打开了
    const click = (e: MouseEvent) => { if (anchor.contains(e.target as Node)) { e.stopPropagation(); close.current() } }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); close.current() } }
    window.addEventListener('pointerdown', down, true); window.addEventListener('click', click, true); window.addEventListener('keydown', key, true)
    return () => { window.removeEventListener('pointerdown', down, true); window.removeEventListener('click', click, true); window.removeEventListener('keydown', key, true) }
  }, [anchor])
  // 从按钮长出来：先是一小团圆的，过一点头再收住；收起走 MUI 自带的缩回
  // 位移、透明度和圆角分成两段动画：圆角只能由主线程画，写在一起会拖着整段都走主线程
  const grow = (n: HTMLElement) => {
    quiet()
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const how = { duration: 340, easing: 'cubic-bezier(.3,.7,.25,1)' }
    n.animate([
      { transform: 'scale(.18, .1)', opacity: 0 },
      { opacity: 1, offset: 0.35 },
      { transform: 'scale(1.02, 1.03)', opacity: 1, offset: 0.72 },
      { transform: 'none', opacity: 1 },
    ], how)
    n.animate([{ borderRadius: '80px' }, { borderRadius: '22px', offset: 0.72 }, { borderRadius: '14px' }], how)
    const inner = n.firstElementChild as HTMLElement | null
    inner?.animate([{ opacity: 0 }, { opacity: 0, offset: 0.3 }, { opacity: 1 }], { duration: 300, easing: 'ease-out' })
  }
  const macGlass = typeof document !== 'undefined' && document.documentElement.dataset.macGlass === '1'
  const slotProps: PopoverProps['slotProps'] = {
    paper: { 'aria-label': label, sx: [{ borderRadius: macGlass ? '16px' : '14px', width, maxWidth: 'calc(100vw - 24px)', mt: up ? -0.8 : '9px', overflow: 'hidden auto', pointerEvents: 'auto',
      // 顶栏中间是从网页上挖掉的一块（交给系统拖窗口），阴影画不进去，会切出一道直边：往下冒的面板不往上投影，也别压到顶栏（macOS 无挖洞，保留四周完整柔和玻璃光晕）
      ...(!up && !macGlass && { clipPath: 'inset(-2px -48px -48px)' }) }, ...(Array.isArray(sx) ? sx : [sx])] } as any,
    transition: { onEnter: grow, onExit: () => quiet(200), timeout: { enter: 200, exit: 150 } } as any,
  }
  return (
    <Popover open={!!anchor} anchorEl={anchor} onClose={onClose} role="dialog" marginThreshold={8} action={act} slots={{ transition: Grow }}
      anchorOrigin={{ vertical: up ? 'top' : 'bottom', horizontal: align }} transformOrigin={{ vertical: up ? 'bottom' : 'top', horizontal: align }} slotProps={slotProps}
      container={bubbleLayer} hideBackdrop disableScrollLock disableAutoFocus disableEnforceFocus disableRestoreFocus sx={{ pointerEvents: 'none', zIndex: 1200 }}>
      <div>{children}</div>
    </Popover>
  )
}
