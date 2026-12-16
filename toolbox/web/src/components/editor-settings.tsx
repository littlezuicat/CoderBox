// 设置 → 编辑器 → 编辑器设置（二级窗口）：字体大小、行高、字体、配色主题、换行、缩略图、行号、空白字符、Tab 宽度、光标、平滑滚动、自动保存。
// 改一项马上生效（已经打开的编辑器会立刻刷新），不用点保存。
import AddRounded from '@mui/icons-material/AddRounded'
import RemoveRounded from '@mui/icons-material/RemoveRounded'
import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, MenuItem, Select, TextField, Typography } from '@mui/material'
import { useState } from 'react'

import { useEvent } from '../hooks'
import { type EditorPrefs, getPrefs, PREF_DEFAULTS, resetPrefs, setPref } from '../ide/editor-prefs'
import { Switch } from './base-switch'
import { rounded, Row, Segment } from './common'

function Stepper({ value, min, max, step = 1, unit, onChange }: { value: number; min: number; max: number; step?: number; unit?: string; onChange: (v: number) => void }) {
  const clamp = (v: number) => Math.round(Math.min(max, Math.max(min, v)) * 100) / 100
  return (
    <Box sx={{ display: 'inline-flex', alignItems: 'center', border: 1, borderColor: 'divider', borderRadius: 2 }}>
      <IconButton size="small" aria-label="减小" disabled={value <= min} onClick={() => onChange(clamp(value - step))}><RemoveRounded fontSize="small" /></IconButton>
      <Typography sx={{ minWidth: 52, textAlign: 'center', fontWeight: 600, fontSize: 13.5, fontVariantNumeric: 'tabular-nums' }}>{value}{unit || ''}</Typography>
      <IconButton size="small" aria-label="增大" disabled={value >= max} onClick={() => onChange(clamp(value + step))}><AddRounded fontSize="small" /></IconButton>
    </Box>
  )
}

const Group = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <Box sx={{ mb: 1.5 }}>
    <Typography sx={{ fontSize: 12, fontWeight: 700, color: 'text.secondary', letterSpacing: 0.4, mb: 0.3 }}>{title}</Typography>
    {children}
  </Box>
)

const THEMES: { v: EditorPrefs['theme']; t: string }[] = [
  { v: 'auto', t: '跟随界面' }, { v: 'light', t: '浅色' }, { v: 'dark', t: '深色' }, { v: 'hc-dark', t: '高对比度（深）' }, { v: 'hc-light', t: '高对比度（浅）' },
]
const LINE_H = [1.4, 1.6, 1.8]

export function EditorSettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [p, setP] = useState<EditorPrefs>(getPrefs())
  useEvent('editor:prefs', () => setP(getPrefs()))
  const set = <K extends keyof EditorPrefs>(k: K, v: EditorPrefs[K]) => { setPref(k, v); setP((x) => ({ ...x, [k]: v })) }
  const lh = Math.max(0, LINE_H.findIndex((x) => Math.abs(x - p.lineHeight) < 0.05))
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="xs" PaperProps={{ sx: { borderRadius: 3 } }}>
      <DialogTitle sx={{ fontWeight: 700, pb: 0.5 }}>编辑器设置</DialogTitle>
      <DialogContent>
        <Group title="外观">
          <Row label="配色主题">
            <Select size="small" value={p.theme} onChange={(e) => set('theme', e.target.value as EditorPrefs['theme'])} sx={{ minWidth: 150, borderRadius: 2, fontSize: 13.5 }}>
              {THEMES.map((x) => <MenuItem key={x.v} value={x.v} dense>{x.t}</MenuItem>)}
            </Select>
          </Row>
          <Row label="字体大小"><Stepper value={p.fontSize} min={10} max={30} unit=" px" onChange={(v) => set('fontSize', v)} /></Row>
          <Row label="行高"><Segment value={lh} options={['紧凑', '标准', '宽松']} onChange={(i) => set('lineHeight', LINE_H[i])} /></Row>
          <Row label="字体">
            <TextField size="small" placeholder="默认（等宽字体）" value={p.fontFamily} onChange={(e) => set('fontFamily', e.target.value)}
              slotProps={{ input: { sx: { borderRadius: 2, fontSize: 13.5 } } }} sx={{ width: 210 }} />
          </Row>
        </Group>
        <Group title="显示">
          <Row label="自动换行"><Segment value={['auto', 'on', 'off'].indexOf(p.wrap)} options={['默认', '开', '关']} onChange={(i) => set('wrap', (['auto', 'on', 'off'] as const)[i])} /></Row>
          <Row label="显示行号"><Switch checked={p.lineNumbers} onChange={(e) => set('lineNumbers', e.target.checked)} /></Row>
          <Row label="显示缩略图"><Switch checked={p.minimap} onChange={(e) => set('minimap', e.target.checked)} /></Row>
          {p.minimap && <Row label="缩略图大小"><Segment value={Math.max(0, [1, 2, 3].indexOf(p.minimapScale))} options={['小', '中', '大']} onChange={(i) => set('minimapScale', [1, 2, 3][i])} /></Row>}
          <Row label="显示空白字符"><Segment value={['none', 'selection', 'all'].indexOf(p.whitespace)} options={['不显示', '选中时', '全部']} onChange={(i) => set('whitespace', (['none', 'selection', 'all'] as const)[i])} /></Row>
        </Group>
        <Group title="编辑">
          <Row label="Tab 宽度"><Segment value={[2, 4, 8].indexOf(p.tabSize)} options={['2', '4', '8']} onChange={(i) => set('tabSize', [2, 4, 8][i])} /></Row>
          <Row label="光标样式"><Segment value={['line', 'block', 'underline'].indexOf(p.cursor)} options={['竖线', '方块', '下划线']} onChange={(i) => set('cursor', (['line', 'block', 'underline'] as const)[i])} /></Row>
          <Row label="平滑滚动"><Switch checked={p.smooth} onChange={(e) => set('smooth', e.target.checked)} /></Row>
        </Group>
        <Group title="保存">
          <Row label="自动保存"><Switch checked={p.autoSave} onChange={(e) => set('autoSave', e.target.checked)} /></Row>
          {p.autoSave && <Row label="停手后多久保存"><Stepper value={p.saveDelay} min={0.5} max={30} step={0.5} unit=" 秒" onChange={(v) => set('saveDelay', v)} /></Row>}
          {!p.autoSave && <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.3 }}>关掉后按 Ctrl+S 保存；关闭有改动的标签页时会先问一句。</Typography>}
        </Group>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button onClick={() => { resetPrefs(); setP({ ...PREF_DEFAULTS, fontSize: PREF_DEFAULTS.fontSize }) }} color="inherit" sx={rounded}>恢复默认</Button>
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose} variant="contained" disableElevation sx={rounded}>完成</Button>
      </DialogActions>
    </Dialog>
  )
}
