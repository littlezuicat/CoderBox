// 看训练日志：占用编辑区，只读，自动跟着往下滚。不走编辑器，因为编辑器会自动保存、也打不开很大的文件
import ArticleOutlined from '@mui/icons-material/ArticleOutlined'
import ArrowDownwardRounded from '@mui/icons-material/ArrowDownwardRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import { Alert, Box, Button, CircularProgress, IconButton, Typography } from '@mui/material'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { api } from '../bridge'
import { cleanLog } from './log-text'

const KEEP = 400_000                 // 最多留这么多字，再早的丢掉
const EVERY = 2000

export default function LogPane({ alias, path, name, active, onClose }: { alias: string; path: string; name: string; active: boolean; onClose: () => void }) {
  const [raw, setRaw] = useState<string | null>(null)
  const [err, setErr] = useState('')
  const [cut, setCut] = useState(false)                    // 前面还有更早的内容没显示
  const [follow, setFollow] = useState(true)
  const at = useRef<number | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const text = useMemo(() => cleanLog(raw || ''), [raw])

  useEffect(() => { at.current = null; setRaw(null); setErr(''); setCut(false); setFollow(true) }, [alias, path])
  useEffect(() => {
    if (!active) return
    let dead = false, timer = 0
    const read = async () => {
      if (!document.hidden) {
        const r: any = await api.ssh_tail(alias, path, at.current).catch((e: any) => ({ ok: false, error: String(e) }))
        if (dead) return
        if (r?.ok) {
          at.current = r.offset; setErr('')
          if (r.fresh) { setRaw(r.text); setCut(r.cut) }
          else if (r.text) setRaw((old) => { const all = (old || '') + r.text; if (all.length <= KEEP) return all; setCut(true); const s = all.slice(-KEEP); return s.slice(s.indexOf('\n') + 1) })
        } else setErr(r?.error || '读不到日志')
      }
      if (!dead) timer = window.setTimeout(read, EVERY)
    }
    void read()
    return () => { dead = true; window.clearTimeout(timer) }
  }, [alias, path, active])

  const toEnd = () => { const b = box.current; if (b) b.scrollTop = b.scrollHeight }
  useLayoutEffect(() => { if (follow) toEnd() }, [text, follow, active])
  const onScroll = () => { const b = box.current; if (b) setFollow(b.scrollHeight - b.scrollTop - b.clientHeight < 40) }

  return (
    <Box role="region" aria-label={`${name} 的日志`} sx={{ position: 'absolute', inset: 0, zIndex: 5, display: 'flex', flexDirection: 'column', bgcolor: (th) => (th.palette.mode === 'light' ? '#ffffff' : '#282A36') }}>
      <Box sx={{ flex: '0 0 36px', display: 'flex', alignItems: 'center', gap: 0.9, pl: 1.4, pr: 0.6, borderBottom: 1, borderColor: 'divider' }}>
        <ArticleOutlined sx={{ fontSize: 17, color: 'primary.main' }} />
        <Typography noWrap sx={{ fontSize: 13, fontWeight: 700, flexShrink: 0, maxWidth: '45%' }}>{name}</Typography>
        <Typography noWrap title={path} sx={{ flex: 1, minWidth: 0, fontSize: 12, color: 'text.secondary', userSelect: 'text' }}>{path}</Typography>
        {cut && <Typography sx={{ fontSize: 12, color: 'text.secondary', flexShrink: 0 }}>只显示最近一段</Typography>}
        <IconButton size="small" aria-label="关闭日志" title="关闭" onClick={onClose}><CloseRounded sx={{ fontSize: 17 }} /></IconButton>
      </Box>
      {err && <Alert severity="error" sx={{ m: 1.2, borderRadius: 2, py: 0.2 }}>{err}</Alert>}
      {raw === null && !err ? <Box sx={{ p: 3 }}><CircularProgress size={18} /></Box> : (
        <Box ref={box} onScroll={onScroll} tabIndex={0} sx={{ flex: 1, minHeight: 0, overflow: 'auto', px: 1.8, py: 1.2, m: 0, fontFamily: 'Consolas, Menlo, Monaco, monospace', fontSize: 12.5, lineHeight: 1.6, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', userSelect: 'text' }}>{text}</Box>
      )}
      {!follow && <Button className="mj-fade" size="small" variant="contained" startIcon={<ArrowDownwardRounded />} onClick={() => { setFollow(true); toEnd() }} sx={{ position: 'absolute', right: 22, bottom: 16, borderRadius: 99, fontWeight: 700, px: 1.8 }}>回到最新</Button>}
    </Box>
  )
}
