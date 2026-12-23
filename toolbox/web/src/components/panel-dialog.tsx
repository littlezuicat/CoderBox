// 大弹窗：小工具和设置用。标题栏和内容同一个底色（和 base-page 里的一致），不另起一条色带。
//里面的页面一直挂着（正在转换的文件关掉弹窗也继续转），再打开还是原来的样子。
import { Box, Dialog } from '@mui/material'
import type { ReactNode } from 'react'

import { BarePages } from './base-page'
import { DialogClose } from './common'

export function PanelDialog({ open, onClose, label, head, width, height, children }: { open: boolean; onClose: () => void; label: string; head: ReactNode; width: number; height: number; children: ReactNode }) {
  const macGlass = typeof document !== 'undefined' && document.documentElement.dataset.macGlass === '1'
  return (
    <Dialog open={open} onClose={onClose} keepMounted aria-label={label} className={macGlass ? 'lg-panel-dialog' : undefined}
      PaperProps={{ sx: { borderRadius: macGlass ? '20px' : 3, backgroundImage: 'none', bgcolor: macGlass ? undefined : (th) => `${th.palette.mode === 'dark' ? '#1e1f27' : 'var(--background-color)'} !important`, width, maxWidth: 'calc(100vw - 48px)', height, maxHeight: 'calc(100vh - 64px)', m: 0, overflow: 'hidden' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', flex: '0 0 54px', pl: 2.2, pr: 1.2, userSelect: 'none' }}>
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center' }}>{head}</Box>
        <Box sx={{ display: 'flex', mr: 1 }}><DialogClose onClick={onClose} /></Box>
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, '& .base-container > section': { scrollbarGutter: 'auto' }, '& .base-content': { width: 'calc(100% - 28px)' } }}><BarePages.Provider value>{children}</BarePages.Provider></Box>
    </Dialog>
  )
}
