// 同一台主机的两个视图：「文件 | 桌面」。主机页头部和远控时的顶栏用的是同一个，位置都在右侧
import DesktopWindowsOutlined from '@mui/icons-material/DesktopWindowsOutlined'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import { Box, ButtonBase, CircularProgress, Tooltip } from '@mui/material'

import { Glide } from '../../components/glide'
import type { SysInfo } from '../../components/sysinfo-bar'
import type { Host } from './shared'
import type { Desktop } from './use-desktop'

export function ViewSwitch({ desk, cur, sysInfo, disabled = false }: { desk: Desktop; cur: Host; sysInfo: SysInfo | null; disabled?: boolean }) {
  const { deskSessions, deskView, deskReconn, deskClosing, rdBusy, openDesktop } = desk
  const a = cur.alias
  const live = !!deskSessions[a]
  const onDesk = live && !!deskView[a] && !deskClosing[a]
  // 没有图形桌面的服务器（探测过才算数）：没得切，整个不显示
  if (!live && !rdBusy[a] && sysInfo?.ok && sysInfo.alias === a && sysInfo.hasDesktop === false) return null
  const wait = !!rdBusy[a] || !!deskReconn[a]?.active
  const seg = (on: boolean, label: string, tip: string, icon: React.ReactNode, off: boolean, dot = false) => (
    <Tooltip title={tip}><span>
      <ButtonBase role="tab" aria-selected={on} data-on={on ? '1' : '0'} aria-label={label} disabled={off} onClick={() => { if (!on) void openDesktop(a) }}
        sx={{ height: 24, px: 1.2, gap: 0.6, borderRadius: 1.25, fontSize: 12.5, fontWeight: 600, whiteSpace: 'nowrap', fontFamily: 'inherit',
          color: on ? 'primary.main' : 'text.secondary', 
          '&:hover': { color: on ? 'primary.main' : 'text.primary' }, '&.Mui-disabled': { opacity: 0.55 } }}>
        {icon}{label}
        {dot && <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'success.main' }} />}
      </ButtonBase>
    </span></Tooltip>
  )
  return (
    <Glide role="tablist" aria-label="视图" pill={{ borderRadius: 1.25, bgcolor: 'background.paper' }} sx={{ display: 'inline-flex', p: '2px', borderRadius: 1.75, bgcolor: 'action.hover', flexShrink: 0 }}>
      {seg(!onDesk, '文件', '文件、编辑器和终端', <FolderOpenOutlined sx={{ fontSize: 15 }} />, !!deskClosing[a])}
      {seg(onDesk, '桌面', deskReconn[a]?.active ? '正在重连桌面…' : live && !onDesk ? '桌面还连着，点这里切回去' : '这台电脑的桌面（也可双击左侧主机）',
        wait ? <CircularProgress size={12} color={deskReconn[a]?.active ? 'warning' : 'inherit'} /> : <DesktopWindowsOutlined sx={{ fontSize: 14 }} />,
        !onDesk && (disabled || !!rdBusy[a] || !!deskClosing[a]), live && !onDesk && !wait)}
    </Glide>
  )
}
