// 模糊匹配：输入的字符按顺序出现就算命中；连着的、在单词开头的、落在文件名里的排前面。
const boundary = (s: string, i: number) => i === 0 || /[\/_\-. ]/.test(s[i - 1]) || (s[i] >= 'A' && s[i] <= 'Z' && s[i - 1] >= 'a' && s[i - 1] <= 'z')

/** 分数越大越像；完全对不上返回 -1。q 要先转成小写、去掉空格。 */
export function score(text: string, q: string): number {
  if (!q) return 0
  const low = text.toLowerCase()
  const slash = low.lastIndexOf('/') + 1
  const name = low.indexOf(q, slash)                     // 整段出现在文件名里：最像
  if (name >= 0) return 1000 - (name - slash) * 2 + (boundary(text, name) ? 60 : 0) - (low.length - slash) * 0.5 - slash * 0.1
  const any = low.indexOf(q)
  if (any >= 0) return 600 + (boundary(text, any) ? 40 : 0) - low.length * 0.3
  let i = 0, run = 0, s = 0
  for (const ch of q) {
    const j = low.indexOf(ch, i)
    if (j < 0) return -1
    run = j === i ? run + 1 : 0
    s += 2 + run * 6 + (boundary(text, j) ? 10 : 0) + (j >= slash ? 3 : 0)
    i = j + 1
  }
  return s - low.length * 0.1
}
export function matchFiles(files: string[], input: string, limit: number): string[] {
  const q = input.toLowerCase().replace(/\s+/g, '')
  if (!q) return files.slice(0, limit)
  const out: [number, string][] = []
  for (const f of files) { const s = score(f, q); if (s >= 0) out.push([s, f]) }
  return out.sort((a, b) => b[0] - a[0] || a[1].length - b[1].length).slice(0, limit).map((x) => x[1])
}
