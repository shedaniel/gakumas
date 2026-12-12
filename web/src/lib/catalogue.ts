import { useEffect, useState } from "react";
import { Zukan, type Rarity, type ZukanEntry } from "@/lib/proto";
import { loadRuleDb, type RuleDb } from "@/lib/rules";

/** Thin edge under a tile's icon and the swatch in the detail panel. */
export const RARITY_EDGE: Record<Rarity, string> = {
  N: "bg-rarity-n",
  R: "bg-rarity-r",
  SR: "bg-rarity-sr",
  SSR: "bg-linear-to-r from-rarity-ssr to-rarity-ssr-2",
  legend: "bg-rarity-legend",
  trouble: "bg-rarity-trouble",
};

/** The compiled rule DB, once loaded; null before (or when the exam routes are missing). */
export function useRuleDb(): RuleDb | null {
  const [db, setDb] = useState<RuleDb | null>(null);
  useEffect(() => {
    let live = true;
    void loadRuleDb().then((d) => live && setDb(d));
    return () => {
      live = false;
    };
  }, []);
  return db;
}

export type ZukanIndex = {
  cards: Map<number, ZukanEntry>;
  items: Map<number, ZukanEntry>;
  byName: Map<string, ZukanEntry>;
  itemNames: Map<string, ZukanEntry>;
  drinkNames: Map<string, ZukanEntry>;
  v: string;
};

let zukanIndex: Promise<ZukanIndex | null> | null = null;

/** The P図鑑 catalogue indexed by id (cards, items) and kind-specific name, fetched once per page. null without a scrape. */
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
          itemNames: new Map(z.kinds.item.map(e => [e.name, e])),
          drinkNames: new Map(z.kinds.drink.map(e => [e.name, e])),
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
