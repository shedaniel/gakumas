import { z } from "zod";
import { useFetched, type Load } from "@/lib/memories";

/**
 * Typed client for `GET /api/road/overview` (`server/gk/gateway/roadweb.py`):
 * aggregated アイドルへの道 progress across all idols and stages 1–27.
 */

const nullNum = z.number().nullish().catch(null);
const nullStr = z.string().nullish().catch(null);

export const PassStatus = z.enum(["rank1", "pass", "cleared", "fail", "unplayed"]).catch("unplayed");
export type PassStatus = z.infer<typeof PassStatus>;

export const RoadTraceRef = z.looseObject({
  name: z.string(),
  started: z.number().catch(0),
  score: nullNum,
  rank: nullNum,
  result: nullStr,
  complete: z.boolean().catch(false),
  turns: z.number().catch(0),
  rows: z.number().catch(0),
  memset: nullStr,
  last_hud: nullNum,
  last_mirror: nullNum,
});
export type RoadTraceRef = z.infer<typeof RoadTraceRef>;

export const RoadDealRecord = z.looseObject({
  key: z.string(),
  memset: nullStr,
  tries: z.number().catch(0),
  order_known: z.number().catch(0),
  deck_size: z.number().catch(0),
  best_score: nullNum,
  best_rank: nullNum,
  best_result: nullStr,
  latest_trace: nullStr,
});
export type RoadDealRecord = z.infer<typeof RoadDealRecord>;

export const RoadDealSummary = z.looseObject({
  count: z.number().catch(0),
  tries: z.number().catch(0),
  best_score: nullNum,
  best_rank: nullNum,
  records: z.array(RoadDealRecord).catch([]),
});
export type RoadDealSummary = z.infer<typeof RoadDealSummary>;

export const RoadMults = z.looseObject({
  vo: nullNum,
  da: nullNum,
  vi: nullNum,
});
export type RoadMults = z.infer<typeof RoadMults>;

export const RoadStageCell = z.looseObject({
  stage: z.number(),
  max_score: z.boolean().catch(false),
  cleared: z.boolean().catch(false),
  pass_status: PassStatus,
  best_score: nullNum,
  best_rank: nullNum,
  target_rank1: nullNum,
  target_rank3: nullNum,
  pass_rank: nullNum,
  tries: z.number().catch(0),
  has_stage_config: z.boolean().catch(false),
  has_ranking: z.boolean().catch(false),
  turns: nullNum,
  mults: RoadMults.nullish().catch(null),
  latest_trace: nullStr,
  recent_traces: z.array(RoadTraceRef).catch([]),
  deals: RoadDealSummary.nullish().catch(null),
});
export type RoadStageCell = z.infer<typeof RoadStageCell>;

export const RoadIdol = z.looseObject({
  idol: z.string(),
  locked: z.boolean().catch(false),
  cleared: nullNum,
  scout_cleared: nullNum,
  best_stage: nullNum,
  stars: nullNum,
  max_stars: z.number().catch(81),
  schedule: nullStr,
  recommended: nullStr,
  memory_count: z.number().catch(0),
  memory_file: nullStr,
  memory_scraped: nullNum,
  ranked_stages: z.array(z.number()).catch([]),
  traces_count: z.number().catch(0),
  latest_trace: nullStr,
  stages: z.array(RoadStageCell).catch([]),
});
export type RoadIdol = z.infer<typeof RoadIdol>;

export const RoadCurrent = z.looseObject({
  idol: nullStr,
  stage: nullNum,
  trace: nullStr,
  t: nullNum,
});
export type RoadCurrent = z.infer<typeof RoadCurrent>;

export const RoadOverview = z.looseObject({
  stages: z.number().catch(27),
  max_score_stages: z.array(z.number()).catch([24]),
  scout_read: nullNum,
  current: RoadCurrent.nullish().catch(null),
  master_commit: nullStr,
  totals: z.looseObject({
    idols: z.number().catch(0),
    unlocked: z.number().catch(0),
    stars: z.number().catch(0),
    max_stars: z.number().catch(0),
    traces: z.number().catch(0),
    deals: z.number().catch(0),
  }),
  idols: z.array(RoadIdol).catch([]),
});
export type RoadOverview = z.infer<typeof RoadOverview>;

export function useRoadOverview(tick = 0): Load<RoadOverview> {
  return useFetched("/api/road/overview", RoadOverview, tick);
}

export async function fetchRoadOverview(): Promise<RoadOverview> {
  const res = await fetch("/api/road/overview", { cache: "no-cache" });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return RoadOverview.parse(await res.json());
}
