#!/usr/bin/env node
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

const url = process.argv[2] ?? "http://127.0.0.1:5173/#/live";
const out = path.resolve(process.argv[3] ?? ".");
const { chromium } = loadPlaywright();

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM ?? "/usr/bin/chromium" });
  const shots = [
    ["desktop", 1440, 900, "light"],
    ["desktop-dark", 1440, 900, "dark"],
    ["phone", 390, 844, "light"],
  ];
  for (const [name, width, height, colorScheme] of shots) {
    const ctx = await browser.newContext({ viewport: { width, height }, colorScheme });
    const page = await ctx.newPage();
    await page.goto(url);
    await page.waitForTimeout(5000); // first keyframe
    const file = path.join(out, `${name}.png`);
    await page.screenshot({ path: file });
    console.log(file);
    await ctx.close();
  }
  await browser.close();
})();
