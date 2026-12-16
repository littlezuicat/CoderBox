// 小文件内容缓存：代码、配置这种几十 KB 的文本文件，点开时不用再等服务器——先用缓存秒开，后台再读一次校对。
// 来源有三处：① 打开过的文件；② 保存过的文件；③ 文件树里展开着的文件夹，里面的小文件在后台悄悄预读（最多同时读 2 个）。
// 容量有上限（500 个文件 / 4000 万字符，最久没用的先丢），只放文本类文件、单个不超过 256 KB。
import { api } from '../bridge'

export type Cached = { text: string; enc: string; size: number; mtime: number }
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

// ---- 后台预读
type Job = { alias: string; path: string; size: number; mtime: number }
const queue: Job[] = []
const pending = new Set<string>()
let running = 0
function pump() {
  while (running < 2 && queue.length) {
    const j = queue.shift()!
    running++
    api.ssh_read_file(j.alias, j.path).then((r: any) => {
      if (r?.ok && typeof r.text === 'string') putCached(j.alias, j.path, { text: r.text, enc: r.encoding || 'utf-8', size: r.size ?? j.size, mtime: r.mtime ?? j.mtime })
    }).catch(() => {}).finally(() => { running--; pending.delete(key(j.alias, j.path)); pump() })
  }
}
/** 文件夹里的小文本文件，没缓存（或文件变了）的排进后台预读队列。每个文件夹最多 40 个，整个队列最多 120 个。 */
export function prefetchFiles(alias: string, dir: string, entries: { name: string; dir: boolean; size: number; mtime: number }[]) {
  let n = 0
  for (const e of entries) {
    if (e.dir || !isCacheable(e.name, e.size) || n >= 40 || queue.length >= 120) continue
    const path = (dir.endsWith('/') ? dir : dir + '/') + e.name
    const k = key(alias, path), c = cache.get(k)
    if (pending.has(k) || (c && c.size === e.size && Math.abs(c.mtime - e.mtime) < 2)) continue
    pending.add(k); queue.push({ alias, path, size: e.size, mtime: e.mtime }); n++
  }
  pump()
}
