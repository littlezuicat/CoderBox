// 全工具箱的动画手感在这里定。默认是「展开」——高度撑开、同时淡入，收起时原路折回去，用同一条曲线。
// 弹窗里多出一块内容用 reveal.tsx；同一个弹窗换内容用 morph.ts；顶栏图标和头像的小面板用 Drop（水滴），右键菜单用 PopOut（浮现并轻轻放大），都是用户定的；下拉框用 Unfold，对话框用 DialogUnfold（后两个在 theme.ts 里设成默认，不用自己写）
import { Fade, type FadeProps } from '@mui/material'
import { forwardRef, useCallback, useRef, useState } from 'react'

export const EASE = 'cubic-bezier(.35,.1,.15,1)'
export const MOVE = { enter: 300, exit: 240 }            // 一大块内容展开 / 收起、面板改宽高
export const SLIDE = 150                                 // 切主机、换标签、关标签时的滑动：这些一天点几百次，要快，别磨叽（2026-12-31 用户定的）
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
  n.classList.add('mj-unfolding')
  const a = n.animate([at(start), at(open ? full : full * shut)], { duration: open ? POP.enter : POP.exit, easing: EASE, fill: open ? 'none' : 'forwards' })
  runs.set(n, a)
  const done = () => { if (runs.get(n) === a) { delete (n as any).offsetHeight; n.classList.remove('mj-unfolding') } }
  a.finished.then(done, done)
}

// 顶栏有一块是从网页上挖掉的（系统画的窗口按钮和拖动区），阴影画不进去，会切出一道直边：菜单离顶栏近时，阴影只画到顶栏下沿。
// 顶栏面板（bubble.tsx）自己裁；macOS 没有挖洞，不用裁
const BAR = 46
function offBar(n: HTMLElement) {
  const gap = parseFloat(n.style.top) - BAR                // MUI 摆好的位置，不受动画影响
  n.style.clipPath = gap >= 0 && gap < 54 && document.documentElement.dataset.macGlass !== '1' ? `inset(${-gap}px -60px -60px)` : ''
}

/** 菜单、下拉框。起点用 MUI 算好的 transform-origin，所以往上开、往下开都对。 */
export const Unfold = forwardRef<HTMLElement, FadeProps>(function Unfold({ onEntering, onExit, timeout: _t, ...rest }, ref) {
  const oy = (n: HTMLElement) => Math.max(0, Math.min(n.offsetHeight, parseFloat(n.style.transformOrigin.split(' ')[1]) || 0))
  return <Fade ref={ref} {...rest} timeout={still() ? 0 : POP} easing={EASE}
    onEntering={(n, a) => { onEntering?.(n, a); offBar(n); unfold(n, true, 0, oy(n)) }}             // MUI 在 onEntering 里摆位置，要等它摆完
    onExit={(n) => { onExit?.(n); unfold(n, false, 0, oy(n)) }} />
})

// ---- 冒出来放大（Drop、PopOut）：只缩放底板（.mj-drop 的 ::before，样式在 theme.ts），文字一直是原大小、原位置，只淡入。
// 文字跟着一起缩放的话，途中是拉伸出来的，发糊，停下那一刻才重画清楚，看着像“整理”了一下
function sprout(n: HTMLElement, ms: number) {
  quiet(ms + 60)
  const plate = { pseudoElement: '::before', duration: ms, easing: 'cubic-bezier(.3,.7,.25,1)' }
  n.animate([
    { transform: 'scale(.18, .1)', opacity: 0 },
    { opacity: 1, offset: 0.35 },
    { transform: 'scale(1.02, 1.03)', opacity: 1, offset: 0.72 },
    { transform: 'none', opacity: 1 },
  ], plate)
  // 圆角只能由主线程画，和位移写在一起会拖着整段都走主线程，所以分开
  const r = parseFloat(getComputedStyle(n).borderTopLeftRadius) || 0
  n.animate([{ borderRadius: '80px' }, { borderRadius: `${r + 8}px`, offset: 0.72 }, { borderRadius: `${r}px` }], plate)
  n.firstElementChild?.animate([{ opacity: 0 }, { opacity: 0, offset: 0.4 }, { opacity: 1 }], { duration: ms * 0.88, easing: 'ease-out' })
}
// 浮现：一开始就接近原大小，边淡入边轻轻放大到位，不弹过头
function surface(n: HTMLElement, ms: number) {
  quiet(ms + 60)
  const ease = 'cubic-bezier(.2,.75,.25,1)'
  n.animate([{ transform: 'scale(.86)' }, { transform: 'none' }], { pseudoElement: '::before', duration: ms, easing: ease })
  n.animate([{ opacity: 0 }, { opacity: 1 }], { pseudoElement: '::before', duration: ms * 0.55, easing: 'ease-out' })
  n.firstElementChild?.animate([{ opacity: 0 }, { opacity: 0, offset: 0.15 }, { opacity: 1 }], { duration: ms * 0.8, easing: 'ease-out' })
}
function sink(n: HTMLElement, ms: number) {
  quiet(ms + 50)
  n.animate([{ transform: 'none' }, { transform: 'scale(.94)' }], { pseudoElement: '::before', duration: ms, easing: 'ease-out', fill: 'forwards' })
}
function wither(n: HTMLElement, ms: number) {
  quiet(ms + 50)
  n.animate([{ transform: 'none' }, { transform: 'scale(.75, .56)' }], { pseudoElement: '::before', duration: ms, easing: 'ease-in', fill: 'forwards' })
  n.firstElementChild?.animate([{ opacity: 1 }, { opacity: 0 }], { duration: ms * 0.5, easing: 'ease-out', fill: 'forwards' })
}
const popping = (show: typeof sprout, hide: typeof sprout, enter: number, exit: number) => forwardRef<HTMLElement, FadeProps>(function Pop({ onEnter, onEntering, onExit, timeout: _t, ...rest }, ref) {
  return <Fade ref={ref} {...rest} timeout={still() ? 0 : { enter: 40, exit }}
    onEnter={(n, a) => { onEnter?.(n, a); if (still()) return; n.getAnimations({ subtree: true }).forEach((x) => { if (!(x instanceof CSSAnimation || x instanceof CSSTransition)) x.cancel() }); show(n, enter) }}
    onEntering={(n, a) => { onEntering?.(n, a); if (n.classList.contains('mj-mid')) offBar(n) }}
    onExit={(n) => { onExit?.(n); if (!still()) hide(n, exit) }} />
})
/** 顶栏图标、头像的小面板：从按钮那里长出来。面板要带 mj-drop 这个类。 */
export const Drop = popping(sprout, wither, 340, 150)
/** 右键菜单：在原地浮现，从正中间轻轻放大到位。面板要带 mj-drop mj-mid 两个类。 */
export const PopOut = popping(surface, sink, 220, 110)

/** 对话框：居中，从八成高展开到位。 */
export const DialogUnfold = forwardRef<HTMLElement, FadeProps>(function DialogUnfold({ onEntering, timeout: _t, ...rest }, ref) {
  return <Fade ref={ref} {...rest} timeout={still() ? 0 : POP} easing={EASE}
    onEntering={(n, a) => { onEntering?.(n, a); const p = n.querySelector<HTMLElement>('.MuiDialog-paper'); if (p) unfold(p, true, 0.8, 0) }} />
})
