// PDF 划词修复：输出修复后的新 PDF（不修改源文件），沿用与 PPT 定图 / 格式转换完全一致的 Clash 模板版式。
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import SettingsOutlined from '@mui/icons-material/SettingsOutlined'
import StopRounded from '@mui/icons-material/StopRounded'
import { Box, Button, Chip, Typography } from '@mui/material'
import { useEffect, useRef, useState } from 'react'

import { api } from '../bridge'
import { BasePage } from '../components/base-page'
import { Switch } from '../components/base-switch'
import { InfoTip, pageGrid, rounded, Row, StateChip } from '../components/common'
import { EnhancedCard } from '../components/enhanced-card'
import { FlowArrow, InputBox, OutFile, OutputBox } from '../components/flow'
import { human, useEvent, useSetting } from '../hooks'

type SkipReason = 'already_fixed' | 'no_text' | 'unsupported_fonts'

type Q = {
  path: string
  name: string
  size: number
  pages: number | null
  state: 'idle' | 'wait' | 'run' | 'skip' | 'err' | 'cancel'
  skipReason?: SkipReason
  progress: number | null
  info: string
  meta: string
}
type R = { key: string; path: string; name: string; meta: string }

const base = (p: string) => p.split(/[\\/]/).pop() || p

const SKIP_TEXT: Record<SkipReason, string> = {
  already_fixed: '已包含 WOV 修复标记，自动跳过避免重复处理',
  no_text: '未检测到可修复的文字层（可能是扫描件），已跳过',
  unsupported_fonts: '字体未嵌入或暂不支持，已跳过',
}

function chipOf(x: Q): StateChip | undefined {
  if (x.state === 'idle') return undefined
  if (x.state === 'run') return { label: x.progress != null ? `修复中 ${Math.round(x.progress)}%` : '修复中', color: 'primary' }
  if (x.state === 'skip') {
    if (x.skipReason === 'already_fixed') return { label: '已修复过', color: 'success' }
    if (x.skipReason === 'unsupported_fonts') return { label: '暂不支持', color: 'warning' }
    return { label: '无需修复', color: 'default' }
  }
  if (x.state === 'err') return { label: '失败', color: 'error' }
  if (x.state === 'cancel') return { label: '已取消', color: 'default' }
  return { label: '等待', color: 'default' }
}

export default function PdfFixPage({ titleSlot, onBusyChange }: { titleSlot?: React.ReactNode; onBusyChange?: (busy: boolean) => void } = {}) {
  const [items, setItems] = useState<Q[]>([])
  const [results, setResults] = useState<R[]>([])
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState({ n: 0, done: 0 })
  const [status, setStatus] = useState('')
  const [autoOpen, setAutoOpen] = useSetting('pdf_auto_open', true)
  const itemsRef = useRef(items); itemsRef.current = items
  const batchRef = useRef<string[]>([])
  const statRef = useRef({ ok: 0, skip: 0, err: 0 })
  const lastOut = useRef<string | null>(null)

  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])

  const patch = (path: string, p: Partial<Q>) => setItems((a) => a.map((it) => (it.path === path ? { ...it, ...p } : it)))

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
        ...fresh.filter((f: any) => !seen.has(f.path.toLowerCase())).map((f: any): Q => ({
          path: f.path, name: f.name, size: f.size, pages: null,
          state: 'idle', progress: null, info: human(f.size), meta: '',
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
            const baseInfo = `${r.pages} 页 · ${human(it.size)}`
            if (r.fixed) return { ...it, pages: r.pages, info: baseInfo, state: 'skip', skipReason: 'already_fixed', meta: `${baseInfo} · ${SKIP_TEXT.already_fixed}` }
            return { ...it, pages: r.pages, info: baseInfo }
          }))
        }
      } catch { /* 预检失败不影响正式修复 */ }
    }
  }

  useEvent('files:pdf', (paths: string[]) => add(paths))
  useEvent('pdf:file', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (!path) return
    if (d.state === 'run') patch(path, { state: 'run', progress: 0, meta: '正在修复…' })
    else if (d.state === 'done') {
      statRef.current.ok += 1
      const outPath = d.output || path
      lastOut.current = outPath
      const warn = d.errors?.length ? `（${d.errors.length} 页跳过）` : ''
      const parts = [
        `${d.pages} 页`,
        d.coverage != null ? `覆盖 ${d.coverage}%` : '',
        d.seconds != null ? `${d.seconds} 秒` : '',
      ].filter(Boolean)
      setItems((a) => a.filter((x) => x.path !== path))
      setResults((r) => [...r, { key: `${outPath}-${Date.now()}`, path: outPath, name: base(outPath), meta: parts.join(' · ') + warn }])
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'skip') {
      statRef.current.skip += 1
      const reason = (d.reason || 'already_fixed') as SkipReason
      patch(path, { state: 'skip', skipReason: reason, progress: null, meta: `${d.pages ? `${d.pages} 页 · ` : ''}${SKIP_TEXT[reason] || '已跳过'}` })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else if (d.state === 'err') {
      statRef.current.err += 1
      patch(path, { state: 'err', progress: null, meta: d.error || '修复失败' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    } else {
      patch(path, { state: 'cancel', progress: null, meta: '已取消' })
      setBatch((b) => ({ ...b, done: b.done + 1 }))
    }
  })
  useEvent('pdf:progress', (d: any) => {
    const path = d.path || batchRef.current[d.idx]
    if (path) patch(path, { progress: (d.i * 100) / Math.max(1, d.n), meta: `正在处理第 ${d.i} / ${d.n} 页` })
  })
  useEvent('pdf:done', () => {
    setBusy(false)
    setItems((a) => a.map((x) => (x.state === 'wait' ? { ...x, state: 'idle', meta: '' } : x)))
    const { ok, skip, err } = statRef.current
    const segs = []
    if (ok) segs.push(`成功 ${ok} 个`)
    if (skip) segs.push(`跳过 ${skip} 个`)
    if (err) segs.push(`失败 ${err} 个`)
    setStatus(segs.length ? `修复结束：${segs.join('，')}。` : '修复已结束。')
    if (autoOpen && lastOut.current) api.open_path(lastOut.current)
  })

  const pending = items.filter((x) => x.state === 'idle' || x.state === 'err' || x.state === 'cancel')

  const start = async () => {
    if (busy || !pending.length) return
    const targets = pending.map((x) => x.path)
    const targetSet = new Set(targets)
    batchRef.current = targets
    statRef.current = { ok: 0, skip: 0, err: 0 }
    lastOut.current = null
    setBatch({ n: targets.length, done: 0 })
    setItems((a) => a.map((x) => (targetSet.has(x.path) ? { ...x, state: 'wait', progress: null, meta: '' } : x)))
    setBusy(true)
    setStatus('')
    const ok = await api.pdf_fix_start(targets)
    if (!ok) {
      setBusy(false)
      setStatus('已有 PDF 修复任务在进行中。')
    }
  }

  const outs: OutFile[] = [...results].reverse().map((r): OutFile => ({ key: r.key, chip: 'PDF', color: 'error', name: r.name, meta: r.meta, state: { label: '完成', color: 'success' }, path: r.path }))
  const cur = items.find((x) => x.state === 'run')
  const percent = busy && batch.n ? ((batch.done + (cur ? (cur.progress || 0) / 100 : 0)) * 100) / batch.n : null
  const arrowText = busy ? (cur ? `正在修复 ${Math.min(batch.done + 1, batch.n)} / ${batch.n}：${cur.name}` : '准备中…') : status

  return (
    <BasePage
      contentStyle={{ height: '100%' }}
      title={titleSlot || 'PDF 划词修复'}
      info="解决 WPS 中拖选 PDF 文字跳到上/下一行的问题，外观不变。文件不上传；自动跳过含 WOV 标记的已修复文件。修好一个上面就清掉一个，新文件出现在下面，按住可以直接拖出去保存。"
      header={<Chip color="success" variant="outlined" label="修复组件已就绪" sx={{ fontWeight: 700 }} />}
    >
      <Box sx={{ ...pageGrid, height: '100%', gridTemplateRows: 'minmax(0, 1fr)', alignItems: 'stretch' }}>
        <Box sx={{ display: 'flex', flexDirection: 'column', minWidth: 0, minHeight: 0 }}>
          <InputBox
            title="把 PDF 拖到这里"
            hint="或点击选择 · .pdf"
            disabled={busy}
            files={items.map((x) => ({
              key: x.path, chip: 'PDF', color: 'error', name: x.name,
              meta: x.meta || x.info, state: chipOf(x), progress: x.state === 'run' ? x.progress : null,
            }))}
            onPick={async () => { const f = await api.pick_files('pdf'); if (f?.length) add(f) }}
            onClear={() => { setItems([]); setStatus('') }}
            onRemove={(i) => setItems((a) => a.filter((_, k) => k !== i))}
          />
          <FlowArrow busy={busy} canStart={pending.length > 0} onStart={start} text={arrowText} percent={percent} />
          <OutputBox files={outs} disabled={busy} onClear={() => setResults([])} hint="修复好的 PDF 会出现在这里，可以直接拖出去保存" />
        </Box>
        <EnhancedCard title="修复设置" icon={<SettingsOutlined />}>
          <Typography sx={{ fontSize: 13.5, lineHeight: 1.7, color: 'text.primary', mb: 1.2 }}>
            修复 WPS 中划选 PDF 文字跳行的问题，页面外观不变。
          </Typography>
          <Row label={<>完成时自动打开<InfoTip text="修复完成后自动用默认程序打开新生成的 PDF。" /></>}>
            <Switch checked={autoOpen} disabled={busy} onChange={(_, v) => setAutoOpen(v)} />
          </Row>
          <Box sx={{ flex: 1, minHeight: 24 }} />
          {busy
            ? <Button variant="contained" color="error" size="large" startIcon={<StopRounded />} sx={rounded} onClick={() => { api.pdf_fix_stop(); setStatus('正在停止（等当前这一页处理完）…') }}>停止</Button>
            : <Button variant="contained" size="large" disabled={!pending.length} startIcon={<PlayArrowRounded />} sx={rounded} onClick={start}>开始修复</Button>}
        </EnhancedCard>
      </Box>
    </BasePage>
  )
}
