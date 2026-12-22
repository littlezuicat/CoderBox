import { Avatar, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { CornerNotice, rounded } from './common'
import { useEvent } from '../hooks'
import { notify } from './notice'

export type ShareAskReq = {
  id: string
  uid: string
  username: string
  name: string
  avatar: string
  since: number
  expires: number
}

// 同一个人的多条连接（一个客户端会同时开好几条）合并成一项：公网按码境 uid/用户名，其它按来源地址
export function groupSessions(list: any[]) {
  const m = new Map<string, { key: string; uid: string; who: string; name: string; avatar: string; label: string; since: number; sids: any[] }>()
  for (const x of list || []) {
    if (x.self) continue                                     // 同账号自己的设备在后台连，不算“有人连上”
    const pub = x.ip === '127.0.0.1'
    const key = pub ? `w:${x.uid || x.who || ''}` : `i:${x.ip}`
    const g = m.get(key)
    const display = x.name && x.who && x.name !== x.who ? `${x.name} (@${x.who})` : (x.name || (x.who ? `码境用户 ${x.who}` : '公网访客'))
    if (g) { g.sids.push(x.sid); g.since = Math.min(g.since, x.since) }
    else m.set(key, { key, uid: x.uid || '', who: x.who || '', name: x.name || '', avatar: x.avatar || '', label: pub ? display : x.ip, since: x.since, sids: [x.sid] })
  }
  return [...m.values()]
}

// 有新的人连上共享的电脑就在右上角弹一条提示（挂在 App 最外层，不管当前在哪个页面都能看到）
export function ShareToast() {
  const known = useRef<Set<string> | null>(null)
  const [text, setText] = useState('')
  const [open, setOpen] = useState(false)
  const seed = (d: any) => { known.current = new Set(groupSessions(d?.sessions || []).map((g) => g.key)) }
  useEffect(() => { api.share_info().then(seed).catch(() => { known.current = new Set() }) }, [])
  useEvent('share:state', (d: any) => {
    if (!d?.on) { known.current = new Set(); return }
    const groups = groupSessions(d.sessions || [])
    if (known.current) {
      const fresh = groups.filter((g) => !known.current!.has(g.key))
      if (fresh.length) { setText(`${fresh.map((g) => g.label).join('、')} 连上了你的电脑`); setOpen(true) }
    }
    known.current = new Set(groups.map((g) => g.key))
  })
  return (
    <CornerNotice open={open} severity="info" onClose={() => setOpen(false)}>{text}</CornerNotice>
  )
}

// 有人尝试连接共享电脑时全局弹出授权询问框（显示主控的码境用户名与头像，挂在 App 最外层）
export function ShareApprovalDialog() {
  const [reqs, setReqs] = useState<ShareAskReq[]>([])
  const [busy, setBusy] = useState(false)
  const [end, setEnd] = useState(0)                          // 这次共享到什么时候结束
  const [now, setNow] = useState(() => Date.now() / 1000)

  useEffect(() => {
    api.share_info().then((d: any) => {
      setEnd(d?.share_until || 0)
      if (d?.on && Array.isArray(d.pending) && d.pending.length) setReqs(d.pending)
    }).catch(() => { /* */ })
  }, [])

  useEvent('share:ask', (req: ShareAskReq) => {
    if (!req?.id) return
    setReqs((prev) => (prev.some((x) => x.id === req.id) ? prev : [...prev, req]))
    setNow(Date.now() / 1000)
  })

  useEvent('share:state', (d: any) => {
    if (!d?.on) { setReqs([]); setBusy(false); return }
    setEnd(d.share_until || 0)
    if (Array.isArray(d.pending)) {
      setReqs(d.pending)
      if (!d.pending.length) setBusy(false)
    }
  })

  const cur = reqs[0] || null
  useEffect(() => {
    if (!cur) return
    const t = setInterval(() => setNow(Date.now() / 1000), 1000)
    return () => clearInterval(t)
  }, [cur?.id])

  if (!cur) return null
  const left = Math.max(0, Math.ceil((cur.expires || (cur.since + 60)) - now))
  const until = end ? ` ${new Date(end * 1000).toTimeString().slice(0, 5)} ` : '这次共享结束'
  const displayName = cur.name || cur.username || '码境用户'

  const reply = async (allow: boolean) => {
    if (busy) return
    setBusy(true)
    try {
      await api.share_respond(cur.id, allow)
    } finally {
      setBusy(false)
      setReqs((prev) => prev.filter((x) => x.id !== cur.id))
    }
  }

  return (
    <Dialog open maxWidth="xs" fullWidth disableEscapeKeyDown PaperProps={{ sx: { borderRadius: 3 } }}>
      <DialogTitle sx={{ fontWeight: 700, pb: 1, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span>远程连接请求</span>
        {reqs.length > 1 && <Typography variant="caption" color="text.secondary">还有 {reqs.length - 1} 个等待中</Typography>}
      </DialogTitle>
      <DialogContent sx={{ pt: '8px !important' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.8, p: 1.5, mb: 1.5, borderRadius: 2, bgcolor: 'action.hover' }}>
          <Avatar src={cur.avatar || undefined} sx={{ width: 52, height: 52, bgcolor: 'primary.main', fontWeight: 700, fontSize: 20 }}>
            {displayName[0]?.toUpperCase() || '?'}
          </Avatar>
          <Box sx={{ minWidth: 0 }}>
            <Typography noWrap sx={{ fontWeight: 700, fontSize: 16 }}>{displayName}</Typography>
            {cur.username && <Typography noWrap variant="caption" color="text.secondary">@{cur.username}</Typography>}
          </Box>
        </Box>
        <Typography variant="body2" sx={{ lineHeight: 1.75 }}>
          想连接你的电脑。允许后对方能用终端、读写文件和控制桌面，只允许你信得过的人。
        </Typography>
        <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.8 }}>
          允许后到{until}为止，时间一到自动断开（剩余 {left} 秒）。
        </Typography>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2, gap: 1 }}>
        <Button variant="outlined" color="inherit" sx={rounded} disabled={busy} onClick={() => reply(false)}>拒绝</Button>
        <Button variant="contained" sx={rounded} disabled={busy} onClick={() => reply(true)}>允许连接</Button>
      </DialogActions>
    </Dialog>
  )
}

// 别人分享来的主机由后端直接加进列表，这里只说一声是谁发来的
export function HostShareNotice() {
  useEvent('hostshare:added', (d: any) => {
    if (d?.error) { notify(`${d.from} 分享的主机没能加入：${d.error}`); return }
    const parts = [d.added && `新增 ${d.added} 台`, d.merged && `${d.merged} 台已有的补了新地址`, d.skipped && `${d.skipped} 台已经有了`, d.failed && `${d.failed} 台信息不合法没有加入`].filter(Boolean)
    if (parts.length) notify(`${d.from} 分享了主机给你：${parts.join('，')}`, d.failed ? 'warning' : 'success')
  })
  return null
}
