// 共享设备对话框：我是被控 / 我是主控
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
import { alpha, Alert, Badge, Box, Button, CircularProgress, Dialog, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, LinearProgress, ListItemIcon, ListItemText, Menu, MenuItem, TextField, Tooltip, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { useEvent } from '../../hooks'
import { type Host, target } from './shared'
import { parseShareTarget } from './parse'

// 共享图标右下角的人数角标：有人连着才显示
export function PeopleBadge({ n, children }: { n: number; children: React.ReactNode }) {
  return <Badge badgeContent={n} color="success" invisible={!n} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} sx={{ '& .MuiBadge-badge': { minWidth: 15, height: 15, fontSize: 10, padding: '0 3px', right: -3, bottom: -3 } }}>{children}</Badge>
}

export function ShareDialog({ open, st, hosts, onClose, onConnected }: { open: boolean; st: any; hosts: Host[]; onClose: () => void; onConnected: (h: Host, note: string, rdesk?: any) => void }) {
  const dark = useTheme().palette.mode === 'dark'
  // 上半区（本机被控）：设备 ID + 临时/长期密码下拉切换与独立设置弹窗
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
  // 下半区（远程控制设备）：主控连接表单（不再区分 SSH 与桌面，连接后两者同时启动；密码放在等待授权弹窗里）
  const [inputId, setInputId] = useState('')
  const [waitTarget, setWaitTarget] = useState('')
  const [waitPhase, setWaitPhase] = useState<'idle' | 'waiting' | 'connecting'>('idle')
  const [waitEndedMsg, setWaitEndedMsg] = useState('')
  const [ctlPw, setCtlPw] = useState('')
  const [ctlPwShow, setCtlPwShow] = useState(false)
  const [pwBusy, setPwBusy] = useState(false)
  const [pwErr, setPwErr] = useState('')
  const [ctlProg, setCtlProg] = useState<{ pct: number; text: string } | null>(null)
  const [ctlErr, setCtlErr] = useState('')
  const [needLogin, setNeedLogin] = useState(false)
  const [loginBusy, setLoginBusy] = useState(false)
  const waitPhaseRef = useRef<'idle' | 'waiting' | 'connecting'>('idle'); waitPhaseRef.current = waitPhase
  const waitTargetRef = useRef(''); waitTargetRef.current = waitTarget
  const waitGenRef = useRef(0)
  const handledRef = useRef(false)
  const busy = waitPhase !== 'idle'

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
      if (waitPhaseRef.current === 'waiting' && waitTargetRef.current) {
        api.share_connect_cancel?.(waitTargetRef.current)?.catch?.(() => {})
      }
      waitGenRef.current += 1
      handledRef.current = false
      setPwAnchor(null); setUnDlgOpen(false); setUnPw1(''); setUnPw2(''); setUnShow1(false); setUnShow2(false); setUnErr('')
      setCopiedKey(''); setShowHostPw(true)
      setInputId(''); setWaitTarget(''); setWaitPhase('idle'); setWaitEndedMsg('')
      setCtlPw(''); setCtlPwShow(false); setPwBusy(false); setPwErr('')
      setCtlProg(null); setCtlErr(''); setNeedLogin(false); setLoginBusy(false)
    }
  }, [open])

  useEffect(() => {
    if (!hasUnPw && pwView === 'perm') setPwView('temp')
  }, [hasUnPw, pwView])

  useEffect(() => {
    if (!open || !ctlErr) return
    const m = ctlErr.match(/(\d+)\s*秒后再试/)
    if (!m) return
    const sec = parseInt(m[1], 10)
    if (!(sec > 0)) return
    const id = window.setTimeout(() => {
      if (sec <= 1) setCtlErr('')
      else setCtlErr(ctlErr.replace(/(\d+)(\s*秒后再试)/, `${sec - 1}$2`))
    }, 1000)
    return () => window.clearTimeout(id)
  }, [open, ctlErr])

  useEffect(() => {
    if (!open || !pwErr) return
    const m = pwErr.match(/(\d+)\s*秒后再试/)
    if (!m) return
    const sec = parseInt(m[1], 10)
    if (!(sec > 0)) return
    const id = window.setTimeout(() => {
      if (sec <= 1) setPwErr('')
      else setPwErr(pwErr.replace(/(\d+)(\s*秒后再试)/, `${sec - 1}$2`))
    }, 1000)
    return () => window.clearTimeout(id)
  }, [open, pwErr])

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

  const parsedTarget = parseShareTarget(inputId)
  const onIdChange = (e: any) => {
    const v = e.target.value
    setCtlErr(''); setNeedLogin(false)
    setInputId(v)
  }

  useEvent('ssh:sharestep', (d: any) => {
    if (!open || waitPhaseRef.current === 'idle' || !d?.step) return
    const s = String(d.step)
    if (s !== 'approve') setWaitPhase('connecting')
    const map: Record<string, { pct: number; text: string }> = {
      approve: { pct: 12, text: '正在等待对方点击「允许」…' },
      save: { pct: 28, text: '正在保存主机配置…' },
      key: { pct: 36, text: '正在配置 SSH 免密登录…' },
      key_login: { pct: 40, text: '正在登录对方并检测系统环境…' },
      key_write: { pct: 48, text: '正在写入免密公钥…' },
      key_verify: { pct: 54, text: '正在验证免密密钥…' },
      rdesk: { pct: 58, text: 'SSH 已就绪，正在启动远程桌面…' },
    }
    const next = map[s]
    if (next) setCtlProg(next)
  })
  useEvent('rdesk:progress', (d: any) => {
    if (!open || waitPhaseRef.current === 'idle') return
    if (d && !d.done && typeof d.pct === 'number') {
      const mapped = Math.min(99, 58 + Math.round(d.pct * 0.41))
      setCtlProg({ pct: mapped, text: d.text || '正在启动远程桌面…' })
    }
  })

  const finishConnected = (r: any) => {
    if (handledRef.current) return
    handledRef.current = true
    setWaitPhase('idle'); setWaitTarget(''); setWaitEndedMsg('')
    setPwBusy(false); setPwErr(''); setCtlPw(''); setCtlProg(null)
    let finalNote = r.note || ''
    const rd = r.rdesk ? { ...r.rdesk, temp_share: !!(r.rdesk.temp_share ?? r.temp_share), share_mode: r.rdesk.share_mode || r.share_mode } : undefined
    if (rd) {
      finalNote = rd.ok
        ? `已打开远程桌面（${rd.mode === 'lan' ? (rd.peer_ip ? `内网直连 · ${rd.peer_ip}` : '内网直连') : rd.mode === 'relay' ? '中转' : 'P2P 直连'}）`
        : `${finalNote ? finalNote + '；' : ''}远程桌面未打开：${rd.error || '未知错误'}`
    }
    onConnected(r.host, finalNote, rd)
    onClose()
  }

  const cancelWait = () => {
    if (waitPhaseRef.current === 'connecting') return
    const target = waitTargetRef.current
    waitGenRef.current += 1
    handledRef.current = false
    setWaitPhase('idle'); setWaitTarget(''); setWaitEndedMsg('')
    setPwBusy(false); setPwErr(''); setCtlPw(''); setCtlProg(null)
    if (target) api.share_connect_cancel?.(target)?.catch?.(() => {})
  }

  const startApprovalWait = async (targetCode: string, gen: number) => {
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', '')
    if (gen !== waitGenRef.current || handledRef.current) return
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连接共享设备需要先登录码境账号。')
        return
      }
      const errMsg = String(r?.error || '对方未同意或暂未响应')
      if (errMsg.includes('限流') || errMsg.includes('秒后再试') || errMsg.includes('登录') || errMsg.includes('格式不对')) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setCtlErr(errMsg)
        return
      }
      // 弹窗超时/被拒绝时保留等待弹窗，方便用户继续输入密码直连或重新发送申请
      setWaitEndedMsg(errMsg)
      return
    }
    finishConnected(r)
  }

  const doConnect = async () => {
    const targetCode = parseShareTarget(inputId)
    if (!targetCode) { setCtlErr('请输入对方的用户 ID 或码境用户名。'); return }
    const gen = ++waitGenRef.current
    handledRef.current = false
    setCtlErr(''); setNeedLogin(false); setPwErr(''); setWaitEndedMsg('')
    setCtlPw(''); setCtlPwShow(false); setPwBusy(false)
    setWaitTarget(targetCode)
    setWaitPhase('waiting')
    setCtlProg({ pct: 10, text: '正在等待对方点击「允许」…' })
    void startApprovalWait(targetCode, gen)
  }

  const retryApproval = () => {
    const targetCode = waitTargetRef.current
    if (!targetCode || waitPhaseRef.current !== 'waiting') return
    const gen = ++waitGenRef.current
    handledRef.current = false
    setWaitEndedMsg(''); setPwErr('')
    void startApprovalWait(targetCode, gen)
  }

  const submitConnectPassword = async () => {
    const targetCode = waitTargetRef.current
    const pw = ctlPw.trim()
    if (!targetCode || !pw || pwBusy || waitPhaseRef.current !== 'waiting') return
    const gen = waitGenRef.current
    setPwBusy(true); setPwErr('')
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', pw)
    if (gen !== waitGenRef.current || handledRef.current) return
    setPwBusy(false)
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连接共享设备需要先登录码境账号。')
        return
      }
      setPwErr(r?.error || '密码不正确，请重试。')
      return
    }
    finishConnected(r)
  }
  const doConnectRef = useRef(doConnect); doConnectRef.current = doConnect
  const loginBusyRef = useRef(loginBusy); loginBusyRef.current = loginBusy
  useEvent('account:event', (r: any) => {
    if (!open || !loginBusyRef.current) return
    setLoginBusy(false)
    if (r?.state === 'ok') { setNeedLogin(false); setCtlErr(''); doConnectRef.current() }
    else if (r?.state && r.state !== 'pending') setCtlErr(r.error || '码境账号授权未完成，请重试。')
  })
  const startLogin = async () => {
    setLoginBusy(true); setCtlErr('')
    const r = await api.account_login()
    if (!r?.ok) { setLoginBusy(false); setCtlErr(r?.error || '发起码境账号登录失败。') }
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
      <Dialog open={open} onClose={() => !busy && onClose()} PaperProps={{ sx: { borderRadius: 3, width: 520, maxWidth: 'calc(100vw - 32px)' } }}>
        <DialogTitle sx={{ fontWeight: 700, pb: 1, pt: 2, px: 2.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <span>共享设备</span>
            {st.on && <Box component="span" sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main' }} />}
          </Box>
          <IconButton size="small" disabled={busy} onClick={onClose} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '4px !important', px: 2.5, pb: 2.6 }}>
          {/* 上半区：本机设备 ID 与临时/长期密码（类 ToDesk 合并双列卡片） */}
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
            {/* 左列：本机设备 ID */}
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontSize: 12, fontWeight: 600, color: 'text.secondary', mb: 0.6 }}>
                本机设备 ID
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

          {/* 下半区：远程控制设备（单行输入 ID 点击连接，在等待授权弹窗中可输密码直连） */}
          <Box sx={{ mt: 2.2 }}>
            <Typography sx={{ fontSize: 14, fontWeight: 700, mb: 1 }}>远程控制设备</Typography>
            <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
              <TextField
                size="small"
                fullWidth
                placeholder="输入对方设备 ID 或码境用户名"
                value={inputId}
                onChange={onIdChange}
                disabled={busy || loginBusy}
                onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy && parsedTarget) doConnect() }}
                inputProps={{ spellCheck: false, style: { fontFamily: 'Menlo, Monaco, Consolas, monospace', fontSize: 13.5 } }}
                sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
              />
              <Button
                variant="contained"
                disabled={busy || loginBusy || !parsedTarget}
                onClick={doConnect}
                sx={{ ...rounded, height: 40, px: 2.8, whiteSpace: 'nowrap', flexShrink: 0, fontWeight: 700, textTransform: 'none' }}
              >
                连接
              </Button>
            </Box>
            {needLogin && (
              <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.1 }} action={
                <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
                  {loginBusy ? '等待授权…' : '去登录'}
                </Button>
              }>
                {loginBusy ? '请在浏览器完成码境账号授权…' : (ctlErr || '连接共享设备需要先登录码境账号。')}
              </Alert>
            )}
            {!needLogin && ctlErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1.1 }}>{ctlErr}</Alert>}
          </Box>
        </DialogContent>
      </Dialog>

      {/* 等待对方授权 / 输入密码直连弹窗 */}
      <Dialog
        open={waitPhase !== 'idle'}
        onClose={() => { if (waitPhase === 'waiting') cancelWait() }}
        PaperProps={{ sx: { borderRadius: 3, width: 410, maxWidth: 'calc(100vw - 32px)' } }}
      >
        <DialogTitle sx={{ fontWeight: 700, pb: 0.8, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Typography noWrap sx={{ fontWeight: 700, fontSize: 17 }}>
            连接 {waitTarget}
          </Typography>
          <IconButton size="small" disabled={waitPhase === 'connecting'} onClick={cancelWait} sx={{ color: 'text.secondary' }}>
            <CloseRounded fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent sx={{ pt: '6px !important', pb: 2.4 }}>
          {waitPhase === 'waiting' ? (
            <>
              <Box sx={(th) => ({
                display: 'flex', alignItems: 'center', gap: 1.3,
                px: 1.8, py: 1.5, borderRadius: 2,
                bgcolor: alpha(th.palette.primary.main, dark ? 0.1 : 0.06),
              })}>
                {!waitEndedMsg && <CircularProgress size={18} thickness={4.5} />}
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography sx={{ fontSize: 13.5, fontWeight: 600, color: waitEndedMsg ? 'warning.main' : 'text.primary' }}>
                    {waitEndedMsg ? waitEndedMsg : '已发送连接申请，等待对方点击「允许」…'}
                  </Typography>
                </Box>
                {waitEndedMsg && (
                  <Button size="small" onClick={retryApproval} sx={{ ...rounded, flexShrink: 0, fontWeight: 600, textTransform: 'none' }}>
                    重新申请
                  </Button>
                )}
              </Box>

              <Divider sx={{ my: 2 }}>
                <Typography variant="caption" color="text.secondary">或输入密码直接连接</Typography>
              </Divider>

              <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                <TextField
                  size="small"
                  fullWidth
                  autoFocus
                  placeholder="输入临时密码或长期密码"
                  type={ctlPwShow ? 'text' : 'password'}
                  autoComplete="new-password"
                  value={ctlPw}
                  onChange={(e) => { setCtlPw(e.target.value); setPwErr('') }}
                  disabled={pwBusy}
                  onKeyDown={(e) => { if (e.key === 'Enter' && !pwBusy && ctlPw.trim()) submitConnectPassword() }}
                  sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
                  InputProps={{
                    endAdornment: (
                      <InputAdornment position="end">
                        <IconButton size="small" tabIndex={-1} title={ctlPwShow ? '隐藏密码' : '显示密码'} onClick={() => setCtlPwShow((s) => !s)} edge="end">
                          {ctlPwShow ? <VisibilityRounded sx={{ fontSize: 17 }} /> : <VisibilityOffRounded sx={{ fontSize: 17 }} />}
                        </IconButton>
                      </InputAdornment>
                    ),
                  }}
                />
                <Button
                  variant="contained"
                  disabled={pwBusy || !ctlPw.trim()}
                  onClick={submitConnectPassword}
                  sx={{ ...rounded, height: 40, px: 2, whiteSpace: 'nowrap', flexShrink: 0, fontWeight: 700, textTransform: 'none' }}
                >
                  {pwBusy ? '验证中…' : '密码直连'}
                </Button>
              </Box>
              {pwErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1.2, py: 0.25 }}>{pwErr}</Alert>}

              <Button
                fullWidth
                color="inherit"
                disabled={pwBusy}
                onClick={cancelWait}
                sx={{ borderRadius: 2, mt: 1.8, color: 'text.secondary', textTransform: 'none' }}
              >
                取消
              </Button>
            </>
          ) : (
            <Box sx={{ py: 1 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 0.8 }}>
                <Typography variant="body2" sx={{ fontWeight: 600, color: 'text.primary' }}>
                  {ctlProg?.text || '正在建立连接…'}
                </Typography>
                <Typography variant="caption" color="text.secondary" sx={{ fontFamily: 'Consolas, monospace', ml: 1, flexShrink: 0 }}>
                  {ctlProg?.pct ?? 20}%
                </Typography>
              </Box>
              <LinearProgress variant="determinate" value={ctlProg?.pct ?? 20} sx={{ borderRadius: 1, height: 6 }} />
            </Box>
          )}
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
