// 快捷键：默认键位照 VSCode（运行用 F5）。设置里改过的存在设置文件的 shortcuts 里（{id: 按键}，空串 = 不用快捷键）。
// 按键写成 "Ctrl+Alt+Shift+Cmd+X" 这个固定顺序，按 e.code 认键，不受输入法和键盘布局影响。
import { useState } from 'react'

import { emitLocal } from './bridge'
import { getSetting, putSetting, useEvent } from './hooks'
import { OS } from './ide/os-words'

const M = OS === 'mac' ? 'Cmd' : 'Ctrl'
const ORDER = ['Ctrl', 'Alt', 'Shift', 'Cmd']
const norm = (combo: string) => { const p = combo.split('+'), k = p.pop()!; return [...ORDER.filter((m) => p.includes(m)), k].join('+') }

export const SHORTCUTS = ([
  ['run', '运行当前文件', 'F5'], ['save', '保存', M + '+S'], ['closeTab', '关闭文件', M + '+W'],
  ['nextTab', '下一个文件', 'Ctrl+Tab'], ['prevTab', '上一个文件', 'Ctrl+Shift+Tab'], ['back', '后退', 'Alt+Left'], ['forward', '前进', 'Alt+Right'],
  ['search', '在文件中搜索', M + '+Shift+F'], ['sidebar', '开关文件栏', M + '+B'], ['terminal', '开关终端', 'Ctrl+`'], ['newTerminal', '新建终端', 'Ctrl+Shift+`'],
  ['settings', '打开设置', M + '+,'], ['fullscreen', '全屏', 'F11'],
] as const).map(([id, name, def]) => ({ id, name, def: norm(def) }))
export type ShortcutId = (typeof SHORTCUTS)[number]['id']

const custom = (): Partial<Record<ShortcutId, string>> => getSetting('shortcuts', null) || {}
export const bound = (id: ShortcutId): string => custom()[id] ?? SHORTCUTS.find((s) => s.id === id)!.def
export const changed = () => Object.keys(custom()).length > 0

const NAMES: Record<string, string> = {
  Backquote: '`', Minus: '-', Equal: '=', Comma: ',', Period: '.', Slash: '/', Backslash: '\\', Semicolon: ';', Quote: "'", BracketLeft: '[', BracketRight: ']',
  ArrowLeft: 'Left', ArrowRight: 'Right', ArrowUp: 'Up', ArrowDown: 'Down', NumpadEnter: 'Enter',
}
/** 这一下按的是什么；只按着修饰键、或认不出来的键返回 '' */
export function comboOf(e: KeyboardEvent): string {
  if (e.isComposing) return ''
  const c = e.code
  const k = /^Key([A-Z])$/.exec(c)?.[1] || /^Digit(\d)$/.exec(c)?.[1] || (/^(F\d{1,2}|Tab|Enter|Space|Escape|Backspace|Delete|Insert|Home|End|PageUp|PageDown|Numpad\d)$/.test(c) ? c : NAMES[c])
  if (!k) return ''
  return [e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', e.metaKey && 'Cmd', k].filter(Boolean).join('+')
}
/** 能不能当快捷键：不带 Ctrl / Alt / Cmd 的只收 F1–F12，不然打字就触发了；复制粘贴撤销那几个也不给占 */
export function usable(combo: string): 'ok' | 'typing' | 'taken' {
  if (!/(^|\+)(Ctrl|Alt|Cmd)\+/.test(combo) && !/(^|\+)F\d{1,2}$/.test(combo)) return 'typing'
  return ['C', 'V', 'X', 'Z', 'Y', 'A'].some((k) => combo === `${M}+${k}`) ? 'taken' : 'ok'
}

/** 设置里正在等用户按键：这时什么快捷键都不触发 */
export const capture = { on: false }
export function match(e: KeyboardEvent): ShortcutId | null {
  if (capture.on) return null
  const c = comboOf(e)
  return (c && SHORTCUTS.find((s) => bound(s.id) === c)?.id) || null
}
/** 弹窗、菜单开着，或者焦点在远程桌面里：按键归它们 */
export const elsewhere = (e: KeyboardEvent) => !!(e.target as HTMLElement | null)?.closest?.('.MuiModal-root, [data-rdesk]')
export const inTerm = (e: KeyboardEvent) => !!(e.target as HTMLElement | null)?.closest?.('.xterm')

const save = (v: Partial<Record<ShortcutId, string>>) => { putSetting('shortcuts', v); emitLocal('shortcuts') }
/** 改一个键位（空串 = 不用）。别的功能原来占着这个键就拿过来，返回那个功能的名字 */
export function bind(id: ShortcutId, combo: string): string {
  const next = { ...custom() }, other = combo ? SHORTCUTS.find((s) => s.id !== id && bound(s.id) === combo) : undefined
  for (const [k, v] of [[id, combo], ...(other ? [[other.id, '']] : [])] as [ShortcutId, string][]) {
    if (SHORTCUTS.find((s) => s.id === k)!.def === v) delete next[k]
    else next[k] = v
  }
  save(next)
  return other?.name || ''
}
export const resetAll = () => save({})

const MAC: Record<string, string> = { Ctrl: '⌃', Alt: '⌥', Shift: '⇧', Cmd: '⌘' }
const ARROWS: Record<string, string> = { Left: '←', Right: '→', Up: '↑', Down: '↓' }
export function label(combo: string): string {
  const p = combo.split('+').map((x) => ARROWS[x] || x)
  return OS === 'mac' ? p.map((x) => MAC[x] || x).join('') : p.join('+')
}
/** 按钮提示：'运行（F5）' */
export const tip = (text: string, id: ShortcutId) => (bound(id) ? `${text}（${label(bound(id))}）` : text)

/** 改了键位以后让提示跟着重画 */
export function useShortcuts() {
  const [n, setN] = useState(0)
  useEvent('shortcuts', () => setN((v) => v + 1))
  return n
}
