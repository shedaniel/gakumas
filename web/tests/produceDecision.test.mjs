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

test("terminal card_pick surfaces reroll (再抽選), skip (スキップ), and all cards with ±1 SE", () => {
  const terminal = {
    best_index: 4,
    choices: [
      { kind: "save" },
      { kind: "card", name: "天真爛漫" },
      { kind: "card", name: "仕切り直し" },
      { kind: "card", name: "覚醒" },
      { kind: "reroll", allow_skip: true },
    ],
    ranked: [
      { index: 4, mean_grade: 18350.5, delta_vs_base: 240.5, paired_se_vs_base: 42.1, win_rate_vs_base: 0.75 },
      { index: 1, mean_grade: 18290.0, delta_vs_base: 180.0, paired_se_vs_base: 38.4, win_rate_vs_base: 0.6875 },
      { index: 2, mean_grade: 18150.25, delta_vs_base: 40.25, paired_se_vs_base: 31.0, win_rate_vs_base: 0.5625 },
      { index: 0, mean_grade: 18110.0, delta_vs_base: 0.0, paired_se_vs_base: 0.0, win_rate_vs_base: 0.5 },
      { index: 3, mean_grade: 17980.0, delta_vs_base: -130.0, paired_se_vs_base: 50.2, win_rate_vs_base: 0.25, eliminated: true, seeds_evaluated: 8 },
    ],
  };

  // When reroll wins: 再抽選 is chosen and all 5 choices render with E[Eval], delta, and ±1 SE.
  const rerollWon = comparison({
    screen: "card_pick", step: 10, week: 6, terminal,
    recommendation: {
      pick: null, action: "reroll_offer",
      reroll: { action: "reroll", reason: "highest mean final evaluation", rerolls_left: 4 },
      ranked: [{ candidate: "天真爛漫", delta_vs_base: 180.0, mean_score: 18290.0, se: 38.4 }],
    },
  });
  assert.equal(rerollWon.terminal, true);
  assert.equal(rerollWon.choice, "再抽選");
  assert.equal(rerollWon.subject, "reroll");
  assert.equal(rerollWon.rows.length, 5);
  assert.deepEqual(rerollWon.rows.map(r => r.label), ["再抽選", "天真爛漫", "仕切り直し", "スキップ", "覚醒"]);
  assert.deepEqual(rerollWon.rows.map(r => r.chosen), [true, false, false, false, false]);
  assert.deepEqual(rerollWon.rows.map(r => r.subject), [
    "reroll",
    { kind: "card", name: "天真爛漫" },
    { kind: "card", name: "仕切り直し" },
    "skip",
    { kind: "card", name: "覚醒" },
  ]);
  assert.equal(rerollWon.rows[0].mean, 18350.5);
  assert.equal(rerollWon.rows[0].value, 240.5);
  assert.equal(rerollWon.rows[0].se, 42.1);
  assert.match(rerollWon.rows[4].detail, /早期除外 \(8 seeds\)/);
  const scale = gainScale(rerollWon);
  assert.equal(scale.terminal, true);
  assert.equal(scale.hasError, true);
  assert.equal(scale.baseline, 18110.0);
  assert.equal(scale.approximate, false);

  // When a card wins: 再抽選 is STILL surfaced as a non-chosen row!
  const cardWon = comparison({
    screen: "card_pick", step: 11, week: 6,
    terminal: { ...terminal, best_index: 1 },
    recommendation: {
      pick: "天真爛漫", action: "select_card",
      ranked: [{ candidate: "天真爛漫", delta_vs_base: 180.0, mean_score: 18290.0, se: 38.4 }],
    },
  });
  assert.equal(cardWon.choice, "天真爛漫");
  assert.equal(cardWon.rows.length, 5);
  assert.ok(cardWon.rows.some(r => r.label === "再抽選" && !r.chosen && r.se === 42.1));
  assert.ok(cardWon.rows.some(r => r.label === "スキップ" && !r.chosen));
});

test("terminal drink_pick, deck pickers, schedule, event, consult, training, and memory_finish surface all choices", () => {
  // 1. drink_pick with slot replacement + skip
  const drink = comparison({
    screen: "drink_pick", step: 12, week: 7,
    recommendation: { pick: "初星水", replace_slot: 1, replaced: "プロテイン", ranked: [] },
    terminal: {
      best_index: 2,
      choices: [
        { kind: "save" },
        { kind: "drink", name: "初星水", index: 0, replaced: "初星ブレンド" },
        { kind: "drink", name: "初星水", index: 1, replaced: "プロテイン" },
      ],
      ranked: [
        { index: 2, mean_grade: 18400, delta_vs_base: 120, paired_se_vs_base: 22 },
        { index: 1, mean_grade: 18310, delta_vs_base: 30, paired_se_vs_base: 18 },
        { index: 0, mean_grade: 18280, delta_vs_base: 0, paired_se_vs_base: 0 },
      ],
    },
  });
  assert.deepEqual(drink.rows.map(r => r.label), [
    "初星水 · プロテインと入替",
    "初星水 · 初星ブレンドと入替",
    "スキップ",
  ]);
  assert.deepEqual(drink.rows.map(r => r.chosen), [true, false, false]);

  // 2. change_pick / upgrade_pick / delete_pick with save (温存 / キャンセル)
  for (const [screen, kind, key] of [
    ["change_pick", "change", "change"],
    ["upgrade_pick", "upgrade", "upgrade"],
    ["delete_pick", "delete", "delete"],
  ]) {
    const picker = comparison({
      screen, step: 13, week: 8,
      recommendation: { [key]: null, action: `cancel_${kind}` },
      terminal: {
        best_index: 0,
        choices: [{ kind: "save" }, { kind, index: 0, card_name: "表情の基本" }],
        ranked: [
          { index: 0, mean_grade: 18200, delta_vs_base: 0, paired_se_vs_base: 0 },
          { index: 1, mean_grade: 18150, delta_vs_base: -50, paired_se_vs_base: 14 },
        ],
      },
    });
    assert.deepEqual(picker.rows.map(r => r.label), ["温存 / キャンセル", "表情の基本"]);
    assert.deepEqual(picker.rows.map(r => r.chosen), [true, false]);
    assert.equal(picker.rows[1].se, 14);
  }

  // 3. week_schedule with lesson (normal + SP) and activities
  const sched = comparison({
    screen: "week_schedule", step: 14, week: 9,
    recommendation: { kind: "lesson", stat: "vo", action: { sp: true } },
    terminal: {
      best_index: 0,
      choices: [
        { kind: "lesson", stat: "vo", sp: true },
        { kind: "lesson", stat: "da", sp: false },
        { kind: "activity", name: "consult" },
        { kind: "activity", name: "rest" },
      ],
      ranked: [
        { index: 0, mean_grade: 18600, delta_vs_base: 0, paired_se_vs_base: 0 },
        { index: 2, mean_grade: 18510, delta_vs_base: -90, paired_se_vs_base: 25 },
        { index: 1, mean_grade: 18420, delta_vs_base: -180, paired_se_vs_base: 30 },
        { index: 3, mean_grade: 18300, delta_vs_base: -300, paired_se_vs_base: 35 },
      ],
    },
  });
  assert.equal(sched.metric, "gain");
  assert.equal(sched.terminal, true);
  assert.deepEqual(sched.rows.map(r => r.label), ["SP レッスン Vo", "相談", "レッスン Da", "休む"]);
  assert.deepEqual(sched.rows.map(r => r.chosen), [true, false, false, false]);
  assert.equal(gainScale(sched).label, "Baseline");

  // 4. event_choice with terminal + unavailable choice preserved
  const ev = comparison({
    screen: "event_choice", step: 15, week: 10,
    recommendation: {
      action: "confirm_choice", choice_index: 1, choice: "ダンスを練習",
      ranked: [
        { choice_index: 0, kind: "event", target: "ボーカルを練習", available: true, effect_summary: "Vo+30" },
        { choice_index: 1, kind: "event", target: "ダンスを練習", available: true, effect_summary: "Da+40" },
        { choice_index: 2, kind: "event", target: "特別な選択", available: false, reason: "体力不足" },
      ],
    },
    terminal: {
      best_index: 1,
      choices: [
        { kind: "event", label: "ボーカルを練習", stats: [30, 0, 0] },
        { kind: "event", label: "ダンスを練習", stats: [0, 40, 0] },
      ],
      ranked: [
        { index: 1, mean_grade: 18750, delta_vs_base: 85, paired_se_vs_base: 19 },
        { index: 0, mean_grade: 18665, delta_vs_base: 0, paired_se_vs_base: 0 },
      ],
    },
  });
  assert.equal(ev.choice, "ダンスを練習");
  assert.deepEqual(ev.rows.map(r => [r.label, r.chosen, !!r.unavailable]), [
    ["ダンスを練習", true, false],
    ["ボーカルを練習", false, false],
    ["特別な選択", false, true],
  ]);

  // 5. consult shop even when exit wins and options is empty (reads shop_forecast inline!)
  const shopExit = comparison({
    screen: "consult", step: 16, week: 11,
    recommendation: {
      best: { kind: "exit", reason: "saving points maximizes mean final evaluation" },
      options: [],
      shop_forecast: {
        best_index: 0,
        choices: [
          { kind: "save" },
          { kind: "card", name: "国民的アイドル", price: 120 },
          { kind: "drink", name: "特製ハブ茶", price: 60 },
          { kind: "upgrade", index: 0, card_name: "表情の基本", price: 100 },
          { kind: "delete", index: 1, card_name: "目線の基本", price: 100 },
        ],
        ranked: [
          { index: 0, mean_grade: 18800, delta_vs_base: 0, paired_se_vs_base: 0 },
          { index: 1, mean_grade: 18770, delta_vs_base: -30, paired_se_vs_base: 21 },
          { index: 3, mean_grade: 18740, delta_vs_base: -60, paired_se_vs_base: 18 },
          { index: 2, mean_grade: 18710, delta_vs_base: -90, paired_se_vs_base: 15 },
          { index: 4, mean_grade: 18680, delta_vs_base: -120, paired_se_vs_base: 20 },
        ],
      },
    },
  });
  assert.equal(shopExit.choice, "温存");
  assert.deepEqual(shopExit.rows.map(r => r.label), [
    "温存",
    "購入 国民的アイドル",
    "強化 表情の基本",
    "購入 特製ハブ茶",
    "削除 目線の基本",
  ]);
  assert.deepEqual(shopExit.rows.map(r => r.chosen), [true, false, false, false, false]);

  // 6. training (特別指導) with inline training.terminal
  const train = comparison({
    screen: "consult", step: 17, week: 12,
    recommendation: { best: { kind: "customize", target: "国民的アイドル", step_label: "好調+2" } },
    training: {
      terminal: {
        best_index: 1,
        choices: [
          { kind: "save" },
          { kind: "training", index: 0, card_name: "国民的アイドル", step_label: "好調+2", picks: [1], price: 100 },
          { kind: "upgrade", index: 1, card_name: "表情の基本", price: 100 },
        ],
        ranked: [
          { index: 1, mean_grade: 19050, delta_vs_base: 150, paired_se_vs_base: 28 },
          { index: 0, mean_grade: 18900, delta_vs_base: 0, paired_se_vs_base: 0 },
          { index: 2, mean_grade: 18870, delta_vs_base: -30, paired_se_vs_base: 16 },
        ],
      },
    },
  });
  assert.deepEqual(train.rows.map(r => r.label), [
    "カスタマイズ 国民的アイドル (好調+2)",
    "温存",
    "強化 表情の基本",
  ]);
  assert.deepEqual(train.rows.map(r => r.chosen), [true, false, false]);

  // 7. memory_finish comparison
  const mem = comparison({
    screen: "lobby", step: 99, week: 18,
    recommendation: {
      action: "auto_memory_finish",
      picked: "after",
      comparison: {
        pick: "after",
        produce_score_a: 18100.0,
        produce_score_b: 18320.5,
        produce_diff: 220.5,
        paired_se: 34.2,
        reason: "Memory B leads Produce E[Eval]",
      },
    },
  });
  assert.equal(mem.choice, "再生成後 (Memory B)");
  assert.equal(mem.terminal, true);
  assert.deepEqual(mem.rows.map(r => [r.label, r.chosen, r.value, r.se]), [
    ["再生成後 (Memory B)", true, 220.5, 34.2],
    ["再生成前 (Memory A)", false, 0, 0],
  ]);
});

test("final_retry produces Retry vs Keep comparison with 2x2 scenario matrix and payment details", () => {
  const scenarios = [
    {
      turns: "recorded", opponents: "observed", expected_evaluation: 17692.92, delta: 917.92,
      se: 177.08, lower_gain: 570.84, improve_probability: 0.75, worse_probability: 0.25,
      ss_plus_probability: 0.375, sss_probability: 0.0,
    },
    {
      turns: "recorded", opponents: "resampled", expected_evaluation: 17747.25, delta: 972.25,
      se: 200.08, lower_gain: 580.10, improve_probability: 0.7917, worse_probability: 0.2083,
      ss_plus_probability: 0.375, sss_probability: 0.0417,
    },
    {
      turns: "reshuffled", opponents: "observed", expected_evaluation: 17733.75, delta: 958.75,
      se: 156.15, lower_gain: 652.69, improve_probability: 0.8333, worse_probability: 0.1667,
      ss_plus_probability: 0.4167, sss_probability: 0.0,
    },
    {
      turns: "reshuffled", opponents: "resampled", expected_evaluation: 17679.42, delta: 904.42,
      se: 163.03, lower_gain: 584.88, improve_probability: 0.8333, worse_probability: 0.1667,
      ss_plus_probability: 0.4167, sss_probability: 0.0,
    },
  ];
  const baseForecast = {
    retry: true,
    current_evaluation: 16775,
    expected_evaluation: 17692.92,
    delta: 917.92,
    se: 177.08,
    lower_gain: 570.84,
    improve_probability: 0.75,
    deals: 24,
    ss_plus_range: [0.375, 0.4167],
    sss_range: [0.0, 0.0417],
    worse_range: [0.1667, 0.25],
    scenarios,
  };
  const observed = {
    score: 257681, rank: 3, rivals: [401123, 259130, 129605, 121632],
    midterm_score: 37469, rival_mult: 2.25,
  };

  // 1. retry_final on exam_ranking
  const retry = comparison({
    screen: "exam_ranking", week: 18, step: 119,
    recommendation: { action: "retry_final" },
    final_retry: {
      payment: { currency: "retry_allowance", amount: 1, display: "あと3回" },
      forecast: baseForecast,
      observed,
      summary: "retry: limiting recorded turns / observed opponents",
    },
  });
  assert.equal(retry.context, "W18 · Final Retry · #119");
  assert.equal(retry.choice, "再挑戦 (Retry)");
  assert.equal(retry.terminal, true);
  assert.equal(retry.metric, "gain");
  assert.deepEqual(retry.rows.map(r => [r.label, r.chosen, r.value, r.se]), [
    ["再挑戦 (Retry)", true, 917.92, 177.08],
    ["確定 (Keep)", false, 0, 0],
  ]);
  const scale = gainScale(retry);
  assert.equal(scale.baseline, 16775);
  assert.equal(scale.hasError, true);
  assert.equal(retry.finalRetry.scenarios.length, 4);
  assert.deepEqual(retry.finalRetry.scenarios.map(s => s.limiting), [true, false, false, false]);
  assert.deepEqual(retry.finalRetry.ssPlusRange, [0.375, 0.4167]);
  assert.deepEqual(retry.finalRetry.observed.rivals, [401123, 259130, 129605, 121632]);
  assert.equal(retry.finalRetry.payment.display, "あと3回");

  // 2. confirm_final_ticket with ticket balance
  const ticket = comparison({
    screen: "setup_modal", week: 18, step: 121,
    recommendation: { action: "confirm_final_ticket" },
    final_retry: {
      payment: { currency: "item-produce_continue-1", amount: 1, display: "再挑戦チケット", balance: 272 },
      forecast: baseForecast,
      observed,
    },
  });
  assert.equal(ticket.context, "W18 · Final Ticket · #121");
  assert.equal(ticket.finalRetry.payment.balance, 272);
  assert.equal(ticket.finalRetry.payment.display, "再挑戦チケット");

  // 3. keep_final selects Keep even if expected_evaluation is slightly negative
  const keep = comparison({
    screen: "exam_ranking", week: 18, step: 125,
    recommendation: { action: "keep_final" },
    final_retry: {
      forecast: {
        retry: false, current_evaluation: 18900, expected_evaluation: 18750,
        delta: -150, se: 110, lower_gain: -365, improve_probability: 0.3, deals: 24, scenarios: [],
      },
    },
  });
  assert.equal(keep.choice, "確定 (Keep)");
  assert.deepEqual(keep.rows.map(r => [r.label, r.chosen]), [
    ["確定 (Keep)", true],
    ["再挑戦 (Retry)", false],
  ]);

  // 4. Malformed final_retry falls back cleanly to null
  assert.equal(comparison({
    screen: "exam_ranking", week: 18, step: 130,
    final_retry: { forecast: { retry: true, delta: "bad" } },
  }), null);
});
