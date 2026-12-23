// 录首页大笔记本里的演示：在一张“桌面”上打开工具箱的演示界面（假数据），真的点一遍核心功能，存成循环视频。
// 用法：npm run build:demo 之后 node tools/record-hero.mjs [light|dark]；需要 Edge 和 ffmpeg。产物在 src/assets/demos/。
//
// 页面的时钟由这里控制：每次只走 1/60 秒，画完截一张，再走下一步。所以录得再慢，成片也是匀速的 60 帧。
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openBrowser, serve, sleep } from './demo-browser.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.OUT_DIR || join(HERE, '../src/assets/demos');
const DEMO = process.env.DEMO_DIR || join(HERE, '../public/demo');
const FPS = 60;
const VIEW = [1200, 668];
const SCALE = 1.8; // 成片 2160 × 1202
const WIN = [108, 24]; // 工具箱窗口在桌面上的位置，和 hero-stage.html 一致

// 换掉页面里的时钟、计时器和动画，由 __step 推着走；加载阶段先按真实时间跑
const CLOCK = `(() => {
  const real = performance.now.bind(performance), st = setTimeout.bind(window), raf = requestAnimationFrame.bind(window);
  const D = Date, day = new D(2026, 11, 23, 14, 20).getTime();
  let now = 0, live = true, id = 1e6, frames = new Map();
  const timers = new Map(), seen = new WeakMap();
  const add = (f, d, a, every) => (timers.set(++id, { f, a, at: now + Math.max(0, +d || 0), every: every ? Math.max(1, +d || 0) : 0 }), id);
  const oldClear = clearTimeout.bind(window);
  window.setTimeout = (f, d, ...a) => add(f, d, a);
  window.setInterval = (f, d, ...a) => add(f, d, a, true);
  window.clearTimeout = window.clearInterval = (i) => { timers.delete(i) || oldClear(i) };
  window.requestAnimationFrame = (f) => (frames.set(++id, f), id);
  window.cancelAnimationFrame = (i) => frames.delete(i);
  performance.now = () => now;
  window.Date = class extends D { constructor(...a) { a.length ? super(...a) : super(day + now) } static now() { return Math.floor(day + now) } };
  let seed = 7;
  Math.random = () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296 };
  const call = (f, a) => { try { typeof f === 'function' ? f(...a) : 0 } catch (e) { console.error(e) } };
  const advance = (to) => {
    for (let n = 0; n < 500; n++) {
      let k, t;
      for (const [i, x] of timers) if (x.at <= to && (!t || x.at < t.at)) { k = i; t = x }
      if (!t) break;
      now = Math.max(now, t.at);
      if (t.every) t.at = now + t.every; else timers.delete(k);
      call(t.f, t.a);
    }
    now = to;
  };
  const paint = () => { const f = frames; frames = new Map(); for (const g of f.values()) call(g, [now]) };
  const pump = () => { if (!live) return; advance(real()); paint(); raf(pump) };
  raf(pump);
  const tick = () => new Promise((r) => st(r, 0));
  window.__freeze = () => { live = false };
  window.__step = async (dt) => {
    advance(now + dt); await tick();
    paint(); await tick();
    for (const a of document.getAnimations()) {
      let t = seen.get(a);
      if (t === undefined) { a.pause(); t = 0 } else t += dt;
      seen.set(a, t);
      const end = a.effect.getComputedTiming().endTime;
      if (t >= end) a.finish(); else a.currentTime = t;
    }
  };
  window.__settle = () => new Promise((r) => raf(() => r()));
})()`;

const ease = (k) => (k < 0.5 ? 4 * k ** 3 : 1 - (-2 * k + 2) ** 3 / 2);
const out = (k) => 1 - (1 - k) ** 4;

async function record(theme) {
  const dark = theme === 'dark';
  const browser = await openBrowser();
  const base = join(OUT, `hero-${theme}`);
  const ff = spawn(
    'ffmpeg',
    [
      ...['-v', 'error', '-y', '-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', String(FPS), '-i', '-'],
      ...['-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p'],
      ...['-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv'],
      ...['-c:v', 'libx264', '-crf', '23', '-preset', 'slow', '-tune', 'animation', '-g', '120'],
      ...['-movflags', '+faststart', `${base}.mp4`],
    ],
    { stdio: ['pipe', 'ignore', 'inherit'] }
  );
  try {
    const p = await browser.page(`${site.url}/stage.html${dark ? '?dark' : ''}`, {
      width: VIEW[0],
      height: VIEW[1],
      dark,
      scale: SCALE,
      init: CLOCK,
    });
    await sleep(6000);
    const wins = `[window, main.contentWindow, document.getElementById('ppt-frame').contentWindow]`;
    // 小工具弹窗在页面里的位置：只露出弹窗本身
    const clip = await p.js(
      `(() => { const r = document.getElementById('ppt-frame').contentDocument.querySelector('[role=dialog]').getBoundingClientRect(); return [r.x, r.y, r.width, r.height] })()`
    );
    const s = { cam: [0, 0, 1], win: 0, tool: 0, clip, cur: [640, 400], down: false, ring: 1, drag: null, icon: '' };
    const tweens = new Set();
    let n = 0;
    let moved = true;
    let rush = 1; // 等进度条时让软件里的时间走快些，鼠标和镜头不变
    const at = () => [(s.cur[0] - s.cam[0]) * s.cam[2], (s.cur[1] - s.cam[1]) * s.cam[2]];
    const mouse = (type, extra = {}) => {
      const [x, y] = at();
      return p.send('Input.dispatchMouseEvent', { type, x, y, ...extra });
    };
    const frame = async () => {
      for (const t of tweens) {
        t.k = Math.min(1, t.k + 1000 / FPS / t.ms);
        t.f(t.e(t.k));
        if (t.k === 1) tweens.delete(t);
      }
      await p.js(`render(${JSON.stringify(s)})`);
      if (moved) await mouse('mouseMoved');
      moved = false;
      await p.js(
        `(async () => { for (const w of ${wins}) await w.__step(${(1000 / FPS) * rush}); await __settle() })()`
      );
      if (!ff.stdin.write(await p.shot())) await once(ff.stdin, 'drain');
      n++;
    };
    const wait = async (ms) => {
      for (let i = Math.round((ms / 1000) * FPS); i > 0; i--) await frame();
    };
    // 开始一段变化，不等它结束，和后面的操作同时进行
    const tween = (ms, f, e = ease) => void tweens.add({ k: 0, ms, f, e });
    const camera = (x, y, z, ms = 650) => {
      const from = [...s.cam];
      tween(ms, (k) => {
        moved = true;
        s.cam = [x, y, z].map((v, i) => from[i] + (v - from[i]) * k);
      });
    };
    // 目标：坐标，或者「在哪个页面里 + 返回元素的 JS」
    const find = async (where, js) => {
      for (let i = 0; i < 240; i++) {
        const r = await p.js(
          `(() => { const document = window.document.getElementById('${where}').contentDocument; const e = ${js}; if (!e) return null; const r = e.getBoundingClientRect(); return r.width ? [r.x + r.width / 2, r.y + r.height / 2] : null })()`
        );
        if (r) return [r[0] + WIN[0], r[1] + WIN[1]];
        await frame();
      }
      throw new Error('找不到：' + js);
    };
    const move = async (to, ms = 380) => {
      const from = s.cur;
      const bend = Math.min(22, Math.hypot(to[0] - from[0], to[1] - from[1]) * 0.07);
      tween(ms, (k) => {
        moved = true;
        s.cur = [from[0] + (to[0] - from[0]) * k, from[1] + (to[1] - from[1]) * k - Math.sin(Math.PI * k) * bend];
      });
      await wait(ms);
    };
    const press = async (count = 1) => {
      s.down = true;
      tween(420, (k) => (s.ring = k), out);
      await mouse('mousePressed', { button: 'left', buttons: 1, clickCount: count });
      await wait(66);
      s.down = false;
      await mouse('mouseReleased', { button: 'left', clickCount: count });
      await wait(34);
    };
    const click = async (to, ms) => {
      await move(to, ms);
      await wait(50);
      await press();
    };
    const label = (t) => `document.querySelector('[aria-label="${t}"]')`;
    const text = (t) =>
      `[...document.querySelectorAll('body *')].filter((e) => e.textContent.trim() === ${JSON.stringify(t)} && e.getBoundingClientRect().width).at(-1)`;
    const emit = (where, type, file) =>
      p.js(
        `document.getElementById('${where}').contentWindow.__emit('${type}', ${JSON.stringify([`C:\\Users\\demo\\Desktop\\${file}`])})`
      );
    const chapters = [];
    const chapter = () => chapters.push(+(n / FPS).toFixed(3));

    await p.js(`(() => { for (const w of ${wins}) w.__freeze() })()`);

    // 一、打开工具箱，换一台主机看代码
    chapter();
    await wait(250);
    await move([52, 50], 420);
    s.icon = 'app';
    await press();
    await press(2);
    tween(420, (k) => (s.win = k), out);
    await wait(420);
    s.icon = '';
    camera(60, 0, 1.42);
    await click(await find('main', text('4090-box')), 480);
    await wait(260);
    await click(await find('main', text('llm-train')), 320);
    await wait(220);
    await click(await find('main', text('model.py')), 280);
    await wait(650);

    // 二、把桌面上的数据集拖进远程文件夹
    chapter();
    camera(0, 0, 1, 460);
    await move([52, 138], 440);
    s.icon = 'tar';
    s.down = true;
    await wait(90);
    s.drag = ['tar', 'val-set.tar'];
    camera(66, 172, 1.34, 620); // 上传进度在窗口最下面，要露出来
    await move([352, 452], 500);
    await wait(60);
    s.down = false;
    s.drag = null;
    s.icon = '';
    await emit('main', 'files:ssh', 'val-set.tar');
    rush = 2;
    await find('main', text('val-set.tar'));
    rush = 1;
    await wait(550);

    // 三、看训练进度和曲线
    chapter();
    camera(310, 0, 1.36, 650);
    await click(await find('main', `document.querySelector('[aria-label^="训练"]')`), 480);
    await wait(450);
    await click(await find('main', text('曲线')), 280);
    await wait(700);
    await move([610, 300], 380);
    await move([790, 280], 900);
    await move([930, 290], 300);
    await move([1050, 270], 700);
    await wait(200);

    // 四、小工具：PPT 定图
    chapter();
    camera(0, 0, 1, 600);
    await click(await find('main', label('账号和设置')), 520);
    await wait(180);
    await click(await find('main', text('小工具')), 260);
    tween(260, (k) => (s.tool = k), out);
    await wait(160);
    await move([52, 228], 420);
    s.icon = 'ppt';
    s.down = true;
    await wait(70);
    s.drag = ['ppt', '期末答辩.pptx'];
    camera(110, 40, 1.2, 600);
    await move([600, 300], 480);
    s.down = false;
    s.drag = null;
    s.icon = '';
    await emit('ppt-frame', 'files:tools', '期末答辩.pptx');
    await wait(420);
    await click(await find('ppt-frame', text('开始转换')), 380);
    rush = 2;
    await find('ppt-frame', text('1 个都转好了'));
    rush = 1;
    await wait(650);

    // 收尾：窗口收回任务栏，回到开头那一帧
    camera(0, 0, 1, 520);
    tween(220, (k) => (s.tool = 1 - k), out);
    await move([640, 400], 420);
    tween(380, (k) => (s.win = 1 - k), ease);
    await wait(420);

    const duration = +(n / FPS).toFixed(3);
    ff.stdin.end();
    const [code] = await once(ff, 'close');
    if (code) throw new Error('ffmpeg 出错');
    execFileSync('ffmpeg', [
      ...['-v', 'error', '-y', '-i', `${base}.mp4`, '-frames:v', '1'],
      ...['-vf', 'scale=1440:-2', '-quality', '84', `${base}.webp`],
    ]);
    writeFileSync(`${base}.json`, JSON.stringify({ duration, chapters }) + '\n');
    console.log(theme, `${duration} 秒，${n} 帧，分段 ${chapters.join(' / ')}`);
  } finally {
    ff.stdin.destroy();
    await browser.close();
  }
}

mkdirSync(OUT, { recursive: true });
const site = await serve(DEMO, {
  '/stage.html': join(HERE, 'hero-stage.html'),
  '/app.ico': join(HERE, '../../toolbox/py/res/app.ico'), // 软件真正的图标
});
const themes = process.argv.slice(2).length ? process.argv.slice(2) : ['light', 'dark'];
const results = await Promise.allSettled(themes.map(record));
for (const r of results) if (r.status === 'rejected') console.error(r.reason);
process.exit(results.some((r) => r.status === 'rejected') ? 1 : 0);
