// 远程桌面的按键换算：浏览器 / Windows 键码 → RustDesk 的控制键编号或字符

// Windows 虚拟键码 (VK) → RustDesk ControlKey（用于低级钩子拦截 Win+E/R/D/Tab、Alt+Tab 等系统快捷键）
export const VK_TO_CONTROL_KEY: Record<number, number> = {
  0x08: 2, 0x09: 31, 0x0D: 27,
  0x10: 29, 0xA0: 29, 0xA1: 73,
  0x11: 4, 0xA2: 4, 0xA3: 74,
  0x12: 1, 0xA4: 1, 0xA5: 75,
  0x13: 46, 0x14: 3, 0x1B: 8, 0x20: 30,
  0x21: 26, 0x22: 25, 0x23: 7, 0x24: 21,
  0x25: 22, 0x26: 32, 0x27: 28, 0x28: 6,
  0x2C: 57, 0x2D: 58, 0x2E: 5,
  0x5B: 23, 0x5C: 64, 0x5D: 65,
  0x70: 9, 0x71: 13, 0x72: 14, 0x73: 15, 0x74: 16, 0x75: 17,
  0x76: 18, 0x77: 19, 0x78: 20, 0x79: 10, 0x7A: 11, 0x7B: 12,
}

export const VK_OEM_CHR: Record<number, number> = {
  0xBA: 59, 0xBB: 61, 0xBC: 44, 0xBD: 45, 0xBE: 46, 0xBF: 47,
  0xC0: 96, 0xDB: 91, 0xDC: 92, 0xDD: 93, 0xDE: 39,
}

// RustDesk ControlKey protobuf 枚举值映射（与 message.proto 保持一致）
export const CODE_TO_CONTROL_KEY: Record<string, number> = {
  AltLeft: 1, AltRight: 75, Backspace: 2, CapsLock: 3, ControlLeft: 4, ControlRight: 74,
  Delete: 5, ArrowDown: 6, End: 7, Escape: 8,
  F1: 9, F2: 13, F3: 14, F4: 15, F5: 16, F6: 17, F7: 18, F8: 19, F9: 20, F10: 10, F11: 11, F12: 12,
  Home: 21, ArrowLeft: 22, MetaLeft: 23, MetaRight: 64, PageDown: 25, PageUp: 26,
  Enter: 27, NumpadEnter: 72, ArrowRight: 28, ShiftLeft: 29, ShiftRight: 73,
  Space: 30, Tab: 31, ArrowUp: 32, Insert: 58, Pause: 46, ScrollLock: 62, NumLock: 63,
  ContextMenu: 65, PrintScreen: 57,
  Numpad0: 33, Numpad1: 34, Numpad2: 35, Numpad3: 36, Numpad4: 37,
  Numpad5: 38, Numpad6: 39, Numpad7: 40, Numpad8: 41, Numpad9: 42,
  NumpadMultiply: 66, NumpadAdd: 67, NumpadSubtract: 68, NumpadDecimal: 69, NumpadDivide: 70,
}

// 物理主键区字符键 → 未按 Shift 时的基础 ASCII 码：
// 走 RustDesk Legacy chr（服务端 enigo Key::Layout → SendInput 虚拟键码）而非 KEYEVENTF_UNICODE，
// 远端 Windows/macOS/Linux 输入法（微软拼音/搜狗/微信/Fcitx 等）才能正常接收按键组词；
// 同时即使用户本机误开中文输入法导致浏览器回报 e.key==='Process'，e.code 依然精准透传。
export const CODE_TO_CHAR: Record<string, number> = {
  Minus: 45, Equal: 61, BracketLeft: 91, BracketRight: 93, Backslash: 92,
  Semicolon: 59, Quote: 39, Backquote: 96, Comma: 44, Period: 46, Slash: 47,
}
export function codeToBaseChar(code: string): number {
  if (/^Key[A-Z]$/.test(code)) return code.charCodeAt(3) + 32
  if (/^Digit[0-9]$/.test(code)) return code.charCodeAt(5)
  return CODE_TO_CHAR[code] || 0
}
