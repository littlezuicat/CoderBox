// 日志原文 → 看得懂的文字：去掉颜色码；进度条（tqdm）每刷新一次就写一段「\r…」，一行里只留最后那次
const CODES = /\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]/g

export function cleanLog(raw: string): string {
  return raw.replace(CODES, '').split('\n').map((line) => {
    const l = line.replace(/\r+$/, '')
    return l.slice(l.lastIndexOf('\r') + 1)
  }).join('\n')
}
