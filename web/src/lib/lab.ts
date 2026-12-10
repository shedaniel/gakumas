import { z } from "zod";
import { SetRow } from "@/lib/gbench";
import { useFetched, type Load } from "@/lib/memories";

/**
 * Typed client for `GET /api/lab/summary` (`server/gk/gateway/labweb.py`):
 * master pin & 35 constants check, rule DB coverage, gakumas-bench set scorecards, and trace fidelity stats.
 */

const nullNum = z.number().nullish().catch(null);
const nullStr = z.string().nullish().catch(null);

export const ConstantStatus = z.enum(["ok", "known", "diff"]).catch("diff");
export type ConstantStatus = z.infer<typeof ConstantStatus>;

export const MasterConstant = z.looseObject({
  name: z.string(),
  code: z.unknown(),
  master: z.unknown(),
  field: z.string().catch(""),
  ok: z.boolean().catch(false),
  known: z.string().catch(""),
  note: z.string().catch(""),
  status: ConstantStatus,
});
export type MasterConstant = z.infer<typeof MasterConstant>;

export const LabMaster = z.looseObject({
  pin: z.looseObject({
    repo: nullStr,
    commit: nullStr,
    date: nullStr,
    note: nullStr,
  }),
  loaded: z.boolean().catch(false),
  extract_commit: nullStr,
  stale: nullStr,
  counts: z.looseObject({
    total: z.number().catch(0),
    ok: z.number().catch(0),
    known: z.number().catch(0),
    diff: z.number().catch(0),
  }),
  constants: z.array(MasterConstant).catch([]),
});
export type LabMaster = z.infer<typeof LabMaster>;

export const PartialCard = z.looseObject({
  name: z.string(),
  plan: z.string().catch(""),
  rarity: z.string().catch(""),
  type: z.string().catch(""),
  source_text: z.array(z.string()).catch([]),
});
export type PartialCard = z.infer<typeof PartialCard>;

export const PartialItem = z.looseObject({
  name: z.string(),
  source_text: z.array(z.string()).catch([]),
});
export type PartialItem = z.infer<typeof PartialItem>;

export const LabRules = z.looseObject({
  cards: z.looseObject({
    available: z.boolean().catch(false),
    total: z.number().catch(0),
    ok: z.number().catch(0),
    partial: z.number().catch(0),
    override: z.number().catch(0),
    overrides: z.array(z.string()).catch([]),
    partials: z.array(PartialCard).catch([]),
  }),
  items: z.looseObject({
    available: z.boolean().catch(false),
    total: z.number().catch(0),
    ok: z.number().catch(0),
    partial: z.number().catch(0),
    partials: z.array(PartialItem).catch([]),
  }),
});
export type LabRules = z.infer<typeof LabRules>;

export const LabGbench = z.looseObject({
  has_results: z.boolean().catch(false),
  sets: z.array(SetRow).catch([]),
});
export type LabGbench = z.infer<typeof LabGbench>;

export const LabTraceRow = z.looseObject({
  name: z.string(),
  idol: z.string().catch(""),
  stage: nullNum,
  started: z.number().catch(0),
  complete: z.boolean().catch(false),
  turns: z.number().catch(0),
  rows: z.number().catch(0),
  score: nullNum,
  rank: nullNum,
  result: nullStr,
  last_hud: nullNum,
  last_mirror: nullNum,
  hud_diff: nullNum,
  misplays: z.number().catch(0),
  missed: z.number().catch(0),
});
export type LabTraceRow = z.infer<typeof LabTraceRow>;

export const LabTraces = z.looseObject({
  total: z.number().catch(0),
  complete: z.number().catch(0),
  with_final: z.number().catch(0),
  passed: z.number().catch(0),
  resumes: z.number().catch(0),
  misplays: z.number().catch(0),
  missed_taps: z.number().catch(0),
  fidelity: z.looseObject({
    compared: z.number().catch(0),
    exact: z.number().catch(0),
    within_1pct: z.number().catch(0),
    within_5pct: z.number().catch(0),
    median_abs_err: nullNum,
    median_rel_err: nullNum,
  }),
  recent: z.array(LabTraceRow).catch([]),
});
export type LabTraces = z.infer<typeof LabTraces>;

export const LabSummary = z.looseObject({
  master: LabMaster,
  rules: LabRules,
  gbench: LabGbench,
  traces: LabTraces,
});
export type LabSummary = z.infer<typeof LabSummary>;

export function useLabSummary(tick = 0): Load<LabSummary> {
  return useFetched("/api/lab/summary", LabSummary, tick);
}

export async function fetchLabSummary(): Promise<LabSummary> {
  const res = await fetch("/api/lab/summary", { cache: "no-cache" });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return LabSummary.parse(await res.json());
}
