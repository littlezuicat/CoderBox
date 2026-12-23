// The desktop client uses the same xterm.js 6.0.0 and FitAddon 0.11.0.
const container = document.getElementById('terminal');
const terminal = new Terminal({
  allowProposedApi: true,
  cursorBlink: true,
  fontFamily: 'monospace',
  fontSize: 13,
  scrollback: 3000,
  theme: { background: '#101318', foreground: '#e6edf3' },
  linkHandler: { activate() {} },
});
const fit = new FitAddon.FitAddon();
terminal.loadAddon(fit);
terminal.open(container);
container.addEventListener('click', () => terminal.focus());

let ctrl = false;
const send = (type, data) => MajingTerminal.postMessage(JSON.stringify({ type, data }));
terminal.onResize(({ cols, rows }) => send('resize', [cols, rows]));
terminal.onData(data => {
  if (ctrl) {
    const key = data.toUpperCase().charCodeAt(0);
    if (data.length === 1 && key >= 64 && key <= 95) data = String.fromCharCode(key - 64);
    if (data.length === 1) {
      ctrl = false;
      send('ctrl', false);
    }
  }
  send('input', data);
});
terminal.onBinary(data => send('binary', btoa(data)));
terminal.parser.registerOscHandler(52, () => true);

window.majingTerminal = {
  write(base64, id) {
    terminal.write(Uint8Array.from(atob(base64), char => char.charCodeAt(0)), () => send('written', id));
  },
  reset() {
    ctrl = false;
    send('ctrl', false);
    terminal.reset();
  },
  // 只填进命令行，不回车
  type(text) {
    terminal.paste(text);
    terminal.focus();
  },
  fontSize(size) {
    terminal.options.fontSize = size;
    refit();
  },
  key(key) {
    const cursorPrefix = terminal.modes.applicationCursorKeysMode ? '\x1bO' : '\x1b[';
    const keys = { Esc: '\x1b', Tab: '\t', '↑': cursorPrefix + 'A', '↓': cursorPrefix + 'B',
      '→': cursorPrefix + 'C', '←': cursorPrefix + 'D' };
    if (key === 'Ctrl') {
      ctrl = !ctrl;
      send('ctrl', ctrl);
    } else if (keys[key]) {
      send('input', keys[key]);
    }
  },
};

// 界面切走时网页会被摘下来，大小变成 0，别跟着把终端缩没了
const refit = () => { if (container.clientWidth > 80 && container.clientHeight > 40) fit.fit(); };
new ResizeObserver(refit).observe(container);
refit();
send('ready', [terminal.cols, terminal.rows]);
