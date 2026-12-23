// 侧栏收起/展开按钮（主机列表标题行加号旁边；文件栏拖没了以后也用它展开）
// Windows 用小箭头；macOS Liquid Glass 用原生 SF Symbols 风格 sidebar.left 图标
import KeyboardArrowLeftRounded from '@mui/icons-material/KeyboardArrowLeftRounded'
import KeyboardArrowRightRounded from '@mui/icons-material/KeyboardArrowRightRounded'
import { IconButton, Tooltip } from '@mui/material'

const MacSidebarIcon = () => (
  <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="2.25" y="3.5" width="15.5" height="13" rx="2.6" />
    <line x1="7.5" y1="3.8" x2="7.5" y2="16.2" />
    <line x1="4.4" y1="7" x2="5.5" y2="7" />
    <line x1="4.4" y1="10" x2="5.5" y2="10" />
    <line x1="4.4" y1="13" x2="5.5" y2="13" />
  </svg>
)

export default function PanelToggleButton({ open, onClick, label, placement = 'bottom', className, macStyle = false }: { open: boolean; onClick: () => void; label: string; placement?: 'bottom' | 'right'; className?: string; macStyle?: boolean }) {
  const tip = `${open ? '收起' : '展开'}${label}`
  return (
    <Tooltip title={tip} placement={placement}>
      <IconButton className={className} size="small" aria-label={tip} aria-expanded={open} onClick={onClick}>
        {macStyle ? <MacSidebarIcon /> : open ? <KeyboardArrowLeftRounded fontSize="small" /> : <KeyboardArrowRightRounded fontSize="small" />}
      </IconButton>
    </Tooltip>
  )
}
