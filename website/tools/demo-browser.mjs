// 用系统自带的 Edge（无头）打开工具箱演示界面，像人一样移动鼠标、点击、拖文件。给 record-demos.mjs 用。
import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, existsSync, statSync } from 'node:fs';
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
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.png': 'image/png',
  '.webp': 'image/webp',
};
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export function serve(root) {
  const server = createServer((req, res) => {
    const file = normalize(join(root, decodeURIComponent(new URL(req.url, 'http://x').pathname)));
    if (!file.startsWith(normalize(root)) || !existsSync(file) || !statSync(file).isFile())
      return res.writeHead(404).end();
    res.writeHead(200, { 'content-type': MIME[extname(file)] || 'application/octet-stream' }).end(readFileSync(file));
  });
  return new Promise((r) =>
    server.listen(0, '127.0.0.1', () =>
      r({ url: `http://127.0.0.1:${server.address().port}`, close: () => server.close() })
    )
  );
}

// 画在页面里的鼠标指针（无头模式没有真指针）：跟着真实的鼠标事件走，点下去有一圈波纹；拖文件时旁边带一个文件牌。
const POINTER = `(() => {
  const add = () => {
    if (!document.body || document.getElementById('__cur')) return;
    const c = document.createElement('div'); c.id = '__cur';
    c.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;will-change:transform;transform:translate(-99px,-99px)';
    c.innerHTML = '<i style="position:absolute;left:-15px;top:-15px;width:30px;height:30px;border-radius:50%;background:#5db7fd;opacity:0"></i><svg width="24" height="28" viewBox="0 0 24 28" style="position:absolute;left:-2px;top:-2px;transform-origin:2px 2px;transition:transform .12s;filter:drop-shadow(0 2px 3px rgb(0 0 0/.35))"><path d="M2 2v19.5l5-4.6 3.3 7.6 3.7-1.6-3.3-7.4 6.8-.6z" fill="#111" stroke="#fff" stroke-width="1.7" stroke-linejoin="round"/></svg><b style="display:none;position:absolute;left:18px;top:14px;white-space:nowrap;padding:7px 12px;border-radius:9px;background:#0d6ed6;color:#fff;font:600 13px system-ui,Microsoft YaHei UI;box-shadow:0 8px 22px -6px rgb(0 0 0/.5)"></b>';
    document.body.append(c);
    const [ring, svg, tag] = c.children;
    addEventListener('mousemove', (e) => { c.style.transform = 'translate(' + e.clientX + 'px,' + e.clientY + 'px)' }, true);
    addEventListener('mousedown', () => { svg.style.transform = 'scale(.84)'; ring.animate([{ opacity: .55, transform: 'scale(.3)' }, { opacity: 0, transform: 'scale(1.5)' }], { duration: 480, easing: 'ease-out' }) }, true);
    addEventListener('mouseup', () => { svg.style.transform = '' }, true);
    window.__tag = (t) => { tag.textContent = t || ''; tag.style.display = t ? 'block' : 'none' };
  };
  addEventListener('DOMContentLoaded', add); add();
})()`;

// 慢放：把页面里的计时器、时钟和动画一起放慢，截图跟得上，合成时再还原成正常速度
const SLOW = `(() => {
  const real = performance.now.bind(performance), day = Date.now() - real();
  let k = 1, r0 = 0, v0 = 0;
  const now = () => v0 + (real() - r0) / k;
  const st = window.setTimeout, si = window.setInterval, raf = window.requestAnimationFrame;
  window.setTimeout = (f, d = 0, ...a) => st(f, d * k, ...a);
  window.setInterval = (f, d = 0, ...a) => si(f, d * k, ...a);
  window.requestAnimationFrame = (f) => raf(() => f(now()));
  performance.now = now; Date.now = () => Math.floor(day + now());
  window.__slow = (n) => { v0 = now(); r0 = real(); k = n };
})()`;

export async function openBrowser() {
  const profile = mkdtempSync(join(tmpdir(), 'coderbox-demo-'));
  const proc = spawn(
    EDGE,
    [
      '--headless=new',
      '--remote-debugging-port=0',
      `--user-data-dir=${profile}`,
      '--no-first-run',
      '--hide-scrollbars',
      '--force-color-profile=srgb',
      'about:blank',
    ],
    { stdio: 'ignore' }
  );
  const portFile = join(profile, 'DevToolsActivePort');
  for (let i = 0; i < 100 && !existsSync(portFile); i++) await sleep(100);
  await sleep(200);
  const port = readFileSync(portFile, 'utf8').split('\n')[0];
  return {
    async page(url, { width, height, dark, scale = 2 }) {
      const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: 'PUT' })).json();
      const ws = new WebSocket(target.webSocketDebuggerUrl);
      await new Promise((r) => (ws.onopen = r));
      let id = 0;
      const pending = new Map();
      ws.onmessage = ({ data }) => {
        const m = JSON.parse(data);
        if (m.id) {
          const p = pending.get(m.id);
          pending.delete(m.id);
          if (m.error) p.no(new Error(m.error.message));
          else p.ok(m.result);
        }
      };
      const send = (method, params = {}) =>
        new Promise((ok, no) => {
          pending.set(++id, { ok, no });
          ws.send(JSON.stringify({ id, method, params }));
        });
      const js = async (expression) => {
        const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
        if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
        return r.result.value;
      };
      await send('Page.enable');
      // Edge 启动十几秒后会把页面切到后台，页面就被降速了；让它一直当自己在前台
      await send('Emulation.setFocusEmulationEnabled', { enabled: true });
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: false });
      await send('Emulation.setEmulatedMedia', {
        features: [{ name: 'prefers-color-scheme', value: dark ? 'dark' : 'light' }],
      });
      await send('Page.addScriptToEvaluateOnNewDocument', { source: SLOW });
      await send('Page.addScriptToEvaluateOnNewDocument', { source: POINTER });
      const u = new URL(url);
      u.searchParams.set('nosplash', '1');
      if (dark) u.searchParams.set('dark', '1');
      await send('Page.navigate', { url: u.href });
      await sleep(3200);

      let pace = 1;
      const wait = (ms) => sleep(ms * pace);
      let at = [width / 2, height / 2];
      const mouse = (type, extra = {}) => send('Input.dispatchMouseEvent', { type, x: at[0], y: at[1], ...extra });
      // 目标可以是坐标，也可以是一段返回元素的 JS；取元素中心
      const locate = async (t) => {
        if (Array.isArray(t)) return t;
        const p = await js(
          `(() => { const e = ${t}; if (!e) return null; const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })()`
        );
        if (!p) throw new Error('找不到：' + t);
        return p;
      };
      const move = async (t, ms = 650, button) => {
        const to = await locate(t),
          from = at,
          t0 = performance.now();
        // 走一点弧线，起步和停下都放慢
        const bend = Math.min(26, Math.hypot(to[0] - from[0], to[1] - from[1]) * 0.09);
        for (;;) {
          const k = Math.min(1, (performance.now() - t0) / (ms * pace)),
            e = k < 0.5 ? 4 * k ** 3 : 1 - (-2 * k + 2) ** 3 / 2;
          at = [from[0] + (to[0] - from[0]) * e, from[1] + (to[1] - from[1]) * e - Math.sin(Math.PI * e) * bend];
          await mouse('mouseMoved', button ? { button, buttons: 1 } : {});
          if (k === 1) break;
          await sleep(12);
        }
      };
      const click = async (t, ms, button = 'left') => {
        if (t) {
          await move(t, ms);
          await wait(130);
        }
        await mouse('mousePressed', { button, buttons: button === 'left' ? 1 : 2, clickCount: 1 });
        await wait(90);
        await mouse('mouseReleased', { button, clickCount: 1 });
      };
      return {
        js,
        move,
        click,
        sleep: wait,
        slow: async (n) => {
          await send('Animation.enable');
          await send('Animation.setPlaybackRate', { playbackRate: 1 / n });
          await js(`window.__slow(${n})`);
          pace = n;
        },
        resize: (w, h) =>
          send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: scale, mobile: false }),
        place: async (p) => {
          at = p;
          await mouse('mouseMoved');
        },
        tag: (t) => js(`window.__tag(${JSON.stringify(t || '')})`),
        emit: (type, data) => js(`window.__emit(${JSON.stringify(type)}, ${JSON.stringify(data)})`),
        shot: async ([x, y, width, height]) =>
          Buffer.from(
            (
              await send('Page.captureScreenshot', {
                format: 'jpeg',
                quality: 95,
                optimizeForSpeed: true,
                clip: { x, y, width, height, scale: 1 },
              })
            ).data,
            'base64'
          ),
        close: async () => {
          await fetch(`http://127.0.0.1:${port}/json/close/${target.id}`);
          ws.close();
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
