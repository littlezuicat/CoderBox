// 把粘贴进来的 ssh 命令 / 共享命令拆成主机信息（规则和 py/majing/cli/c_hosts.py 的 parse_ssh_cmd 保持一致）


// ----------------------------------------------------------------------------------- 添加 / 编辑主机
// 解析一条 ssh 命令：ssh -p 2222 -i ~/.ssh/k user@host（也认 -l 用户、-o Port=/User=/HostName=/IdentityFile=、-p2222 连写、选项写在主机后面；-J/-L 等其它选项忽略）。认不出主机就返回 null。
export function parseSshCmd(text: string): { host: string; port: number; user: string; identity: string } | null {
  const toks = (text.trim().match(/"[^"]*"|'[^']*'|\S+/g) || []).map((t) => t.replace(/^["']|["']$/g, ''))
  if (!toks.length) return null
  let i = /^(.*[\/])?ssh(\.exe)?$/i.test(toks[0]) ? 1 : 0
  let host = '', port = 0, user = '', identity = ''
  const withArg = new Set(['-b', '-c', '-D', '-E', '-e', '-F', '-I', '-J', '-L', '-m', '-O', '-Q', '-R', '-S', '-W', '-w'])
  for (; i < toks.length; i++) {
    const t = toks[i]
    if (t.startsWith('-')) {
      const flag = t.slice(0, 2), rest = t.slice(2)
      const val = () => (rest || toks[++i] || '')
      if (flag === '-p') port = parseInt(val(), 10) || 0
      else if (flag === '-l') user = val()
      else if (flag === '-i') identity = val()
      else if (flag === '-o') {
        const m = /^(\w+)[= ]\s*(.*)$/.exec(val())
        if (m) { const k = m[1].toLowerCase(); if (k === 'port') port = parseInt(m[2], 10) || port; else if (k === 'user') user = m[2]; else if (k === 'hostname') host = host || m[2]; else if (k === 'identityfile') identity = m[2] }
      } else if (withArg.has(flag) && !rest) i++
      continue
    }
    if (host) break                                // 主机后面第一个不是选项的词，是要在远端执行的命令，不管它
    const m = /^(?:([^@]+)@)?(\[[^\]]+\]|[^:@\s]+)(?::(\d+))?$/.exec(t)
    if (!m) return null
    if (m[1]) user = m[1]
    host = m[2].replace(/^\[|\]$/g, '')
    if (m[3] && !port) port = parseInt(m[3], 10)    // 注意不能在这里结束：OpenSSH 允许选项写在主机后面（ssh user@host -p 2222）
  }
  return host ? { host, port: port || 22, user, identity } : null
}

// 彩蛋：兼容粘贴 `coderland -ssh <用户ID或用户名>`（不写在输入框提示里），识别后自动切为填主机备注、等待对方点击允许并自动配密钥
export function parseCoderlandShare(text: string): string | null {
  const m = /^\s*(?:coderland(?:\.exe)?)\s+(?:-ssh|--ssh|ssh)\s+([A-Za-z0-9][A-Za-z0-9._-]{0,31})\s*$/i.exec(text)
  return m ? m[1] : null
}
export const isTypingCoderland = (text: string) => /^\s*coderland(?:\.exe)?(?:\s+(?:--?s(?:s(?:h)?)?)?\s*)?$/i.test(text)

// ----------------------------------------------------------------------------------- 共享设备
// 解析主控页输入：支持 `coderland -ssh 482910374`、`coderland -ssh 用户名`、纯用户 ID 或码境用户名
export function parseShareTarget(text: string): string | null {
  const first = (text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)[0] || '').replace(/^(?:远控)?命令[:：\s]*/, '')
  if (!first) return null
  const id = first.replace(/[\s-]/g, '')
  if (/^\d{9}$/.test(id)) return id                 // 界面上三位一组显示，照着输「100 200 300」也认
  return parseCoderlandShare(first) || (/^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$/.test(first) ? first : null)
}
