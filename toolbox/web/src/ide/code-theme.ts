// 代码配色：完全照 VSCode 自带的 Dark Modern / Light Modern（2026-12-23 用户定的，别再自己调亮）。
// Python 的分类按 VSCode + Pylance 实际渲染出来的结果对过，逐词比对的办法见 docs/主机页与编辑器.md。只有深色底色用工具箱自己的面板色。
import { monaco } from './monaco'

// 名字 → [深色, 浅色]。py 开头的同时给语义着色用（见 pyls.ts 的 SEM）
const C: Record<string, [string, string]> = {
  '': ['cccccc', '3b3b3b'], identifier: ['cccccc', '3b3b3b'],
  comment: ['6a9955', '008000'], string: ['ce9178', 'a31515'], number: ['b5cea8', '098658'], regexp: ['d16969', '811f3f'],
  keyword: ['569cd6', '0000ff'], 'keyword.flow': ['c586c0', 'af00db'], operator: ['d4d4d4', '000000'], delimiter: ['cccccc', '3b3b3b'],
  type: ['4ec9b0', '267f99'], 'type.yaml': ['569cd6', '800000'], 'type.identifier': ['4ec9b0', '267f99'], variable: ['9cdcfe', '001080'], 'variable.predefined': ['9cdcfe', '001080'],
  'string.escape': ['d7ba7d', 'ee0000'], 'string.fmt': ['569cd6', '0000ff'], fmt: ['569cd6', '0000ff'], 'number.unit': ['569cd6', '0000ff'],
  'regexp.group': ['ce9178', 'd16969'], 'regexp.quant': ['d7ba7d', '000000'], 'regexp.escape': ['d7ba7d', 'ee0000'], 'regexp.or': ['d4d4d4', '000000'], 'regexp.name': ['569cd6', '800000'],
  pyclass: ['4ec9b0', '267f99'], pyfunc: ['dcdcaa', '795e26'], pyvar: ['9cdcfe', '001080'], pyconst: ['4fc1ff', '0070c1'], pyplain: ['cccccc', '3b3b3b'],
}
const rules = (i: 0 | 1) => Object.entries(C).map(([token, c]) => ({ token, foreground: c[i] }))

monaco.editor.defineTheme('majing-dark', {
  base: 'vs-dark', inherit: true, rules: rules(0),
  colors: {
    'editor.background': '#282A36', 'editorGutter.background': '#282A36', 'editorWidget.background': '#2E303D', 'editorSuggestWidget.background': '#2E303D',
    'editor.foreground': '#cccccc', 'editor.lineHighlightBackground': '#ffffff0c', 'editor.lineHighlightBorder': '#00000000',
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
