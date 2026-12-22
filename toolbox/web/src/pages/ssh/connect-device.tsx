// 用码境设备 ID / 码境用户名连对方的电脑（在「添加主机」里用）：设备 ID 是主角；密码可不填，不填就发申请等对方点「允许」，填了就直接核对密码；连上后 SSH 和远程桌面一起就绪
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import LockOutlined from '@mui/icons-material/LockOutlined'
import { alpha, Alert, Box, Button, CircularProgress, Dialog, IconButton, InputAdornment, LinearProgress, TextField, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { useMorph } from '../../components/morph'
import { notify } from '../../components/notice'
import { Reveal } from '../../components/reveal'
import { useEvent } from '../../hooks'
import { type Host } from './shared'
import { parseShareTarget, parseSshCmd } from './parse'

const MONO = 'Consolas, Menlo, Monaco, monospace'
/** 纯数字按设备 ID 的样子三位一组，用户名原样。 */
const group = (v: string) => (/^[\d\s]+$/.test(v) ? v.replace(/\s/g, '').replace(/(\d{3})(?=\d)/g, '$1 ') : v)

export function useConnectDevice({ open, hosts, onSsh, onConnected }: { open: boolean; hosts: Host[]; onSsh: (cmd: string) => void; onConnected: (h: Host, rdesk?: any) => void }) {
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
  const asked = useRef(false)                                  // 这一次有没有给对方发过申请（只试过密码就没有）
  const busy = waitPhase !== 'idle'
  const shown = useRef({ target: '', phase: 'waiting' })       // 弹窗收起的那一瞬间还画着原来的内容，不闪
  if (busy) shown.current = { target: waitTarget, phase: waitPhase }
  const paperRef = useMorph(shown.current.phase)

  useEffect(() => {
    if (open) return
    if (waitPhaseRef.current === 'waiting' && waitTargetRef.current) api.share_connect_cancel?.(waitTargetRef.current)?.catch?.(() => {})
    waitGenRef.current += 1
    handledRef.current = false
    setInputId(''); setWaitTarget(''); setWaitPhase('idle'); setWaitEndedMsg('')
    setCtlPw(''); setCtlPwShow(false); setPwBusy(false); setPwErr('')
    setCtlProg(null); setCtlErr(''); setNeedLogin(false); setLoginBusy(false)
  }, [open])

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

  const parsedTarget = parseShareTarget(inputId)
  const onIdChange = (e: any) => {
    const v = e.target.value
    setCtlErr(''); setNeedLogin(false)
    setInputId(e.target.selectionStart === v.length ? group(v) : v)      // 在中间改的时候不重新分组，光标不会跳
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
    const rd = r.rdesk ? { ...r.rdesk, temp_share: !!(r.rdesk.temp_share ?? r.temp_share), share_mode: r.rdesk.share_mode || r.share_mode } : undefined
    if (rd && !rd.ok) notify(`已连上，文件和终端可以用；桌面没打开：${rd.error || '未知错误'}`, 'warning')
    onConnected(r.host, rd)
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
    asked.current = true
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', '')
    if (gen !== waitGenRef.current || handledRef.current) return
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连别人的电脑要先登录码境账号。')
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
    if (!targetCode) { setCtlErr('请输入对方的码境设备 ID 或用户名。'); return }
    const gen = ++waitGenRef.current
    handledRef.current = false
    setCtlErr(''); setNeedLogin(false); setPwErr(''); setWaitEndedMsg('')
    setCtlPwShow(false); setPwBusy(false); asked.current = false
    setWaitTarget(targetCode)
    setWaitPhase('waiting')
    setCtlProg({ pct: 10, text: '正在等待对方点击「允许」…' })
    if (ctlPw.trim()) void tryPassword(targetCode, gen)
    else void startApprovalWait(targetCode, gen)
  }

  const retryApproval = () => {
    const targetCode = waitTargetRef.current
    if (!targetCode || waitPhaseRef.current !== 'waiting') return
    const gen = ++waitGenRef.current
    handledRef.current = false
    setWaitEndedMsg(''); setPwErr('')
    void startApprovalWait(targetCode, gen)
  }

  const submitConnectPassword = () => {
    if (!waitTargetRef.current || !ctlPw.trim() || pwBusy || waitPhaseRef.current !== 'waiting') return
    void tryPassword(waitTargetRef.current, waitGenRef.current)
  }
  const tryPassword = async (targetCode: string, gen: number) => {
    const pw = ctlPw.replace(/\s/g, '')
    setPwBusy(true); setPwErr('')
    const existingHost = hosts.find((h) => h.host === 'code.zuicat.cn' && h.port === 41764 && h.user.split('+')[0].toLowerCase() === targetCode.toLowerCase())
    const r = await api.rdesk_connect_share(targetCode, existingHost?.alias || '', pw)
    if (gen !== waitGenRef.current || handledRef.current) return
    setPwBusy(false)
    if (r?.cancelled) return
    if (!r?.ok) {
      if (r?.need_login) {
        setWaitPhase('idle'); setWaitTarget(''); setCtlProg(null)
        setNeedLogin(true); setCtlErr(r.error || '连别人的电脑要先登录码境账号。')
        return
      }
      setPwErr(r?.error || '密码不正确，请重试。')
      if (!asked.current) setWaitEndedMsg('没连上')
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

  const locked = busy || loginBusy
  const enter = (e: React.KeyboardEvent) => { if (e.key === 'Enter' && !locked && parsedTarget) { e.preventDefault(); doConnect() } }
  const form = (
    <Box>
      <TextField fullWidth autoFocus label="对方的码境设备 ID 或用户名" placeholder="000 000 000" value={inputId} onChange={onIdChange} onKeyDown={enter} disabled={locked}
        onPaste={(e) => { const t = e.clipboardData.getData('text'); if (/^\s*ssh\s|@|^\s*\d+(\.\d+){3}/.test(t) && parseSshCmd(t)) { e.preventDefault(); onSsh(t.trim()) } }}      // 贴进来的是 SSH 地址：换到 SSH 那边
        InputLabelProps={{ shrink: true }}
        inputProps={{ spellCheck: false, autoComplete: 'off', style: { fontFamily: MONO, fontSize: 20, fontWeight: 700, height: 24, paddingTop: 12, paddingBottom: 12 } }}
        sx={(th) => ({ '& .MuiOutlinedInput-root': { borderRadius: 2, bgcolor: alpha(th.palette.primary.main, th.palette.mode === 'dark' ? 0.1 : 0.05) }, '& .MuiInputLabel-root:not(.Mui-disabled)': { color: 'primary.main', fontWeight: 600 },
          '& .MuiOutlinedInput-root:not(.Mui-disabled) .MuiOutlinedInput-notchedOutline': { borderColor: 'primary.main' }, '& input::placeholder': { opacity: 0.22 } })} />
      <TextField fullWidth size="small" placeholder="临时密码，可不填" value={ctlPw} disabled={locked} type={ctlPwShow ? 'text' : 'password'} autoComplete="new-password"
        onChange={(e) => { setCtlPw(e.target.value); setPwErr('') }} onKeyDown={enter}
        inputProps={{ spellCheck: false, 'aria-label': '临时密码，可不填' }}
        sx={{ mt: 1.4, '& .MuiOutlinedInput-root': { borderRadius: 2, fontSize: 14 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
        InputProps={{
          startAdornment: <InputAdornment position="start"><LockOutlined sx={{ fontSize: 18, color: 'text.disabled' }} /></InputAdornment>,
          endAdornment: ctlPw ? (
            <InputAdornment position="end" className="mj-fade">
              <IconButton size="small" tabIndex={-1} title={ctlPwShow ? '隐藏密码' : '显示密码'} onClick={() => setCtlPwShow((v) => !v)} edge="end">
                {ctlPwShow ? <VisibilityRounded sx={{ fontSize: 17 }} /> : <VisibilityOffRounded sx={{ fontSize: 17 }} />}
              </IconButton>
            </InputAdornment>
          ) : undefined,
        }} />
      <Reveal show={needLogin}>
        <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.4 }} action={
          <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
            {loginBusy ? '等待授权…' : '去登录'}
          </Button>
        }>
          {loginBusy ? '请在浏览器完成码境账号授权…' : (ctlErr || '连别人的电脑要先登录码境账号。')}
        </Alert>
      </Reveal>
      <Reveal show={!needLogin && !!ctlErr}><Alert severity="error" sx={{ borderRadius: 2, mt: 1.4 }}>{ctlErr}</Alert></Reveal>
    </Box>
  )
  const waiting = shown.current.phase === 'waiting', who = shown.current.target
  const usePw = !waitEndedMsg || !!ctlPw.trim()              // 被拒绝/超时后没填密码时，主按钮换成重新申请
  const dialog = (
    <Dialog open={waitPhase !== 'idle'} onClose={() => { if (waitPhase === 'waiting') cancelWait() }} aria-labelledby="wait-title"
      PaperProps={{ ref: paperRef, sx: { borderRadius: 3, width: 350, maxWidth: 'calc(100vw - 64px)', boxSizing: 'border-box', px: 2.5, pt: 2.8, pb: 2.4, m: 2 } }}>
      <Typography id="wait-title" noWrap sx={{ textAlign: 'center', fontSize: 26, fontWeight: 700, lineHeight: 1.3, fontFamily: 'Consolas, Menlo, Monaco, monospace' }}>{/^\d{9}$/.test(who) ? who.replace(/(\d{3})(?=\d)/g, '$1 ') : who}</Typography>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 1, mt: 0.8, minHeight: 24 }}>
        {waiting && (pwBusy || !waitEndedMsg) && <CircularProgress size={14} thickness={5} />}
        <Typography sx={{ fontSize: 14, fontWeight: 600, textAlign: 'center', color: waiting && waitEndedMsg && !pwBusy ? 'warning.main' : 'text.secondary' }}>
          {waiting ? (pwBusy ? '正在核对密码' : waitEndedMsg || '等待对方允许') : ctlProg?.text || '正在建立连接…'}
        </Typography>
      </Box>
      {waiting ? (
        <Box data-morph-in>
          <TextField
            fullWidth
            autoFocus
            label={asked.current ? '或者输入临时密码' : '临时密码'}
            type={ctlPwShow ? 'text' : 'password'}
            autoComplete="new-password"
            value={ctlPw}
            onChange={(e) => { setCtlPw(e.target.value); setPwErr('') }}
            disabled={pwBusy}
            onKeyDown={(e) => { if (e.key === 'Enter' && !pwBusy && ctlPw.trim()) submitConnectPassword() }}
            inputProps={{ spellCheck: false, style: { fontFamily: 'Consolas, Menlo, Monaco, monospace', fontSize: 20, fontWeight: 600 } }}
            sx={{ mt: 2.4, '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input::-ms-reveal, & input::-ms-clear': { display: 'none' } }}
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
          <Reveal show={!!pwErr}><Alert severity="error" sx={{ borderRadius: 2, mt: 1.2, py: 0.25 }}>{pwErr}</Alert></Reveal>
          <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 1.2, mt: 2 }}>
            <Button variant="outlined" color="inherit" onClick={cancelWait} sx={{ ...rounded, py: 0.8 }}>取消</Button>
            <Button variant="contained" disabled={usePw && (pwBusy || !ctlPw.trim())} onClick={usePw ? submitConnectPassword : retryApproval} sx={{ ...rounded, py: 0.8 }}>
              {usePw ? (pwBusy ? '验证中…' : '用密码连') : asked.current ? '重新申请' : '请对方允许'}
            </Button>
          </Box>
        </Box>
      ) : <LinearProgress variant="determinate" value={ctlProg?.pct ?? 20} sx={{ borderRadius: 1, height: 6, mt: 2.4, mb: 0.6 }} />}
    </Dialog>
  )
  return { form, dialog, busy, fill: (id: string) => setInputId(group(id)), connect: doConnect, canConnect: !busy && !loginBusy && !!parsedTarget }
}
