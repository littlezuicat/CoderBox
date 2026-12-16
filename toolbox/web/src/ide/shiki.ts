// 编辑器的语法着色引擎和主题：用 shiki（VS Code 同款的 TextMate 语法 + Dark+/Light+ 主题，MIT），
// 通过 @shikijs/monaco 接进 Monaco。这里列出的语言走 VS Code 的语法，其它语言仍是 Monaco 自带的 Monarch 语法，
// 所以主题里还保留了一份按 Monarch 记号名写的颜色（keyword / string / number …），两边看起来一致。
// 语义着色（pysem 的库名 / 类 / 函数 / 方法）的颜色也在这里：记号名 namespace / class / function / method。
import { shikiToMonaco } from '@shikijs/monaco'
import { createHighlighterCore } from 'shiki/core'
import { createJavaScriptRegexEngine } from 'shiki/engine/javascript'
import darkPlus from 'shiki/themes/dark-plus.mjs'
import lightPlus from 'shiki/themes/light-plus.mjs'
import langC from 'shiki/langs/c.mjs'
import langJs from 'shiki/langs/javascript.mjs'
import langJson from 'shiki/langs/json.mjs'
import langPython from 'shiki/langs/python.mjs'
import langShell from 'shiki/langs/shellscript.mjs'
import langTs from 'shiki/langs/typescript.mjs'
import langYaml from 'shiki/langs/yaml.mjs'

import { monaco } from './monaco'

type Rule = { scope: string | string[]; settings: { foreground?: string; fontStyle?: string } }
const rule = (scope: string | string[], foreground: string, fontStyle?: string): Rule => ({ scope, settings: { foreground, ...(fontStyle ? { fontStyle } : {}) } })

// ---- 深色：在 VS Code 的 Dark+ 上整体调亮（用户反馈暗色下代码偏暗）
const DARK_TEXTMATE: Rule[] = [
  rule(['comment', 'punctuation.definition.comment'], '#9fcb90'),
  rule(['string', 'string.quoted', 'meta.embedded.assembly'], '#ffb59a'),
  rule(['constant.character.escape', 'string.regexp'], '#ffd68a'),
  rule(['constant.numeric', 'constant.numeric.decimal', 'constant.numeric.float'], '#d4f2b8'),
  rule(['keyword', 'storage', 'storage.type', 'storage.modifier', 'keyword.control.import', 'keyword.control.from'], '#8ccfff'),
  rule(['keyword.control', 'keyword.control.flow', 'keyword.control.conditional', 'keyword.control.loop'], '#f09bf0'),
  rule(['keyword.operator', 'punctuation', 'meta.brace'], '#e6e9f5'),
  rule(['entity.name.function', 'support.function', 'meta.function-call entity.name.function', 'support.function.builtin'], '#ffe9a8'),
  rule(['entity.name.type', 'entity.name.class', 'support.class', 'support.type', 'entity.other.inherited-class', 'entity.name.type.class'], '#6ff0d6'),
  rule(['variable', 'meta.definition.variable.name', 'support.variable'], '#a9dcff'),
  rule(['variable.parameter', 'variable.other.readwrite'], '#cfe9ff'),
  rule(['variable.language', 'variable.language.special.self', 'variable.language.special.cls'], '#8ccfff', 'italic'),
  rule(['constant.language', 'constant.other', 'support.constant'], '#8ccfff'),
  rule(['entity.name.function.decorator', 'meta.function.decorator', 'punctuation.definition.decorator'], '#ffe9a8'),
  rule(['entity.name.tag', 'meta.tag'], '#8ccfff'),
  rule(['entity.other.attribute-name', 'support.type.property-name', 'meta.object-literal.key'], '#a9dcff'),
]
// Monarch 语言（C++ / Java / Markdown …）的记号名
const DARK_MONARCH: Rule[] = [
  rule('identifier', '#f1f3fa'), rule('variable', '#a9dcff'), rule('keyword', '#8ccfff'), rule('keyword.flow', '#f09bf0'),
  rule('operator', '#e6e9f5'), rule('delimiter', '#e6e9f5'), rule(['delimiter.bracket', 'delimiter.parenthesis', 'delimiter.square', 'delimiter.curly'], '#ffe08a'),
  rule('string', '#ffb59a'), rule('string.escape', '#ffd68a'), rule(['number', 'number.float', 'number.hex'], '#d4f2b8'), rule('comment', '#9fcb90'),
  rule(['type', 'type.identifier'], '#6ff0d6'), rule('predefined', '#ffe9a8'), rule('tag', '#8ccfff'), rule('attribute.name', '#a9dcff'),
  rule('attribute.value', '#ffb59a'), rule('key', '#a9dcff'), rule('regexp', '#ff9fa8'),
]
// 语义着色：库名青色、类琥珀色、函数 / 方法紫色，Python 自带的稍微换个色
const DARK_SEMANTIC: Rule[] = [
  rule('namespace', '#4fd8ee'), rule('class', '#f5c76f'), rule('function', '#c3a9ff'), rule('method', '#c3a9ff'),
  rule('function.defaultLibrary', '#e0b4ff'), rule('class.defaultLibrary', '#f5c76f'),
]
const LIGHT_SEMANTIC: Rule[] = [
  rule('namespace', '#0b7285'), rule('class', '#b45f06'), rule('function', '#6f42c1'), rule('method', '#6f42c1'),
  rule('function.defaultLibrary', '#8250df'), rule('class.defaultLibrary', '#b45f06'),
]
const LIGHT_MONARCH: Rule[] = [
  rule('keyword', '#0000ff'), rule('string', '#a31515'), rule('number', '#098658'), rule('comment', '#008000'), rule(['type', 'type.identifier'], '#267f99'),
]

// 界面颜色：深色沿用面板底色 #282A36（vs-dark 自带的 #1e1e1e 和界面不搭）
const DARK_UI: Record<string, string> = {
  'editor.background': '#282A36', 'editor.foreground': '#f1f3fa', 'editorGutter.background': '#282A36',
  'editor.lineHighlightBackground': '#ffffff0c', 'editor.lineHighlightBorder': '#00000000',
  'editorLineNumber.foreground': '#8a90a8', 'editorLineNumber.activeForeground': '#e4e7f2',
  'editorIndentGuide.background1': '#ffffff14', 'editorIndentGuide.activeBackground1': '#ffffff33',
  'editor.selectionBackground': '#3d5a8a99', 'editor.inactiveSelectionBackground': '#3d5a8a55',
  'editorWidget.background': '#2E303D', 'editorSuggestWidget.background': '#2E303D',
}

const asRules = (x: any): Rule[] => (x.tokenColors || x.settings || []) as Rule[]

const dark: any = { ...darkPlus, name: 'majing-dark', type: 'dark', bg: '#282A36', fg: '#f1f3fa', colors: { ...(darkPlus as any).colors, ...DARK_UI }, tokenColors: [...asRules(darkPlus), ...DARK_TEXTMATE, ...DARK_MONARCH, ...DARK_SEMANTIC] }
dark.settings = undefined
const light: any = { ...lightPlus, name: 'majing-light', type: 'light', colors: { ...(lightPlus as any).colors, 'editor.background': '#ffffff' }, tokenColors: [...asRules(lightPlus), ...LIGHT_MONARCH, ...LIGHT_SEMANTIC] }
light.settings = undefined

const highlighter = await createHighlighterCore({
  themes: [dark, light],
  langs: [langPython, langShell, langJson, langYaml, langC, langJs, langTs],
  engine: createJavaScriptRegexEngine({ forgiving: true }),
})
shikiToMonaco(highlighter, monaco)

export const themeOf = (isDark: boolean) => (isDark ? 'majing-dark' : 'majing-light')
