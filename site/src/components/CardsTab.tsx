import { useMemo, useState } from "react";
import { Search, Sparkles } from "lucide-react";
import {
  PLAN_META,
  deltaToneClass,
  fmtEval,
  fmtPct,
  fmtSignedDelta,
  planBadgeClass,
} from "../lib/format.ts";
import type { CardEntry, CardPlanSimStats, CardsDoc, PlanCode } from "../lib/types.ts";

interface CardsTabProps {
  doc: CardsDoc;
}

const PLAN_FILTERS: Array<{ code: "all" | PlanCode; label: string }> = [
  { code: "all", label: "All Plans" },
  { code: "sense", label: PLAN_META.sense.jp },
  { code: "logic", label: PLAN_META.logic.jp },
  { code: "anomaly", label: PLAN_META.anomaly.jp },
  { code: "free", label: PLAN_META.free.jp },
];

function primarySimStats(card: CardEntry, planFilter: "all" | PlanCode): CardPlanSimStats | null {
  if (planFilter !== "all" && planFilter !== "free" && card.sim[planFilter]) {
    return card.sim[planFilter] ?? null;
  }
  const entries = Object.values(card.sim).filter((s): s is CardPlanSimStats => Boolean(s));
  if (entries.length === 0) return null;
  entries.sort((a, b) => (b.final_deck_runs ?? 0) - (a.final_deck_runs ?? 0));
  return entries[0];
}

export function CardsTab({ doc }: CardsTabProps) {
  const [planFilter, setPlanFilter] = useState<"all" | PlanCode>("all");
  const [typeFilter, setTypeFilter] = useState<"all" | "アクティブ" | "メンタル">("all");
  const [customOnly, setCustomOnly] = useState(false);
  const [query, setQuery] = useState("");

  const cards = useMemo(() => {
    const q = query.trim().toLowerCase();
    return doc.cards
      .filter((c) => {
        if (planFilter !== "all" && c.plan_code !== planFilter) return false;
        if (typeFilter !== "all" && c.type !== typeFilter) return false;
        if (customOnly && !c.customizable) return false;
        if (q) {
          const optMatch = c.custom_options.some((o) => o.label.toLowerCase().includes(q));
          if (
            !c.name.toLowerCase().includes(q) &&
            !c.id.toLowerCase().includes(q) &&
            !optMatch
          ) {
            return false;
          }
        }
        return true;
      })
      .sort((a, b) => {
        const sa = primarySimStats(a, planFilter)?.delta_vs_plan_mean ?? Number.NEGATIVE_INFINITY;
        const sb = primarySimStats(b, planFilter)?.delta_vs_plan_mean ?? Number.NEGATIVE_INFINITY;
        if (sa !== sb) return sb - sa;
        return a.name.localeCompare(b.name, "ja");
      });
  }, [doc.cards, planFilter, typeFilter, customOnly, query]);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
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
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value as "all" | "アクティブ" | "メンタル")}
            className="rounded-lg border border-slate-800 bg-slate-900/80 px-2.5 py-1.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="all">All Types</option>
            <option value="アクティブ">アクティブ</option>
            <option value="メンタル">メンタル</option>
          </select>

          <label className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={customOnly}
              onChange={(e) => setCustomOnly(e.target.checked)}
              className="accent-sky-400"
            />
            <Sparkles className="h-3.5 w-3.5 text-amber-400" />
            特別指導のみ
          </label>
        </div>

        <div className="relative w-full lg:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search card or 特別指導 option..."
            className="w-full rounded-lg border border-slate-800 bg-slate-900/80 py-1.5 pl-9 pr-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
      </div>

      <div className="text-xs text-slate-400">
        Showing <span className="font-semibold text-slate-200">{cards.length}</span> of{" "}
        {doc.count} offer-pool skill cards.
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800/80 bg-slate-900/40">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-900/80 text-xs uppercase tracking-wider text-slate-400">
              <th className="px-3 py-2.5">Skill Card</th>
              <th className="px-3 py-2.5">Plan / Type</th>
              <th className="px-3 py-2.5 text-right">Pick Rate</th>
              <th className="px-3 py-2.5 text-right">Δ vs Plan Mean</th>
              <th className="px-3 py-2.5 text-right">Mean Eval (Held)</th>
              <th className="px-3 py-2.5">特別指導 Customizations</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {cards.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-slate-500">
                  No skill cards match the current filter.
                </td>
              </tr>
            ) : (
              cards.map((c) => {
                const sim = primarySimStats(c, planFilter);
                return (
                  <tr key={c.id} className="hover:bg-slate-800/40 transition-colors align-top">
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-slate-100">{c.name}</div>
                      <div className="text-xs text-slate-500 font-mono">
                        {c.id} · {c.rarity} · PLv{c.unlock_plv}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap gap-1.5">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-xs ${planBadgeClass(
                            c.plan_code
                          )}`}
                        >
                          {c.plan}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300">
                          {c.type || "—"}
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      {sim && sim.offered > 0 ? (
                        <>
                          <div className="font-medium text-slate-200">{fmtPct(sim.pick_rate)}</div>
                          <div className="text-[11px] text-slate-500">
                            {sim.acquired}/{sim.offered}
                          </div>
                        </>
                      ) : (
                        <span className="text-slate-500">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      {sim && sim.delta_vs_plan_mean !== null ? (
                        <>
                          <div className={`font-semibold ${deltaToneClass(sim.delta_vs_plan_mean)}`}>
                            {fmtSignedDelta(sim.delta_vs_plan_mean)}
                          </div>
                          {sim.se_eval !== null && (
                            <div className="text-[11px] text-slate-500">
                              ± {fmtEval(sim.se_eval)} (n={sim.final_deck_runs})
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
                    <td className="px-3 py-2.5">
                      {c.customizable && c.custom_options.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {c.custom_options.map((opt) => (
                            <span
                              key={opt.id || opt.label}
                              className="inline-flex items-center gap-1 rounded-md border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-200"
                            >
                              <span>{opt.label}</span>
                              {opt.points.length > 0 && (
                                <span className="text-[10px] text-amber-300/80 tabular-nums">
                                  ({opt.points.join("/")}P)
                                </span>
                              )}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-xs text-slate-600">—</span>
                      )}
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
