import { z } from "zod";
import grades from "./produceGrades.json" with { type: "json" };
import type { ExamLive, HandCard } from "./exam";
import type { ProduceEvent } from "./produce";

type Fields = Record<string, unknown>;
const object = (x: unknown): Fields | null =>
  x && typeof x === "object" && !Array.isArray(x) ? x as Fields : null;
const num = (x: unknown) => typeof x === "number" && Number.isFinite(x) ? x : null;
const str = (x: unknown) => typeof x === "string" && x.trim() ? x.trim() : null;
const names: Record<string, string> = {
  event_choice: "Event", consult: "Consult", rest: "Rest", lesson: "Lesson", class: "Class", oikomi: "Intensive lesson",
  allowance: "Allowance", outing: "Outing", buy_card: "Buy card", buy_drink: "Buy drink",
  custom_option: "Customize", customize: "Customize", handoff_battle: "Battle", reroll_offer: "Reroll",
  week_schedule: "Schedule", card_pick: "Card", drink_pick: "Drink", upgrade_pick: "Upgrade",
  change_pick: "Change", delete_pick: "Delete", lesson_or_exam: "Battle",
  confirm_pitem: "Confirm P-item", confirm_overflow: "Confirm kept drinks", select_overflow_drink: "Select drink to keep",
  retry_final: "Retry final", keep_final: "Keep final", confirm_final_ticket: "Confirm final ticket",
};
function title(key: string) {
  return Object.hasOwn(names, key) ? names[key] : key.replaceAll("_", " ").replace(/^./, c => c.toUpperCase());
}

function kindOf(row: Fields) {
  const k = str(row.item_kind) ?? str(row.kind);
  if (k === "select_custom_card" || k === "tap_customize") return "customize";
  if (k === "select_custom_option" || k === "tap_customize_confirm") return "custom_option";
  return k;
}

function actionLabel(row: Fields) {
  const kind = kindOf(row);
  const stat = str(row.stat)?.toLowerCase();
  return [row.sp === true && "SP", kind && title(kind), stat && title(stat), str(row.target), str(row.step_label)]
    .filter(Boolean).join(" ");
}

// Older logs assigned zero even when only the option title was read.
function eventPriority(row: Fields) {
  const score = num(row.score);
  if (row.effect_source === "unknown") return null;
  if (row.effect_source === "master" || row.effect_source === "screen") return score;
  return score === 0 && !row.matched_effect_id && !row.trouble_penalty &&
    !str(row.effect_summary) && (!str(row.reason) || str(row.reason) === "Screen text") ? null : score;
}

const pickKeys = ["pick", "upgrade", "change", "delete"];
export function parseRecommendation(rec: Fields | null | undefined) {
  if (!rec) return null;
  const best = object(rec.best);
  const key = pickKeys.find(k => k in rec);
  const action = str(rec.action);
  const detail = str(rec.choice) ?? str(rec.label) ?? (str(rec.rank) && "Rank " + rec.rank);
  let summary = "";
  if (action === "wait_event_effects") {
    summary = "Awaiting event effects";
  } else if (action === "reroll_offer" || action?.startsWith("select_") && action.endsWith("_slot")) {
    summary = title(action);
  } else if (best) {
    summary = actionLabel(best);
  } else if (key) {
    // A null target on a confirmation means its name was unread, not that it was skipped.
    const target = str(rec[key]);
    if (target) summary = title(key) + " " + target;
    else if (action && !action.includes("skip") && !action.startsWith("cancel_")) summary = title(action);
    else summary = "Skip";
  } else if (str(rec.kind)) {
    summary = actionLabel({ ...rec, sp: object(rec.action)?.sp });
  } else if (action) {
    summary = [title(action), detail].filter(Boolean).join(" · ");
  }
  const selected = rec.choice_index != null && Array.isArray(rec.ranked)
    && rec.ranked.find(r => object(r)?.choice_index === rec.choice_index);
  const score = selected ? eventPriority(selected)
    : action === "choose" ? eventPriority(rec) : num(rec.score) ?? num(rec.mean_score);
  return summary ? {
    summary, reason: str(best?.reason) ?? str(rec.reason),
    delta: num((best ?? rec).delta_vs_base), score,
  } : null;
}

// Keep catalogue identity separate from translated labels, prices and replacement text.
export type DecisionSubject = {
  kind: "card" | "drink" | "item";
  name: string;
  slot?: number;
  hand?: HandCard;
} | "skip" | "reroll" | "rest" | "lesson" | "consult" | "class" | "outing" | "allowance";

function targetSubject(row: Fields): DecisionSubject | undefined {
  const name = str(row.target)?.replaceAll("＋", "+");
  const kind = kindOf(row);
  switch (kind) {
    case "buy_card": case "upgrade": case "delete": case "change": case "customize": case "custom_option":
      return name ? { kind: "card", name } : undefined;
    case "buy_drink": return name ? { kind: "drink", name } : undefined;
    case "buy_item": case "buy_pitem": case "item": case "pitem":
      return name ? { kind: "item", name } : undefined;
    case "skip": case "rest": case "lesson": case "consult": case "class": case "outing": case "allowance":
      return kind;
    case "oikomi": return "lesson";
  }
}

function pickSubject(screen: string | null | undefined, action: unknown, candidate: unknown): DecisionSubject | undefined {
  if (candidate === null) return "skip";
  const name = str(candidate)?.replaceAll("＋", "+");
  if (!name) return;
  if (screen === "item_pick" || screen === "pitem_pick" || action === "confirm_pitem" || action === "select_pitem_slot")
    return { kind: "item", name };
  if (screen === "drink_pick") return { kind: "drink", name };
  if (screen && ["card_pick", "upgrade_pick", "delete_pick", "change_pick"].includes(screen))
    return { kind: "card", name };
}

// A confidence interval for the mean must come from the Produce evaluator.
// Outcome quantiles are optional and never substitute for the interval.
const evaluationSchema = z.object({
  mean: z.number(), low: z.number(), high: z.number(), n: z.int().min(2),
  p10: z.number().nullish().catch(null), p90: z.number().nullish().catch(null),
}).refine(f => f.low <= f.mean && f.mean <= f.high);

export type Option = {
  subject?: DecisionSubject;
  label: string;
  detail?: string;
  value: number | null;
  evaluation?: z.infer<typeof evaluationSchema>;
  mean?: number | null;
  se?: number | null;
  chosen: boolean;
  unavailable?: boolean;
};

// The server's arrays share lesson-start inventory order. Reject mismatched
// lengths as a unit so a malformed slot can never shift a value onto its neighbor.
const reserveSchema = z.object({
  exam_kind: z.enum(["midterm", "final"]),
  offer_weeks: z.array(z.int().nonnegative()),
  deals: z.int().positive(),
  capacity: z.int().positive(),
  drinks: z.array(z.string().trim().min(1)).nonempty(),
  exam_values: z.array(z.number().nonnegative()),
  drink_values: z.array(z.number().nonnegative()),
  replacement_chance: z.array(z.number().min(0).max(1)),
}).refine(r => r.drinks.length <= r.capacity &&
  [r.exam_values, r.drink_values, r.replacement_chance].every(a => a.length === r.drinks.length))
  .transform(r => ({
    exam: r.exam_kind === "midterm" ? "Midterm" : "Final",
    offers: r.offer_weeks, deals: r.deals, capacity: r.capacity,
    slots: r.drinks.map((name, i) => ({
      name, examValue: r.exam_values[i], keepValue: r.drink_values[i], replacement: r.replacement_chance[i],
    })),
  }));

export type DrinkForecast = z.infer<typeof reserveSchema>;

export function liveDrinkForecast(exam: ExamLive | null | undefined) {
  return exam?.active && exam.source === "produce" ? reserveSchema.safeParse(exam.drink_reserve).data : undefined;
}

export type FinalRetryScenarioRow = {
  turns: string;
  opponents: string;
  expectedEvaluation: number | null;
  delta: number | null;
  se: number | null;
  lowerGain: number | null;
  improveProb: number | null;
  worseProb: number | null;
  ssPlusProb: number | null;
  sssProb: number | null;
  limiting: boolean;
};

export type FinalRetryMeta = {
  retry: boolean;
  delta: number;
  lowerGain: number | null;
  improveProb: number | null;
  deals: number | null;
  ssPlusRange: [number, number] | null;
  sssRange: [number, number] | null;
  worseRange: [number, number] | null;
  scenarios: FinalRetryScenarioRow[];
  observed: {
    score: number | null;
    rank: number | null;
    rivals: number[];
    midtermScore: number | null;
    rivalMult: number | null;
  } | null;
  payment: {
    currency: string | null;
    display: string | null;
    amount: number | null;
    balance: number | null;
  } | null;
};

export type Comparison = {
  id: string;
  context: string;
  choice: string;
  subject?: DecisionSubject;
  metric: "priority" | "gain" | "battle" | "lesson";
  rows: Option[];
  terminal?: boolean;
  lowestOffer?: boolean;
  eventAction?: string;
  reason?: string | null;
  reroll?: { left: number | null; improvement: number; threshold: number } | null;
  played?: boolean;
  pending?: boolean;
  forecast?: DrinkForecast;
  finalRetry?: FinalRetryMeta;
};

const activityLabels: Record<string, string> = {
  rest: "休む",
  consult: "相談",
  class: "授業",
  outing: "おでかけ",
  allowance: "活動支給",
  oikomi: "追い込みレッスン",
  training: "特別指導",
};

const activitySubjects: Record<string, DecisionSubject> = {
  rest: "rest",
  consult: "consult",
  class: "class",
  outing: "outing",
  allowance: "allowance",
  oikomi: "lesson",
};

type TerminalReport = {
  best_index: number;
  choices: Fields[];
  ranked: Fields[];
};

function extractTerminalReport(ev: ProduceEvent): TerminalReport | null {
  const candidates = [
    object(ev.terminal),
    object(object(ev.parsed)?.terminal),
    object(object(ev.training)?.terminal),
    object(object(ev.recommendation)?.shop_forecast),
  ];
  for (const raw of candidates) {
    if (!raw) continue;
    const choices = Array.isArray(raw.choices) ? raw.choices.map(object).filter((c): c is Fields => c !== null) : [];
    const ranked = Array.isArray(raw.ranked) ? raw.ranked.map(object).filter((r): r is Fields => r !== null) : [];
    if (!choices.length || !ranked.length) continue;
    const validRanked = ranked.filter(r => {
      const idx = num(r.index);
      return idx != null && Number.isInteger(idx) && idx >= 0 && idx < choices.length
        && num(r.mean_grade) != null && num(r.delta_vs_base) != null;
    });
    if (!validRanked.length) continue;
    const bestRaw = num(raw.best_index);
    const best_index = bestRaw != null && Number.isInteger(bestRaw) && bestRaw >= 0 && bestRaw < choices.length
      ? bestRaw : Number(validRanked[0].index);
    return { best_index, choices, ranked: validRanked };
  }
  return null;
}

function saveLabelFor(screen: string | null | undefined): string {
  if (screen === "card_pick" || screen === "drink_pick") return "スキップ";
  if (screen === "change_pick" || screen === "upgrade_pick" || screen === "delete_pick") return "温存 / キャンセル";
  if (screen === "consult") return "温存";
  return "スキップ";
}

function summarizeEventSpec(choice: Fields): string | null {
  const parts: string[] = [];
  const stats = Array.isArray(choice.stats) ? choice.stats : null;
  if (stats && stats.length === 3) {
    const names = ["Vo", "Da", "Vi"];
    for (let i = 0; i < 3; i++) {
      const v = num(stats[i]);
      if (v) parts.push(`${names[i]}${v > 0 ? "+" : ""}${v}`);
    }
  }
  const hp = num(choice.hp);
  if (hp) parts.push(`体力${hp > 0 ? "+" : ""}${hp}`);
  const pct = num(choice.stamina_pct);
  if (pct && pct > 0) parts.push(`体力+${pct}%`);
  const pts = num(choice.points);
  if (pts) parts.push(`P${pts > 0 ? "+" : ""}${pts}`);
  if (choice.add_random_card) parts.push("カード獲得");
  if (choice.add_random_drink) parts.push(choice.drink_sr_plus ? "ドリンク(SR+)" : "ドリンク獲得");
  if (choice.card_change) parts.push("カードチェンジ");
  if (choice.add_trouble) parts.push("トラブル");
  return parts.length ? parts.join(" · ") : null;
}

function terminalComparison(ev: ProduceEvent, report: TerminalReport): Comparison | null {
  const rec = object(ev.recommendation);
  const screen = ev.screen;
  const best = object(rec?.best);
  const key = rec ? pickKeys.find(k => k in rec) : undefined;
  const event = screen === "event_choice";
  const rolling = rec?.action === "reroll_offer";
  const waiting = str(rec?.action)?.startsWith("wait_") || str(rec?.kind)?.startsWith("wait_");
  const recRanked = Array.isArray(rec?.ranked) ? rec.ranked.map(object).filter((r): r is Fields => r !== null) : [];
  const recOptions = Array.isArray(rec?.options) ? rec.options.map(object).filter((r): r is Fields => r !== null) : [];
  const shopContext = screen === "consult";

  const rows: Option[] = [];
  const rowIndices: number[] = [];

  for (const r of report.ranked) {
    const idx = Number(r.index);
    const choice = report.choices[idx];
    const kind = str(choice.kind) ?? "unknown";
    const mean = num(r.mean_grade);
    const value = num(r.delta_vs_base);
    if (mean == null || value == null) continue;
    const rawSe = num(r.paired_se_vs_base);
    const se = rawSe != null && rawSe >= 0 ? rawSe : null;
    const price = num(choice.price);
    const eliminated = r.eliminated === true;
    const seeds = num(r.seeds_evaluated);

    let subject: DecisionSubject | undefined;
    let label = "";
    let matches = false;
    let extraDetail: string | null = null;

    if (kind === "reroll") {
      subject = "reroll";
      label = "再抽選";
      if (str(choice.family)) extraDetail = str(choice.family);
      matches = rolling;
    } else if (kind === "save") {
      subject = "skip";
      label = saveLabelFor(screen);
      if (shopContext) {
        matches = kindOf(best ?? {}) === "exit" || rec?.action === "exit";
      } else if (key && rec) {
        matches = !rolling && (rec[key] === null || Boolean(str(rec.action)?.startsWith("cancel_")));
      }
    } else if (kind === "card") {
      const name = str(choice.name)?.replaceAll("＋", "+") ?? "カード";
      subject = { kind: "card", name };
      label = shopContext ? "購入 " + name : name;
      if (shopContext) {
        matches = kindOf(best ?? {}) === "buy_card" && str(best?.target)?.replaceAll("＋", "+") === name;
      } else {
        matches = !rolling && !!key && str(rec?.[key])?.replaceAll("＋", "+") === name;
      }
    } else if (kind === "drink") {
      const name = str(choice.name)?.replaceAll("＋", "+") ?? "ドリンク";
      const slotIdx = num(choice.index);
      const matchedRec = slotIdx != null
        ? recRanked.find(rr => str(rr.candidate)?.replaceAll("＋", "+") === name && num(rr.replace_slot) === slotIdx)
        : undefined;
      const replaced = str(choice.replaced) ?? str(matchedRec?.replaced);
      subject = { kind: "drink", name };
      if (shopContext) {
        label = "購入 " + name;
        matches = kindOf(best ?? {}) === "buy_drink" && str(best?.target)?.replaceAll("＋", "+") === name;
      } else {
        label = slotIdx != null
          ? `${name} · ${replaced ? replaced + "と入替" : "枠" + (slotIdx + 1) + "と入替"}`
          : name;
        matches = !rolling && !!key && str(rec?.[key])?.replaceAll("＋", "+") === name &&
          (!("replace_slot" in (rec ?? {})) || num(rec?.replace_slot) === slotIdx);
      }
    } else if (kind === "item") {
      const name = str(choice.name)?.replaceAll("＋", "+") ?? "Pアイテム";
      subject = { kind: "item", name };
      label = name;
      matches = !rolling && !!key && str(rec?.[key])?.replaceAll("＋", "+") === name;
    } else if (kind === "change" || kind === "upgrade" || kind === "delete") {
      const optTarget = idx < recOptions.length ? str(recOptions[idx]?.target) : null;
      const name = (str(choice.card_name) ?? str(choice.name) ?? str(choice.card) ?? optTarget)?.replaceAll("＋", "+") ?? null;
      const prefix = kind === "upgrade" ? "強化 " : kind === "delete" ? "削除 " : "チェンジ ";
      if (name) subject = { kind: "card", name };
      const fallbackId = num(choice.index) != null ? `#${Number(choice.index) + 1}` : "";
      label = shopContext
        ? `${prefix}${name ?? fallbackId}`.trim()
        : (name ?? `${prefix}${fallbackId}`.trim());
      if (shopContext) {
        matches = kindOf(best ?? {}) === kind && !!name && str(best?.target)?.replaceAll("＋", "+") === name;
      } else if (key && rec) {
        matches = !!name && str(rec[key])?.replaceAll("＋", "+") === name;
      }
    } else if (kind === "training") {
      const name = (str(choice.card_name) ?? str(choice.name))?.replaceAll("＋", "+") ?? null;
      const picks = Array.isArray(choice.picks) ? choice.picks.map(num).filter((n): n is number => n != null) : [];
      const stepLabel = str(choice.step_label) ?? (picks.length ? "Lv " + picks.join("/") : null);
      if (name) subject = { kind: "card", name };
      const base = name ?? (num(choice.index) != null ? `#${Number(choice.index) + 1}` : "カード");
      label = `カスタマイズ ${base}${stepLabel ? ` (${stepLabel})` : ""}`;
      matches = kindOf(best ?? {}) === "customize" && !!name && str(best?.target)?.replaceAll("＋", "+") === name &&
        (!stepLabel || !str(best?.step_label) || str(best?.step_label) === stepLabel);
    } else if (kind === "lesson") {
      const stat = str(choice.stat)?.toLowerCase();
      const sp = choice.sp === true;
      subject = "lesson";
      label = `${sp ? "SP " : ""}レッスン${stat ? " " + title(stat) : ""}`;
      const recSp = object(rec?.action)?.sp;
      matches = rec?.kind === "lesson" && str(rec?.stat)?.toLowerCase() === stat &&
        (recSp == null || Boolean(recSp) === sp);
    } else if (kind === "activity") {
      const act = str(choice.name) ?? "activity";
      subject = activitySubjects[act];
      label = activityLabels[act] ?? title(act);
      matches = rec?.kind === act;
    } else if (kind === "event") {
      const rawLabel = str(choice.label);
      const matchedEvent = rawLabel ? recRanked.find(rr => str(rr.target) === rawLabel) : undefined;
      label = rawLabel ?? summarizeEventSpec(choice) ?? `選択肢 #${idx + 1}`;
      extraDetail = str(matchedEvent?.effect_summary) ?? summarizeEventSpec(choice);
      if (rec?.action !== "wait_event_effects") {
        if (matchedEvent && num(rec?.choice_index) != null && num(matchedEvent.choice_index) === num(rec?.choice_index)) {
          matches = true;
        } else if (rawLabel && str(rec?.choice) === rawLabel) {
          matches = true;
        }
      }
    } else {
      const name = str(choice.name) ?? str(choice.label) ?? str(choice.target);
      label = [title(kind), name].filter(Boolean).join(" ");
    }

    const detail = [
      price != null && price > 0 && `${price} P`,
      extraDetail,
      eliminated && (seeds != null ? `早期除外 (${seeds} seeds)` : "早期除外"),
    ].filter(Boolean).join(" · ");

    rows.push({
      subject,
      label,
      detail,
      value,
      mean,
      se,
      chosen: !waiting && matches && !rows.some(o => o.chosen),
    });
    rowIndices.push(idx);
  }

  if (!rows.length) return null;

  // Preserve unavailable event choices from rec.ranked below evaluated terminal choices.
  if (event && recRanked.length) {
    for (const rr of recRanked) {
      if (rr.available !== false) continue;
      rows.push({
        label: str(rr.target) ?? "Unknown choice",
        detail: str(rr.effect_summary) ?? str(rr.reason)?.replaceAll("; ", " · ") ?? "",
        value: null,
        unavailable: true,
        chosen: false,
      });
      rowIndices.push(-1);
    }
  }

  // Fallback to terminal.best_index when no explicit recommendation matched and not waiting.
  const missingExchange = !rows.some(r => r.chosen) && best?.kind === "tap_exchange";
  if (!waiting && !missingExchange && !rows.some(r => r.chosen)) {
    const bestRowIdx = rowIndices.indexOf(report.best_index);
    if (bestRowIdx >= 0) rows[bestRowIdx].chosen = true;
  }

  const selected = rows.find(row => row.chosen);
  const info = parseRecommendation(rec);
  const lowestOffer = rec?.action === "select_pitem_slot";
  return {
    id: String(ev.step ?? ev.ts),
    context: [ev.week != null && "W" + ev.week, lowestOffer ? "P-item" : title(screen ?? "decision"), ev.step != null && "#" + ev.step]
      .filter(Boolean).join(" · "),
    choice: rec?.action === "wait_event_effects" ? "Event effects"
      : selected?.label ?? (rolling ? "再抽選" : info?.summary ?? ev.planned_tap?.label ?? "Unrecorded"),
    subject: selected ? selected.subject : rolling ? "reroll" : best ? targetSubject(best)
      : key && str(rec?.[key]) ? pickSubject(screen, rec?.action, rec?.[key]) : undefined,
    metric: "gain",
    terminal: true,
    rows,
    lowestOffer,
    eventAction: event ? str(rec?.action) ?? undefined : undefined,
    reason: missingExchange ? "Selected item missing from this ranking" : !selected?.detail ? info?.reason : null,
    reroll: null,
  };
}

function memoryFinishComparison(ev: ProduceEvent, rec: Fields): Comparison | null {
  if (rec.action !== "auto_memory_finish") return null;
  const cmp = object(rec.comparison);
  if (!cmp) return null;
  const scoreA = num(cmp.produce_score_a);
  const scoreB = num(cmp.produce_score_b);
  if (scoreA == null || scoreB == null) return null;
  const diff = num(cmp.produce_diff) ?? (scoreB - scoreA);
  const rawSe = num(cmp.paired_se);
  const se = rawSe != null && rawSe >= 0 ? rawSe : null;
  const picked = str(rec.picked) ?? str(cmp.pick);
  const rows: Option[] = [
    {
      label: "再生成後 (Memory B)",
      value: diff,
      mean: scoreB,
      se,
      chosen: picked === "after",
    },
    {
      label: "再生成前 (Memory A)",
      value: 0,
      mean: scoreA,
      se: 0,
      chosen: picked === "before",
    },
  ];
  rows.sort((a, b) => (b.mean ?? -Infinity) - (a.mean ?? -Infinity));
  const selected = rows.find(r => r.chosen);
  return {
    id: String(ev.step ?? ev.ts),
    context: [ev.week != null && "W" + ev.week, "Memory", ev.step != null && "#" + ev.step].filter(Boolean).join(" · "),
    choice: selected?.label ?? "Memory finish",
    metric: "gain",
    terminal: true,
    rows,
    reason: str(cmp.reason),
  };
}

function probRange(x: unknown): [number, number] | null {
  if (!Array.isArray(x) || x.length !== 2) return null;
  const lo = num(x[0]);
  const hi = num(x[1]);
  return lo != null && hi != null ? [lo, hi] : null;
}

function finalRetryComparison(ev: ProduceEvent): Comparison | null {
  const fr = object(ev.final_retry);
  const fc = object(fr?.forecast);
  if (!fr || !fc) return null;
  const delta = num(fc.delta);
  const expected = num(fc.expected_evaluation);
  const current = num(fc.current_evaluation);
  if (delta == null || expected == null || current == null) return null;
  const rawSe = num(fc.se);
  const se = rawSe != null && rawSe >= 0 ? rawSe : null;
  const rec = object(ev.recommendation);
  const action = str(rec?.action);
  const retry = typeof fc.retry === "boolean"
    ? fc.retry
    : action === "retry_final" || action === "confirm_final_ticket";

  const rows: Option[] = [
    {
      label: "再挑戦 (Retry)",
      value: delta,
      mean: expected,
      se,
      chosen: retry === true,
    },
    {
      label: "確定 (Keep)",
      value: 0,
      mean: current,
      se: 0,
      chosen: retry === false,
    },
  ];
  rows.sort((a, b) => (b.mean ?? -Infinity) - (a.mean ?? -Infinity));
  const selected = rows.find(r => r.chosen);

  const lowerGain = num(fc.lower_gain);
  const rawScenarios = Array.isArray(fc.scenarios) ? fc.scenarios.map(object).filter((s): s is Fields => s !== null) : [];
  const scenarios: FinalRetryScenarioRow[] = rawScenarios.map(s => {
    const sDelta = num(s.delta);
    const sLower = num(s.lower_gain);
    const matchDelta = sDelta != null && Math.abs(sDelta - delta) <= 0.01;
    const matchLower = lowerGain != null && sLower != null && Math.abs(sLower - lowerGain) <= 0.01;
    return {
      turns: str(s.turns) ?? "—",
      opponents: str(s.opponents) ?? "—",
      expectedEvaluation: num(s.expected_evaluation),
      delta: sDelta,
      se: num(s.se),
      lowerGain: sLower,
      improveProb: num(s.improve_probability),
      worseProb: num(s.worse_probability),
      ssPlusProb: num(s.ss_plus_probability),
      sssProb: num(s.sss_probability),
      limiting: matchDelta && (lowerGain == null || matchLower),
    };
  });
  // Ensure at most one limiting highlight; if none matched exact delta, highlight the min lower_gain row.
  if (scenarios.length && !scenarios.some(s => s.limiting)) {
    let bestIdx = -1;
    let minLower = Infinity;
    for (let i = 0; i < scenarios.length; i++) {
      const lg = scenarios[i].lowerGain;
      if (lg != null && lg < minLower) {
        minLower = lg;
        bestIdx = i;
      }
    }
    if (bestIdx >= 0) scenarios[bestIdx].limiting = true;
  }

  const rawObs = object(fr.observed);
  const observed = rawObs ? {
    score: num(rawObs.score),
    rank: num(rawObs.rank),
    rivals: Array.isArray(rawObs.rivals) ? rawObs.rivals.map(num).filter((v): v is number => v != null) : [],
    midtermScore: num(rawObs.midterm_score),
    rivalMult: num(rawObs.rival_mult),
  } : null;

  const rawPay = object(fr.payment) ?? object(rec?.payment);
  const payment = rawPay ? {
    currency: str(rawPay.currency),
    display: str(rawPay.display),
    amount: num(rawPay.amount),
    balance: num(rawPay.balance),
  } : null;

  const label = action === "confirm_final_ticket" ? "Final Ticket" : "Final Retry";
  return {
    id: String(ev.step ?? ev.ts),
    context: [ev.week != null && "W" + ev.week, label, ev.step != null && "#" + ev.step].filter(Boolean).join(" · "),
    choice: selected?.label ?? (retry ? "再挑戦 (Retry)" : "確定 (Keep)"),
    metric: "gain",
    terminal: true,
    rows,
    reason: str(fr.summary) ?? str(fc.reason) ?? str(rec?.reason),
    finalRetry: {
      retry,
      delta,
      lowerGain,
      improveProb: num(fc.improve_probability),
      deals: num(fc.deals),
      ssPlusRange: probRange(fc.ss_plus_range),
      sssRange: probRange(fc.sss_range),
      worseRange: probRange(fc.worse_range),
      scenarios,
      observed,
      payment,
    },
  };
}

export function comparison(ev: ProduceEvent): Comparison | null {
  if (ev.screen === "lesson_or_exam" && ev.drink_reserve) {
    const forecast = reserveSchema.safeParse(ev.drink_reserve).data;
    if (forecast) return {
      id: String(ev.step ?? ev.ts),
      context: [ev.week != null && "W" + ev.week, "Lesson", ev.step != null && "#" + ev.step].filter(Boolean).join(" · "),
      choice: "Drink forecast", metric: "battle", rows: [], forecast,
    };
  }
  const term = extractTerminalReport(ev);
  if (term) {
    const built = terminalComparison(ev, term);
    if (built) return built;
  }
  const fr = finalRetryComparison(ev);
  if (fr) return fr;
  const rec = ev.recommendation;
  if (!rec) return null;
  const mem = memoryFinishComparison(ev, rec);
  if (mem) return mem;
  const list = Array.isArray(rec.ranked) ? rec.ranked : rec.options;
  if (!Array.isArray(list) || !list.length) return null;
  const best = object(rec.best);
  const key = pickKeys.find(k => k in rec);
  const event = ev.screen === "event_choice";
  const priority = event || (!best && !key && !!str(rec.kind));
  const reroll = object(rec.reroll);
  const rolling = rec.action === "reroll_offer";
  const rows: Option[] = [];
  for (const raw of list) {
    const r = object(raw);
    if (!r) continue;
    const eventRow = event && r.kind === "event";
    const value = eventRow ? eventPriority(r) : num(priority ? r.score : r.delta_vs_base);
    const evaluation = r.produce_forecast == null ? undefined : evaluationSchema.safeParse(r.produce_forecast).data;
    if (!eventRow && value == null && !evaluation) continue;
    let subject: DecisionSubject | undefined;
    let label: string;
    let matches: boolean;
    if (eventRow) {
      label = str(r.target) ?? "Unknown choice";
      matches = rec.action !== "wait_event_effects" && r.available !== false &&
        num(rec.choice_index) != null && rec.choice_index === r.choice_index;
    } else if ("candidate" in r) {
      if (r.candidate !== null && !str(r.candidate)) continue;
      subject = pickSubject(ev.screen, rec.action, r.candidate);
      label = str(r.candidate) ?? "Skip";
      if (str(r.replaced)) label += " · replaces " + r.replaced;
      matches = !!key && rec[key] === r.candidate &&
        (!("replace_slot" in rec) || rec.replace_slot === r.replace_slot) &&
        (!("replaced" in rec) || rec.replaced === r.replaced);
    } else if (kindOf(r)) {
      subject = targetSubject(r);
      label = actionLabel(r);
      const selected = best ?? rec;
      const sp = object(rec.action)?.sp;
      matches = kindOf(r) === kindOf(selected) && str(r.target) === str(selected.target) &&
        str(r.stat) === str(selected.stat) && (!priority || sp == null || sp === r.sp) &&
        (!selected.step_label || r.step_label === selected.step_label);
    } else continue;
    const price = num(r.price) ?? num(r.cost);
    const detail = [
      price != null && price + " P", str(r.effect_summary) ?? str(r.reason)?.replaceAll("; ", " · "),
    ].filter(Boolean).join(" · ");
    const se = num(r.se);
    rows.push({
      subject, label, detail, value, unavailable: r.available === false, mean: num(r.mean_score),
      evaluation,
      se: se != null && se >= 0 ? se : null,
      chosen: !rolling && matches && !rows.some(o => o.chosen),
    });
  }
  if (!rows.length) return null;
  // Keep unavailable rows for inspection but rank the actionable choices first.
  if (event) rows.sort((a, b) => Number(a.unavailable) - Number(b.unavailable));
  const selected = rows.find(row => row.chosen);
  const expected = num(reroll?.ev_reroll);
  const current = num(reroll?.best_delta);
  const threshold = num(reroll?.threshold);
  // A blocked reroll also sends three zero-valued fields. Keep its actual explanation.
  const unavailable = str(reroll?.reason)?.match(/no rerolls|cap reached|too small/);
  const info = parseRecommendation(rec);
  const lowestOffer = rec.action === "select_pitem_slot";
  const missingExchange = !selected && best?.kind === "tap_exchange";
  return {
    id: String(ev.step ?? ev.ts),
    context: [ev.week != null && "W" + ev.week, lowestOffer ? "P-item" : title(ev.screen ?? "decision"), ev.step != null && "#" + ev.step]
      .filter(Boolean).join(" · "),
    choice: rec.action === "wait_event_effects" ? "Event effects" : rolling ? "Reroll" : selected?.label ?? info?.summary ?? ev.planned_tap?.label ?? "Unrecorded",
    subject: rolling ? "reroll" : selected ? selected.subject : best ? targetSubject(best)
      : key && str(rec[key]) ? pickSubject(ev.screen, rec.action, rec[key]) : undefined,
    metric: priority ? "priority" : "gain", rows, lowestOffer,
    eventAction: event ? str(rec.action) ?? undefined : undefined,
    reason: missingExchange ? "Selected item missing from this ranking"
      : unavailable ? str(reroll?.reason) : !selected?.detail ? info?.reason : null,
    reroll: !unavailable && expected != null && current != null && threshold != null
      ? { left: num(reroll?.rerolls_left), improvement: expected - current, threshold } : null,
  };
}

function battleOption(action: number | string, raw: string, hand?: HandCard[]): Pick<Option, "label" | "subject"> {
  const name = str(raw) ?? "";
  if (action === "skip") return { label: name || "Skip", subject: "skip" };
  if (typeof action === "string" && /^drink:\d+$/.test(action)) {
    const slot = Number(action.slice(6));
    return {
      label: "Drink " + (slot + 1) + (name ? " · " + name : ""),
      subject: name ? { kind: "drink", name, slot } : undefined,
    };
  }
  if (typeof action === "number" && name) {
    const card = hand?.find(c => c.inst === action && c.name === name);
    return { label: name, subject: { kind: "card", name: name.replaceAll("＋", "+"), hand: card } };
  }
  return { label: name || String(action) };
}

export function battleComparison(exam: ExamLive | null | undefined): Comparison | null {
  const ranked = exam?.recommend?.ranked;
  if (!exam?.active || exam.source !== "produce") return null;
  const forecast = liveDrinkForecast(exam);
  if (!ranked?.length) return forecast ? {
    id: "battle", context: "Lesson · Turn " + (exam.view?.turn ?? "—"),
    choice: "Drink forecast", metric: "battle", rows: [], forecast,
  } : null;
  // The wire field "played" already exists at decision time, before the tap lands.
  const last = exam.history?.at(-1);
  const move = exam.played;
  const chosen = move?.action ?? ranked[0].action;
  const landed = !!move && last?.pending === false && last.action === chosen;
  const objective = exam.recommend?.objective;
  const lesson = (objective === "lesson" || (objective == null && !!forecast))
    && ranked.every(r => num(r.value) != null);
  // The race solver reports lesson scores separately. Beam can report the same
  // utility twice, with the mean rounded to one decimal. Omit redundant estimates.
  const showScore = lesson && ranked.some(r => Math.abs(r.mean - r.value!) > 0.050001);
  // Only a pending decision ranks the current hand. After landing, its instances may have changed.
  const hand = last?.pending ? exam.view?.hand : undefined;
  const rows = ranked.map(r => ({
    ...battleOption(r.action, r.name, hand),
    value: lesson ? r.value! : r.mean,
    mean: showScore ? r.mean : undefined,
    se: lesson && !showScore ? undefined : r.se,
    detail: r.rollouts.toLocaleString() + " simulations",
    chosen: r.action === chosen,
  }));
  const selected = rows.find(r => r.chosen) ?? battleOption(chosen, move?.name ?? "", hand);
  return {
    id: "battle", forecast,
    context: (lesson ? "Lesson" : "Battle") + " · Turn " + (last?.turn ?? exam.view?.turn ?? "—"),
    choice: selected.label, subject: selected.subject,
    metric: lesson ? "lesson" : "battle", played: landed, pending: !!move && !landed, rows,
  };
}

/** Older logs record plans only. A repeated label does not establish that a tap landed. */
export function stopNotice(status: string, events: ProduceEvent[]): string | null {
  const last = events.at(-1);
  if (status !== "stopped" || !last) return null;
  const reason = str(last.reason);
  if (reason) return reason;
  const label = last.planned_tap?.label;
  if (!str(label) || !str(last.screen)) return null;
  let count = 1;
  for (let i = events.length - 2; i >= 0; i--) {
    const ev = events[i];
    if (ev.screen !== last.screen || ev.planned_tap?.label !== label) break;
    count++;
  }
  return count >= 3 ? `「${label}」 planned ${count} times in a row` : null;
}

const screens: Record<string, string> = {
  week_schedule: "Schedule", card_pick: "Card pick", drink_pick: "Drink pick", consult: "相談",
  upgrade_pick: "Upgrade", delete_pick: "Delete", change_pick: "Change", event_choice: "Event",
  lesson_or_exam: "Battle", exam_ranking: "Exam ranking", popup_reward: "Reward",
  setup_wizard: "Setup", setup_modal: "Setup", scenario_select: "Scenario",
  lobby: "Lobby", result: "Result", danger: "Danger",
};
const waits: Record<string, string> = {
  "loading/transition": "Loading or changing screens",
  "in-produce transition": "Screen transition",
  "post-produce reveal/transition": "Results transition",
  "unknown screen": "Screen unreadable",
};
const lookup = (labels: Record<string, string>, key: unknown) =>
  typeof key === "string" && Object.hasOwn(labels, key) ? labels[key] : null;

function waitRead(ev: ProduceEvent) {
  return ev.screen === "unknown" && !ev.recommendation && !ev.planned_tap
    && !ev.reason && !ev.label && !ev.event && !ev.error;
}

/** The screen name and the action are independent. A planned tap never establishes its outcome. */
export function describeStep(ev: ProduceEvent, before?: string | null, after?: string | null) {
  const screen = lookup(screens, ev.screen);
  const decision = parseRecommendation(ev.recommendation);
  const tap = str(ev.planned_tap?.label);
  const reason = str(ev.reason) ?? str(ev.error) ?? str(ev.planned_tap?.reason) ?? decision?.reason;
  const block = ev.event === "guard_blocked";
  const terminal = block || ev.event === "failed" || ev.event === "stopped";
  if (terminal) {
    const badge = block ? "Blocked" : ev.event === "failed" ? "Failed" : "Stopped";
    const label = [str(ev.category)?.replaceAll("_", " "), str(ev.matched_text) ?? str(ev.label)].filter(Boolean).join(" · ");
    return { badge, summary: label || reason || "No reason recorded", detail: label ? reason : null, decision, warning: true };
  }
  if (waitRead(ev)) {
    const context = before && after ? `Between ${before} and ${after}`
      : before ? `After ${before}` : after ? `Before ${after}` : null;
    const known = lookup(waits, ev.wait_kind);
    return { badge: "Wait", summary: known ?? context ?? "Screen unreadable",
      detail: known ? context : null, decision, warning: false };
  }
  const item = str(ev.recommendation?.item) ?? str(ev.recommendation?.acquired_card);
  const plan = tap ? [screen && "Plan", item ?? decision?.summary ?? tap].filter(Boolean).join(" · ") : null;
  const event = str(ev.event) ?? str(ev.screen);
  const fallback = event && event !== "unknown" && !screen ? title(event) : null;
  const summary = plan ?? decision?.summary ?? str(ev.label) ?? reason ?? fallback ?? "No action recorded";
  return {
    badge: screen ?? (plan ? "Plan" : decision ? "Decision" : ev.reason ? "Notice" : "Step"),
    summary,
    detail: reason !== summary ? reason : null, decision, warning: ev.screen === "danger",
  };
}

/** Group only consecutive, identical no-action reads. The saved timeline retains every observation. */
export function recentStepRows(events: ProduceEvent[]) {
  const rows = [];
  for (let start = 0; start < events.length; start++) {
    const ev = events[start];
    let end = start;
    if (waitRead(ev)) {
      while (end + 1 < events.length) {
        const next = events[end + 1];
        const last = events[end];
        if (!waitRead(next) || next.wait_kind !== ev.wait_kind || next.week !== ev.week ||
            next.step == null || last.step == null || next.step !== last.step + 1 ||
            next.ts == null || last.ts == null || next.ts < last.ts) break;
        end++;
      }
    }
    const before = lookup(screens, events[start - 1]?.screen);
    const after = lookup(screens, events[end + 1]?.screen);
    const last = events[end];
    rows.push({ ev, last, count: end - start + 1, ...describeStep(ev, before, after) });
    start = end;
  }
  return rows.reverse();
}

// Compare the original samples' statistics before rounding for display.
// F is the floor, including for a confidence bound below zero.
export function gradeAt(value: number) {
  return grades.findLast(g => value >= g.threshold) ?? grades[0];
}

export function gradeRange(low: number, high: number) {
  const start = gradeAt(low);
  const crossed = grades.filter(g => low < g.threshold && g.threshold <= high && g !== grades[0]);
  return { start, crossed };
}

export function nextGrade(value: number) {
  return grades.find(g => g.threshold > value && g !== grades[0]);
}

export function decisionScale(entry: Comparison) {
  const intervals = entry.rows.flatMap(r => r.evaluation ?? []);
  if (intervals.length) {
    const low = Math.min(...intervals.map(f => f.low));
    const high = Math.max(...intervals.map(f => f.high));
    // Include nearby cutoffs, but never more than double the whiskers' span.
    const margin = (high - low) / 2;
    const before = gradeAt(low).threshold;
    const after = nextGrade(high)?.threshold;
    const left = before >= low - margin && before <= low ? before : low;
    const right = after != null && after <= high + margin ? after : high;
    const markers = grades.filter(g => left <= g.threshold && g.threshold <= right);
    return { kind: "evaluation" as const, low: left, high: right, markers };
  }
  return entry.metric === "gain" ? gainScale(entry) : null;
}

/** The score and gain are rounded separately. Reject inconsistent implied baselines. */
export function gainScale({ rows, lowestOffer, terminal }: Comparison) {
  const bases: number[] = [];
  let recorded: number | undefined;
  let extent = 0;
  let hasError = false;
  for (const r of rows) {
    if (r.value == null) continue;
    extent = Math.max(extent, Math.abs(r.value) + (r.se ?? 0));
    if (r.se != null && r.se > 0) hasError = true;
    if (r.mean == null) continue;
    bases.push(r.mean - r.value);
    if (r.value === 0 && (r.subject === "skip" || lowestOffer || terminal)) recorded = r.mean;
  }
  const consistent = bases.length && Math.max(...bases) - Math.min(...bases) <= 0.020001;
  const baseline = consistent ? recorded ?? bases[0] : null;
  const label = terminal
    ? (rows.some(r => r.subject === "skip" && r.value === 0) ? "Unchanged" : "Baseline")
    : lowestOffer ? "Lowest offer" : "Unchanged";
  return { kind: "gain" as const, low: -extent, high: extent, hasError, baseline, approximate: recorded == null, label, terminal: !!terminal };
}

/** Only complete readings from this run. Zero is the parser's missing-stat placeholder. */
export function statReadings(events: ProduceEvent[], current?: ProduceEvent) {
  const readings = new Map<number, { step: number; week?: number | null; vo: number; da: number; vi: number }>();
  for (const { step, week, stats } of current ? [...events, current] : events) {
    if (step == null || !Number.isInteger(step) || step < 1 || !stats) continue;
    const { vo, da, vi } = stats;
    if ([vo, da, vi].every(n => Number.isFinite(n) && n > 0)) readings.set(step, { step, week, vo, da, vi });
  }
  return [...readings.values()].sort((a, b) => a.step - b.step);
}
