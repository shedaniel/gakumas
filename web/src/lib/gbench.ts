import { z } from "zod";
import { StageConfig } from "@/lib/exam";

/**
 * Client for the gakumas-bench console routes (`/api/exam/gbench*`, docs/architecture.md, gakumas-bench):
 * the public problem sets with our results, miss tags and notes, and each problem as an emulator stage config.
 * Evaluation only. Parsed leniently: unknown fields pass through, a missing field reads as null.
 */

const ratio = z.number().nullish().catch(null);

export const SolverSummary = z.looseObject({
  games: z.number().catch(0),
  budget: z.number().nullish().catch(null),
  ratio,
  shared_games: z.number().catch(0),
  ratio_shared: ratio,
  hiro_shared: ratio,
});
export type SolverSummary = z.infer<typeof SolverSummary>;

export const SetRow = z.looseObject({
  set: z.string(),
  title: z.string().catch(""),
  cached: z.boolean().catch(false),
  fetched: z.number().nullish().catch(null),
  problems: z.number().nullish().catch(null),
  convertible: z.looseObject({ ok: z.number().catch(0), approx: z.number().catch(0), no: z.number().catch(0) }).nullish().catch(null),
  best_known_run: z.string().nullish().catch(null),
  hiro_run: z.string().nullish().catch(null),
  hiro: z.looseObject({ games: z.number().catch(0), ratio, step_seconds: z.number().nullish().catch(null) }).nullish().catch(null),
  solvers: z.record(z.string(), SolverSummary).catch({}),
});
export type SetRow = z.infer<typeof SetRow>;

export const STATUSES = ["ok", "approx", "no"] as const;
export type Convertible = (typeof STATUSES)[number];

export const SolverResult = z.looseObject({
  budget: z.number().nullish().catch(null),
  /** Slot (as a string) → final score. */
  scores: z.record(z.string(), z.number()).catch({}),
  ratio,
  mean: z.number().nullish().catch(null),
  think: z.number().nullish().catch(null),
});
export type SolverResult = z.infer<typeof SolverResult>;

export const ProblemRow = z.looseObject({
  id: z.string(),
  name: z.string().catch(""),
  stage: z.string().nullish().catch(null),
  idol: z.string().nullish().catch(null),
  idol_card: z.string().nullish().catch(null),
  plan: z.string().nullish().catch(null),
  mechanic: z.string().nullish().catch(null),
  turns: z.number().catch(0),
  deck_size: z.number().catch(0),
  core: z.boolean().nullish().catch(null),
  convertible: z.enum(STATUSES).catch("no"),
  reasons: z.array(z.string()).catch([]),
  deck: z.array(z.string()).nullish().catch(null),
  items: z.array(z.string()).nullish().catch(null),
  best_known: z
    .looseObject({ mean: z.number().nullish().catch(null), slot0: z.number().nullish().catch(null), slots: z.number().catch(32) })
    .nullish()
    .catch(null),
  hiro: z.looseObject({ slot0: z.number().nullish().catch(null), ratio }).nullish().catch(null),
  results: z.record(z.string(), SolverResult).catch({}),
  miss: z.array(z.string()).catch([]),
  note: z.string().nullish().catch(null),
});
export type ProblemRow = z.infer<typeof ProblemRow>;

const SetDetail = SetRow.extend({ problems: z.array(ProblemRow).catch([]) });
export type SetDetail = z.infer<typeof SetDetail>;

/** What a converted config carries about where it came from (`config.gbench`). */
export const GbenchTag = z.looseObject({
  set: z.string(),
  id: z.string(),
  name: z.string().nullish(),
  slot: z.number().catch(0),
  item_names: z.array(z.string()).catch([]),
  status: z.enum(STATUSES).catch("approx"),
  reasons: z.array(z.string()).catch([]),
  best_known: z.number().nullish().catch(null),
});
export type GbenchTag = z.infer<typeof GbenchTag>;

/** A miss tag's kind: the prefix before the colon ("conversion: …" → conversion). */
export const MISS_KINDS = ["conversion", "engine", "solver"] as const;
export type MissKind = (typeof MISS_KINDS)[number] | "other";
export const missKind = (tag: string): MissKind => {
  const k = tag.split(":", 1)[0].trim();
  return (MISS_KINDS as readonly string[]).includes(k) ? (k as MissKind) : "other";
};
export const missText = (tag: string) => (missKind(tag) === "other" ? tag : tag.slice(tag.indexOf(":") + 1).trim());

/** The problem cannot be played on our rules (409); `reasons` say why. */
export class Unconvertible extends Error {
  constructor(public reasons: string[]) {
    super("not convertible");
  }
}

async function get<T>(schema: z.ZodType<T>, path: string): Promise<T> {
  const res = await fetch(`/api/exam/gbench${path}`, { cache: "no-cache" });
  const json = (res.headers.get("content-type") ?? "").includes("json");
  const data: unknown = json ? await res.json() : null;
  if (!res.ok) {
    const body = z.looseObject({ error: z.string().optional(), reasons: z.array(z.string()).optional() }).catch({}).parse(data);
    if (res.status === 409) throw new Unconvertible(body.reasons ?? []);
    throw new Error(body.error ?? `${res.status} ${res.statusText}`);
  }
  if (!json) throw new Error("gakumas-bench routes unavailable");
  return schema.parse(data);
}

const enc = encodeURIComponent;

export const gbenchApi = {
  sets: () => get(z.array(SetRow), ""),
  set: (set: string) => get(SetDetail, `/${enc(set)}`),
  /** The problem as a stage config for that slot's turn types; throws `Unconvertible` on a 409. */
  problem: (set: string, id: string, slot: number) => get(StageConfig, `/${enc(set)}/${enc(id)}?slot=${slot}`),
};
