// 弹窗在同一个壳里换内容时，外框从旧尺寸变形到新尺寸（尺寸带回弹，内容随后浮现）。用法：<Dialog PaperProps={{ ref: useMorph(key) }}>，key 变了就变形；想跟着浮现的块加 data-morph-in
import { useCallback, useLayoutEffect, useRef } from 'react'

import { EASE as CALM, MOVE } from './motion'

// 弹簧曲线采样成 linear()；老内核不认就退回贝塞尔
function spring(damp: number, freq: number, fallback: string) {
  const pts = Array.from({ length: 41 }, (_, i) => { const t = i / 40; return i === 40 ? 1 : +(1 - Math.exp(-damp * t) * (Math.cos(freq * t) + (damp / freq) * Math.sin(freq * t))).toFixed(4) })
  const v = `linear(${pts.join(',')})`
  return typeof CSS !== 'undefined' && CSS.supports?.('animation-timing-function', v) ? v : fallback
}
const LIQUID = spring(7.5, 9, 'cubic-bezier(.3,1.35,.5,1)')

export function useMorph(key: unknown, liquid = false) {
  const el = useRef<HTMLElement | null>(null)
  const size = useRef({ w: 0, h: 0 })            // 上一次画出来的尺寸（变形到一半再变，就从当前这一帧接着走）
  const born = useRef(0)
  const last = useRef(key)
  const ro = useRef<ResizeObserver | null>(null)
  const runs = useRef<Animation[]>([])
  const ref = useCallback((n: HTMLElement | null) => {
    ro.current?.disconnect(); ro.current = null
    el.current = n
    if (!n) return
    const note = () => { size.current = { w: n.offsetWidth, h: n.offsetHeight } }
    born.current = performance.now(); note()
    ro.current = new ResizeObserver(note); ro.current.observe(n)
  }, [])
  useLayoutEffect(() => {
    if (last.current === key) return
    last.current = key
    const n = el.current
    if (!n || !size.current.h || performance.now() - born.current < 80 || matchMedia('(prefers-reduced-motion: reduce)').matches) return      // 刚打开时在摆初始内容，不算切换
    const from = { ...size.current }
    runs.current.forEach((a) => a.cancel()); runs.current = []
    const to = { w: n.offsetWidth, h: n.offsetHeight }, r = getComputedStyle(n).borderRadius
    const ms = liquid ? 420 : MOVE.enter, easing = liquid ? LIQUID : CALM
    // 宽先动、高慢半拍，像一滴水先摊开再落下去；四个角的弧度不一样，中途才有流动感
    const box = [
      n.animate([{ width: `${from.w}px`, maxWidth: 'none' }, { width: `${to.w}px`, maxWidth: 'none' }], { duration: ms, easing, fill: 'backwards' }),
      n.animate([{ height: `${from.h}px`, maxHeight: 'none' }, { height: `${to.h}px`, maxHeight: 'none' }], { duration: ms, easing, delay: liquid ? 30 : 0, fill: 'backwards' }),
    ]
    if (liquid) box.push(n.animate([{ borderRadius: r }, { borderRadius: '64px 44px 72px 40px / 44px 68px 40px 60px', offset: 0.15 }, { borderRadius: '30px 38px 26px 40px / 36px 26px 40px 28px', offset: 0.42 }, { borderRadius: r }], { duration: ms + 30, easing: 'ease-out' }))
    const parts = Array.from(n.querySelectorAll<HTMLElement>('[data-morph-in]')).map((c, i) => c.animate(
      [{ opacity: 0, transform: 'translateY(8px)', filter: liquid ? 'blur(6px)' : 'none' }, { opacity: 1, transform: 'none', filter: liquid ? 'blur(0)' : 'none' }],
      { duration: liquid ? 220 : 180, delay: liquid ? 70 + i * 30 : 40, easing: CALM, fill: 'backwards' }))
    runs.current = [...box, ...parts]
    n.classList.add('mj-morphing')                // 变形途中不出滚动条
    const mine = runs.current
    Promise.all(box.map((a) => a.finished)).then(() => { if (runs.current === mine) n.classList.remove('mj-morphing') }).catch(() => { /* 被下一次变形打断 */ })
  }, [key, liquid])
  return ref
}
