// 编辑器里的文件预览：图片、PDF、Word、Excel 表格、压缩包目录、音视频、Markdown、CSV/TSV、Jupyter 笔记本。
// 图片/PDF/Excel 没有 Monaco 模型，按字节从服务器读回来（api.ssh_read_bytes，base64），在这里渲染；Markdown 和 CSV/TSV 仍是文本文件，默认渲染并支持一键切源码编辑。
import ArrowDownwardRounded from '@mui/icons-material/ArrowDownwardRounded'
import ArrowUpwardRounded from '@mui/icons-material/ArrowUpwardRounded'
import SearchRounded from '@mui/icons-material/SearchRounded'
import { Delayed } from './delayed'
import { Box, CircularProgress, Typography } from '@mui/material'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'

import { api } from '../bridge'
import ArchiveView, { type ArcList } from './archive-view'
import ImageView from './image-view'

export type PKind = 'image' | 'pdf' | 'sheet' | 'doc' | 'arc' | 'video' | 'audio'

const IMG_MIME: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', jfif: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp',
  svg: 'image/svg+xml', ico: 'image/x-icon', avif: 'image/avif',
}
// 浏览器不认的图片，后端转成 PNG 再给
const IMG_CONV = new Set(['tif', 'tiff', 'tga', 'ppm', 'pgm', 'pbm', 'pnm', 'jp2', 'dds', 'pcx'])
const AV_MIME: Record<string, string> = { mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/mp4', webm: 'video/webm', mkv: 'video/webm', ogv: 'video/ogg', mp3: 'audio/mpeg', wav: 'audio/wav', flac: 'audio/flac', ogg: 'audio/ogg', m4a: 'audio/mp4', aac: 'audio/aac', opus: 'audio/ogg' }
const ARC_NAME = /\.(zip|jar|whl|npz|tar|tgz|tbz2|txz|tar\.(gz|bz2|xz|zst))$/i
const SHEET_EXT = new Set(['xlsx', 'xlsm', 'xlsb', 'xls', 'ods'])
const DOC_EXT = new Set(['docx', 'doc'])
const MD_EXT = new Set(['md', 'markdown', 'mdown', 'mkd'])
const CSV_EXT = new Set(['csv', 'tsv'])
const MB = 1048576
const LIMIT: Record<PKind, number> = { image: 60 * MB, pdf: 150 * MB, sheet: 40 * MB, doc: 60 * MB, arc: 0, video: 120 * MB, audio: 120 * MB }

const extOf = (p: string) => (p.split('/').pop() || '').toLowerCase().split('.').slice(1).pop() || ''
export const previewKind = (p: string): PKind | null => {
  const e = extOf(p)
  if (IMG_MIME[e] || IMG_CONV.has(e)) return 'image'
  if (AV_MIME[e]) return AV_MIME[e].startsWith('video') ? 'video' : 'audio'
  if (ARC_NAME.test(p)) return 'arc'
  if (e === 'pdf') return 'pdf'
  if (SHEET_EXT.has(e)) return 'sheet'
  if (DOC_EXT.has(e)) return 'doc'
  return null
}
export const isMarkdown = (p: string) => MD_EXT.has(extOf(p))
export const isNotebook = (p: string) => extOf(p) === 'ipynb'
export const isCsv = (p: string) => CSV_EXT.has(extOf(p))

const toBytes = (b64: string) => {
  const s = atob(b64), u = new Uint8Array(s.length)
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i)
  return u
}

export type Loaded = { arc?: ArcList; url?: string; bytes?: Uint8Array; doc?: any; wb?: any; X?: any; sheets?: string[]; size: number; w?: number; h?: number }

// 从服务器读回文件并做好渲染要用的东西（对象地址 / 解析好的工作簿）。表格库只在真打开表格时才加载。
export async function loadPreview(alias: string, path: string, kind: PKind): Promise<{ ok: true; pv: Loaded } | { ok: false; error: string; why?: string }> {
  let r: any
  if (kind === 'arc') {
    try { r = await api.ssh_arc_list(alias, path) } catch (e) { return { ok: false, error: String(e) } }
    return r?.ok ? { ok: true, pv: { arc: r, size: r.size } } : { ok: false, error: r?.error || '打不开', why: r?.why }
  }
  const conv = IMG_CONV.has(extOf(path))
  try { r = await (conv ? api.ssh_read_image : api.ssh_read_bytes)(alias, path, LIMIT[kind]) } catch (e) { return { ok: false, error: String(e) } }
  if (!r?.ok) return { ok: false, error: r?.error || '打不开', why: r?.why }
  const bytes = toBytes(r.b64)
  if (kind === 'sheet') {
    try {
      const XLSX = await import('xlsx')
      const wb = XLSX.read(bytes, { type: 'array', cellDates: true })
      return { ok: true, pv: { wb, X: XLSX, sheets: wb.SheetNames, size: bytes.length } }
    } catch (e) { return { ok: false, error: '表格解析失败：' + String(e), why: 'view' } }
  }
  if (kind === 'pdf' || kind === 'doc') return { ok: true, pv: { bytes, size: bytes.length } }
  const mime = conv ? 'image/png' : IMG_MIME[extOf(path)] || AV_MIME[extOf(path)] || 'application/octet-stream'
  return { ok: true, pv: { url: URL.createObjectURL(new Blob([bytes], { type: mime })), size: r.size || bytes.length } }
}
export const freePreview = (pv?: Loaded) => { if (pv?.url) URL.revokeObjectURL(pv.url); try { pv?.doc?.destroy() } catch { /* 已经销毁 */ } }

export const sizeText = (n: number) => (n >= MB ? (n / MB).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB')

// 滚轮/捏合缩放的系数：跟滚动量成比例。鼠标滚轮一格 deltaY≈±100（约 1.2 倍）；触控板双指捏合会连发很多个很小的 deltaY（带 ctrlKey），按同样的倍率会放大几十倍，所以小量走更灵敏但平滑的系数
export const wheelFactor = (e: { deltaY: number; deltaMode?: number }) => {
  const dy = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY
  const k = Math.abs(dy) < 40 ? 0.008 : 0.002
  return Math.exp(Math.max(-60, Math.min(60, -dy)) * k)
}
// 在元素上挂“按住 Ctrl 的滚轮/触控板捏合”缩放；必须用原生监听（React 的 onWheel 是被动的，拦不住浏览器自己的页面缩放）。不按 Ctrl 的滚轮照常滚动内容
export const useCtrlWheel = (ref: React.RefObject<HTMLElement | null>, on: (factor: number) => void) => {
  const cb = useRef(on); cb.current = on
  useEffect(() => {
    const el = ref.current; if (!el) return
    const h = (e: WheelEvent) => { if (!e.ctrlKey) return; e.preventDefault(); cb.current(wheelFactor(e)) }
    el.addEventListener('wheel', h, { passive: false })
    return () => el.removeEventListener('wheel', h)
  }, [])
}

/** 表格和文章：Ctrl+滚轮缩放 */
export function useZoom() {
  const ref = useRef<HTMLDivElement>(null)
  const [z, setZ] = useState(1)
  useCtrlWheel(ref, (k) => setZ((v) => Math.min(3, Math.max(0.5, v * k))))
  return [ref, Math.abs(z - 1) < 0.04 ? 1 : z] as const
}

// ---------------- PDF 在 pdf-view.tsx，Word (.docx/.doc) 在 doc-view.tsx（用到时才懒加载）
const PdfView = lazy(() => import('./pdf-view'))
const DocView = lazy(() => import('./doc-view'))

// ---------------- Excel：每个工作表一个标签，只渲染前面一部分行列，免得卡住 ----------------
const MAX_ROWS = 2000, MAX_COLS = 80
const colName = (i: number) => { let s = ''; for (i++; i > 0; i = Math.floor((i - 1) / 26)) s = String.fromCharCode(65 + ((i - 1) % 26)) + s; return s }
const cellText = (c: any): string => {
  if (c === undefined || c === null) return ''
  const v = c.v
  if (v === undefined || v === null) return ''
  if (c.w !== undefined) return String(c.w)                 // 表格里显示的格式化文本（日期、百分比、千分位…）
  if (v instanceof Date) return v.toISOString().slice(0, 10)
  return String(v)
}
function SheetView({ pv, onMeta }: { pv: Loaded; onMeta: (s: string) => void }) {
  const [idx, setIdx] = useState(0)
  const name = pv.sheets![idx]
  const grid = useMemo(() => {
    const ws = pv.wb.Sheets[name]
    const ref = ws?.['!ref']
    if (!ref) return { rows: [] as string[][], nr: 0, nc: 0, r0: 0, c0: 0 }
    const X = pv.X
    const rg = X.utils.decode_range(ref)
    const r0 = rg.s.r, c0 = rg.s.c, r1 = rg.e.r, c1 = rg.e.c
    const nr = Math.min(r1 + 1, MAX_ROWS + r0), nc = Math.min(c1 + 1, MAX_COLS + c0)
    const rows: string[][] = []
    for (let r = r0; r < nr; r++) {
      const line: string[] = []
      for (let c = c0; c < nc; c++) line.push(cellText(ws[X.utils.encode_cell({ r, c })]))
      rows.push(line)
    }
    return { rows, nr: r1 - r0 + 1, nc: c1 - c0 + 1, r0, c0 }
  }, [pv, name])
  useEffect(() => {
    const cut = grid.nr > MAX_ROWS || grid.nc > MAX_COLS
    onMeta(`${sizeText(pv.size)} · ${grid.nr} 行 × ${grid.nc} 列${cut ? `（只显示前 ${Math.min(grid.nr, MAX_ROWS)} 行 ${Math.min(grid.nc, MAX_COLS)} 列）` : ''}`)
  }, [grid])
  const cols = grid.rows.length ? grid.rows[0].length : 0
  const [wrap, zoom] = useZoom()
  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <Box ref={wrap} sx={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
        {grid.rows.length === 0 ? (
          <Typography sx={{ p: 3, color: 'text.disabled', fontSize: 14 }}>这个工作表是空的</Typography>
        ) : (
          <Box component="table" style={{ zoom }} sx={{ borderCollapse: 'separate', borderSpacing: 0, fontSize: 12.5, userSelect: 'text', fontFamily: 'Menlo, Monaco, Consolas, "PingFang SC", "Microsoft YaHei UI", monospace',
            '& td, & th': { border: 0, borderRight: 1, borderBottom: 1, borderColor: 'divider', px: 1, py: '3px', whiteSpace: 'pre', maxWidth: 360, overflow: 'hidden', textOverflow: 'ellipsis', height: 24 },
            '& th': { position: 'sticky', top: 0, zIndex: 2, bgcolor: 'background.default', color: 'text.secondary', fontWeight: 500, textAlign: 'center' },
            '& th.rn': { position: 'sticky', left: 0, zIndex: 1, top: 'auto', minWidth: 42 }, '& th.corner': { left: 0, zIndex: 3 } }}>
            <thead>
              <tr><th className="corner" />{Array.from({ length: cols }, (_, i) => <th key={i}>{colName(grid.c0 + i)}</th>)}</tr>
            </thead>
            <tbody>
              {grid.rows.map((row, r) => (
                <tr key={r}>
                  <th className="rn">{grid.r0 + r + 1}</th>
                  {row.map((t, c) => <td key={c} title={t.length > 40 ? t : undefined}>{t}</td>)}
                </tr>
              ))}
            </tbody>
          </Box>
        )}
      </Box>
      {pv.sheets!.length > 1 && (
        <Box sx={{ flex: '0 0 30px', display: 'flex', overflowX: 'auto', borderTop: 1, borderColor: 'divider', bgcolor: 'background.default' }}>
          {pv.sheets!.map((s, i) => (
            <Box key={s + i} onClick={() => setIdx(i)}
              sx={{ px: 1.6, display: 'flex', alignItems: 'center', fontSize: 12.5, cursor: 'pointer', whiteSpace: 'nowrap', flexShrink: 0, color: i === idx ? 'primary.main' : 'text.secondary', fontWeight: i === idx ? 600 : 400,
                bgcolor: i === idx ? 'background.paper' : 'transparent', borderTop: 2, borderTopColor: i === idx ? 'primary.main' : 'transparent', '&:hover': { color: 'text.primary' } }}>{s}</Box>
          ))}
        </Box>
      )}
    </Box>
  )
}

const CenterLoading = ({ label }: { label: string }) => (
  <Delayed>
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 1.2, userSelect: 'none' }}>
      <CircularProgress size={26} />
      <Typography sx={{ fontSize: 13.5, fontWeight: 600, color: 'text.secondary' }}>{label}</Typography>
    </Box>
  </Delayed>
)

// 音视频：能放就放；浏览器解不了的编码说一声
function MediaView({ pv, audio, onMeta }: { pv: Loaded; audio: boolean; onMeta: (s: string) => void }) {
  const [bad, setBad] = useState(false)
  useEffect(() => { onMeta(sizeText(pv.size)) }, [])
  const on = { src: pv.url, controls: true, onError: () => setBad(true), onLoadedMetadata: (e: any) => { const m = e.currentTarget, s = Math.round(m.duration || 0); onMeta([m.videoWidth ? `${m.videoWidth} × ${m.videoHeight}` : '', s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` : '', sizeText(pv.size)].filter(Boolean).join(' · ')) } }
  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', p: 2 }}>
      {bad ? <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>这种编码放不了，请下载后查看</Typography>
        : audio ? <audio {...on} style={{ width: 'min(520px, 100%)' }} /> : <video {...on} style={{ maxWidth: '100%', maxHeight: '100%', borderRadius: 8, outline: 'none' }} />}
    </Box>
  )
}

export function PreviewView({ alias, path, kind, pv, dark, onMeta }: { alias: string; path: string; kind: PKind; pv: Loaded; dark: boolean; onMeta: (s: string) => void }) {
  if (kind === 'arc') return <ArchiveView alias={alias} path={path} arc={pv.arc!} dark={dark} onMeta={onMeta} />
  if (kind === 'video' || kind === 'audio') return <MediaView pv={pv} audio={kind === 'audio'} onMeta={onMeta} />
  if (kind === 'image') return <ImageView pv={pv} dark={dark} onMeta={onMeta} />
  if (kind === 'pdf') return <Suspense fallback={<CenterLoading label="正在加载 PDF 引擎…" />}><PdfView pv={pv} dark={dark} onMeta={onMeta} /></Suspense>
  if (kind === 'doc') return <Suspense fallback={<CenterLoading label="正在加载 Word 预览引擎…" />}><DocView pv={pv} dark={dark} onMeta={onMeta} /></Suspense>
  return <SheetView pv={pv} onMeta={onMeta} />
}

// ---------------- Markdown ----------------
marked.setOptions({ gfm: true, breaks: false })
export const mdHtml = (text: string) => DOMPurify.sanitize(marked.parse(text, { async: false }) as string, { USE_PROFILES: { html: true } })
/** 渲染出来的内容里点链接：只放行网页链接，用系统浏览器打开；相对路径、锚点不处理 */
export const openLink = (e: React.MouseEvent) => {
  const a = (e.target as HTMLElement).closest('a')
  if (!a) return
  e.preventDefault()
  const href = a.getAttribute('href') || ''
  if (/^https?:\/\//i.test(href)) api.open_url(href)
}
export const mdSx = (dark: boolean) => {
  const code = dark ? '#33364a' : '#eceef2'
  return {
    lineHeight: 1.75, wordBreak: 'break-word', userSelect: 'text',
    '& h1,& h2,& h3,& h4,& h5,& h6': { fontWeight: 600, lineHeight: 1.3, mt: 3, mb: 1.4 },
    '& h1': { fontSize: '2em', pb: 0.6, borderBottom: 1, borderColor: 'divider' }, '& h2': { fontSize: '1.5em', pb: 0.5, borderBottom: 1, borderColor: 'divider' }, '& h3': { fontSize: '1.2em' },
    '& p, & ul, & ol, & blockquote, & pre, & table': { my: 1.4 }, '& ul, & ol': { pl: 3.2 }, '& li': { my: 0.3 },
    '& a': { color: 'primary.main', textDecoration: 'none', '&:hover': { textDecoration: 'underline' } },
    '& code': { fontFamily: 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", monospace', fontSize: '0.88em', bgcolor: code, px: 0.7, py: 0.15, borderRadius: 0.8 },
    '& pre': { bgcolor: code, p: 1.6, borderRadius: 1.2, overflow: 'auto', '& code': { bgcolor: 'transparent', p: 0, fontSize: '0.86em' } },
    '& blockquote': { m: 0, my: 1.4, pl: 2, borderLeft: 4, borderColor: 'divider', color: 'text.secondary' },
    '& table': { borderCollapse: 'collapse', display: 'block', overflow: 'auto', '& th, & td': { border: 1, borderColor: 'divider', px: 1.4, py: 0.6 }, '& th': { bgcolor: code } },
    '& hr': { border: 0, borderTop: 1, borderColor: 'divider', my: 3 }, '& img': { maxWidth: '100%' },
  } as const
}
/** 文章里引用的本机图片（README 里的 assets/xx.png）从服务器读回来 */
function useLocalImages(ref: React.RefObject<HTMLDivElement | null>, html: string, alias: string, path: string) {
  useEffect(() => {
    let dead = false
    const urls: string[] = []
    ref.current?.querySelectorAll('img[data-src]').forEach(async (n) => {
      const src = n.getAttribute('data-src')!, ps: string[] = []
      for (const x of (src.startsWith('/') ? src : path.replace(/[^/]*$/, '') + src).split('/')) { if (x === '..') ps.pop(); else if (x && x !== '.') ps.push(x) }
      const r = await loadPreview(alias, '/' + ps.join('/'), 'image').catch(() => null)
      if (r?.ok && r.pv.url) { urls.push(r.pv.url); if (!dead) n.setAttribute('src', r.pv.url); else URL.revokeObjectURL(r.pv.url) }
    })
    return () => { dead = true; urls.forEach((u) => URL.revokeObjectURL(u)) }
  }, [html, alias, path])
}
export function MdView({ alias, path, text, dark }: { alias: string; path: string; text: string; dark: boolean }) {
  const html = useMemo(() => {
    const d = new DOMParser().parseFromString(mdHtml(text), 'text/html')
    d.querySelectorAll('img[src]').forEach((n) => {
      const s = n.getAttribute('src')!
      if (/^([a-z][a-z\d+.-]*:|\/\/|#)/i.test(s)) return
      n.removeAttribute('src'); try { n.setAttribute('data-src', decodeURIComponent(s.split(/[?#]/)[0])) } catch { n.setAttribute('data-src', s) }
    })
    return { __html: d.body.innerHTML }
  }, [text])
  const [wrap, zoom] = useZoom()
  useLocalImages(wrap, html.__html, alias, path)
  return (
    <Box ref={wrap} style={{ fontSize: 15 * zoom }} onClick={openLink} className="md"
      sx={{ position: 'absolute', inset: 0, overflow: 'auto', px: { xs: 3, md: 6 }, py: 3, color: 'text.primary', '& > *': { maxWidth: 860, mx: 'auto' }, ...mdSx(dark) }}
      dangerouslySetInnerHTML={html} />
  )
}

// ---------------- CSV / TSV 表格渲染（RFC 4180 解析 + 自动分隔符 + 排序 + 过滤，保留源码编辑能力） ----------------
function detectDelimiter(text: string, isTsv: boolean): string {
  if (isTsv) return '\t'
  const sample = text.slice(0, 8192)
  const candidates = [',', '\t', ';'] as const
  let best = ','
  let bestScore = -1
  for (const sep of candidates) {
    let inQ = false
    const counts: number[] = []
    let cur = 0
    for (let i = 0; i < sample.length && counts.length < 15; i++) {
      const ch = sample[i]
      if (ch === '"') {
        if (inQ && sample[i + 1] === '"') i++
        else inQ = !inQ
      } else if (!inQ && ch === sep) {
        cur++
      } else if (!inQ && (ch === '\n' || ch === '\r')) {
        if (ch === '\r' && sample[i + 1] === '\n') i++
        if (cur > 0 || counts.length > 0) counts.push(cur)
        cur = 0
      }
    }
    if (cur > 0 && counts.length < 15) counts.push(cur)
    const nonZero = counts.filter((c) => c > 0)
    if (!nonZero.length) continue
    const first = nonZero[0]
    const consistent = nonZero.filter((c) => c === first).length
    // 一致列数优先，其次看出现次数（默认逗号略微加权避免文本含分号误判）
    const score = consistent * 1000 + first * 10 + (sep === ',' ? 5 : 0)
    if (score > bestScore) { bestScore = score; best = sep }
  }
  return best
}

export function parseCsv(raw: string, isTsv = false): { rows: string[][]; totalRows: number; totalCols: number; delimiter: string } {
  const text = raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw
  if (!text.trim()) return { rows: [], totalRows: 0, totalCols: 0, delimiter: isTsv ? '\t' : ',' }
  const sep = detectDelimiter(text, isTsv)
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let inQ = false
  let curCols = 0
  let totalRows = 0
  let totalCols = 0
  const len = text.length

  const pushRow = () => {
    if (row.length < MAX_COLS) row.push(cell)
    curCols++
    if (curCols > totalCols) totalCols = curCols
    totalRows++
    if (rows.length < MAX_ROWS) rows.push(row)
    row = []
    cell = ''
    curCols = 0
  }

  for (let i = 0; i < len; i++) {
    const ch = text[i]
    if (inQ) {
      if (ch === '"') {
        if (i + 1 < len && text[i + 1] === '"') { cell += '"'; i++ }
        else inQ = false
      } else {
        cell += ch
      }
    } else if (ch === '"' && cell === '') {
      inQ = true
    } else if (ch === sep) {
      if (row.length < MAX_COLS) row.push(cell)
      curCols++
      cell = ''
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && i + 1 < len && text[i + 1] === '\n') i++
      pushRow()
    } else {
      cell += ch
    }
  }
  if (cell !== '' || row.length > 0) pushRow()
  // 去掉末尾空行
  while (rows.length > 0 && rows[rows.length - 1].length === 1 && rows[rows.length - 1][0] === '') {
    rows.pop()
    totalRows = Math.max(rows.length, totalRows - 1)
  }
  const colW = Math.min(MAX_COLS, Math.max(0, ...rows.map((r) => r.length)))
  for (const r of rows) {
    while (r.length < colW) r.push('')
  }
  return { rows, totalRows, totalCols: Math.max(totalCols, colW), delimiter: sep }
}

const NUM_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/
const parseNum = (s: string): number | null => {
  const t = s.trim()
  if (!t) return null
  const cleaned = t.replace(/,/g, '').replace(/%$/, '')
  if (!NUM_RE.test(cleaned)) return null
  const n = Number(cleaned)
  return Number.isFinite(n) ? n : null
}

export function CsvView({ text, path, dark, onMeta }: { text: string; path: string; dark: boolean; onMeta?: (s: string) => void }) {
  const isTsv = extOf(path) === 'tsv'
  const parsed = useMemo(() => parseCsv(text, isTsv), [text, isTsv])
  const [hasHeader, setHasHeader] = useState(true)
  const [wrap, zoom] = useZoom()
  const [filter, setFilter] = useState('')
  const [sort, setSort] = useState<{ col: number; dir: 'asc' | 'desc' } | null>(null)

  useEffect(() => { setSort(null); setFilter('') }, [path])

  const useHeader = hasHeader && parsed.rows.length > 1
  const headers = useMemo(() => {
    const colW = parsed.rows[0]?.length || 0
    if (useHeader) return parsed.rows[0]
    return Array.from({ length: colW }, (_, i) => colName(i))
  }, [parsed.rows, useHeader])

  const bodyRows = useMemo(() => {
    const src = useHeader ? parsed.rows.slice(1) : parsed.rows
    const indexed = src.map((cells, i) => ({ idx: useHeader ? i + 2 : i + 1, cells }))
    const kw = filter.trim().toLowerCase()
    const filtered = kw ? indexed.filter((r) => r.cells.some((c) => c.toLowerCase().includes(kw))) : indexed
    if (!sort) return filtered
    const { col, dir } = sort
    const mul = dir === 'asc' ? 1 : -1
    return [...filtered].sort((a, b) => {
      const sa = a.cells[col] ?? '', sb = b.cells[col] ?? ''
      if (sa === sb) return a.idx - b.idx
      if (!sa) return 1
      if (!sb) return -1
      const na = parseNum(sa), nb = parseNum(sb)
      if (na !== null && nb !== null) return (na - nb) * mul || (a.idx - b.idx)
      return sa.localeCompare(sb, undefined, { numeric: true, sensitivity: 'base' }) * mul
    })
  }, [parsed.rows, useHeader, filter, sort])

  // 判断哪些列主要是数值列（自动右对齐，阅读科研指标表更清晰）
  const numCols = useMemo(() => {
    const src = useHeader ? parsed.rows.slice(1, 61) : parsed.rows.slice(0, 60)
    const colW = headers.length
    const out = new Array<boolean>(colW).fill(false)
    for (let c = 0; c < colW; c++) {
      let nonEmpty = 0, numCnt = 0
      for (const r of src) {
        const v = (r[c] || '').trim()
        if (!v) continue
        nonEmpty++
        if (parseNum(v) !== null) numCnt++
      }
      out[c] = nonEmpty > 0 && numCnt / nonEmpty >= 0.8
    }
    return out
  }, [parsed.rows, useHeader, headers.length])

  useEffect(() => {
    if (!onMeta) return
    const cut = parsed.totalRows > MAX_ROWS || parsed.totalCols > MAX_COLS
    const sepLabel = parsed.delimiter === '\t' ? 'TSV' : parsed.delimiter === ';' ? '分号分隔' : 'CSV'
    onMeta(`${sepLabel} · ${parsed.totalRows} 行 × ${parsed.totalCols} 列${cut ? `（只显示前 ${Math.min(parsed.totalRows, MAX_ROWS)} 行 ${Math.min(parsed.totalCols, MAX_COLS)} 列）` : ''}`)
  }, [parsed, onMeta])

  const onHeaderClick = (col: number) => {
    setSort((prev) => {
      if (!prev || prev.col !== col) return { col, dir: 'asc' }
      if (prev.dir === 'asc') return { col, dir: 'desc' }
      return null
    })
  }

  return (
    <Box sx={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column' }}>
      <Box sx={{ flex: '0 0 32px', display: 'flex', alignItems: 'center', gap: 1, px: 1.2, borderBottom: 1, borderColor: 'divider', bgcolor: 'background.default', fontSize: 12 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, px: 0.8, height: 22, borderRadius: 1, border: 1, borderColor: 'divider', bgcolor: 'background.paper', flex: '0 1 240px', minWidth: 110 }}>
          <SearchRounded sx={{ fontSize: 14, color: 'text.disabled', flexShrink: 0 }} />
          <Box component="input" value={filter} onChange={(e: any) => setFilter(e.target.value)} placeholder="筛选单元格内容…"
            sx={{ border: 0, outline: 'none', bgcolor: 'transparent', color: 'text.primary', fontSize: 12, width: '100%', fontFamily: 'inherit', '&::placeholder': { color: 'text.disabled' } }} />
        </Box>
        {parsed.rows.length > 1 && (
          <Box component="label" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4, cursor: 'pointer', color: 'text.secondary', userSelect: 'none', whiteSpace: 'nowrap' }}>
            <input type="checkbox" checked={hasHeader} onChange={(e) => setHasHeader(e.target.checked)} style={{ margin: 0, cursor: 'pointer' }} />
            首行表头
          </Box>
        )}
        <Box sx={{ flex: 1 }} />
        <Typography sx={{ fontSize: 11.5, color: 'text.secondary', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
          {filter.trim() ? `匹配 ${bodyRows.length} / ${useHeader ? Math.max(0, parsed.rows.length - 1) : parsed.rows.length} 行` : `${parsed.totalRows} 行 × ${parsed.totalCols} 列`}
        </Typography>
      </Box>
      <Box ref={wrap} sx={{ flex: 1, minHeight: 0, overflow: 'auto' }}>
        {parsed.rows.length === 0 ? (
          <Typography sx={{ p: 3, color: 'text.disabled', fontSize: 14 }}>这个表格是空的</Typography>
        ) : (
          <Box component="table" style={{ zoom }} sx={{
            borderCollapse: 'separate', borderSpacing: 0, fontSize: 12.5, userSelect: 'text',
            fontFamily: 'Menlo, Monaco, "SF Mono", Consolas, "PingFang SC", "Microsoft YaHei UI", monospace',
            fontVariantNumeric: 'tabular-nums',
            '& td, & th': { border: 0, borderRight: 1, borderBottom: 1, borderColor: 'divider', px: 1, py: '3px', whiteSpace: 'pre', maxWidth: 380, overflow: 'hidden', textOverflow: 'ellipsis', height: 25 },
            '& thead th': { position: 'sticky', top: 0, zIndex: 2, bgcolor: 'background.default', color: 'text.primary', fontWeight: 600, textAlign: 'left', userSelect: 'none' },
            '& thead th.sortable': { cursor: 'pointer', '&:hover': { bgcolor: dark ? 'rgba(255,255,255,.08)' : 'rgba(0,0,0,.05)' } },
            '& th.rn': { position: 'sticky', left: 0, zIndex: 1, top: 'auto', minWidth: 42, bgcolor: 'background.default', color: 'text.secondary', fontWeight: 500, textAlign: 'center', userSelect: 'none' },
            '& thead th.corner': { left: 0, zIndex: 3, textAlign: 'center', color: 'text.secondary', fontWeight: 500 },
            '& tbody tr:nth-of-type(even) td': { bgcolor: dark ? 'rgba(255,255,255,.025)' : 'rgba(0,0,0,.018)' },
            '& tbody tr:hover td': { bgcolor: dark ? 'rgba(255,255,255,.07)' : 'rgba(25,118,210,.06)' },
          }}>
            <thead>
              <tr>
                <th className="corner">#</th>
                {headers.map((h, c) => (
                  <th key={c} className="sortable" onClick={() => onHeaderClick(c)} title={`点击按「${h || colName(c)}」排序`}>
                    <Box sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.4, maxWidth: '100%' }}>
                      <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{h || colName(c)}</Box>
                      {sort?.col === c && (sort.dir === 'asc'
                        ? <ArrowUpwardRounded sx={{ fontSize: 13, color: 'primary.main', flexShrink: 0 }} />
                        : <ArrowDownwardRounded sx={{ fontSize: 13, color: 'primary.main', flexShrink: 0 }} />)}
                    </Box>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {bodyRows.map((row) => (
                <tr key={row.idx}>
                  <th className="rn">{row.idx}</th>
                  {row.cells.map((t, c) => (
                    <td key={c} title={t.length > 36 || t.includes('\n') ? t : undefined} style={{ textAlign: numCols[c] ? 'right' : 'left' }}>
                      {t.includes('\n') ? t.replace(/\r?\n/g, ' ↵ ') : t}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </Box>
        )}
      </Box>
    </Box>
  )
}
