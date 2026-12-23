// 条件出现的一块内容：高度撑开、同时淡入，收起时反过来；周围的东西跟着平滑让位，不会突然冒出来。
// 用法：把 {cond && <X />} 换成 <Reveal show={cond}><X /></Reveal>
import { Collapse, Fade, Box } from '@mui/material'
import { type ReactNode, useLayoutEffect, useRef } from 'react'

import { EASE, MOVE, quiet, still as calm } from './motion'

/** appear：挂上来的那一刻就播展开动画（列表里新加的一行用）。onGone：收完了再通知（先收起再真的删掉一行）。 */
export function Reveal({ show, children, appear = false, onGone }: { show: boolean; children: ReactNode; appear?: boolean; onGone?: () => void }) {
  const kept = useRef(children)                  // 收起途中还画着原来的内容，不会先空一下
  if (show) kept.current = children
  const born = useRef(performance.now())
  const still = (!appear && performance.now() - born.current < 80) || calm()      // 弹窗刚打开在摆初始内容，不算展开
  const ms = still ? 0 : MOVE
  useLayoutEffect(() => { if (!still) quiet() }, [show])
  return (
    <Collapse in={show} appear={appear} timeout={ms} easing={EASE} unmountOnExit onExited={onGone}
      sx={{ '&:not(.MuiCollapse-entered)': { overflow: 'clip', overflowClipMargin: '8px' }, '& .MuiAlert-root': { animation: 'none' } }}>      {/* 输入框的标题骑在边框上，多留 8px 不剪掉 */}
      <Fade in={show} appear={!still} timeout={ms}><Box>{kept.current}</Box></Fade>
    </Collapse>
  )
}
