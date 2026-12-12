import { z } from "zod";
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

const pickKeys = ["pick", "upgrade", "change", "delete"];
export function parseRecommendation(rec: Fields | null | undefined) {
  if (!rec) return null;
  const best = object(rec.best);
  const key = pickKeys.find(k => k in rec);
  const action = str(rec.action);
  const detail = str(rec.choice) ?? str(rec.label) ?? (str(rec.rank) && "Rank " + rec.rank);
  let summary = "";
  if (action === "reroll_offer" || action?.startsWith("select_") && action.endsWith("_slot")) {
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
  return summary ? {
    summary, reason: str(best?.reason) ?? str(rec.reason),
    delta: num((best ?? rec).delta_vs_base), score: num(rec.score) ?? num(rec.mean_score),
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

export type Option = {
  subject?: DecisionSubject;
  label: string;
  detail?: string;
  value: number;
  rate?: number | null;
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

export type Comparison = {
  id: string;
  context: string;
  choice: string;
  subject?: DecisionSubject;
  metric: "priority" | "gain" | "battle" | "lesson";
  rows: Option[];
  reason?: string | null;
  reroll?: { left: number | null; improvement: number; threshold: number } | null;
  played?: boolean;
  pending?: boolean;
  forecast?: DrinkForecast;
};

export function comparison(ev: ProduceEvent): Comparison | null {
  if (ev.screen === "lesson_or_exam" && ev.drink_reserve) {
    const forecast = reserveSchema.safeParse(ev.drink_reserve).data;
    if (forecast) return {
      id: String(ev.step ?? ev.ts),
      context: [ev.week != null && "W" + ev.week, "Lesson", ev.step != null && "#" + ev.step].filter(Boolean).join(" · "),
      choice: "Drink forecast", metric: "battle", rows: [], forecast,
    };
  }
  const rec = ev.recommendation;
  if (!rec) return null;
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
    const value = num(priority ? r.score : r.delta_vs_base);
    if (value == null) continue;
    let subject: DecisionSubject | undefined;
    let label: string;
    let matches: boolean;
    if (event && r.kind === "event") {
      label = str(r.target) ?? "Unknown choice";
      matches = r.available !== false && num(rec.choice_index) != null && rec.choice_index === r.choice_index;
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
      price != null && price + " P", str(r.reason)?.replaceAll("; ", " · "),
    ].filter(Boolean).join(" · ");
    rows.push({
      subject, label, detail, value, unavailable: r.available === false, rate: num(r.win_rate_vs_base), mean: num(r.mean_score), se: num(r.se),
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
  const missingExchange = !selected && best?.kind === "tap_exchange";
  return {
    id: String(ev.step ?? ev.ts),
    context: [ev.week != null && "W" + ev.week, title(ev.screen ?? "decision"), ev.step != null && "#" + ev.step]
      .filter(Boolean).join(" · "),
    choice: rolling ? "Reroll" : selected?.label ?? info?.summary ?? ev.planned_tap?.label ?? "Unrecorded",
    subject: rolling ? "reroll" : selected ? selected.subject : best ? targetSubject(best)
      : key && str(rec[key]) ? pickSubject(ev.screen, rec.action, rec[key]) : undefined,
    metric: priority ? "priority" : "gain", rows,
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
