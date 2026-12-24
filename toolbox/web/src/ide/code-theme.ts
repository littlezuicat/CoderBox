// 代码配色：完全照 VSCode 自带的 Dark Modern / Light Modern（2026-12-23 用户定的，别凭眼睛调）。
// Python 的分类按 VSCode + Pylance 实际渲染出来的结果对过，逐词比对的办法见 docs/主机页与编辑器.md。只有深色底色是工具箱自己的（EDITOR_DARK）。
// 它比 VSCode 的底色浅，同样的字色会显得暗，所以深色下的注释、关键字、字符串提亮到和 VSCode 里一样的对比度（2026-12-24 用户定的）：
// 注释 6a9955 → 73a55c，关键字 569cd6 → 5da8e7，控制关键字 c586c0 → d491cf，字符串 ce9178 → de9c82。
// 白字（普通文字、符号、运算符）统一 e6e6e6：按同样算法是 dbdbdb，但提过一次后用户仍嫌白字不显眼，所以再亮一点，别改回 cccccc / d4d4d4。其余仍是原值：变量、函数名本来够亮，再提会发白。
import { monaco } from './monaco'

/** 深色编辑器的底色：比旁边的面板 #282A36 暗一点点，字更清楚（2026-12-24 用户要的“稍微压暗、不突兀”） */
export const EDITOR_DARK = '#23252F'

// 名字 → [深色, 浅色]。py 开头的同时给语义着色用（见 pyls.ts 的 SEM）
const C: Record<string, [string, string]> = {
  '': ['e6e6e6', '3b3b3b'], identifier: ['e6e6e6', '3b3b3b'],
  comment: ['73a55c', '008000'], string: ['de9c82', 'a31515'], number: ['b5cea8', '098658'], regexp: ['d16969', '811f3f'],
  keyword: ['5da8e7', '0000ff'], 'keyword.flow': ['d491cf', 'af00db'], operator: ['e6e6e6', '000000'], delimiter: ['e6e6e6', '3b3b3b'],
  type: ['4ec9b0', '267f99'], 'type.yaml': ['5da8e7', '800000'], 'type.identifier': ['4ec9b0', '267f99'], variable: ['9cdcfe', '001080'], 'variable.predefined': ['9cdcfe', '001080'],
  'string.escape': ['d7ba7d', 'ee0000'], 'string.fmt': ['5da8e7', '0000ff'], fmt: ['5da8e7', '0000ff'], 'number.unit': ['5da8e7', '0000ff'],
  'regexp.group': ['de9c82', 'd16969'], 'regexp.quant': ['d7ba7d', '000000'], 'regexp.escape': ['d7ba7d', 'ee0000'], 'regexp.or': ['e6e6e6', '000000'], 'regexp.name': ['5da8e7', '800000'],
  pyclass: ['4ec9b0', '267f99'], pyfunc: ['dcdcaa', '795e26'], pyvar: ['9cdcfe', '001080'], pyconst: ['4fc1ff', '0070c1'], pyplain: ['e6e6e6', '3b3b3b'],
}
// Monaco 自带深色主题里更具体的几条（JSON、HTML、CSS…）也是这几种颜色，跟着提亮
const DARK_MORE = [...['constant', 'tag', 'metatag.html', 'metatag.xml', 'keyword.flow.scss'].map((token) => ({ token, foreground: '5da8e7' })),
  ...['string.value.json', 'attribute.value', 'keyword.json', 'meta.tag'].map((token) => ({ token, foreground: 'de9c82' }))]
const rules = (i: 0 | 1) => Object.entries(C).map(([token, c]) => ({ token, foreground: c[i] }))

monaco.editor.defineTheme('majing-dark', {
  base: 'vs-dark', inherit: true, rules: [...rules(0), ...DARK_MORE],
  colors: {
    'editor.background': EDITOR_DARK, 'editorGutter.background': EDITOR_DARK, 'editorWidget.background': '#2E303D', 'editorSuggestWidget.background': '#2E303D',
    'editor.foreground': '#e6e6e6', 'editor.lineHighlightBackground': '#ffffff0c', 'editor.lineHighlightBorder': '#00000000',
    'editorLineNumber.foreground': '#6e7681', 'editorLineNumber.activeForeground': '#cccccc', 'editorIndentGuide.background1': '#404040', 'editorIndentGuide.activeBackground1': '#707070',
    'editor.selectionBackground': '#264f78', 'editor.inactiveSelectionBackground': '#3a3d41', 'editor.selectionHighlightBackground': '#add6ff26', 'editor.wordHighlightBackground': '#575757b8',
    'editorBracketHighlight.foreground1': '#ffd700', 'editorBracketHighlight.foreground2': '#da70d6', 'editorBracketHighlight.foreground3': '#179fff',
    'editorCursor.foreground': '#aeafad', 'editorError.foreground': '#f14c4c', 'editorWarning.foreground': '#cca700',
    'editorSuggestWidget.selectedBackground': '#04395e', 'editorSuggestWidget.highlightForeground': '#2aaaff', 'editorSuggestWidget.focusHighlightForeground': '#2aaaff',
  },
})
monaco.editor.defineTheme('majing-light', {
  base: 'vs', inherit: true, rules: rules(1),
  colors: {
    'editor.background': '#ffffff', 'editor.foreground': '#3b3b3b', 'editor.lineHighlightBorder': '#00000000', 'editor.lineHighlightBackground': '#0000000a',
    'editorLineNumber.foreground': '#6e7681', 'editorLineNumber.activeForeground': '#171184', 'editorIndentGuide.background1': '#d3d3d3', 'editorIndentGuide.activeBackground1': '#939393',
    'editor.inactiveSelectionBackground': '#e5ebf1', 'editor.selectionHighlightBackground': '#add6ff80',
    'editorBracketHighlight.foreground1': '#0431fa', 'editorBracketHighlight.foreground2': '#319331', 'editorBracketHighlight.foreground3': '#7b3814',
    'editorWidget.background': '#f8f8f8', 'editorSuggestWidget.background': '#f8f8f8',
  },
})
