import { z } from "zod";

/**
 * The exam rule language as the web sees it (server/gk/exam/rulelang.py, docs/architecture.md "Exam
 * rules"): an effect is `{do, …fields}`, a condition `{test, …fields}`, nested the same way. This module
 * holds the Japanese vocabulary for rendering them; `components/RuleView.tsx` draws them.
 */

const num = z.number().optional().catch(undefined);
const str = z.string().optional().catch(undefined);
const bool = z.boolean().optional().catch(undefined);
const pair = z.tuple([z.number(), z.number()]).nullish().catch(undefined);

/** A condition: `test` is `Cond.kind`; the other fields are the ones it uses. */
export const Cond = z.object({ test: z.string(), res: str, op: str, value: num, name: str, negate: bool });
export type Cond = z.infer<typeof Cond>;

/** An effect: `do` is the dataclass name; every field any effect class has, all optional. */
export type Rule = {
  do: string;
  value?: number; times?: number; focus_mult?: number; good_mult?: number; enth_mult?: number; fp_pct?: number;
  per_used?: [number, number] | null; res?: string; pct?: number; amount?: number; mot_mult?: number; fixed?: boolean;
  turns?: number | null; src?: string; dst?: string; factor?: number; half?: boolean; pct_max?: number; kind?: string;
  n?: number; level?: number; op?: string; where?: string; name?: string; scope?: string; field?: string;
  delta?: number; limit?: number | null; active_only?: boolean; uses?: number; per_turn?: number; at_end?: boolean;
  text?: string; event?: Rule | string; filter?: string; until?: number | null;
  cond?: Cond | null; then?: Rule[]; mods?: Rule[];
};
export const Rule: z.ZodType<Rule> = z.lazy(() =>
  z.object({
    do: z.string(),
    value: num, times: num, focus_mult: num, good_mult: num, enth_mult: num, fp_pct: num, per_used: pair,
    res: str, pct: num, amount: num, mot_mult: num, fixed: bool, turns: z.number().nullish().catch(undefined),
    src: str, dst: str, factor: num, half: bool, pct_max: num, kind: str, n: num, level: num, op: str, where: str,
    name: str, scope: str, field: str, delta: num, limit: z.number().nullish().catch(undefined), active_only: bool,
    uses: num, per_turn: num, at_end: bool, text: str,
    event: z.union([z.string(), Rule]).optional().catch(undefined), filter: str,
    until: z.number().nullish().catch(undefined), cond: Cond.nullish().catch(undefined),
    then: z.array(Rule).optional().catch(undefined), mods: z.array(Rule).optional().catch(undefined),
  }),
);
export const RuleList = z.array(Rule).catch([]);
export const CondList = z.array(Cond).catch([]);

/** A card's compiled entry (card_to_rule): cost, flags, use conditions and effects. */
export const CardRule = z.looseObject({
  plan: z.string().nullish(),
  type: z.string().nullish(),
  rarity: z.string().nullish(),
  upgraded: z.boolean().nullish(),
  cost: z
    .looseObject({
      stamina: z.number().catch(0),
      direct: z.boolean().nullish(),
      resources: z.record(z.string(), z.number()).nullish(),
    })
    .catch({ stamina: 0 }),
  flags: z.array(z.string()).catch([]),
  use_if: CondList,
  rules: RuleList,
  rule_text: z.string().catch(""),
  source_text: z.array(z.string()).catch([]),
  status: z.string().nullish(),
  icon: z.string().nullish(),
});
export type CardRule = z.infer<typeof CardRule>;

/** Statuses with a colour token (`--st-*`) and the game's word. */
export const STATUS = {
  score: "パラメータ",
  stamina: "体力",
  genki: "元気",
  impression: "好印象",
  motivation: "やる気",
  focus: "集中",
  good: "好調",
  perfect: "絶好調",
  fullpower: "全力値",
  enthusiasm: "熱意",
} as const;
export type StatusKey = keyof typeof STATUS;
export const isStatus = (k: string | undefined): k is StatusKey => k !== undefined && k in STATUS;

/** 好調 and 絶好調 count turns, the rest are amounts. */
export const TURN_STATUS = new Set(["good", "perfect"]);

export const STANCE: Readonly<Record<string, string>> = { strength: "強気", preserve: "温存", fullpower: "全力", leisure: "のんびり" };
export const TURN_TYPE: Readonly<Record<string, string>> = { vo: "ボーカル", da: "ダンス", vi: "ビジュアル" };
export const TURN_SHORT: Readonly<Record<string, string>> = { vo: "Vo", da: "Da", vi: "Vi" };
export const CARD_TYPE: Readonly<Record<string, string>> = { active: "アクティブ", mental: "メンタル", trouble: "トラブル" };

export type BuffInfo = { ja: string; res?: StatusKey; bad?: boolean; pct?: boolean; count?: boolean };

/** Buff kinds: label, whether it is a debuff, and whether `value` is a percentage. */
export const BUFF: Readonly<Record<string, BuffInfo>> = {
  half_cost: { ja: "消費体力減少" },
  double_cost: { ja: "消費体力増加", bad: true },
  cost_cut: { ja: "消費体力削減" },
  no_genki: { ja: "元気増加無効", bad: true },
  bad: { ja: "不調", bad: true },
  anxiety: { ja: "不安", bad: true },
  slump: { ja: "スランプ", bad: true },
  score_boost: { ja: "パラメータ上昇量増加", pct: true },
  score_down: { ja: "パラメータ上昇量減少", pct: true, bad: true },
  debuff_immune: { ja: "低下状態無効", count: true },
  debuff_cure: { ja: "低下状態回復", count: true },
  stance_lock: { ja: "指針固定" },
  pride: { ja: "プライド" },
  impression_extra: { ja: "好印象追加発動", count: true },
  enthusiasm_extend: { ja: "熱意延長" },
  no_active: { ja: "アクティブ使用不可", bad: true },
  no_mental: { ja: "メンタル使用不可", bad: true },
  no_card: { ja: "スキルカード使用不可", bad: true },
  whim: { ja: "気まぐれ", bad: true },
  timid: { ja: "弱気", bad: true, pct: true },
  hand_down: { ja: "手札減少", bad: true },
  metamorphosis: { ja: "メタモルフォーゼ" },
};

/** `boost_X` 強化, `gain_X` 増加量増加 (%), `add_X` 増加量追加 (flat). */
export function buffInfo(kind: string): BuffInfo {
  if (BUFF[kind]) return BUFF[kind];
  const m = /^(boost|gain|add)_(.+)$/.exec(kind);
  if (m && isStatus(m[2])) {
    const res = m[2];
    const word = STATUS[res].replace("値", "");
    if (m[1] === "boost") return { ja: `${word}強化`, res, pct: true };
    if (m[1] === "gain") return { ja: `${STATUS[res]}増加量増加`, res, pct: true };
    return { ja: `${STATUS[res]}増加量追加`, res };
  }
  return { ja: kind };
}

/** Status words for the emulator's status bar (view.statuses keys). */
export function statusLabel(k: string): string {
  if (isStatus(k)) return STATUS[k];
  if (k === "stance") return "指針";
  if (k === "stance_level") return "段階";
  return buffInfo(k).ja;
}

export const FLAG: Readonly<Record<string, string>> = { once: "レッスン中1回", unique: "重複不可", start_in_hand: "開始時手札" };

const FILTER_WORD: Readonly<Record<string, string>> = {
  active: "アクティブ",
  mental: "メンタル",
  hand: "手札の",
  held: "保留の",
  self: "自身",
  all: "すべての",
  turn: "ターン内に",
};

/** A trigger / card-mod filter or scope in the game's words. */
export function filterLabel(f: string | undefined): string {
  if (!f) return "";
  if (f.startsWith("name:")) return `「${f.slice(5)}」`;
  if (f.startsWith("tag:")) {
    // tag:X or tag:X+active (X効果のアクティブ); tag:all is every card
    const [tag, only] = f.slice(4).split("+");
    if (tag === "all") return FILTER_WORD.all;
    return `${STANCE[tag] ?? filterLabel(tag)}効果の${only ? filterLabel(only) : ""}`;
  }
  if (f.includes("+")) return f.split("+").map(filterLabel).join("・");
  if (FILTER_WORD[f]) return FILTER_WORD[f];
  if (isStatus(f)) return STATUS[f];
  if (STANCE[f]) return STANCE[f];
  return f;
}

/** The skill cards a filter or card-mod scope picks, as a noun: アクティブスキルカード, 集中効果のスキルカード,
 * 「名前」, 自身. `turn` (every_use: within one turn) counts every card. */
export function cardsLabel(f: string | undefined): string {
  if (!f || f === "turn") return "スキルカード";
  if (f === "self" || f.startsWith("name:")) return filterLabel(f);
  return `${filterLabel(f)}スキルカード`;
}

/** Where a card moved to (the `move` trigger's filter). */
export const PLACE: Readonly<Record<string, string>> = { hand: "手札", held: "保留", deck: "山札", discard: "捨札", removed: "除外" };

export const CARD_FIELD: Readonly<Record<string, string>> = {
  param: "パラメータ値",
  times: "パラメータ上昇回数",
  cost: "コスト値",
  genki: "元気値",
  impression: "好印象値",
  stamina_cost: "体力消費コスト値",
  fullpower_cost: "全力値コスト値",
  cost_value: "コスト値",
};

export const ZONE_WHERE: Readonly<Record<string, string>> = {
  random: "山札のランダムな位置",
  top: "山札の一番上",
  bottom: "山札の一番下",
  hand: "手札",
};

export function n(v: number | undefined | null): string {
  if (v == null || !Number.isFinite(v)) return "";
  return Number.isInteger(v) ? String(v) : String(+v.toFixed(2));
}


/** Rules outside the ordinary exam language. A parsed rule can still be unsimulated. */
export const ItemSpec = z.object({
  domain: z.enum(["map", "mixed", "battle"]),
  event: z.string(),
  hard: z.boolean(),
  condition: z.object({ field: z.string(), cmp: z.string(), value: z.number(), text: z.string() }).nullable(),
  effects: z.array(z.object({ op: z.string(), target: z.string(), amount: z.number(), text: z.string() })),
  limit: z.number().nullable(),
  limit_scope: z.enum(["produce", "lesson"]).nullable(),
  map_trigger: z.boolean(),
  challenge_path: z.enum(["school", "every3", "deck", "textbook"]).optional(),
});
export type ItemSpec = z.infer<typeof ItemSpec>;

/** A P item's compiled entry (rules/items.json). */
export const ItemRule = z.looseObject({
  item_spec: ItemSpec.optional(),
  icon: z.string().nullish(),
  upgraded: z.boolean().nullish(),
  plan: z.string().nullish(),
  rarity: z.string().nullish(),
  rules: RuleList,
  rule_text: z.string().catch(""),
  source_text: z.array(z.string()).catch([]),
  status: z.string().nullish(),
});
export type ItemRule = z.infer<typeof ItemRule>;

export const RuleDb = z.object({
  cards: z.record(z.string(), CardRule).catch({}),
  items: z.record(z.string(), ItemRule).catch({}),
  drinks: z.record(z.string(), ItemRule).catch({}),
});
export type RuleDb = z.infer<typeof RuleDb>;

let ruleDb: Promise<RuleDb> | null = null;

/** The compiled card, P item and P drink rules (`GET /api/exam/rules`), fetched once per page load. */
export function loadRuleDb(): Promise<RuleDb> {
  ruleDb ??= fetch("/api/exam/rules", { cache: "no-cache" })
    .then((r) => (r.ok ? r.json() : { cards: {}, items: {} }))
    .then((d) => RuleDb.parse(d))
    .catch(() => {
      ruleDb = null;
      return { cards: {}, items: {}, drinks: {} };
    });
  return ruleDb;
}

/** A stage's P item in an emulator view: its text, compiled rules, the P図鑑 item with the same rules
 * (name, icon) and the uses left of each limited top-level trigger. */
export const StageItem = z.looseObject({
  item_spec: ItemSpec.optional(),
  text: z.string().catch(""),
  rules: RuleList,
  rule_text: z.string().catch(""),
  name: z.string().nullish(),
  icon: z.string().nullish(),
  uses_left: z.array(z.number().nullable()).catch([]),
});
export type StageItem = z.infer<typeof StageItem>;
