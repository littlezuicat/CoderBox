// 远程搜索：按内容（服务器上有 ripgrep 就用它，否则 find + grep）或按文件名。搜索在服务器上跑，只把结果传回来。
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import { alpha, Box, IconButton, InputBase, LinearProgress, Tooltip, Typography } from '@mui/material'
import { useEffect, useMemo, useRef, useState } from 'react'

import { api } from '../bridge'
import { Segment } from '../components/common'
import FileIcon from './file-icon'
import { matchFiles } from './fuzzy'
import { joinPath, WS } from './workspace'

type Hit = { path: string; line: number; text: string }
type Res = { hits?: Hit[]; files?: string[]; more?: boolean; partial?: boolean; error?: string; q: string }
const PER_FILE = 30          // 一个文件最多先列这么多条，其余点文件名展开看

// 命中的位置：普通搜索自己找；正则和后端用的引擎可能有差别，编不了就不高亮
const matcher = (q: string, o: { regex: boolean; cs: boolean; word: boolean }) => {
  try { return new RegExp((o.word ? '\\b' : '') + '(?:' + (o.regex ? q : q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) + ')' + (o.word ? '\\b' : ''), o.cs ? '' : 'i') } catch { return null }
}

export default function SearchPanel({ alias, dark, focusKey, onOpen, onClose }: { alias: string; dark: boolean; focusKey: number; onOpen: (path: string, line?: number, col?: number, len?: number) => void; onClose: () => void }) {
  const root = WS.roots[alias] || ''
  const [mode, setMode] = useState<'text' | 'file'>('text')
  const [q, setQ] = useState('')
  const [regex, setRegex] = useState(false)
  const [cs, setCs] = useState(false)
  const [word, setWord] = useState(false)
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState<Res | null>(null)
  const [shut, setShut] = useState<Set<string>>(new Set())
  const [full, setFull] = useState<Set<string>>(new Set())
  const input = useRef<HTMLInputElement>(null)
  const names = useRef<{ root: string; get: Promise<any> } | null>(null)      // 文件名清单只拉一次（没拉完接着打字也不重拉），之后在本机过滤
  const seq = useRef(0)
  useEffect(() => { input.current?.focus(); input.current?.select() }, [focusKey])

  const go = async () => {
    const s = q.trim(), id = ++seq.current
    if (!root || s.length < (mode === 'text' ? 2 : 1)) { setRes(null); setBusy(false); return }
    setBusy(true)
    let r: Res
    try {
      if (mode === 'file') {
        if (names.current?.root !== root) {
          names.current = { root, get: api.ssh_search_files(alias, root) }
        }
        const it = names.current!
        const x: any = await it.get.catch((e: any) => ({ error: String(e?.message || e) }))
        if (!x?.ok) { if (names.current === it) names.current = null; throw new Error(x?.error || '搜索失败') }
        r = { q: s, files: matchFiles(x.files, s, 300), more: !!x.limitHit, partial: !!x.partial }
      } else {
        const x: any = await api.ssh_search_text(alias, root, q, regex, cs, word)
        if (!x?.ok) throw new Error(x?.error || '搜索失败')
        r = { q, hits: x.matches, more: !!x.limitHit, partial: !!x.partial }
      }
    } catch (e: any) { r = { q: s, error: String(e?.message || e) } }
    if (id !== seq.current) return                       // 又改了关键词：这次的结果不要了
    setRes(r); setBusy(false); setShut(new Set()); setFull(new Set())
  }
  // 停手 0.4 秒自动搜；Enter 立刻搜
  useEffect(() => { const t = setTimeout(go, mode === 'file' && names.current ? 60 : 400); return () => clearTimeout(t) }, [q, regex, cs, word, mode, root])

  const groups = useMemo(() => {
    const m = new Map<string, Hit[]>()
    for (const h of res?.hits || []) { const l = m.get(h.path); if (l) l.push(h); else m.set(h.path, [h]) }
    return [...m]
  }, [res])
  const rx = useMemo(() => (res?.hits ? matcher(res.q, { regex, cs, word }) : null), [res])
  const locate = (h: Hit) => { const m = rx?.exec(h.text); return m && m[0] ? { at: m.index, len: m[0].length } : null }
  const line = (h: Hit) => {
    const m = locate(h)
    if (!m) return h.text.trim().slice(0, 200)
    const from = Math.max(h.text.length - h.text.trimStart().length, m.at - 24)
    return <>{from > 0 && h.text.slice(0, from).trim() ? '…' : ''}{h.text.slice(from, m.at)}<Box component="mark" sx={{ color: 'inherit', borderRadius: 0.5, bgcolor: (t) => alpha(t.palette.warning.main, 0.35) }}>{h.text.slice(m.at, m.at + m.len)}</Box>{h.text.slice(m.at + m.len, m.at + m.len + 160)}</>
  }
  const flip = (set: typeof setShut) => (p: string) => set((s) => { const n = new Set(s); n.has(p) ? n.delete(p) : n.add(p); return n })
  const toggles: [string, string, boolean, (v: boolean) => void][] = [['Aa', '区分大小写', cs, setCs], ['ab', '全词匹配', word, setWord], ['.*', '正则表达式', regex, setRegex]]
  const row = { display: 'flex', alignItems: 'center', gap: 0.5, height: 23, mx: 0.5, px: 0.6, borderRadius: '5px', cursor: 'pointer', fontSize: 12.5, whiteSpace: 'nowrap', '&:hover': { bgcolor: 'action.hover' } } as const
  const count = res?.hits ? `${res.hits.length}${res.more ? '+' : ''} 处，${groups.length} 个文件${res.partial ? '（文件夹太大，没搜完）' : ''}` : res?.files ? `${res.files.length} 个文件${res.partial ? '（文件夹太大，没搜完）' : res.more ? '（文件太多，只搜了前 3 万个）' : ''}` : ''

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }} onKeyDown={(e) => { if (e.key === 'Escape') onClose() }}>
      <Box sx={{ display: 'flex', alignItems: 'center', px: 0.6, height: 32, flexShrink: 0 }}>
        <Typography sx={{ fontSize: 12, fontWeight: 700, pl: 0.75, letterSpacing: 0.3, color: 'text.secondary', flex: 1 }}>搜索</Typography>
        <Tooltip title="回到文件（Esc）"><IconButton size="small" aria-label="关闭搜索" onClick={onClose}><CloseRounded sx={{ fontSize: 16 }} /></IconButton></Tooltip>
      </Box>
      <Box sx={{ px: 1, pb: 0.8, display: 'flex', flexDirection: 'column', gap: 0.8, flexShrink: 0 }}>
        <Segment value={mode === 'text' ? 0 : 1} options={['内容', '文件名']} fullWidth onChange={(i) => { setMode(i ? 'file' : 'text'); setRes(null) }} />
        <Box sx={{ display: 'flex', alignItems: 'center', border: 1, borderColor: 'divider', borderRadius: 1.5, pl: 1, pr: 0.4, height: 30, '&:focus-within': { borderColor: 'primary.main' } }}>
          <InputBase inputRef={input} value={q} spellCheck={false} placeholder={mode === 'text' ? '搜索文件内容' : '搜索文件名'} inputProps={{ 'aria-label': '搜索关键词' }}
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void go() }} sx={{ flex: 1, minWidth: 0, fontSize: 13 }} />
          {mode === 'text' && toggles.map(([t, tip, on, set]) => (
            <Tooltip key={t} title={tip}><Box component="button" type="button" aria-label={tip} aria-pressed={on} onClick={() => set(!on)}
              sx={{ border: 0, cursor: 'pointer', width: 22, height: 22, borderRadius: 1, fontSize: 11.5, fontFamily: 'Consolas, monospace', textDecoration: t === 'ab' ? 'underline' : 'none', color: on ? 'primary.main' : 'text.secondary',
                bgcolor: (th) => (on ? alpha(th.palette.primary.main, 0.16) : 'transparent'), '&:hover': { bgcolor: 'action.hover' } }}>{t}</Box></Tooltip>
          ))}
        </Box>
      </Box>
      <Box sx={{ height: 2, flexShrink: 0 }}>{busy && <LinearProgress sx={{ height: 2 }} />}</Box>
      <Box sx={{ flex: 1, minHeight: 0, overflow: 'auto', pb: 1 }}>
        {res && !res.error && <Typography sx={{ px: 1.4, py: 0.4, fontSize: 11.5, color: 'text.secondary' }}>{(res.hits || res.files)?.length ? count : res.partial ? '没有找到（文件夹太大，没搜完）' : '没有找到'}</Typography>}
        {res?.error && <Typography sx={{ px: 1.4, py: 0.6, fontSize: 12.5, color: 'error.main' }}>{res.error}</Typography>}
        {(res?.files || []).map((p) => { const i = p.lastIndexOf('/'); return (
          <Box key={p} title={p} onClick={() => onOpen(joinPath(root, p))} sx={row}>
            <FileIcon name={p.slice(i + 1)} dark={dark} size={18} mr={0.3} />{p.slice(i + 1)}
            <Box component="span" sx={{ color: 'text.secondary', fontSize: 11.5, overflow: 'hidden', textOverflow: 'ellipsis' }}>{i > 0 ? p.slice(0, i) : ''}</Box>
          </Box>) })}
        {groups.map(([p, hs]) => { const i = p.lastIndexOf('/'), all = full.has(p); return (
          <Box key={p}>
            <Box title={p} onClick={() => flip(setShut)(p)} sx={{ ...row, fontWeight: 600 }}>
              <ChevronRightRounded sx={{ fontSize: 15, flexShrink: 0, transform: shut.has(p) ? 'none' : 'rotate(90deg)' }} />
              <FileIcon name={p.slice(i + 1)} dark={dark} size={18} mr={0.2} />{p.slice(i + 1)}
              <Box component="span" sx={{ color: 'text.secondary', fontSize: 11.5, fontWeight: 400, flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{i > 0 ? p.slice(0, i) : ''}</Box>
              <Box component="span" sx={{ px: 0.7, borderRadius: 9, bgcolor: 'action.selected', fontSize: 11, lineHeight: '16px', fontWeight: 600 }}>{hs.length}</Box>
            </Box>
            {!shut.has(p) && (all ? hs : hs.slice(0, PER_FILE)).map((h) => (
              <Box key={h.line} title={`第 ${h.line} 行`} onClick={() => { const m = locate(h); onOpen(joinPath(root, p), h.line, (m?.at ?? 0) + 1, m?.len) }}
                sx={{ ...row, pl: 3.4, display: 'block', lineHeight: '23px', overflow: 'hidden', textOverflow: 'ellipsis', color: 'text.secondary', fontFamily: 'Consolas, monospace', fontSize: 12 }}>{line(h)}</Box>
            ))}
            {!shut.has(p) && !all && hs.length > PER_FILE && <Box onClick={() => flip(setFull)(p)} sx={{ ...row, pl: 3.4, color: 'primary.main' }}>还有 {hs.length - PER_FILE} 处</Box>}
          </Box>) })}
      </Box>
    </Box>
  )
}
