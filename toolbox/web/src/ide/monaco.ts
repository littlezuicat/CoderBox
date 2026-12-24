// Monaco 编辑器（只用编辑器本体 + 常见语言的语法高亮；没有 VS Code 工作台那一整套）。第一次用到编辑器时才加载（见 ide-pane 里的 lazy）。
import 'monaco-editor/esm/vs/editor/editor.all'
import 'monaco-editor/esm/vs/editor/standalone/browser/referenceSearch/standaloneReferenceSearch'          // 找引用的面板
import 'monaco-editor/esm/vs/basic-languages/monaco.contribution'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'

;(self as any).MonacoEnvironment = { getWorker: () => new EditorWorker() }

// 悬浮框的样子照 VSCode：圆角、细边、系统字体、段落间距；底色跟主题走。“没有可用的快速修复”那一行用不上，去掉
const css = document.createElement('style')
css.textContent = `
.monaco-editor .monaco-hover { border-radius: 8px; border-color: rgba(128,128,128,.35); box-shadow: 0 0 12px rgba(0,0,0,.14); }
.monaco-editor .monaco-hover, .monaco-editor .monaco-hover .hover-contents:not(.marker) { font-family: "Segoe WPC", "Segoe UI", "PingFang SC", "Microsoft YaHei UI", sans-serif; }
.monaco-editor .monaco-hover p, .monaco-editor .monaco-hover ul, .monaco-editor .monaco-hover h2 { margin: 8px 0; }
.monaco-editor .monaco-hover ul { padding-left: 20px; }
.monaco-editor .monaco-hover ul p:first-child { margin-top: 0; }
.monaco-editor .monaco-hover hr { border-top-color: rgba(128,128,128,.25); }
.monaco-editor .monaco-hover [data-code] { margin: 0 0 8px; }
.monaco-editor .monaco-hover [data-code]:last-child { margin-bottom: 0; }
.monaco-editor .monaco-hover .hover-row.status-bar { display: none; }
`
document.head.appendChild(css)

export { monaco }

// 文件名 → Monaco 语言 id：先按整个文件名（Dockerfile、Makefile），再按扩展名
let byExt: Map<string, string> | null = null
let byName: Map<string, string> | null = null
const EXTRA: Record<string, string> = { '.sh': 'shell', '.bash': 'shell', '.zsh': 'shell', '.yml': 'yaml', '.yaml': 'yaml', '.toml': 'ini', '.conf': 'ini', '.cfg': 'ini', '.log': 'plaintext', '.txt': 'plaintext', '.jsonl': 'json', '.ipynb': 'json', '.cu': 'cpp', '.cuh': 'cpp', '.h': 'cpp', '.hpp': 'cpp' }
// 没有扩展名的点文件：Monaco 不认，会整篇当纯文本、一点颜色都没有。名单照 VSCode 的 Shell
const DOT: Record<string, string> = {
  shell: '.bashrc .bash_profile .bash_login .bash_logout .bash_aliases .profile .zshrc .zshenv .zprofile .zlogin .zlogout .xprofile .xsession .xsessionrc .kshrc .envrc pkgbuild apkbuild',
  ini: '.env .gitconfig .npmrc .editorconfig .pypirc .wgetrc', yaml: '.condarc .clang-format .clang-tidy',
}
function build() {
  byExt = new Map(); byName = new Map()
  for (const l of monaco.languages.getLanguages()) {
    for (const e of l.extensions || []) if (!byExt.has(e)) byExt.set(e.toLowerCase(), l.id)
    for (const n of l.filenames || []) byName.set(n.toLowerCase(), l.id)
  }
  for (const [k, v] of Object.entries(EXTRA)) byExt.set(k, v)
  for (const [k, v] of Object.entries(DOT)) for (const n of v.split(' ')) byName.set(n, k)
}
export function langOf(path: string): string {
  if (!byExt) build()
  const name = (path.split('/').pop() || path).toLowerCase()
  const hit = byName!.get(name)
  if (hit) return hit
  const i = name.lastIndexOf('.')
  return (i >= 0 && byExt!.get(name.slice(i))) || 'plaintext'
}
