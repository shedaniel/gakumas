import { z } from "zod";
import { CardRule, RuleList, StageItem } from "@/lib/rules";

/**
 * Client for the exam emulator routes (`/api/exam/*`, server/gk/gateway/app.py), which wrap the
 * battle sim in server/gk/exam. Responses are parsed leniently: unknown fields pass through.
 * While the routes are absent (404 or the SPA fallback answering with HTML) every call goes to an
 * in-browser mock with the same shapes, and `examApi.mocked` turns true so the UI can say so.
 */

export const TURN_TYPES = ["vo", "da", "vi", "?"] as const;
export type TurnType = (typeof TURN_TYPES)[number];
/** Types that carry their own multiplier; "?" uses the average of the three. */
export const MULT_TYPES = ["vo", "da", "vi"] as const;
export type MultType = (typeof MULT_TYPES)[number];

/** A wire turn type as one of ours; anything unknown reads as "?". */
export const turnType = (s: string | null | undefined): TurnType => TURN_TYPES.find((t) => t === s?.toLowerCase()) ?? "?";

const num = z.number().catch(0);

/** Pass rank / cost may come as a number, a string or a small object; shown as one string. */
type Shown = string | number | boolean | null | undefined | { [k: string]: Shown } | Shown[];
const showValue = (v: Shown): string => {
  if (v == null || v === "") return "—";
  if (Array.isArray(v)) return v.map(showValue).join(" · ");
  if (v instanceof Object) return Object.entries(v).map(([k, x]) => `${k} ${showValue(x)}`).join(" · ");
  return String(v);
};
const Display = z
  .json()
  .optional()
  .catch(undefined)
  .transform((v) => showValue(v as Shown));

const Scalar = z.union([z.number(), z.string(), z.boolean(), z.null()]);
export type Scalar = z.infer<typeof Scalar>;

export const ExamCard = z.looseObject({
  name: z.string(),
  plan: z.string().nullish(),
  type: z.string().nullish(),
  rarity: z.string().nullish(),
  cost: Display,
  icon: z.string().nullish(),
  effects: z.array(z.string()).catch([]),
  parsed: z.json().optional(),
});
export type ExamCard = z.infer<typeof ExamCard>;

export const StageSummary = z.looseObject({
  key: z.string(),
  idol: z.string().nullish(),
  stage: z.union([z.string(), z.number()]).nullish(),
  turns: num,
  deck_size: num,
  /** Unix time the stage was saved. */
  saved: z.number().nullish().catch(null),
});
export type StageSummary = z.infer<typeof StageSummary>;

const Turn = z.looseObject({ type: z.string().catch("?"), mult: z.number().catch(1) });
export type Turn = z.infer<typeof Turn>;

const multNum = z.number().positive().catch(1);
export const Mults = z.object({ vo: multNum, da: multNum, vi: multNum }).catch({ vo: 1, da: 1, vi: 1 });
export type Mults = z.infer<typeof Mults>;

/** The multiplier a turn of this type scores at; "?" is the average of the three. */
export const multOf = (m: Mults, t: TurnType) => (t === "?" ? (m.vo + m.da + m.vi) / 3 : m[t]);

/**
 * Old stage configs carried `turns: [{type, mult}]`. Migrate them to per-type `mults` (the most
 * common mult among each type's turns) and `turns` as bare types.
 */
function migrateStage(raw: unknown) {
  if (!(raw instanceof Object) || !Array.isArray((raw as { turns?: unknown }).turns)) return raw;
  const r = raw as { turns: unknown[]; mults?: unknown };
  if (!r.turns.some((t) => t instanceof Object)) return raw;
  const old = r.turns.map((t) =>
    t instanceof Object ? (t as { type?: unknown; mult?: unknown }) : { type: t, mult: undefined },
  );
  const types = old.map((t) => turnType(typeof t.type === "string" ? t.type : null));
  const mults: Record<string, number> = {};
  for (const ty of MULT_TYPES) {
    const seen = new Map<number, number>();
    old.forEach((t, i) => {
      if (types[i] === ty && typeof t.mult === "number" && t.mult > 0) seen.set(t.mult, (seen.get(t.mult) ?? 0) + 1);
    });
    mults[ty] = [...seen].sort((a, b) => b[1] - a[1])[0]?.[0] ?? 1;
  }
  return { ...r, turns: types, mults: r.mults ?? mults };
}

export const StageConfig = z.preprocess(migrateStage, z.looseObject({
  idol: z.string().nullish(),
  stage: z.union([z.string(), z.number()]).nullish(),
  stamina: num,
  pass_rank: z.union([z.number(), z.string()]).nullish(),
  mults: Mults,
  turns: z.array(z.string().catch("?").transform(turnType)).catch([]),
  events: z.record(z.string(), z.string()).catch({}),
  /** One string per P item. gakumas-bench configs send each item as its lines; they join without a break. */
  items: z
    .array(z.union([z.string(), z.array(z.string()).transform((lines) => lines.join(""))]))
    .catch([]),
  extra_draw: z.number().nullish(),
  deck: z.array(z.string()).catch([]),
  custom: z.record(z.string(), z.array(z.string())).catch({}),
}));
export type StageConfig = z.infer<typeof StageConfig>;

/**
 * What playing a hand card changes (`stage.preview`). `score_gain`, `stamina`, `genki` and `statuses` (status
 * deltas) are the immediate changes; `turn_end_gain` is the score by this turn's end if the card is played and
 * the turn then ends, less the score by then after スキップ (好印象 and turn-end effects; null from older servers).
 */
const Preview = z.looseObject({
  score_gain: z.number().catch(0),
  turn_end_gain: z.number().nullish().catch(null),
  stamina: Scalar.optional(),
  genki: Scalar.optional(),
  statuses: z.record(z.string(), Scalar).optional().catch(undefined),
});

const HandCard = z.looseObject({
  inst: z.number(),
  name: z.string(),
  playable: z.boolean().catch(true),
  cost: Display,
  /** Null from the server when unplayable, read as an empty preview. */
  preview: Preview.nullish()
    .catch(null)
    .transform((p) => p ?? Preview.parse({})),
  icon: z.string().nullish(),
  effects: z.array(z.string()).catch([]),
  /** The card's compiled entry (cost, flags, use_if, rules, source_text) for RuleView. */
  rule: CardRule.nullish().catch(null),
});
export type HandCard = z.infer<typeof HandCard>;

/** A pile entry may be a bare name or an object carrying one; the view only needs names. */
const Pile = z
  .array(z.union([z.string(), z.looseObject({ name: z.string() }).transform((x) => x.name)]))
  .catch([]);


const Note = z.looseObject({
  turn: z.number().catch(0),
  text: z.string().catch(""),
  kind: z.string().nullish(),
  /** Events ahead carry their compiled rules; log rows a changes map. */
  rules: RuleList.optional(),
  rule_text: z.string().nullish(),
  diff: z.record(z.string(), z.union([z.number(), z.string()])).nullish().catch(null),
  /** Play rows: the card played and its icon. */
  name: z.string().nullish(),
  icon: z.string().nullish(),
});

/** The solver's predicted final score at a move: the best play's mean and p10–p90 of its rollouts. */
const Prediction = z.looseObject({
  mean: z.number(),
  p10: z.number(),
  p50: z.number().nullish(),
  p90: z.number(),
  se: z.number().nullish(),
  name: z.string().nullish(),
});
export type Prediction = z.infer<typeof Prediction>;

/**
 * The recommended play's projected score at each turn end from the current turn on (server `stage.project`):
 * quantiles over the rollouts at each turn end, the last turn's being the final score's.
 */
export const Projection = z.looseObject({
  action: z.union([z.number(), z.string()]).nullish(),
  name: z.string().nullish(),
  rollouts: num,
  turns: z.array(
    z.looseObject({ turn: z.number(), p10: z.number(), p25: z.number(), p50: z.number(), p75: z.number(), p90: z.number() }),
  ),
});
export type Projection = z.infer<typeof Projection>;

/** One point per move so far plus the current position (server `Session.timeline`). */
const TimelinePoint = z.looseObject({
  move: num,
  turn: num,
  type: z.string().catch("?"),
  score: num,
  pred: Prediction.nullish().catch(null),
});
export type TimelinePoint = z.infer<typeof TimelinePoint>;

export const ExamView = z.looseObject({
  /** Empty for a live battle's view (no emulator session). */
  id: z.string().catch(""),
  seed: z.number().nullish().catch(null),
  turn: num,
  max_turns: num,
  done: z.boolean().catch(false),
  /** A live battle's turn just ended: `hand` is its leftover (none playable) until the next hand is read. */
  turn_over: z.boolean().optional().catch(false),
  score: num,
  stamina: num,
  max_stamina: num,
  genki: num,
  plays_left: num,
  mults: Mults,
  turns: z.array(Turn).catch([]),
  current_type: z.string().nullish(),
  statuses: z.record(z.string(), Scalar).catch({}),
  hand: z.array(HandCard).catch([]),
  deck: Pile,
  discard: Pile,
  removed: Pile,
  held: Pile,
  events_ahead: z.array(Note).catch([]),
  log: z.array(Note).catch([]),
  pass_rank: Display,
  unparsed: z.array(z.string()).catch([]),
  can_undo: z.boolean().catch(true),
  items: z.array(StageItem).catch([]),
  timeline: z.array(TimelinePoint).catch([]),
  /** The current move's projection, once searched; null before, after the battle, or from an old server. */
  projection: Projection.nullish().catch(null),
});
export type ExamView = z.infer<typeof ExamView>;

export const Ranking = z.looseObject({
  objective: z.string().optional().catch(undefined),
  ranked: z
    .array(
      z.looseObject({
        action: z.union([z.number(), z.string()]),
        name: z.string().catch(""),
        mean: z.number().catch(0),
        value: z.number().optional().catch(undefined),
        rollouts: z.number().catch(0),
        /** Outcome spread of this play's rollouts (draw luck), and the standard error of `mean`. */
        p10: z.number().nullish().catch(null),
        p50: z.number().nullish().catch(null),
        p90: z.number().nullish().catch(null),
        se: z.number().nullish().catch(null),
      }),
    )
    .catch([]),
  took: z.number().catch(0),
  /** Served from the server's speculative search: seconds since it last searched, seconds searched, and
   * whether it keeps searching (a later recommend gets the refined ranking). Null for a fresh search. */
  precomputed: z
    .looseObject({ age: z.number().catch(0), searched: z.number().catch(0), refining: z.boolean().catch(false) })
    .nullish()
    .catch(null),
  projection: Projection.nullish().catch(null),
});
export type Ranking = z.infer<typeof Ranking>;
export type Action = number | "skip";
/** A wire action (an inst or "skip") as ours; anything else is null. */
export const toAction = (v: unknown): Action | null => (v === "skip" ? "skip" : typeof v === "number" ? v : null);

const nullNum = z.number().nullish().catch(null);

/**
 * The battle the agent is playing (or last played) in the emulator's shapes: `GET /api/exam/live` and the
 * `exam-live` push (docs/architecture.md, Exam live feed). `view` and `recommend` are the emulator's; `played`
 * is the play made on this ranking, `history` one row per decision with that play's predicted final score.
 */
export const ExamLive = z.looseObject({
  active: z.boolean().catch(false),
  source: z.string().nullish().catch(null),
  idol: z.string().nullish().catch(null),
  stage: z.union([z.number(), z.string()]).nullish().catch(null),
  updated: nullNum,
  view: ExamView.nullish().catch(null),
  recommend: Ranking.nullish().catch(null),
  played: z
    .looseObject({ action: z.union([z.number(), z.string()]), name: z.string().catch(""), best: z.boolean().catch(false) })
    .nullish()
    .catch(null),
  history: z
    .array(
      z.looseObject({
        move: num,
        turn: num,
        type: z.string().catch("?"),
        action: z.union([z.number(), z.string()]).nullish(),
        name: z.string().catch(""),
        score: num,
        predicted: nullNum,
        p10: nullNum,
        p90: nullNum,
        pending: z.boolean().catch(false),
      }),
    )
    .catch([]),
  result: z.string().nullish().catch(null),
  rank: nullNum,
  score: nullNum,
});
export type ExamLive = z.infer<typeof ExamLive>;

const ErrorBody = z
  .looseObject({ message: z.string().optional(), detail: z.string().optional(), error: z.string().optional() })
  .catch({});

export class ExamError extends Error {}

class Missing extends Error {}

/** A live edit to a running session's stage: per-type mults and/or every turn's type. */
export type StagePatch = { mults?: Partial<Mults>; turns?: TurnType[] };

type Body = { [k: string]: StageConfig | Action | string[] | Partial<Mults> | number | undefined };

async function call<T>(schema: z.ZodType<T>, path: string, body?: Body): Promise<T> {
  const res = await fetch(`/api/exam${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-cache",
  });
  const json = (res.headers.get("content-type") ?? "").includes("json");
  if (res.status === 404 && !json) throw new Missing();
  if (!json) {
    if (res.ok) throw new Missing();
    throw new ExamError(`${res.status} ${res.statusText}`);
  }
  const data = await res.json();
  if (!res.ok) {
    const e = ErrorBody.parse(data);
    throw new ExamError(e.message ?? e.detail ?? e.error ?? `${res.status} ${res.statusText}`);
  }
  return schema.parse(data);
}

type Api = {
  mocked: boolean;
  cards(): Promise<ExamCard[]>;
  stages(): Promise<StageSummary[]>;
  stage(key: string): Promise<StageConfig>;
  start(config: StageConfig, seed?: number): Promise<ExamView>;
  session(id: string): Promise<ExamView>;
  play(id: string, action: Action): Promise<ExamView>;
  undo(id: string): Promise<ExamView>;
  hand(id: string, names: string[]): Promise<ExamView>;
  setStage(id: string, patch: StagePatch): Promise<ExamView>;
  recommend(id: string, budget: number): Promise<Ranking>;
  autoplay(id: string, budget: number): Promise<ExamView>;
};

/** Each method tries the server and drops to the mock for good once a route is missing. */
function withFallback(): Api {
  const api = {
    mocked: false,
  } as Api;
  const route = <A extends unknown[], T>(real: (...a: A) => Promise<T>, fake: (...a: A) => Promise<T>) =>
    async (...a: A): Promise<T> => {
      if (api.mocked) return fake(...a);
      try {
        return await real(...a);
      } catch (e) {
        if (!(e instanceof Missing)) throw e;
        api.mocked = true;
        return fake(...a);
      }
    };
  const id = (s: string) => encodeURIComponent(s);
  Object.assign(api, {
    cards: route(() => call(z.array(ExamCard), "/cards"), mock.cards),
    stages: route(() => call(z.array(StageSummary), "/stages"), mock.stages),
    stage: route((k: string) => call(StageConfig, `/stages/${id(k)}`), mock.stage),
    start: route((config: StageConfig, seed?: number) => call(ExamView, "/sessions", { config, seed }), mock.start),
    session: route((s: string) => call(ExamView, `/sessions/${id(s)}`), mock.session),
    play: route((s: string, action: Action) => call(ExamView, `/sessions/${id(s)}/play`, { action }), mock.play),
    undo: route((s: string) => call(ExamView, `/sessions/${id(s)}/undo`, {}), mock.undo),
    hand: route((s: string, names: string[]) => call(ExamView, `/sessions/${id(s)}/hand`, { names }), mock.hand),
    setStage: route((s: string, patch: StagePatch) => call(ExamView, `/sessions/${id(s)}/stage`, patch), mock.setStage),
    recommend: route((s: string, budget: number) => call(Ranking, `/sessions/${id(s)}/recommend`, { budget }), mock.recommend),
    autoplay: route((s: string, budget: number) => call(ExamView, `/sessions/${id(s)}/autoplay`, { budget }), mock.autoplay),
  });
  return api;
}

// ---------------------------------------------------------------------------------------------
// Mock: a toy battle with the contract's shapes, so the view works before the server routes land.
// Each card scores `gain × turn mult`, costs stamina, and one card is played per turn.

type MockCard = { name: string; type: string; cost: number; gain: number; genki: number; effects: string[] };
const MOCK_CARDS: MockCard[] = [
  { name: "アピールの基本", type: "active", cost: 4, gain: 9, genki: 0, effects: ["パラメータ+9"] },
  { name: "アピールの基本+", type: "active", cost: 4, gain: 14, genki: 0, effects: ["パラメータ+14"] },
  { name: "ポーズの基本", type: "active", cost: 5, gain: 2, genki: 2, effects: ["元気+2", "パラメータ+2"] },
  { name: "表現の基本", type: "mental", cost: 0, gain: 0, genki: 4, effects: ["元気+4"] },
  { name: "目線の基本", type: "mental", cost: 2, gain: 0, genki: 0, effects: ["好印象+2"] },
  { name: "可愛い仕草", type: "mental", cost: 5, gain: 0, genki: 0, effects: ["好印象+2", "好印象の100%分パラメータ上昇"] },
  { name: "ハイタッチ", type: "active", cost: 4, gain: 17, genki: 0, effects: ["パラメータ+17", "集中が3以上の場合、使用可"] },
  { name: "ありがとうの言葉", type: "active", cost: 3, gain: 12, genki: 0, effects: ["パラメータ+12"] },
  { name: "眠気", type: "trouble", cost: 0, gain: 0, genki: 0, effects: ["使用不可"] },
];
const mockCard = (name: string): MockCard =>
  MOCK_CARDS.find((c) => c.name === name) ?? { name, type: "active", cost: 3, gain: 6, genki: 0, effects: ["(mock) パラメータ+6"] };

const MOCK_STAGE: StageConfig = {
  idol: "mock",
  stage: "1",
  stamina: 30,
  pass_rank: 1200,
  mults: { vo: 1, da: 1.5, vi: 2.5 },
  turns: ["vo", "da", "vi", "?", "da", "vi"],
  events: { "3": "手札をすべて強化" },
  items: [],
  extra_draw: 0,
  deck: ["アピールの基本", "アピールの基本", "ポーズの基本", "表現の基本", "目線の基本", "可愛い仕草", "ハイタッチ", "ありがとうの言葉"],
  custom: {},
};

type MockState = {
  config: StageConfig;
  turn: number;
  score: number;
  stamina: number;
  genki: number;
  deck: string[];
  hand: string[];
  discard: string[];
  log: { turn: number; text: string }[];
  rng: number;
};
type MockSession = { id: string; now: MockState; past: MockState[] };
const sessions = new Map<string, MockSession>();

const rand = (s: MockState) => {
  s.rng = (s.rng * 1103515245 + 12345) % 2147483648;
  return s.rng / 2147483648;
};
function draw(s: MockState, n: number) {
  for (let i = 0; i < n; i++) {
    if (!s.deck.length) {
      s.deck = s.discard;
      s.discard = [];
    }
    if (!s.deck.length) return;
    s.hand.push(s.deck.splice(Math.floor(rand(s) * s.deck.length), 1)[0]);
  }
}
const mult = (s: MockState) => multOf(s.config.mults, s.config.turns[s.turn - 1] ?? "?");
const gainOf = (s: MockState, c: MockCard) => Math.round(c.gain * mult(s));
const canPlay = (s: MockState, c: MockCard) => c.type !== "trouble" && c.cost <= s.genki + s.stamina;

function endTurn(s: MockState) {
  s.discard.push(...s.hand);
  s.hand = [];
  s.turn += 1;
  const ev = s.config.events[String(s.turn)];
  if (ev && s.turn <= s.config.turns.length) s.log.push({ turn: s.turn, text: `Event: ${ev}` });
  if (s.turn <= s.config.turns.length) draw(s, 3);
}

function view(id: string, s: MockState): ExamView {
  const n = s.config.turns.length;
  const done = s.turn > n;
  return {
    id,
    turn: Math.min(s.turn, n),
    max_turns: n,
    done,
    score: s.score,
    stamina: s.stamina,
    max_stamina: s.config.stamina,
    genki: s.genki,
    plays_left: done ? 0 : 1,
    mults: s.config.mults,
    turns: s.config.turns.map((t) => ({ type: t, mult: multOf(s.config.mults, t) })),
    current_type: s.config.turns[s.turn - 1] ?? null,
    statuses: {},
    hand: s.hand.map((name, inst) => {
      const c = mockCard(name);
      return {
        inst,
        name,
        playable: !done && canPlay(s, c),
        cost: String(c.cost),
        preview: { score_gain: gainOf(s, c), stamina: -Math.max(0, c.cost - s.genki), genki: c.genki - Math.min(c.cost, s.genki) },
        icon: null,
        effects: c.effects,
        rule: null,
      };
    }),
    deck: [...s.deck],
    discard: [...s.discard],
    removed: [],
    held: [],
    events_ahead: Object.entries(s.config.events)
      .map(([t, text]) => ({ turn: Number(t), text }))
      .filter((e) => e.turn > s.turn),
    log: s.log,
    pass_rank: s.config.pass_rank == null ? "—" : String(s.config.pass_rank),
    unparsed: [],
    can_undo: true,
    items: [],
    timeline: [],
  };
}

const clone = (s: MockState): MockState => structuredClone(s);
const delay = <T,>(v: T, ms = 60) => new Promise<T>((r) => setTimeout(() => r(v), ms));
const get = (id: string) => {
  const x = sessions.get(id);
  if (!x) throw new ExamError("No such session");
  return x;
};

function mockPlay(x: MockSession, action: Action) {
  const s = x.now;
  if (s.turn > s.config.turns.length) throw new ExamError("Exam is over");
  const next = clone(s);
  if (action === "skip") {
    next.stamina = Math.min(next.config.stamina, next.stamina + 2);
    next.log.push({ turn: s.turn, text: "SKIP" });
  } else {
    const name = s.hand[action];
    if (name === undefined) throw new ExamError("Not in hand");
    const c = mockCard(name);
    if (!canPlay(s, c)) throw new ExamError(`${name} is not playable`);
    const g = gainOf(s, c);
    const fromGenki = Math.min(next.genki, c.cost);
    next.genki = next.genki - fromGenki + c.genki;
    next.stamina -= c.cost - fromGenki;
    next.score += g;
    next.hand.splice(action, 1);
    next.discard.push(name);
    next.log.push({ turn: s.turn, text: `${name} +${g}` });
  }
  endTurn(next);
  x.past.push(s);
  x.now = next;
}

function greedy(s: MockState): Action {
  let best: Action = "skip";
  let bestGain = 0;
  s.hand.forEach((n, i) => {
    const c = mockCard(n);
    const g = canPlay(s, c) ? gainOf(s, c) + c.genki : -1;
    if (g > bestGain) [best, bestGain] = [i, g];
  });
  return best;
}

const mock = {
  cards: () =>
    delay(
      MOCK_CARDS.map((c) => ({
        name: c.name,
        plan: "フリー",
        type: c.type,
        rarity: c.type === "trouble" ? "trouble" : "N",
        cost: String(c.cost),
        icon: null,
        effects: c.effects,
        parsed: c.name === "可愛い仕草" ? null : {},
      })),
    ),
  stages: () => delay([{ key: "mock-1", idol: "mock", stage: "1", turns: 6, deck_size: 8, saved: null }]),
  stage: (_key: string) => delay(structuredClone(MOCK_STAGE)),
  start: (config: StageConfig, seed?: number) => {
    const id = `mock-${Math.random().toString(36).slice(2, 8)}`;
    const s: MockState = {
      config: structuredClone(config),
      turn: 1,
      score: 0,
      stamina: config.stamina || 30,
      genki: 0,
      deck: [...config.deck],
      hand: [],
      discard: [],
      log: [],
      rng: (seed ?? Date.now()) % 2147483648,
    };
    draw(s, 3);
    sessions.set(id, { id, now: s, past: [] });
    return delay(view(id, s));
  },
  session: (id: string) => {
    const x = get(id);
    return delay(view(id, x.now));
  },
  play: (id: string, action: Action) => {
    const x = get(id);
    mockPlay(x, action);
    return delay(view(id, x.now));
  },
  undo: (id: string) => {
    const x = get(id);
    const prev = x.past.pop();
    if (!prev) throw new ExamError("Nothing to undo");
    x.now = prev;
    return delay(view(id, x.now));
  },
  hand: (id: string, names: string[]) => {
    const x = get(id);
    x.past.push(x.now);
    const s = clone(x.now);
    s.deck.push(...s.hand);
    s.hand = [];
    for (const n of names) {
      const i = s.deck.indexOf(n);
      if (i >= 0) s.deck.splice(i, 1);
      s.hand.push(n);
    }
    x.now = s;
    return delay(view(id, s));
  },
  setStage: (id: string, patch: StagePatch) => {
    const x = get(id);
    const mults = { ...x.now.config.mults, ...patch.mults };
    if (MULT_TYPES.some((t) => !(mults[t] > 0))) throw new ExamError("mults must be positive");
    if (patch.turns && patch.turns.length !== x.now.config.turns.length) throw new ExamError("turns: wrong length");
    // In place, undo steps too, like the server.
    for (const s of [...x.past, x.now]) {
      s.config.mults = mults;
      if (patch.turns) s.config.turns = [...patch.turns];
    }
    return delay(view(id, x.now));
  },
  recommend: (id: string, budget: number) => {
    const s = get(id).now;
    const end = s.score;
    const ranked = [
      ...s.hand.map((n, i) => ({ action: i as Action, name: n, c: mockCard(n) })).filter((r) => canPlay(s, r.c)),
      { action: "skip" as Action, name: "SKIP", c: null },
    ]
      .map((r) => ({ action: r.action, name: r.name, mean: end + (r.c ? gainOf(s, r.c) * 4 + r.c.genki * 3 : 30), rollouts: Math.round(400 * budget) }))
      .sort((a, b) => b.mean - a.mean);
    return delay({ ranked, took: budget }, Math.min(600, budget * 150));
  },
  autoplay: (id: string, _budget: number) => {
    const x = get(id);
    while (x.now.turn <= x.now.config.turns.length) mockPlay(x, greedy(x.now));
    return delay(view(id, x.now), 200);
  },
};

export const examApi = withFallback();
