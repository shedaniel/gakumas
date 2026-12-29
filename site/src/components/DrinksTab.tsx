import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import {
  PLAN_META,
  deltaToneClass,
  fmtEval,
  fmtPct,
  fmtSignedDelta,
  planBadgeClass,
} from "../lib/format.ts";
import type { DrinkEntry, DrinkPlanSimStats, DrinksDoc, PlanCode } from "../lib/types.ts";

interface DrinksTabProps {
  doc: DrinksDoc;
}

const PLAN_TABS: PlanCode[] = ["sense", "logic", "anomaly"];

function drinkStatsForPlan(drink: DrinkEntry, plan: PlanCode): DrinkPlanSimStats | null {
  return drink.sim[plan] ?? null;
}

export function DrinksTab({ doc }: DrinksTabProps) {
  const [plan, setPlan] = useState<PlanCode>("sense");
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState<"delta" | "obs" | "mean">("delta");

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return doc.drinks
      .filter((d) => {
        if (d.plan_code !== plan && d.plan_code !== "free") return false;
        if (q) {
          const lineHit = d.lines.some((l) => l.toLowerCase().includes(q));
          if (
            !d.name.toLowerCase().includes(q) &&
            !d.id.toLowerCase().includes(q) &&
            !lineHit
          ) {
            return false;
          }
        }
        return true;
      })
      .sort((a, b) => {
        const sa = drinkStatsForPlan(a, plan);
        const sb = drinkStatsForPlan(b, plan);
        if (sortBy === "obs") {
          return (sb?.observation_rate ?? -1) - (sa?.observation_rate ?? -1);
        }
        if (sortBy === "mean") {
          return (sb?.mean_eval_when_held ?? -1) - (sa?.mean_eval_when_held ?? -1);
        }
        const da = sa?.delta_vs_plan_mean ?? Number.NEGATIVE_INFINITY;
        const db = sb?.delta_vs_plan_mean ?? Number.NEGATIVE_INFINITY;
        if (da !== db) return db - da;
        return (sb?.observation_rate ?? 0) - (sa?.observation_rate ?? 0);
      });
  }, [doc.drinks, plan, query, sortBy]);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-2">
          {PLAN_TABS.map((p) => {
            const meta = PLAN_META[p];
            return (
              <button
                key={p}
                type="button"
                onClick={() => setPlan(p)}
                className={`px-3 py-1.5 rounded-lg border text-sm font-medium transition cursor-pointer ${
                  plan === p
                    ? meta.activeBtnClass
                    : "bg-slate-900/70 text-slate-400 border-slate-800 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                {meta.jp}
              </button>
            );
          })}

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as "delta" | "obs" | "mean")}
            className="rounded-lg border border-slate-800 bg-slate-900/80 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="delta">Sort: Δ vs Plan Mean</option>
            <option value="mean">Sort: Mean Eval (Held)</option>
            <option value="obs">Sort: Observation Rate</option>
          </select>
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search P-drink or effect..."
            className="w-full rounded-lg border border-slate-800 bg-slate-900/80 py-1.5 pl-9 pr-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800/80 bg-slate-900/40">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-900/80 text-xs uppercase tracking-wider text-slate-400">
              <th className="px-3 py-2.5 w-10">#</th>
              <th className="px-3 py-2.5">P-Drink</th>
              <th className="px-3 py-2.5">Plan</th>
              <th className="px-3 py-2.5 text-right">Obs Rate</th>
              <th className="px-3 py-2.5 text-right">Final Held</th>
              <th className="px-3 py-2.5 text-right">Δ vs Plan Mean</th>
              <th className="px-3 py-2.5 text-right">Mean Eval</th>
              <th className="px-3 py-2.5">Effects</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {rows.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-8 text-center text-slate-500">
                  No P-drinks match the current filter.
                </td>
              </tr>
            ) : (
              rows.map((d, idx) => {
                const sim = drinkStatsForPlan(d, plan);
                return (
                  <tr key={d.id} className="hover:bg-slate-800/40 transition-colors align-top">
                    <td className="px-3 py-2.5 tabular-nums text-slate-500">{idx + 1}</td>
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-slate-100">{d.name}</div>
                      <div className="text-xs text-slate-500 font-mono">
                        {d.id} · {d.rarity}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`rounded border px-1.5 py-0.5 text-xs ${planBadgeClass(
                          d.plan_code
                        )}`}
                      >
                        {d.plan}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      {sim ? (
                        <>
                          <div className="text-slate-200">{fmtPct(sim.observation_rate)}</div>
                          <div className="text-[11px] text-slate-500">
                            {sim.runs_observed}/{sim.total_runs}
                          </div>
                        </>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-300">
                      {sim ? sim.final_held_count : "—"}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      {sim && sim.delta_vs_plan_mean !== null ? (
                        <>
                          <div className={`font-semibold ${deltaToneClass(sim.delta_vs_plan_mean)}`}>
                            {fmtSignedDelta(sim.delta_vs_plan_mean)}
                          </div>
                          {sim.se_eval !== null && (
                            <div className="text-[11px] text-slate-500">
                              ± {fmtEval(sim.se_eval)}
                            </div>
                          )}
                        </>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-200">
                      {fmtEval(sim?.mean_eval_when_held)}
                    </td>
                    <td className="px-3 py-2.5 text-xs text-slate-300 max-w-sm">
                      {d.lines.length > 0 ? d.lines.join(" / ") : "—"}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
