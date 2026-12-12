// Synthetic responses exist only in the isolated console tab. No game or action requests.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const { join } = require("node:path");
const { readFileSync } = require("node:fs");
const url = "http://127.0.0.1:7000";
const out = process.argv[2];
const sample = [12100, 12500, 12300, 13140, 12950, 13550, 13580, 14000, 14450,
  15100, 15320, 15000, 14950, 15400, 15800, 15850, 16250, 16300].map((mean, i) => ({
  mean, week: i + 1, n: 32, source: i < 10 ? "replay" : "live", as_of: 1797093900 + i,
  model: "fixture", phase: i < 10 ? "pre_midterm" : "post_midterm",
  p10: mean - (1500 - 70 * i), p90: mean + (2000 - 100 * i),
}));
const summary = { run_id: "weekly-test", week: 18, final_score: 16400, status: "done" };

async function test(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 950 }, hasTouch: true });
  const page = await ctx.newPage();
  page.setDefaultTimeout(60000);
  let snapshot = { ...summary, weekly_forecasts: sample };
  let live = { run_id: summary.run_id, active: true, week: 18 };
  await page.routeWebSocket("**/*", () => {});
  await page.route("**/*", route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() !== "GET") return route.abort();
    if (path === "/api/produce/live") return route.fulfill({ json: live });
    if (path === "/api/produce/runs") return route.fulfill({ json: [summary] });
    if (path.startsWith("/api/produce/runs/")) return route.fulfill({ json: {
      run_id: summary.run_id, summary, snapshot, events: [],
    } });
    if (path.startsWith("/api/")) return route.fulfill({ json: {} });
    return route.continue();
  });
  const panel = page.getByRole("region", { name: "Weekly Produce forecast" });
  const slider = panel.getByRole("slider");
  const value = () => slider.getAttribute("aria-valuetext");
  const shot = async name => {
    await slider.locator("text").first().waitFor();
    await panel.scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready);
    assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
    assert.ok(await slider.evaluate(el => {
      const box = el.getBoundingClientRect();
      const labels = [...el.querySelectorAll("text")].map(t => t.getBoundingClientRect());
      return labels.every((a, i) => a.left >= box.left && a.right <= box.right &&
        labels.slice(i + 1).every(b => a.right <= b.left || a.left >= b.right || a.top >= b.bottom || a.bottom <= b.top));
    }), "labels must fit and not overlap");
    if (out) await panel.screenshot({ path: join(out, "weekly-" + name + ".png") });
    console.log(name, await panel.evaluate(el => el.clientWidth), await value());
  };
  await page.goto(url + "/#/produce");
  await shot("saved");
  assert.match(await value(), /^W18, Live, Mean SS 16,300, p10–p90 15,990–16,600, n=32, Post-midterm, fixture, .*Final SS 16,400/);
  assert.equal(await slider.locator("circle").count(), 18);
  assert.equal(await slider.locator("path").count(), 1);
  assert.equal(await slider.locator("polygon").count(), 1);
  assert.match(await panel.textContent(), /A 10,000A\+ 11,500S 13,000S\+ 14,500SS 16,000SS\+ 18,000/);
  await slider.press("Home");
  assert.match(await value(), /^W1, Replay, Mean A\+ 12,100/);
  await slider.press("ArrowRight");
  assert.match(await value(), /^W2, Replay/);
  await slider.press("End");
  await slider.press("ArrowLeft");
  assert.match(await value(), /^W17, Live/);
  await slider.press("Escape");
  assert.match(await value(), /^W18,/);
  const dot = slider.locator("circle").nth(3);
  await dot.hover();
  assert.match(await value(), /^W4, Replay/);
  await page.mouse.move(1, 1);
  assert.match(await value(), /^W18,/);
  await page.setViewportSize({ width: 340, height: 950 });
  await page.emulateMedia({ colorScheme: "dark" });
  await slider.locator("circle").nth(8).tap();
  assert.match(await value(), /^W9, Replay/);
  await shot("narrow");

  snapshot = { weekly_forecasts: [{ ...sample[0], mean: 17999.999, p90: 18000 }, { week: 2 }] };
  summary.final_score = null;
  await page.reload();
  await shot("single");
  assert.match(await value(), /^W1, Replay, Mean SS <18,000/);
  assert.equal(await slider.locator("polygon, path").count(), 0);
  await slider.press("ArrowRight");
  assert.equal(await value(), "W2, No forecast");
  // The chart is independent of recommendations, stats and final scores.
  snapshot = { stats: { vo: 1000, da: 1000, vi: 1000 }, final_score: 16000 };
  await page.reload();
  await page.getByText("P-Points", { exact: true }).first().waitFor();
  assert.equal(await panel.count(), 0);

  await page.setViewportSize({ width: 1400, height: 950 });
  await page.emulateMedia({ colorScheme: "light" });
  snapshot = { weekly_forecasts: [...sample.slice(0, 8), { ...sample[10], source: "replay", mean: 11000 }] };
  live = { ...live, weekly_forecasts: sample.slice(10, 16) };
  await page.goto(url + "/#/live");
  await slider.locator("polygon").nth(1).waitFor();
  await shot("live");
  assert.equal(await slider.locator("circle").count(), 14);
  await slider.locator("circle").nth(8).tap();
  assert.match(await value(), /^W11, Live, Mean S\+ 15,320/);
  await slider.press("ArrowLeft");
  assert.equal(await value(), "W10, No forecast");
  snapshot = {};
  await page.reload();
  await slider.locator("circle").nth(5).waitFor();
  assert.equal(await slider.locator("circle").count(), 6);
  if (process.argv[3]) {
    const input = JSON.parse(readFileSync(process.argv[3], "utf8"));
    snapshot = input.snapshot ?? input;
    assert.ok(snapshot.weekly_forecasts?.length, "Missing weekly_forecasts in replay");
    // A hash change retains the previous Live push. Keep the archive on its own run ID.
    summary.run_id = snapshot.run_id || "weekly-archive";
    summary.final_score = snapshot.final_score ?? input.summary?.final_score ?? null;
    assert.notEqual(summary.run_id, live.run_id);
    await page.goto(url + "/#/produce");
    await shot("replay");
    assert.equal(await slider.locator("circle").count(), new Set(snapshot.weekly_forecasts.map(p => p.week)).size);
    assert.equal(await slider.locator("path").count(), Number(summary.final_score != null));
  }
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium" });
  try { await test(browser); } finally { await browser.close(); }
})();
