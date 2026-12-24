// 做 README 里的图：首图和产品图，浅色深色各一版。画面都是工具箱的真界面（假数据），除了 LOGO 不用现成素材。
// 用法：npm run build:demo 之后 node tools/readme-media.mjs [名字…]，不写名字就全做；需要 Edge 和 ffmpeg。产物在 docs/images/。
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openBrowser, serve, sleep } from './demo-browser.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.OUT_DIR || join(HERE, '../../docs/images');
const DEMO = process.env.DEMO_DIR || join(HERE, '../public/demo');

const label = (t) => `document.querySelector('button[aria-label="${t}"]')`;
const labelStart = (t) => `document.querySelector('button[aria-label^="${t}"]')`;
const text = (t) =>
  `[...document.querySelectorAll('body *')].filter((e) => e.textContent.trim() === ${JSON.stringify(t)} && e.getBoundingClientRect().width).at(-1)`;
const front = `document.elementFromPoint(innerWidth / 2, innerHeight / 2).closest('.MuiDialog-paper, [role=dialog]')`;
const bubble = `[...document.querySelectorAll('.MuiPopover-paper, [role=dialog]')].filter((e) => e.getBoundingClientRect().width).at(-1)`;

// ---------- 从界面上剪下来的小块，首图和小图用 ----------
const PARTS = {
  train: { query: 'preview=windows', cut: bubble, act: async ({ tap }) => tap(labelStart('训练')) },
  share: {
    query: '',
    cut: front,
    async act({ tap, wait }) {
      await tap(label('账号和设置'));
      await sleep(900);
      await tap(text('让别人连这台电脑'));
      await sleep(1500);
      await tap(text('开始共享'));
      await wait(text('正在共享这台电脑'));
    },
  },
  add: {
    query: '',
    cut: front,
    async act({ tap, p }) {
      await tap(label('添加主机'));
      await sleep(900);
      await tap(text('用 SSH 连'));
      await sleep(700);
      await p.send('Input.insertText', { text: 'ssh -p 2222 demo@h100-node' });
    },
  },
  connect: {
    query: '',
    cut: front,
    async act({ tap, app, p }) {
      await tap(label('添加主机'));
      await sleep(900);
      await tap(text('用工具箱连'));
      await sleep(900);
      await app(`void document.querySelector('[role=dialog] input[type=text], [role=dialog] input:not([type])').focus()`);
      await p.send('Input.insertText', { text: '100200300' });
    },
  },
};

// ---------- 成图：size 画布，win 窗口位置，parts 贴上去的小块 [名字, 左, 上, 宽] ----------
const SHOTS = {
  hero: {
    size: [1280, 840],
    win: [170, 262, 940, 640],
    query: 'preview=windows',
    head: true,
    parts: [
      ['train', 46, 672, 330],
      ['share', 872, 610, 372],
    ],
  },
  editor: {
    size: [1200, 700],
    win: [60, 48, 1080, 700],
    query: 'preview=windows',
    act: async ({ tap }) => tap(text('model.py')),
  },
  curves: {
    size: [1200, 700],
    win: [60, 48, 1080, 700],
    query: 'preview=windows',
    async act({ tap, hover }) {
      await tap(labelStart('训练'));
      await sleep(900);
      await tap(text('曲线'));
      await sleep(1800);
      await hover([700, 230]);
    },
  },
  add: { size: [640, 440], parts: [['add', 135, 28, 370]] },
  share: {
    size: [1200, 480],
    parts: [
      ['share', 80, 118, 500],
      ['connect', 690, 89, 430],
    ],
  },
  train: { size: [640, 440], parts: [['train', 105, 118, 430]] },
};

const logo = (dark) =>
  readFileSync(join(HERE, `../src/assets/images/logo-${dark ? 'dark' : 'light'}.svg`), 'utf8').replace(/<\?xml.*?\?>/, '');
const stage = (dark) => {
  const c = dark
    ? { bg: '#0d1117', dot: 'rgb(255 255 255/.07)', a: 'rgb(38 104 190/.5)', b: 'rgb(74 62 160/.38)', ink: '#eef4fc', sub: '#a9b8cd', line: 'rgb(255 255 255/.12)', sh: '.75' }
    : { bg: '#f4f8fd', dot: 'rgb(23 43 76/.1)', a: 'rgb(121 194 255/.55)', b: 'rgb(170 178 255/.42)', ink: '#172b4c', sub: '#51647f', line: 'rgb(23 43 76/.12)', sh: '.3' };
  return `<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0}
[hidden]{display:none!important}
html,body{width:100vw;height:100vh;overflow:hidden}
body{font-family:'Segoe UI Variable Display','Microsoft YaHei UI',sans-serif;color:${c.ink};background:radial-gradient(circle,${c.dot} 1px,transparent 1.5px) 0 0/22px 22px,radial-gradient(60% 75% at 12% 100%,${c.a},transparent 70%),radial-gradient(55% 70% at 92% 8%,${c.b},transparent 70%),${c.bg};background-repeat:repeat,no-repeat,no-repeat,no-repeat}
#head{position:absolute;left:0;right:0;top:50px;text-align:center}
#head .name{display:inline-flex;align-items:center;gap:14px;font-size:64px;font-weight:700;letter-spacing:-.03em;line-height:1}
#head svg{height:62px;width:auto}
#head h1{margin-top:22px;font-size:40px;font-weight:700;letter-spacing:-.01em;line-height:1.2}
#head p{margin-top:12px;font-size:19px;color:${c.sub}}
.card{position:absolute;overflow:hidden;box-shadow:0 0 0 1px ${c.line},0 26px 60px -14px rgb(3 14 36/${c.sh}),0 6px 16px -6px rgb(3 14 36/${c.sh})}
#win{border-radius:12px}
#win iframe,.card img{display:block;width:100%;height:100%;border:0}
</style><div id="head" hidden><div class="name">${logo(dark)}<span>工具箱</span></div><h1>连服务器、改代码、看训练，都在一个窗口里</h1><p>给跑深度学习实验的人用的桌面工具，免费开源</p></div>
<div id="win" class="card" hidden><iframe id="app"></iframe></div>`;
};

// 打开底图，在里面开一个工具箱窗口
async function open(browser, site, { size, win, query, head }, dark) {
  const p = await browser.page(`${site.url}/stage-${dark ? 'dark' : 'light'}.html`, { width: size[0], height: size[1], dark });
  await sleep(700);
  await p.js(`(() => { document.getElementById('head').hidden = ${!head}; ${
    win
      ? `const e = document.getElementById('win'); e.hidden = false; Object.assign(e.style, { left: '${win[0]}px', top: '${win[1]}px', width: '${win[2]}px', height: '${win[3]}px' });
    document.getElementById('app').src = '/index.html?${[query, dark ? 'dark=1' : 't=light'].filter(Boolean).join('&')}'`
      : ''
  } })()`);
  if (win) await sleep(6500);
  const [x, y] = win || [0, 0];
  const app = (js) =>
    p.js(`(() => { const f = window.document.getElementById('app').contentWindow, document = f.document, innerWidth = f.innerWidth, innerHeight = f.innerHeight; return ${js} })()`);
  const box = (js) =>
    app(`(() => { const e = ${js}; if (!e) return null; const r = e.getBoundingClientRect(); return r.width ? [r.x + ${x}, r.y + ${y}, r.width, r.height] : null })()`);
  const wait = async (js, step = () => sleep(100)) => {
    for (let i = 0; i < 60; i++) {
      const r = await box(js);
      if (r) return r;
      await step();
    }
    throw new Error(`找不到：${js}`);
  };
  const mouse = (type, [mx, my], extra = {}) => p.send('Input.dispatchMouseEvent', { type, x: mx, y: my, ...extra });
  return {
    p,
    app,
    wait,
    mouse,
    tap: async (js) => (await wait(js), app(`void (${js}).closest('button, [role=button], [role=treeitem], a, div').click()`)),
    hover: ([hx, hy]) => mouse('mouseMoved', [hx + x, hy + y]),
    emit: (type, data) => p.js(`void document.getElementById('app').contentWindow.__emit(${JSON.stringify(type)}, ${JSON.stringify(data)})`),
    png: async (extra = {}) => Buffer.from((await p.send('Page.captureScreenshot', { format: 'png', ...extra })).data, 'base64'),
  };
}

async function cut(browser, site, name, dark) {
  const part = PARTS[name];
  const s = await open(browser, site, { size: [1180, 740], win: [0, 0, 1180, 740], query: part.query }, dark);
  await part.act(s);
  await sleep(2600);
  const [x, y, width, height] = await s.wait(part.cut);
  const radius = await s.app(`parseFloat(getComputedStyle(${part.cut}).borderRadius) || 0`);
  return { png: (await s.png({ clip: { x, y, width, height, scale: 1 } })).toString('base64'), width, height, radius };
}

async function shot(browser, site, name, dark, parts) {
  const def = SHOTS[name];
  const s = await open(browser, site, def, dark);
  if (def.act) await def.act(s), await sleep(1800);
  for (const [k, x, y, w] of def.parts || []) {
    const c = await parts[k];
    const z = w / c.width;
    await s.p.js(`(async () => { const e = document.createElement('div'); e.className = 'card'; e.style.cssText = 'left:${x}px;top:${y}px;width:${w}px;height:${c.height * z}px;border-radius:${c.radius * z}px';
      e.innerHTML = '<img src="data:image/png;base64,${c.png}">'; document.body.append(e); await e.firstChild.decode() })()`);
  }
  await s.p.js('scrollTo(0, 0), document.body.scrollTo(0, 0)'); // 点击会把底图滚走一截，露出接缝
  await sleep(250);
  const base = join(OUT, `${name}-${dark ? 'dark' : 'light'}`);
  writeFileSync(`${base}.png`, await s.png());
  execFileSync('ffmpeg', ['-v', 'error', '-y', '-i', `${base}.png`, '-quality', '90', `${base}.webp`]);
  rmSync(`${base}.png`);
}

mkdirSync(OUT, { recursive: true });
const themes = [false, true];
const pages = themes.map((d) => [`/stage-${d ? 'dark' : 'light'}.html`, join(OUT, `.stage-${d ? 'dark' : 'light'}.html`), stage(d)]);
for (const [, f, html] of pages) writeFileSync(f, html);
const site = await serve(DEMO, Object.fromEntries(pages.map(([u, f]) => [u, f])));
const browser = await openBrowser();
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(SHOTS);
const limit = (what, ms, job) => Promise.race([job, sleep(ms).then(() => Promise.reject(new Error(`${what}：超时`)))]);
const jobs = themes.flatMap((dark) => {
  const need = [...new Set(names.flatMap((n) => (SHOTS[n]?.parts || []).map((x) => x[0])))];
  const parts = Object.fromEntries(need.map((k) => [k, limit(`${k} 小块`, 40000, cut(browser, site, k, dark))]));
  for (const j of Object.values(parts)) j.catch(() => {});
  return names.map((n) => limit(n, 60000, shot(browser, site, n, dark, parts)).catch((e) => ((e.message = `${n} ${dark ? '深色' : '浅色'}：${e.message}`), Promise.reject(e))));
});
const bad = (await Promise.allSettled(jobs)).filter((r) => r.status === 'rejected');
for (const r of bad) console.error(r.reason.message.slice(0, 300));
await browser.close();
site.close();
for (const [, f] of pages) rmSync(f);
process.exit(bad.length ? 1 : 0);
