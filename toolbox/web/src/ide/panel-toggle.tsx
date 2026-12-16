// 侧栏收起/展开按钮：主机列表和文件栏共用，样子完全一样。
// 图标是一个“带侧栏的窗口”：展开时左边那条侧栏是实心的，收起时只剩轮廓，一眼能看出当前状态；不带文字，鼠标放上去有提示。
import { IconButton, Tooltip } from '@mui/material'

export function SidebarToggleIcon({ open, size = 17 }: { open: boolean; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ display: 'block' }}>
      <rect x="3" y="4" width="18" height="16" rx="2.4" />
      <line x1="9.5" y1="4" x2="9.5" y2="20" />
      {open && <path d="M4.2 5.2h4.1v13.6H4.2z" fill="currentColor" stroke="none" opacity="0.28" />}
    </svg>
  )
}

export default function PanelToggleButton({ open, onClick, label, placement = 'bottom' }: { open: boolean; onClick: () => void; label: string; placement?: 'bottom' | 'right' }) {
  return (
    <Tooltip title={`${open ? '收起' : '展开'}${label}`} placement={placement}>
      <IconButton size="small" aria-label={`${open ? '收起' : '展开'}${label}`} aria-expanded={open} onClick={onClick}
        sx={{ borderRadius: 1.5, color: open ? 'text.secondary' : 'primary.main', '&:hover': { color: 'text.primary', bgcolor: 'action.hover' } }}>
        <SidebarToggleIcon open={open} />
      </IconButton>
    </Tooltip>
  )
}
