// PDF 划词修复：默认直接修复原文件（左侧中间单框 + 原地刷新打勾动画），也可关闭开关改为另存新文件（上下输入/输出双框）。
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import FileCopyOutlined from '@mui/icons-material/FileCopyOutlined'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import LockOutlined from '@mui/icons-material/LockOutlined'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import PublishedWithChangesOutlined from '@mui/icons-material/PublishedWithChangesOutlined'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import SettingsOutlined from '@mui/icons-material/SettingsOutlined'
import StopRounded from '@mui/icons-material/StopRounded'
import { alpha, Box, Button, Chip, IconButton, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { keyframes } from '@mui/material/styles'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { InfoTip, pageGrid, rounded, Row, StateChip, useDropHighlight } from '../components/common'
import { EnhancedCard } from '../components/enhanced-card'
import { FlowArrow, InputBox, OutFile, OutputBox } from '../components/flow'
import { human, useEvent, useSetting } from '../hooks'

type SkipReason = 'already_fixed' | 'no_text' | 'unsupported_fonts'

type PdfItem = {
  path: string
  output?: string
  name: string
  size: number
  pages: number | null
  state: 'idle' | 'wait' | 'run' | 'done' | 'skip' | 'err' | 'cancel'
  skipReason?: SkipReason
  locked?: boolean
  fallbackCopy?: boolean
  progress: number | null
  meta: string
  warning?: string
  animNonce: number        // 原地修复完成时递增，触发原地刷新打勾动画
}

type OutRec = { key: string; path: string; name: string; meta: string }

const base = (p: string) => p.split(/[\\/]/).pop() || p

// ---- 原地修复完成动画（只在原文件位置发生，强化“直接修好原文件”的直觉） ----
const pdfOrbit = keyframes`
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
`
const pdfIconFlip = keyframes`
  0%   { transform: perspective(260px) rotateY(0deg) scale(1); }
  45%  { transform: perspective(260px) rotateY(180deg) scale(1.14); }
  78%  { transform: perspective(260px) rotateY(360deg) scale(1.04); }
  100% { transform: perspective(260px) rotateY(360deg) scale(1); }
`
const pdfRipple = keyframes`
  0%   { transform: scale(0.9); opacity: 0.72; }
  100% { transform: scale(1.52); opacity: 0; }
`
const pdfArcDraw = keyframes`
  from { stroke-dashoffset: 62; opacity: 0.2; }
  to   { stroke-dashoffset: 0; opacity: 1; }
`
const pdfCheckDraw = keyframes`
  from { stroke-dashoffset: 24; }
  to   { stroke-dashoffset: 0; }
`
const pdfRowSweep = keyframes`
  0%   { transform: translateX(-110%); opacity: 0; }
  20%  { opacity: 1; }
  85%  { opacity: 0.85; }
  100% { transform: translateX(120%); opacity: 0; }
`
const pdfRowGlow = keyframes`
  0%   { background-color: rgba(16, 185, 129, 0.22); }
  55%  { background-color: rgba(16, 185, 129, 0.08); }
  100% { background-color: transparent; }
`
const pdfChipPop = keyframes`
  0%   { transform: scale(0.72); opacity: 0; }
  65%  { transform: scale(1.06); opacity: 1; }
  100% { transform: scale(1); opacity: 1; }
`

const SKIP_TEXT: Record<SkipReason, string> = {
  already_fixed: '已包含 WOV 修复标记，自动跳过避免重复处理',
  no_text: '未检测到可修复的文字层（可能是扫描件），未修改原文件',
  unsupported_fonts: '字体未嵌入或暂不支持，未修改原文件',
}

function chipOf(it: PdfItem): StateChip | undefined {
  if (it.state === 'idle') return undefined
  if (it.state === 'wait') return { label: '等待修复', color: 'default' }
  if (it.state === 'run') return { label: it.progress != null ? `修复中 ${Math.round(it.progress)}%` : '修复中', color: 'primary' }
  if (it.state === 'done') return it.fallbackCopy ? { label: '已生成副本', color: 'warning' } : { label: '已原地修复', color: 'success' }
  if (it.state === 'skip') {
    if (it.skipReason === 'already_fixed') return { label: '已修复过', color: 'success' }
    if (it.skipReason === 'unsupported_fonts') return { label: '暂不支持', color: 'warning' }
    return { label: '无需修复', color: 'default' }
  }
  if (it.state === 'err') return { label: it.locked ? '被占用' : '失败', color: it.locked ? 'warning' : 'error' }
  return { label: '已取消', color: 'default' }
}

/** 单个 PDF 文件的原地状态图标：未修(红 PDF) → 修复中(旋转光环) → 完成(原地 3D 翻转刷新 + 扩散波纹 + 勾号绘制)。 */
function PdfFileIcon({ item }: { item: PdfItem }) {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const red = dark ? '#FF5E57' : '#E53935'
  const green = theme.palette.success.main
  const primary = theme.palette.primary.main
  const warn = theme.palette.warning.main

  if (item.state === 'done') {
    if (item.fallbackCopy) {
      return (
        <Box sx={{
          width: 42, height: 42, borderRadius: 2, flexShrink: 0,
          bgcolor: alpha(warn, dark ? 0.2 : 0.14),
          border: `1.5px solid ${alpha(warn, 0.45)}`,
          color: warn,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <FileCopyOutlined sx={{ fontSize: 20 }} />
        </Box>
      )
    }
    return (
      <Box key={`done-${item.animNonce}`} sx={{ position: 'relative', width: 42, height: 42, flexShrink: 0 }}>
        {item.animNonce > 0 && (
          <Box sx={{
            position: 'absolute', inset: 0, borderRadius: 2,
            border: `2px solid ${alpha(green, 0.7)}`,
            animation: `${pdfRipple} .85s cubic-bezier(0.16, 1, 0.3, 1) .15s forwards`,
            pointerEvents: 'none',
          }} />
        )}
        <Box sx={{
          width: 42, height: 42, borderRadius: 2,
          bgcolor: alpha(green, dark ? 0.2 : 0.13),
          border: `1.5px solid ${alpha(green, 0.45)}`,
          color: green,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          animation: item.animNonce > 0 ? `${pdfIconFlip} .58s cubic-bezier(0.22, 1, 0.36, 1)` : 'none',
        }}>
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
            <path d="M19.2 12a7.2 7.2 0 1 1-2.1-5.1" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"
              strokeDasharray="62" strokeDashoffset="0"
              style={item.animNonce > 0 ? { animation: `${pdfArcDraw} .46s ease-out .16s both` } : undefined} />
            <path d="M17.3 4.4v2.8h-2.8" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" />
            <path d="M8.8 12.2l2.3 2.3 4.3-4.6" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"
              strokeDasharray="24" strokeDashoffset="0"
              style={item.animNonce > 0 ? { animation: `${pdfCheckDraw} .38s ease-out .28s both` } : undefined} />
          </svg>
        </Box>
      </Box>
    )
  }

  if (item.state === 'run') {
    return (
      <Box sx={{ position: 'relative', width: 42, height: 42, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Box sx={{
          position: 'absolute', inset: 0, borderRadius: '50%',
          border: `2px solid ${alpha(primary, 0.18)}`,
          borderTopColor: primary,
          animation: `${pdfOrbit} .95s linear infinite`,
          pointerEvents: 'none',
        }} />
        <Box sx={{
          width: 34, height: 34, borderRadius: '50%',
          bgcolor: alpha(primary, 0.12), color: primary,
          fontWeight: 800, fontSize: 10.5, letterSpacing: '0.02em',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>PDF</Box>
      </Box>
    )
  }

  if (item.state === 'skip' && item.skipReason === 'already_fixed') {
    return (
      <Box sx={{
        width: 42, height: 42, borderRadius: 2, flexShrink: 0,
        bgcolor: alpha(green, 0.08), border: `1px dashed ${alpha(green, 0.45)}`, color: green,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        <PublishedWithChangesOutlined sx={{ fontSize: 21 }} />
      </Box>
    )
  }

  if (item.state === 'err') {
    const c = item.locked ? warn : theme.palette.error.main
    return (
      <Box sx={{
        width: 42, height: 42, borderRadius: 2, flexShrink: 0,
        bgcolor: alpha(c, 0.14), color: c,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        fontWeight: 800, fontSize: 11.5,
      }}>
        {item.locked ? <LockOutlined sx={{ fontSize: 20 }} /> : 'PDF'}
      </Box>
    )
  }

  return (
    <Box sx={{
      width: 42, height: 42, borderRadius: 2, flexShrink: 0,
      bgcolor: alpha(red, 0.12), color: red,
      fontWeight: 800, fontSize: 11.5, letterSpacing: '0.02em',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
    }}>PDF</Box>
  )
}

export default function PdfFixPage({ titleSlot, onBusyChange }: { titleSlot?: React.ReactNode; onBusyChange?: (busy: boolean) => void } = {}) {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const [items, setItems] = useState<PdfItem[]>([])
  const [results, setResults] = useState<OutRec[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [status, setStatus] = useState('')
  const [overwrite, setOverwrite] = useSetting('pdf_overwrite', true)
  const [autoOpen, setAutoOpen] = useSetting('pdf_auto_open', true)
  const boxRef = useRef<HTMLElement | null>(null)
  const activeDrop = useDropHighlight(boxRef, busy || !overwrite)
  const itemsRef = useRef(items); itemsRef.current = items

  const batchRef = useRef<string[]>([])
  const runInPlaceRef = useRef(true)
  const lastOutRef = useRef<string | null>(null)
  const openTimerRef = useRef<any>(null)
  const statRef = useRef({ ok: 0, copy: 0, skip: 0, err: 0 })

  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])
  useEffect(() => () => { if (openTimerRef.current) clearTimeout(openTimerRef.current) }, [])

  const patch = (path: string, p: Partial<PdfItem> | ((cur: PdfItem) => Partial<PdfItem>)) =>
    setItems((a) => a.map((it) => (it.path === path ? { ...it, ...(typeof p === 'function' ? p(it) : p) } : it)))

  const add = async (paths: string[]) => {
    if (busy) return setStatus('正在修复，等这一批完了再加。')
    const info = await api.file_info(paths, 'pdf')
    if (!info.length) return setStatus('没有可以修复的 PDF 文件。')
    setStatus('')
    const have = new Set(itemsRef.current.map((x) => x.path.toLowerCase()))
    const fresh = info.filter((f: any) => !have.has(f.path.toLowerCase()))
    if (!fresh.length) return
    setItems((a) => {
      const seen = new Set(a.map((x) => x.path.toLowerCase()))
      return [
        ...a,
        ...fresh.filter((f: any) => !seen.has(f.path.toLowerCase())).map((f: any): PdfItem => ({
          path: f.path, name: f.name, size: f.size, pages: null,
          state: 'idle', progress: null, meta: human(f.size), animNonce: 0,
        })),
      ]
    })
    const added = fresh.map((f: any) => f.path)
    if (added.length) {
      try {
        const res = await api.pdf_inspect(added)
        if (res && typeof res === 'object') {
          setItems((a) => a.map((it) => {
            const r = res[it.path]
            if (!r || it.state !== 'idle') return it
            if (!r.ok) return { ...it, state: 'err', meta: r.error || '无法读取 PDF' }
            if (r.encrypted) return { ...it, state: 'err', meta: 'PDF 有密码保护，无法修复' }
            const baseMeta = `${r.pages} 页 · ${human(it.size)}`
            if (r.fixed) {
              return { ...it, pages: r.pages, state: 'skip', skipReason: 'already_fixed', meta: `${baseMeta} · ${SKIP_TEXT.already_fixed}` }
            }
            return { ...it, pages: r.pages, meta: baseMeta }
          }))
        }
      } catch { /* 预检失败不影响正式修复 */ }
    }
  }

  useEvent('files:pdf', (paths: string[]) => add(paths))

  useEvent('pdf:file', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (!path) return
    if (d.state === 'run') {
      patch(path, { state: 'run', progress: 0, locked: false, warning: '', meta: runInPlaceRef.current ? '正在原地修复…' : '正在修复…' })
    } else if (d.state === 'done') {
      const inPlace = d.in_place !== undefined ? !!d.in_place : runInPlaceRef.current
      const fallbackCopy = !!d.fallback_copy
      if (fallbackCopy) statRef.current.copy += 1
      else statRef.current.ok += 1
      const outPath = d.output || path
      lastOutRef.current = outPath
      const errWarn = d.errors?.length ? `${d.errors.length} 页跳过` : ''
      const summaryParts = [
        `${d.pages} 页`,
        d.coverage != null ? `覆盖 ${d.coverage}%` : '',
        d.seconds != null ? `${d.seconds} 秒` : '',
      ].filter(Boolean)
      if (runInPlaceRef.current) {
        patch(path, (cur) => ({
          state: 'done',
          output: outPath,
          fallbackCopy,
          pages: d.pages ?? cur.pages,
          size: d.size ?? cur.size,
          progress: null,
          locked: false,
          warning: d.warning || '',
          meta: (fallbackCopy ? summaryParts : [...summaryParts, '已覆盖原文件']).join(' · ') + (errWarn ? `（${errWarn}）` : ''),
          animNonce: inPlace ? (cur.animNonce || 0) + 1 : cur.animNonce,
        }))
      } else {
        setItems((a) => a.filter((x) => x.path !== path))
        setResults((r) => [
          ...r,
          { key: `${outPath}-${Date.now()}`, path: outPath, name: base(outPath), meta: summaryParts.join(' · ') + (errWarn ? `（${errWarn}）` : '') },
        ])
      }
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'skip') {
      statRef.current.skip += 1
      const reason = (d.reason || 'already_fixed') as SkipReason
      patch(path, (cur) => ({
        state: 'skip',
        skipReason: reason,
        pages: d.pages ?? cur.pages,
        progress: null,
        locked: false,
        meta: `${d.pages ? `${d.pages} 页 · ` : ''}${SKIP_TEXT[reason] || '已跳过'}`,
      }))
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'err') {
      statRef.current.err += 1
      patch(path, { state: 'err', progress: null, locked: !!d.locked, meta: d.error || '修复失败' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else {
      patch(path, { state: 'cancel', progress: null, meta: '已取消（原文件未改动）' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    }
  })

  useEvent('pdf:progress', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (!path) return
    patch(path, { progress: (d.i * 100) / Math.max(1, d.n), meta: `正在处理第 ${d.i} / ${d.n} 页…` })
  })

  useEvent('pdf:done', () => {
    setBusy(false)
    setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle', meta: x.pages ? `${x.pages} 页 · ${human(x.size)}` : human(x.size) } : x)))
    const { ok, copy, skip, err } = statRef.current
    const segs = []
    if (ok) segs.push(runInPlaceRef.current ? `覆盖 ${ok} 个` : `成功 ${ok} 个`)
    if (copy) segs.push(`生成副本 ${copy} 个`)
    if (skip) segs.push(`跳过 ${skip} 个`)
    if (err) segs.push(`失败 ${err} 个`)
    setStatus(segs.length ? `处理完成：${segs.join('，')}。` : '处理已结束。')
    if (autoOpen && lastOutRef.current) {
      const target = lastOutRef.current
      if (openTimerRef.current) clearTimeout(openTimerRef.current)
      // 原地覆盖播完刷新打勾动画再打开 PDF；副本/另存模式直接打开
      const delay = runInPlaceRef.current && ok > 0 && copy === 0 ? 950 : 180
      openTimerRef.current = setTimeout(() => { api.open_path(target) }, delay)
    }
  })

  const pendingItems = items.filter((x) => x.state === 'idle' || x.state === 'err' || x.state === 'cancel')
  const fixedCount = items.filter((x) => x.state === 'done' && !x.fallbackCopy).length
  const copyCount = items.filter((x) => x.state === 'done' && x.fallbackCopy).length
  const skipCount = items.filter((x) => x.state === 'skip').length
  const errCount = items.filter((x) => x.state === 'err').length

  const start = async (onlyPaths?: string[]) => {
    if (busy) return
    if (openTimerRef.current) { clearTimeout(openTimerRef.current); openTimerRef.current = null }
    const targets = onlyPaths?.length ? onlyPaths : pendingItems.map((x) => x.path)
    if (!targets.length) {
      setStatus(items.length ? '列表中的 PDF 都已经修复或已跳过。' : '')
      return
    }
    const targetSet = new Set(targets)
    batchRef.current = targets
    runInPlaceRef.current = overwrite
    lastOutRef.current = null
    statRef.current = { ok: 0, copy: 0, skip: 0, err: 0 }
    setBatch({ n: targets.length, done: 0 })
    setItems((a) => a.map((x) => (targetSet.has(x.path) ? { ...x, state: 'wait', progress: null, locked: false, meta: '等待修复…' } : x)))
    setBusy(true)
    setStatus('')
    const ok = await api.pdf_fix_start(targets, { overwrite })
    if (!ok) {
      setBusy(false)
      setStatus('已有 PDF 修复任务在进行中。')
    }
  }

  const pick = async () => {
    if (busy) return
    const f = await api.pick_files('pdf')
    if (f?.length) add(f)
  }

  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const empty = items.length === 0
  const onlyErrorsLeft = pendingItems.length > 0 && pendingItems.every((x) => x.state === 'err' || x.state === 'cancel')
  const primaryBtnText = !items.length ? '开始修复' : pendingItems.length === 0 ? '已全部处理' : onlyErrorsLeft ? `重试修复（${pendingItems.length}）` : `开始修复（${pendingItems.length}）`
  const arrowText = busy ? (cur ? `正在修复 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}：${cur.name}` : '准备中…') : status
  const outs: OutFile[] = [...results].reverse().map((r): OutFile => ({ key: r.key, chip: 'PDF', color: 'error', name: r.name, meta: r.meta, state: { label: '完成', color: 'success' }, path: r.path }))

  return (
    <BasePage
      contentStyle={{ height: '100%' }}
      title={titleSlot || 'PDF 划词修复'}
      info="修复 WPS 中拖选 PDF 文字跳到上/下一行的问题，不改变页面外观；自动跳过含 WOV 标记的已修复文件。"
      header={
        <Chip
          color={overwrite ? 'info' : 'default'}
          variant="outlined"
          icon={overwrite ? <PublishedWithChangesOutlined sx={{ fontSize: 16 }} /> : undefined}
          label={overwrite ? '直接覆盖原文件' : '另存为新文件'}
          sx={{ fontWeight: 700 }}
        />
      }
    >
      <Box sx={{ ...pageGrid, height: '100%', gridTemplateRows: 'minmax(0, 1fr)', alignItems: 'stretch' }}>
        {overwrite ? (
          /* 原地修复模式：左侧中间单独一个框，直观区分于“生成新文件”的双框布局 */
          <Box sx={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', minWidth: 0, minHeight: 0, height: '100%' }}>
            <Box
              ref={boxRef}
              onClick={() => empty && !busy && pick()}
              sx={{
                boxSizing: 'border-box',
                display: 'flex',
                flexDirection: 'column',
                width: '100%',
                minHeight: empty ? '64%' : '68%',
                maxHeight: '100%',
                borderRadius: 2.5,
                border: activeDrop ? '2px dashed' : empty ? '2px dashed' : '1.5px solid',
                borderColor: activeDrop
                  ? theme.palette.primary.main
                  : empty
                    ? alpha(theme.palette.primary.main, 0.42)
                    : fixedCount > 0 && pendingItems.length === 0 && !busy
                      ? alpha(theme.palette.success.main, 0.45)
                      : dark ? 'rgba(255,255,255,0.12)' : 'rgba(0,0,0,0.1)',
                bgcolor: activeDrop
                  ? alpha(theme.palette.primary.main, 0.09)
                  : dark ? '#282a36' : '#ffffff',
                opacity: busy && empty ? 0.75 : 1,
                cursor: empty && !busy ? 'pointer' : 'default',
                transition: 'background-color .18s, border-color .22s',
                overflow: 'hidden',
                ...(empty ? {
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 1,
                  px: 3,
                  '&:hover': { bgcolor: alpha(theme.palette.primary.main, 0.05), borderColor: alpha(theme.palette.primary.main, 0.75) },
                } : {}),
              }}
            >
              {empty ? (
                <>
                  <Box sx={{
                    width: 56, height: 56, borderRadius: '50%',
                    bgcolor: alpha(theme.palette.primary.main, 0.12),
                    border: `1.5px dashed ${alpha(theme.palette.primary.main, 0.35)}`,
                    color: 'primary.main',
                    display: 'flex', alignItems: 'center', justifyContent: 'center', mb: 0.5,
                  }}>
                    <PublishedWithChangesOutlined sx={{ fontSize: 28 }} />
                  </Box>
                  <Typography sx={{ fontWeight: 700, fontSize: 16 }}>把 PDF 拖到这里</Typography>
                  <Typography variant="body2" color="text.secondary" sx={{ textAlign: 'center' }}>
                    或点击选择 · 直接在原文件上修复，不生成新文件
                  </Typography>
                </>
              ) : (
                <>
                  <Box sx={{
                    px: 2, py: 1.2, borderBottom: 1, borderColor: 'divider',
                    display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0,
                  }}>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
                      <Typography variant="body2" sx={{ fontWeight: 700 }}>
                        原文件 · {items.length} 个
                      </Typography>
                      {fixedCount > 0 && (
                        <Typography variant="caption" sx={{ color: 'success.main', fontWeight: 600 }}>
                          已覆盖 {fixedCount} 个
                        </Typography>
                      )}
                      {copyCount > 0 && (
                        <Typography variant="caption" sx={{ color: 'warning.main', fontWeight: 600 }}>
                          生成副本 {copyCount} 个
                        </Typography>
                      )}
                      {skipCount > 0 && (
                        <Typography variant="caption" color="text.secondary">
                          跳过 {skipCount} 个
                        </Typography>
                      )}
                    </Box>
                    <Button size="small" color="inherit" disabled={busy} startIcon={<DeleteOutline />} sx={{ fontWeight: 600 }}
                      onClick={() => { setItems([]); setStatus('') }}>
                      清空
                    </Button>
                  </Box>

                  <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto', px: 2 }}>
                    {items.map((f, i) => {
                      const chip = chipOf(f)
                      const justFixed = f.state === 'done' && !f.fallbackCopy && f.animNonce > 0
                      return (
                        <Box
                          key={f.path}
                          sx={{
                            position: 'relative',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 1.5,
                            py: 1.15,
                            px: 0.8,
                            mx: -0.8,
                            borderRadius: 1.5,
                            borderBottom: 1,
                            borderColor: 'divider',
                            '&:last-of-type': { borderBottom: 0 },
                            animation: justFixed ? `${pdfRowGlow} 1.25s ease-out` : 'none',
                          }}
                        >
                          {justFixed && (
                            <Box
                              key={`sweep-${f.animNonce}`}
                              sx={{ position: 'absolute', inset: 0, borderRadius: 1.5, overflow: 'hidden', pointerEvents: 'none' }}
                            >
                              <Box sx={{
                                position: 'absolute', inset: 0,
                                background: `linear-gradient(90deg, transparent, ${alpha(theme.palette.success.main, dark ? 0.22 : 0.16)}, transparent)`,
                                animation: `${pdfRowSweep} .85s ease-out forwards`,
                              }} />
                            </Box>
                          )}
                          <PdfFileIcon item={f} />
                          <Box sx={{ flex: 1, minWidth: 0 }}>
                            <Typography sx={{ fontWeight: 600, fontSize: 14 }} noWrap title={f.output || f.path}>{f.name}</Typography>
                            <Typography
                              variant="caption"
                              color={f.state === 'err' ? (f.locked ? 'warning.main' : 'error') : f.state === 'done' && !f.fallbackCopy ? 'success.main' : 'text.secondary'}
                              sx={{ display: 'block', userSelect: 'text' }}
                              noWrap
                              title={f.meta}
                            >
                              {f.meta}
                            </Typography>
                            {f.warning && (
                              <Typography
                                variant="caption"
                                color="warning.main"
                                sx={{ display: 'block', userSelect: 'text', lineHeight: 1.45, mt: 0.25, wordBreak: 'break-all' }}
                                title={f.warning}
                              >
                                {f.warning}
                              </Typography>
                            )}
                            {f.state === 'run' && f.progress != null && (
                              <LinearProgress variant="determinate" value={f.progress} sx={{ mt: 0.55, height: 5, borderRadius: 3 }} />
                            )}
                          </Box>
                          {chip && (
                            <Chip
                              key={f.state === 'done' ? `chip-${f.animNonce}` : f.state}
                              size="small"
                              label={chip.label}
                              color={chip.color}
                              variant={chip.color === 'default' || f.state === 'skip' ? 'outlined' : 'filled'}
                              sx={{
                                fontWeight: 700,
                                borderRadius: 1.5,
                                animation: justFixed ? `${pdfChipPop} .4s cubic-bezier(0.34, 1.56, 0.64, 1) .2s both` : 'none',
                              }}
                            />
                          )}
                          {(f.state === 'done' || f.state === 'skip') && (
                            <Tooltip title={f.fallbackCopy ? '打开副本所在位置' : '打开原文件所在位置'}>
                              <IconButton size="small" onClick={() => api.reveal(f.output || f.path)}>
                                <FolderOpenOutlined fontSize="small" />
                              </IconButton>
                            </Tooltip>
                          )}
                          {!busy && (f.state === 'err' || f.state === 'cancel') && (
                            <Tooltip title={f.locked ? '关闭 WPS 后点此重试' : '重试修复'}>
                              <IconButton size="small" color="primary" onClick={() => start([f.path])}>
                                <RefreshRounded fontSize="small" />
                              </IconButton>
                            </Tooltip>
                          )}
                          {!busy && (
                            <IconButton size="small" onClick={() => setItems((a) => a.filter((_, k) => k !== i))}>
                              <CloseRounded fontSize="small" />
                            </IconButton>
                          )}
                        </Box>
                      )
                    })}
                  </Box>

                  <Box
                    onClick={pick}
                    sx={{
                      m: 1, py: 0.85, borderRadius: 1.5, flexShrink: 0,
                      display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.6,
                      color: 'text.secondary', fontSize: 13,
                      cursor: busy ? 'default' : 'pointer',
                      '&:hover': busy ? {} : { bgcolor: alpha(theme.palette.primary.main, 0.07), color: 'primary.main' },
                    }}
                  >
                    <AddRounded sx={{ fontSize: 18 }} />拖入或点击继续添加 PDF
                  </Box>
                </>
              )}
            </Box>
          </Box>
        ) : (
          /* 另存新文件模式：与 PPT 定图 / 格式转换一致的“上输入 → 箭头 → 下输出”双框版式 */
          <Box sx={{ display: 'flex', flexDirection: 'column', minWidth: 0, minHeight: 0 }}>
            <InputBox
              title="把 PDF 拖到这里"
              hint="或点击选择 · .pdf"
              disabled={busy}
              files={items.map((x) => ({
                key: x.path, chip: 'PDF', color: 'error', name: x.name,
                meta: x.meta, state: chipOf(x), progress: x.state === 'run' ? x.progress : null,
              }))}
              onPick={pick}
              onClear={() => { setItems([]); setStatus('') }}
              onRemove={(i) => setItems((a) => a.filter((_, k) => k !== i))}
            />
            <FlowArrow busy={busy} canStart={pendingItems.length > 0} onStart={() => start()} text={arrowText} percent={percent} />
            <OutputBox files={outs} disabled={busy} onClear={() => setResults([])} hint="修复好的 PDF 会出现在这里，可以直接拖出去保存" />
          </Box>
        )}

        {/* 右侧：一句话简洁说明 + 开关 + 操作按钮 */}
        <EnhancedCard title="修复设置" icon={<SettingsOutlined />}>
          <Typography sx={{ fontSize: 13.5, lineHeight: 1.7, color: 'text.primary', mb: 1.2 }}>
            修复 WPS 中划选 PDF 文字跳行的问题，页面外观不变。
          </Typography>

          <Row label={<>直接覆盖原文件<InfoTip text="开启后原地覆盖原 PDF；若文件正被 WPS 等程序打开，会自动在同目录生成副本；关闭后统一另存到下载目录。" /></>}>
            <Switch checked={overwrite} disabled={busy} onChange={(_, v) => setOverwrite(v)} />
          </Row>
          <Row label={<>完成时自动打开<InfoTip text="修复完成后自动用默认程序打开该 PDF。" /></>}>
            <Switch checked={autoOpen} disabled={busy} onChange={(_, v) => setAutoOpen(v)} />
          </Row>

          {overwrite && (busy || status) && (
            <Box sx={{ mt: 1.5 }}>
              <Typography variant="caption" color={busy ? 'primary' : errCount > 0 ? 'warning.main' : 'text.secondary'} sx={{ display: 'block', fontWeight: 600 }} noWrap title={busy && cur ? cur.name : status}>
                {busy ? (cur ? `正在修复 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}：${cur.name}` : '准备中…') : status}
              </Typography>
              {busy && percent != null && (
                <LinearProgress variant="determinate" value={percent} sx={{ mt: 0.7, height: 5, borderRadius: 3 }} />
              )}
            </Box>
          )}

          <Box sx={{ flex: 1, minHeight: 24 }} />

          {busy ? (
            <Button variant="contained" color="error" size="large" startIcon={<StopRounded />} sx={rounded}
              onClick={() => { api.pdf_fix_stop(); setStatus('正在停止（等当前这一页处理完）…') }}>
              停止
            </Button>
          ) : (
            <Button variant="contained" size="large" disabled={pendingItems.length === 0} startIcon={<PlayArrowRounded />} sx={rounded}
              onClick={() => start()}>
              {primaryBtnText}
            </Button>
          )}
        </EnhancedCard>
      </Box>
    </BasePage>
  )
}
