import { useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Search, TrendingUp } from "lucide-react";
import {
  PLAN_META,
  deltaToneClass,
  fmtEval,
  fmtPct,
  fmtSignedDelta,
  planBadgeClass,
} from "../lib/format.ts";
import type { PlanCode, SupportRankingRow, SupportsDoc } from "../lib/types.ts";

type SortKey = "delta_eval" | "mean_eval" | "p90_eval" | "pass_rate" | "lb_gain";
const PLAN_TABS: PlanCode[] = ["sense", "logic", "anomaly"];

interface SupportsTabProps {
  doc: SupportsDoc;
}

export function SupportsTab({ doc }: SupportsTabProps) {
  const [plan, setPlan] = useState<PlanCode>("sense");
  const [query, setQuery] = useState("");
  const [sortKey, setSortKey] = useState<SortKey>("delta_eval");
  const [sortDesc, setSortDesc] = useState(true);

  const archetype = doc.archetypes[plan];
  const rawRows = doc.rankings[plan] ?? [];

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = q
      ? rawRows.filter(
          (r) =>
            r.name.toLowerCase().includes(q) ||
            r.id.toLowerCase().includes(q) ||
            r.type.toLowerCase().includes(q)
        )
      : rawRows;

    const valueOf = (r: SupportRankingRow): number => {
      switch (sortKey) {
        case "delta_eval":
          return r.delta_eval;
        case "mean_eval":
          return r.mean_eval;
        case "p90_eval":
          return r.p90_eval;
        case "pass_rate":
          return r.pass_rate;
        case "lb_gain":
          return r.lb4_vs_lb0_delta_eval ?? Number.NEGATIVE_INFINITY;
      }
    };

    return [...filtered].sort((a, b) => {
      const diff = valueOf(a) - valueOf(b);
      return sortDesc ? -diff : diff;
    });
  }, [rawRows, query, sortKey, sortDesc]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDesc((d) => !d);
    } else {
      setSortKey(key);
      setSortDesc(true);
    }
  };

  const renderSortIcon = (key: SortKey) => {
    if (sortKey !== key) return null;
    return sortDesc ? (
      <ArrowDown className="inline h-3.5 w-3.5 ml-1" />
    ) : (
      <ArrowUp className="inline h-3.5 w-3.5 ml-1" />
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap gap-2">
          {PLAN_TABS.map((p) => {
            const meta = PLAN_META[p];
            const active = plan === p;
            const count = doc.rankings[p]?.length ?? 0;
            return (
              <button
                key={p}
                type="button"
                onClick={() => setPlan(p)}
                className={`px-3 py-1.5 rounded-lg border text-sm font-medium transition cursor-pointer ${
                  active
                    ? meta.activeBtnClass
                    : "bg-slate-900/70 text-slate-400 border-slate-800 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                {meta.jp} <span className="text-xs opacity-75">({count})</span>
              </button>
            );
          })}
        </div>

        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter support name, ID, stat..."
            className="w-full rounded-lg border border-slate-800 bg-slate-900/80 py-1.5 pl-9 pr-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
      </div>

      {archetype && (
        <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800/80 bg-slate-900/50 p-4 sm:grid-cols-4">
          <div className="sm:col-span-2">
            <div className="text-xs uppercase tracking-wider text-slate-400">
              CRN Archetype Baseline ({doc.seeds} seeds · {doc.effort_tier})
            </div>
            <div className="mt-1 text-base font-semibold text-slate-100">
              {archetype.idol_name}
            </div>
            <div className="text-xs text-slate-500 font-mono">{archetype.idol_id}</div>
          </div>
          <div>
            <div className="text-xs text-slate-400">Baseline Mean / P90</div>
            <div className="mt-1 text-sm font-semibold tabular-nums text-slate-100">
              {fmtEval(archetype.baseline.mean_eval)}{" "}
              <span className="text-xs font-normal text-slate-400">
                ± {fmtEval(archetype.baseline.se_eval)}
              </span>
            </div>
            <div className="text-xs tabular-nums text-slate-400">
              P90: {fmtEval(archetype.baseline.p90_eval)}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-400">Baseline Pass Rate</div>
            <div className="mt-1 text-sm font-semibold tabular-nums text-slate-100">
              {fmtPct(archetype.baseline.pass_rate)}
            </div>
            <div className="text-xs tabular-nums text-slate-400">
              Final score: {fmtEval(archetype.baseline.mean_final_score)}
            </div>
          </div>
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-slate-800/80 bg-slate-900/40">
        <table className="w-full border-collapse text-left text-sm">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-900/80 text-xs uppercase tracking-wider text-slate-400">
              <th className="px-3 py-2.5 w-10">#</th>
              <th className="px-3 py-2.5">Support Card</th>
              <th className="px-3 py-2.5">Type / Plan</th>
              <th className="px-3 py-2.5 text-right">
                <button
                  type="button"
                  onClick={() => toggleSort("delta_eval")}
                  className="hover:text-slate-100 cursor-pointer"
                >
                  ΔEval ± SE{renderSortIcon("delta_eval")}
                </button>
              </th>
              <th className="px-3 py-2.5 text-right">
                <button
                  type="button"
                  onClick={() => toggleSort("mean_eval")}
                  className="hover:text-slate-100 cursor-pointer"
                >
                  Mean Eval{renderSortIcon("mean_eval")}
                </button>
              </th>
              <th className="px-3 py-2.5 text-right">
                <button
                  type="button"
                  onClick={() => toggleSort("p90_eval")}
                  className="hover:text-slate-100 cursor-pointer"
                >
                  P90 Eval{renderSortIcon("p90_eval")}
                </button>
              </th>
              <th className="px-3 py-2.5 text-right">
                <button
                  type="button"
                  onClick={() => toggleSort("pass_rate")}
                  className="hover:text-slate-100 cursor-pointer"
                >
                  Pass{renderSortIcon("pass_rate")}
                </button>
              </th>
              <th className="px-3 py-2.5">
                <button
                  type="button"
                  onClick={() => toggleSort("lb_gain")}
                  className="hover:text-slate-100 cursor-pointer inline-flex items-center gap-1"
                >
                  <TrendingUp className="h-3.5 w-3.5" />
                  LB0 → LB4 Curve{renderSortIcon("lb_gain")}
                </button>
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {rows.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-8 text-center text-slate-500">
                  No support cards match the current filter.
                </td>
              </tr>
            ) : (
              rows.map((r, idx) => {
                const lb0 = r.lb_curve["0"];
                const lb4 = r.lb_curve["4"];
                const wlt = r.wlt ?? [0, 0, 0];
                return (
                  <tr key={r.id} className="hover:bg-slate-800/40 transition-colors">
                    <td className="px-3 py-2.5 tabular-nums text-slate-500">{idx + 1}</td>
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-slate-100">{r.name}</div>
                      <div className="text-xs text-slate-500 font-mono">
                        {r.id} · {r.rarity} Lv{r.level} (LB{r.limit_break})
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300">
                          {r.type || "—"}
                        </span>
                        <span
                          className={`rounded border px-1.5 py-0.5 text-xs ${planBadgeClass(
                            r.plan === "フリー" ? "free" : plan
                          )}`}
                        >
                          {r.plan}
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums">
                      <div className={`font-semibold ${deltaToneClass(r.delta_eval)}`}>
                        {fmtSignedDelta(r.delta_eval)}
                        <span className="ml-1 text-xs font-normal text-slate-400">
                          ± {fmtEval(r.delta_se)}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {wlt[0]}W–{wlt[1]}L–{wlt[2]}T (n={r.paired_n})
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-200">
                      {fmtEval(r.mean_eval)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-300">
                      {fmtEval(r.p90_eval)}
                    </td>
                    <td className="px-3 py-2.5 text-right tabular-nums text-slate-300">
                      {fmtPct(r.pass_rate)}
                    </td>
                    <td className="px-3 py-2.5">
                      {lb0 && lb4 ? (
                        <div className="space-y-0.5 text-xs tabular-nums">
                          <div className="flex items-center justify-between gap-2 text-slate-300">
                            <span>
                              LB0 (Lv{lb0.level}):{" "}
                              <strong className={deltaToneClass(lb0.delta_eval)}>
                                {fmtSignedDelta(lb0.delta_eval)}
                              </strong>
                            </span>
                            <span className="text-slate-500">→</span>
                            <span>
                              LB4 (Lv{lb4.level}):{" "}
                              <strong className={deltaToneClass(lb4.delta_eval)}>
                                {fmtSignedDelta(lb4.delta_eval)}
                              </strong>
                            </span>
                          </div>
                          {r.lb4_vs_lb0_delta_eval !== undefined && (
                            <div className="text-[11px] text-slate-400">
                              LB4 − LB0:{" "}
                              <span
                                className={`font-medium ${deltaToneClass(r.lb4_vs_lb0_delta_eval)}`}
                              >
                                {fmtSignedDelta(r.lb4_vs_lb0_delta_eval)}
                              </span>{" "}
                              ({fmtSignedDelta(r.lb4_vs_lb0_delta_eval / 4)} / LB)
                            </div>
                          )}
                        </div>
                      ) : (
                        <span className="text-xs text-slate-500">
                          LB4 only (Lv{r.level})
                        </span>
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
