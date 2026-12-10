import LinkOffOutlined from '@mui/icons-material/LinkOffOutlined'
import PersonOutline from '@mui/icons-material/PersonOutline'
import PaletteOutlined from '@mui/icons-material/PaletteOutlined'
import DownloadOutlined from '@mui/icons-material/DownloadOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import VpnKeyOutlined from '@mui/icons-material/VpnKeyOutlined'
import InfoOutlined from '@mui/icons-material/InfoOutlined'
import BugReportOutlined from '@mui/icons-material/BugReportOutlined'
import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined'
import SyncOutlined from '@mui/icons-material/SyncOutlined'
import OpenInNew from '@mui/icons-material/OpenInNew'
import EditOutlined from '@mui/icons-material/EditOutlined'
import BadgeOutlined from '@mui/icons-material/BadgeOutlined'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutline'
import { Avatar, Box, Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { InfoTip, rounded, Row, Segment } from '../components/common'
import { EnhancedCard } from '../components/enhanced-card'
import { useEvent } from '../hooks'

// 码境账号（设置页最上面的卡片）。2026-11-24 起显示；要再隐藏就改成 false
const SHOW_ACCOUNT = true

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
      <Typography sx={{ fontSize: 13, color: 'text.secondary', mb: 0.6 }}>{label}</Typography>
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
            {row('name', '用户名（3-32 位字母或数字，30 天内只能改一次；共享设备时对方也可以直接用用户名连接）', (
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
            {row('email', `邮箱${d.has_email ? `：${d.email}（${d.email_verified ? '已验证' : '未验证'}）` : '：还没有绑定'} · 实验订阅的通知邮件会发到这里`, (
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
  const refresh = () => api.account_status().then(setSt)
  const loadEmail = () => api.account_detail().then((r: any) => setEmail(r.ok ? { has: r.has_email, masked: r.email, ok: r.email_verified } : null))

  useEffect(() => { refresh() }, [])
  useEffect(() => { if (st?.bound && !st.offline) loadEmail() }, [st?.bound, st?.offline])
  useEvent('account:event', (r: any) => {
    setWait(null); setBusy(false)
    if (r.state === 'ok') { setSt(r.status); setErr('') }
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

  const title = <Box sx={{ display: 'flex', alignItems: 'center' }}><Typography variant="h6" sx={{ fontWeight: 'medium', fontSize: 16 }}>码境账号</Typography>
    <InfoTip text="点“用码境账号登录”会打开码境网页，你在网页上点“授权”即可。工具箱不接触你的密码，只保存一条加密的登录凭证；解绑会让它立即作废。" /></Box>

  return (
    <EnhancedCard title={title} icon={<PersonOutline />}>
      {st === null ? null : st.bound ? (
        <Box>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 1.5 }}>
            <Avatar src={st.avatar || undefined} sx={{ width: 48, height: 48, bgcolor: 'primary.main', fontWeight: 700 }}>{(st.name || '码')[0]}</Avatar>
            <Box sx={{ minWidth: 0 }}>
              <Typography sx={{ fontWeight: 700, fontSize: 16 }}>{st.offline ? '已绑定' : st.name}</Typography>
              <Typography variant="caption" color="text.secondary">{st.offline ? '暂时连不上服务器，无法确认账号状态' : st.username}</Typography>
            </Box>
          </Box>
          {email && <Typography variant="caption" color={email.has && email.ok ? 'text.secondary' : 'warning.main'} sx={{ display: 'block', mb: 1.5 }}>{email.has ? `邮箱 ${email.masked}（${email.ok ? '已验证，可接收实验结束通知' : '未验证'}）` : '还没有绑定邮箱，绑定后才能订阅实验结束通知'}</Typography>}
          <Box sx={{ display: 'flex', gap: 1 }}>
            {!st.offline && <Button variant="outlined" startIcon={<EditOutlined />} sx={rounded} onClick={() => setEdit(true)}>编辑</Button>}
            <Button variant="outlined" color="error" startIcon={<LinkOffOutlined />} sx={rounded} onClick={unbind}>解除绑定</Button>
          </Box>
          <AccountEdit open={edit} onClose={() => setEdit(false)} onChanged={() => { refresh(); loadEmail() }} />
        </Box>
      ) : wait ? (
        <Box>
          <Typography variant="caption" color="text.secondary">授权码（和网页上显示的一致才点“授权”）</Typography>
          <Typography sx={{ fontFamily: 'Consolas, monospace', fontWeight: 800, fontSize: 30, letterSpacing: 3, mb: 1, userSelect: 'text' }}>{wait.code}</Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
            <CircularProgress size={18} /><Typography variant="body2" color="text.secondary">等待你在网页上授权…</Typography>
            <Button size="small" sx={{ ml: 'auto' }} onClick={cancel}>取消</Button>
          </Box>
        </Box>
      ) : (
        <Box>
          {st.expired && <Typography variant="caption" color="warning.main" sx={{ display: 'block', mb: 1 }}>登录已过期，请重新登录。</Typography>}
          <Button variant="contained" size="large" disabled={busy} startIcon={<OpenInNew />} sx={rounded} onClick={login}>用码境账号登录</Button>
        </Box>
      )}
      {err && <Typography variant="caption" color="error.main" sx={{ display: 'block', mt: 1, userSelect: 'text' }}>{err}</Typography>}
    </EnhancedCard>
  )
}

function UserIdCard() {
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
    <EnhancedCard title={<Box sx={{ display: 'flex', alignItems: 'center' }}><Typography variant="h6" sx={{ fontWeight: 'medium', fontSize: 16 }}>用户 ID</Typography>
      <InfoTip text="每台电脑的固定用户 ID（重启不变）。默认已开启共享等待连接，对方在码境工具箱输入你的用户 ID（或码境用户名）即可发起 SSH / 远程桌面连接，需你点击「允许」或输入临时/长期密码才放行。" /></Box>} icon={<BadgeOutlined />}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 0.8 }}>
        <Typography sx={{ fontFamily: 'Consolas, monospace', fontWeight: 800, fontSize: 22, letterSpacing: 1.5, userSelect: 'text' }}>
          {id || '—'}
        </Typography>
        <Button size="small" variant="outlined" sx={{ ...rounded, ml: 'auto' }} disabled={!id}
          startIcon={copied ? <CheckCircleOutline fontSize="small" color="success" /> : <ContentCopyOutlined fontSize="small" />}
          onClick={doCopy}>
          {copied ? '已复制' : '复制'}
        </Button>
      </Box>
      <Typography variant="caption" color="text.secondary" component="div">
        默认已开启共享等待连接（需你点击弹窗允许或输入临时/长期密码），支持 SSH 与内置远程桌面；登录码境账号后也支持用用户名连接。
      </Typography>
    </EnhancedCard>
  )
}

function HostSyncCard() {
  const [st, setSt] = useState<{ account: boolean; enabled: boolean; user: string; last_ok: number } | null>(null)
  const [pw, setPw] = useState('')
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  const load = () => api.host_sync_status().then(setSt).catch(() => { /* */ })
  useEffect(() => { load() }, [])
  const enable = async () => {
    setBusy(true); setMsg(null)
    const r = await api.host_sync_enable(pw)
    setBusy(false)
    if (r?.ok) { setPw(''); setMsg({ ok: true, t: r.message || '已开启主机同步' }); load() }
    else setMsg({ ok: false, t: r?.error || '开启同步失败' })
  }
  const syncNow = async () => {
    setBusy(true); setMsg(null)
    const r = await api.host_sync_now()
    setBusy(false)
    setMsg(r?.ok ? { ok: true, t: r.message || '同步完成' } : { ok: false, t: r?.error || '同步失败' })
    if (r?.ok) load()
  }
  const disable = async () => {
    await api.host_sync_disable(); setMsg({ ok: true, t: '已关闭本机同步' }); load()
  }
  return (
    <EnhancedCard title={<Box sx={{ display: 'flex', alignItems: 'center' }}><Typography variant="h6" sx={{ fontWeight: 'medium', fontSize: 16 }}>主机云同步（PC ↔ 手机）</Typography>
      <InfoTip text="端到端加密（Argon2id + AES-256-GCM）同步 SSH 主机列表、密码与通用 Ed25519 密钥到码境云端，服务器只存密文；手机端登录同一码境账号并输入同步口令即可一键同步。" /></Box>} icon={<SyncOutlined />}>
      {!st ? null : !st.account ? (
        <Typography variant="body2" color="text.secondary">请先在上方登录码境账号后开启主机云同步。</Typography>
      ) : st.enabled ? (
        <Box>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            已开启端到端加密同步{st.last_ok ? ` · 上次同步：${new Date(st.last_ok * 1000).toLocaleString()}` : ''}
          </Typography>
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            <Button size="small" variant="contained" sx={rounded} disabled={busy} onClick={syncNow}>{busy ? '同步中…' : '立即同步'}</Button>
            <Button size="small" variant="outlined" color="error" sx={rounded} disabled={busy} onClick={disable}>关闭同步</Button>
          </Box>
        </Box>
      ) : (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
          <Typography variant="caption" color="text.secondary">输入至少 4 位同步口令（用于本机与手机端本地加解密，服务器不保存口令）。</Typography>
          <Box sx={{ display: 'flex', gap: 1 }}>
            <TextField size="small" type="password" fullWidth placeholder="输入同步口令" value={pw} onChange={(e) => setPw(e.target.value)} />
            <Button variant="contained" sx={{ ...rounded, whiteSpace: 'nowrap' }} disabled={busy || pw.length < 4} onClick={enable}>{busy ? '处理中…' : '开启并同步'}</Button>
          </Box>
        </Box>
      )}
      {msg && <Typography variant="caption" color={msg.ok ? 'success.main' : 'error.main'} sx={{ display: 'block', mt: 1 }}>{msg.t}</Typography>}
    </EnhancedCard>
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

// 日志：档位（关闭 / 日志 / 调试）+ 一键上传到码境服务器 + 打开日志文件夹。上传要登录码境账号，点按钮才会传
const LOG_LEVELS = ['off', 'info', 'debug']
function LogCard() {
  const [d, setD] = useState<{ level: string; path: string; size: number } | null>(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  useEffect(() => { api.log_info().then(setD) }, [])
  const mb = (n: number) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')
  const setLevel = async (i: number) => { const r = await api.log_set_level(LOG_LEVELS[i]); if (r?.ok) setD(r) }
  const upload = async () => {
    setBusy(true); setMsg(null)
    const r = await api.log_upload()
    setBusy(false)
    setMsg(r?.ok ? { ok: true, t: `已上传（编号 ${r.id}）。` } : { ok: false, t: r?.error || '上传失败。' })
  }
  const idx = Math.max(0, LOG_LEVELS.indexOf(d?.level || 'info'))
  return (
    <EnhancedCard title={<Box sx={{ display: 'flex', alignItems: 'center' }}><Typography variant="h6" sx={{ fontWeight: 'medium', fontSize: 16 }}>日志</Typography>
      <InfoTip text="日志：记录启动、SSH 连接成败和各处报错，默认就是这一档。调试：再记下每一步操作和连接细节，文件会大一些，排查问题时才开。密码、密钥不会写进日志。" /></Box>} icon={<BugReportOutlined />}>
      <Row label="记录档位"><Segment value={idx} options={['关闭', '日志', '调试']} onChange={setLevel} /></Row>
      <Typography variant="caption" color="text.secondary" component="div" sx={{ wordBreak: 'break-all', userSelect: 'text', mb: 1 }}>{d?.path}{d ? `（共 ${mb(d.size)}）` : ''}</Typography>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Button size="small" variant="outlined" startIcon={busy ? <CircularProgress size={14} /> : <CloudUploadOutlined />} sx={rounded} disabled={busy || d?.size === 0} onClick={upload}>{busy ? '上传中…' : '上传日志'}</Button>
        <Button size="small" variant="outlined" sx={rounded} onClick={() => api.log_open()}>打开位置</Button>
        {msg && <Typography variant="caption" color={msg.ok ? 'success.main' : 'error.main'}>{msg.t}</Typography>}
      </Box>
      <Typography variant="caption" color="text.disabled" component="div" sx={{ mt: 1 }}>上传只在你点按钮时发生，会把最近的日志（已抹掉密码）传到码境服务器；日志里可能有主机地址和用户名。</Typography>
    </EnhancedCard>
  )
}

function KeyCard() {
  const [k, setK] = useState<any>(null)
  const [msg, setMsg] = useState('')
  useEffect(() => { api.ssh_key_info().then(setK) }, [])
  const save = async () => { setMsg(''); const r = await api.ssh_key_export(); if (r.ok) setMsg('已保存到文件保存位置。'); else if (!r.cancelled) setMsg(r.error || '保存失败') }
  return (
    <EnhancedCard title={<Box sx={{ display: 'flex', alignItems: 'center' }}><Typography variant="h6" sx={{ fontWeight: 'medium', fontSize: 16 }}>SSH 通用密钥</Typography>
      <InfoTip text="所有主机共用同一对密钥。在 SSH 管理里点主机右边的“+密钥”图标，就会把它配到那台主机上（第一次会自动生成）。" /></Box>} icon={<VpnKeyOutlined />}>
      {k && (k.exists
        ? <>
            <Typography variant="body2" color="text.secondary" sx={{ wordBreak: 'break-all', userSelect: 'text', mb: 1 }}>{k.path}（及 .pub）</Typography>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
              <Button size="small" variant="outlined" startIcon={<DownloadOutlined />} sx={rounded} onClick={save}>下载密钥</Button>
              {msg && <Typography variant="caption" color={msg.startsWith('已') ? 'success.main' : 'error.main'}>{msg}</Typography>}
            </Box>
          </>
        : <Typography variant="body2" color="text.secondary">还没有通用密钥。在 SSH 管理里点主机右边的“+密钥”图标，会自动生成并配上。</Typography>)}
    </EnhancedCard>
  )
}

export default function SettingsPage({ pref, setPref, version, top, setTop }: { pref: 'light' | 'dark' | 'system'; setPref: (m: 'light' | 'dark' | 'system') => void; version: string; top?: boolean; setTop?: (v: boolean) => void }) {
  const [upd, setUpd] = useState('')
  const [updateUrl, setUpdateUrl] = useState('')
  const [autoSt, setAutoSt] = useState<{ enabled: boolean; supported: boolean }>({ enabled: false, supported: true })
  const [autoBusy, setAutoBusy] = useState(false)
  const [autoErr, setAutoErr] = useState('')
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
  // 点“检查更新”后，在这里直接给结果：最新就说最新；有新版就说发现新版并自动更新（后台下载、换好后自己重启）
  useEvent('update:state', (d: any) => {
    setUpdateUrl(d.state === 'download' ? d.url : '')
    if (!waiting.current) return
    if (d.state === 'download') { waiting.current = false; setUpd(d.text) }
    else if (d.state === 'ok') { waiting.current = false; setUpd(String(d.text).startsWith('有新版') ? `发现${String(d.text).slice(2)}（源码版不自动更新）` : d.text === '最新' ? '已是最新版本。' : d.text) }
    else if (d.state === 'busy') setUpd(`发现新版本，正在自动更新…${d.text.includes('%') ? ' ' + d.text.replace('更新中 ', '') : ''}`)
    else { waiting.current = false; setUpd('检查更新失败，稍后再试。') }
  })
  return (
    <BasePage title="设置">
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 1.5, alignItems: 'start' }}>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {SHOW_ACCOUNT && <Account />}
          <UserIdCard />
          <HostSyncCard />
        </Box>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          <EnhancedCard title="常规与外观" icon={<PaletteOutlined />}>
            <Row label="主题模式"><Segment value={pref === 'dark' ? 1 : pref === 'system' ? 2 : 0} options={['浅色', '深色', '系统']} onChange={(i) => setPref(i === 1 ? 'dark' : i === 2 ? 'system' : 'light')} /></Row>
            <Row label="新布局（试用）"><Segment value={top ? 1 : 0} options={['侧边栏', '顶部栏']} onChange={(i) => setTop?.(i === 1)} /></Row>
            <Row label="开机自启"><Switch checked={autoSt.enabled} disabled={autoBusy || !autoSt.supported} onChange={toggleAutostart} /></Row>
            {autoErr && <Typography variant="caption" color="error.main" component="div" sx={{ mt: 0.5 }}>{autoErr}</Typography>}
          </EnhancedCard>
          <DownloadCard />
          <KeyCard />
          <LogCard />
          <EnhancedCard title="关于" icon={<InfoOutlined />}>
            <Row label="码境工具箱"><Typography color="text.secondary">v{version}</Typography></Row>
            <Button variant="outlined" size="small" sx={{ ...rounded, alignSelf: 'flex-start', mt: 0.5 }} onClick={() => { waiting.current = true; setUpd('正在检查…'); api.update_check() }}>检查更新</Button>
            {updateUrl && <Button size="small" sx={{ alignSelf: 'flex-start' }} onClick={() => api.open_url(updateUrl)}>打开 macOS 下载页</Button>}
            {upd && <Typography variant="caption" color="text.secondary" sx={{ mt: 1 }}>{upd}</Typography>}
            <Typography variant="caption" color="text.disabled" component="div" sx={{ mt: 1.2 }}>
              内置远程桌面基于开源项目 RustDesk 1.5.5（AGPL-3.0）。
            </Typography>
          </EnhancedCard>
        </Box>
      </Box>
    </BasePage>
  )
}
