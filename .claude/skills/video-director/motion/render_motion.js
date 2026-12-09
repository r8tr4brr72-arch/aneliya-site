// Renders an HTML motion scene to MP4, frame by frame (deterministic: no real-time playback).
// The scene must define  window.SCENE = {w, h, fps, dur[, marks]}  and  window.render(t)  (t in seconds).
// Usage: node render_motion.js scenes/hook.html out.mp4 [--param key=value ...]
// Params reach the scene as URL query (?key=value), e.g. --param title="Я сделала сайт".
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

(async () => {
  const [, , scene, out, ...rest] = process.argv;
  if (!scene || !out) { console.error('usage: node render_motion.js scene.html out.mp4 [--param k=v]'); process.exit(1); }
  const q = new URLSearchParams();
  for (let i = 0; i < rest.length; i++) if (rest[i] === '--param') { const [k, ...v] = rest[++i].split('='); q.set(k, v.join('=')); }
  const url = 'file://' + path.resolve(scene) + (q.toString() ? '?' + q : '');
  const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const page = await browser.newPage({ viewport: { width: 1080, height: 1920 }, deviceScaleFactor: 1 });
  await page.goto(url);
  await page.evaluate(() => document.fonts.ready);
  const S = await page.evaluate(() => window.SCENE);
  await page.setViewportSize({ width: S.w, height: S.h });
  const n = Math.round(S.dur * S.fps);
  const ff = spawn('ffmpeg', ['-y', '-v', 'error', '-f', 'image2pipe', '-framerate', String(S.fps), '-i', '-',
    '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '15', '-pix_fmt', 'yuv420p', out], { stdio: ['pipe', 'inherit', 'inherit'] });
  const canvas = (await page.$('canvas#out')) || (await page.$('canvas'));
  for (let i = 0; i < n; i++) {
    await page.evaluate((t) => window.render(t), i / S.fps);
    const buf = await canvas.screenshot({ type: 'png' });
    if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once('drain', r));
    if (i % 30 === 0) process.stdout.write(`  кадр ${i}/${n}\r`);
  }
  ff.stdin.end();
  await new Promise((r) => ff.on('close', r));
  await browser.close();
  if (Array.isArray(S.marks) && S.marks.length) {   // when elements appear: the montage puts a soft sound on each
    require('fs').writeFileSync(out.replace(/\.[^.]+$/, '') + '.marks.json', JSON.stringify(S.marks.map((t) => +(+t).toFixed(2))));
    console.log(`  звуковые метки: ${S.marks.length} -> ${out.replace(/\.[^.]+$/, '')}.marks.json`);
  }
  console.log(`\nГОТОВО: ${out}  (${S.dur} c, ${n} кадров)`);
})();
