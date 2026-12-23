// 全工具箱的动画手感在这里定。默认是「展开」——高度撑开、同时淡入，收起时原路折回去，用同一条曲线。
// 弹窗里多出一块内容用 reveal.tsx；同一个弹窗换内容用 morph.ts；顶栏图标和头像的小面板是水滴，单独在 bubble.tsx（用户定的）；菜单和下拉框用 Unfold，对话框用 DialogUnfold（后两个在 theme.ts 里设成默认，不用自己写）
import { Fade, type FadeProps } from '@mui/material'
import { forwardRef, useCallback, useRef, useState } from 'react'

export const EASE = 'cubic-bezier(.35,.1,.15,1)'
export const MOVE = { enter: 300, exit: 240 }            // 一大块内容展开 / 收起、面板改宽高
export const POP = { enter: 240, exit: 160 }             // 菜单、下拉框、对话框：短一点才跟手

// ---- 动画途中别让后台数据插进来：显卡、连通性这些数据一到，整页要重算几十毫秒，正在放的动画就会顿一下
let calmUntil = 0
/** 接下来这么久有动画在放（动画开始时调一下）。 */
export const quiet = (ms = MOVE.enter + 60) => { calmUntil = Math.max(calmUntil, performance.now() + ms) }

/** 和 useState 一样，给后台一直推的数据用：第一条马上生效，之后 120 毫秒内的合成一次；有动画在放就等它放完。只收函数式更新。 */
export function useSteadyState<T>(init: T): [T, (f: (cur: T) => T) => void] {
  const [v, setV] = useState(init)
  const box = useRef({ todo: [] as ((cur: T) => T)[], timer: 0, last: -1e9 })
  const push = useCallback((f: (cur: T) => T) => {
    const b = box.current
    b.todo.push(f)
    if (b.timer) return
    const flush = () => {
      const now = performance.now(), wait = Math.max(calmUntil - now, b.last + 120 - now)
      if (wait > 0) { b.timer = window.setTimeout(flush, wait + 1); return }
      const todo = b.todo
      b.todo = []; b.timer = 0; b.last = now
      setV((cur) => todo.reduce((x, g) => g(x), cur))
    }
    flush()
  }, [])
  return [v, push]
}

const runs = new WeakMap<HTMLElement, Animation>()
export const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/** 高度从 from（占完整高度的比例，或上一次动到一半的地方）变到 to；oy 是展开的起点离面板顶部多远，起点在下面就往上展开。 */
function unfold(n: HTMLElement, open: boolean, shut: number, oy: number) {
  if (still()) return
  const was = runs.get(n), mid = was?.playState === 'running' ? parseFloat(getComputedStyle(n).height) : NaN      // 展开到一半就点掉：从这一帧折回去
  was?.cancel(); delete (n as any).offsetHeight
  const full = parseFloat(getComputedStyle(n).height)
  if (!full) return
  quiet()
  const at = (h: number) => ({ height: `${h}px`, minHeight: 0, overflow: 'hidden', transform: `translateY(${oy * (1 - h / full)}px)` })
  const start = Number.isNaN(mid) ? (open ? full * shut : full) : mid
  // 动画途中页面一刷新，MUI 就会按 offsetHeight 重新摆位置，量到展开一半的高度就会摆错（往上开的菜单会掉到窗口外）：这段时间固定报完整高度
  const real = n.offsetHeight                              // 上一次的动画已取消，此刻就是完整高度
  Object.defineProperty(n, 'offsetHeight', { configurable: true, get: () => real })
  const a = n.animate([at(start), at(open ? full : full * shut)], { duration: open ? POP.enter : POP.exit, easing: EASE, fill: open ? 'none' : 'forwards' })
  runs.set(n, a)
  a.finished.then(() => { if (runs.get(n) === a) delete (n as any).offsetHeight }).catch(() => { /* 被下一次打断 */ })
}

/** 菜单、下拉框。起点用 MUI 算好的 transform-origin，所以往上开、往下开都对。 */
export const Unfold = forwardRef<HTMLElement, FadeProps>(function Unfold({ onEntering, onExit, timeout: _t, ...rest }, ref) {
  const oy = (n: HTMLElement) => Math.max(0, Math.min(n.offsetHeight, parseFloat(n.style.transformOrigin.split(' ')[1]) || 0))
  return <Fade ref={ref} {...rest} timeout={still() ? 0 : POP} easing={EASE}
    onEntering={(n, a) => { onEntering?.(n, a); unfold(n, true, 0, oy(n)) }}             // MUI 在 onEntering 里摆位置，要等它摆完
    onExit={(n) => { onExit?.(n); unfold(n, false, 0, oy(n)) }} />
})

/** 对话框：居中，从八成高展开到位。 */
export const DialogUnfold = forwardRef<HTMLElement, FadeProps>(function DialogUnfold({ onEntering, timeout: _t, ...rest }, ref) {
  return <Fade ref={ref} {...rest} timeout={still() ? 0 : POP} easing={EASE}
    onEntering={(n, a) => { onEntering?.(n, a); const p = n.querySelector<HTMLElement>('.MuiDialog-paper'); if (p) unfold(p, true, 0.8, 0) }} />
})
