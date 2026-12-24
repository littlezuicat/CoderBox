// 终端掉线重连不留痕迹：新会话开头那一堆（欢迎语、上次登录、切环境的命令和清屏）先写到一块看不见的屏幕上，
// 等提示符出来，只把提示符补到原来那一行。原来屏幕上的内容不动。
import { Terminal, type IBufferLine } from '@xterm/xterm'

const WIN = /^(\([^)]+\) )?(PS )?[A-Za-z]:\\[^>]*>/
// 上一个会话可能断在 vim、htop 里：还原光标、颜色、鼠标、粘贴模式和滚动范围
const RESET = '\x1b7\x1b[r\x1b8\x1b[0m\x1b(B\x1b>\x1b[?25h\x1b[?7h\x1b[4l\x1b[?1l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1004l\x1b[?1006l\x1b[?2004l'
const CLEARS = /\x1b\[2J/g

const put = (t: Terminal, d: string) => new Promise<void>((r) => t.write(d, r))

/** 一行里 [0, end) 的字连同颜色，重新写成转义序列 */
function paint(line: IBufferLine, end: number) {
  let out = '', last = ''
  for (let x = 0; x < end; x++) {
    const c = line.getCell(x)
    if (!c || !c.getWidth()) continue                       // 宽字符的后半格
    const color = (rgb: boolean, pal: boolean, v: number, k: number) => (rgb ? `;${k};2;${v >> 16};${(v >> 8) & 255};${v & 255}` : pal ? `;${k};5;${v}` : '')
    const s = '0' + (c.isBold() ? ';1' : '') + (c.isDim() ? ';2' : '') + (c.isItalic() ? ';3' : '') + (c.isUnderline() ? ';4' : '') + (c.isInverse() ? ';7' : '')
      + color(c.isFgRGB(), c.isFgPalette(), c.getFgColor(), 38) + color(c.isBgRGB(), c.isBgPalette(), c.getBgColor(), 48)
    if (s !== last) { out += `\x1b[${s}m`; last = s }
    out += c.getChars() || ' '
  }
  return out + '\x1b[0m'
}

/** 光标所在的这一整行（折行的合起来）：起始行号、文字 */
function current(t: Terminal) {
  const b = t.buffer.active, y = b.baseY + b.cursorY
  let from = y
  while (from > 0 && b.getLine(from)?.isWrapped) from--
  let text = ''
  for (let i = from; i <= y; i++) text += b.getLine(i)?.translateToString(false, 0, i === y ? b.cursorX : t.cols) || ''
  return { from, y, text }
}

export class Hush {
  private ghost: Terminal
  private raw = ''
  private late = ''                                           // 收尾那一瞬间又来的
  private busy = false
  private dead = false
  private at = 0
  private t0 = Date.now()
  private timer: number

  /** clears：后端和界面替用户敲了几条带清屏的命令，要等它们都跑完。reply：回答对方对终端的询问（不答的话 Windows 会卡几秒）。 */
  constructor(private term: Terminal, private clears: number, private reply: (d: string) => void, private done: () => void) {
    this.ghost = new Terminal({ cols: term.cols, rows: term.rows, scrollback: 200, allowProposedApi: true })
    this.ghost.onData(reply)
    this.timer = window.setInterval(() => {
      const wait = Date.now() - this.t0
      const ready = this.at && Date.now() - this.at > 400 && (this.raw.match(CLEARS)?.length || 0) >= this.clears
        && !!current(this.ghost).text.trim()                  // 光标那行有字才算提示符出来了：conda 初始化、.bashrc 慢的时候，欢迎语和提示符之间会停好一会儿
      if ((ready || wait > 8000) && this.raw) void this.finish()
    }, 50)
  }

  write(d: string) {
    if (this.busy) { this.late += d; return }
    this.at = Date.now(); this.raw += d; this.ghost.write(d)
  }

  private row() { const b = this.ghost.buffer.active; return current(this.ghost).from - b.baseY }
  private async quiet(moved: () => boolean) {
    const t = Date.now()
    while (!this.dead && Date.now() - t < 1500 && !(moved() && Date.now() - this.at > 150)) await new Promise((r) => window.setTimeout(r, 30))
  }

  /** Windows 按绝对行号输出，新会话总从最上面几行算起。在看不见的屏幕上敲几个空回车，把它的光标推到原来那一行，画面就不用跳。
   *  只在确定停在提示符、用户还没敲字时做。 */
  private async nudge() {
    const old = current(this.term), b = this.term.buffer.active, text = () => current(this.ghost).text.trimEnd()
    const name = text()
    if (this.ghost.buffer.active.type !== 'normal' || b.type !== 'normal' || !WIN.test(name) || !name.endsWith('>')) return
    const want = Math.min(this.term.rows - 1, old.text.startsWith(name) ? old.from - b.baseY : b.cursorY + (b.cursorX > 0 ? 1 : 0))
    const was = this.row()
    if (want - was < 1) return
    this.reply('\r')
    await this.quiet(() => this.row() > was)
    const step = this.row() - was
    const n = step > 0 && text() === name ? Math.floor((want - this.row()) / step) : 0
    if (n > 0) { const at = this.row() + n * step; this.reply('\r'.repeat(n)); await this.quiet(() => this.row() >= at && text() === name) }
  }

  resize(cols: number, rows: number) { this.ghost.resize(cols, rows) }

  /** 又断了、面板关了：什么也不写 */
  dispose() { this.dead = true; window.clearInterval(this.timer); this.ghost.dispose() }

  async finish() {
    window.clearInterval(this.timer)
    const { term, ghost } = this
    await put(ghost, '')
    if (!this.dead) await this.nudge()
    this.busy = true
    await put(ghost, '')
    await put(term, (term.buffer.active.type === 'alternate' ? '\x1b[?1049l' : '') + RESET)      // 不在备用屏幕时别发 1049l：光标会被弹回左上角
    if (this.dead) return
    if (ghost.buffer.active.type === 'alternate') await put(term, this.raw)      // 一登录就进 tmux 之类：那个画面要原样显示
    else {
      const next = current(ghost), old = current(term), b = ghost.buffer.active, name = next.text.trimEnd()
      const same = !!name && old.text.startsWith(name)         // 断开时就停在提示符上：原地换掉，看不出断过
      const up = old.y - old.from
      await put(term, same ? `${up ? `\x1b[${up}A` : ''}\r\x1b[J` : term.buffer.active.cursorX > 0 ? '\r\n' : '')
      if (this.raw.includes('\x1b[?9001h') || WIN.test(next.text)) {                // Windows 按绝对行号输出：光标要放到它以为的那一行，不然后面敲的字会错位
        const row = next.from - b.baseY + 1, now = term.buffer.active.cursorY + 1
        if (row > 0 && row !== now) await put(term, (now > row ? `\x1b[${term.rows};1H${'\n'.repeat(now - row)}` : '') + `\x1b[${row};1H`)
      }
      const modes = (this.raw.match(/\x1b\[\?[\d;]+[hl]/g) || []).filter((m) => !/\?(25|47|1047|1049)[hl]/.test(m)).join('')
      let line = ''
      for (let i = next.from; i <= next.y; i++) { const l = b.getLine(i); if (l) line += paint(l, i === next.y ? b.cursorX : ghost.cols) }
      await put(term, modes + line)
    }
    if (!this.dead) this.done()
    if (this.late) term.write(this.late)
    if (!this.dead) ghost.dispose()
  }
}
