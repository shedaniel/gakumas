import { z } from "zod";

/**
 * Pure Zod schemas and formatting helpers for `/api/produce/*` payloads
 * (`server/gk/gateway/produceweb.py`), kept free of React/DOM imports for Node unit tests.
 */

const nullNum = z.number().nullish().catch(null);
const nullStr = z.string().nullish().catch(null);
const numPair = z.tuple([z.number(), z.number()]).nullish().catch(null);

export const ProduceStats = z.looseObject({
  vo: z.number().catch(0),
  da: z.number().catch(0),
  vi: z.number().catch(0),
});
export type ProduceStats = z.infer<typeof ProduceStats>;

export const ProduceRunSummary = z.looseObject({
  run_id: z.string(),
  started: nullNum,
  updated: nullNum,
  status: z.string().catch("unknown"),
  scenario: z.string().catch("初"),
  difficulty: z.string().catch("legend"),
  idol: z.string().catch(""),
  plan: z.string().catch(""),
  dry_run: z.boolean().catch(false),
  week: z.number().catch(0),
  max_weeks: z.number().catch(18),
  stats: ProduceStats.catch({ vo: 0, da: 0, vi: 0 }),
  stamina: nullNum,
  max_stamina: nullNum,
  p_points: nullNum,
  deck_size: z.number().catch(0),
  drinks: z.array(z.string()).catch([]),
  guard_blocks: z.number().catch(0),
  steps_count: z.number().catch(0),
  final_rank: nullStr,
  final_score: nullNum,
  segments: z.number().catch(1),
  campaign_origin: nullStr,
  ag_mode: nullStr,
  ag_checks: z.number().catch(0),
  ag_denies: z.number().catch(0),
  ag_deny_counts: z.record(z.string(), z.number()).catch({}),
  idol_pb_score: nullNum,
  idol_pb_rank: nullStr,
  idol_pb_run_id: nullStr,
  pb_delta: nullNum,
  is_pb: z.boolean().catch(false),
});
export type ProduceRunSummary = z.infer<typeof ProduceRunSummary>;

export const ProduceRunList = z.array(ProduceRunSummary);
export type ProduceRunList = z.infer<typeof ProduceRunList>;

export const ProducePlannedTap = z.looseObject({
  label: z.string().catch(""),
  point: z.array(z.number()).catch([]),
  reason: z.string().catch(""),
});
export type ProducePlannedTap = z.infer<typeof ProducePlannedTap>;

export const AccountGuardDanger = z.looseObject({
  dangerous: z.boolean().nullish().catch(null),
  categories: z.array(z.string()).catch([]),
  matches: z.array(z.unknown()).catch([]),
  in_consult_shop: z.boolean().nullish().catch(null),
  screen_summary: nullStr,
});
export type AccountGuardDanger = z.infer<typeof AccountGuardDanger>;

export const AccountGuardReport = z.looseObject({
  mode: nullStr,
  lease: nullStr,
  capability: z.union([z.string(), z.looseObject({ kind: nullStr })]).nullish().catch(null),
  allowed: z.boolean().nullish().catch(null),
  deny: nullStr,
  reason: nullStr,
  danger: AccountGuardDanger.nullish().catch(null),
});
export type AccountGuardReport = z.infer<typeof AccountGuardReport>;

export const ProduceGuardEntry = z.looseObject({
  ts: nullNum,
  decision: nullStr,
  event: nullStr,
  category: nullStr,
  matched_text: nullStr,
  reason: nullStr,
  block_reason: nullStr,
  label: nullStr,
  tap_reason: nullStr,
  in_consult_shop: z.boolean().nullish().catch(null),
  screen_summary: nullStr,
  account_guard: AccountGuardReport.nullish().catch(null),
});
export type ProduceGuardEntry = z.infer<typeof ProduceGuardEntry>;

export const FinalRetryScenario = z.looseObject({
  turns: nullStr,
  opponents: nullStr,
  expected_evaluation: nullNum,
  delta: nullNum,
  se: nullNum,
  lower_gain: nullNum,
  improve_probability: nullNum,
  worse_probability: nullNum,
  pass_probability: nullNum,
  ss_plus_probability: nullNum,
  sss_probability: nullNum,
  mean_score: nullNum,
  best_expected: nullNum,
  last_expected: nullNum,
});
export type FinalRetryScenario = z.infer<typeof FinalRetryScenario>;

export const FinalRetryForecast = z.looseObject({
  retry: z.boolean().nullish().catch(null),
  current_evaluation: nullNum,
  current_score_bound: nullNum,
  expected_evaluation: nullNum,
  delta: nullNum,
  se: nullNum,
  lower_gain: nullNum,
  improve_probability: nullNum,
  deals: nullNum,
  rollouts_per_move: nullNum,
  midterm_included: z.boolean().nullish().catch(null),
  score_is_bound: z.boolean().nullish().catch(null),
  semantics: nullStr,
  reason: nullStr,
  ss_plus_range: numPair,
  sss_range: numPair,
  worse_range: numPair,
  scenarios: z.array(FinalRetryScenario).catch([]),
});
export type FinalRetryForecast = z.infer<typeof FinalRetryForecast>;

export const FinalRetryObserved = z.looseObject({
  score: nullNum,
  rank: nullNum,
  rivals: z.array(z.number()).catch([]),
  semantics: nullStr,
  pre_final_stats: z.array(z.number()).catch([]),
  midterm_score: nullNum,
  midterm_rank: nullNum,
  rival_mult: nullNum,
});
export type FinalRetryObserved = z.infer<typeof FinalRetryObserved>;

export const FinalRetryPayment = z.looseObject({
  currency: nullStr,
  amount: nullNum,
  display: nullStr,
  balance: nullNum,
});
export type FinalRetryPayment = z.infer<typeof FinalRetryPayment>;

export const FinalRetry = z.looseObject({
  payment: FinalRetryPayment.nullish().catch(null),
  forecast: FinalRetryForecast.nullish().catch(null),
  observed: FinalRetryObserved.nullish().catch(null),
  summary: nullStr,
});
export type FinalRetry = z.infer<typeof FinalRetry>;

export const ProduceEvent = z.looseObject({
  ts: nullNum,
  step: nullNum,
  event: nullStr,
  wait_kind: nullStr,
  error: nullStr,
  screen: nullStr,
  week: nullNum,
  stamina: nullNum,
  max_stamina: nullNum,
  p_points: nullNum,
  stats: ProduceStats.nullish().catch(null),
  dry_run: z.boolean().nullish().catch(null),
  recommendation: z.record(z.string(), z.unknown()).nullish().catch(null),
  planned_tap: ProducePlannedTap.nullish().catch(null),
  terminal: z.record(z.string(), z.unknown()).nullish().catch(null),
  final_retry: FinalRetry.nullish().catch(null),
  category: nullStr,
  matched_text: nullStr,
  reason: nullStr,
  label: nullStr,
  tap_reason: nullStr,
});
export type ProduceEvent = z.infer<typeof ProduceEvent>;

export const ProduceRunTiming = z.looseObject({
  segments: z.number().catch(1),
  campaign_origin: nullStr,
  active_s: z.number().catch(0),
  irl_s: z.number().catch(0),
  active_pct: z.number().catch(0),
  battle_s: z.number().catch(0),
  think_s: z.number().catch(0),
  setup_s: z.number().catch(0),
  wait_s: z.number().catch(0),
  scene_s: z.number().catch(0),
  mem_s: z.number().catch(0),
});
export type ProduceRunTiming = z.infer<typeof ProduceRunTiming>;

export const AccountGuardSummary = z.looseObject({
  mode: nullStr,
  checks: z.number().catch(0),
  denies: z.number().catch(0),
  deny_counts: z.record(z.string(), z.number()).catch({}),
  segment_checks: nullNum,
  segment_denies: nullNum,
  segment_deny_counts: z.record(z.string(), z.number()).nullish().catch(null),
  segments: nullNum,
});
export type AccountGuardSummary = z.infer<typeof AccountGuardSummary>;

export const ProduceStatWeights = z.looseObject({
  vo: z.number().catch(1),
  da: z.number().catch(1),
  vi: z.number().catch(1),
});
export type ProduceStatWeights = z.infer<typeof ProduceStatWeights>;

export function accountGuardCapabilityKind(
  capability: AccountGuardReport["capability"] | null | undefined,
): string | null {
  if (!capability) return null;
  if (typeof capability === "string") return capability.trim() || null;
  return capability.kind?.trim() || null;
}

export function formatDenyCounts(counts: Record<string, number> | null | undefined): string {
  if (!counts) return "";
  return Object.entries(counts)
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([k, n]) => `${k} ×${n}`)
    .join(", ");
}
