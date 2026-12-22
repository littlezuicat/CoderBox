// 显示器图标点开的对话框：让别人连这台电脑。平时是关的，点「开始共享」才有临时密码，一小时后密码作废、别人全部断开。去连别人在「添加主机」里（connect-device.tsx）
import CloseRounded from '@mui/icons-material/CloseRounded'
import CheckRounded from '@mui/icons-material/CheckRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import { alpha, Alert, Avatar, Badge, Box, Button, Dialog, DialogContent, DialogTitle, Divider, IconButton, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { notify } from '../../components/notice'
import { groupSessions } from '../../components/share-people'

// 共享图标右下角的人数角标：有人连着才显示
export function PeopleBadge({ n, children }: { n: number; children: React.ReactNode }) {
  return <Badge badgeContent={n} color="success" invisible={!n} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} sx={{ '& .MuiBadge-badge': { minWidth: 15, height: 15, fontSize: 10, padding: '0 3px', right: -3, bottom: -3 } }}>{children}</Badge>
}

// 正连着的和已经允许过的人；「断开」= 断掉他所有连接并取消授权，再连要重新点允许或用新密码
function ShareUsers({ st }: { st: any }) {
  const [busy, setBusy] = useState('')
  const live = groupSessions(st.sessions || [])
  const rows = [
    ...live.map((g) => ({ key: g.key, uid: g.uid, label: g.label, avatar: g.avatar, on: true })),
    ...(st.approved || []).filter((u: any) => !live.some((g) => g.uid && g.uid === u.uid)).map((u: any) => ({ key: `a:${u.uid}`, uid: u.uid, label: u.name || u.username || '码境用户', avatar: u.avatar, on: false })),
  ]
  if (!rows.length) return null
  const drop = async (r: { key: string; uid: string }) => {
    setBusy(r.key)
    try {
      const x = await api.share_revoke(r.uid)
      if (!x?.ok) notify(x?.error || '没能断开')
    } finally { setBusy('') }
  }
  return (
    <Box sx={{ mt: 2 }}>
      {rows.map((r) => (
        <Box key={r.key} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, py: 0.6 }}>
          <Badge variant="dot" color="success" overlap="circular" invisible={!r.on} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}>
            <Avatar src={r.avatar || undefined} sx={{ width: 30, height: 30, fontSize: 14, fontWeight: 700, bgcolor: 'primary.main' }}>{r.label[0]?.toUpperCase()}</Avatar>
          </Badge>
          <Typography noWrap sx={{ fontSize: 13.5, fontWeight: 600, minWidth: 0 }}>{r.label}</Typography>
          <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{r.on ? '正连着' : '已允许'}</Typography>
          <Box sx={{ flex: 1 }} />
          {r.uid && <Button size="small" color={r.on ? 'error' : 'inherit'} disabled={busy === r.key} onClick={() => drop(r)} sx={{ ...rounded, py: 0.2, textTransform: 'none', flexShrink: 0 }}>{r.on ? '断开' : '取消允许'}</Button>}
        </Box>
      ))}
    </Box>
  )
}

export function ShareDialog({ open, st, onClose }: { open: boolean; st: any; onClose: () => void }) {
  const dark = useTheme().palette.mode === 'dark'
  const [showHostPw, setShowHostPw] = useState(true)
  const [copiedKey, setCopiedKey] = useState<'' | 'id' | 'pw'>('')
  const copyTimerRef = useRef<number | null>(null)
  const [macPerms, setMacPerms] = useState<{ supported: boolean; screen: boolean; accessibility: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const sharing = !!st?.sharing
  useEffect(() => {
    if (!open || !sharing) return
    setNow(Date.now() / 1000)
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(t)
  }, [open, sharing])
  const left = Math.max(0, Math.round((st?.share_until || 0) - now))
  const toggle = async () => {
    setBusy(true)
    try {
      const r = await (sharing ? api.share_close() : api.share_open())
      if (!r?.ok) notify(r?.error || (sharing ? '没能停止共享' : '没能开始共享'))
    } finally { setBusy(false) }
  }

  const copyText = (key: 'id' | 'pw', text: string) => {
    if (!text) return
    navigator.clipboard?.writeText(text).catch(() => {})
    setCopiedKey(key)
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    copyTimerRef.current = window.setTimeout(() => { setCopiedKey(''); copyTimerRef.current = null }, 1500)
  }

  useEffect(() => {
    if (open) {
      api.rdesk_mac_perms?.().then((p: any) => { if (p && typeof p.supported === 'boolean') setMacPerms(p) }).catch(() => {})
    } else {
      setCopiedKey(''); setShowHostPw(true)
    }
  }, [open])

  const pub = st.public as { host: string; port: number; user: string; code?: string; username?: string } | undefined
  const uidCode = pub?.code || pub?.user || st.device_id || st.device_code || ''
  const tempPw: string = st.temp_pw || ''
  return (
      <Dialog open={open} onClose={onClose} PaperProps={{ sx: { borderRadius: 3, width: 520, maxWidth: 'calc(100vw - 32px)' } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1, pt: 2, px: 2.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <span>让别人连这台电脑</span>
            {sharing && <Box component="span" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main' }} />}
          </Box>
          <IconButton size="small" onClick={onClose} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', px: 2.5, pb: 2.6 }}>
          {!sharing ? (
            <Box sx={{ textAlign: 'center', py: 1.5 }}>
              <Typography variant="body2" color="text.secondary" sx={{ lineHeight: 1.8 }}>
                现在没有共享，只有你自己账号的设备能连。<br />开始后会给出临时密码，一小时后作废，别人全部断开。
              </Typography>
              <Button variant="contained" disabled={busy || !st.on} onClick={toggle} sx={{ ...rounded, mt: 2, px: 4, fontWeight: 700 }}>开始共享</Button>
            </Box>
          ) : (<>
          <Box sx={(th) => ({
            display: 'grid',
            gridTemplateColumns: '1fr auto 1fr',
            alignItems: 'center',
            gap: 2,
            px: 2,
            py: 1.6,
            borderRadius: 2.5,
            bgcolor: alpha(th.palette.text.primary, dark ? 0.05 : 0.032),
            border: 1,
            borderColor: 'divider',
          })}>
            {/* 左列：设备 ID */}
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>
                设备 ID
              </Typography>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6 }}>
                <Typography sx={{
                  fontSize: 21, fontWeight: 800, letterSpacing: 0.8, lineHeight: 1.2,
                  fontFamily: 'Menlo, Monaco, Consolas, monospace', userSelect: 'all',
                  color: 'text.primary',
                }}>
                  {uidCode || '获取中…'}
                </Typography>
                {uidCode && (
                  <Tooltip title={copiedKey === 'id' ? '已复制' : '复制设备 ID'}>
                    <IconButton size="small" onClick={() => copyText('id', uidCode)} sx={{ color: copiedKey === 'id' ? 'success.main' : 'text.secondary' }}>
                      {copiedKey === 'id' ? <CheckRounded sx={{ fontSize: 17 }} /> : <ContentCopyOutlined sx={{ fontSize: 16 }} />}
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>

            <Divider orientation="vertical" flexItem sx={{ my: 0.3 }} />

            {/* 右列：临时密码 */}
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>临时密码</Typography>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.3 }}>
                <Typography noWrap sx={{
                  fontSize: 21, fontWeight: 800, letterSpacing: 0.8, lineHeight: 1.2,
                  fontFamily: 'Menlo, Monaco, Consolas, monospace',
                  userSelect: showHostPw && tempPw ? 'all' : 'none',
                  color: 'text.primary', mr: 0.3, minWidth: 0,
                }}>
                  {showHostPw ? (tempPw || '------') : '••••••'}
                </Typography>
                <Tooltip title={showHostPw ? '隐藏密码' : '查看密码'}>
                  <IconButton size="small" onClick={() => setShowHostPw((v) => !v)} sx={{ color: 'text.secondary', p: 0.5 }}>
                    {showHostPw ? <VisibilityRounded sx={{ fontSize: 16 }} /> : <VisibilityOffRounded sx={{ fontSize: 16 }} />}
                  </IconButton>
                </Tooltip>
                <Tooltip title="换一个密码">
                  <IconButton size="small" onClick={() => api.share_reset_password()} sx={{ color: 'text.secondary', p: 0.5 }}>
                    <RefreshRounded sx={{ fontSize: 16 }} />
                  </IconButton>
                </Tooltip>
                {tempPw && (
                  <Tooltip title={copiedKey === 'pw' ? '已复制' : '复制密码'}>
                    <IconButton size="small" onClick={() => copyText('pw', tempPw)} sx={{ color: copiedKey === 'pw' ? 'success.main' : 'text.secondary', p: 0.5 }}>
                      {copiedKey === 'pw' ? <CheckRounded sx={{ fontSize: 16 }} /> : <ContentCopyOutlined sx={{ fontSize: 15 }} />}
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>
          </Box>

          <Box sx={{ display: 'flex', alignItems: 'center', mt: 1.4 }}>
            <Typography variant="body2" color="text.secondary" sx={{ flex: 1 }}>
              <Box component="span" sx={{ fontVariantNumeric: 'tabular-nums', fontWeight: 700, color: left < 300 ? 'warning.main' : 'text.primary' }}>{String(Math.floor(left / 60)).padStart(2, '0')}:{String(left % 60).padStart(2, '0')}</Box> 后自动结束，别人全部断开
            </Typography>
            <Button size="small" color="error" disabled={busy} onClick={toggle} sx={{ ...rounded, py: 0.2 }}>停止共享</Button>
          </Box>
          </>)}

          {sharing && !pub && st.tunnel_error && (
            <Typography variant="caption" color="warning.main" component="div" sx={{ mt: 0.7 }}>{st.tunnel_error}</Typography>
          )}
          {macPerms?.supported && (!macPerms.screen || !macPerms.accessibility) && (
            <Alert severity="warning" sx={{ borderRadius: 2, mt: 1, py: 0.4, '& .MuiAlert-message': { width: '100%' } }}>
              <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.6 }}>
                <Typography variant="caption" sx={{ flex: 1, minWidth: 160 }}>
                  macOS 远程桌面被控需授予{!macPerms.screen ? '「屏幕录制」' : ''}{!macPerms.screen && !macPerms.accessibility ? '和' : ''}{!macPerms.accessibility ? '「辅助功能」' : ''}权限
                </Typography>
                {!macPerms.screen && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('screen')}>屏幕录制</Button>}
                {!macPerms.accessibility && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('accessibility')}>辅助功能</Button>}
                <IconButton size="small" title="重新检测权限" onClick={() => api.rdesk_mac_perms().then((p: any) => p && setMacPerms(p))}><RefreshRounded sx={{ fontSize: 15 }} /></IconButton>
              </Box>
            </Alert>
          )}

          <ShareUsers st={st} />
        </DialogContent>
      </Dialog>
  )
}
