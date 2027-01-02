import { z } from "zod";
import { WeeklyForecasts } from "./produceWeekly";
import { useFetched, type Load } from "@/lib/memories";
import {
  AccountGuardSummary,
  ProduceEvent,
  ProduceGuardEntry,
  ProducePlannedTap,
  ProduceRunList,
  ProduceRunSummary,
  ProduceRunTiming,
  ProduceStatWeights,
  ProduceStats,
} from "./produceSchemas";

export * from "./produceSchemas";

/**
 * Typed client for `GET /api/produce/runs` and `GET /api/produce/runs/{run_id}`
 * (`server/gk/gateway/produceweb.py`).
 */

const nullNum = z.number().nullish().catch(null);
const nullStr = z.string().nullish().catch(null);

export const ProduceSnapshot = z.looseObject({
  weekly_forecasts: WeeklyForecasts,
  run_id: z.string().catch(""),
  scenario: z.string().catch("初"),
  difficulty: z.string().catch("legend"),
  idol: z.string().catch(""),
  plan: z.string().catch(""),
  dry_run: z.boolean().catch(false),
  status: z.string().catch("unknown"),
  started_at: nullNum,
  updated_at: nullNum,
  week: z.number().catch(0),
  total_weeks: z.number().catch(18),
  midterm_week: z.number().catch(10),
  weeks_remaining: nullNum,
  weeks_to_exam: nullNum,
  stamina: nullNum,
  max_stamina: nullNum,
  p_points: nullNum,
  stats: ProduceStats.catch({ vo: 0, da: 0, vi: 0 }),
  deck: z.array(z.string()).catch([]),
  items: z.array(z.string()).catch([]),
  drinks: z.array(z.string()).catch([]),
  final_rank: nullStr,
  final_score: nullNum,
  history: z.array(ProduceEvent).catch([]),
  guard_audit: z.array(ProduceGuardEntry).catch([]),
  guard_block: ProduceGuardEntry.nullish().catch(null),
});
export type ProduceSnapshot = z.infer<typeof ProduceSnapshot>;

export const ProduceRunDetail = z.looseObject({
  run_id: z.string(),
  summary: ProduceRunSummary,
  snapshot: ProduceSnapshot,
  events: z.array(ProduceEvent).catch([]),
  timing: ProduceRunTiming.nullish().catch(null),
  account_guard_summary: AccountGuardSummary.nullish().catch(null),
});
export type ProduceRunDetail = z.infer<typeof ProduceRunDetail>;

/** Live produce telemetry from the `produce` bus topic and `GET /api/produce/live`. */
export const ProduceLive = z.looseObject({
  weekly_forecasts: WeeklyForecasts,
  active: z.boolean().catch(false),
  updated: nullNum,
  run_id: nullStr,
  status: z.string().catch("idle"),
  dry_run: z.boolean().catch(false),
  scenario: z.string().catch("初"),
  difficulty: z.string().catch("legend"),
  idol: z.string().catch(""),
  plan: z.string().catch(""),
  specialty: z.string().catch(""),
  week: z.number().catch(0),
  total_weeks: z.number().catch(18),
  midterm_week: z.number().catch(10),
  weeks_remaining: nullNum,
  weeks_to_exam: nullNum,
  stats: ProduceStats.catch({ vo: 0, da: 0, vi: 0 }),
  stat_weights: ProduceStatWeights.catch({ vo: 1, da: 1, vi: 1 }),
  stamina: nullNum,
  max_stamina: nullNum,
  p_points: nullNum,
  deck: z.array(z.string()).catch([]),
  items: z.array(z.string()).catch([]),
  drinks: z.array(z.string()).catch([]),
  guard_blocks: z.number().catch(0),
  guard_block: ProduceGuardEntry.nullish().catch(null),
  in_battle: z.boolean().catch(false),
  screen: nullStr,
  step: z.number().catch(0),
  recommendation: z.record(z.string(), z.unknown()).nullish().catch(null),
  planned_tap: ProducePlannedTap.nullish().catch(null),
  terminal: z.record(z.string(), z.unknown()).nullish().catch(null),
  recent_steps: z.array(ProduceEvent).catch([]),
  final_rank: nullStr,
  final_score: nullNum,
});
export type ProduceLive = z.infer<typeof ProduceLive>;

export function useProduceRuns(tick = 0): Load<ProduceRunList> {
  return useFetched("/api/produce/runs", ProduceRunList, tick, true);
}

export function useProduceRunDetail(runId: string | null, tick = 0): Load<ProduceRunDetail> {
  const url = runId ? `/api/produce/runs/${encodeURIComponent(runId)}` : null;
  return useFetched(url, ProduceRunDetail, tick, true);
}
