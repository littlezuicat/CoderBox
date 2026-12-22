// 小文件内容缓存：代码、配置这种几十 KB 的文本文件，点开时不用再等服务器——先用缓存秒开，后台再读一次校对。
// 来源有三处：① 打开过的文件；② 保存过的文件；③ 文件树里展开着的文件夹，里面的小文件在后台悄悄预读（最多同时读 2 个）。
// 容量有上限（500 个文件 / 4000 万字符，最久没用的先丢），只放文本类文件、单个不超过 256 KB。

export type Cached = { text: string; enc: string; size: number; mtime: number; rev?: string }
const MAX_FILE = 256 * 1024
const MAX_ENTRIES = 500
const MAX_CHARS = 40_000_000

const cache = new Map<string, Cached>()       // Map 按插入顺序，重新放进去 = 最近用过
let chars = 0
const key = (alias: string, path: string) => alias + '\u0000' + path

const TEXT_EXT = /\.(py|pyi|js|jsx|mjs|cjs|ts|tsx|json|jsonc|yaml|yml|toml|ini|cfg|conf|md|markdown|txt|rst|sh|bash|zsh|c|h|cc|cpp|hpp|cu|cuh|java|go|rs|rb|php|lua|sql|html|htm|css|scss|xml|env|cmake|mk|service|gitignore|dockerignore)$/i
const TEXT_NAME = /^(Dockerfile|Makefile|README|LICENSE|CMakeLists\.txt|requirements.*\.txt|\.bashrc|\.zshrc|\.profile|\.gitignore|\.env)$/i
export const isCacheable = (name: string, size?: number) => (TEXT_EXT.test(name) || TEXT_NAME.test(name)) && (size === undefined || size <= MAX_FILE)

export function getCached(alias: string, path: string): Cached | undefined {
  const k = key(alias, path), v = cache.get(k)
  if (v) { cache.delete(k); cache.set(k, v) }
  return v
}
export function putCached(alias: string, path: string, v: Cached) {
  if (v.text.length > MAX_FILE) return
  const k = key(alias, path), old = cache.get(k)
  if (old) { chars -= old.text.length; cache.delete(k) }
  cache.set(k, v); chars += v.text.length
  while (cache.size > MAX_ENTRIES || chars > MAX_CHARS) {
    const first = cache.keys().next().value as string | undefined
    if (first === undefined) break
    chars -= cache.get(first)!.text.length; cache.delete(first)
  }
}
export function dropCached(alias: string, path: string, prefix = false) {
  const k = key(alias, path)
  for (const [kk, v] of [...cache]) if (kk === k || (prefix && kk.startsWith(k + '/'))) { chars -= v.text.length; cache.delete(kk) }
}
