import { z } from "zod";
import { ExamView, Ranking, StageConfig, toAction } from "@/lib/exam";

/**
 * Client for the road trace routes (`/api/road/traces*`, server/gk/exam/traces.py): the road agent's recorded
 * battles and their replay in the engine. Parsed leniently; unknown fields pass through.
 */

const nullNum = z.number().nullish().catch(null);

/** The battle's final mark (the result screen): null fields were not read. */
export const FinalMark = z.looseObject({
  result: z.string().nullish().catch(null),
  score: nullNum,
  rank: nullNum,
  /** The rivals' final Pt, best first. */
  rivals: z.array(z.number()).nullish().catch(null),
  /** The agent's mirror's final score. */
  mirror: nullNum,
  t: nullNum,
});
export type FinalMark = z.infer<typeof FinalMark>;

export const TraceSummary = z.looseObject({
  name: z.string(),
  idol: z.string().catch(""),
  stage: z.number().nullish().catch(null),
  /** Unix time the battle started (from the file name). */
  started: z.number().catch(0),
  rows: z.number().catch(0),
  first_turn: nullNum,
  last_turn: nullNum,
  total_turns: nullNum,
  turns: z.number().catch(0),
  /** The last HUD score read (misreads dropped): the score before the battle's last play. */
  last_hud: nullNum,
  last_mirror: nullNum,
  config: z.boolean().catch(false),
  memset: z.string().nullish().catch(null),
  complete: z.boolean().catch(false),
  resumes: z.number().catch(0),
  misplays: z.number().catch(0),
  choices: z.number().catch(0),
  /** Plays whose tap did not land (`prev_landed` false); 0 for older traces. */
  missed: z.number().catch(0),
  /** Rows whose hand read missed cards (`hand_partial`). */
  partial_hands: z.number().catch(0),
  /** The result screen; null when the trace has no final mark (cut, or before 2026-12-10). */
  final: FinalMark.nullish().catch(null),
});
export type TraceSummary = z.infer<typeof TraceSummary>;

export const ConfigInfo = z.looseObject({
  source: z.enum(["snapshot", "stage", "guess", "chosen", "none"]).catch("none"),
  key: z.string().nullish().catch(null),
  note: z.string().nullish().catch(null),
  candidates: z.array(z.looseObject({ key: z.string(), fit: z.boolean().catch(false) })).catch([]),
  deck_missing: z.array(z.string()).catch([]),
});
export type ConfigInfo = z.infer<typeof ConfigInfo>;

const Hud = z.looseObject({ hp: nullNum, genki: nullNum, score: nullNum, score_raw: nullNum });

const ReadStatus = z.looseObject({ line: z.string().nullish(), n: nullNum, turns: nullNum, pct: nullNum });

export const ReplayStep = z.looseObject({
  i: z.number(),
  turn: z.number().catch(0),
  turns_left: nullNum,
  type: z.string().nullish().catch(null),
  mult: nullNum,
  t: nullNum,
  /** The engine before this row's play, its hand synced to the trace's. */
  view: ExamView,
  /** The agent's ranking at this decision (`ranked`), mapped onto the view's hand. */
  ranking: z
    .array(z.unknown())
    .catch([])
    .transform((ranked) => Ranking.parse({ ranked, took: 0 })),
  played: z.unknown().transform(toAction),
  /** The card that really left the hand ("SKIP" a rest); null when nothing was played (a missed tap). */
  card: z.string().nullish().catch(null),
  meant: z.string().catch(""),
  ok: z.boolean().catch(true),
  gain: z.number().catch(0),
  engine: z.looseObject({
    before: z.number().catch(0),
    after: z.number().catch(0),
    stamina: nullNum,
    genki: nullNum,
    stamina_after: nullNum,
    genki_after: nullNum,
  }),
  hud: Hud,
  hud_next: Hud.nullish().catch(null),
  mirror: z.looseObject({ before: nullNum, after: nullNum }).catch({ before: null, after: null }),
  statuses_read: z.record(z.string(), ReadStatus).nullish().catch(null),
  status_cmp: z
    .array(z.looseObject({ name: z.string(), engine: z.number().catch(0), game: nullNum }))
    .nullish()
    .catch(null),
  /** As stored: [name, mean] in older rows, [name, mean, p10, p90] since 2026-12-10. */
  ranked: z
    .array(
      z
        .tuple([z.string(), z.number()], z.number().nullish())
        .transform(([name, mean, p10, p90]) => ({ name, mean, p10: p10 ?? null, p90: p90 ?? null }))
        .catch({ name: "", mean: 0, p10: null, p90: null }),
    )
    .catch([]),
  /** Whether the tap played the card meant (the next read's `prev_landed`); null when unknown. */
  landed: z.boolean().nullish().catch(null),
  /** Cards the hand reads saw between them, and whether this row's hand misses some. */
  hand_count: nullNum,
  hand_partial: z.boolean().nullish().catch(null),
  notes: z.array(z.looseObject({ kind: z.string().catch("note"), text: z.string().catch("") })).catch([]),
});
export type ReplayStep = z.infer<typeof ReplayStep>;

/** An emulator log row; `step` is the first step whose view comes after it. */
const LogRow = z.looseObject({
  step: z.number().catch(0),
  turn: z.number().catch(0),
  text: z.string().catch(""),
  kind: z.string().nullish(),
  name: z.string().nullish(),
  icon: z.string().nullish(),
});

export const Replay = z.looseObject({
  name: z.string(),
  summary: TraceSummary,
  config: ConfigInfo,
  steps: z.array(ReplayStep).catch([]),
  log: z.array(LogRow).catch([]),
  final: z.looseObject({ engine: z.number().catch(0), done: z.boolean().catch(false), game: FinalMark.nullish().catch(null) }),
  /** Resume and final marks; `at` is the number of play rows before the mark. */
  marks: z
    .array(
      z.looseObject({
        kind: z.string().catch(""),
        at: z.number().catch(0),
        turn: nullNum,
        replayed: nullNum,
        config: z.string().nullish().catch(null),
        note: z.string().nullish().catch(null),
      }),
    )
    .catch([]),
});
export type Replay = z.infer<typeof Replay>;

export class ReplayError extends Error {
  constructor(
    message: string,
    readonly config: ConfigInfo | null = null,
  ) {
    super(message);
  }
}

const ErrorBody = z.looseObject({ error: z.string().optional(), config: ConfigInfo.optional() }).catch({});

type Body = { config?: string; step?: number };

async function call<T>(schema: z.ZodType<T>, path: string, body?: Body): Promise<T> {
  const res = await fetch(`/api/road/traces${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-cache",
  });
  if (!(res.headers.get("content-type") ?? "").includes("json")) throw new ReplayError(`${res.status} ${res.statusText}`);
  const data = await res.json();
  if (!res.ok) {
    const e = ErrorBody.parse(data);
    throw new ReplayError(e.error ?? `${res.status} ${res.statusText}`, e.config ?? null);
  }
  return schema.parse(data);
}

const id = (s: string) => encodeURIComponent(s);

function body(config?: string | null, step?: number): Body {
  const b: Body = {};
  if (config) b.config = config;
  if (step !== undefined) b.step = step;
  return b;
}

export const replayApi = {
  list: () => call(z.array(TraceSummary), ""),
  replay: (name: string, config?: string | null) => call(Replay, `/${id(name)}/replay`, body(config)),
  /** An emulator session holding the engine at `step` (before its play); its view plus the config. */
  session: (name: string, step: number, config?: string | null) =>
    call(ExamView.extend({ config: StageConfig }), `/${id(name)}/session`, body(config, step)),
};
