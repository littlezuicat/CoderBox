// 快速跳转（Ctrl+K / Ctrl+P）：输几个字就能切主机、开文件、开终端、去别的页面。
import DesktopWindowsOutlined from '@mui/icons-material/DesktopWindowsOutlined'
import DnsOutlined from '@mui/icons-material/DnsOutlined'
import SearchRounded from '@mui/icons-material/SearchRounded'
import TerminalOutlined from '@mui/icons-material/TerminalOutlined'
import { Box, Dialog, InputBase, LinearProgress, Typography, useTheme } from '@mui/material'
import { useDeferredValue, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { api, emitLocal } from '../bridge'
import FileIcon from '../ide/file-icon'
import { matchFiles, score } from '../ide/fuzzy'
import { type Goto, joinPath, WS } from '../ide/workspace'
import VsCodeIcon from './vscode-icon'

type Item = { key: string; icon: ReactNode; label: string; sub?: string; ok?: boolean; run: () => void; rank: number }
type HostRow = { alias: string; remark?: string; ok: boolean }
const FILES_TTL = 120_000
const fileCache = new Map<string, { t: number; files: string[] }>()       // 主机+目录 → 文件清单，两分钟内不重复拉

export function QuickOpen({ pages, onPage }: { pages: { key: string; label: string; icon: ReactNode }[]; onPage: (key: string) => void }) {
  const dark = useTheme().palette.mode === 'dark'
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const dq = useDeferredValue(q)
  const [at, setAt] = useState(0)
  const [hosts, setHosts] = useState<HostRow[]>([])
  const [files, setFiles] = useState<{ host: string; root: string; list: string[]; busy: boolean }>({ host: '', root: '', list: [], busy: false })
  const list = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || (e.code !== 'KeyK' && e.code !== 'KeyP')) return
      const el = e.target as HTMLElement | null
      // 终端和远程桌面里的按键属于对面；编辑器和文件树把 Ctrl+K 当组合键前缀（它们已经 preventDefault），那里用 Ctrl+P
      if (el?.closest?.('.xterm') || document.documentElement.dataset.rdFs || el?.closest?.('[data-rdesk]')) return
      if (e.defaultPrevented) return
      e.preventDefault(); setOpen((v) => !v)
    }
    const show = () => setOpen(true)
    window.addEventListener('keydown', h); window.addEventListener('mj-quick-open', show)
    return () => { window.removeEventListener('keydown', h); window.removeEventListener('mj-quick-open', show) }
  }, [])

  useEffect(() => {
    if (!open) return
    setQ(''); setAt(0)
    let alive = true
    api.ssh_hosts().then((r: any) => { if (alive && r?.ok) setHosts(r.hosts.filter((h: any) => !h.self_host).map((h: any) => ({ alias: h.alias, remark: h.remark, ok: !!r.status?.[h.alias]?.ok }))) }).catch(() => {})
    const host = WS.host, root = WS.roots[host] || '', k = host + '\u0000' + root, c = fileCache.get(k)
    setFiles({ host, root, list: c?.files || [], busy: !!root && !c })
    if (root && (!c || Date.now() - c.t > FILES_TTL)) {
      api.ssh_search_files(host, root).then((r: any) => {
        if (r?.ok) { fileCache.set(k, { t: Date.now(), files: r.files }); if (fileCache.size > 12) fileCache.delete(fileCache.keys().next().value as string) }
        if (alive) setFiles({ host, root, list: r?.ok ? r.files : [], busy: false })
      }).catch(() => { if (alive) setFiles((f) => ({ ...f, busy: false })) })
    }
    return () => { alive = false }
  }, [open])

  const items = useMemo<Item[]>(() => {
    if (!open) return []
    const s = dq.toLowerCase().replace(/\s+/g, ''), out: Item[] = []
    const goto = (g: Goto) => { onPage('ssh'); emitLocal('ssh:goto', g) }
    const add = (text: string, base: number, it: Omit<Item, 'rank'>) => { const v = score(text, s); if (v >= 0) out.push({ ...it, rank: v + base }) }
    for (const h of hosts) {
      const name = h.remark || h.alias, txt = h.remark ? `${h.remark} ${h.alias}` : h.alias, up = h.ok ? 80 : 0
      add(txt, 100 + up, { key: 'h:' + h.alias, icon: <DnsOutlined fontSize="small" />, label: name, sub: h.remark ? h.alias : '', ok: h.ok, run: () => goto({ alias: h.alias }) })
      if (!s) continue
      add(`${txt} 终端 terminal`, up, { key: 't:' + h.alias, icon: <TerminalOutlined fontSize="small" />, label: `${name}：新开终端`, run: () => goto({ alias: h.alias, term: true }) })
      add(`${txt} 远程桌面 desktop`, up - 1, { key: 'd:' + h.alias, icon: <DesktopWindowsOutlined fontSize="small" />, label: `${name}：远程桌面`, run: () => goto({ alias: h.alias, desktop: true }) })
      add(`${txt} vscode`, up - 2, { key: 'v:' + h.alias, icon: <VsCodeIcon />, label: `${name}：在 VSCode 打开`, run: () => goto({ alias: h.alias, vscode: true }) })
    }
    for (const p of pages) add(p.label, 60, { key: 'p:' + p.key, icon: p.icon, label: p.label, run: () => onPage(p.key) })
    if (s) matchFiles(files.list, s, 60).forEach((f) => {
      const name = f.split('/').pop() || f
      out.push({ key: 'f:' + f, icon: <FileIcon name={name} dark={dark} size={19} />, label: name, sub: f.slice(0, -name.length - 1), rank: score(f, s), run: () => goto({ alias: files.host, path: joinPath(files.root, f) }) })
    })
    return out.sort((a, b) => b.rank - a.rank).slice(0, 60)
  }, [open, dq, hosts, files, pages, dark])
  useEffect(() => { setAt(0) }, [dq])
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }) }, [at])
  const pick = (it?: Item) => { if (!it) return; setOpen(false); it.run() }

  return (
    <Dialog open={open} onClose={() => setOpen(false)} maxWidth={false} aria-label="快速跳转"
      sx={{ '& .MuiDialog-container': { alignItems: 'flex-start' } }} PaperProps={{ sx: { width: 560, maxWidth: 'calc(100vw - 40px)', mt: '11vh', borderRadius: 3, overflow: 'hidden' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2, height: 50, borderBottom: 1, borderColor: 'divider' }}>
        <SearchRounded sx={{ color: 'text.secondary', fontSize: 20 }} />
        <InputBase autoFocus fullWidth value={q} spellCheck={false} placeholder={files.root ? `主机、页面，或 ${files.host} 上的文件` : '主机或页面'}
          inputProps={{ role: 'combobox', 'aria-expanded': true, 'aria-controls': 'mj-quick-list', 'aria-label': '快速跳转' }} onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return
            if (e.key === 'ArrowDown') { e.preventDefault(); setAt((i) => Math.min(items.length - 1, i + 1)) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setAt((i) => Math.max(0, i - 1)) }
            else if (e.key === 'Enter') { e.preventDefault(); pick(items[at]) }
          }} sx={{ fontSize: 15 }} />
      </Box>
      <Box sx={{ height: 2 }}>{files.busy && <LinearProgress sx={{ height: 2 }} />}</Box>
      <Box ref={list} id="mj-quick-list" role="listbox" sx={{ maxHeight: '52vh', overflow: 'auto', p: 0.6 }}>
        {items.map((it, i) => (
          <Box key={it.key} role="option" aria-selected={i === at} onMouseMove={() => { if (at !== i) setAt(i) }} onClick={() => pick(it)}
            sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 1.2, height: 38, borderRadius: 2, cursor: 'pointer', fontSize: 14, whiteSpace: 'nowrap', bgcolor: i === at ? 'action.selected' : 'transparent', '& svg': { flexShrink: 0 } }}>
            <Box sx={{ width: 22, display: 'flex', justifyContent: 'center', color: 'text.secondary' }}>{it.icon}</Box>
            <Box component="span" sx={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis' }}>{it.label}</Box>
            <Box component="span" sx={{ color: 'text.secondary', fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', minWidth: 0, flex: 1 }}>{it.sub}</Box>
            {it.ok !== undefined && <Box component="span" role="img" aria-label={it.ok ? '已连接' : '未连接'} title={it.ok ? '已连接' : '未连接'} sx={{ width: 8, height: 8, borderRadius: '50%', flexShrink: 0, bgcolor: it.ok ? 'success.main' : 'text.disabled', opacity: it.ok ? 1 : 0.55 }} />}
          </Box>
        ))}
        {!items.length && <Typography sx={{ py: 3, textAlign: 'center', color: 'text.secondary', fontSize: 13.5 }}>{files.busy ? '正在读取文件清单…' : '没有找到'}</Typography>}
      </Box>
    </Dialog>
  )
}
