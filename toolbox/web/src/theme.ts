// 取自 clash-verge-rev（GPL-3.0）：pages/_theme.tsx 与 pages/_layout/hooks/use-custom-theme.ts，去掉了 Tauri 相关部分
import { alpha, createTheme, Fade, Shadows } from '@mui/material'

import { DialogUnfold, EASE, POP, Unfold } from './components/motion'

export const defaultTheme = {
  primary_color: '#007AFF', secondary_color: '#FC9B76', primary_text: '#000000', secondary_text: '#3C3C4399',
  info_color: '#007AFF', error_color: '#FF3B30', warning_color: '#FF9500', success_color: '#06943D', background_color: '#ECECEC',
  font_family: `-apple-system, BlinkMacSystemFont,"Microsoft YaHei UI", "Microsoft YaHei", Roboto, "Helvetica Neue", Arial, sans-serif`,
}
export const defaultDarkTheme = {
  ...defaultTheme, primary_color: '#0A84FF', secondary_color: '#FF9F0A', primary_text: '#FFFFFF', background_color: '#2E303D',
  secondary_text: '#EBEBF599', info_color: '#0A84FF', error_color: '#FF453A', warning_color: '#FF9F0A', success_color: '#30D158',
}

const MAC_FONT_FAMILY = `-apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "PingFang SC", "Hiragino Sans GB", "Helvetica Neue", Arial, sans-serif`

export function buildTheme(mode: 'light' | 'dark', macGlass = false) {
  const dt = mode === 'light' ? defaultTheme : defaultDarkTheme
  const fontFamily = macGlass ? MAC_FONT_FAMILY : dt.font_family
  const muiTheme = createTheme({
    breakpoints: { values: { xs: 0, sm: 650, md: 900, lg: 1200, xl: 1536 } },
    palette: {
      mode,
      primary: { main: dt.primary_color }, secondary: { main: dt.secondary_color }, info: { main: dt.info_color },
      error: { main: dt.error_color }, warning: { main: dt.warning_color }, success: { main: dt.success_color },
      text: { primary: dt.primary_text, secondary: dt.secondary_text },
      background: {
        paper: macGlass ? (mode === 'light' ? '#FFFFFF' : '#222430') : (mode === 'light' ? '#F5F5F5' : '#282A36'),
        default: macGlass ? (mode === 'light' ? '#EEF1F7' : '#181A24') : dt.background_color,
      },
    },
    shadows: Array(25).fill('none') as Shadows,
    typography: { fontFamily, fontSize: 13 },
    components: {
      MuiPopover: { defaultProps: { slots: { transition: Unfold as any } } },
      MuiMenu: { defaultProps: { slots: { transition: Unfold as any } } },
      MuiDialog: { defaultProps: { slots: { transition: DialogUnfold as any }, transitionDuration: POP } },
      MuiTooltip: { defaultProps: { slots: { transition: Fade as any }, slotProps: { transition: { timeout: { enter: 140, exit: 90 } } } } },
    },
  })
  const root = document.documentElement
  root.style.setProperty('--divider-color', mode === 'light' ? 'rgba(0, 0, 0, 0.06)' : 'rgba(255, 255, 255, 0.06)')
  root.style.setProperty('--background-color', macGlass ? (mode === 'light' ? '#EEF1F7' : '#181A24') : dt.background_color)
  root.style.setProperty('--selection-color', mode === 'light' ? '#f5f5f5' : '#3E3E3E')
  root.style.setProperty('--scroller-color', mode === 'light' ? '#90939980' : '#555555')
  root.style.setProperty('--primary-main', muiTheme.palette.primary.main)
  root.style.setProperty('--background-color-alpha', alpha(muiTheme.palette.primary.main, 0.1))
  let el = document.querySelector('style#verge-theme')
  if (!el) { el = document.createElement('style'); el.id = 'verge-theme'; document.head.appendChild(el) }
  el.innerHTML = `
    body { font-family: ${fontFamily}; background-color: ${macGlass ? 'transparent' : 'var(--background-color)'}; }
    ${macGlass ? '' : `.MuiPaper-root { border-color: ${mode === 'light' ? '#cccccc' : '#1E1E1E'} !important; }`}
    /* 编辑器缩略图的“当前位置”把手：宽度不变，只在垂直方向拉高（倍数见编辑器设置）；外层默认 contain:strict 会裁掉超出部分，所以关掉 */
    .monaco-editor .minimap-slider { contain: none !important; }
    .monaco-editor .minimap-slider .minimap-slider-horizontal { transform: scaleY(2); transform-origin: 50% 50%; }
    /* 报错的波浪线画在行的最底下，我们的行距（1.6）比 VSCode（1.35）大，线会离字很远：按比例提上去，缩放字号也跟着走 */
    .monaco-editor .squiggly-error, .monaco-editor .squiggly-warning, .monaco-editor .squiggly-info { background-position-y: 91% !important; }
    .MuiBackdrop-root { transition: none !important; }      /* 弹窗遮罩不做淡入淡出：顶栏里原生的那一块是一步压暗的，网页遮罩渐变的话两边会有 0.2 秒对不上（先白后灰） */
    /* 右键菜单、下拉菜单这类弹出层：和底下的面板拉开——更亮的底色 + 细边 + 阴影（上面全局关了 box-shadow，所以用 filter 画阴影） */
    ${macGlass ? '' : `.MuiPopover-paper { background-color: ${mode === 'light' ? '#ffffff' : '#373a50'} !important; border: 1px solid ${mode === 'light' ? 'rgba(0,0,0,0.12)' : 'rgba(255,255,255,0.14)'} !important; filter: drop-shadow(0 6px 16px rgba(0,0,0,${mode === 'light' ? '0.2' : '0.5'})); }
    .MuiDialog-paper { background-color: ${mode === 'light' ? '#ffffff' : '#2E303D'} !important; }`}
    /* 冒出来的面板（motion.tsx 的 Drop、PopOut）：底色、边、阴影都画在 ::before 上，动画只缩放它，文字不跟着缩放。滚动交给里面那层，不然会裁掉阴影 */
    .MuiPopover-paper.mj-drop { background: none !important; border-color: transparent !important; filter: none !important; overflow: visible; isolation: isolate; display: flex; flex-direction: column; }
    .mj-drop::before { content: ''; position: absolute; inset: -1px; z-index: -1; box-sizing: border-box; border-radius: inherit; transform-origin: inherit; ${macGlass ? '' : `background-color: ${mode === 'light' ? '#ffffff' : '#373a50'}; border: 1px solid ${mode === 'light' ? 'rgba(0,0,0,0.12)' : 'rgba(255,255,255,0.14)'}; filter: drop-shadow(0 6px 16px rgba(0,0,0,${mode === 'light' ? '0.2' : '0.5'}));`} }
    .mj-drop.mj-mid::before { transform-origin: 50% 50%; }
    .mj-drop > :first-child { min-height: 0; overflow: hidden auto; border-radius: inherit; will-change: opacity; }      /* will-change 一直留着：动画结束时文字不用换一种画法 */
    ${mode === 'dark' ? `/* 暗色下 MUI 的提示条底色是把主色压到近黑，很脏：改成半透明主色 + 提亮的文字 */
    .MuiAlert-standardWarning { background-color: ${alpha(dt.warning_color, 0.18)} !important; color: #FFD59A !important; }
    .MuiAlert-standardError { background-color: ${alpha(dt.error_color, 0.18)} !important; color: #FFB4AE !important; }
    .MuiAlert-standardSuccess { background-color: ${alpha(dt.success_color, 0.18)} !important; color: #9DE8B4 !important; }
    .MuiAlert-standardInfo { background-color: ${alpha(dt.info_color, 0.18)} !important; color: #A9D2FF !important; }` : ''}
    /* ---- 动画（手感统一是「展开」，曲线和时长在 components/motion.tsx；这里只放用 CSS 写更省事的小动画。系统设置了“减少动态效果”就全部关掉） ---- */
    @keyframes mj-pop-in { from { opacity: 0; transform: translateY(-6px); } to { opacity: 1; transform: none; } }
    @keyframes mj-tab-in { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }
    @keyframes mj-fade-in { from { opacity: 0; } to { opacity: 1; } }
    .mj-tab { animation: mj-tab-in .2s ${EASE} both; }
    .mj-fade { animation: mj-fade-in .2s ease-out both; }
    @keyframes mj-tick-pop { from { opacity: 0; transform: scale(.4); } 60% { opacity: 1; transform: scale(1.12); } to { transform: none; } }
    @keyframes mj-tick-draw { from { stroke-dashoffset: 1; } to { stroke-dashoffset: 0; } }
    @keyframes mj-spin { to { transform: rotate(360deg); } }
    .mj-spin { animation: mj-spin .9s linear infinite; }
    .mj-pop, .mj-tick { animation: mj-tick-pop .32s cubic-bezier(.2,.8,.2,1) both; }          /* 出结果的图标：弹一下 */
    .mj-tick { transform-origin: 50% 50%; }
    .mj-tick path { stroke-dasharray: 1; animation: mj-tick-draw .26s .16s ease-out both; }      /* 完成的勾：画出来 */
    .mj-morphing, .mj-morphing .MuiDialogContent-root, .mj-morphing [data-morph-scroll] { overflow: hidden !important; }        /* 变形途中（components/morph.ts）不出滚动条 */
    .mj-unfolding .base-container > section, .mj-unfolding .MuiDialogContent-root { overflow: hidden !important; }              /* 对话框展开途中不出瞬闪滚动条 */
    .MuiAlert-root { animation: mj-pop-in .24s ${EASE} both; }
    .MuiButton-root, .MuiIconButton-root, .MuiButtonBase-root { transition: background-color .15s ease, color .15s ease, border-color .15s ease, transform .12s ease, opacity .15s ease; }
    .MuiButton-root:active:not(.Mui-disabled), .MuiIconButton-root:active:not(.Mui-disabled) { transform: scale(.95); }   /* 按下去有个小回弹 */
    .MuiSwitch-thumb { transition: transform .15s ease; }
    @media (prefers-reduced-motion: reduce) { .mj-tab, .mj-fade, .mj-pop, .mj-tick, .mj-tick path, .mj-spin, .MuiAlert-root { animation: none !important; } .MuiButton-root:active, .MuiIconButton-root:active { transform: none !important; } }
    /* 滚动条：细一点、圆角、平时淡淡的，鼠标放上去才明显（编辑器、终端自己画滚动条，不受影响） */
    ::-webkit-scrollbar { width: 10px; height: 10px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background-color: ${mode === 'light' ? 'rgba(0,0,0,0.22)' : 'rgba(255,255,255,0.2)'}; border-radius: 8px; border: 2px solid transparent; background-clip: padding-box; transition: background-color .15s; }
    ::-webkit-scrollbar-thumb:hover { background-color: ${mode === 'light' ? 'rgba(0,0,0,0.4)' : 'rgba(255,255,255,0.38)'}; }
    ::-webkit-scrollbar-corner { background: transparent; }
    ${macGlass ? '* { outline: none !important; }' : '* { outline: none !important; box-shadow: none !important; }'}`
  return muiTheme
}
