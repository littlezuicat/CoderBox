// 用系统自带的 Edge（无头）打开网页，直接走调试协议，不需要额外依赖。给 record-hero.mjs 用，也可以拿来截图检查页面。
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { extname, join, normalize } from 'node:path';

const EDGE =
  process.env.EDGE_PATH ||
  [
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  ].find(existsSync);
const MIME = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.svg': 'image/svg+xml',
  '.json': 'application/json',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.webp': 'image/webp',
  '.mp4': 'video/mp4',
};
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// extra：额外的网址 → 本地文件，用来把录制用的桌面页和演示界面放在同一个站点下
export function serve(root, extra = {}) {
  const server = createServer((req, res) => {
    const path = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    let file = extra[path] || normalize(join(root, path));
    if (!extra[path] && !file.startsWith(normalize(root))) return res.writeHead(404).end();
    if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html');
    if (!existsSync(file)) return res.writeHead(404).end();
    const body = readFileSync(file);
    const type = MIME[extname(file)] || 'application/octet-stream';
    const range = /bytes=(\d+)-(\d*)/.exec(req.headers.range || '');
    if (!range) return res.writeHead(200, { 'content-type': type, 'accept-ranges': 'bytes' }).end(body);
    const from = +range[1],
      to = range[2] ? +range[2] : body.length - 1;
    res
      .writeHead(206, { 'content-type': type, 'content-range': `bytes ${from}-${to}/${body.length}` })
      .end(body.subarray(from, to + 1));
  });
  return new Promise((r) =>
    server.listen(0, '127.0.0.1', () =>
      r({ url: `http://127.0.0.1:${server.address().port}`, close: () => server.close() })
    )
  );
}

export async function openBrowser() {
  // 自己挑空闲端口：浏览器随机到的端口可能在 fetch 的禁用名单里
  const probe = createServer().listen(0, '127.0.0.1');
  await new Promise((r) => probe.once('listening', r));
  const { port } = probe.address();
  await new Promise((r) => probe.close(r));
  const profile = mkdtempSync(join(tmpdir(), 'coderbox-demo-'));
  const proc = spawn(
    EDGE,
    [
      '--headless=new',
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${profile}`,
      '--no-first-run',
      // 不登录 Windows 账号、不装扩展：不然会弹同步确认和扩展欢迎页，把录制的页面挤到后台，截图就卡死
      '--disable-sync',
      '--disable-extensions',
      '--disable-features=msImplicitSignin',
      '--hide-scrollbars',
      '--force-color-profile=srgb',
      'about:blank',
    ],
    { stdio: 'ignore' }
  );
  for (let i = 0; ; i++) {
    try {
      await fetch(`http://127.0.0.1:${port}/json/version`);
      break;
    } catch (e) {
      if (i > 100) throw e;
      await sleep(100);
    }
  }
  return {
    // init：每个文档（含 iframe）加载前先跑的脚本
    async page(url, { width, height, dark = false, scale = 2, init }) {
      const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
      const ws = new WebSocket(target.webSocketDebuggerUrl);
      await new Promise((r) => (ws.onopen = r));
      let id = 0;
      const pending = new Map();
      ws.onmessage = ({ data }) => {
        const m = JSON.parse(data);
        const p = m.id && pending.get(m.id);
        if (!p) return;
        pending.delete(m.id);
        if (m.error) p.no(new Error(m.error.message));
        else p.ok(m.result);
      };
      const send = (method, params = {}) =>
        new Promise((ok, no) => {
          pending.set(++id, { ok, no });
          ws.send(JSON.stringify({ id, method, params }));
        });
      await send('Page.enable');
      // Edge 启动十几秒后会把页面切到后台，页面就被降速了；让它一直当自己在前台
      await send('Emulation.setFocusEmulationEnabled', { enabled: true });
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: false });
      await send('Emulation.setEmulatedMedia', {
        features: [{ name: 'prefers-color-scheme', value: dark ? 'dark' : 'light' }],
      });
      if (init) await send('Page.addScriptToEvaluateOnNewDocument', { source: init });
      await send('Page.navigate', { url });
      return {
        send,
        async js(expression) {
          const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
          if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
          return r.result.value;
        },
        async shot() {
          const { data } = await send('Page.captureScreenshot', {
            format: 'jpeg',
            quality: 96,
            optimizeForSpeed: true,
          });
          return Buffer.from(data, 'base64');
        },
      };
    },
    async close() {
      const gone = new Promise((r) => proc.once('exit', r));
      try {
        const { webSocketDebuggerUrl } = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
        const ws = new WebSocket(webSocketDebuggerUrl);
        await new Promise((r) => (ws.onopen = r));
        ws.send(JSON.stringify({ id: 1, method: 'Browser.close' }));
      } catch {
        proc.kill();
      }
      await Promise.race([gone, sleep(4000)]);
      try {
        rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
      } catch {
        /* 系统稍后会清理临时目录 */
      }
    },
  };
}
