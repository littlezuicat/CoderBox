// Mac 被别人远程控制要两项系统授权，只能由用户亲手开。点一下「去授权」：先开辅助功能，开好了自动跳到录屏那页，都好了这条提示自己消失
import { Alert, Box, Button, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { notify } from '../../components/notice'

type Perms = { supported: boolean; screen: boolean; accessibility: boolean; ax_name?: string; ax_add?: boolean; screen_name?: string }
type Step = '' | 'accessibility' | 'screen'                  // 录屏放最后：开它的时候系统会要求退出重开

export function MacAccess({ on }: { on: boolean }) {
  const [p, setP] = useState<Perms | null>(null)
  const [step, setStep] = useState<Step>('')
  const next: Step = !p?.supported ? '' : !p.accessibility ? 'accessibility' : !p.screen ? 'screen' : ''
  const done = !!p && !next

  useEffect(() => { if (!on) { setStep(''); setP(null) } }, [on])
  useEffect(() => {
    if (!on || done) return
    let live = true, timer = 0
    const look = () => api.rdesk_mac_perms().then((r: any) => { if (live && typeof r?.supported === 'boolean') setP(r) }).catch(() => {})
      .finally(() => { if (live) timer = window.setTimeout(look, 1500) })
    look()
    return () => { live = false; window.clearTimeout(timer) }
  }, [on, done])

  const go = async (k: 'accessibility' | 'screen') => {
    setStep(k)
    const r = await api.rdesk_open_mac_privacy(k)
    if (!r?.ok) notify(r?.error || '没能打开系统设置')
  }
  const goRef = useRef(go); goRef.current = go
  useEffect(() => { if (step && next && next !== step) goRef.current(next) }, [step, next])

  if (!p || !next) return null
  const ax = p.ax_name || '辅助功能', scr = p.screen_name || '屏幕录制'
  // 系统设置打开后会盖住这句话，所以要自己点「+」的那种，点按钮之前就把步骤写出来
  const text = next === 'accessibility' && p.ax_add ? `在「${ax}」里点「+」添加 MajingToolbox，选「绕过系统保护」，别选「选取 App」`
    : step === next ? `在「${next === 'screen' ? scr : ax}」里打开 MajingToolbox`
    : `远程桌面还差${!p.accessibility ? `「${ax}」` : ''}${!p.screen ? `「${scr}」` : ''}授权`
  return (
    <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.2, py: 0.4, '& .MuiAlert-message': { width: '100%' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography variant="caption" sx={{ flex: 1, lineHeight: 1.6 }}>{text}</Typography>
        <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700, flexShrink: 0 }} onClick={() => go(next)}>{step === next ? '再打开' : '去授权'}</Button>
      </Box>
    </Alert>
  )
}
