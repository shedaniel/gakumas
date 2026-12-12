// Read-only browser check against an archived run. Only the local page sees the selected replay.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const grades = require("../src/lib/produceGrades.json");
const grade = value => grades.findLast(g => g.threshold <= value) ?? grades[0];
const span = (low, high) => {
  const crossed = grades.slice(grades.indexOf(grade(low)), grades.indexOf(grade(high)) + 1);
  return crossed.map(g => g.grade).join(" → ") + (crossed.length === 1 ? " only" : "");
};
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
  ctx.setDefaultTimeout(45000);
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
  const axis = panel.getByRole("group", { name: "Grade cutoffs" });
  assert.equal(await axis.count(), 0);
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
    assert.doesNotMatch(text, /Win rate|±1 SE/);
    await axis.waitFor();
    assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
    assert.ok(await axis.evaluate(el => el.scrollWidth <= el.clientWidth));
    for (const [i, row] of replay.recommendation.ranked.entries()) {
      const { mean, low, high, n, p10, p90 } = row.produce_forecast;
      const option = panel.getByRole("listitem").nth(i);
      const button = option.locator("button[aria-label*='Mean final']");
      const accessible = await button.getAttribute("aria-label");
      for (const value of [mean, low, high, n, p10, p90]) assert.ok(accessible.includes(fmt.format(value)));
      const label = grade(mean).grade;
      assert.ok((await option.innerText()).includes(label + " · " + fmt.format(mean)));
      assert.ok(accessible.includes("CI grades " + span(low, high)));
      assert.ok(accessible.includes("Outcome grades " + span(p10, p90)));
      assert.ok((await option.innerText()).includes(span(low, high)));
      assert.ok((await option.innerText()).includes("95% CI " + fmt.format(low) + "–" + fmt.format(high)));
    }
    const plot = panel.locator("li button[aria-label*='Mean final']").first();
    if (replay.recommendation.ranked[0].produce_forecast.mean === 12299.1875) {
      assert.deepEqual(await plot.locator("svg line[stroke-dasharray]").evaluateAll(
        lines => lines.map(line => line.getAttribute("x1"))), ["0%", "100%"]);
      assert.match(await axis.innerText(), /A\+ 11,500[\s\S]*S 13,000/);
      assert.match(await plot.getAttribute("aria-label"), /CI grades A\+ only, Next grade S 13,000 · 700.81 to go/);
      assert.match(await plot.getAttribute("aria-label"), /Outcome grades A → A\+ → S/);
    }
    // Wait for Radix to finish opening before sending Escape on a busy host.
    async function closeDetails() {
      const details = page.locator('[data-slot="hover-card-content"]').filter({ hasText: "CI grades" });
      await details.getByText("Outcomes p10–p90").waitFor();
      await details.evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
      await page.keyboard.press("Escape");
      await details.waitFor({ state: "hidden" });
    }
    await plot.press("Enter");
    await closeDetails();
    await plot.tap();
    await closeDetails();
    console.log("Verified", page.url(), text);
  }
  if (replay) {
    assert.equal(replay.step, card.step);
    fixture.events = fixture.events.map(e => e.step === 9 ? replay : e);
    await page.setViewportSize({ width: 340, height: 950 });
    await page.reload();
    await panel.waitFor();
    await backTo(9);
    await verifyForecast();
    if (out) await panel.screenshot({ path: join(out, "produce-forecast-saved.png") });

    // Synthetic cases stay inside this archived page. Live retains the original replay.
    const synthetic = structuredClone(replay);
    const examples = [[15999, 18000, 23000], [18000, 18000, 18000], [25999, 26000, 26001], [17999, 17999.999, 18000]];
    synthetic.recommendation.ranked = examples.map(([low, mean, high], i) => ({
      ...(replay.recommendation.ranked[i] ?? { candidate: "Near miss" }), produce_forecast: { low, mean, high, n: 16 },
    }));
    fixture.events = fixture.events.map(e => e.step === 9 ? synthetic : e);
    await page.reload();
    await panel.waitFor();
    await backTo(9);
    await axis.waitFor();
    const labels = await axis.innerText();
    for (const g of grades.slice(-6)) assert.ok(labels.includes(g.grade + " " + fmt.format(g.threshold)));
    assert.ok(await axis.evaluate(el => el.scrollWidth <= el.clientWidth));
    assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth));
    const plots = panel.locator("li button[aria-label*='Mean final']");
    const markers = await plots.nth(0).locator("svg line[stroke-dasharray]").evaluateAll(
      lines => lines.map(line => parseFloat(line.getAttribute("x1"))));
    assert.deepEqual(markers, grades.slice(-6).map(g => (g.threshold - 14500) / (26001 - 14500) * 100));
    assert.match(await plots.nth(0).getAttribute("aria-label"), /18,000 · SS\+, .*CI grades S\+ → SS → SS\+ → SSS → SSS\+/);
    assert.match(await plots.nth(1).getAttribute("aria-label"), /CI grades SS\+ only/);
    assert.doesNotMatch(await plots.nth(2).getAttribute("aria-label"), /Next grade|Outcome/);
    assert.match(await plots.nth(3).getAttribute("aria-label"), /<18,000 · SS, .*CI grades SS → SS\+, Next grade SS\+ 18,000 · <0.01 to go/);
    if (out) await panel.screenshot({ path: join(out, "produce-forecast-crossings.png") });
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
