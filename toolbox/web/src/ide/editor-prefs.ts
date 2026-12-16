// 编辑器设置（设置 → 编辑器）：字体大小、行高、字体、配色主题、自动换行、缩略图、空白字符、行号、Tab 宽度、光标样式、平滑滚动、自动保存。
// 存在设置文件里（键名 ed.xxx，没设过就是默认）。改了以后发 editor:prefs 事件，已经打开的编辑器立刻按新设置刷新。
import { emitLocal } from '../bridge'
import { getSetting, putSetting } from '../hooks'

export const DEFAULT_FONT = 'Menlo, Monaco, "SF Mono", Consolas, "Cascadia Mono", "PingFang SC", "Microsoft YaHei UI", monospace'

export type EditorTheme = 'auto' | 'light' | 'dark' | 'hc-dark' | 'hc-light'
export type EditorPrefs = {
  theme: EditorTheme
  fontSize: number
  lineHeight: number              // 行高 = 字号 × 这个倍数
  fontFamily: string              // 空 = 默认的等宽字体
  wrap: 'auto' | 'on' | 'off'     // auto = 按所在界面（窄窗口自动换行）
  minimap: boolean
  minimapScale: number            // 缩略图大小：1 小 / 2 中 / 3 大（越大，右边那块“当前位置”滑块越高、越好抓）
  whitespace: 'none' | 'selection' | 'all'
  lineNumbers: boolean
  tabSize: number
  cursor: 'line' | 'block' | 'underline'
  smooth: boolean
  autoSave: boolean
  saveDelay: number               // 自动保存：停手多少秒后保存
}

export const PREF_DEFAULTS: EditorPrefs = {
  theme: 'auto', fontSize: 15, lineHeight: 1.6, fontFamily: '', wrap: 'auto', minimap: true, minimapScale: 2, whitespace: 'selection',
  lineNumbers: true, tabSize: 4, cursor: 'line', smooth: true, autoSave: true, saveDelay: 1.2,
}

export function getPrefs(compact = false): EditorPrefs {
  const g = <K extends keyof EditorPrefs>(k: K): EditorPrefs[K] => { const v = getSetting('ed.' + k, null); return v === null || v === undefined ? PREF_DEFAULTS[k] : v }
  const set = (getSetting('ed.fontSize', null) ?? null) !== null
  return { ...Object.fromEntries((Object.keys(PREF_DEFAULTS) as (keyof EditorPrefs)[]).map((k) => [k, g(k)])) as EditorPrefs, fontSize: set ? g('fontSize') : compact ? 13 : PREF_DEFAULTS.fontSize }
}

export function setPref<K extends keyof EditorPrefs>(k: K, v: EditorPrefs[K]) {
  putSetting('ed.' + k, v)
  emitLocal('editor:prefs')
}
export function resetPrefs() {
  for (const k of Object.keys(PREF_DEFAULTS)) putSetting('ed.' + k, null)
  emitLocal('editor:prefs')
}

/** Monaco 的主题名：跟随界面时，深色用调亮过的 majing-dark，浅色用 vs */
export const monacoTheme = (t: EditorTheme, appDark: boolean) =>
  t === 'dark' || (t === 'auto' && appDark) ? 'majing-dark' : t === 'hc-dark' ? 'hc-black' : t === 'hc-light' ? 'hc-light' : 'vs'

/** 一组 Monaco 编辑器选项 */
export function monacoOptions(p: EditorPrefs, compact: boolean) {
  return {
    fontSize: p.fontSize, lineHeight: Math.round(p.fontSize * p.lineHeight), fontFamily: p.fontFamily.trim() || DEFAULT_FONT,
    wordWrap: (p.wrap === 'auto' ? (compact ? 'on' : 'off') : p.wrap) as 'on' | 'off',
    minimap: { enabled: p.minimap, scale: p.minimapScale, showSlider: 'always' as const }, renderWhitespace: p.whitespace, lineNumbers: (p.lineNumbers ? 'on' : 'off') as 'on' | 'off',
    tabSize: p.tabSize, cursorStyle: p.cursor, smoothScrolling: p.smooth,
  }
}
