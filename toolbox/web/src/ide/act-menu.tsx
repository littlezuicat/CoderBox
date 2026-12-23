// 右键菜单：按组排，组之间一条线；没有内容的组自动不出现。文件树和编辑器标签共用，长得一样
import { Box, Divider, Menu, MenuItem, type SvgIconProps } from '@mui/material'
import { Fragment, type ComponentType } from 'react'

import { PopOut } from '../components/motion'

type Item = { icon: ComponentType<SvgIconProps>; label: string; key?: string; danger?: boolean; disabled?: boolean; run: () => void }
export type Act = Item | false | null | undefined
export function ActMenu({ at, onClose, groups }: { at: { x: number; y: number } | null; onClose: () => void; groups: Act[][] }) {
  const gs = groups.map((g) => g.filter((a): a is Item => !!a)).filter((g) => g.length)
  return (
    <Menu open={!!at} onClose={onClose} anchorReference="anchorPosition" anchorPosition={at ? { top: at.y, left: at.x } : undefined} onContextMenu={(e) => { e.preventDefault(); e.stopPropagation(); onClose() }}
      slots={{ transition: PopOut as any }} slotProps={{ paper: { className: 'mj-drop mj-mid', sx: { borderRadius: 2.5, minWidth: 196 } }, list: { sx: { py: 0.6 } } }}>
      {gs.map((g, i) => (
        <Fragment key={i}>
          {i > 0 && <Divider sx={{ my: '5px !important', mx: 1.2 }} />}
          {g.map((a) => (
            <MenuItem key={a.label} disabled={a.disabled} onClick={() => { onClose(); a.run() }}
              sx={{ height: 29, minHeight: 0, mx: 0.6, px: 1, borderRadius: 1.5, gap: 1.1, fontSize: 13, color: a.danger ? 'error.main' : 'text.primary' }}>
              <a.icon sx={{ fontSize: 17, color: a.danger ? 'inherit' : 'text.secondary' }} />
              <Box sx={{ flex: 1, whiteSpace: 'nowrap', maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis' }}>{a.label}</Box>
              {a.key && <Box sx={{ pl: 2.5, fontSize: 11.5, color: 'text.disabled' }}>{a.key}</Box>}
            </MenuItem>
          ))}
        </Fragment>
      ))}
    </Menu>
  )
}
