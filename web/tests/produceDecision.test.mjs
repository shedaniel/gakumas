import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import grades from "../src/lib/produceGrades.json" with { type: "json" };
import { midterm } from "./midterm.mjs";
import { battleComparison, comparison, decisionScale, gainScale, gradeAt, gradeRange, nextGrade, statReadings, parseRecommendation, stopNotice } from "../src/lib/produceDecision.ts";

const read = (recommendation, screen = "card_pick") => comparison({ screen, step: 3, week: 4, recommendation });
const offers = [
  { candidate: "A", delta_vs_base: 20, mean_score: 200, win_rate_vs_base: 0.4, se: 9 },
  { candidate: null, delta_vs_base: 0 },
];

test("a skip and a reroll are distinct, even when neither takes the first card", () => {
  const skip = read({ pick: null, ranked: offers });
  assert.deepEqual(skip.rows.map(r => r.chosen), [false, true]);
  assert.equal(skip.rows[0].value, 20);
  const rec = { action: "reroll_offer", pick: null, ranked: offers,
    reroll: { best_delta: 20, ev_reroll: 40, threshold: 15, rerolls_left: 3 } };
  const roll = read(rec);
  assert.equal(parseRecommendation(rec).summary, "Reroll");
  assert.equal(roll.choice, "Reroll");
  assert.ok(!roll.rows.some(r => r.chosen));
  assert.deepEqual(roll.reroll, { improvement: 20, threshold: 15, left: 3 });
});

test("the same drink replacing different slots selects only the recommended swap", () => {
  const ranked = [0, 1].map(replace_slot => ({ candidate: "D", replace_slot, delta_vs_base: 10 }));
  assert.deepEqual(read({ pick: "D", replace_slot: 1, ranked }, "drink_pick").rows.map(r => r.chosen), [false, true]);
});

test("consult selection includes the action, and all offers remain accessible", () => {
  const options = Array.from({ length: 12 }, (_, i) => ({ kind: i ? "upgrade" : "delete", target: "A", delta_vs_base: 30 - i }));
  const result = read({ best: options[1], options }, "consult");
  assert.equal(result.rows.length, 12);
  assert.equal(result.rows.filter(r => r.chosen).length, 1);
  assert.equal(result.choice, "Upgrade A");
});

test("SP lesson and event availability use the recorded choice identity", () => {
  const ranked = [false, true].map(sp => ({ kind: "lesson", stat: "vi", sp, score: 200 }));
  const schedule = read({ kind: "lesson", stat: "vi", action: { sp: true }, ranked }, "week_schedule");
  assert.equal(schedule.choice, "SP Lesson Vi");
  assert.equal(schedule.metric, "priority");
  const event = read({ action: "choose", choice_index: 1, ranked: [
    { kind: "event", target: "A", score: 30, available: false, choice_index: 0 },
    { kind: "event", target: "B", score: 0, available: true, choice_index: 1 },
  ] }, "event_choice");
  assert.equal(event.choice, "B");
  assert.ok(event.rows[1].unavailable);
});

test("compact, malformed and unrelated feeds do not invent scores", () => {
  assert.equal(read({ action: "confirm_card", pick: "A" }), null);
  assert.equal(read({ ranked: [null, {}, { candidate: "B", delta_vs_base: "bad" }] }), null);
  assert.equal(battleComparison({ active: true, source: "road", recommend: { ranked: [{}] } }), null);
  const battle = battleComparison({ active: true, source: "produce", played: { action: 2, name: "B" },
    recommend: { ranked: [{ action: 1, name: "A", mean: 2, rollouts: 10 }, { action: 2, name: "B", mean: 1, rollouts: 10 }] } });
  assert.deepEqual(battle.rows.map(r => r.chosen), [false, true]);
});

test("unnamed confirmations do not read as skips", () => {
  assert.equal(parseRecommendation({ action: "confirm_overflow", pick: null }).summary, "Confirm kept drinks");
  assert.equal(parseRecommendation({ action: "confirm_card", pick: null }).summary, "Confirm card");
  assert.equal(parseRecommendation({ action: "confirm_skip_drink", pick: null }).summary, "Skip");
});

test("an exchange with no matching score does not borrow a different item's score", () => {
  const best = { kind: "tap_exchange", item_kind: "buy_card", target: "A", slot: [8, 4] };
  const options = [{ kind: "buy_card", target: "B", slot: [8, 4], delta_vs_base: 15 }];
  const result = read({ best, options }, "consult");
  assert.equal(result.choice, "Buy card A");
  assert.equal(result.rows[0].chosen, false);
  assert.match(result.reason, /missing/);
});

test("different customizations of a single card have distinct labels", () => {
  const options = ["Power", "Cost"].map(step_label => ({ kind: "custom_option", target: "A", step_label, delta_vs_base: 50 }));
  const result = read({ best: { ...options[1], kind: "tap_customize_confirm" }, options }, "consult");
  assert.equal(result.choice, "Customize A Cost");
  assert.notEqual(result.rows[0].label, result.rows[1].label);
});

test("stopped logs prefer the recorded reason and only count consecutive plans on the same screen", () => {
  const step = { screen: "event_choice", planned_tap: { label: "A", reason: "preview" } };
  const repeated = Array(4).fill(step);
  assert.equal(stopNotice("stopped", repeated), "「A」 planned 4 times in a row");
  assert.equal(stopNotice("stopped", [...repeated, { ...step, reason: "Limit reached" }]), "Limit reached");
  assert.equal(stopNotice("running", repeated), null);
  assert.equal(stopNotice("stopped", [...repeated, { ...step, screen: "consult" }, step, step]), null);
  assert.equal(stopNotice("stopped", [...repeated, { ...step, planned_tap: { label: "B" } }]), null);
  assert.equal(stopNotice("stopped", [...repeated, {}]), null);
});

const reserve = {
  exam_kind: "midterm", capacity: 3, deals: 16, offer_weeks: [4, 5],
  drinks: ["Drink A", "Drink A", "Drink B"], exam_values: [8, 2, 4],
  drink_values: [6, 0, 4], replacement_chance: [0.25, 1, 0],
};

test("lesson forecasts preserve duplicate starting slots across hand changes", () => {
  const exam = { active: true, source: "produce", drink_reserve: reserve, view: { turn: 2, drinks: ["Drink B"] } };
  const hand = battleComparison(exam);
  assert.deepEqual(hand.rows, []);
  assert.deepEqual(hand.forecast.slots, [
    { name: "Drink A", examValue: 8, keepValue: 6, replacement: 0.25 },
    { name: "Drink A", examValue: 2, keepValue: 0, replacement: 1 },
    { name: "Drink B", examValue: 4, keepValue: 4, replacement: 0 },
  ]);
  const ranked = battleComparison({ ...exam, recommend: { ranked: [{ action: "skip", mean: 9, rollouts: 3 }] } });
  assert.equal(ranked.rows.length, 1);
  assert.deepEqual(ranked.forecast, hand.forecast);
  assert.equal(battleComparison({ ...exam, source: "road" }), null);
  assert.equal(battleComparison({ ...exam, active: false }), null);
});

test("a saved lesson owns its own forecast, with no fallback from later battles", () => {
  const ev = { step: 7, screen: "lesson_or_exam", week: 12, drink_reserve: { ...reserve, exam_kind: "final" } };
  assert.equal(comparison(ev).forecast.exam, "Final");
  assert.equal(comparison(ev).context, "W12 · Lesson · #7");
  assert.equal(comparison({ ...ev, screen: "week_schedule" }), null);
  assert.equal(comparison({ ...ev, drink_reserve: null }), null);
});

test("incomplete forecasts never shift slot values or obscure valid move scores", () => {
  for (const invalid of [{ drink_values: [8, 2] }, { replacement_chance: [0, 1.1, 0] },
    { exam_values: [8, 2, NaN] }, { drinks: ["A", "", "B"] }, { exam_kind: "other" }]) {
    const drink_reserve = { ...reserve, ...invalid };
    assert.equal(comparison({ screen: "lesson_or_exam", drink_reserve }), null);
    const ranked = battleComparison({ active: true, source: "produce", drink_reserve,
      recommend: { ranked: [{ action: "skip", mean: 9, rollouts: 3 }] } });
    assert.equal(ranked.rows.length, 1);
    assert.equal(ranked.forecast, undefined);
  }
});

test("lesson order and tiny Perfect tie-breaks use solver value while mean stays a score forecast", () => {
  const exam = { active: true, source: "produce", drink_reserve: reserve, view: { turn: 4 },
    history: [{ turn: 3, action: "skip", pending: true }],
    played: { action: "skip", name: "スキップ" },
    recommend: { objective: "lesson", ranked: [
      { action: "skip", name: "スキップ", value: 90.001231, mean: 85, se: 1, rollouts: 10 },
      { action: "drink:1", name: "Drink A", value: 90.00123, mean: 91, se: 2, rollouts: 10 },
    ] } };
  const pending = battleComparison(exam);
  assert.equal(pending.metric, "lesson");
  assert.equal(pending.played, false);
  assert.equal(pending.pending, true);
  assert.equal(pending.context, "Lesson · Turn 3");
  assert.deepEqual(pending.rows.map(r => [r.value, r.mean, r.se]), [[90.001231, 85, 1], [90.00123, 91, 2]]);
  assert.equal(pending.rows[0].chosen, true);

  const landed = battleComparison({ ...exam, history: [{ turn: 3, action: "drink:1", pending: false }],
    played: { action: "drink:1", name: "Drink A" } });
  assert.equal(landed.played, true);
  assert.equal(landed.pending, false);
  assert.equal(landed.choice, "Drink 2 · Drink A");
  assert.deepEqual(landed.rows.map(r => r.chosen), [false, true]);
  assert.equal(battleComparison({ ...exam, recommend: null }).rows.length, 0);
});

test("only lesson utilities replace means, and beam estimates are not repeated as separate scores", () => {
  const exam = { active: true, source: "produce" };
  const ranked = [{ action: 4, value: 50.12345, mean: 50.1, rollouts: 10, se: 0.2 }];
  const lesson = battleComparison({ ...exam, recommend: { objective: "lesson", ranked } });
  assert.equal(lesson.metric, "lesson");
  assert.equal(lesson.rows[0].value, 50.12345);
  assert.equal(lesson.rows[0].mean, undefined);
  assert.equal(lesson.rows[0].se, undefined);
  for (const objective of ["mean", "target", undefined]) {
    const ordinary = battleComparison({ ...exam, recommend: { objective, ranked } });
    assert.equal(ordinary.metric, "battle");
    assert.equal(ordinary.rows[0].value, 50.1);
  }
});

test("the captured midterm keeps its order, scores, raw names, drink slots and selected card", () => {
  const replay = battleComparison(midterm);
  assert.deepEqual(replay.rows.slice(0, 4).map(r => [r.label, r.value, r.detail]), [
    ["発勝負", 2668.5, "587 simulations"],
    ["Drink 1 · 初星水", 2659.7, "36 simulations"],
    ["Drink 2 · 初星ホエイプロテイン", 2621.1, "555 simulations"],
    ["ステップの基本+", 2610, "587 simulations"],
  ]);
  assert.equal(replay.subject, replay.rows[0].subject);
  assert.deepEqual(replay.rows.map(r => r.subject), [
    { kind: "card", name: "発勝負", hand: midterm.view.hand[1] },
    { kind: "drink", name: "初星水", slot: 0 },
    { kind: "drink", name: "初星ホエイプロテイン", slot: 1 },
    { kind: "card", name: "ステップの基本+", hand: midterm.view.hand[0] },
    "skip",
  ]);
  const landed = battleComparison({ ...midterm, played: midterm.recommend.ranked[2],
    history: [{ action: "drink:1", pending: false }] });
  assert.equal(landed.subject, landed.rows[2].subject);
  assert.equal(landed.rows[0].subject.hand, undefined);
});

test("catalogue identity comes from the typed action, never a substring or a changed hand", () => {
  const ranked = [2, "drink:0", "drink:2", "drink:?", "skip"].map(action =>
    ({ action, name: "アイスコーヒ一", mean: 1, rollouts: 10 }));
  const { rows } = battleComparison({ ...midterm, recommend: { ranked } });
  assert.equal(rows[0].subject.hand, undefined);
  assert.equal(rows[0].subject.kind, "card");
  assert.deepEqual(rows.slice(1).map(r => r.subject), [
    { kind: "drink", name: "アイスコーヒ一", slot: 0 },
    { kind: "drink", name: "アイスコーヒ一", slot: 2 },
    undefined, "skip",
  ]);
  const event = read({ choice_index: 1, ranked: [
    { kind: "event", target: "初星水", score: 7, choice_index: 1 },
  ] }, "event_choice");
  assert.equal(event.subject, undefined);
  assert.equal(event.rows[0].subject, undefined);
});

test("offers, upgrades and exchanges look up the target independently of the display text", () => {
  const ranked = [{ candidate: "初星水", replaced: "初星ホエイプロテイン", delta_vs_base: 1 }];
  assert.deepEqual(read({ pick: "初星水", ranked }, "drink_pick").subject, { kind: "drink", name: "初星水" });
  const options = [
    { kind: "buy_item", target: "ばくおんライオン+", delta_vs_base: 2 },
    { kind: "upgrade", target: "一発勝負", delta_vs_base: 1 },
    { kind: "custom_option", target: "発勝負＋", step_label: "集中+ Lv1", delta_vs_base: 0 },
  ];
  const shop = read({ best: options[0], options }, "consult");
  assert.deepEqual(shop.rows.map(r => r.subject), [
    { kind: "item", name: "ばくおんライオン+" },
    { kind: "card", name: "一発勝負" },
    { kind: "card", name: "発勝負+" },
  ]);
  assert.equal(shop.subject, shop.rows[0].subject);
  assert.equal(read({ pick: null, ranked: offers }).subject, "skip");
  assert.equal(read({ action: "reroll_offer", pick: null, ranked: offers }).subject, "reroll");
});

// Selected fields from the 20261212-164107 Agitato run, W14 #9 and W15 #24.
const cardOffer = {
  action: "select_card",
  pick: "天真爛漫",
  ranked: [
    { candidate: "天真爛漫", mean_score: 49639.62, delta_vs_base: 2682.19, win_rate_vs_base: 0.5625, se: 4789.75 },
    { candidate: "仕切り直し", mean_score: 47633.53, delta_vs_base: 676.09, win_rate_vs_base: 0.5, se: 4694.56 },
    { candidate: "覚醒", mean_score: 39534.12, delta_vs_base: -7423.31, win_rate_vs_base: 0.375, se: 3592.13 },
  ],
};
const eventChoice = {
  action: "choose",
  choice: "日 お金を『取る』から",
  choice_index: 0,
  score: 0.0,
  ranked: [
    { choice_index: 0, score: 0.0, matched_effect_id: null, trouble_penalty: false, kind: "event", target: "日 お金を『取る』から", available: true, reason: "Screen text" },
    { choice_index: 1, score: 0.0, matched_effect_id: null, trouble_penalty: false, kind: "event", target: "立つ鳥跡を濁さずから", available: true, reason: "Screen text" },
    { choice_index: 2, score: 0.0, matched_effect_id: null, trouble_penalty: false, kind: "event", target: "Lastly （最後に）から", available: true, reason: "Screen text" },
  ],
};

test("paired exam gain includes both sides of every whisker and allows for separate rounding", () => {
  const c = read(cardOffer);
  const scale = gainScale(c);
  assert.equal(scale.label, "Unchanged");
  assert.equal(scale.approximate, true);
  assert.equal(scale.baseline.toFixed(2), "46957.43");
  assert.equal(scale.high.toFixed(2), "11015.44");
  assert.ok(c.rows[0].se > c.rows[0].value);
  assert.ok(c.rows[2].value < 0);
});

test("skip and P-item baselines, incomplete shops and inconsistent estimates", () => {
  const keep = read({ pick: null, ranked: [...offers.slice(0, 1), { candidate: null, mean_score: 180, delta_vs_base: 0 }] });
  assert.equal(gainScale(keep).baseline, 180);
  assert.equal(gainScale(keep).approximate, false);
  const item = read({ action: "select_pitem_slot", pick: "A", ranked: [
    { candidate: "A", mean_score: 190, delta_vs_base: 10 },
    { candidate: "B", mean_score: 180, delta_vs_base: 0 },
  ] }, "drink_pick");
  assert.equal(gainScale(item).label, "Lowest offer");
  assert.equal(gainScale(item).baseline, 180);
  assert.equal(gainScale(item).hasError, false);
  assert.match(item.context, /P-item/);
  const shop = read({ best: { kind: "upgrade" }, options: [{ kind: "upgrade", delta_vs_base: 5, se: -5 }] }, "consult");
  assert.equal(gainScale(shop).baseline, null);
  assert.equal(gainScale(shop).hasError, false);
  assert.equal(shop.rows[0].se, null);
  keep.rows[0].mean = 999;
  assert.equal(gainScale(keep).baseline, null);
});

test("W15 screen titles alone give no priority while verified zero is a score", () => {
  const c = read(eventChoice, "event_choice");
  assert.deepEqual(c.rows.map(r => r.value), [null, null, null]);
  assert.equal(c.choice, eventChoice.choice);
  assert.equal(c.rows[0].chosen, true);
  assert.equal(parseRecommendation(eventChoice).score, null);
  const ranked = [
    { ...eventChoice.ranked[0], effect_source: "screen", effect_summary: "HP +0" },
    { ...eventChoice.ranked[1], effect_source: "unknown", score: null },
    { ...eventChoice.ranked[2], matched_effect_id: "known", reason: "Master data" },
  ];
  const newer = read({ ...eventChoice, ranked }, "event_choice");
  assert.deepEqual(newer.rows.map(r => r.value), [0, null, 0]);
  assert.equal(newer.rows[0].detail, "HP +0");
  assert.equal(parseRecommendation({ ...eventChoice, ranked }).score, 0);
});

test("run history keeps complete readings in step order and updates the live step once", () => {
  const stats = { vo: 1050, da: 634, vi: 1250 };
  const rows = statReadings([{ step: 20, stats }, { step: 2, stats }, { step: 7 },
    { step: 8, stats: { ...stats, vo: 0 } }, { stats }], { step: 20, week: 15, stats: { ...stats, vi: 1720 } });
  assert.deepEqual(rows.map(p => [p.step, p.vi]), [[2, 1250], [20, 1720]]);
});

test("a forecast supplies only its own final evaluation interval, even for mixed priorities", () => {
  const f = { mean: 16000, low: 15900, high: 16100, n: 64, p10: 15400, p90: 16900 };
  const ranked = [
    { ...cardOffer.ranked[0], produce_forecast: f },
    { ...cardOffer.ranked[1], produce_forecast: { mean: 15980, low: 15700, high: 16080, n: 64 } },
    cardOffer.ranked[2],
  ];
  const c = read({ ...cardOffer, ranked });
  assert.deepEqual(decisionScale(c), { kind: "evaluation", low: 15700, high: 16100, markers: [{ grade: "SS", threshold: 16000 }] });
  assert.equal(c.rows[0].evaluation.p10, 15400);
  assert.equal(c.rows[1].evaluation.p10, undefined);
  assert.equal(c.rows[2].evaluation, undefined);
  assert.equal(c.rows[2].value, -7423.31);
  const priority = read({ kind: "class", ranked: [{ kind: "class", score: 21, produce_forecast: f }] }, "week_schedule");
  assert.equal(priority.rows[0].value, 21);
  assert.equal(decisionScale(priority).kind, "evaluation");
});

test("incomplete confidence intervals never use quantiles, standard errors or exam means", () => {
  const f = { mean: 16000, n: 32, p10: 13400, p90: 18000 };
  for (const produce_forecast of [f, { ...f, low: 18000, high: 19900 }, { ...f, low: 1000, high: 19000, n: 1 }]) {
    const c = read({ pick: "A", ranked: [{ ...offers[0], produce_forecast }] });
    assert.equal(c.rows[0].evaluation, undefined);
    assert.equal(decisionScale(c).kind, "gain");
  }
});

test("waiting for evidence selects nothing, preview and confirmation stay distinct", () => {
  const action = a => read({ ...eventChoice, action: a }, "event_choice");
  assert.equal(action("wait_event_effects").rows.some(r => r.chosen), false);
  assert.equal(action("preview_choice").eventAction, "preview_choice");
  assert.equal(action("preview_choice").rows[0].chosen, true);
  assert.equal(action("confirm_choice").eventAction, "confirm_choice");
});

test("the pinned 初 grade extract matches every threshold used by gk-produce", () => {
  const source = readFileSync(new URL("../../crates/gk-produce/src/rating.rs", import.meta.url), "utf8");
  const table = source.split("pub const PRODUCE_GRADE_THRESHOLDS:")[1].split("];")[0];
  const rows = [...table.matchAll(/\(([\d_]+), "(.*?)"\)/g)];
  assert.deepEqual(grades, rows.map(([, score, grade]) => ({ grade, threshold: Number(score.replaceAll("_", "")) })));
});

test("all cutoffs include equality, no false crossings at the lower endpoint or F floor", () => {
  for (const [i, g] of grades.entries()) {
    const t = g.threshold;
    const before = grades[i - 1] ?? grades[0];
    assert.deepEqual(gradeAt(t - 0.001), before);
    assert.deepEqual(gradeAt(t), g);
    assert.deepEqual(gradeAt(t + 0.001), g);
    assert.deepEqual(nextGrade(t), grades[i + 1]);
    assert.deepEqual(gradeRange(t - 1, t), { start: before, crossed: i ? [g] : [] });
    assert.deepEqual(gradeRange(t, t + 1), { start: g, crossed: [] });
    assert.deepEqual(gradeRange(t, t), { start: g, crossed: [] });
  }
  assert.deepEqual(gradeRange(-1, 30000), { start: grades[0], crossed: grades.slice(1) });
});

test("shared scale includes adjacent A+ and S on W14, but preserves tight comparisons and point intervals", () => {
  const scale = (low, high) => decisionScale({ rows: [{ evaluation: { low, high } }] });
  assert.deepEqual(scale(11749.948246922882, 12706.151585056405), {
    kind: "evaluation", low: 11500, high: 13000, markers: grades.slice(8, 10),
  });
  assert.deepEqual(scale(17998, 17999), { kind: "evaluation", low: 17998, high: 17999, markers: [] });
  assert.deepEqual(scale(18000, 18000).markers, [{ grade: "SS+", threshold: 18000 }]);
  assert.deepEqual(scale(27000, 27000).markers, []);
  assert.deepEqual(scale(0, 30000).markers, grades);
});
