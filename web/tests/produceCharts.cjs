// Read-only browser check against an archived run. Only the local page sees the selected replay.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const url = "http://127.0.0.1:7000";
const run = "20261212-164107";
const fmt = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });
const replay = process.argv[2] && JSON.parse(readFileSync(process.argv[2], "utf8"));
const out = process.argv[3]; // Optional existing directory for visual checks.


async function check(browser) {
  const runs = await (await fetch(url + "/api/produce/runs")).json();
  const saved = runs.find(r => r.run_id.startsWith(run));
  assert.ok(saved, "Missing Agitato run " + run);
  const fixture = await (await fetch(url + "/api/produce/runs/" + encodeURIComponent(saved.run_id))).json();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 950 }, hasTouch: true });
  const card = fixture.events.find(e => e.step === 9);
  const live = replay || card;
  const page = await ctx.newPage();
  await page.routeWebSocket("**/*", () => {});
  await page.route("**/*", route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() !== "GET") return route.abort();
    if (path === "/api/produce/live") return route.fulfill({ json: {
      ...live, run_id: saved.run_id, active: true, recent_steps: [live],
    } });
    if (path === "/api/exam/live") return route.fulfill({ json: {} });
    if (path === "/api/produce/runs") return route.fulfill({ json: [saved] });
    if (path.startsWith("/api/produce/runs/")) {
      // In Live only the current bus recommendation carries the full choice.
      const events = page.url().endsWith("#/live") ? fixture.events.filter(e => e.step < 9) : fixture.events;
      return route.fulfill({ json: { ...fixture, events } });
    }
    return route.continue();
  });
  await page.goto(url + "/#/produce");
  const panel = page.getByRole("region", { name: "Decision comparison" });
  await panel.waitFor();
  const previous = panel.getByLabel("Previous decision");
  async function backTo(step) {
    while (!(await panel.getByRole("combobox").innerText()).endsWith("#" + step)) {
      assert.ok(await previous.isEnabled(), "Missing step " + step);
      await previous.click();
    }
  }
  await backTo(24);
  assert.equal(await panel.getByText("Unscored").count(), 3);
  assert.doesNotMatch(await panel.innerText(), /Tied with/);
  await backTo(9);
  assert.doesNotMatch(await panel.innerText(), /Win rate/);
  const slider = page.getByRole("slider", { name: "Recorded stats by step" });
  await slider.press("Home");
  assert.match(await slider.getAttribute("aria-valuetext"), /#1, Vo 1050/);
  await slider.press("ArrowRight");
  assert.match(await slider.getAttribute("aria-valuetext"), /#2,/);
  await slider.press("End");
  const plot = panel.locator("li button[aria-label*='Avg. gain']").first();
  await plot.hover();
  await page.getByText("Gain standard error").waitFor();
  await plot.press("Escape");
  await page.getByText("Gain standard error").waitFor({ state: "hidden" });
  await plot.press("Enter");
  await page.getByText("Gain standard error").waitFor();
  await plot.press("Escape");
  await page.mouse.move(1, 1);
  for (const [width, colorScheme] of [[1280, "light"], [475, "dark"]]) {
    await page.setViewportSize({ width, height: 950 });
    await page.emulateMedia({ colorScheme });
    await panel.waitFor();
    await backTo(9);
    await panel.scrollIntoViewIfNeeded();
    await panel.getByText("Avg. gain vs unchanged").waitFor();
    console.log("Saved exam gain", width, await panel.evaluate(el => el.clientWidth));
    assert.match(await panel.innerText(), /46,957.43/);
    if (out) await page.screenshot({ path: join(out, "produce-chart-" + width + ".png") });
    assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
  }

  async function verifyForecast() {
    const heading = panel.getByText("Final Produce 評価値");
    await heading.waitFor();
    assert.match(await heading.getAttribute("aria-description"),
      /95% CI for simulated mean\. Simulated play may differ from live play\./);
    const text = await panel.innerText();
    assert.doesNotMatch(text, /Win rate|SS\+|±1 SE/);
    for (const [i, row] of replay.recommendation.ranked.entries()) {
      const { mean, low, high, n, p10, p90 } = row.produce_forecast;
      const option = panel.getByRole("listitem").nth(i);
      const button = option.locator("button[aria-label*='Mean final']");
      const accessible = await button.getAttribute("aria-label");
      for (const value of [mean, low, high, n, p10, p90]) assert.ok(accessible.includes(fmt.format(value)));
      assert.ok((await option.innerText()).includes("95% CI " + fmt.format(low) + "–" + fmt.format(high)));
    }
    const plot = panel.locator("li button[aria-label*='Mean final']").first();
    await plot.tap();
    await page.getByText("Outcomes p10–p90").waitFor();
    await page.keyboard.press("Escape");
    await page.getByText("Outcomes p10–p90").waitFor({ state: "hidden" });
    console.log("Verified", page.url(), text);
  }
  if (replay) {
    assert.equal(replay.step, card.step);
    fixture.events = fixture.events.map(e => e.step === 9 ? replay : e);
    await page.reload();
    await panel.waitFor();
    await backTo(9);
    await verifyForecast();
    if (out) await panel.screenshot({ path: join(out, "produce-forecast-saved.png") });
  }

  await page.setViewportSize({ width: 1400, height: 950 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto(url + "/#/live");
  await panel.getByText(/W14 · Card · #9/).waitFor();
  if (replay) await verifyForecast();
  else assert.match(await panel.innerText(), /46,957.43/);
  if (out) await panel.screenshot({ path: join(out, "produce-chart-live.png") });
  assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
}
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || "/usr/bin/chromium" });
  try { await check(browser); } finally { await browser.close(); }
})();
