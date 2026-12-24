// 左下角的头像：点开是共享这台电脑、小工具、设置、检查更新、退出登录
import AppsRounded from '@mui/icons-material/AppsRounded'
import LogoutRounded from '@mui/icons-material/LogoutRounded'
import PersonRounded from '@mui/icons-material/PersonRounded'
import SettingsOutlined from '@mui/icons-material/SettingsOutlined'
import SyncRounded from '@mui/icons-material/SyncRounded'
import { Avatar, Badge, Box, ButtonBase, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { api, emitLocal } from '../bridge'
import { useEvent } from '../hooks'
import { RemoteControlIcon } from '../pages/ssh/shared'
import { Bubble } from './bubble'
import { AskDialog } from './common'

function Row({ icon, text, side, sideColor = 'text.secondary', onClick }: { icon: ReactNode; text: string; side?: ReactNode; sideColor?: string; onClick: () => void }) {
  return (
    <ButtonBase onClick={onClick} sx={{ width: '100%', justifyContent: 'flex-start', gap: 1.2, height: 34, px: 1.1, borderRadius: 2, fontFamily: 'inherit', fontSize: 13, fontWeight: 600, '&:hover, &:focus-visible': { bgcolor: 'action.hover' }, '& > svg:first-of-type': { fontSize: 18, color: 'text.secondary', flexShrink: 0 } }}>
      {icon}<span>{text}</span>
      {side && <Box component="span" sx={{ ml: 'auto', pl: 1.5, fontSize: 12, fontWeight: 600, color: sideColor, whiteSpace: 'nowrap' }}>{side}</Box>}
    </ButtonBase>
  )
}

export function UserMenu({ macGlass = false, compact, sharing, people, onShare }: { macGlass?: boolean; compact: boolean; sharing: boolean; people: number; onShare: () => void }) {
  const [acct, setAcct] = useState<any>(null)
  const [version, setVersion] = useState('')
  const [at, setAt] = useState<HTMLElement | null>(null)
  const [askOut, setAskOut] = useState(false)
  const [upd, setUpd] = useState<any>(null)
  const [check, setCheck] = useState('')                    // 手动检查更新的结果，几秒后消失
  const asked = useRef(false), timer = useRef(0)
  useEffect(() => { api.account_status().then(setAcct); api.app_info().then((i: any) => setVersion(i?.version || '')) }, [])
  useEvent('account:event', (r: any) => { if (r?.state === 'ok') setAcct(r.status) })
  const tell = (t: string, ms = 0) => { window.clearTimeout(timer.current); setCheck(t); if (ms) timer.current = window.setTimeout(() => setCheck(''), ms) }
  useEvent('update:state', (d: any) => {
    setUpd(d)
    if (!asked.current || d?.state === 'busy') return
    asked.current = false
    if (d?.state === 'ok') tell('已是最新', 3000)
    else if (d?.state === 'err') tell('检查失败', 3500)
    else tell('')
  })
  const fresh = (upd?.state === 'available' || upd?.state === 'download') && upd.version
  const update = () => {
    if (fresh) { setAt(null); emitLocal('ui:open', 'update'); return }
    if (upd?.state === 'busy') return
    asked.current = true; tell('检查中…')
    api.update_check().catch(() => { asked.current = false; tell('检查失败', 3500) })
  }
  const go = (f: () => void) => () => { setAt(null); f() }
  const signOut = () => { setAskOut(false); void api.account_unbind() }
  const inn = !!acct?.bound
  const name = !acct ? '' : acct.name || acct.username || '码境用户'
  const face = (size: number) => (
    <Avatar src={(inn && acct.avatar) || undefined} sx={{ width: size, height: size, fontSize: size * 0.44, fontWeight: 700, bgcolor: inn ? 'primary.main' : 'action.selected', color: inn ? '#fff' : 'text.secondary' }}>
      {name ? name[0].toUpperCase() : <PersonRounded sx={{ fontSize: size * 0.62 }} />}
    </Avatar>
  )
  const tip = [compact && name, sharing && (people ? `${people} 人正连着这台电脑` : '正在共享这台电脑')].filter(Boolean).join(' · ')
  return (
    <>
      <Tooltip title={at ? '' : tip} placement="right">
        <ButtonBase aria-label="账号和设置" aria-haspopup="dialog" aria-expanded={!!at} onClick={(e) => setAt(e.currentTarget)}
          sx={{ flexShrink: 0, height: macGlass ? 42 : 44, gap: 1.1, px: compact ? 0 : 1, mx: macGlass ? (compact ? 'auto' : 0) : compact ? 0 : 0.25, mt: macGlass ? 0.5 : 0, width: compact ? 44 : 'auto', justifyContent: compact ? 'center' : 'flex-start', borderRadius: macGlass ? '9px' : 2, fontFamily: 'inherit', bgcolor: at ? (macGlass ? 'var(--lg-item-hover-bg)' : 'action.selected') : 'transparent', '&:hover': { bgcolor: macGlass ? 'var(--lg-item-hover-bg)' : at ? 'action.selected' : 'action.hover' } }}>
          <Badge overlap="circular" color="success" variant={people ? 'standard' : 'dot'} badgeContent={people} invisible={!sharing && !people} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
            sx={{ '& .MuiBadge-badge': { border: '2px solid', borderColor: 'background.default', boxSizing: 'content-box', ...(people ? { minWidth: 13, height: 13, fontSize: 10, p: 0 } : { width: 7, height: 7 }) } }}>{face(28)}</Badge>
          {!compact && <Typography noWrap sx={{ fontSize: 13, fontWeight: 600, minWidth: 0 }}>{name}</Typography>}
          {!compact && sharing && <Box component="span" sx={{ ml: 'auto', flexShrink: 0, px: 0.9, borderRadius: 5, fontSize: 11.5, fontWeight: 700, lineHeight: '20px', bgcolor: 'success.main', color: '#fff' }}>共享中</Box>}
        </ButtonBase>
      </Tooltip>
      <Bubble anchor={at} onClose={() => setAt(null)} up align="left" width={224} label="账号和设置">
        <Box sx={{ p: 0.8 }}>
          <ButtonBase onClick={go(() => emitLocal('ui:open', inn ? 'settings' : 'login'))} sx={{ width: '100%', justifyContent: 'flex-start', gap: 1.2, px: 1.1, py: 0.8, mb: 0.3, borderRadius: 2, fontFamily: 'inherit', textAlign: 'left', '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}>
            {face(34)}
            <Box sx={{ minWidth: 0 }}>
              <Typography noWrap sx={{ fontSize: 14, fontWeight: 700, lineHeight: 1.35 }}>{name}</Typography>
              {inn ? acct.username && acct.username !== name && <Typography noWrap sx={{ fontSize: 12, color: 'text.secondary', lineHeight: 1.35 }}>@{acct.username}</Typography>
                : <Typography noWrap sx={{ fontSize: 12, fontWeight: 600, color: 'primary.main', lineHeight: 1.35 }}>登录 / 注册</Typography>}
            </Box>
          </ButtonBase>
          <Row icon={<RemoteControlIcon size={18} />} text="让别人连这台电脑" side={people ? `${people} 人` : sharing ? '共享中' : undefined} sideColor="success.main" onClick={go(onShare)} />
          <Row icon={<AppsRounded />} text="小工具" onClick={go(() => emitLocal('ui:open', 'tools'))} />
          <Row icon={<SettingsOutlined />} text="设置" onClick={go(() => emitLocal('ui:open', 'settings'))} />
          <Box sx={{ height: '1px', bgcolor: 'divider', mx: 1.1, my: 0.5 }} />
          <Row icon={<SyncRounded className={check === '检查中…' ? 'mj-spin' : undefined} />} text={fresh ? '更新' : '检查更新'} onClick={update}
            side={fresh ? `v${upd.version}` : check || (version && `v${version}`)} sideColor={fresh ? 'primary.main' : check === '检查失败' ? 'error.main' : 'text.secondary'} />
          {inn && <Row icon={<LogoutRounded />} text="退出登录" onClick={go(() => setAskOut(true))} />}
        </Box>
      </Bubble>
      <AskDialog open={askOut} onClose={() => setAskOut(false)} title="退出登录？" text="这台电脑不再同步主机和密码，已有的主机会留着。" ok="退出登录" okColor="error" onOk={signOut} />
    </>
  )
}
