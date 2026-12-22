// 用码境设备 ID / 码境用户名连对方的电脑（在「添加主机」里用）：发申请等对方点「允许」，或直接输密码；连上后 SSH 和远程桌面一起就绪
import CloseRounded from '@mui/icons-material/CloseRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import { alpha, Alert, Box, Button, CircularProgress, Dialog, DialogContent, DialogTitle, Divider, IconButton, InputAdornment, LinearProgress, TextField, Typography, useTheme } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { rounded } from '../../components/common'
import { notify } from '../../components/notice'
import { useEvent } from '../../hooks'
import { type Host } from './shared'
import { parseShareTarget, parseSshCmd } from './parse'

export function useConnectDevice({ open, hosts, onSsh, onConnected }: { open: boolean; hosts: Host[]; onSsh: (cmd: string) => void; onConnected: (h: Host, rdesk?: any) => void }) {
  const dark = useTheme().palette.mode === 'dark'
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
    const pw = ctlPw.replace(/\s/g, '')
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
        setNeedLogin(true); setCtlErr(r.error || '连别人的电脑要先登录码境账号。')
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

  const form = (
    <Box>
      <TextField fullWidth label="对方的码境设备 ID 或用户名" value={inputId} onChange={onIdChange} disabled={busy || loginBusy} autoFocus
        onKeyDown={(e) => { if (e.key === 'Enter' && !busy && !loginBusy && parsedTarget) doConnect() }}
        onPaste={(e) => { const t = e.clipboardData.getData('text'); if (/^\s*ssh\s|@|^\s*\d+(\.\d+){3}/.test(t) && parseSshCmd(t)) { e.preventDefault(); onSsh(t.trim()) } }}      // 贴进来的是 SSH 地址：换到 SSH 那边
        inputProps={{ spellCheck: false, style: { fontFamily: 'Consolas, Menlo, Monaco, monospace', fontSize: 20, fontWeight: 600 } }} sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 } }} />
      {needLogin && (
        <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.1 }} action={
          <Button size="small" color="inherit" disabled={loginBusy} onClick={startLogin} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>
            {loginBusy ? '等待授权…' : '去登录'}
          </Button>
        }>
          {loginBusy ? '请在浏览器完成码境账号授权…' : (ctlErr || '连别人的电脑要先登录码境账号。')}
        </Alert>
      )}
      {!needLogin && ctlErr && <Alert severity="error" sx={{ borderRadius: 2, mt: 1.1 }}>{ctlErr}</Alert>}
    </Box>
  )
  const dialog = (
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
                placeholder="输入对方的临时密码"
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
  )
  return { form, dialog, busy, fill: setInputId, connect: doConnect, canConnect: !busy && !loginBusy && !!parsedTarget }
}
