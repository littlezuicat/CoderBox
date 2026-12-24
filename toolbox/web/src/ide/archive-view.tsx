// 压缩包：不解压，看里面有什么。文件夹可以展开；右上角一键解压
import ChevronRightRounded from '@mui/icons-material/ChevronRightRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import UnarchiveOutlined from '@mui/icons-material/UnarchiveOutlined'
import VisibilityOutlined from '@mui/icons-material/VisibilityOutlined'
import { Box, Button, InputBase } from '@mui/material'
import { useEffect, useMemo, useState } from 'react'

import { emitLocal } from '../bridge'
import { ARC } from './explorer'
import FileIcon, { FolderGlyph } from './file-icon'

export type ArcList = { items: [string, number, boolean][]; count: number; total: number; more: boolean; size: number }
type Node = { name: string; path: string; dir: boolean; size: number; kids: Map<string, Node> }
const text = (n: number) => (n >= 1073741824 ? (n / 1073741824).toFixed(2) + ' GB' : n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : n >= 1024 ? Math.round(n / 1024) + ' KB' : n + ' B')

function build(items: ArcList['items']) {
  const root: Node = { name: '', path: '', dir: true, size: 0, kids: new Map() }
  for (const [name, size, dir] of items) {
    const ps = name.split('/').filter(Boolean)
    let at = root; at.size += size
    ps.forEach((p, i) => {
      let n = at.kids.get(p)
      if (!n) { n = { name: p, path: at.path + '/' + p, dir: i < ps.length - 1 || dir, size: 0, kids: new Map() }; at.kids.set(p, n) }
      n.size += size; at = n
    })
  }
  return root
}
const sorted = (n: Node) => [...n.kids.values()].sort((a, b) => Number(b.dir) - Number(a.dir) || a.name.localeCompare(b.name, undefined, { numeric: true }))

export default function ArchiveView({ alias, path, arc, dark, onMeta }: { alias: string; path: string; arc: ArcList; dark: boolean; onMeta: (s: string) => void }) {
  const root = useMemo(() => build(arc.items), [arc])
  // 外面只套了一层文件夹的，直接展开到有内容的地方
  const [open, setOpen] = useState<Set<string>>(() => { const s = new Set<string>(); let n = root; while (n.kids.size === 1) { n = [...n.kids.values()][0]; if (!n.dir) break; s.add(n.path) } return s })
  const [q, setQ] = useState('')
  useEffect(() => { onMeta(`${arc.more ? '前 ' : ''}${arc.count} 个文件 · 解压后 ${text(arc.total)} · ${text(arc.size)}`) }, [arc])
  const rows = useMemo(() => {
    const out: { n: Node; depth: number; label: string }[] = [], kw = q.trim().toLowerCase()
    if (kw) { for (const [name, size, dir] of arc.items) if (!dir && name.toLowerCase().includes(kw)) out.push({ n: { name: name.split('/').pop()!, path: name, dir, size, kids: new Map() }, depth: 0, label: name }); return out }
    const walk = (at: Node, depth: number) => { for (const n of sorted(at)) { out.push({ n, depth, label: n.name }); if (n.dir && open.has(n.path)) walk(n, depth + 1) } }
    walk(root, 0)
    return out
  }, [root, open, q])
  const flip = (p: string) => setOpen((s) => { const n = new Set(s); n.has(p) ? n.delete(p) : n.add(p); return n })
  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ flex: '0 0 40px', display: 'flex', alignItems: 'center', gap: 1, px: 1.2, borderBottom: 1, borderColor: 'divider' }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.6, px: 1, height: 26, borderRadius: 1.5, bgcolor: 'action.hover', flex: '0 1 240px', minWidth: 90 }}>
          <SearchRounded sx={{ fontSize: 15, color: 'text.disabled' }} /><InputBase value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索文件名" sx={{ fontSize: 12.5, flex: 1 }} />
        </Box>
        <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.45, px: 0.9, height: 22, borderRadius: 99, bgcolor: 'action.hover', color: 'text.secondary', fontSize: 11.5, fontWeight: 500, flexShrink: 0, userSelect: 'none' }}>
          <VisibilityOutlined sx={{ fontSize: 13 }} />只读视图
        </Box>
        <Box sx={{ flex: 1 }} />
        {ARC.test(path) && <Button size="small" startIcon={<UnarchiveOutlined />} onClick={() => emitLocal('ide:file', { alias, path, act: 'extract' })} sx={{ borderRadius: 2 }}>解压</Button>}
      </Box>
      <Box sx={{ flex: 1, minHeight: 0, overflow: 'auto', py: 0.6 }}>
        {rows.map(({ n, depth, label }) => (
          <Box key={n.path} onClick={() => n.dir && flip(n.path)} title={label}
            sx={{ display: 'flex', alignItems: 'center', height: 26, mx: 0.8, pl: `${4 + depth * 14}px`, pr: 1.2, borderRadius: 1.2, fontSize: 13, cursor: n.dir ? 'pointer' : 'default', contentVisibility: 'auto', containIntrinsicHeight: 26, '&:hover': { bgcolor: 'action.hover' } }}>
            <Box sx={{ width: 18, display: 'flex', flexShrink: 0 }}>{n.dir && <ChevronRightRounded sx={{ fontSize: 17, color: 'text.secondary', transition: 'transform .16s ease', transform: open.has(n.path) ? 'rotate(90deg)' : 'none' }} />}</Box>
            {n.dir ? <FolderGlyph size={20} mr={0.6} /> : <FileIcon name={n.name} dark={dark} size={20} mr={0.6} />}
            <Box component="span" sx={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{label}</Box>
            <Box component="span" sx={{ pl: 2, flexShrink: 0, fontSize: 12, color: 'text.secondary', fontVariantNumeric: 'tabular-nums' }}>{text(n.size)}</Box>
          </Box>
        ))}
        {!rows.length && <Box sx={{ p: 3, textAlign: 'center', fontSize: 13, color: 'text.secondary' }}>{q ? '没有找到' : '里面是空的'}</Box>}
      </Box>
    </Box>
  )
}
