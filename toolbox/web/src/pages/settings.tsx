import BugReportOutlined from '@mui/icons-material/BugReportOutlined'
import CheckRounded from '@mui/icons-material/CheckRounded'
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import CodeOutlined from '@mui/icons-material/CodeOutlined'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import PaletteOutlined from '@mui/icons-material/PaletteOutlined'
import PersonOutline from '@mui/icons-material/PersonOutline'
import PhotoCameraOutlined from '@mui/icons-material/PhotoCameraOutlined'
import PowerSettingsNewRounded from '@mui/icons-material/PowerSettingsNewRounded'
import { alpha, Avatar, Box, Button, ButtonBase, CircularProgress, Dialog, IconButton, InputAdornment, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useState, type ReactNode } from 'react'

import { api, emitLocal } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { AskDialog, rounded, Segment } from '../components/common'
import { EditorSettingsDialog } from '../components/editor-settings'
import { useMorph } from '../components/morph'
import { useEvent } from '../hooks'
import { getPrefs } from '../ide/editor-prefs'

const MONO = 'Consolas, Menlo, Monaco, monospace'
const card = { borderRadius: 3, bgcolor: (th: any) => (th.palette.mode === 'dark' ? '#282a36' : '#ffffff') }

// 编辑码境账号：头像 / 用户名 / 个性签名 / 邮箱（邮箱要发验证码确认）。改过的那一项右边才出现按钮
function AccountEdit({ open, onClose, onChanged }: { open: boolean; onClose: () => void; onChanged: () => void }) {
  const [d, setD] = useState<any>(null)
  const [name, setName] = useState('')
  const [bio, setBio] = useState('')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState(false)
  const [msg, setMsg] = useState<{ k: string; ok: boolean; t: string } | null>(null)
  const [busy, setBusy] = useState('')
  const paperRef = useMorph(`${!!d}${sent}${msg?.k || ''}`)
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
  const field = (k: string, label: string, value: string, set: (v: string) => void, act: { show: boolean; text: string; run: () => void }, help?: string, max?: number) => (
    <TextField fullWidth label={label} value={value} onChange={(e) => set(e.target.value)} error={msg?.k === k && !msg.ok}
      helperText={msg?.k === k ? <Box component="span" sx={{ color: msg.ok ? 'success.main' : 'error.main' }}>{msg.t}</Box> : help}
      onKeyDown={(e) => { if (e.key === 'Enter' && act.show && !busy) act.run() }}
      inputProps={{ maxLength: max, spellCheck: false }} sx={{ mt: 2, '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
      InputProps={{ endAdornment: act.show ? <InputAdornment position="end"><Button className="mj-fade" size="small" variant="contained" disabled={!!busy} sx={rounded} onClick={act.run}>{busy === k ? '稍等…' : act.text}</Button></InputAdornment> : undefined }} />
  )
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="acct-title" PaperProps={{ ref: paperRef, sx: { borderRadius: 3, width: 400, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 3, pt: 2.2, pb: 3 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center' }}>
        <Typography id="acct-title" sx={{ flex: 1, fontSize: 17, fontWeight: 700 }}>编辑账号</Typography>
        <IconButton size="small" title="关闭窗口" onClick={onClose} sx={{ color: 'text.secondary', mr: -0.8 }}><CloseRounded fontSize="small" /></IconButton>
      </Box>
      {!d ? (
        <Box sx={{ py: 5, textAlign: 'center' }}>{msg ? <Typography color="error" sx={{ fontSize: 13.5 }}>{msg.t}</Typography> : <CircularProgress size={24} />}</Box>
      ) : (
        <Box data-morph-in>
          <Box sx={{ textAlign: 'center', mt: 1, mb: 0.6 }}>
            <Tooltip title="换头像">
              <ButtonBase disabled={busy === 'avatar'} onClick={() => run('avatar', () => api.account_avatar_pick(), '头像已更新')} sx={{ position: 'relative', borderRadius: '50%', '&:hover .cam': { opacity: 1 } }}>
                <Avatar src={d.avatar || undefined} sx={{ width: 84, height: 84, bgcolor: 'primary.main', fontWeight: 700, fontSize: 32 }}>{(d.name || '码')[0]}</Avatar>
                <Box className="cam" sx={{ position: 'absolute', inset: 0, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#fff', bgcolor: 'rgba(0,0,0,.45)', opacity: busy === 'avatar' ? 1 : 0, transition: 'opacity .15s' }}>
                  {busy === 'avatar' ? <CircularProgress size={24} color="inherit" /> : <PhotoCameraOutlined />}
                </Box>
              </ButtonBase>
            </Tooltip>
            {msg?.k === 'avatar' && <Typography sx={{ fontSize: 12.5, mt: 0.6, color: msg.ok ? 'success.main' : 'error.main' }}>{msg.t}</Typography>}
          </Box>
          {field('name', '用户名', name, setName, { show: !!name.trim() && name.trim().toLowerCase() !== d.username, text: '保存', run: () => run('name', () => api.account_set_username(name), '用户名已修改') }, '3–32 位字母或数字，30 天内只能改一次')}
          {field('bio', '个性签名', bio, setBio, { show: bio.trim() !== d.bio, text: '保存', run: () => run('bio', () => api.account_set_bio(bio), '已保存') }, undefined, 240)}
          {field('email', d.has_email ? '换一个邮箱' : '邮箱', email, setEmail, { show: email.includes('@'), text: sent ? '重发' : '发验证码', run: () => run('email', () => api.account_email_send(email), '验证码已发出，5 分钟内有效', () => setSent(true)) },
            d.has_email ? `现在是 ${d.email}${d.email_verified ? '' : '（未验证）'}` : undefined)}
          {sent && field('verify', '6 位验证码', code, (v) => setCode(v.replace(/\D/g, '').slice(0, 6)), { show: code.length === 6, text: '验证', run: () => run('verify', () => api.account_email_verify(code), '邮箱已验证', () => { setSent(false); setCode(''); setEmail('') }) })}
          {!sent && msg?.k === 'verify' && <Typography sx={{ fontSize: 12.5, mt: 1, color: msg.ok ? 'success.main' : 'error.main' }}>{msg.t}</Typography>}
        </Box>
      )}
    </Dialog>
  )
}

// 页面最上面的大卡：头像和名字、设备 ID、登录
function Account() {
  const [st, setSt] = useState<any>(null)
  const [wait, setWait] = useState<null | { code: string }>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [edit, setEdit] = useState(false)
  const [askOut, setAskOut] = useState(false)
  const [email, setEmail] = useState<{ has: boolean; masked: string; ok: boolean } | null>(null)
  const refresh = () => api.account_status().then(setSt)
  const loadEmail = () => api.account_detail().then((r: any) => setEmail(r.ok ? { has: r.has_email, masked: r.email, ok: r.email_verified } : null))

  useEffect(() => { refresh() }, [])
  useEffect(() => { if (st?.bound && !st.offline) loadEmail() }, [st?.bound, st?.offline])
  useEvent('account:event', (r: any) => {
    setWait(null); setBusy(false)
    if (r.state === 'ok') { setSt(r.status); setErr('') }
    else if (r.state === 'denied') setErr('你在网页上拒绝了授权。')
    else if (r.state === 'expired') setErr('授权请求已过期，请重新登录。')
    else setErr(r.error || '授权失败，请重试。')
  })

  const login = async () => {
    setBusy(true); setErr('')
    const r = await api.account_login()
    if (!r.ok) { setBusy(false); return setErr(r.error || '无法发起授权。') }
    setWait({ code: r.user_code })
  }
  const cancel = () => { api.account_cancel(); setWait(null); setBusy(false) }
  const unbind = async () => { setAskOut(false); await api.account_unbind(); emitLocal('account:event', { state: 'ok', status: { bound: false } }) }

  const view = !st ? 'load' : st.bound ? 'in' : wait ? 'wait' : 'out'
  const line = view === 'in' ? [st.username && st.username !== st.name && `@${st.username}`, email?.has && `${email.masked}${email.ok ? '' : '（未验证）'}`].filter(Boolean).join(' · ')
    : view === 'wait' ? '在网页上核对授权码' : view === 'out' ? (st.expired ? '登录已过期' : '登录后会同步主机和密码') : ''
  return (
    <Box sx={{ ...card, px: 2.6, py: 2.4 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, minHeight: 64 }}>
        {view === 'in' ? <Avatar src={st.avatar || undefined} sx={{ width: 64, height: 64, bgcolor: 'primary.main', fontWeight: 700, fontSize: 26 }}>{(st.name || '码')[0]}</Avatar>
          : <Box sx={(th) => ({ width: 64, height: 64, borderRadius: '50%', flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'primary.main', bgcolor: alpha(th.palette.primary.main, 0.12) })}>{view === 'wait' ? <CircularProgress size={26} /> : <PersonOutline sx={{ fontSize: 32 }} />}</Box>}
        <Box key={view} className="mj-fade" sx={{ flex: 1, minWidth: 0 }}>
          <Typography noWrap sx={view === 'wait' ? { fontFamily: MONO, fontWeight: 700, fontSize: 28, letterSpacing: 2, lineHeight: 1.25, userSelect: 'text' } : { fontSize: 22, fontWeight: 700, lineHeight: 1.35 }}>
            {view === 'in' ? (st.offline ? '账号暂离线' : st.name) : view === 'wait' ? wait!.code : view === 'out' ? '还没登录' : ''}
          </Typography>
          <Typography noWrap sx={{ fontSize: 13, color: err ? 'error.main' : st?.expired ? 'warning.main' : 'text.secondary', userSelect: 'text' }}>{err || line}</Typography>
        </Box>
        {view === 'in' && <>
          {!st.offline && <Button variant="outlined" sx={{ ...rounded, px: 2.2, py: 0.8 }} onClick={() => setEdit(true)}>编辑</Button>}
          <Button variant="outlined" color="inherit" sx={{ ...rounded, px: 2.2, py: 0.8, color: 'text.secondary', borderColor: 'divider' }} onClick={() => setAskOut(true)}>退出登录</Button>
        </>}
        {view === 'wait' && <Button variant="outlined" color="inherit" sx={{ ...rounded, px: 2.6, py: 0.9 }} onClick={cancel}>取消</Button>}
        {view === 'out' && <Button variant="contained" disabled={busy} sx={{ ...rounded, px: 2.8, py: 0.9 }} onClick={login}>登录码境账号</Button>}
      </Box>
      <DeviceId />
      <AccountEdit open={edit} onClose={() => setEdit(false)} onChanged={() => { api.account_status().then((status: any) => emitLocal('account:event', { state: 'ok', status })); loadEmail() }} />
      <AskDialog open={askOut} onClose={() => setAskOut(false)} title="退出码境账号？" text="这台电脑不再同步主机和密码，已有的主机会留着。" ok="退出登录" okColor="error" onOk={unbind} />
    </Box>
  )
}

function DeviceId() {
  const [id, setId] = useState('')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    api.share_device_id().then((r: any) => { if (r?.id) setId(r.id) }).catch(() => { /* */ })
  }, [])
  const copy = () => { navigator.clipboard?.writeText(id); setCopied(true); setTimeout(() => setCopied(false), 1500) }
  const groups = /^\d{9}$/.test(id) ? id.match(/\d{3}/g)! : [id || '—']
  return (
    <Box sx={(th) => ({ display: 'flex', alignItems: 'center', gap: 1.6, mt: 2.2, pl: 2, pr: 1.2, height: 54, borderRadius: 2.5, bgcolor: alpha(th.palette.text.primary, th.palette.mode === 'dark' ? 0.06 : 0.04) })}>
      <Typography sx={{ fontSize: 13, fontWeight: 600, color: 'text.secondary' }}>码境设备 ID</Typography>
      <Typography sx={{ flex: 1, whiteSpace: 'nowrap', fontFamily: MONO, fontWeight: 700, fontSize: 23, userSelect: 'all' }}>{groups.map((g, i) => <Box key={i} component="span" sx={{ ml: i ? '.38em' : 0 }}>{g}</Box>)}</Typography>
      <Tooltip title={copied ? '已复制' : '复制码境设备 ID'}><span><IconButton disabled={!id} onClick={copy} sx={{ color: copied ? 'success.main' : 'text.secondary' }}>{copied ? <CheckRounded className="mj-fade" sx={{ fontSize: 20 }} /> : <ContentCopyOutlined sx={{ fontSize: 19 }} />}</IconButton></span></Tooltip>
    </Box>
  )
}

/** 一行一项：图标、名称（下面可以有一行当前值或报错）、右边是控件。 */
function Item({ icon, label, sub, bad, children, onClick }: { icon: ReactNode; label: string; sub?: ReactNode; bad?: boolean; children?: ReactNode; onClick?: () => void }) {
  return (
    <Box {...(onClick ? { role: 'button', tabIndex: 0, onClick, onKeyDown: (e: React.KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick() } } } : {})}
      sx={{ display: 'flex', alignItems: 'center', gap: 1.6, px: 1.4, py: 1, minHeight: 60, boxSizing: 'border-box', borderRadius: 2, cursor: onClick ? 'pointer' : 'default', ...(onClick ? { '&:hover, &:focus-visible': { bgcolor: 'action.hover' } } : {}) }}>
      <Box sx={{ display: 'flex', color: 'text.secondary', '& svg': { fontSize: 22 } }}>{icon}</Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography sx={{ fontSize: 14.5, fontWeight: 600 }}>{label}</Typography>
        {sub && <Typography noWrap title={typeof sub === 'string' ? sub : undefined} sx={{ fontSize: 12.5, color: bad ? 'error.main' : 'text.secondary', userSelect: 'text' }}>{sub}</Typography>}
      </Box>
      {children}
    </Box>
  )
}

function DownloadItem() {
  const [d, setD] = useState<{ path: string; custom: boolean } | null>(null)
  useEffect(() => { api.download_dir_info().then(setD) }, [])
  return (
    <Item icon={<FolderOutlined />} label="文件保存位置" sub={d?.path}>
      {d?.custom && <Button size="small" color="inherit" sx={{ ...rounded, color: 'text.secondary' }} onClick={async () => setD(await api.download_dir_reset())}>恢复默认</Button>}
      <Button size="small" variant="outlined" sx={rounded} onClick={() => d && api.open_path(d.path)}>打开</Button>
      <Button size="small" variant="outlined" sx={rounded} onClick={async () => setD(await api.download_dir_pick())}>更改</Button>
    </Item>
  )
}

function LogItem() {
  const [d, setD] = useState<{ level: string; size: number } | null>(null)
  const [changing, setChanging] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; t: string } | null>(null)
  useEffect(() => { api.log_info().then(setD) }, [])

  const setEnabled = async (enabled: boolean) => {
    setChanging(true); setMsg(null)
    try {
      const r = await api.log_set_level(enabled ? 'debug' : 'off')
      if (r?.ok) setD(r)
      else setMsg({ ok: false, t: r?.error || '设置日志失败' })
    } catch { setMsg({ ok: false, t: '设置日志失败' }) } finally { setChanging(false) }
  }
  const upload = async () => {
    setUploading(true); setMsg(null)
    try {
      const r = await api.log_upload()
      setMsg(r?.ok ? { ok: true, t: `已上传（编号 ${r.id}）` } : { ok: false, t: r?.error || '上传失败' })
    } catch { setMsg({ ok: false, t: '上传失败' }) } finally { setUploading(false) }
  }
  return (
    <Item icon={<BugReportOutlined />} label="日志" sub={msg?.t} bad={msg ? !msg.ok : false}>
      <Button size="small" variant="outlined" sx={rounded} onClick={() => api.log_open()}>打开位置</Button>
      <Button size="small" variant="outlined" sx={rounded} disabled={uploading || !d?.size} onClick={upload}>{uploading ? '上传中…' : '上传'}</Button>
      <Switch checked={!!d && d.level !== 'off'} disabled={!d || changing} slotProps={{ input: { 'aria-label': '开启调试日志' } }} onChange={(_, enabled) => setEnabled(enabled)} />
    </Item>
  )
}

export default function SettingsPage({ pref, setPref }: { pref: 'light' | 'dark' | 'system'; setPref: (m: 'light' | 'dark' | 'system') => void; version: string }) {
  const [autoSt, setAutoSt] = useState<{ enabled: boolean; supported: boolean }>({ enabled: false, supported: true })
  const [autoBusy, setAutoBusy] = useState(false)
  const [autoErr, setAutoErr] = useState('')
  const [edOpen, setEdOpen] = useState(false)             // 编辑器设置（二级窗口）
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
  const p = getPrefs()
  return (
    <BasePage title="设置">
      <Account />
      <Box sx={{ ...card, mt: 1.5, px: 1.2, py: 0.6, '& > * + *': { position: 'relative', '&::before': { content: '""', position: 'absolute', left: 14, right: 14, top: 0, borderTop: '1px solid', borderColor: 'divider' } } }}>
        <Item icon={<PaletteOutlined />} label="主题"><Segment value={pref === 'dark' ? 1 : pref === 'system' ? 2 : 0} options={['浅色', '深色', '系统']} onChange={(i) => setPref(i === 1 ? 'dark' : i === 2 ? 'system' : 'light')} /></Item>
        <Item icon={<PowerSettingsNewRounded />} label="开机自启" sub={autoErr} bad>
          <Switch checked={autoSt.enabled} disabled={autoBusy || !autoSt.supported} slotProps={{ input: { 'aria-label': '开机自启' } }} onChange={toggleAutostart} />
        </Item>
        <Item icon={<CodeOutlined />} label="编辑器" onClick={() => setEdOpen(true)}>
          <Typography sx={{ fontSize: 13.5, color: 'text.secondary' }}>{p.fontSize}px · {p.autoSave ? '自动保存' : '手动保存'}</Typography>
          <ChevronRightRounded sx={{ fontSize: 22, color: 'text.secondary' }} />
        </Item>
        <DownloadItem />
        <LogItem />
      </Box>
      <EditorSettingsDialog open={edOpen} onClose={() => setEdOpen(false)} />
    </BasePage>
  )
}
