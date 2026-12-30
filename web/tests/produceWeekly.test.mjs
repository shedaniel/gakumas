import test from "node:test";
import assert from "node:assert/strict";
import grades from "../src/lib/produceGrades.json" with { type: "json" };
import { WeeklyForecasts, weeklyScale, weeklySeries } from "../src/lib/produceWeekly.ts";

const point = {
  week: 14, mean: 12299.1875, p10: 11351.5, p90: 13293.5, n: 16,
  source: "replay", as_of: 1797093900, phase: "post_midterm", model: "heuristic",
};

test("a bad week cannot drop the live feed or turn unrelated telemetry into an evaluation", () => {
  for (const missing of [undefined, null, {}, 0, [null], [{ stats: { vo: 1 }, mean_score: 18000 }]]) {
    assert.deepEqual(WeeklyForecasts.parse(missing), []);
  }
  const invalid = [
    { week: 0 }, { week: 19 }, { week: 1.5 }, { n: -1 }, { n: 0 }, { n: 2.5 },
    { source: "saved" }, { mean: NaN }, { p90: Infinity }, { p10: -1 }, { p10: 13900 },
    { phase: "other" }, { model: " " }, { as_of: "2026" }, { mean: "12299" },
  ].map(fields => ({ ...point, ...fields }));
  const skew = { ...point, week: 1, mean: 10500, source: "live", phase: "pre_midterm" };
  assert.deepEqual(WeeklyForecasts.parse([point, ...invalid, skew]), [point, skew]);
});

test("prefer live over replay, most recent in each source, and break the band at gaps", () => {
  const live = { ...point, source: "live", as_of: 30 };
  const first = { ...point, week: 1 };
  const next = { ...point, week: 15 };
  const last = { ...point, week: 18 };
  const saved = [last, next, point, first, { ...live, as_of: 20 }];
  const feed = [live, { ...live, as_of: 10 }, point];
  for (const rows of [[saved, feed], [feed, saved]]) {
    assert.deepEqual(weeklySeries(...rows), {
      points: [first, live, next, last], segments: [[first], [live, next], [last]],
    });
  }
  assert.deepEqual(weeklySeries(undefined, [first]).segments, [[first]]);
  assert.deepEqual(weeklySeries().points, []);
});

test("prefer live-ops terminal and final_retry sources over legacy live/replay and keep decision labels", () => {
  const legacyLive = { ...point, week: 1, source: "live", as_of: 999, mean: 13800 };
  const terminalPt = {
    ...point,
    week: 1,
    source: "terminal",
    as_of: 100,
    mean: 15200,
    p10: 13100,
    p90: 17400,
    model: "produce_terminal (fast)",
    decision: "SP lesson VO",
  };
  const retryPt = {
    ...point,
    week: 18,
    source: "final_retry",
    as_of: 200,
    mean: 17549.54,
    p10: 15888.66,
    p90: 19210.43,
    n: 24,
    model: "produce_final_retry",
    decision: "keep",
  };
  assert.deepEqual(WeeklyForecasts.parse([terminalPt, retryPt]), [terminalPt, retryPt]);
  assert.deepEqual(weeklySeries([legacyLive], [terminalPt, retryPt]), {
    points: [terminalPt, retryPt],
    segments: [[terminalPt], [retryPt]],
  });
});

test("include the true final, mean and outcome extremes, with legible enclosing grade boundaries", () => {
  const check = (rows, final) => {
    const { labels, y, height } = weeklyScale(rows, final);
    assert.ok(labels.length >= 2);
    for (const [i, label] of labels.entries()) {
      if (label.grade) assert.deepEqual(label, grades.find(g => g.grade === label.grade));
      if (i) assert.ok(y(labels[i - 1].threshold) - y(label.threshold) >= 15);
    }
    for (const value of [...rows.flatMap(p => [p.mean, p.p10, p.p90]), final]) {
      if (value != null) assert.ok(y(value) >= 0 && y(value) <= height);
    }
    return labels.map(l => l.threshold);
  };
  assert.deepEqual(check([point], null), [10000, 11500, 13000, 14500]);
  assert.deepEqual(check([point], 18000), [10000, 11500, 13000, 14500, 16000, 18000]);
  for (const { threshold: value } of grades) {
    assert.equal(check([{ mean: value, p10: value, p90: value }], null)[0], value);
  }
  assert.deepEqual(check([{ mean: 29000, p10: 26700, p90: 29000 }], null), [26000, 29000]);
  check([{ ...point, mean: 0 }], 34567);
  check([{ ...point, mean: 28000 }], 100);
});
