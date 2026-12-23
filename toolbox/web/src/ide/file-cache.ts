// 小文件内容缓存：代码、配置这种几十 KB 的文本文件，点开时不用再等服务器——先用缓存秒开，后台再读一次校对。
// 来源有三处：① 打开过的文件；② 保存过的文件；③ 鼠标停在文件树里某个文件上时提前读的那一个（按下到松开、手停下来的那点时间，正好够读完）。
// 容量有上限（500 个文件 / 4000 万字符，最久没用的先丢），只放文本类文件、单个不超过 256 KB。

import { api } from '../bridge'

export type Cached = { text: string; enc: string; size: number; mtime: number; rev?: string }
const MAX_FILE = 256 * 1024
const MAX_ENTRIES = 500
const MAX_CHARS = 40_000_000

const cache = new Map<string, Cached>()       // Map 按插入顺序，重新放进去 = 最近用过
let chars = 0
const key = (alias: string, path: string) => alias + '\u0000' + path

const TEXT_EXT = /\.(py|pyi|js|jsx|mjs|cjs|ts|tsx|json|jsonc|yaml|yml|toml|ini|cfg|conf|md|markdown|txt|rst|sh|bash|zsh|c|h|cc|cpp|hpp|cu|cuh|java|go|rs|rb|php|lua|sql|html|htm|css|scss|xml|env|cmake|mk|service|gitignore|dockerignore|log|out|csv|tsv|tex|bib|diff|patch)$/i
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

/** 正在读、还没回来的文件。打开和提前读共用一次请求，不重复读。 */
const flying = new Map<string, Promise<any>>()
const readAt = new Map<string, number>()
/** 从服务器读一个文本文件。同一个文件正在读就等那一次。 */
export function readRemote(alias: string, path: string): Promise<any> {
  const k = key(alias, path), had = flying.get(k)
  if (had) return had
  const name = path.split('/').pop() || ''
  const p = Promise.resolve(api.ssh_read_file(alias, path)).then((r: any) => {
    if (r?.ok && isCacheable(name)) { putCached(alias, path, { text: r.text, enc: r.encoding, size: r.size ?? r.text.length, mtime: r.mtime ?? 0, rev: r.rev }); readAt.set(k, Date.now()) }
    return r
  }).finally(() => { if (flying.get(k) === p) flying.delete(k) })
  flying.set(k, p)
  return p
}
/** 刚读过（几秒内）：打开时不用再校对一遍。 */
export const isFresh = (alias: string, path: string) => Date.now() - (readAt.get(key(alias, path)) || 0) < 4000
let ahead = 0
/** 鼠标停在一个小文本文件上：提前读回来。手上已经有两个在读就算了。 */
export function readAhead(alias: string, path: string, size: number) {
  const name = path.split('/').pop() || ''
  if (ahead >= 2 || !size || !isCacheable(name, size) || isFresh(alias, path) || flying.has(key(alias, path))) return
  ahead++
  void readRemote(alias, path).catch(() => { /* 提前读不到就等点开时再说 */ }).finally(() => { ahead-- })
}
