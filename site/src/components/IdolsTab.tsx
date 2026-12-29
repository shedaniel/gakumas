import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import {
  PLAN_META,
  deltaToneClass,
  fmtEval,
  fmtSignedDelta,
  planBadgeClass,
} from "../lib/format.ts";
import type { IdolsDoc, PlanCode } from "../lib/types.ts";

interface IdolsTabProps {
  doc: IdolsDoc;
}

const PLAN_FILTERS: Array<{ code: "all" | PlanCode; label: string }> = [
  { code: "all", label: "All Plans" },
  { code: "sense", label: PLAN_META.sense.jp },
  { code: "logic", label: PLAN_META.logic.jp },
  { code: "anomaly", label: PLAN_META.anomaly.jp },
];

export function IdolsTab({ doc }: IdolsTabProps) {
  const [planFilter, setPlanFilter] = useState<"all" | PlanCode>("all");
  const [rarityFilter, setRarityFilter] = useState<"all" | "SSR" | "SR" | "R">("all");
  const [query, setQuery] = useState("");

  const idols = useMemo(() => {
    const q = query.trim().toLowerCase();
    return doc.idols.filter((idol) => {
      if (planFilter !== "all" && idol.plan_code !== planFilter) return false;
      if (rarityFilter !== "all" && idol.rarity !== rarityFilter) return false;
      if (q) {
        if (
          !idol.full_name.toLowerCase().includes(q) &&
          !idol.character_name.toLowerCase().includes(q) &&
          !idol.card_name.toLowerCase().includes(q) &&
          !idol.id.toLowerCase().includes(q) &&
          !idol.specialty.toLowerCase().includes(q)
        ) {
          return false;
        }
      }
      return true;
    });
  }, [doc.idols, planFilter, rarityFilter, query]);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          {PLAN_FILTERS.map((f) => (
            <button
              key={f.code}
              type="button"
              onClick={() => setPlanFilter(f.code)}
              className={`px-3 py-1.5 rounded-lg border text-xs font-medium transition cursor-pointer ${
                planFilter === f.code
                  ? "bg-sky-500/20 text-sky-200 border-sky-400/50"
                  : "bg-slate-900/70 text-slate-400 border-slate-800 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              {f.label}
            </button>
          ))}

          <select
            value={rarityFilter}
            onChange={(e) => setRarityFilter(e.target.value as "all" | "SSR" | "SR" | "R")}
            className="rounded-lg border border-slate-800 bg-slate-900/80 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="all">All Rarities</option>
            <option value="SSR">SSR</option>
            <option value="SR">SR</option>
            <option value="R">R</option>
          </select>
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search idol, card, specialty..."
            className="w-full rounded-lg border border-slate-800 bg-slate-900/80 py-1.5 pl-9 pr-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
      </div>

      <div className="text-xs text-slate-400">
        Showing <span className="font-semibold text-slate-200">{idols.length}</span> of{" "}
        {doc.count} modeled P-Idols.
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {idols.length === 0 ? (
          <div className="col-span-full rounded-xl border border-slate-800 bg-slate-900/40 p-8 text-center text-slate-500">
            No idols match the current filter.
          </div>
        ) : (
          idols.map((idol) => {
            const gVo = (idol.growth_rate_permil.vo ?? 0) / 10;
            const gDa = (idol.growth_rate_permil.da ?? 0) / 10;
            const gVi = (idol.growth_rate_permil.vi ?? 0) / 10;
            return (
              <div
                key={idol.id}
                className="rounded-xl border border-slate-800/80 bg-slate-900/50 p-4 space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-semibold text-slate-100">{idol.full_name}</div>
                    <div className="text-xs text-slate-500 font-mono">
                      {idol.id} · {idol.rarity} · HP {idol.stamina}
                    </div>
                  </div>
                  <div className="flex flex-wrap justify-end gap-1.5">
                    <span
                      className={`rounded border px-2 py-0.5 text-xs ${planBadgeClass(
                        idol.plan_code
                      )}`}
                    >
                      {idol.plan}
                    </span>
                    {idol.specialty && (
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-xs text-slate-300">
                        {idol.specialty}
                      </span>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-2 rounded-lg bg-slate-950/60 p-2.5 text-xs tabular-nums">
                  <div>
                    <span className="text-rose-400 font-semibold">Vo</span>{" "}
                    <span className="text-slate-200">{idol.base_stats.vo ?? 0}</span>
                    <div className="text-[11px] text-slate-400">+{gVo.toFixed(1)}%</div>
                  </div>
                  <div>
                    <span className="text-sky-400 font-semibold">Da</span>{" "}
                    <span className="text-slate-200">{idol.base_stats.da ?? 0}</span>
                    <div className="text-[11px] text-slate-400">+{gDa.toFixed(1)}%</div>
                  </div>
                  <div>
                    <span className="text-amber-400 font-semibold">Vi</span>{" "}
                    <span className="text-slate-200">{idol.base_stats.vi ?? 0}</span>
                    <div className="text-[11px] text-slate-400">+{gVi.toFixed(1)}%</div>
                  </div>
                </div>

                {(idol.signature_card_name || idol.signature_item_name) && (
                  <div className="text-xs text-slate-400 space-y-0.5">
                    {idol.signature_card_name && (
                      <div>
                        Signature Card:{" "}
                        <span className="text-slate-200">{idol.signature_card_name}</span>
                      </div>
                    )}
                    {idol.signature_item_name && (
                      <div>
                        Signature Item:{" "}
                        <span className="text-slate-200">{idol.signature_item_name}</span>
                      </div>
                    )}
                  </div>
                )}

                {idol.best_rentals.length > 0 && (
                  <div className="border-t border-slate-800/80 pt-2.5">
                    <div className="text-[11px] uppercase tracking-wider text-slate-400 mb-1.5">
                      Top Rental Priorities ({idol.plan})
                    </div>
                    <div className="space-y-1">
                      {idol.best_rentals.slice(0, 3).map((r, i) => (
                        <div
                          key={r.id}
                          className="flex items-center justify-between gap-2 text-xs tabular-nums"
                        >
                          <span className="truncate text-slate-300">
                            <span className="text-slate-500 mr-1.5">{i + 1}.</span>
                            {r.name}
                          </span>
                          <span className={`shrink-0 font-medium ${deltaToneClass(r.delta_eval)}`}>
                            {fmtSignedDelta(r.delta_eval)}{" "}
                            <span className="text-slate-500 font-normal">
                              ± {fmtEval(r.delta_se)}
                            </span>
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
