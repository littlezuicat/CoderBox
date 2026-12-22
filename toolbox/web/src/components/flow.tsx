// 文件页三个功能（PPT 定图 / 格式转换 / PDF 划词修复）共用的版式：没文件时整页是拖放区，放进来就收成一张列表卡，
// 每个文件在自己那一行里从等待走到完成，设置和开始按钮在卡片底部。完成的行可以直接拖出窗口保存。
import AddRounded from '@mui/icons-material/AddRounded'
import CloseRounded from '@mui/icons-material/CloseRounded'
import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutline'
import FolderOpenOutlined from '@mui/icons-material/FolderOpenOutlined'
import PlayArrowRounded from '@mui/icons-material/PlayArrowRounded'
import StopRounded from '@mui/icons-material/StopRounded'
import { alpha, Box, Button, Chip, IconButton, LinearProgress, Tooltip, Typography, useTheme } from '@mui/material'
import { useRef, type ReactNode } from 'react'

import { api } from '../bridge'
import { Switch } from './base-switch'
import { rounded, StateChip, useDropHighlight } from './common'
import { DoneTick, useFlip } from './glide'
import { useMorph } from './morph'

/** 一行文件。done = 转好了（out 是输出文件的路径）。 */
export type FlowFile = { key: string; chip: string; color: string; name: string; meta?: string; state?: StateChip; progress?: number | null; done?: boolean; out?: string }

function FlowRow({ f, busy, onRemove }: { f: FlowFile; busy: boolean; onRemove: () => void }) {
  const theme = useTheme()
  const down = useRef<{ x: number; y: number } | null>(null)
  const tint = (theme.palette as any)[f.color].main
  // 按住文件往窗口外拖：移动超过几个像素就交给后端发起系统拖放（HTML5 的拖放没法把文件交给资源管理器）
  const onDown = (e: React.MouseEvent) => {
    if (!f.out || e.button !== 0) return
    down.current = { x: e.clientX, y: e.clientY }
    const move = (ev: MouseEvent) => {
      const d = down.current; if (!d) return
      if (Math.hypot(ev.clientX - d.x, ev.clientY - d.y) > 6) { cleanup(); api.start_drag([f.out]) }
    }
    const cleanup = () => { down.current = null; window.removeEventListener('mousemove', move, true); window.removeEventListener('mouseup', cleanup, true) }
    window.addEventListener('mousemove', move, true); window.addEventListener('mouseup', cleanup, true)
  }
  return (
    <Box data-flip={f.key} onMouseDown={onDown} title={f.out ? '按住拖到别处保存' : undefined}
      sx={{ position: 'relative', display: 'flex', alignItems: 'center', gap: 1.5, px: 1.2, py: 1, borderRadius: 2, userSelect: 'none', cursor: f.out ? 'grab' : 'default', '&:hover': { bgcolor: 'action.hover' } }}>
      <Box sx={{ width: 40, height: 40, borderRadius: 1.5, bgcolor: alpha(tint, 0.14), color: `${f.color}.main`, fontWeight: 800, fontSize: 12, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>{f.chip}</Box>
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography sx={{ fontWeight: 600, fontSize: 14 }} noWrap title={f.name}>{f.name}</Typography>
        <Typography variant="caption" color={f.state?.color === 'error' ? 'error' : 'text.secondary'} sx={{ display: 'block' }} noWrap title={f.state?.color === 'error' ? f.meta : undefined}>{f.meta || ' '}</Typography>
        {f.progress != null && <LinearProgress variant="determinate" value={f.progress} sx={{ mt: 0.4, height: 4, borderRadius: 2, '& .MuiLinearProgress-bar': { transition: 'transform .3s linear' } }} />}
      </Box>
      {f.done
        ? <Box sx={{ color: 'success.main', mx: 0.3 }}><DoneTick /></Box>
        : f.state && <Chip size="small" label={f.state.label} color={f.state.color} variant={f.state.color === 'default' ? 'outlined' : 'filled'} sx={{ fontWeight: 700, borderRadius: 1.5 }} />}
      {f.out && <Tooltip title="打开文件位置"><IconButton size="small" onMouseDown={(e) => e.stopPropagation()} onClick={() => api.reveal(f.out!)}><FolderOpenOutlined fontSize="small" /></IconButton></Tooltip>}
      {!busy && <Tooltip title="从列表移除"><IconButton size="small" onMouseDown={(e) => e.stopPropagation()} onClick={onRemove}><CloseRounded fontSize="small" /></IconButton></Tooltip>}
    </Box>
  )
}

export function FileFlow({ title, files, busy, text, percent, pending, startLabel, settings, onPick, onRemove, onClear, onStart, onStop }: {
  title: string; files: FlowFile[]; busy: boolean; text: string; percent: number | null; pending: number; startLabel: string; settings: ReactNode
  onPick: () => void; onRemove: (i: number) => void; onClear: () => void; onStart: () => void; onStop: () => void
}) {
  const theme = useTheme()
  const main = theme.palette.primary.main, card = theme.palette.mode === 'dark' ? '#282a36' : '#ffffff'
  const box = useRef<HTMLElement | null>(null)
  const active = useDropHighlight(box, busy)
  const morph = useMorph(Math.min(files.length, 12))           // 行数变了就变形（多到要滚动以后高度不再变）
  const list = useFlip(files.map((f) => f.key).join('\n'))        // 移掉一个，下面的补上来
  const empty = !files.length
  return (
    <Box ref={box} sx={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      <Box ref={morph} onClick={() => empty && onPick()} sx={{
        height: empty ? '100%' : 'auto', maxHeight: '100%', minHeight: 0, boxSizing: 'border-box', display: 'flex', flexDirection: 'column', overflow: 'hidden', borderRadius: 3,
        border: '2px dashed', borderColor: active ? main : empty ? alpha(main, 0.4) : 'transparent', bgcolor: card, backgroundImage: active ? `linear-gradient(${alpha(main, 0.1)}, ${alpha(main, 0.1)})` : 'none',
        cursor: empty ? 'pointer' : 'default', transition: 'border-color .15s', ...(empty ? { alignItems: 'center', justifyContent: 'center', '&:hover': { borderColor: main } } : {}),
      }}>
        {empty ? (
          <Box data-morph-in sx={{ textAlign: 'center' }}>
            <Box sx={{ width: 72, height: 72, mx: 'auto', mb: 1.6, borderRadius: '50%', bgcolor: alpha(main, 0.12), color: 'primary.main', display: 'flex', alignItems: 'center', justifyContent: 'center' }}><CloudUploadOutlined sx={{ fontSize: 34 }} /></Box>
            <Typography sx={{ fontWeight: 700, fontSize: 17 }}>{title}</Typography>
            <Typography variant="body2" color="warning.main" sx={{ mt: 0.6, minHeight: 20 }}>{text}</Typography>
          </Box>
        ) : <>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, pl: 2.4, pr: 1.6, pt: 1.4, pb: 0.6, flexShrink: 0 }}>
            <Typography noWrap sx={{ flex: 1, minWidth: 0, fontWeight: 700, fontSize: 15 }}>{text || `${files.length} 个文件`}</Typography>
            <Button size="small" disabled={busy} startIcon={<AddRounded />} sx={rounded} onClick={onPick}>添加</Button>
            <Button size="small" color="inherit" disabled={busy} startIcon={<DeleteOutline />} sx={{ ...rounded, color: 'text.secondary' }} onClick={onClear}>清空</Button>
          </Box>
          <Box ref={list} data-morph-scroll sx={{ flex: '0 1 auto', minHeight: 0, overflowY: 'auto', px: 1.2, pb: 1 }}>
            {files.map((f, i) => <FlowRow key={f.key} f={f} busy={busy} onRemove={() => onRemove(i)} />)}
          </Box>
          <Box sx={{ position: 'relative', flexShrink: 0, display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 2.4, rowGap: 1.2, px: 2.4, py: 1.6, borderTop: 1, borderColor: 'divider' }}>
            {busy && percent != null && <LinearProgress variant="determinate" value={percent} sx={{ position: 'absolute', left: 0, right: 0, top: -1, height: 3 }} />}
            {settings}
            <Box sx={{ flex: 1 }} />
            {busy
              ? <Button variant="contained" color="error" startIcon={<StopRounded />} sx={{ ...rounded, px: 3, py: 0.9 }} onClick={onStop}>停止</Button>
              : <Button variant="contained" disabled={!pending} startIcon={<PlayArrowRounded />} sx={{ ...rounded, px: 3, py: 0.9 }} onClick={onStart}>{startLabel}</Button>}
          </Box>
        </>}
      </Box>
    </Box>
  )
}

/** 底部设置条里的一项开关。 */
export function BarSwitch({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void }) {
  return (
    <Box component="label" sx={{ display: 'inline-flex', alignItems: 'center', gap: 1, fontSize: 13.5, fontWeight: 500, cursor: disabled ? 'default' : 'pointer', whiteSpace: 'nowrap' }}>
      {label}<Switch checked={checked} disabled={disabled} onChange={(_, v) => onChange(v)} />
    </Box>
  )
}
