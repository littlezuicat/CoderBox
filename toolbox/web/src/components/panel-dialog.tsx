// 大弹窗：小工具和设置用。标题栏和内容同一个底色（和 base-page 里的一致），不另起一条色带。
//里面的页面一直挂着（正在转换的文件关掉弹窗也继续转），再打开还是原来的样子。
import CloseRounded from '@mui/icons-material/CloseRounded'
import { Box, Dialog, IconButton } from '@mui/material'
import type { ReactNode } from 'react'

import { BarePages } from './base-page'

export function PanelDialog({ open, onClose, label, head, width, height, children }: { open: boolean; onClose: () => void; label: string; head: ReactNode; width: number; height: number; children: ReactNode }) {
  return (
    <Dialog open={open} onClose={onClose} keepMounted aria-label={label}
      PaperProps={{ sx: { borderRadius: 3, backgroundImage: 'none', bgcolor: (th) => `${th.palette.mode === 'dark' ? '#1e1f27' : 'var(--background-color)'} !important`, width, maxWidth: 'calc(100vw - 48px)', height, maxHeight: 'calc(100vh - 64px)', m: 0, overflow: 'hidden' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', flex: '0 0 54px', pl: 2.2, pr: 1.2, userSelect: 'none' }}>
        <Box sx={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center' }}>{head}</Box>
        <IconButton size="small" aria-label="关闭" onClick={onClose} sx={{ color: 'text.secondary' }}><CloseRounded fontSize="small" /></IconButton>
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, '& .base-container > section': { scrollbarGutter: 'auto' }, '& .base-content': { width: 'calc(100% - 28px)' } }}><BarePages.Provider value>{children}</BarePages.Provider></Box>
    </Dialog>
  )
}
