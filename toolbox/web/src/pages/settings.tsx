import LinkOffOutlined from '@mui/icons-material/LinkOffOutlined'
import PersonOutline from '@mui/icons-material/PersonOutline'
import PaletteOutlined from '@mui/icons-material/PaletteOutlined'
import CodeOutlined from '@mui/icons-material/CodeOutlined'
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import InfoOutlined from '@mui/icons-material/InfoOutlined'
import BugReportOutlined from '@mui/icons-material/BugReportOutlined'
import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined'
import OpenInNew from '@mui/icons-material/OpenInNew'
import EditOutlined from '@mui/icons-material/EditOutlined'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutline'
import TerminalOutlined from '@mui/icons-material/TerminalOutlined'
import { Avatar, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { rounded, Row, Segment } from '../components/common'
import { EditorSettingsDialog } from '../components/editor-settings'
import { getPrefs } from '../ide/editor-prefs'
import { EnhancedCard } from '../components/enhanced-card'
import { useEvent } from '../hooks'

// 编辑码境账号：头像 / 用户名 / 个性签名 / 邮箱（邮箱要发验证码确认；实验订阅的通知邮件就发到这里）
function AccountEdit({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => void }) {
  const [d, setD] = useState<any>(null)
  const [name, setName] = useState('')
  const [bio, setBio] = useState('')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState(false)
  const [msg, setMsg] = useState<{ k: string; ok: boolean; t: string } | null>(null)
  const [busy, setBusy] = useState('')
  const load = async () => {
    const r: any = await api.account_detail()
    if (r.ok) { setD(r); setName(r.username); setBio(r.bio) } else setMsg({ k: 'all', ok: false, t: r.error || '读不到账号信息' })
  }
  useEffect(() => { if (open) { setD(null); setMsg(null); setSent(false); setCode(''); setEmail(''); load() } }, [open])
  const run = async (k: string, fn: () => Promise<any>, okText: string, after?: (r: any) => void) => {
    setBusy(k); setMsg(null)
    const r = await fn()
    setBusy('')
    if (r.code === 'cancel') return
    setMsg({ k, ok: !!r.ok, t: r.ok ? okText : r.error || '操作失败' })
    if (r.ok) { after?.(r); await load(); onChanged() }
  }
  const row = (k: string, label: string, body: React.ReactNode) => (
    <Box sx={{ mb: 2 }}>
      <Typography sx={{ fontSize: 13, mb: 0.6 }}>{label}</Typography>
      {body}
      {msg?.k === k && <Typography sx={{ fontSize: 12.5, mt: 0.6, color: msg.ok ? 'success.main' : 'error.main' }}>{msg.t}</Typography>}
    </Box>
  )
  return (
    <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
      <DialogTitle sx={{ fontSize: 16 }}>编辑码境账号</DialogTitle>
      <DialogContent>
        {!d ? (msg ? <Typography color="error" sx={{ fontSize: 13 }}>{msg.t}</Typography> : <CircularProgress size={22} />) : (
          <>
            {row('avatar', '头像', (
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                <Avatar src={d.avatar || undefined} sx={{ width: 52, height: 52, bgcolor: 'primary.main', fontWeight: 700 }}>{(d.name || '码')[0]}</Avatar>
                <Button size="small" variant="outlined" sx={rounded} disabled={busy === 'avatar'} onClick={() => run('avatar', () => api.account_avatar_pick(), '头像已更新')}>{busy === 'avatar' ? '上传中…' : '更换图片'}</Button>
              </Box>
            ))}
            {row('name', '用户名（3–32 位字母或数字，30 天内可改一次）', (
              <Box sx={{ display: 'flex', gap: 1 }}>
                <TextField size="small" fullWidth value={name} onChange={(e) => setName(e.target.value)} />
                <Button variant="outlined" sx={rounded} disabled={busy === 'name' || !name.trim() || name.trim().toLowerCase() === d.username} onClick={() => run('name', () => api.account_set_username(name), '用户名已修改')}>保存</Button>
              </Box>
            ))}
            {row('bio', '个性签名', (
              <Box sx={{ display: 'flex', gap: 1 }}>
                <TextField size="small" fullWidth value={bio} onChange={(e) => setBio(e.target.value)} inputProps={{ maxLength: 240 }} />
                <Button variant="outlined" sx={rounded} disabled={busy === 'bio' || bio.trim() === d.bio} onClick={() => run('bio', () => api.account_set_bio(bio), '已保存')}>保存</Button>
              </Box>
            ))}
            {row('email', `邮箱${d.has_email ? ` ${d.email}（${d.email_verified ? '已验证' : '未验证'}）` : ''}`, (
              <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                <Box sx={{ display: 'flex', gap: 1 }}>
                  <TextField size="small" fullWidth placeholder={d.has_email ? '换一个新邮箱' : '输入邮箱'} value={email} onChange={(e) => setEmail(e.target.value)} />
                  <Button variant="outlined" sx={{ ...rounded, whiteSpace: 'nowrap' }} disabled={busy === 'email' || !email.includes('@')} onClick={() => run('email', () => api.account_email_send(email), '验证码已发到这个邮箱，5 分钟内有效', () => setSent(true))}>发验证码</Button>
                </Box>
                {sent && (
                  <Box sx={{ display: 'flex', gap: 1 }}>
                    <TextField size="small" fullWidth placeholder="6 位验证码" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
                    <Button variant="contained" sx={rounded} disabled={busy === 'verify' || code.length !== 6} onClick={() => run('verify', () => api.account_email_verify(code), '邮箱已验证', () => { setSent(false); setCode(''); setEmail('') })}>验证</Button>
                  </Box>
                )}
                {msg?.k === 'verify' && <Typography sx={{ fontSize: 12.5, color: msg.ok ? 'success.main' : 'error.main' }}>{msg.t}</Typography>}
              </Box>
            ))}
          </>
        )}
      </DialogContent>
      <DialogActions><Button onClick={onClose}>关闭</Button></DialogActions>
    </Dialog>
  )
}

function Account() {
  const [st, setSt] = useState<any>(null)
  const [wait, setWait] = useState<null | { code: string }>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [edit, setEdit] = useState(false)
  const [email, setEmail] = useState<{ has: boolean; masked: string; ok: boolean } | null>(null)
  const [syncSt, setSyncSt] = useState<{ busy?: boolean; last_ok?: number; count?: number; error?: string } | null>(null)
  const refresh = () => api.account_status().then(setSt)
  const loadEmail = () => api.account_detail().then((r: any) => setEmail(r.ok ? { has: r.has_email, masked: r.email, ok: r.email_verified } : null))
  const loadSync = () => api.host_sync_status().then((r: any) => r && setSyncSt(r)).catch(() => { /* */ })

  useEffect(() => { refresh(); loadSync() }, [])
  useEffect(() => { if (st?.bound && !st.offline) { loadEmail(); loadSync() } }, [st?.bound, st?.offline])
  useEvent('hostsync:status', (r: any) => r && setSyncSt(r))
  useEvent('account:event', (r: any) => {
    setWait(null); setBusy(false)
    if (r.state === 'ok') { setSt(r.status); setErr(''); loadSync() }
    else if (r.state === 'denied') setErr('你在网页上拒绝了授权。')
    else if (r.state === 'expired') setErr('授权请求已过期，请重新点“用码境账号登录”。')
    else setErr(r.error || '授权失败，请重试。')
  })

  const login = async () => {
    setBusy(true); setErr('')
    const r = await api.account_login()
    if (!r.ok) { setBusy(false); return setErr(r.error || '无法发起授权。') }
    setWait({ code: r.user_code })
  }
  const cancel = () => { api.account_cancel(); setWait(null); setBusy(false) }
  const unbind = async () => { await api.account_unbind(); setSt({ bound: false }); setErr('') }

  return (
    <EnhancedCard title="码境账号" icon={<PersonOutline />}>
      <UserId />
      {st === null ? null : st.bound ? (
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1.5 }}>
            <Avatar src={st.avatar || undefined} sx={{ width: 48, height: 48, bgcolor: 'primary.main', fontWeight: 700 }}>{(st.name || '码')[0]}</Avatar>
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontWeight: 700, fontSize: 16 }}>{st.offline ? '账号暂离线' : st.name}</Typography>
              {!st.offline && st.username && st.username !== st.name && <Typography variant="caption">@{st.username}</Typography>}
            </Box>
          </Box>
          {email?.has && <Typography variant="caption" color={email.ok ? 'text.primary' : 'warning.main'} sx={{ display: 'block', mb: 1.5 }}>
            {email.masked}{!email.ok && '（未验证）'}
          </Typography>}
          {(syncSt?.busy || syncSt?.error) && <Typography variant="caption" color={syncSt?.error ? 'warning.main' : 'text.secondary'} sx={{ display: 'block', mb: 1.5 }}>
            {syncSt?.busy ? 'SSH 设备云同步中…' : `SSH 设备自动同步失败：${syncSt.error}`}
          </Typography>}
          <Box sx={{ display: 'flex', gap: 1 }}>
            {!st.offline && <Button variant="outlined" startIcon={<EditOutlined />} sx={rounded} onClick={() => setEdit(true)}>编辑</Button>}
            <Button variant="outlined" color="error" startIcon={<LinkOffOutlined />} sx={rounded} onClick={unbind}>解除绑定</Button>
          </Box>
          <AccountEdit open={edit} onClose={() => setEdit(false)} onChanged={() => { refresh(); loadEmail() }} />
        </Box>
      ) : wait ? (
        <Box>
          <Typography variant="caption">授权码</Typography>
          <Typography sx={{ fontFamily: 'Consolas, monospace', fontWeight: 800, fontSize: 30, letterSpacing: 3, mb: 1, userSelect: 'text' }}>{wait.code}</Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
            <CircularProgress size={18} /><Typography variant="body2">等待网页授权…</Typography>
            <Button size="small" sx={{ ml: 'auto' }} onClick={cancel}>取消</Button>
          </Box>
        </Box>
      ) : (
        <Box>
          {st.expired && <Typography variant="caption" color="warning.main" sx={{ display: 'block', mb: 1 }}>登录已过期，请重新登录。</Typography>}
          <Button variant="contained" size="large" disabled={busy} startIcon={<OpenInNew />} sx={rounded} onClick={login}>用码境账号登录</Button>
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
            登录后自动在 Windows / macOS / Android 三端同步 SSH 设备与通用密钥
          </Typography>
        </Box>
      )}
      {err && <Typography variant="caption" color="error.main" sx={{ display: 'block', mt: 1, userSelect: 'text' }}>{err}</Typography>}
    </EnhancedCard>
  )
}

function UserId() {
  const [id, setId] = useState('')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    api.share_device_id().then((r: any) => { if (r?.id) setId(r.id) }).catch(() => { /* */ })
  }, [])
  const doCopy = () => {
    if (!id) return
    navigator.clipboard?.writeText(id)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, flexWrap: 'wrap', mb: 1.5 }}>
      <Typography variant="body2">用户 ID</Typography>
      <Typography sx={{ fontFamily: 'Consolas, monospace', fontWeight: 800, fontSize: 22, letterSpacing: 1.5, userSelect: 'text' }}>
        {id || '—'}
      </Typography>
      <Button size="small" variant="outlined" sx={{ ...rounded, ml: 'auto' }} disabled={!id}
        startIcon={copied ? <CheckCircleOutline fontSize="small" color="success" /> : <ContentCopyOutlined fontSize="small" />}
        onClick={doCopy}>
        {copied ? '已复制' : '复制'}
      </Button>
    </Box>
  )
}

function DownloadCard() {
  const [d, setD] = useState<{ path: string; custom: boolean } | null>(null)
  useEffect(() => { api.download_dir_info().then(setD) }, [])
  return (
    <EnhancedCard title="文件保存位置" icon={<FolderOutlined />}>
      <Typography sx={{ fontFamily: 'Consolas, monospace', fontSize: 13, wordBreak: 'break-all', userSelect: 'text', mb: 1 }}>{d?.path || ''}</Typography>
      <Box sx={{ display: 'flex', gap: 1 }}>
        <Button size="small" variant="outlined" sx={rounded} onClick={async () => setD(await api.download_dir_pick())}>更改</Button>
        <Button size="small" variant="outlined" sx={rounded} onClick={() => d && api.open_path(d.path)}>打开</Button>
        {d?.custom && <Button size="small" sx={rounded} onClick={async () => setD(await api.download_dir_reset())}>恢复默认</Button>}
      </Box>
    </EnhancedCard>
  )
}

function LogCard() {
  const [d, setD] = useState<{ level: string; size: number } | null>(null)
  const [changing, setChanging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  useEffect(() => { api.log_info().then(setD) }, [])

  const setEnabled = async (enabled: boolean) => {
    setChanging(true)
    setMsg(null)
    try {
      const r = await api.log_set_level(enabled ? 'debug' : 'off')
      if (r?.ok) setD(r)
      else setMsg({ ok: false, t: r?.error || '设置日志失败' })
    } catch {
      setMsg({ ok: false, t: '设置日志失败' })
    } finally {
      setChanging(false)
    }
  }
  const upload = async () => {
    setUploading(true)
    setMsg(null)
    try {
      const r = await api.log_upload()
      setMsg(r?.ok ? { ok: true, t: `已上传（编号 ${r.id}）` } : { ok: false, t: r?.error || '上传失败' })
    } catch {
      setMsg({ ok: false, t: '上传失败' })
    } finally {
      setUploading(false)
    }
  }
  return (
    <EnhancedCard title="日志" icon={<BugReportOutlined />}
      action={<Switch checked={!!d && d.level !== 'off'} disabled={!d || changing}
        slotProps={{ input: { 'aria-label': '开启调试日志' } }} onChange={(_, enabled) => setEnabled(enabled)} />}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Button size="small" variant="outlined" startIcon={uploading ? <CircularProgress size={14} /> : <CloudUploadOutlined />}
          sx={rounded} disabled={uploading || !d?.size} onClick={upload}>{uploading ? '上传中…' : '上传日志'}</Button>
        <Button size="small" variant="outlined" sx={rounded} onClick={() => api.log_open()}>打开位置</Button>
        {msg && <Typography variant="caption" role="status" color={msg.ok ? 'success.main' : 'error.main'}>{msg.t}</Typography>}
      </Box>
    </EnhancedCard>
  )
}

function SysSshdCard() {
  const [s, setS] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [ask, setAsk] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  const load = () => api.syssshd_status?.().then((r: any) => r?.ok && setS(r)).catch(() => {})
  useEffect(() => { load() }, [])
  useEvent('syssshd:progress', (d: any) => d?.text && setMsg({ ok: true, t: d.text }))
  useEvent('syssshd:done', (d: any) => {
    setBusy(false)
    if (d?.status) setS({ ok: true, ...d.status })
    setMsg(d?.ok ? null : d?.cancelled ? { ok: false, t: '已取消' } : { ok: false, t: d?.error || '没成功' })
  })
  if (!s?.supported) return null
  const on = !!s.enabled
  const toggle = () => {
    if (busy) return
    if (on) { setBusy(true); setMsg({ ok: true, t: '正在关闭…' }); api.syssshd_disable() }
    else setAsk(true)
  }
  const go = () => { setAsk(false); setBusy(true); setMsg({ ok: true, t: '等待管理员确认…' }); api.syssshd_enable() }
  let line = ''
  if (on) {
    if (!s.running) line = '系统 sshd 没在运行'
  }
  return (
    <EnhancedCard
      title="系统 SSH"
      icon={<TerminalOutlined />}
      action={busy ? <CircularProgress size={18} sx={{ mr: 1 }} /> : <Switch checked={on} slotProps={{ input: { 'aria-label': '开启系统 SSH' } }} onChange={toggle} />}
    >
      {line && <Typography variant="caption" color={s.running ? 'text.secondary' : 'warning.main'} component="div" sx={{ mt: 0.6 }}>{line}</Typography>}
      {on && s.upnp_error && !s.wan && <Typography variant="caption" color="text.disabled" component="div" sx={{ mt: 0.3 }}>{s.upnp_error}</Typography>}
      {on && s.keys_pending > 0 && (
        <Typography variant="caption" color="warning.main" component="div" sx={{ mt: 0.4 }}>
          有 {s.keys_pending} 台新设备还没授权 <Button size="small" sx={{ py: 0, minWidth: 0 }} onClick={go}>授权</Button>
        </Typography>
      )}
      {msg && <Typography variant="caption" color={msg.ok ? 'text.secondary' : 'error.main'} component="div" sx={{ mt: 0.4 }}>{msg.t}</Typography>}
      <Dialog open={ask} onClose={() => setAsk(false)} PaperProps={{ sx: { borderRadius: 3, width: 400 } }}>
        <DialogTitle sx={{ fontWeight: 700 }}>开启系统 SSH？</DialogTitle>
        <DialogContent>
          <Typography variant="body2" component="div" sx={{ lineHeight: 1.9 }}>
            · 需要管理员确认一次{s.installed ? '' : '（会安装系统自带的 OpenSSH 服务端）'}<br />
            · 只允许同账号设备的密钥登录，不能用密码登录<br />
            · 路由器支持 UPnP 时，自动映射一个端口给外层内网
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setAsk(false)}>取消</Button>
          <Button variant="contained" onClick={go}>开启</Button>
        </DialogActions>
      </Dialog>
    </EnhancedCard>
  )
}

export default function SettingsPage({ pref, setPref, version }: { pref: 'light' | 'dark' | 'system'; setPref: (m: 'light' | 'dark' | 'system') => void; version: string }) {
  const [upd, setUpd] = useState('')
  const [updateUrl, setUpdateUrl] = useState('')
  const [autoSt, setAutoSt] = useState<{ enabled: boolean; supported: boolean }>({ enabled: false, supported: true })
  const [autoBusy, setAutoBusy] = useState(false)
  const [autoErr, setAutoErr] = useState('')
  const [edOpen, setEdOpen] = useState(false)             // 编辑器设置（二级窗口）
  const waiting = useRef(false)
  useEffect(() => {
    api.autostart_get().then((r: any) => { if (r) setAutoSt({ enabled: !!r.enabled, supported: !!r.supported }) }).catch(() => { /* */ })
  }, [])
  const toggleAutostart = async (_: any, v: boolean) => {
    setAutoBusy(true); setAutoErr('')
    const r = await api.autostart_set(v)
    setAutoBusy(false)
    if (r?.ok) setAutoSt({ enabled: !!r.enabled, supported: !!r.supported })
    else setAutoErr(r?.error || '设置开机自启失败')
  }
  // 点“检查更新”后，最新就提示已是最新；有新版会弹出更新确认弹窗，由用户决定是否立即更新
  useEvent('update:state', (d: any) => {
    setUpdateUrl(d.state === 'download' ? d.url : '')
    if (!waiting.current) return
    if (d.state === 'download') { waiting.current = false; setUpd(d.text) }
    else if (d.state === 'available') { waiting.current = false; setUpd(`发现新版本 v${d.version}`) }
    else if (d.state === 'ok') { waiting.current = false; setUpd(d.text === '最新' ? '已是最新版本。' : d.text) }
    else if (d.state === 'busy') setUpd(d.text || '正在更新…')
    else { waiting.current = false; setUpd(d.text || '检查更新失败，稍后再试。') }
  })
  return (
    <BasePage title="设置">
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 1.5, alignItems: 'start' }}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <Account />
          <SysSshdCard />
        </Box>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <EnhancedCard title="常规与外观" icon={<PaletteOutlined />}>
            <Row label="主题模式"><Segment value={pref === 'dark' ? 1 : pref === 'system' ? 2 : 0} options={['浅色', '深色', '系统']} onChange={(i) => setPref(i === 1 ? 'dark' : i === 2 ? 'system' : 'light')} /></Row>
            <Row label="开机自启"><Switch checked={autoSt.enabled} disabled={autoBusy || !autoSt.supported}
              slotProps={{ input: { 'aria-label': '开机自启' } }} onChange={toggleAutostart} /></Row>
            {autoErr && <Typography variant="caption" color="error.main" component="div" sx={{ mt: 0.5 }}>{autoErr}</Typography>}
          </EnhancedCard>
          <EnhancedCard title="编辑器" icon={<CodeOutlined />}>
            <Row label="编辑器设置">
              <Button size="small" color="inherit" endIcon={<ChevronRightRounded />} onClick={() => setEdOpen(true)} sx={{ ...rounded, textTransform: 'none', fontWeight: 600, color: 'text.secondary' }}>
                {(() => { const p = getPrefs(); return `${p.fontSize}px · ${p.autoSave ? '自动保存' : '手动保存'}` })()}
              </Button>
            </Row>
          </EnhancedCard>
          <EditorSettingsDialog open={edOpen} onClose={() => setEdOpen(false)} />
          <DownloadCard />
          <LogCard />
          <EnhancedCard title="关于" icon={<InfoOutlined />}>
            <Row label="码境工具箱"><Typography>v{version}</Typography></Row>
            <Button variant="outlined" size="small" sx={{ ...rounded, alignSelf: 'flex-start', mt: 0.5 }} onClick={() => { waiting.current = true; setUpd('正在检查…'); api.update_check() }}>检查更新</Button>
            {updateUrl && <Button size="small" sx={{ alignSelf: 'flex-start' }} onClick={() => api.open_url(updateUrl)}>打开 macOS 下载页</Button>}
            {upd && <Typography variant="caption" sx={{ mt: 1 }}>{upd}</Typography>}
            <Button size="small" sx={{ ...rounded, alignSelf: 'flex-start' }} onClick={() => api.open_url('https://github.com/rustdesk/rustdesk')}>
              RustDesk（AGPL-3.0）
            </Button>
          </EnhancedCard>
        </Box>
      </Box>
    </BasePage>
  )
}
