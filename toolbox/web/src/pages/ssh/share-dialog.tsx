// 显示器图标点开的对话框：让别人连这台电脑（设备 ID、密码、谁连着）。去连别人在「添加主机」里（connect-device.tsx）
import CloseRounded from '@mui/icons-material/CloseRounded'
import CheckRounded from '@mui/icons-material/CheckRounded'
import KeyboardArrowDownRounded from '@mui/icons-material/KeyboardArrowDownRounded'
import EditOutlined from '@mui/icons-material/EditOutlined'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import VpnKeyOutlined from '@mui/icons-material/VpnKeyOutlined'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import { alpha, Alert, Avatar, Badge, Box, Button, Dialog, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, ListItemIcon, ListItemText, Menu, MenuItem, TextField, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { notify } from '../../components/notice'
import { groupSessions } from '../../components/share-people'

// 共享图标右下角的人数角标：有人连着才显示
export function PeopleBadge({ n, children }: { n: number; children: React.ReactNode }) {
  return <Badge badgeContent={n} color="success" invisible={!n} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} sx={{ '& .MuiBadge-badge': { minWidth: 15, height: 15, fontSize: 10, padding: '0 3px', right: -3, bottom: -3 } }}>{children}</Badge>
}

// 正连着的和已经允许过的人；「断开」= 断掉他所有连接并取消授权，下次要重新点允许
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
  const [pwView, setPwView] = useState<'temp' | 'perm'>('temp')
  const [pwAnchor, setPwAnchor] = useState<HTMLElement | null>(null)
  const [showHostPw, setShowHostPw] = useState(true)
  const [copiedKey, setCopiedKey] = useState<'' | 'id' | 'pw'>('')
  const copyTimerRef = useRef<number | null>(null)
  // 长期密码设置弹窗（类 ToDesk 设置安全密码）
  const [unDlgOpen, setUnDlgOpen] = useState(false)
  const [unPw1, setUnPw1] = useState('')
  const [unPw2, setUnPw2] = useState('')
  const [unShow1, setUnShow1] = useState(false)
  const [unShow2, setUnShow2] = useState(false)
  const [unBusy, setUnBusy] = useState(false)
  const [unErr, setUnErr] = useState('')
  const [macPerms, setMacPerms] = useState<{ supported: boolean; screen: boolean; accessibility: boolean } | null>(null)
  const savedUnPw = String(st?.unattended_pw || '')
  const hasUnPw = !!st?.has_unattended_pw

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
      setPwAnchor(null); setUnDlgOpen(false); setUnPw1(''); setUnPw2(''); setUnShow1(false); setUnShow2(false); setUnErr('')
      setCopiedKey(''); setShowHostPw(true)
    }
  }, [open])

  useEffect(() => {
    if (!hasUnPw && pwView === 'perm') setPwView('temp')
  }, [hasUnPw, pwView])

  const openUnDialog = () => {
    setPwAnchor(null)
    setUnPw1(savedUnPw || '')
    setUnPw2(savedUnPw || '')
    setUnShow1(false)
    setUnShow2(false)
    setUnErr('')
    setUnDlgOpen(true)
  }

  const submitUnattended = async () => {
    const p1 = unPw1.trim()
    const p2 = unPw2.trim()
    if (p1.length < 4) { setUnErr('长期密码至少需要 4 位字符。'); return }
    if (p1 !== p2) { setUnErr('两次输入的长期密码不一致。'); return }
    setUnBusy(true); setUnErr('')
    const r = await api.share_set_unattended_pw(p1)
    setUnBusy(false)
    if (r?.ok) {
      setUnDlgOpen(false)
      setPwView('perm')
      setShowHostPw(false)
    } else {
      setUnErr(r?.error || '保存长期密码失败')
    }
  }

  const clearUnattended = async () => {
    setPwAnchor(null)
    setUnBusy(true)
    const r = await api.share_set_unattended_pw('')
    setUnBusy(false)
    if (r?.ok) {
      setPwView('temp')
      setShowHostPw(true)
    }
  }

  const pub = st.public as { host: string; port: number; user: string; code?: string; username?: string } | undefined
  const uidCode = pub?.code || pub?.user || st.device_id || st.device_code || ''
  const tempPw: string = st.temp_pw || ''
  const activePw = pwView === 'perm' && hasUnPw ? savedUnPw : tempPw
  const displayPw = pwView === 'perm' && hasUnPw
    ? (showHostPw ? (savedUnPw || '已设置') : '••••••')
    : (showHostPw ? (tempPw || '------') : '••••••')

  return (
    <>
      <Dialog open={open} onClose={onClose} PaperProps={{ sx: { borderRadius: 3, width: 520, maxWidth: 'calc(100vw - 32px)' } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1, pt: 2, px: 2.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <span>让别人连这台电脑</span>
            {st.on && <Box component="span" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main' }} />}
          </Box>
          <IconButton size="small" onClick={onClose} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', px: 2.5, pb: 2.6 }}>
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

            {/* 右列：密码模式下拉（临时密码 / 长期密码） */}
            <Box sx={{ minWidth: 0 }}>
              <Box
                onClick={(e) => setPwAnchor(e.currentTarget)}
                sx={{
                  display: 'inline-flex', alignItems: 'center', gap: 0.35, mb: 0.6,
                  cursor: 'pointer', userSelect: 'none', borderRadius: 1, px: 0.4, ml: -0.4,
                  color: 'text.secondary',
                  '&:hover': { bgcolor: 'action.hover', color: 'text.primary' },
                }}
              >
                <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'inherit' }}>
                  {pwView === 'perm' && hasUnPw ? '长期密码' : '临时密码'}
                </Typography>
                {hasUnPw && (
                  <Box component="span" sx={{ width: 6, height: 6, borderRadius: '50%', bgcolor: 'success.main', ml: 0.2 }} />
                )}
                <KeyboardArrowDownRounded sx={{ fontSize: 16 }} />
              </Box>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.3 }}>
                <Typography noWrap sx={{
                  fontSize: 21, fontWeight: 800, letterSpacing: 0.8, lineHeight: 1.2,
                  fontFamily: 'Menlo, Monaco, Consolas, monospace',
                  userSelect: showHostPw && activePw ? 'all' : 'none',
                  color: 'text.primary', mr: 0.3, minWidth: 0,
                }}>
                  {displayPw}
                </Typography>
                <Tooltip title={showHostPw ? '隐藏密码' : '查看密码'}>
                  <IconButton size="small" onClick={() => setShowHostPw((v) => !v)} sx={{ color: 'text.secondary', p: 0.5 }}>
                    {showHostPw ? <VisibilityRounded sx={{ fontSize: 16 }} /> : <VisibilityOffRounded sx={{ fontSize: 16 }} />}
                  </IconButton>
                </Tooltip>
                {pwView === 'perm' && hasUnPw ? (
                  <Tooltip title="修改长期密码">
                    <IconButton size="small" onClick={openUnDialog} sx={{ color: 'text.secondary', p: 0.5 }}>
                      <EditOutlined sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                ) : (
                  <Tooltip title="刷新临时密码">
                    <IconButton size="small" onClick={() => api.share_reset_password()} sx={{ color: 'text.secondary', p: 0.5 }}>
                      <RefreshRounded sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                )}
                {activePw && (
                  <Tooltip title={copiedKey === 'pw' ? '已复制' : '复制密码'}>
                    <IconButton size="small" onClick={() => copyText('pw', activePw)} sx={{ color: copiedKey === 'pw' ? 'success.main' : 'text.secondary', p: 0.5 }}>
                      {copiedKey === 'pw' ? <CheckRounded sx={{ fontSize: 16 }} /> : <ContentCopyOutlined sx={{ fontSize: 15 }} />}
                    </IconButton>
                  </Tooltip>
                )}
              </Box>
            </Box>
          </Box>

          <Menu
            anchorEl={pwAnchor}
            open={!!pwAnchor}
            onClose={() => setPwAnchor(null)}
            PaperProps={{ sx: { borderRadius: 2, minWidth: 200 } }}
          >
            <MenuItem
              selected={pwView === 'temp'}
              onClick={() => { setPwView('temp'); setShowHostPw(true); setPwAnchor(null) }}
            >
              <ListItemIcon sx={{ minWidth: 28 }}>
                {pwView === 'temp' ? <CheckRounded fontSize="small" color="primary" /> : null}
              </ListItemIcon>
              <ListItemText
                primary="临时密码"
                secondary="每次连接结束自动更新"
                primaryTypographyProps={{ fontSize: 13.5, fontWeight: 600 }}
                secondaryTypographyProps={{ fontSize: 11.5 }}
              />
            </MenuItem>
            <MenuItem
              selected={pwView === 'perm' && hasUnPw}
              onClick={() => {
                if (hasUnPw) { setPwView('perm'); setShowHostPw(false); setPwAnchor(null) }
                else openUnDialog()
              }}
            >
              <ListItemIcon sx={{ minWidth: 28 }}>
                {pwView === 'perm' && hasUnPw ? <CheckRounded fontSize="small" color="primary" /> : <VpnKeyOutlined fontSize="small" />}
              </ListItemIcon>
              <ListItemText
                primary={hasUnPw ? '长期密码（已设置）' : '设置长期密码'}
                secondary="用于反复免确认直连"
                primaryTypographyProps={{ fontSize: 13.5, fontWeight: 600 }}
                secondaryTypographyProps={{ fontSize: 11.5 }}
              />
            </MenuItem>
            {hasUnPw && <Divider sx={{ my: 0.5 }} />}
            {hasUnPw && (
              <MenuItem onClick={openUnDialog}>
                <ListItemIcon sx={{ minWidth: 28 }}><EditOutlined fontSize="small" /></ListItemIcon>
                <ListItemText primary="修改长期密码" primaryTypographyProps={{ fontSize: 13 }} />
              </MenuItem>
            )}
            {hasUnPw && (
              <MenuItem onClick={clearUnattended} disabled={unBusy} sx={{ color: 'error.main' }}>
                <ListItemIcon sx={{ minWidth: 28, color: 'inherit' }}><DeleteOutline fontSize="small" /></ListItemIcon>
                <ListItemText primary="清除长期密码" primaryTypographyProps={{ fontSize: 13 }} />
              </MenuItem>
            )}
          </Menu>

          {!pub && st.tunnel_error && (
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

      {/* 独立设置长期密码弹窗（类 ToDesk 设置安全密码） */}
      <Dialog
        open={unDlgOpen}
        onClose={() => !unBusy && setUnDlgOpen(false)}
        PaperProps={{ sx: { borderRadius: 3, width: 390, maxWidth: 'calc(100vw - 32px)' } }}
      >
        <DialogTitle sx={{ fontWeight: 700, pb: 0.8, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <span>{hasUnPw ? '修改长期密码' : '设置长期密码'}</span>
          <IconButton size="small" disabled={unBusy} onClick={() => setUnDlgOpen(false)} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', pb: 2.5 }}>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2, lineHeight: 1.6 }}>
            设置长期密码后，对方输入该密码即可反复免确认直连本设备。
          </Typography>
          <Typography sx={{ fontSize: 13, fontWeight: 600, mb: 0.6 }}>
            <Box component="span" sx={{ color: 'error.main', mr: 0.4 }}>*</Box>长期密码
          </Typography>
          <TextField
            size="small"
            fullWidth
            autoFocus
            type={unShow1 ? 'text' : 'password'}
            autoComplete="new-password"
            placeholder="请输入至少 4 位密码"
            value={unPw1}
            onChange={(e) => { setUnPw1(e.target.value); setUnErr('') }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !unBusy) submitUnattended() }}
            sx={{ mb: 1.6, '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
            InputProps={{
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton size="small" tabIndex={-1} title={unShow1 ? '隐藏密码' : '显示密码'} onClick={() => setUnShow1((s) => !s)} edge="end">
                    {unShow1 ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
          <Typography sx={{ fontSize: 13, fontWeight: 600, mb: 0.6 }}>
            <Box component="span" sx={{ color: 'error.main', mr: 0.4 }}>*</Box>确认长期密码
          </Typography>
          <TextField
            size="small"
            fullWidth
            type={unShow2 ? 'text' : 'password'}
            autoComplete="new-password"
            placeholder="请再次输入长期密码"
            value={unPw2}
            onChange={(e) => { setUnPw2(e.target.value); setUnErr('') }}
            onKeyDown={(e) => { if (e.key === 'Enter' && !unBusy) submitUnattended() }}
            sx={{ mb: 1.5, '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
            InputProps={{
              endAdornment: (
                <InputAdornment position="end">
                  <IconButton size="small" tabIndex={-1} title={unShow2 ? '隐藏密码' : '显示密码'} onClick={() => setUnShow2((s) => !s)} edge="end">
                    {unShow2 ? <VisibilityRounded fontSize="small" /> : <VisibilityOffRounded fontSize="small" />}
                  </IconButton>
                </InputAdornment>
              ),
            }}
          />
          {unErr && <Alert severity="error" sx={{ borderRadius: 2, mb: 1.5, py: 0.25 }}>{unErr}</Alert>}
          <Button
            variant="contained"
            fullWidth
            disabled={unBusy || unPw1.trim().length < 4 || !unPw2.trim()}
            onClick={submitUnattended}
            sx={{ borderRadius: 2, py: 1, fontWeight: 700, textTransform: 'none', mt: 0.5 }}
          >
            {unBusy ? '保存中…' : '完成设置'}
          </Button>
        </DialogContent>
      </Dialog>
    </>
  )
}
