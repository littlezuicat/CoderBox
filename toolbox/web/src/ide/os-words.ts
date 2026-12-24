// 同一句提示在不同系统上的说法：快捷键写法、文件管理器的名字
const ua = navigator.userAgent
export const OS: 'mac' | 'win' | 'linux' = /Macintosh/.test(ua) ? 'mac' : /Windows/.test(ua) ? 'win' : 'linux'
/** 'Ctrl+Shift+F' → Mac 上是 '⇧⌘F' */
export const keys = (k: string) => (OS !== 'mac' ? k : k.split('+').map((p) => MAC[p] || p).sort((a, b) => rank(a) - rank(b)).join(''))
const MAC: Record<string, string> = { Ctrl: '⌘', Shift: '⇧', Alt: '⌥' }
const rank = (p: string) => { const i = '⌥⇧⌘'.indexOf(p); return i < 0 ? 9 : i }
export const FILES = OS === 'mac' ? '访达' : OS === 'win' ? '资源管理器' : '文件管理器'
