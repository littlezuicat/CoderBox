// 图片：滚轮以鼠标为中心缩放，按住拖动，双击在「适应窗口 / 原始大小」之间切换；放得很大时按像素显示，不糊
import CropFreeRounded from '@mui/icons-material/CropFreeRounded'
import RotateRightRounded from '@mui/icons-material/RotateRightRounded'
import ZoomInRounded from '@mui/icons-material/ZoomInRounded'
import ZoomOutRounded from '@mui/icons-material/ZoomOutRounded'
import { Box, IconButton, Tooltip } from '@mui/material'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { sizeText, wheelFactor } from './preview'

type View = { s: number; x: number; y: number }                 // x、y：图片中心离窗口中心多远
const PAD = 24, MAX = 40
export default function ImageView({ pv, dark, onMeta }: { pv: { url?: string; size: number }; dark: boolean; onMeta: (s: string) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const [nat, setNat] = useState<{ w: number; h: number } | null>(null)
  const [area, setArea] = useState({ w: 0, h: 0 })
  const [rot, setRot] = useState(0)
  const [v, setV] = useState<View | null>(null)                 // null = 适应窗口（窗口变了跟着变）
  const [grab, setGrab] = useState(false)
  const w = nat ? (rot % 180 ? nat.h : nat.w) : 1, h = nat ? (rot % 180 ? nat.w : nat.h) : 1      // 转过以后占的宽高
  const fit = Math.min(1, Math.max(0.01, (area.w - PAD) / w), Math.max(0.01, (area.h - PAD) / h))
  const cur: View = v || { s: fit, x: 0, y: 0 }
  // 图比窗口小就居中，比窗口大就不许拖出边界
  const clamp = (n: View): View => { const mx = Math.max(0, (w * n.s - area.w) / 2 + PAD), my = Math.max(0, (h * n.s - area.h) / 2 + PAD); return { s: n.s, x: w * n.s <= area.w ? 0 : Math.max(-mx, Math.min(mx, n.x)), y: h * n.s <= area.h ? 0 : Math.max(-my, Math.min(my, n.y)) } }
  const zoom = (k: number, px = 0, py = 0) => setV((old) => {
    const o = old || { s: fit, x: 0, y: 0 }, s = Math.min(MAX, Math.max(Math.min(fit, 0.05), o.s * k)), r = s / o.s
    return clamp({ s, x: px - (px - o.x) * r, y: py - (py - o.y) * r })
  })
  const live = useRef(zoom); live.current = zoom
  useLayoutEffect(() => {
    const n = box.current!
    const ro = new ResizeObserver(() => setArea({ w: n.clientWidth, h: n.clientHeight })); ro.observe(n)
    const wheel = (e: WheelEvent) => { e.preventDefault(); const r = n.getBoundingClientRect(); live.current(wheelFactor(e), e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2) }
    n.addEventListener('wheel', wheel, { passive: false })
    return () => { ro.disconnect(); n.removeEventListener('wheel', wheel) }
  }, [])
  useEffect(() => { onMeta(nat ? `${nat.w} × ${nat.h} · ${sizeText(pv.size)}` : sizeText(pv.size)) }, [nat])
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0 && e.button !== 1) return
    e.preventDefault()
    const at = { x: e.clientX, y: e.clientY }, from = cur, el = e.currentTarget as HTMLElement
    const move = (m: PointerEvent) => { if (Math.hypot(m.clientX - at.x, m.clientY - at.y) > 2) { setGrab(true); setV(clamp({ s: from.s, x: from.x + m.clientX - at.x, y: from.y + m.clientY - at.y })) } }
    const up = () => { setGrab(false); el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up) }
    el.setPointerCapture(e.pointerId); el.addEventListener('pointermove', move); el.addEventListener('pointerup', up); el.addEventListener('pointercancel', up)
  }
  const swap = (e?: React.MouseEvent) => {
    if (v && Math.abs(v.s - fit) > 0.001) return setV(null)
    const r = box.current!.getBoundingClientRect(), k = (fit === 1 ? 2 : 1) / fit
    setV(null); zoom(k, e ? e.clientX - r.left - r.width / 2 : 0, e ? e.clientY - r.top - r.height / 2 : 0)
  }
  const [a, b] = dark ? ['#2a2c3a', '#313446'] : ['#ffffff', '#eeeef2']
  const big = w * cur.s > area.w || h * cur.s > area.h
  const Btn = ({ tip, run, children }: { tip: string; run: () => void; children: React.ReactNode }) => <Tooltip title={tip} placement="top"><IconButton size="small" aria-label={tip} onClick={run} sx={{ borderRadius: 1.5 }}>{children}</IconButton></Tooltip>
  return (
    <Box sx={{ position: 'absolute', inset: 0 }}>
      <Box ref={box} onPointerDown={down} onDoubleClick={swap} sx={{ position: 'absolute', inset: 0, overflow: 'hidden', touchAction: 'none', cursor: grab ? 'grabbing' : big ? 'grab' : 'default', bgcolor: a, background: `repeating-conic-gradient(${b} 0 25%, ${a} 0 50%) 0 0 / 20px 20px` }}>
        <img src={pv.url} alt="" draggable={false} onLoad={(e) => setNat({ w: e.currentTarget.naturalWidth || 300, h: e.currentTarget.naturalHeight || 300 })}
          style={{ position: 'absolute', left: '50%', top: '50%', width: nat?.w, height: nat?.h, maxWidth: 'none', visibility: nat && area.w ? 'visible' : 'hidden', imageRendering: cur.s >= 3 ? 'pixelated' : 'auto',
            transform: `translate(-50%, -50%) translate(${cur.x}px, ${cur.y}px) rotate(${rot}deg) scale(${cur.s})` }} />
      </Box>
      <Box sx={{ position: 'absolute', left: '50%', bottom: 14, transform: 'translateX(-50%)', display: 'flex', alignItems: 'center', gap: 0.25, p: 0.4, borderRadius: 2.5, bgcolor: 'background.paper', border: 1, borderColor: 'divider', filter: 'drop-shadow(0 3px 10px rgba(0,0,0,.22))' }}>
        <Btn tip="缩小" run={() => zoom(1 / 1.25)}><ZoomOutRounded fontSize="small" /></Btn>
        <Tooltip title="原始大小" placement="top"><Box role="button" onClick={() => zoom(1 / cur.s)} sx={{ fontSize: 12.5, minWidth: 48, lineHeight: '28px', borderRadius: 1.5, textAlign: 'center', cursor: 'pointer', userSelect: 'none', fontVariantNumeric: 'tabular-nums', '&:hover': { bgcolor: 'action.hover' } }}>{Math.round(cur.s * 100)}%</Box></Tooltip>
        <Btn tip="放大" run={() => zoom(1.25)}><ZoomInRounded fontSize="small" /></Btn>
        <Box sx={{ width: '1px', height: 16, bgcolor: 'divider', mx: 0.4 }} />
        <Btn tip="适应窗口" run={() => setV(null)}><CropFreeRounded fontSize="small" /></Btn>
        <Btn tip="旋转" run={() => { setRot((r) => r + 90); setV(null) }}><RotateRightRounded fontSize="small" /></Btn>
      </Box>
    </Box>
  )
}
