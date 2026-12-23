// 编辑器设置（设置面板里直接改）：只有配色、字号、字体、自动保存能改（2026-12-23 用户定的），别的都写死在 monacoOptions 里。
// 存在设置文件里（键名 ed.xxx，没设过就是默认；以前存过的缩略图、空白字符等键不再读）。改了以后发 editor:prefs 事件，已经打开的编辑器立刻刷新。
import { emitLocal } from '../bridge'
import { getSetting, putSetting } from '../hooks'

export const DEFAULT_FONT = 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", "PingFang SC", "Microsoft YaHei UI", monospace'

export type EditorTheme = 'auto' | 'light' | 'dark'
export type EditorPrefs = {
  theme: EditorTheme
  fontSize: number
  fontFamily: string              // 空 = 默认的等宽字体
  autoSave: boolean
}
export const PREF_DEFAULTS: EditorPrefs = { theme: 'auto', fontSize: 17, fontFamily: '', autoSave: true }
export const SAVE_DELAY = 0.5     // 自动保存：停手多少秒后保存

export function getPrefs(compact = false): EditorPrefs {
  const g = <K extends keyof EditorPrefs>(k: K): EditorPrefs[K] => getSetting('ed.' + k, null) ?? PREF_DEFAULTS[k]
  const theme = String(g('theme')).replace('hc-', '') as EditorTheme               // 以前有过“高对比度”
  return { theme, fontSize: getSetting('ed.fontSize', null) ?? (compact ? 13 : PREF_DEFAULTS.fontSize), fontFamily: g('fontFamily'), autoSave: g('autoSave') }
}

export function setPref<K extends keyof EditorPrefs>(k: K, v: EditorPrefs[K]) {
  putSetting('ed.' + k, v)
  emitLocal('editor:prefs')
}

/** 这台电脑上装了哪些写代码用的字体：同一段字用两种后备字体量，宽度一样才是真有 */
export function codeFonts(): string[] {
  const c = document.createElement('canvas').getContext('2d')
  if (!c) return []
  const w = (f: string) => { c.font = `40px ${f}`; return c.measureText('mmMWli10@#').width }
  return ['Consolas', 'Cascadia Code', 'Cascadia Mono', 'JetBrains Mono', 'Fira Code', 'Source Code Pro', 'Maple Mono', 'Sarasa Mono SC', 'Hack', 'Menlo', 'Monaco', 'SF Mono', 'Ubuntu Mono', 'Courier New']
    .filter((f) => w(`"${f}", serif`) === w(`"${f}", sans-serif`))
}

/** Monaco 的主题名：跟随界面时，深色 majing-dark，浅色 majing-light（见 code-theme.ts） */
export const monacoTheme = (t: EditorTheme, appDark: boolean) =>
  t === 'dark' || (t === 'auto' && appDark) ? 'majing-dark' : 'majing-light'

/** 一组 Monaco 编辑器选项 */
export function monacoOptions(p: EditorPrefs, compact: boolean) {
  const font = p.fontFamily.trim()
  return {
    fontSize: p.fontSize, lineHeight: Math.round(p.fontSize * 1.6), fontFamily: font ? `${/[",]/.test(font) ? font : `"${font}"`}, ${DEFAULT_FONT}` : DEFAULT_FONT,
    wordWrap: (compact ? 'on' : 'off') as 'on' | 'off',
    minimap: { enabled: true, showSlider: 'mouseover' as const }, renderWhitespace: 'selection' as const, lineNumbers: 'on' as const,
    tabSize: 4, cursorStyle: 'line' as const, smoothScrolling: true,
  }
}
