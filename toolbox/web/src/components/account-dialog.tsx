// 我的账号：头像、昵称、用户名、签名，和登录方式（密码、手机、邮箱、码境、GitHub、Google）。改过的那一项右边才出现「保存」
import KeyRounded from '@mui/icons-material/KeyRounded'
import MailOutlineRounded from '@mui/icons-material/MailOutlineRounded'
import PhotoCameraOutlined from '@mui/icons-material/PhotoCameraOutlined'
import SmartphoneRounded from '@mui/icons-material/SmartphoneRounded'
import { Avatar, Box, Button, ButtonBase, CircularProgress, Dialog, InputAdornment, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { api } from '../bridge'
import { useEvent } from '../hooks'
import { AskDialog, DialogClose, rounded } from './common'
import { CodeForm, PasswordField, PROVIDER, ProviderIcon, type Provider } from './login-dialog'
import { useMorph } from './morph'
import { notify } from './notice'
import { Reveal } from './reveal'

type Kind = 'phone' | 'email' | Provider
const NAME: Record<Kind, string> = { phone: '手机号', email: '邮箱', ...PROVIDER }
const soft = { ...rounded, minWidth: 0, px: 1.5, bgcolor: 'action.hover', '&:hover': { bgcolor: 'action.selected' } }

function Way({ icon, label, value, open, children, act }: { icon: ReactNode; label: string; value: ReactNode; open: boolean; children?: ReactNode; act: ReactNode }) {
  return (
    <Box>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.3, minHeight: 44 }}>
        <Box sx={{ width: 20, display: 'grid', placeItems: 'center', color: 'text.secondary', '& svg': { fontSize: 20 } }}>{icon}</Box>
        <Typography sx={{ fontSize: 13.5, fontWeight: 600, flexShrink: 0 }}>{label}</Typography>
        <Typography noWrap title={typeof value === 'string' ? value : undefined} sx={{ flex: 1, minWidth: 0, textAlign: 'right', fontSize: 12.5, color: 'text.secondary', userSelect: 'text' }}>{value}</Typography>
        {act}
      </Box>
      <Reveal show={open}><Box sx={{ pt: 0.8, pb: 1.6 }}>{children}</Box></Reveal>
    </Box>
  )
}

export function AccountDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [d, setD] = useState<any>(null)
  const [f, setF] = useState({ name: '', username: '', bio: '' })
  const [can, setCan] = useState<Record<string, boolean>>({ coderland: true, phone: true, email: true })
  const [bad, setBad] = useState<{ k: string; t: string } | null>(null)
  const [busy, setBusy] = useState('')
  const [row, setRow] = useState('')                        // 展开着的那一行
  const [wait, setWait] = useState<null | { p: Provider; code: string }>(null)
  const [ask, setAsk] = useState<Kind | null>(null)
  const [pw, setPw] = useState({ old: '', now: '' })
  const paper = useMorph(!!d)
  const waitRef = useRef(wait); waitRef.current = wait
  const take = (r: any) => { setD(r); setF({ name: r.name, username: r.username, bio: r.bio }) }
  const load = async () => { const r: any = await api.account_detail(); if (r?.ok) take(r); else setBad({ k: 'all', t: r?.error || '读不到账号信息' }) }
  useEffect(() => {
    if (!open) return
    setD(null); setBad(null); setRow(''); setWait(null); setPw({ old: '', now: '' })
    void load(); api.account_providers().then((r: any) => { if (r?.ok) setCan(r) }).catch(() => { /* */ })
  }, [open])
  useEvent('account:event', (r: any) => {
    const w = waitRef.current
    if (!open || !w) return
    setWait(null)
    if (r?.state === 'ok') void load()
    else if (r?.state !== 'cancel') setBad({ k: w.p, t: r?.state === 'denied' ? '你在网页上取消了授权。' : r?.state === 'expired' ? '等太久了，请重新来一次。' : r?.error || '授权失败，请重试。' })
  })
  const run = async (k: string, fn: () => Promise<any>) => {
    setBusy(k); setBad(null)
    const r = await fn()
    setBusy('')
    if (r?.code === 'cancel') return r
    if (r?.ok) take(r); else setBad({ k, t: r?.error || '没成功，请重试。' })
    return r
  }
  const close = () => { if (wait) api.account_cancel(); onClose() }
  const web = async (p: Provider) => {
    setBad(null); setRow(''); setWait({ p, code: '' })
    const r = await api.account_web(p, true)
    if (!r?.ok) { setWait(null); setBad({ k: p, t: r?.error || '没能打开授权页。' }) } else setWait((w) => (w ? { p, code: r.user_code || '' } : w))
  }
  const setPassword = async () => {
    if (pw.now.length < 8 || (d.need_old && !pw.old)) return
    const had = d.has_password
    const r = await run('pw', () => api.account_set_password(pw.old, pw.now))
    if (r?.ok) { setRow(''); setPw({ old: '', now: '' }); notify(had ? '密码改好了，别的设备要重新登录。' : '密码设好了。', 'success') }
  }
  const field = (k: 'name' | 'username' | 'bio', label: string, save: (v: string) => Promise<any>, max: number, lock?: string) => {
    const v = f[k], dirty = !!d && v.trim() !== d[k] && (k === 'bio' || !!v.trim())
    const go = () => { if (dirty && !busy) void run(k, () => save(v)) }
    return (
      <TextField fullWidth size="small" label={label} value={v} disabled={!!lock} error={bad?.k === k} helperText={bad?.k === k ? bad.t : lock} onChange={(e) => { setF({ ...f, [k]: e.target.value }); if (bad?.k === k) setBad(null) }}
        onKeyDown={(e) => { if (e.key === 'Enter') go() }} inputProps={{ maxLength: max, spellCheck: false }} sx={{ mt: 1.6, '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
        InputProps={{ endAdornment: dirty ? <InputAdornment position="end"><Button className="mj-fade" size="small" variant="contained" disableElevation disabled={!!busy} sx={rounded} onClick={go}>{busy === k ? '稍等…' : '保存'}</Button></InputAdornment> : undefined }} />
    )
  }
  const days = Math.ceil((d?.username_wait || 0) / 86400)
  const way = (k: Kind, icon: ReactNode) => {
    const has = d.links[k], waiting = wait?.p === k, code = k === 'phone' || k === 'email'
    if (!has && !can[k]) return null
    return (
      <Way key={k} icon={icon} label={NAME[k]} open={row === k || bad?.k === k || !!(waiting && wait?.code)} value={waiting ? '在浏览器里完成授权' : has || ''}
        act={<Box sx={{ display: 'flex', gap: 0.8 }}>
          {code && <Button size="small" color="inherit" sx={soft} onClick={() => { setBad(null); setRow(row === k ? '' : k) }}>{row === k ? '收起' : has ? '更换' : '绑定'}</Button>}
          {!code && !has && (waiting ? <Button size="small" color="inherit" sx={soft} onClick={() => { api.account_cancel(); setWait(null) }}>取消</Button> : <Button size="small" color="inherit" sx={soft} disabled={!!wait} onClick={() => void web(k as Provider)}>绑定</Button>)}
          {has && row !== k && <Button size="small" color="inherit" sx={{ ...soft, color: 'text.secondary' }} disabled={!!busy} onClick={() => setAsk(k)}>解绑</Button>}
        </Box>}>
        {bad?.k === k && <Typography role="alert" sx={{ fontSize: 12.5, color: 'error.main', textAlign: 'right' }}>{bad.t}</Typography>}
        {waiting && wait?.code && <Typography sx={{ textAlign: 'center', fontFamily: 'Consolas, Menlo, Monaco, monospace', fontWeight: 700, fontSize: 21, letterSpacing: 1.5, userSelect: 'text' }}>{wait.code}</Typography>}
        {code && row === k && <CodeForm autoFocus kind={k} act={has ? '更换' : '绑定'} submit={async (t, c) => { const r = await api.account_link(k, t, c); if (r?.ok) { take(r); setRow('') } return r }} />}
      </Way>
    )
  }
  return (
    <Dialog open={open} onClose={close} aria-labelledby="acct-title" PaperProps={{ ref: paper, sx: { borderRadius: 3, width: 420, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 3, pt: 2.2, pb: 2, scrollbarWidth: 'none' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center' }}>
        <Typography id="acct-title" sx={{ flex: 1, fontSize: 17, fontWeight: 700 }}>我的账号</Typography>
        <DialogClose onClick={close} />
      </Box>
      {!d ? (
        <Box sx={{ py: 5, textAlign: 'center' }}>{bad ? <Typography color="error" sx={{ fontSize: 13.5 }}>{bad.t}</Typography> : <CircularProgress size={24} />}</Box>
      ) : (
        <Box data-morph-in>
          <Box sx={{ display: 'flex', gap: 2.2, alignItems: 'center', mt: 0.4 }}>
            <Tooltip title="换头像">
              <ButtonBase aria-label="换头像" disabled={busy === 'avatar'} onClick={() => void run('avatar', () => api.account_avatar_pick())} sx={{ flexShrink: 0, position: 'relative', borderRadius: '50%', '&:hover .cam, &:focus-visible .cam': { opacity: 1 } }}>
                <Avatar src={d.avatar || undefined} sx={{ width: 84, height: 84, bgcolor: 'primary.main', color: '#fff', fontWeight: 700, fontSize: 32 }}>{(d.name || '码')[0].toUpperCase()}</Avatar>
                <Box className="cam" sx={{ position: 'absolute', inset: 0, borderRadius: '50%', display: 'grid', placeItems: 'center', color: '#fff', bgcolor: 'rgba(0,0,0,.45)', opacity: busy === 'avatar' ? 1 : 0, transition: 'opacity .15s' }}>
                  {busy === 'avatar' ? <CircularProgress size={24} color="inherit" /> : <PhotoCameraOutlined />}
                </Box>
              </ButtonBase>
            </Tooltip>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              {field('name', '昵称', (v) => api.account_set_name(v), 24)}
              {field('username', '用户名', (v) => api.account_set_username(v), 32, days ? `${days} 天后才能再改` : undefined)}
            </Box>
          </Box>
          {bad?.k === 'avatar' && <Typography sx={{ fontSize: 12.5, mt: 0.6, color: 'error.main' }}>{bad.t}</Typography>}
          {field('bio', '个性签名', (v) => api.account_set_bio(v), 240)}
          <Box sx={{ mt: 1.6, '& > * + *': { borderTop: '1px solid', borderColor: 'divider' } }}>
            <Way icon={<KeyRounded />} label="密码" value={d.has_password ? '已设置' : ''} open={row === 'pw'}
              act={<Button size="small" color="inherit" sx={soft} onClick={() => { setBad(null); setPw({ old: '', now: '' }); setRow(row === 'pw' ? '' : 'pw') }}>{row === 'pw' ? '收起' : d.has_password ? '修改' : '设置'}</Button>}>
              {d.need_old && <Box sx={{ mb: 1.6 }}><PasswordField label="现在的密码" value={pw.old} autoFocus onChange={(v) => setPw({ ...pw, old: v })} /></Box>}
              <PasswordField label="新密码，至少 8 位" fresh value={pw.now} autoFocus={!d.need_old} onChange={(v) => setPw({ ...pw, now: v })} onEnter={() => void setPassword()} error={bad?.k === 'pw'} helperText={bad?.k === 'pw' ? bad.t : d.has_password ? '改了以后，别的设备要重新登录' : undefined} />
              <Button fullWidth variant="contained" disableElevation disabled={!!busy || pw.now.length < 8 || (d.need_old && !pw.old)} onClick={() => void setPassword()} sx={{ ...rounded, py: 0.8, mt: 1.4 }}>{busy === 'pw' ? '稍等…' : '保存'}</Button>
            </Way>
            {way('phone', <SmartphoneRounded />)}
            {way('email', <MailOutlineRounded />)}
            {(Object.keys(PROVIDER) as Provider[]).map((p) => way(p, <ProviderIcon p={p} size={18} />))}
          </Box>
        </Box>
      )}
      <AskDialog open={!!ask} onClose={() => setAsk(null)} title={`解绑${ask ? NAME[ask] : ''}？`} text="以后不能再用它登录这个账号。" ok="解绑" okColor="error"
        onOk={() => { const k = ask!; setAsk(null); void run(k, () => api.account_unlink(k)) }} />
    </Dialog>
  )
}
