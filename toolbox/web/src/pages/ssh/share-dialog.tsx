// 头像菜单「让别人连这台电脑」的对话框：让别人连这台电脑。先是一个小确认窗，点「开始共享」后变形展开成面板，这时才有临时密码，一小时后密码作废、临时连进来的人断开；加成「成员」的人不受影响，随时能连。去连别人在「添加主机」里（connect-device.tsx）
import CheckRounded from '@mui/icons-material/CheckRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import VisibilityRounded from '@mui/icons-material/VisibilityRounded'
import VisibilityOffRounded from '@mui/icons-material/VisibilityOffRounded'
import StopCircleRounded from '@mui/icons-material/StopCircleRounded'
import ContentCopyOutlined from '@mui/icons-material/ContentCopyOutlined'
import { alpha, Alert, Avatar, Badge, Box, Button, Dialog, IconButton, Tooltip, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../bridge'
import { AskDialog, DialogClose, rounded } from '../../components/common'
import { useMorph } from '../../components/morph'
import { Reveal } from '../../components/reveal'
import { notify } from '../../components/notice'
import { groupSessions } from '../../components/share-people'

// 能连这台电脑的人：长期成员在前（没在共享时也列着），后面是这次临时连上的
type Row = { key: string; uid: string; label: string; avatar: string; on: boolean; member: boolean; desk: boolean }
function ShareUsers({ st, sharing }: { st: any; sharing: boolean }) {
  const [busy, setBusy] = useState('')
  const [ask, setAsk] = useState<{ r: Row; kind: 'add' | 'drop'; risk?: { logged_in: boolean; passwords: number } } | null>(null)
  const [asking, setAsking] = useState(false)               // 和 ask 分开：收起的那一下还画着原来的字和按钮
  const live = groupSessions(st.sessions || [])
  const desk = (uid: string) => !!uid && (st.desk_uids || []).includes(uid)
  const known = new Map<string, any>((st.approved || []).map((u: any) => [u.uid, u]))
  const rows: Row[] = [
    ...live.map((g) => ({ key: g.key, uid: g.uid, label: known.get(g.uid)?.name || g.label, avatar: g.avatar, on: true, member: !!known.get(g.uid)?.member, desk: desk(g.uid) })),
    ...(st.approved || []).filter((u: any) => !live.some((g) => g.uid && g.uid === u.uid)).map((u: any) => ({ key: `a:${u.uid}`, uid: u.uid, label: u.name || u.username || '码境用户', avatar: u.avatar, on: false, member: !!u.member, desk: desk(u.uid) })),
  ]
  const members = rows.filter((r) => r.member).sort((x, y) => x.label.localeCompare(y.label, 'zh')), guests = sharing ? rows.filter((r) => !r.member) : []
  const run = async (r: Row, call: () => Promise<any>, fail: string) => {
    setBusy(r.uid)
    try {
      const x = await call()
      if (!x?.ok) notify(x?.error || fail)
    } finally { setBusy('') }
  }
  const askAdd = async (r: Row) => {
    setBusy(r.uid)
    try { setAsk({ r, kind: 'add', risk: await api.share_member_risk() }); setAsking(true) } catch { notify('没能加为成员') } finally { setBusy('') }
  }
  const go = () => {
    if (!ask) return
    const { r, kind } = ask
    setAsking(false)
    void run(r, () => (kind === 'add' ? api.share_member_add(r.uid) : api.share_revoke(r.uid)), kind === 'add' ? '没能加为成员' : '没能移除')
  }
  const btn = { ...rounded, py: 0.2, minWidth: 0, textTransform: 'none', flexShrink: 0 } as const
  const line = (r: Row) => (
    <Box key={r.key} sx={{ display: 'flex', alignItems: 'center', gap: 1.2, py: 0.6 }}>
      <Badge variant="dot" color="success" overlap="circular" invisible={!r.on} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}>
        <Avatar src={r.avatar || undefined} sx={{ width: 30, height: 30, fontSize: 14, fontWeight: 700, bgcolor: 'primary.main' }}>{r.label[0]?.toUpperCase()}</Avatar>
      </Badge>
      <Typography noWrap sx={{ fontSize: 13.5, fontWeight: 600, minWidth: 0 }}>{r.label}</Typography>
      {(r.on || !r.member) && <Typography variant="caption" color={r.desk ? 'success.main' : 'text.secondary'} sx={{ flexShrink: 0 }}>{r.desk ? '正在用桌面' : r.on ? '正连着' : '已允许'}</Typography>}
      <Box sx={{ flex: 1 }} />
      {r.uid && (r.member
        ? <Button size="small" color="inherit" disabled={busy === r.uid} onClick={() => { setAsk({ r, kind: 'drop' }); setAsking(true) }} sx={btn}>移除</Button>
        : <>
          <Button size="small" disabled={busy === r.uid} onClick={() => askAdd(r)} sx={btn}>加为成员</Button>
          <Button size="small" color={r.on ? 'error' : 'inherit'} disabled={busy === r.uid} onClick={() => run(r, () => api.share_revoke(r.uid), '没能断开')} sx={btn}>{r.on ? '断开' : '取消允许'}</Button>
        </>)}
    </Box>
  )
  const group = (title: string, list: Row[]) => list.length > 0 && (
    <Box sx={{ mt: 2 }}>
      <Typography sx={{ fontSize: 12.5, fontWeight: 600, color: 'text.secondary', mb: 0.4 }}>{title}</Typography>
      <Box sx={{ maxHeight: 220, overflowY: 'auto' }}>{list.map(line)}</Box>
    </Box>
  )
  const risk = ask?.risk
  const secrets = risk?.passwords ? `${risk.logged_in ? '这台电脑登录着你的账号，还' : '这台电脑'}存着 ${risk.passwords} 台主机的密码，成员都能看到。` : risk?.logged_in ? '这台电脑登录着你的账号，成员能用它连你的其他设备。' : ''
  return (
    <>
      {group('成员', members)}
      {group('临时连接', guests)}
      <AskDialog open={asking} onClose={() => setAsking(false)} title={ask?.kind === 'add' ? `把 ${ask.r.label} 加为成员？` : `移除 ${ask?.r.label || ''}？`}
        text={ask?.kind === 'add' ? '以后对方随时能连这台电脑，看屏幕、开终端、改文件，直到你移除。' : '对方会马上断开，正在跑的命令也会停。'}
        ok={ask?.kind === 'add' ? '加为成员' : '移除'} okColor={ask?.kind === 'add' ? 'primary' : 'error'} onOk={go}>
        {ask?.kind === 'add' && secrets && <Alert severity="warning" sx={{ borderRadius: 2, py: 0.3 }}>{secrets}</Alert>}
      </AskDialog>
    </>
  )
}

const ASK_W = 320, PANEL_W = 520

// 一格号码：三位一组隔开好念（靠间距，不插空格，选中复制出来还是连着的）
function Cell({ label, value, empty, hidden, warn, children }: { label: string; value: string; empty: string; hidden?: boolean; warn?: boolean; children?: React.ReactNode }) {
  const groups = (hidden ? value.replace(/./g, '•') : value).match(/.{1,3}/g)
  return (
    <Box sx={(th) => ({ minWidth: 0, pl: 2.2, pr: 1.1, pt: 1.2, pb: 2.2, borderRadius: 2.5, bgcolor: alpha(th.palette.text.primary, th.palette.mode === 'dark' ? 0.06 : 0.04) })}>
      <Box sx={{ display: 'flex', alignItems: 'center', minHeight: 30, mb: 0.8 }}>
        <Typography sx={{ flex: 1, fontSize: 12.5, fontWeight: 600, color: 'text.secondary' }}>{label}</Typography>
        {children}
      </Box>
      <Box sx={{ display: 'flex', alignItems: 'center', height: 34 }}>
        {groups ? (
          <Typography sx={{ whiteSpace: 'nowrap', fontSize: 28, fontWeight: 700, lineHeight: 1.2, fontFamily: 'Consolas, Menlo, Monaco, monospace', userSelect: hidden ? 'none' : 'all' }}>
            {groups.map((g, i) => <Box key={i} component="span" sx={{ ml: i ? '.38em' : 0 }}>{g}</Box>)}
          </Typography>
        ) : <Typography noWrap sx={{ fontSize: 14, fontWeight: 600, color: warn ? 'warning.main' : 'text.secondary' }}>{empty}</Typography>}
      </Box>
    </Box>
  )
}

function CopyButton({ done, what, onClick }: { done: boolean; what: string; onClick: () => void }) {
  return (
    <Tooltip title={done ? '已复制' : `复制${what}`}>
      <IconButton size="small" onClick={onClick} sx={{ color: done ? 'success.main' : 'text.secondary', p: 0.5 }}>
        {done ? <CheckRounded sx={{ fontSize: 17 }} /> : <ContentCopyOutlined sx={{ fontSize: 16 }} />}
      </IconButton>
    </Tooltip>
  )
}

export function ShareDialog({ open, st, onClose }: { open: boolean; st: any; onClose: () => void }) {
  const [showHostPw, setShowHostPw] = useState(true)
  const [copiedKey, setCopiedKey] = useState<'' | 'id' | 'pw'>('')
  const copyTimerRef = useRef<number | null>(null)
  const [macPerms, setMacPerms] = useState<{ supported: boolean; screen: boolean; accessibility: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [now, setNow] = useState(() => Date.now() / 1000)
  const sharing = !!st?.sharing
  useEffect(() => {
    if (!open || !sharing) return
    setNow(Date.now() / 1000)
    const t = window.setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => window.clearInterval(t)
  }, [open, sharing])
  const left = Math.max(0, Math.round((st?.share_until || 0) - now))
  const toggle = async () => {
    setBusy(true)
    try {
      const r = await (sharing ? api.share_close() : api.share_open())
      if (!r?.ok) notify(r?.error || (sharing ? '没能结束共享' : '没能开始共享'))
    } finally { setBusy(false) }
  }

  const copyText = (key: 'id' | 'pw', text: string) => {
    if (!text) return
    navigator.clipboard?.writeText(text).catch(() => {})
    setCopiedKey(key)
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current)
    copyTimerRef.current = window.setTimeout(() => { setCopiedKey(''); copyTimerRef.current = null }, 1500)
  }

  useEffect(() => {
    if (open) {
      api.rdesk_mac_perms?.().then((p: any) => { if (p && typeof p.supported === 'boolean') setMacPerms(p) }).catch(() => {})
    } else {
      setCopiedKey(''); setShowHostPw(true)
    }
  }, [open])

  const pub = st.public as { host: string; port: number; user: string; code?: string; username?: string } | undefined
  const uidCode = pub?.code || pub?.user || st.device_id || st.device_code || ''
  const tempPw: string = st.temp_pw || ''
  const paperRef = useMorph(sharing, true)
  const ask = (
    <Box key="ask" sx={{ width: `min(${ASK_W}px, calc(100vw - 64px))`, boxSizing: 'border-box', px: 2.5, pt: 2.2, pb: 2.2 }}>
      <Box data-morph-in sx={{ display: 'flex', alignItems: 'center' }}><Typography id="share-title" sx={{ flex: 1, fontSize: 17, fontWeight: 700 }}>让别人连这台电脑？</Typography><DialogClose onClick={onClose} /></Box>
      <Typography data-morph-in variant="body2" sx={{ mt: 0.5, lineHeight: 1.75, opacity: 0.8 }}>
        对方能看到你的屏幕、操作鼠标键盘，也能打开和修改你的文件。只让信得过的人连。
      </Typography>
      <ShareUsers st={st} sharing={false} />
      <Button data-morph-in fullWidth variant="contained" disabled={busy || !st.on} onClick={toggle} sx={{ ...rounded, mt: 2.2, py: 0.8, fontWeight: 700 }}>开始共享</Button>
    </Box>
  )
  const panel = (
    <Box key="panel" sx={{ width: `min(${PANEL_W}px, calc(100vw - 64px))`, boxSizing: 'border-box', px: 3, pt: 2.6, pb: 3 }}>
      <Box data-morph-in sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2.4 }}>
        <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: 'success.main', flexShrink: 0 }} />
        <Typography id="share-title" sx={{ fontSize: 18, fontWeight: 700, flex: 1 }}>正在共享这台电脑</Typography>
        <Typography variant="body2" color="text.secondary">
          <Box component="span" sx={{ fontVariantNumeric: 'tabular-nums', fontWeight: 700, color: left < 300 ? 'warning.main' : 'text.primary' }}>{String(Math.floor(left / 60)).padStart(2, '0')}:{String(left % 60).padStart(2, '0')}</Box> 后断开
        </Typography>
        <DialogClose onClick={onClose} />
      </Box>

      <Box data-morph-in sx={{ display: 'grid', gridTemplateColumns: '1.18fr 1fr', gap: 1.5 }}>
        <Cell label="码境设备 ID" value={uidCode} empty="获取中…">
          {uidCode && <CopyButton done={copiedKey === 'id'} what="码境设备 ID" onClick={() => copyText('id', uidCode)} />}
        </Cell>
        {st.pw_locked ? (
          <Cell label="临时密码" value="" empty="试错太多，已停用" warn />
        ) : (
          <Cell label="临时密码" value={tempPw} hidden={!showHostPw} empty="------">
            <Tooltip title={showHostPw ? '隐藏密码' : '显示密码'}>
              <IconButton size="small" onClick={() => setShowHostPw((v) => !v)} sx={{ color: 'text.secondary', p: 0.5 }}>
                {showHostPw ? <VisibilityRounded sx={{ fontSize: 17 }} /> : <VisibilityOffRounded sx={{ fontSize: 17 }} />}
              </IconButton>
            </Tooltip>
            {tempPw && <CopyButton done={copiedKey === 'pw'} what="密码" onClick={() => copyText('pw', tempPw)} />}
          </Cell>
        )}
      </Box>

      <Reveal show={!pub && !!st.tunnel_error}>
        <Typography variant="caption" color="warning.main" component="div" sx={{ mt: 1 }}>{st.tunnel_error}</Typography>
      </Reveal>
      {macPerms?.supported && (!macPerms.screen || !macPerms.accessibility) && (
        <Alert severity="warning" sx={{ borderRadius: 2, mt: 1.2, py: 0.4, '& .MuiAlert-message': { width: '100%' } }}>
          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 0.6 }}>
            <Typography variant="caption" sx={{ flex: 1, minWidth: 160 }}>
              macOS 远程桌面被控需授予{!macPerms.screen ? '「屏幕录制」' : ''}{!macPerms.screen && !macPerms.accessibility ? '和' : ''}{!macPerms.accessibility ? '「辅助功能」' : ''}权限
            </Typography>
            {!macPerms.screen && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('screen')}>屏幕录制</Button>}
            {!macPerms.accessibility && <Button size="small" color="inherit" sx={{ py: 0, fontWeight: 700 }} onClick={() => api.rdesk_open_mac_privacy('accessibility')}>辅助功能</Button>}
            <IconButton size="small" title="重新检测权限" onClick={() => api.rdesk_mac_perms().then((p: any) => p && setMacPerms(p))}><RefreshRounded sx={{ fontSize: 15 }} /></IconButton>
          </Box>
        </Alert>
      )}
      <ShareUsers st={st} sharing />
      <Button data-morph-in fullWidth variant="contained" color="error" disabled={busy} onClick={toggle} startIcon={<StopCircleRounded />} sx={{ ...rounded, mt: 2.2, py: 1.1, fontWeight: 700, fontSize: 15 }}>结束共享</Button>
    </Box>
  )
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="share-title" PaperProps={{ ref: paperRef, sx: { borderRadius: 3, maxWidth: 'none', alignItems: 'center', '& > *': { flexShrink: 0 } } }}>
      {sharing ? panel : ask}
    </Dialog>
  )
}
