import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { Zukan, type ZukanEntry } from "@/lib/proto";

/**
 * Client for the memory routes (`/api/memories*`, `server/gk/gateway/memweb.py`; docs/architecture.md, Console):
 * the アイドルへの道 memory catalogues the picker scraper wrote and the set ranker's cached results.
 * Parsed leniently: unknown fields pass through, a missing field reads as null.
 */

const num = z.number().nullish().catch(null);
const str = z.string().nullish().catch(null);

export const IdolRow = z.looseObject({
  idol: z.string(),
  file: z.string(),
  memories: z.number().catch(0),
  groups: z.array(z.looseObject({ p_idol: str, plan: str })).catch([]),
  scraped: num,
  stage: num,
  mtime: num,
  ranked_stages: z.array(z.number()).catch([]),
});
export type IdolRow = z.infer<typeof IdolRow>;

export const MemCard = z.looseObject({
  name: z.string().catch(""),
  upgraded: z.boolean().nullish().catch(null),
  id: num,
  score: num,
  restricted: z.boolean().nullish().catch(null),
  runner_up: z.tuple([z.string(), z.number()]).nullish().catch(null),
  custom: z.array(z.string()).nullish().catch(null),
});
export type MemCard = z.infer<typeof MemCard>;

const Stats = z.looseObject({
  vo: num,
  da: num,
  vi: num,
  vo_pct: num,
  da_pct: num,
  vi_pct: num,
  stamina: num,
});

export const Memory = z.looseObject({
  key: z.string(),
  group: z.string().catch(""),
  plan: z.string().catch(""),
  power: num,
  thumb: str,
  preview: str,
  cards: z.array(MemCard).catch([]),
  items: z.array(MemCard).catch([]),
  as_main: Stats.nullish().catch(null),
  as_sub: Stats.extend({
    ref_main: str,
    duplicate: z.array(z.number()).nullish().catch(null),
    restricted: z.array(z.number()).nullish().catch(null),
  })
    .nullish()
    .catch(null),
});
export type Memory = z.infer<typeof Memory>;

export const Catalogue = z.looseObject({
  idol: z.string(),
  scraped: num,
  stage: num,
  mtime: num,
  groups: z.array(z.looseObject({ p_idol: z.string().catch(""), plan: z.string().catch(""), card: str, item: str })).catch([]),
  memories: z.array(Memory).catch([]),
  subs_by_stage: z.record(z.string(), z.number()).nullish().catch(null),
  basics: z.record(z.string(), z.array(z.string())).nullish().catch(null),
});
export type Catalogue = z.infer<typeof Catalogue>;

export const Dist = z.looseObject({ n: num, mean: num, p10: num, p50: num, p90: num, p_target: num });
export type Dist = z.infer<typeof Dist>;

const vdv = z.looseObject({ vo: num, da: num, vi: num });

export const SetRow = z.looseObject({
  key: z.string(),
  main: z.string().catch(""),
  subs: z.array(z.string()).catch([]),
  plan: str,
  power: z.array(z.number().nullable()).nullish().catch(null),
  deck: z.array(z.string()).nullish().catch(null),
  mults: vdv.nullish().catch(null),
  stats: vdv.nullish().catch(null),
  stamina: num,
  pct_source: z.record(z.string(), z.string()).nullish().catch(null),
  pct_beyond: z.record(z.string(), z.number()).nullish().catch(null),
  pct_unresolved: z.boolean().nullish().catch(null),
  pct_other_stage: z.boolean().catch(false),
  greedy: Dist.nullish().catch(null),
  greedy_held_out: Dist.nullish().catch(null),
  race: Dist.nullish().catch(null),
  notes: z.array(z.string()).nullish().catch(null),
  rank: num,
  deck_vs_baseline: z.looseObject({ in: z.array(z.string()).catch([]), out: z.array(z.string()).catch([]) }).nullish().catch(null),
});
export type SetRow = z.infer<typeof SetRow>;

const Read = z.looseObject({ vo_pct: num, da_pct: num, vi_pct: num, stamina: num });
export type Read = z.infer<typeof Read>;

export const StageRanking = z.looseObject({
  stage: z.number(),
  mtime: num,
  current: z.boolean().catch(false),
  older: z.array(z.number()).catch([]),
  error: str,
  meta: z
    .looseObject({
      max_score: z.boolean().nullish().catch(null),
      target: num,
      subs: num,
      solver: str,
      total_sets: num,
      pct_read_stage: num,
      stability: z
        .looseObject({
          mode: str,
          sets: num,
          fraction_played: num,
          local_search_converged: z.boolean().nullish().catch(null),
          top_resolved: z.boolean().nullish().catch(null),
          top_from: str,
          race_z: num,
          held_out_greedy_z: num,
        })
        .nullish()
        .catch(null),
      warnings: z.array(z.string()).nullish().catch(null),
    })
    .nullish()
    .catch(null),
  baseline: SetRow.nullish().catch(null),
  finalists: z.array(z.string()).catch([]),
  sets: z.array(SetRow).catch([]),
  rerank: z.looseObject({ sets: z.array(SetRow).catch([]) }).nullish().catch(null),
  measured: z.record(z.string(), Read).nullish().catch(null),
  chosen: z.looseObject({ order: z.array(z.string()).catch([]), baseline: str, at: num }).nullish().catch(null),
});
export type StageRanking = z.infer<typeof StageRanking>;

export const Rankings = z.looseObject({
  idol: z.string(),
  catalogue_mtime: num,
  stages: z.array(StageRanking).catch([]),
});
export type Rankings = z.infer<typeof Rankings>;

export type Load<T> = { state: "loading" } | { state: "none" } | { state: "error" } | { state: "ok"; data: T };

/** GET `url` and parse it with `schema`; 404 is "none". A new `url` refetches, and so does a new `tick`. */
export function useFetched<T>(url: string | null, schema: z.ZodType<T>, tick = 0, keepOnRefresh = false): Load<T> {
  const previousUrl = useRef<string | null>(null);
  const [load, setLoad] = useState<Load<T>>({ state: "loading" });
  useEffect(() => {
    const refreshing = keepOnRefresh && previousUrl.current === url;
    previousUrl.current = url;
    if (!url) return setLoad({ state: "none" });
    let live = true;
    if (!refreshing) setLoad({ state: "loading" });
    fetch(url, { cache: "no-cache" })
      .then(async (r) => {
        if (!live) return;
        if (r.status === 404) return setLoad({ state: "none" });
        if (!r.ok) return setLoad({ state: "error" });
        const d = schema.parse(await r.json());
        if (live) setLoad({ state: "ok", data: d });
      })
      .catch(() => live && setLoad({ state: "error" }));
    return () => {
      live = false;
    };
  }, [url, schema, tick, keepOnRefresh]);
  return load;
}

export const IdolList = z.array(IdolRow);

export const idolUrl = (idol: string) => `/api/memories/${encodeURIComponent(idol)}`;
/** A catalogue path under road/ (`memories/<idol>/<key>.png`) as a URL; `#` and `?` in keys are escaped. */
export const imageUrl = (rel: string, v?: number | null) =>
  `/road/${rel.split("/").map(encodeURIComponent).join("/")}${v ? `?v=${v}` : ""}`;

export type ZukanIndex = { cards: Map<number, ZukanEntry>; items: Map<number, ZukanEntry>; byName: Map<string, ZukanEntry>; v: string };

let zukanIndex: Promise<ZukanIndex | null> | null = null;

/** The P図鑑 catalogue indexed by id (cards, items) and card name, fetched once per page. null without a scrape. */
export function useZukanIndex(): ZukanIndex | null {
  const [idx, setIdx] = useState<ZukanIndex | null>(null);
  useEffect(() => {
    zukanIndex ??= fetch("/api/zukan", { cache: "no-cache" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (!d) return null;
        const z = Zukan.parse(d);
        const byName = new Map<string, ZukanEntry>();
        for (const e of z.kinds.card) if (!byName.has(e.name)) byName.set(e.name, e);
        return {
          cards: new Map(z.kinds.card.map((e) => [e.id, e])),
          items: new Map(z.kinds.item.map((e) => [e.id, e])),
          byName,
          v: `?v=${z.updated}`,
        };
      })
      .catch(() => {
        zukanIndex = null;
        return null;
      });
    let live = true;
    void zukanIndex.then((x) => live && setIdx(x));
    return () => {
      live = false;
    };
  }, []);
  return idx;
}

/** `Main + Sub + …` → [Main, Sub, …]. */
export const splitKey = (key: string) => key.split(" + ").map((s) => s.trim()).filter(Boolean);

/** The set's estimate the live run orders by: race where it ran, else greedy. */
export const estimate = (r: SetRow) => (r.race?.mean != null ? r.race : r.greedy) ?? null;
