// PDF 划词修复：直接在原文件上修复 WPS 拖选文字跳行问题（不生成新文件）。
// 沿用 Clash Verge Rev 模板的 MUI 图标与主题配色；左侧中间单个框，完成后在原文件位置播放刷新打勾动画；
// 若 PDF 正被 WPS 占用，弹出提示对话框让用户关闭 WPS 中的该 PDF 并提供重试按钮。
import AddRounded from '@mui/icons-material/AddRounded'
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutline'
import CheckRounded from '@mui/icons-material/CheckRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import ErrorOutline from '@mui/icons-material/ErrorOutline'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import LockOutlined from '@mui/icons-material/LockOutlined'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import RefreshRounded from '@mui/icons-material/RefreshRounded'
import SettingsOutlined from '@mui/icons-material/SettingsOutlined'
import StopRounded from '@mui/icons-material/StopRounded'
import WarningAmberRounded from '@mui/icons-material/WarningAmberRounded'
import { alpha, Box, Button, Chip, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { keyframes } from '@mui/material/styles'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { InfoTip, pageGrid, rounded, Row, StateChip, useDropHighlight } from '../components/common'
import { EnhancedCard } from '../components/enhanced-card'
import { human, useEvent, useSetting } from '../hooks'

type SkipReason = 'already_fixed' | 'no_text' | 'unsupported_fonts'

type PdfItem = {
  path: string
  name: string
  size: number
  pages: number | null
  state: 'idle' | 'wait' | 'run' | 'done' | 'skip' | 'err' | 'cancel'
  skipReason?: SkipReason
  locked?: boolean
  progress: number | null
  meta: string
  animNonce: number        // 原地修复完成时递增，触发原地翻转刷新与打勾动画
}

type LockedEntry = { path: string; name: string }

const base = (p: string) => p.split(/[\\/]/).pop() || p

const pdfIconFlip = keyframes`
  0%   { transform: perspective(240px) rotateY(0deg) scale(1); }
  45%  { transform: perspective(240px) rotateY(180deg) scale(1.14); }
  78%  { transform: perspective(240px) rotateY(360deg) scale(1.04); }
  100% { transform: perspective(240px) rotateY(360deg) scale(1); }
`
const pdfRipple = keyframes`
  0%   { transform: scale(0.92); opacity: 0.7; }
  100% { transform: scale(1.55); opacity: 0; }
`
const pdfRowSweep = keyframes`
  0%   { transform: translateX(-110%); opacity: 0; }
  20%  { opacity: 1; }
  85%  { opacity: 0.85; }
  100% { transform: translateX(120%); opacity: 0; }
`
const pdfChipPop = keyframes`
  0%   { transform: scale(0.75); opacity: 0; }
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
  if (it.state === 'done') return { label: '已原地修复', color: 'success' }
  if (it.state === 'skip') {
    if (it.skipReason === 'already_fixed') return { label: '已修复过', color: 'success' }
    if (it.skipReason === 'unsupported_fonts') return { label: '暂不支持', color: 'warning' }
    return { label: '无需修复', color: 'default' }
  }
  if (it.state === 'err') return { label: it.locked ? '被占用' : '失败', color: it.locked ? 'warning' : 'error' }
  return { label: '已取消', color: 'default' }
}

/** 全部使用模板原生 ChipBox 尺寸（36×36, borderRadius: 1.5）+ MUI 图标与 theme.palette 配色。 */
function PdfFileIcon({ item }: { item: PdfItem }) {
  const theme = useTheme()

  if (item.state === 'done') {
    const c = theme.palette.success.main
    return (
      <Box key={`done-${item.animNonce}`} sx={{ position: 'relative', width: 36, height: 36, flexShrink: 0 }}>
        {item.animNonce > 0 && (
          <Box sx={{
            position: 'absolute', inset: 0, borderRadius: 1.5,
            border: `2px solid ${alpha(c, 0.7)}`,
            animation: `${pdfRipple} .85s cubic-bezier(0.16, 1, 0.3, 1) .15s forwards`,
            pointerEvents: 'none',
          }} />
        )}
        <Box sx={{
          width: 36, height: 36, borderRadius: 1.5,
          bgcolor: alpha(c, 0.14), color: 'success.main',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          animation: item.animNonce > 0 ? `${pdfIconFlip} .56s cubic-bezier(0.22, 1, 0.36, 1)` : 'none',
        }}>
          <CheckRounded sx={{ fontSize: 21 }} />
        </Box>
      </Box>
    )
  }

  if (item.state === 'run') {
    return (
      <Box sx={{
        width: 36, height: 36, borderRadius: 1.5, flexShrink: 0,
        bgcolor: alpha(theme.palette.primary.main, 0.12), color: 'primary.main',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        <CircularProgress size={18} />
      </Box>
    )
  }

  if (item.state === 'skip' && item.skipReason === 'already_fixed') {
    return (
      <Box sx={{
        width: 36, height: 36, borderRadius: 1.5, flexShrink: 0,
        bgcolor: alpha(theme.palette.success.main, 0.12), color: 'success.main',
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        <CheckCircleOutline sx={{ fontSize: 20 }} />
      </Box>
    )
  }

  if (item.state === 'err') {
    const key = item.locked ? 'warning' : 'error'
    return (
      <Box sx={{
        width: 36, height: 36, borderRadius: 1.5, flexShrink: 0,
        bgcolor: alpha(theme.palette[key].main, 0.14), color: `${key}.main`,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        {item.locked ? <LockOutlined sx={{ fontSize: 19 }} /> : <ErrorOutline sx={{ fontSize: 19 }} />}
      </Box>
    )
  }

  return (
    <Box sx={{
      width: 36, height: 36, borderRadius: 1.5, flexShrink: 0,
      bgcolor: alpha(theme.palette.error.main, 0.14), color: 'error.main',
      fontWeight: 800, fontSize: 12,
      display: 'flex', alignItems: 'center', justifyContent: 'center',
    }}>PDF</Box>
  )
}

export default function PdfFixPage({ titleSlot, onBusyChange }: { titleSlot?: React.ReactNode; onBusyChange?: (busy: boolean) => void } = {}) {
  const theme = useTheme()
  const dark = theme.palette.mode === 'dark'
  const [items, setItems] = useState<PdfItem[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [status, setStatus] = useState('')
  const [autoOpen, setAutoOpen] = useSetting('pdf_auto_open', true)
  const [lockedDlg, setLockedDlg] = useState<LockedEntry[] | null>(null)
  const boxRef = useRef<HTMLElement | null>(null)
  const activeDrop = useDropHighlight(boxRef, busy)
  const itemsRef = useRef(items); itemsRef.current = items

  const batchRef = useRef<string[]>([])
  const lastOutRef = useRef<string | null>(null)
  const lockedRef = useRef<LockedEntry[]>([])
  const openTimerRef = useRef<any>(null)
  const statRef = useRef({ ok: 0, skip: 0, err: 0 })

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
      patch(path, { state: 'run', progress: 0, locked: false, meta: '正在原地修复…' })
    } else if (d.state === 'done') {
      statRef.current.ok += 1
      lastOutRef.current = path
      const warn = d.errors?.length ? `${d.errors.length} 页跳过` : ''
      const parts = [
        `${d.pages} 页`,
        d.coverage != null ? `覆盖 ${d.coverage}%` : '',
        d.seconds != null ? `${d.seconds} 秒` : '',
        '已修复原文件',
      ].filter(Boolean)
      patch(path, (cur) => ({
        state: 'done',
        pages: d.pages ?? cur.pages,
        size: d.size ?? cur.size,
        progress: null,
        locked: false,
        meta: parts.join(' · ') + (warn ? `（${warn}）` : ''),
        animNonce: (cur.animNonce || 0) + 1,
      }))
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
      if (d.locked) {
        lockedRef.current.push({ path, name: base(path) })
      }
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
    const { ok, skip, err } = statRef.current
    const segs = []
    if (ok) segs.push(`原地修复 ${ok} 个`)
    if (skip) segs.push(`跳过 ${skip} 个`)
    if (err) segs.push(`失败 ${err} 个`)
    setStatus(segs.length ? `处理完成：${segs.join('，')}。` : '处理已结束。')

    // 若有文件正被 WPS 占用，弹出提示对话框让用户关闭 WPS 中的该 PDF 并点击重试
    if (lockedRef.current.length > 0) {
      setLockedDlg([...lockedRef.current])
      return
    }
    if (autoOpen && lastOutRef.current) {
      const target = lastOutRef.current
      if (openTimerRef.current) clearTimeout(openTimerRef.current)
      openTimerRef.current = setTimeout(() => { api.open_path(target) }, 950)
    }
  })

  const pendingItems = items.filter((x) => x.state === 'idle' || x.state === 'err' || x.state === 'cancel')
  const fixedCount = items.filter((x) => x.state === 'done').length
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
    lastOutRef.current = null
    lockedRef.current = []
    statRef.current = { ok: 0, skip: 0, err: 0 }
    setLockedDlg(null)
    setBatch({ n: targets.length, done: 0 })
    setItems((a) => a.map((x) => (targetSet.has(x.path) ? { ...x, state: 'wait', progress: null, locked: false, meta: '等待修复…' } : x)))
    setBusy(true)
    setStatus('')
    const ok = await api.pdf_fix_start(targets)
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

  const retryLocked = () => {
    const paths = (lockedDlg || []).map((x) => x.path)
    setLockedDlg(null)
    if (paths.length) start(paths)
  }

  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const empty = items.length === 0
  const onlyErrorsLeft = pendingItems.length > 0 && pendingItems.every((x) => x.state === 'err' || x.state === 'cancel')
  const primaryBtnText = !items.length ? '开始修复' : pendingItems.length === 0 ? '已全部处理' : onlyErrorsLeft ? `重试修复（${pendingItems.length}）` : `开始修复（${pendingItems.length}）`

  return (
    <BasePage
      contentStyle={{ height: '100%' }}
      title={titleSlot || 'PDF 划词修复'}
      info="修复 WPS 中拖选 PDF 文字跳到上/下一行的问题，不改变页面外观；直接覆盖源文件并自动跳过含 WOV 标记的已修复文件。"
      header={<Chip color="primary" variant="outlined" label="原地修复原文件" sx={{ fontWeight: 700 }} />}
    >
      <Box sx={{ ...pageGrid, height: '100%', gridTemplateRows: 'minmax(0, 1fr)', alignItems: 'stretch' }}>
        {/* 左侧：中间单独一个框（不拆成上下输入/输出），配色与边框完全沿用模板 */}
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
              borderRadius: 2,
              border: '2px dashed',
              borderColor: alpha(theme.palette.primary.main, activeDrop ? 0.9 : 0.45),
              bgcolor: activeDrop ? alpha(theme.palette.primary.main, 0.1) : dark ? '#282a36' : '#ffffff',
              opacity: busy && empty ? 0.75 : 1,
              cursor: empty && !busy ? 'pointer' : 'default',
              transition: 'background-color .15s, border-color .15s',
              overflow: 'hidden',
              ...(empty ? {
                alignItems: 'center',
                justifyContent: 'center',
                gap: 0.5,
                px: 3,
                '&:hover': { bgcolor: alpha(theme.palette.primary.main, 0.06) },
              } : {}),
            }}
          >
            {empty ? (
              <>
                <Box sx={{
                  width: 44, height: 44, borderRadius: 1.5,
                  bgcolor: alpha(theme.palette.primary.main, 0.12), color: 'primary.main',
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                }}>
                  <CloudUploadOutlined />
                </Box>
                <Typography sx={{ fontWeight: 700, fontSize: 15 }}>把 PDF 拖到这里</Typography>
                <Typography variant="body2" color="text.secondary">
                  或点击选择 · .pdf · 直接在原文件上修复
                </Typography>
              </>
            ) : (
              <>
                <Box sx={{ px: 2, pt: 1.2, pb: 0.4, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
                    <Typography variant="body2" color="text.secondary">原文件 · {items.length} 个</Typography>
                    {fixedCount > 0 && (
                      <Typography variant="caption" sx={{ color: 'success.main', fontWeight: 600 }}>已修复 {fixedCount} 个</Typography>
                    )}
                    {skipCount > 0 && (
                      <Typography variant="caption" color="text.secondary">跳过 {skipCount} 个</Typography>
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
                    const justFixed = f.state === 'done' && f.animNonce > 0
                    return (
                      <Box
                        key={f.path}
                        sx={{
                          position: 'relative',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 1.5,
                          py: 1,
                          px: 0.6,
                          mx: -0.6,
                          borderRadius: 1,
                          borderBottom: 1,
                          borderColor: 'divider',
                          '&:last-of-type': { borderBottom: 0 },
                        }}
                      >
                        {justFixed && (
                          <Box
                            key={`sweep-${f.animNonce}`}
                            sx={{ position: 'absolute', inset: 0, borderRadius: 1, overflow: 'hidden', pointerEvents: 'none' }}
                          >
                            <Box sx={{
                              position: 'absolute', inset: 0,
                              background: `linear-gradient(90deg, transparent, ${alpha(theme.palette.success.main, dark ? 0.2 : 0.14)}, transparent)`,
                              animation: `${pdfRowSweep} .85s ease-out forwards`,
                            }} />
                          </Box>
                        )}
                        <PdfFileIcon item={f} />
                        <Box sx={{ flex: 1, minWidth: 0 }}>
                          <Typography sx={{ fontWeight: 600, fontSize: 14 }} noWrap title={f.path}>{f.name}</Typography>
                          <Typography
                            variant="caption"
                            color={f.state === 'err' ? (f.locked ? 'warning.main' : 'error') : f.state === 'done' ? 'success.main' : 'text.secondary'}
                            sx={{ display: 'block', userSelect: 'text' }}
                            noWrap
                            title={f.meta}
                          >
                            {f.meta}
                          </Typography>
                          {f.state === 'run' && f.progress != null && (
                            <LinearProgress variant="determinate" value={f.progress} sx={{ mt: 0.5, height: 5, borderRadius: 3 }} />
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
                              animation: justFixed ? `${pdfChipPop} .38s cubic-bezier(0.34, 1.56, 0.64, 1) .18s both` : 'none',
                            }}
                          />
                        )}
                        {(f.state === 'done' || f.state === 'skip') && (
                          <Tooltip title="打开文件位置">
                            <IconButton size="small" onClick={() => api.reveal(f.path)}>
                              <FolderOpenOutlined fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        )}
                        {!busy && (f.state === 'err' || f.state === 'cancel') && (
                          <Tooltip title={f.locked ? '关闭 WPS 后重试' : '重试'}>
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
                    m: 1, py: 0.8, borderRadius: 1.5, flexShrink: 0,
                    display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 0.6,
                    color: 'text.secondary', fontSize: 13,
                    cursor: busy ? 'default' : 'pointer',
                    '&:hover': busy ? {} : { bgcolor: alpha(theme.palette.primary.main, 0.07), color: 'primary.main' },
                  }}
                >
                  <AddRounded sx={{ fontSize: 18 }} />拖入或点击继续添加
                </Box>
              </>
            )}
          </Box>
        </Box>

        {/* 右侧：一句话黑色说明 + 完成时自动打开开关 + 操作按钮 */}
        <EnhancedCard title="修复设置" icon={<SettingsOutlined />}>
          <Typography sx={{ fontSize: 13.5, lineHeight: 1.7, color: 'text.primary', mb: 1.2 }}>
            修复 WPS 中划选 PDF 文字跳行的问题，页面外观不变。
          </Typography>

          <Row label={<>完成时自动打开<InfoTip text="修复完成后自动用默认程序打开该 PDF。" /></>}>
            <Switch checked={autoOpen} disabled={busy} onChange={(_, v) => setAutoOpen(v)} />
          </Row>

          {(busy || status) && (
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

      {/* 文件正被 WPS 占用时的弹窗提示 + 一键重试 */}
      <Dialog open={!!lockedDlg} onClose={() => setLockedDlg(null)} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ fontSize: 16, fontWeight: 700, display: 'flex', alignItems: 'center', gap: 1 }}>
          <WarningAmberRounded color="warning" />
          PDF 正在被占用
        </DialogTitle>
        <DialogContent>
          <Typography sx={{ fontSize: 14, lineHeight: 1.7, color: 'text.primary' }}>
            {lockedDlg && lockedDlg.length === 1
              ? `「${lockedDlg[0].name}」正被 WPS 或其他程序打开，无法直接修复。请先在 WPS 中关闭这个 PDF，然后点击重试。`
              : `${lockedDlg?.length || 0} 个 PDF（${(lockedDlg || []).slice(0, 2).map((x) => x.name).join('、')}${(lockedDlg?.length || 0) > 2 ? ' 等' : ''}）正被 WPS 或其他程序打开，请先关闭后再重试。`}
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 2.5, pb: 2 }}>
          <Button onClick={() => setLockedDlg(null)}>取消</Button>
          <Button variant="contained" startIcon={<RefreshRounded />} sx={rounded} onClick={retryLocked}>
            重试
          </Button>
        </DialogActions>
      </Dialog>
    </BasePage>
  )
}
