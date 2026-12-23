// 录首页功能卡片里的动图：打开工具箱的演示界面（假数据），按脚本真的点一遍，裁出局部存成循环视频。
// 用法：npm run build:demo 之后 node tools/record-demos.mjs [名字…]；需要 Edge 和 ffmpeg。产物在 src/assets/demos/。
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openBrowser, serve, sleep } from './demo-browser.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'src/assets/demos');
const DEMO = process.env.DEMO_DIR || join(ROOT, 'public/demo');
const FPS = 30;
const SLOW = 3; // 录的时候放慢几倍
const FADE = 0.4; // 结尾淡回第一帧，循环时不跳

const label = (t) => `document.querySelector('[aria-label="${t}"]')`;
// 文字正好等于 t 的最里层元素
const text = (t) =>
  `[...document.querySelectorAll('body *')].filter((e) => e.textContent.trim() === ${JSON.stringify(t)} && e.getBoundingClientRect().width).at(-1)`;

// 小工具弹窗：把文件拖进来、（选格式）、点开始、等结果
const tool = (page, file, go, choose) => ({
  url: `page=${page}`,
  view: [600, 420],
  crop: [28, 92, 544, 290],
  width: 960,
  start: [560, 410],
  prepare: (p) => p.tag(file),
  async play(p) {
    await p.sleep(250);
    await p.move([290, 215], 900);
    await p.sleep(200);
    await p.tag('');
    await p.emit('files:tools', [`C:\\Users\\demo\\Desktop\\${file}`]);
    await p.sleep(700);
    await choose?.(p);
    await p.click(text(go), 750);
    await p.sleep(350);
    await p.move([330, 345], 600);
    await p.sleep(3000);
  },
});

const CLIPS = {
  ssh: {
    url: 'preview=windows',
    view: [1000, 650],
    crop: [0, 0, 600, 400],
    width: 1200,
    start: [470, 270],
    async play(p) {
      await p.sleep(400);
      await p.click(text('4090-box'), 800);
      await p.sleep(800);
      await p.click(text('llm-train'), 600);
      await p.sleep(700);
      await p.click(text('model.py'), 500);
      await p.sleep(1500);
      await p.click(text('a100-lab'), 700);
      await p.sleep(1000);
      await p.move([470, 270], 700);
      await p.sleep(700);
    },
  },
  sftp: {
    url: 'preview=windows',
    view: [900, 560],
    crop: [182, 0, 630, 420],
    width: 1200,
    start: [610, 290],
    async prepare(p) {
      await p
        .click(`document.querySelector('[aria-label="收起终端"], [aria-label="收起面板"]') || [560, 545]`, 100)
        .catch(() => {});
      await p.resize(900, 420);
      await p.sleep(800);
      await p.place([610, 290]);
      await p.tag('val-set.tar');
    },
    async play(p) {
      await p.sleep(300);
      await p.move([262, 372], 1000);
      await p.sleep(200);
      await p.tag('');
      await p.emit('files:ssh', ['C:\\Users\\demo\\Desktop\\val-set.tar']);
      await p.sleep(2700);
      await p.click(text('report.xlsx'), 500);
      await p.sleep(2000);
      await p.click(text('train.py'), 700);
      await p.sleep(500);
      await p.move([610, 290], 800);
      await p.sleep(300);
    },
  },
  gpu: {
    url: 'preview=windows',
    view: [1080, 680],
    crop: [352, 0, 728, 485],
    width: 1440,
    start: [800, 330],
    // 标题栏左边的显卡型号会被裁成半截，录之前藏掉
    prepare: (p) =>
      p.js(
        `[...document.querySelectorAll('body *')].forEach((e) => { const r = e.getBoundingClientRect(); if (r.y < 40 && r.x > 180 && r.x < 420 && r.right < 460 && !e.children.length) e.style.visibility = 'hidden' })`
      ),
    async play(p) {
      await p.sleep(300);
      await p.click(label('训练 · 72%'), 750);
      await p.sleep(1500);
      await p.click(text('曲线'), 550);
      await p.sleep(2100);
      await p.move([430, 300], 700);
      await p.move([640, 270], 1500);
      await p.sleep(300);
      await p.move([800, 290], 500);
      await p.move([1000, 260], 1300);
      await p.sleep(900);
    },
  },
  ppt: tool('ppt', '期末答辩.pptx', '开始转换'),
  pdf: tool('pdf', '论文终稿.pdf', '开始修复'),
  convert: tool('convert', '会议录像.mp4', '开始转换', async (p) => {
    await p.click(`document.querySelector('[role=combobox]')`, 550);
    await p.sleep(600);
    await p.click(`[...document.querySelectorAll('[role=option]')].find((e) => e.textContent.trim() === 'WebM')`, 450);
    await p.sleep(500);
  }),
};

async function record(name, dark) {
  const clip = CLIPS[name];
  const base = join(OUT, `${name}-${dark ? 'dark' : 'light'}`);
  const dir = mkdtempSync(join(tmpdir(), 'coderbox-rec-'));
  // 每段单独开一个浏览器：同一个浏览器里不在前面的页面会被降速
  const browser = await openBrowser();
  try {
    const p = await browser.page(`${site.url}/index.html?${clip.url}`, {
      width: clip.view[0],
      height: clip.view[1],
      dark,
    });
    await p.place(clip.start);
    await clip.prepare?.(p);
    await sleep(500);
    await p.slow(SLOW);
    const frames = [];
    const t0 = performance.now();
    let playing = true;
    const shoot = (async () => {
      while (playing) {
        const t = (performance.now() - t0) / 1000 / SLOW;
        frames.push([t, await p.shot(clip.crop)]);
      }
    })();
    await clip.play(p);
    const end = (performance.now() - t0) / 1000 / SLOW;
    playing = false;
    await shoot;
    await p.close();

    // 每张截图间隔不一样，按时间戳补成匀速
    let list = '';
    frames.forEach(([t, jpg], i) => {
      writeFileSync(join(dir, `${i}.jpg`), jpg);
      list += `file ${i}.jpg\nduration ${Math.max(0.001, (frames[i + 1]?.[0] ?? end) - t).toFixed(4)}\n`;
    });
    writeFileSync(join(dir, 'list.txt'), `${list}file ${frames.length - 1}.jpg\n`);
    const [, , w, h] = clip.crop;
    const height = Math.round((clip.width * h) / w / 2) * 2;
    const total = end;
    const ff = (...a) =>
      execFileSync('ffmpeg', ['-v', 'error', '-y', ...a], { cwd: dir, stdio: ['ignore', 'ignore', 'inherit'] });
    ff(
      '-f',
      'concat',
      '-i',
      'list.txt',
      '-vf',
      `fps=${FPS},scale=${clip.width}:${height}:flags=lanczos`,
      '-c:v',
      'libx264',
      '-qp',
      '0',
      '-preset',
      'ultrafast',
      'raw.mp4'
    );
    ff('-i', 'raw.mp4', '-frames:v', '1', 'first.png');
    ff(
      '-i',
      'raw.mp4',
      '-loop',
      '1',
      '-framerate',
      String(FPS),
      '-t',
      String(FADE),
      '-i',
      'first.png',
      '-filter_complex',
      `[0]settb=1/${FPS},setpts=N[a];[1]settb=1/${FPS},setpts=N,format=yuv444p[b];[a][b]xfade=duration=${FADE}:offset=${(total - FADE).toFixed(3)},format=yuv420p`,
      '-c:v',
      'libx264',
      '-crf',
      '24',
      '-preset',
      'slow',
      '-tune',
      'animation',
      '-movflags',
      '+faststart',
      `${base}.mp4`
    );
    ff('-i', 'first.png', '-quality', '86', `${base}.webp`);
    console.log(name, dark ? '深色' : '浅色', `${total.toFixed(1)} 秒，${frames.length} 帧`);
  } finally {
    await browser.close();
    rmSync(dir, { recursive: true, force: true });
  }
}

mkdirSync(OUT, { recursive: true });
const names = process.argv.slice(2).length ? process.argv.slice(2) : Object.keys(CLIPS);
const site = await serve(DEMO);
const jobs = names.flatMap((n) => [
  [n, false],
  [n, true],
]);
// 同时录三段，再多会掉帧
let failed = 0;
const worker = async () => {
  for (let j; (j = jobs.shift());)
    await Promise.race([
      record(...j),
      sleep(150_000).then(() => Promise.reject(new Error('超时，单独重录这一段'))),
    ]).catch((e) => {
      failed++;
      console.error(j[0], e.message);
    });
};
await Promise.all([worker(), worker(), worker()]);
site.close();
process.exit(failed ? 1 : 0);
