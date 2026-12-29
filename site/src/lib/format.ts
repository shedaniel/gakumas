import type { PlanCode } from "./types.ts";

export const PLAN_META: Record<
  PlanCode,
  { jp: string; en: string; badgeClass: string; activeBtnClass: string }
> = {
  sense: {
    jp: "センス",
    en: "Sense",
    badgeClass: "bg-rose-500/15 text-rose-300 border-rose-500/30",
    activeBtnClass: "bg-rose-500/20 text-rose-200 border-rose-400/50",
  },
  logic: {
    jp: "ロジック",
    en: "Logic",
    badgeClass: "bg-sky-500/15 text-sky-300 border-sky-500/30",
    activeBtnClass: "bg-sky-500/20 text-sky-200 border-sky-400/50",
  },
  anomaly: {
    jp: "アノマリー",
    en: "Anomaly",
    badgeClass: "bg-amber-500/15 text-amber-300 border-amber-500/30",
    activeBtnClass: "bg-amber-500/20 text-amber-200 border-amber-400/50",
  },
  free: {
    jp: "フリー",
    en: "Free",
    badgeClass: "bg-slate-700/60 text-slate-300 border-slate-600/60",
    activeBtnClass: "bg-slate-700 text-slate-100 border-slate-500",
  },
};

export function planBadgeClass(planCode: string): string {
  if (planCode in PLAN_META) {
    return PLAN_META[planCode as PlanCode].badgeClass;
  }
  return PLAN_META.free.badgeClass;
}

export function fmtEval(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString("en-US", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
}

export function fmtSignedDelta(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toLocaleString("en-US", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })}`;
}

export function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

export function deltaToneClass(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "text-slate-400";
  if (v > 0.05) return "text-emerald-400";
  if (v < -0.05) return "text-rose-400";
  return "text-slate-300";
}
