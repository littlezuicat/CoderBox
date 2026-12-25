import CheckRounded from '@mui/icons-material/CheckRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import LockOutlined from '@mui/icons-material/LockOutlined'
import { Alert, Box, TextField, Typography } from '@mui/material'
import { useEffect, useState } from 'react'
import { api, isReal } from '../../bridge'
import { AskDialog } from '../../components/common'
import { isShared, type Host } from './shared'

// 只接管完整的分享文本，单独的数字可能是设备 ID、临时密码或 SSH 端口。
const parseInvite = (v: string) => /^设备 ID\s*([1-9]\d{2})\s*(\d{3})\s*(\d{3})\s+分享码\s*(\d{4})$/.exec(v.trim())
export const isHostCode = (v: string) => !!parseInvite(v)
const formatDevice = (id: string) => id.replace(/(\d{3})(\d{3})(\d{3})/, '$1 $2 $3')

type Row = Pick<Host, 'alias' | 'user' | 'remark' | 'jump' | 'has_password' | 'addrs'> & { source?: string }
type Offer = { id: string; device: string; code: string }
type Preview = { id: string; hosts: Row[] }

function HostRows({ rows, preview = false }: { rows: Row[]; preview?: boolean }) {
  return (
    <Box sx={{ maxHeight: '35vh', overflow: 'auto', border: 1, borderColor: 'divider', borderRadius: 2 }}>
      {rows.map((h) => (
        <Box key={h.alias} sx={{ px: 1.5, py: 1.15, '& + &': { borderTop: 1, borderColor: 'divider' }, overflowWrap: 'anywhere' }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Typography sx={{ flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600 }}>
              {h.source && h.source !== h.alias ? h.source + ' → ' : ''}{h.alias}{h.remark && ' · ' + h.remark}
            </Typography>
            <Typography sx={{ fontSize: 12, color: h.has_password ? 'text.secondary' : 'warning.main' }}>
              {h.has_password ? '含密码' : '未存密码'}
            </Typography>
          </Box>
          {preview && <Typography component="div" sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.35 }}>
            {h.addrs?.map((a) => <div key={a.host + ':' + a.port}>{h.user && h.user + '@'}{a.host}:{a.port}</div>)}
            {h.jump && <div>经跳板机 {h.jump}</div>}
          </Typography>}
        </Box>
      ))}
    </Box>
  )
}

function ErrorText({ text }: { text: string }) {
  return text ? <Alert severity="error" sx={{ mt: 1.5, borderRadius: 2 }}>{text}</Alert> : null
}

export function SendHosts({ hosts, aliases, onClose }: { hosts: Host[]; aliases: string[]; onClose: () => void }) {
  const [offer, setOffer] = useState<Offer | null>(null)
  const [status, setStatus] = useState('active')
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const rows = hosts.filter(h => aliases.includes(h.alias))
  const invalid = rows.some(h => h.temp_share || isShared(h)) ? '通过设备 ID 连接的电脑不能转分享。'
    : rows.length !== aliases.length ? '所选主机已变动，请重新选择。' : ''
  const active = offer && status === 'active'

  useEffect(() => {
    if (!offer || status !== 'active') return
    let live = true
    const timer = window.setInterval(async () => {
      try {
        const state = await api.host_share_status(offer.id)
        if (live && state !== 'active') setStatus(state)
      } catch { if (live) setError('无法获取分享状态。') }
    }, 2000)
    return () => { live = false; clearInterval(timer) }
  }, [offer, status])

  const close = async () => {
    if (busy) return
    if (offer) {
      setBusy(true)
      try { await api.host_share_discard(offer.id) }
      catch { setError('未能撤销分享码，请重试。'); return }
      finally { setBusy(false) }
    }
    onClose()
  }
  const submit = async () => {
    if (busy) return
    if (offer && !active) return close()
    setError(''); setBusy(true)
    try {
      if (offer) {
        await navigator.clipboard.writeText('设备 ID ' + formatDevice(offer.device) + '\n分享码 ' + offer.code)
        setCopied(true)
        window.setTimeout(() => setCopied(false), 1800)
      } else {
        const r = await api.host_share_create(aliases)
        if (r?.ok) setOffer(r)
        else setError(r?.error || '生成分享码失败。')
      }
    } catch { setError(offer ? '复制失败，可选中分享码手动复制。' : '生成分享码失败。') }
    finally { setBusy(false) }
  }

  return <AskDialog open width={448} title={!offer ? '分享 ' + rows.length + ' 台主机？' : active ? '一次性分享码' : status === 'claimed' ? '分享码已领取' : '分享码已失效'}
    text={!offer ? '分享包含已保存的密码，领取后无法撤回。私钥不分享。'
      : active ? '3 分钟内可领取一次，输错 3 次或关闭窗口即失效。' : undefined}
    onClose={() => void close()} cancelDisabled={busy} okDisabled={busy || (!offer && !!invalid)} onOk={() => void submit()}
    ok={!offer ? '生成分享码' : !active ? '完成' : <>{copied ? <CheckRounded fontSize="small" /> : <ContentCopyRounded fontSize="small" />}&nbsp;{copied ? '已复制' : '复制 ID 和分享码'}</>}>
    {!offer && <HostRows rows={rows} />}
    {active && <>
      <Box sx={{ px: 2, py: 1.5, bgcolor: 'action.hover', borderRadius: 2, fontVariantNumeric: 'tabular-nums' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Typography color="text.secondary" fontSize={14}>设备 ID</Typography>
          <Typography sx={{ userSelect: 'all', fontWeight: 600, fontSize: 18 }}>{formatDevice(offer.device)}</Typography>
        </Box>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mt: 1, borderTop: 1, borderColor: 'divider', pt: 1 }}>
          <Typography color="text.secondary" fontSize={14}>分享码</Typography>
          <Typography sx={{ userSelect: 'all', fontWeight: 700, fontSize: 32, lineHeight: 1.2, letterSpacing: '0.18em', mr: '-0.18em', color: 'primary.main' }}>{offer.code}</Typography>
        </Box>
      </Box>
      <Box sx={{ display: 'flex', gap: 0.6, alignItems: 'center', mt: 1.2, color: 'text.secondary', fontSize: 12.5 }}>
        <LockOutlined sx={{ fontSize: 15 }} />{isReal() ? '端到端加密 · ' + (rows.some(h => h.has_password) ? '含已保存的密码' : '不含密码') : '演示数据 · 分享码仅供预览'}
      </Box>
    </>}
    <ErrorText text={error || (!offer ? invalid : '')} />
  </AskDialog>
}

export function ReceiveHosts({ initialCode, onClose, onImported }: { initialCode: string; onClose: () => void; onImported: () => void }) {
  const initial = parseInvite(initialCode)
  const [device, setDevice] = useState(initial?.slice(1, 4).join('') || '')
  const [code, setCode] = useState(initial?.[4] || '')
  const valid = /^[1-9]\d{8}$/.test(device) && /^\d{4}$/.test(code)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const close = () => {
    if (busy) return
    if (preview) void api.host_share_discard(preview.id).catch(() => {})
    onClose()
  }
  const submit = async () => {
    if (busy || (!preview && !valid)) return
    setError(''); setBusy(true)
    try {
      if (!preview) {
        const r = await api.host_share_preview(device, code)
        if (r?.ok) { setCode(''); setPreview(r) }
        else setError(r?.error || '领取失败。')
      } else {
        const r = await api.host_share_import(preview.id)
        if (r?.ok || r?.saved?.length) onImported()
        if (r?.ok) onClose()
        else { setError(r?.error || '导入失败。'); setPreview(null); void api.host_share_discard(preview.id) }
      }
    } catch { setError('无法完成操作，请重试。') }
    finally { setBusy(false) }
  }
  return <AskDialog open width={448} title={preview ? '导入 ' + preview.hosts.length + ' 台主机？' : '用分享码导入'}
    text={preview ? '只导入可信来源。密码会明文保存在本机，不覆盖已有主机。' : '领取后分享码立即失效，输错 3 次也会失效。'}
    onClose={close} cancelDisabled={busy} okDisabled={busy || (!preview && !valid)} onOk={() => void submit()}
    ok={preview ? busy ? '导入中…' : '导入主机' : busy ? '领取中…' : '领取并预览'}>
    {preview ? <HostRows preview rows={preview.hosts} /> :
      <Box sx={{ display: 'grid', gridTemplateColumns: '1.55fr 1fr', gap: 1.5, pt: 0.6, '& .MuiOutlinedInput-root': { borderRadius: 2 } }}
        onPasteCapture={e => {
          const v = e.clipboardData.getData('text').trim()
          const pair = parseInvite(v)
          e.preventDefault()
          if (pair) {
            setDevice(pair.slice(1, 4).join('')); setCode(pair[4])
          } else if (e.target instanceof HTMLInputElement && e.target.name === 'device' && /^[1-9]\d{8}$/.test(v.replace(/\s/g, ''))) {
            setDevice(v.replace(/\s/g, ''))
          } else if (e.target instanceof HTMLInputElement && e.target.name === 'shareCode' && /^\d{4}$/.test(v)) {
            setCode(v)
          } else {
            setError('请粘贴完整分享信息，或分别填写设备 ID 和 4 位分享码。')
            return
          }
          setError('')
        }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit() }}>
        <TextField autoFocus name="device" autoComplete="off" value={device} disabled={busy} label="分享方设备 ID" placeholder="9 位数字"
          inputProps={{ 'aria-label': '分享方设备 ID', inputMode: 'numeric', maxLength: 9, spellCheck: false }}
          onChange={e => { setDevice(e.target.value.replace(/\D/g, '').slice(0, 9)); setError('') }} />
        <TextField name="shareCode" autoComplete="off" value={code} disabled={busy} label="分享码" placeholder="4 位数字"
          inputProps={{ 'aria-label': '分享码', inputMode: 'numeric', maxLength: 4, spellCheck: false }}
          onChange={e => { setCode(e.target.value.replace(/\D/g, '').slice(0, 4)); setError('') }} />
      </Box>}
    <ErrorText text={error} />
  </AskDialog>
}
