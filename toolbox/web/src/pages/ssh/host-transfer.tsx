import CheckRounded from '@mui/icons-material/CheckRounded'
import ComputerRounded from '@mui/icons-material/ComputerRounded'
import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded'
import LockOutlined from '@mui/icons-material/LockOutlined'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import { Alert, Box, ButtonBase, Checkbox, CircularProgress, IconButton, TextField, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { api, isReal } from '../../bridge'
import { AskDialog } from '../../components/common'
import { isShared, type Host } from './shared'
import { findHostCode, isHostCode, needsJump, pickShare, pushResult } from './host-share'

type Row = Pick<Host, 'alias' | 'user' | 'remark' | 'has_password' | 'addrs'> & { source?: string; same?: string }
type Offer = { id: string; code: string; seconds: number }
type Preview = { id: string; hosts: Row[] }
type LanPeer = { id: string; name: string }
const groupId = (v: string) => v.replace(/(\d{3})(?=\d)/g, '$1 ')

// 码要等接口回来才有，macOS 的 WebKit 只认点击当下发起的复制，所以先把“稍后给内容”交给剪贴板
async function copyWhenReady(text: Promise<string>) {
  try {
    await navigator.clipboard.write([new ClipboardItem({ 'text/plain': text.then(t => new Blob([t], { type: 'text/plain' })) })])
    return true
  } catch {
    try { await navigator.clipboard.writeText(await text); return true } catch { return false }
  }
}

const ENDED: Record<string, [string, string?]> = {
  claimed: ['对方已领取'],
  expired: ['分享码已过期'],
  locked: ['分享码已失效', '输错了 3 次。'],
  lost: ['分享码已失效', '和中转的连接断了。'],
}

const ListBox = ({ children }: { children: ReactNode }) => (
  <Box sx={{ maxHeight: '35vh', overflow: 'auto', border: 1, borderColor: 'divider', borderRadius: 2, '& > * + *': { borderTop: 1, borderColor: 'divider' } }}>{children}</Box>
)
const Tag = ({ warn, children }: { warn?: boolean; children: ReactNode }) => (
  <Typography sx={{ flexShrink: 0, fontSize: 12, color: warn ? 'warning.main' : 'text.secondary' }}>{children}</Typography>
)
const nameSx = { flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600, overflowWrap: 'anywhere' } as const

function ErrorText({ text }: { text: string }) {
  return text ? <Alert severity="error" sx={{ mt: 1.5, borderRadius: 2 }}>{text}</Alert> : null
}

export function SendHosts({ hosts, aliases, onClose }: { hosts: Host[]; aliases: string[]; onClose: () => void }) {
  const [offer, setOffer] = useState<Offer | null>(null)
  const [status, setStatus] = useState('active')
  const [until, setUntil] = useState(0)
  const [left, setLeft] = useState(0)
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [lanPeers, setLanPeers] = useState<LanPeer[]>([])
  const [lanScanning, setLanScanning] = useState(false)
  const [lanNet, setLanNet] = useState(true)                    // 这台电脑有没有连着能直发的小局域网
  const scanning = useRef(false)
  const [lanBusy, setLanBusy] = useState('')
  const [lanSent, setLanSent] = useState<Record<string, { text: string; part: boolean }>>({})
  const { send, skip } = pickShare(hosts, aliases, isShared)
  const invalid = aliases.some(a => !hosts.some(h => h.alias === a)) ? '所选主机已变动，请重新选择。' : !send.length ? '选中的主机都不能分享。' : ''
  const active = !!offer && status === 'active'
  const again = !!offer && !active && status !== 'claimed'

  const scanLan = async (quiet = false) => {
    if (scanning.current) return
    scanning.current = true
    if (!quiet) setLanScanning(true)
    try {
      const r: any = await api.host_share_lan_peers()
      if (r?.ok) { setLanPeers(r.peers || []); setLanNet(r.net !== false) }
    } catch { /* 下一轮再找 */ }
    finally { scanning.current = false; if (!quiet) setLanScanning(false) }
  }
  // 窗口开着就一直找：对方可能是看到你要发，才去打开工具箱的
  const look = !offer && !invalid && !lanBusy
  const first = useRef(true)
  useEffect(() => {
    if (!look) return
    void scanLan(!first.current); first.current = false
    const t = window.setInterval(() => void scanLan(true), 4000)
    return () => clearInterval(t)
  }, [look])

  const pushToLan = async (peer: LanPeer) => {
    if (busy || lanBusy || invalid) return
    setError(''); setLanBusy(peer.id)
    try {
      const r: any = await api.host_share_lan_push(peer.id, send.map(h => h.alias))
      if (r?.ok) setLanSent(m => ({ ...m, [peer.id]: { text: pushResult(r), part: r.failed > 0 } }))
      else setError(r?.error || `发送给 ${peer.name} 失败。`)
    } catch { setError(`发送给 ${peer.name} 失败，请重试。`) }
    finally { setLanBusy('') }
  }

  useEffect(() => {
    if (!offer || status !== 'active') return
    let live = true
    const tick = window.setInterval(() => setLeft(Math.max(0, Math.ceil((until - Date.now()) / 1000))), 500)
    const poll = window.setInterval(async () => {
      try {
        const state = await api.host_share_status(offer.id)
        if (!live) return
        setError(e => e === '无法获取分享状态。' ? '' : e)
        if (state !== 'active') setStatus(state)
      } catch { if (live) setError('无法获取分享状态。') }
    }, 2000)
    return () => { live = false; clearInterval(tick); clearInterval(poll) }
  }, [offer, status, until])

  // 关掉窗口不撤销：码在一小时内一直能领
  const close = () => { if (!busy && !lanBusy) onClose() }
  const flash = () => { setCopied(true); window.setTimeout(() => setCopied(false), 1800) }
  const submit = async () => {
    if (busy) return
    if (offer && status === 'claimed') return close()
    setError(''); setBusy(true)
    try {
      if (active) {
        await navigator.clipboard.writeText(offer!.code)
        flash()
      } else {
        const made = api.host_share_create(send.map(h => h.alias))
        const copying = copyWhenReady(made.then(r => r?.ok ? r.code as string : Promise.reject(new Error('no code'))))     // 要在点击的当下发起
        const r = await made
        if (r?.ok) {
          setUntil(Date.now() + r.seconds * 1000); setLeft(r.seconds); setStatus('active'); setCopied(false); setOffer(r)
          void copying.then(ok => { if (ok) flash() })
        } else setError(r?.error || '生成分享码失败。')
      }
    } catch { setError(active ? '复制失败，可选中分享码手动复制。' : '生成分享码失败。') }
    finally { setBusy(false) }
  }

  const [endTitle, endText] = ENDED[status] || ENDED.expired
  // 分享码还有效时只能点叉关，免得误点一下就看不到码了
  return <AskDialog open width={448} title={!offer ? '分享 ' + send.length + ' 台主机？' : active ? '一次性分享码' : endTitle}
    text={!offer ? '包含已保存的密码，不含私钥和跳板机。领取后无法撤回。' : active ? '1 小时内有效，只能领取一次。' : endText}
    onClose={active ? undefined : close} onCancel={close} cancelDisabled={busy || !!lanBusy}
    okDisabled={busy || !!lanBusy || ((!offer || again) && !!invalid)} onOk={() => void submit()}
    ok={!offer ? busy ? '生成中…' : '生成分享码' : again ? busy ? '生成中…' : '重新生成' : !active ? '完成'
      : <>{copied ? <CheckRounded fontSize="small" /> : <ContentCopyRounded fontSize="small" />}&nbsp;{copied ? '已复制' : '复制分享码'}</>}>
    {!offer && (send.length + skip.length > 0) && <ListBox>
      {send.map(h => (
        <Box key={h.alias} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, px: 1.5, py: 1.15 }}>
          <Typography sx={nameSx}>{h.alias}{h.remark && ' · ' + h.remark}</Typography>
          {needsJump(h) && <Tag warn>要经跳板机</Tag>}
          <Tag warn={!h.has_password}>{h.has_password ? '含密码' : '未存密码'}</Tag>
        </Box>
      ))}
      {skip.map(({ host: h, why }) => (
        <Box key={h.alias} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, px: 1.5, py: 1.15 }}>
          <Typography sx={{ ...nameSx, color: 'text.disabled' }}>{h.alias}{h.remark && ' · ' + h.remark}</Typography>
          <Tag>{why}</Tag>
        </Box>
      ))}
    </ListBox>}
    {!offer && !invalid && (
      <Box sx={{ mt: 1.6 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', mb: 0.6 }}>
          <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: 'text.secondary' }}>局域网设备</Typography>
          <Tooltip title="重新查找">
            <span>
              <IconButton size="small" aria-label="重新查找局域网设备" disabled={lanScanning || !!lanBusy} onClick={() => void scanLan()} sx={{ ml: 0.3, p: 0.35, color: 'text.secondary' }}>
                <RefreshRounded className={lanScanning ? 'mj-spin' : undefined} sx={{ fontSize: 15 }} />
              </IconButton>
            </span>
          </Tooltip>
        </Box>
        {lanPeers.length > 0 ? (
          <ListBox>
            {lanPeers.map((p) => {
              const sending = lanBusy === p.id, sent = lanSent[p.id]
              return (
                <ButtonBase key={p.id} disabled={busy || !!lanBusy} onClick={() => void pushToLan(p)}
                  sx={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 1.1, px: 1.4, py: 1, fontFamily: 'inherit', '&:hover, &:focus-visible': { bgcolor: 'action.hover' } }}>
                  <ComputerRounded sx={{ fontSize: 19, color: sent && !sent.part ? 'success.main' : 'primary.main', flexShrink: 0 }} />
                  <Box sx={{ flex: 1, minWidth: 0 }}>
                    <Typography noWrap sx={{ fontSize: 13.5, fontWeight: 600 }}>{p.name}</Typography>
                    <Typography sx={{ fontSize: 11.5, color: 'text.secondary', fontFamily: 'Consolas, Menlo, Monaco, monospace' }}>{groupId(p.id)}</Typography>
                  </Box>
                  {sending ? <CircularProgress size={15} thickness={5} />
                    : sent ? <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.3, fontSize: 12.5, fontWeight: 600, color: sent.part ? 'warning.main' : 'success.main', flexShrink: 0 }}>{!sent.part && <CheckRounded sx={{ fontSize: 15 }} />}{sent.text}</Box>
                    : <Typography sx={{ fontSize: 12.5, fontWeight: 700, color: 'primary.main', flexShrink: 0 }}>发送</Typography>}
                </ButtonBase>
              )
            })}
          </ListBox>
        ) : (
          <Typography sx={{ fontSize: 12.5, color: 'text.disabled', py: 0.4 }}>
            {!lanNet ? '当前网络不支持直接发送，请用分享码' : lanScanning ? '正在查找同一路由器下的设备…' : '同一路由器下未发现其他设备'}
          </Typography>
        )}
      </Box>
    )}
    {active && <>
      <Typography aria-label={offer!.code} sx={{ py: 1.6, bgcolor: 'action.hover', borderRadius: 2, userSelect: 'all', textAlign: 'center',
        fontFamily: 'monospace', fontWeight: 700, fontSize: 'clamp(20px, 6vw, 32px)', letterSpacing: '0.13em', color: 'primary.main' }}>
        {offer!.code.slice(0, 3)}<Box component="span" sx={{ ml: '0.45em' }}>{offer!.code.slice(3)}</Box>
      </Typography>
      <Box sx={{ display: 'flex', gap: 0.6, alignItems: 'center', mt: 1.2, color: 'text.secondary', fontSize: 12.5 }}>
        <LockOutlined sx={{ fontSize: 15 }} />{isReal() ? '端到端加密 · ' + (send.some(h => h.has_password) ? '含已保存的密码' : '不含密码') : '演示数据 · 分享码仅供预览'}
        <Box sx={{ ml: 'auto', fontVariantNumeric: 'tabular-nums', color: left <= 30 ? 'warning.main' : undefined }}>剩余 {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')}</Box>
      </Box>
    </>}
    <ErrorText text={error || (!offer || again ? invalid : '')} />
  </AskDialog>
}

export function ReceiveHosts({ initialCode, onClose, onImported }: { initialCode: string; onClose: () => void; onImported: (saved: string[]) => void }) {
  const [code, setCode] = useState(initialCode.trim().toUpperCase())
  const valid = isHostCode(code)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [off, setOff] = useState<string[]>([])                 // 不导入的（对方的别名）；本机已经有的默认不勾
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const src = (h: Row) => h.source || h.alias
  const chosen = (preview?.hosts || []).filter(h => !off.includes(src(h)))
  const close = () => {
    if (busy) return
    if (preview) void api.host_share_discard(preview.id).catch(() => {})
    onClose()
  }
  const submit = async () => {
    if (busy || (preview ? !chosen.length : !valid)) return
    setError(''); setBusy(true)
    try {
      if (!preview) {
        const r = await api.host_share_preview(code)
        if (r?.ok) { setCode(''); setOff(r.hosts.filter((h: Row) => h.same).map(src)); setPreview(r) }
        else setError(r?.error || '领取失败。')
      } else {
        const r = await api.host_share_import(preview.id, chosen.map(src))
        if (r?.saved?.length) onImported(r.saved)
        if (r?.ok) onClose()
        else {
          setError(r?.error || '导入失败。')
          if (r?.hosts) setPreview({ ...preview, hosts: r.hosts })      // 没导成的留着，分享码已经用掉了
        }
      }
    } catch { setError('无法完成操作，请重试。') }
    finally { setBusy(false) }
  }
  // 预览时点到窗口外面不关：分享码已经用掉，关了只能让对方重新生成
  return <AskDialog open width={448} title={preview ? '导入 ' + chosen.length + ' 台主机？' : '用分享码导入'}
    text={preview ? '只导入可信来源。密码会存在本机，不覆盖已有主机。' : '领取后分享码立即失效，输错 3 次也会失效。'}
    onClose={preview ? undefined : close} onCancel={close} cancelDisabled={busy} okDisabled={busy || (preview ? !chosen.length : !valid)} onOk={() => void submit()}
    ok={preview ? busy ? '导入中…' : '导入主机' : busy ? '领取中…' : '领取并预览'}>
    {preview ? <ListBox>
      {preview.hosts.map(h => {
        const on = !off.includes(src(h))
        return (
          <Box component="label" key={src(h)} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1, px: 1.2, py: 1, cursor: 'pointer' }}>
            <Checkbox size="small" checked={on} disabled={busy} onChange={() => setOff(l => on ? [...l, src(h)] : l.filter(x => x !== src(h)))} sx={{ p: 0.25 }} />
            <Box sx={{ flex: 1, minWidth: 0, opacity: on ? 1 : 0.6, overflowWrap: 'anywhere' }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.2, minHeight: 24 }}>
                <Typography sx={nameSx}>{src(h) !== h.alias ? src(h) + ' → ' : ''}{h.alias}{h.remark && ' · ' + h.remark}</Typography>
                <Tag warn={!h.has_password}>{h.has_password ? '含密码' : '未存密码'}</Tag>
              </Box>
              <Typography component="div" sx={{ fontSize: 12.5, color: 'text.secondary', mt: 0.2 }}>
                {h.addrs?.map((a) => <div key={a.host + ':' + a.port}>{h.user && h.user + '@'}{a.host}:{a.port}</div>)}
                {h.same && <div>和本机的 {h.same} 地址相同</div>}
              </Typography>
            </Box>
          </Box>
        )
      })}
    </ListBox> :
      <TextField fullWidth autoFocus name="shareCode" autoComplete="off" value={code} disabled={busy} placeholder="6 位字母数字分享码"
        inputProps={{ 'aria-label': '分享码', spellCheck: false, autoCapitalize: 'characters' }}
        sx={{ '& .MuiOutlinedInput-root': { borderRadius: 2 }, '& input': { fontFamily: 'monospace', textAlign: 'center', fontSize: 22, letterSpacing: '0.12em' },
          '& input::placeholder': { fontFamily: 'inherit', fontSize: 15, letterSpacing: 0 } }}
        onPaste={e => {
          const v = findHostCode(e.clipboardData.getData('text'))
          e.preventDefault()
          if (v) { setCode(v); setError('') }
          else setError('粘贴的内容里没有认出分享码。')
        }}
        onChange={e => {
          const v = e.target.value.toUpperCase().replace(/[\s-]/g, '').slice(0, 6)
          setCode(v)
          setError(/[^A-HJ-NP-Z2-9]/.test(v) || (v.length === 6 && !isHostCode(v)) ? '分享码格式不对。' : '')
        }}
        onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) void submit() }} />}
    <ErrorText text={error} />
  </AskDialog>
}
