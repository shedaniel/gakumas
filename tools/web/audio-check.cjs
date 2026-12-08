#!/usr/bin/env node
// Plays the console's game sound in headless Chromium and reports what reaches the speaker.
// Usage: node tools/web/audio-check.cjs [url] [seconds]   (default http://127.0.0.1:7000/#/live, 8 s)
// Clicks the stage's Sound button (a real click, so the AudioContext may start), then counts the
// decoded chunks the page schedules, their loudness, and how far ahead of the playhead they start.
// It never clicks the game picture. Needs Playwright and /usr/bin/chromium (CHROMIUM overrides).
const path = require("node:path");
const { execSync } = require("node:child_process");

// Local install, then the package behind the `playwright` command on PATH, then npm's global root.
function loadPlaywright() {
  const sh = (cmd) => {
    try {
      return execSync(cmd, { stdio: ["ignore", "pipe", "ignore"] }).toString().trim();
    } catch {
      return "";
    }
  };
  const candidates = [
    "playwright",
    path.dirname(sh("readlink -f \"$(command -v playwright)\"")),
    path.join(sh("npm root -g"), "playwright"),
  ];
  for (const c of candidates) {
    try {
      return require(c);
    } catch {}
  }
  throw new Error("Playwright not found: npm i -g playwright");
}

const url = process.argv[2] ?? "http://127.0.0.1:7000/#/live";
const seconds = Number(process.argv[3] ?? 8);
const { chromium } = loadPlaywright();

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM ?? "/usr/bin/chromium",
    args: ["--autoplay-policy=user-gesture-required"],
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await page.addInitScript(() => {
    const log = (window.__gkAudio = { chunks: 0, rms: [], leadMs: [] });
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (when, ...rest) {
      const d = this.buffer.getChannelData(0);
      let s = 0;
      for (let i = 0; i < d.length; i++) s += d[i] * d[i];
      log.chunks++;
      log.rms.push(Math.sqrt(s / d.length));
      log.leadMs.push((when - this.context.currentTime) * 1000);
      return start.call(this, when, ...rest);
    };
  });
  await page.goto(url);
  await page.waitForTimeout(3000);
  await page.getByRole("button", { name: "Sound" }).click();
  await page.waitForTimeout(seconds * 1000);
  const r = await page.evaluate(() => window.__gkAudio);
  const pct = (a, p) => [...a].sort((x, y) => x - y)[Math.floor(a.length * p)] ?? NaN;
  const db = (x) => (20 * Math.log10(x || 1e-9)).toFixed(1);
  const lat = await page.evaluate(async () => {
    const c = new AudioContext({ latencyHint: "interactive", sampleRate: 48000 });
    const t0 = c.currentTime;
    await new Promise((res) => setTimeout(res, 50));
    const out = { base: c.baseLatency * 1000, output: c.outputLatency * 1000, tick: (c.currentTime - t0) * 1000 };
    await c.close();
    return out;
  });
  console.log(`context ms: base ${lat.base.toFixed(1)}, output ${lat.output.toFixed(1)}, clock moved ${lat.tick.toFixed(1)} in 50`);
  console.log(`${r.chunks} chunks in ${seconds} s (${(r.chunks / seconds).toFixed(1)}/s)`);
  console.log(`level dBFS: median ${db(pct(r.rms, 0.5))}, max ${db(Math.max(...r.rms))}`);
  console.log(`scheduled ahead ms: median ${pct(r.leadMs, 0.5).toFixed(1)}, p90 ${pct(r.leadMs, 0.9).toFixed(1)}`);
  if (process.env.TRACE) console.log(r.leadMs.filter((_, i) => i % 25 === 0).map((x) => x.toFixed(0)).join(" "));
  await page.getByRole("button", { name: "Mute" }).click();
  await page.waitForTimeout(500);
  const muted = await page.evaluate(() => window.__gkAudio.chunks);
  await page.waitForTimeout(2000);
  const after = await page.evaluate(() => window.__gkAudio.chunks);
  console.log(`muted: ${after - muted} chunks in the 2 s after`);
  await browser.close();
})();
