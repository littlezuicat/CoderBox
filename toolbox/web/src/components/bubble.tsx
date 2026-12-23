// 从一个按钮里冒出来的小面板：像水滴一样从按钮的位置长出来，点别处缩回去。顶栏图标和左下角头像都用它。
// 这个动画是用户挑定的，不跟 motion.tsx 的「展开」走：试过展开、加快、放柔三版都不如它，别再改
import { Grow, Popover, type PopoverProps, type SxProps, type Theme } from '@mui/material'
import type { ReactNode } from 'react'

export function Bubble({ anchor, onClose, up = false, align = 'center', width, sx, label, children }: {
  anchor: HTMLElement | null; onClose: () => void; up?: boolean; align?: 'left' | 'center'; width?: number; sx?: SxProps<Theme>; label: string; children: ReactNode
}) {
  // 从按钮长出来：先是一小团圆的，过一点头再收住；收起走 MUI 自带的缩回
  const grow = (n: HTMLElement) => {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    n.animate([
      { transform: 'scale(.18, .1)', borderRadius: '80px', opacity: 0 },
      { opacity: 1, offset: 0.35 },
      { transform: 'scale(1.02, 1.03)', borderRadius: '22px', opacity: 1, offset: 0.72 },
      { transform: 'none', borderRadius: '14px', opacity: 1 },
    ], { duration: 340, easing: 'cubic-bezier(.3,.7,.25,1)' })
    const inner = n.firstElementChild as HTMLElement | null
    inner?.animate([{ opacity: 0 }, { opacity: 0, offset: 0.3 }, { opacity: 1 }], { duration: 300, easing: 'ease-out' })
  }
  const slotProps: PopoverProps['slotProps'] = {
    paper: { 'aria-label': label, sx: [{ borderRadius: '14px', width, maxWidth: 'calc(100vw - 24px)', mt: up ? -0.8 : 0.8, overflow: 'hidden auto' }, ...(Array.isArray(sx) ? sx : [sx])] } as any,
    transition: { onEnter: grow, timeout: { enter: 200, exit: 150 } } as any,
  }
  return (
    <Popover open={!!anchor} anchorEl={anchor} onClose={onClose} role="dialog" marginThreshold={8} slots={{ transition: Grow }}
      anchorOrigin={{ vertical: up ? 'top' : 'bottom', horizontal: align }} transformOrigin={{ vertical: up ? 'bottom' : 'top', horizontal: align }} slotProps={slotProps}>
      <div>{children}</div>
    </Popover>
  )
}
