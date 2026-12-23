// 侧栏收起/展开按钮（主机列表标题行加号右边；文件栏拖没了以后也用它展开）：一个小箭头，朝左 = 收起，朝右 = 展开，和终端面板右上角的箭头同一种风格。
import KeyboardArrowLeftRounded from '@mui/icons-material/KeyboardArrowLeftRounded'
import KeyboardArrowRightRounded from '@mui/icons-material/KeyboardArrowRightRounded'
import { IconButton, Tooltip } from '@mui/material'

export default function PanelToggleButton({ open, onClick, label, placement = 'bottom', className }: { open: boolean; onClick: () => void; label: string; placement?: 'bottom' | 'right'; className?: string }) {
  const tip = `${open ? '收起' : '展开'}${label}`
  return (
    <Tooltip title={tip} placement={placement}>
      <IconButton className={className} size="small" aria-label={tip} aria-expanded={open} onClick={onClick}>
        {open ? <KeyboardArrowLeftRounded fontSize="small" /> : <KeyboardArrowRightRounded fontSize="small" />}
      </IconButton>
    </Tooltip>
  )
}
