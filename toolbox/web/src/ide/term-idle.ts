// 判断终端是不是停在提示符上（脚本跑完了没有）：看上次敲命令时那一行的开头，和现在光标所在行的开头是不是同一种提示符。
// 目录变了提示符后半截会变，所以只比开头那一段（root@gpu、(sr)、➜ 这种）。拿不准就当还在忙，另开一个会话，绝不往正在跑的程序里送字。
const WIN = /^(?:\(.+?\) )?[A-Za-z]:\\.*>\s*$/

/** lines：终端里从上到下的整行（自动折行的已拼好）；cmd：上次送进去的命令；cur：光标所在的整行。 */
export function atPrompt(lines: string[], cmd: string, cur: string) {
  if (!cur.trim()) return false
  let prompt = ''
  for (let i = lines.length - 1; i >= 0 && !prompt; i--) { const at = lines[i].indexOf(cmd); if (at > 0) prompt = lines[i].slice(0, at).trimStart() }
  if (!prompt.trim()) return false
  if (WIN.test(prompt)) return WIN.test(cur)
  const head = prompt.match(/^\([^)]+\)|^[^\s:]+/)?.[0] || ''
  return cur.trimStart().startsWith(head) && !/^[A-Za-z]{1,3}$/.test(head) && !cur.includes(cmd)
}
