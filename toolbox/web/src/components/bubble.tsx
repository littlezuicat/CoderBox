// 从一个按钮里像水滴一样冒出来的小面板，点别处缩回去（动画是 motion.tsx 的 Drop）。顶栏图标和左下角头像都用它。
import { Popover, type SxProps, type Theme } from '@mui/material'
import type { ReactNode } from 'react'

import { Drop } from './motion'

export function Bubble({ anchor, onClose, up = false, align = 'center', width, sx, label, children }: {
  anchor: HTMLElement | null; onClose: () => void; up?: boolean; align?: 'left' | 'center'; width?: number; sx?: SxProps<Theme>; label: string; children: ReactNode
}) {
  return (
    <Popover open={!!anchor} anchorEl={anchor} onClose={onClose} role="dialog" marginThreshold={8} slots={{ transition: Drop as any }}
      anchorOrigin={{ vertical: up ? 'top' : 'bottom', horizontal: align }} transformOrigin={{ vertical: up ? 'bottom' : 'top', horizontal: align }}
      slotProps={{ paper: { 'aria-label': label, sx: [{ borderRadius: '14px', width, maxWidth: 'calc(100vw - 24px)', mt: up ? -0.8 : 0.8, overflow: 'hidden auto' }, ...(Array.isArray(sx) ? sx : [sx])] } as any }}>
      {children}
    </Popover>
  )
}
