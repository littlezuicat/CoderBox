// 登录 / 注册弹窗：密码、手机、邮箱，或者去浏览器用码境、GitHub、Google 授权。手机、邮箱和授权登录没有账号就自动建一个。
// 任何地方 emitLocal('ui:open', 'login') 都能打开它；登录好了大家会收到 account:event，没登录就关掉会收到 login:closed
import GitHubIcon from '@mui/icons-material/GitHub'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import { Box, Button, ButtonBase, CircularProgress, Dialog, IconButton, InputAdornment, SvgIcon, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api, emitLocal } from '../bridge'
import { useEvent } from '../hooks'
import { DialogClose, rounded, Segment } from './common'
import { useMorph } from './morph'
import { notify } from './notice'
import { Reveal } from './reveal'

export type Provider = 'coderland' | 'github' | 'google'
export const PROVIDER: Record<Provider, string> = { coderland: '码境', github: 'GitHub', google: 'Google' }

export function ProviderIcon({ p, size = 20 }: { p: Provider; size?: number }) {
  if (p === 'github') return <GitHubIcon sx={{ fontSize: size, color: 'text.primary' }} />
  if (p === 'coderland') return (            // 品牌矢量 brand/SVG-04.svg，裁掉留白；图形是扁的，左右各伸出一点才和别的图标一样重。深色主题下深蓝换成白（同 SVG-03）
    <Box sx={{ width: size, height: size, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <Box component="svg" viewBox="210 345 580 296" aria-hidden sx={{ width: size * 1.36, height: 'auto', flexShrink: 0, '& .a': { fill: '#5db7fd' }, '& .b': { fill: (t) => (t.palette.mode === 'dark' ? '#fff' : '#172b4c') } }}>
        <path className="a" d="M787.7,638.27h-84.62c-9.48,0-18.79-5.55-23.77-14.1l-74.43-129.7c-4.95-8.57-5.21-19.2-.69-28.39,12.87-26.2,38.5-78.16,38.91-77.47l144.61,249.66Z" />
        <path className="b" d="M569.5,361.66c-14.7,0-28.46,8.4-35.43,21.62l-105.03,199.26h-37.08c-9.62,0-18.62,5.49-23.19,14.14l-21.99,41.65h134.54c11.97,0,23.14-6.96,28.61-17.83l130.3-258.84h-70.74Z" />
        <path className="b" d="M408.4,407.36c-11.14-18.68-35.83-24.54-54.88-12.41-11.16,7.11-22.96,18.92-33.22,38.37l-108,204.73h89.95c9.58,0,18.54-5.48,23.07-14.11l99.3-189.15-16.22-27.43Z" />
        <path className="a" d="M501.66,415.78l-25.25-42.37c-4.49-7.28-12.44-11.67-21.16-11.67h-39.4l-.02-.03h-34.67c-14.06,0-27.23,8.03-33.9,20.68l-26.97,51.12c10.39-16.6,22.07-31.26,33.22-38.37,19.05-12.13,43.74-6.27,54.88,12.41l36.03,60.45-3.63-4.46,18.94,31.53,41.93-79.3Z" />
      </Box>
    </Box>
  )
  return (
    <SvgIcon viewBox="0 0 48 48" sx={{ fontSize: size }}>
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </SvgIcon>
  )
}

const box = { '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }

export function PasswordField({ label, value, onChange, onEnter, fresh, disabled, autoFocus, error, helperText }: { label: string; value: string; onChange: (v: string) => void; onEnter?: () => void; fresh?: boolean; disabled?: boolean; autoFocus?: boolean; error?: boolean; helperText?: string }) {
  const [show, setShow] = useState(false)
  return (
    <TextField fullWidth size="small" label={label} value={value} disabled={disabled} autoFocus={autoFocus} error={error} helperText={helperText} type={show ? 'text' : 'password'} autoComplete={fresh ? 'new-password' : 'current-password'} sx={box}
      onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') onEnter?.() }} inputProps={{ maxLength: 128, spellCheck: false }}
      InputProps={{ endAdornment: value ? (
        <InputAdornment position="end"><IconButton size="small" edge="end" tabIndex={-1} aria-label={show ? '隐藏密码' : '显示密码'} onClick={() => setShow((v) => !v)}>{show ? <VisibilityRounded sx={{ fontSize: 18 }} /> : <VisibilityOffRounded sx={{ fontSize: 18 }} />}</IconButton></InputAdornment>
      ) : undefined }} />
  )
}

/** 手机号 / 邮箱 + 验证码。码填满 6 位就自动提交；登录和绑定共用。 */
export function CodeForm({ kind, submit, act, autoFocus }: { kind: 'phone' | 'email'; submit: (target: string, code: string) => Promise<any>; act: string; autoFocus?: boolean }) {
  const [target, setTarget] = useState('')
  const [sentTo, setSentTo] = useState('')
  const [code, setCode] = useState('')
  const [left, setLeft] = useState(0)
  const [busy, setBusy] = useState<'' | 'send' | 'go'>('')
  const [err, setErr] = useState('')
  const codeRef = useRef<HTMLInputElement>(null), alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  useEffect(() => { if (left <= 0) return; const t = window.setTimeout(() => setLeft(left - 1), 1000); return () => window.clearTimeout(t) }, [left])
  const ready = kind === 'phone' ? /^(\+86)?1\d{10}$/.test(target.replace(/[\s-]/g, '')) : /^\S+@\S+\.\S+$/.test(target.trim())
  const send = async () => {
    if (!ready || busy || (left > 0 && sentTo === target)) return
    setBusy('send'); setErr('')
    const r = await api.account_code_send(kind, target.trim())
    if (!alive.current) return
    setBusy('')
    if (!r?.ok) { setErr(r?.error || '没发出去，请重试。'); return }
    setSentTo(target); setCode(''); setLeft(r.resend_in || 60)
    window.setTimeout(() => codeRef.current?.focus(), 60)
  }
  const go = async (c: string) => {
    if (c.length !== 6 || busy) return
    setBusy('go'); setErr('')
    const r = await submit(sentTo.trim(), c)
    if (!alive.current) return
    setBusy('')
    if (!r?.ok) { setErr(r?.error || '没成功，请重试。'); setCode(''); window.setTimeout(() => codeRef.current?.focus(), 60) }
  }
  const sent = !!sentTo && sentTo === target
  return (
    <Box>
      <TextField fullWidth size="small" label={kind === 'phone' ? '手机号' : '邮箱'} value={target} autoFocus={autoFocus} disabled={busy === 'go'} sx={box} type={kind === 'phone' ? 'tel' : 'email'}
        onChange={(e) => { setTarget(e.target.value); setErr('') }} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void send() } }} inputProps={{ maxLength: 120, spellCheck: false }}
        InputProps={{ endAdornment: sent ? (
          <InputAdornment position="end"><Button size="small" disabled={left > 0 || !!busy} onClick={() => void send()} sx={{ ...rounded, fontVariantNumeric: 'tabular-nums' }}>{left > 0 ? `${left} 秒` : '重发'}</Button></InputAdornment>
        ) : undefined }} />
      <Reveal show={sent}>
        <TextField fullWidth size="small" label="6 位验证码" value={code} inputRef={codeRef} disabled={busy === 'go'} sx={{ ...box, mt: 1.6 }} autoComplete="one-time-code"
          onChange={(e) => { const c = e.target.value.replace(/\D/g, '').slice(0, 6); setCode(c); setErr(''); void go(c) }} inputProps={{ inputMode: 'numeric', style: { letterSpacing: code ? 6 : 0, fontWeight: 700 } }} />
      </Reveal>
      <Reveal show={!!err}><Typography role="alert" sx={{ mt: 1, fontSize: 12.5, color: 'error.main' }}>{err}</Typography></Reveal>
      <Button fullWidth variant="contained" disableElevation disabled={!!busy || (sent ? code.length !== 6 : !ready)} onClick={() => (sent ? void go(code) : void send())} sx={{ ...rounded, py: 0.9, mt: 1.8 }}>
        {busy === 'send' ? '发送中…' : busy === 'go' ? '稍等…' : sent ? act : '发验证码'}
      </Button>
    </Box>
  )
}

export function LoginDialog() {
  const [open, setOpen] = useState(false)
  const [way, setWay] = useState(0)                         // 0 密码 1 手机 2 邮箱
  const [reg, setReg] = useState(false)
  const [name, setName] = useState('')
  const [pw, setPw] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [can, setCan] = useState<Record<string, boolean>>({ coderland: true, phone: true, email: true })
  const [wait, setWait] = useState<null | { p: Provider; code: string }>(null)
  const paper = useMorph(`${way}${reg}${!!wait}`)
  const openRef = useRef(open); openRef.current = open
  useEvent('ui:open', (k: string) => {
    if (k !== 'login') return
    setOpen(true); setErr(''); setPw(''); setReg(false); setWait(null); setBusy(false)
    api.account_providers().then((r: any) => { if (r?.ok) setCan(r) }).catch(() => { /* */ })
  })
  useEvent('account:event', (r: any) => {
    if (r?.state === 'ok') {
      if (r.skipped?.length) notify(`码境上的${r.skipped.map((k: string) => (k === 'phone' ? '手机号' : '邮箱')).join('和')}已经绑在别的工具箱账号上，没有带过来。`, 'warning')
      if (r.status?.bound && openRef.current) { setOpen(false); setPw('') }
      return
    }
    if (!openRef.current) return
    setWait(null)
    if (r?.state !== 'cancel') setErr(r?.state === 'denied' ? '你在网页上取消了授权。' : r?.state === 'expired' ? '等太久了，请重新来一次。' : r?.error || '授权失败，请重试。')
  })
  const close = () => { if (wait) api.account_cancel(); setOpen(false); emitLocal('login:closed') }
  const go = async () => {
    if (busy || !name.trim() || !pw) return
    setBusy(true); setErr('')
    const r = await (reg ? api.account_register(name, pw) : api.account_signin(name, pw))
    setBusy(false)
    if (!r?.ok) setErr(r?.error || '没成功，请重试。')
  }
  const web = async (p: Provider) => {
    setErr(''); setWait({ p, code: '' })
    const r = await api.account_web(p)
    if (!r?.ok) { setWait(null); setErr(r?.error || '没能打开授权页。') } else setWait((w) => (w ? { p, code: r.user_code || '' } : w))
  }
  const back = () => { api.account_cancel(); setWait(null) }
  const ways = [['密码', true], ['手机', can.phone], ['邮箱', can.email]] as const
  const on = ways.map((w, i) => (w[1] ? i : -1)).filter((i) => i >= 0)
  const list = (Object.keys(PROVIDER) as Provider[]).filter((p) => can[p])
  return (
    <Dialog open={open} onClose={(_, why) => { if (why !== 'backdropClick') close() }} aria-labelledby="login-title"
      PaperProps={{ ref: paper, sx: { borderRadius: 3, width: 360, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 3, pt: 2.2, pb: 2.6 } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 2 }}>
        <Typography id="login-title" sx={{ flex: 1, fontSize: 18, fontWeight: 700 }}>{wait ? `用 ${PROVIDER[wait.p]} 登录`.replace('用 码境 ', '用码境') : reg ? '注册' : '登录'}</Typography>
        <DialogClose onClick={close} />
      </Box>
      {wait ? (
        <Box data-morph-in sx={{ textAlign: 'center', pt: 1 }}>
          <Box sx={{ position: 'relative', width: 72, height: 72, mx: 'auto', display: 'grid', placeItems: 'center' }}>
            <CircularProgress size={72} thickness={1.8} sx={{ position: 'absolute', inset: 0 }} /><ProviderIcon p={wait.p} size={32} />
          </Box>
          {wait.code && <Typography sx={{ mt: 1.8, fontFamily: 'Consolas, Menlo, Monaco, monospace', fontWeight: 700, fontSize: 24, letterSpacing: 1.5, userSelect: 'text' }}>{wait.code}</Typography>}
          <Typography sx={{ mt: wait.code ? 0.2 : 1.8, fontSize: 13, color: 'text.secondary' }}>{wait.code ? '在网页上核对授权码' : '在浏览器里完成授权'}</Typography>
          <Button fullWidth color="inherit" onClick={back} sx={{ ...rounded, py: 0.8, mt: 2.2, bgcolor: 'action.hover', '&:hover': { bgcolor: 'action.selected' } }}>换别的方式</Button>
        </Box>
      ) : (
        <Box data-morph-in>
          {!reg && on.length > 1 && <Box sx={{ mb: 2 }}><Segment fullWidth value={Math.max(0, on.indexOf(way))} options={on.map((i) => ways[i][0])} onChange={(i) => { setWay(on[i]); setErr('') }} /></Box>}
          {reg || way === 0 ? (
            <Box>
              <TextField fullWidth size="small" autoFocus key={reg ? 'r' : 'l'} label={reg ? '用户名' : '用户名、手机号或邮箱'} value={name} disabled={busy} sx={box} autoComplete="username"
                onChange={(e) => { setName(e.target.value); setErr('') }} onKeyDown={(e) => { if (e.key === 'Enter') void go() }} inputProps={{ maxLength: 120, spellCheck: false }} />
              <Box sx={{ mt: 1.6 }}><PasswordField label={reg ? '密码，至少 8 位' : '密码'} fresh={reg} value={pw} disabled={busy} onChange={(v) => { setPw(v); setErr('') }} onEnter={() => void go()} /></Box>
              <Reveal show={!!err}><Typography role="alert" sx={{ mt: 1, fontSize: 12.5, color: 'error.main' }}>{err}</Typography></Reveal>
              <Button fullWidth variant="contained" disableElevation disabled={busy || !name.trim() || (reg ? pw.length < 8 : !pw)} onClick={() => void go()} sx={{ ...rounded, py: 0.9, mt: 1.8 }}>{busy ? '稍等…' : reg ? '注册' : '登录'}</Button>
            </Box>
          ) : (
            <Box key={way}>
              <CodeForm autoFocus kind={way === 1 ? 'phone' : 'email'} act="登录" submit={(t, c) => api.account_code_signin(way === 1 ? 'phone' : 'email', t, c)} />
              <Reveal show={!!err}><Typography role="alert" sx={{ mt: 1, fontSize: 12.5, color: 'error.main' }}>{err}</Typography></Reveal>
            </Box>
          )}
          {(reg || way === 0) && (
            <Box sx={{ textAlign: 'center', mt: 1.2 }}>
              <Button size="small" onClick={() => { setReg(!reg); setErr(''); setPw('') }} sx={rounded}>{reg ? '已有账号，去登录' : '注册账号'}</Button>
            </Box>
          )}
          <Box sx={{ display: 'flex', gap: 1.2, mt: reg || way === 0 ? 1 : 2.2, pt: 2, borderTop: '1px solid', borderColor: 'divider' }}>
            {list.map((p) => (
              <ButtonBase key={p} onClick={() => void web(p)} aria-label={`用 ${PROVIDER[p]} 登录`}
                sx={{ flex: 1, height: 42, gap: 0.9, borderRadius: 2, border: 1, borderColor: 'divider', fontFamily: 'inherit', fontSize: 13, fontWeight: 600, '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}>
                <ProviderIcon p={p} size={18} />{PROVIDER[p]}
              </ButtonBase>
            ))}
          </Box>
        </Box>
      )}
    </Dialog>
  )
}
