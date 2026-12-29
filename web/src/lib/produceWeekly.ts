import { z } from "zod";
import grades from "./produceGrades.json" with { type: "json" };

export const lastWeek = 18;
const score = z.number().nonnegative();
const sourceSchema = z.enum(["terminal", "final_retry", "live", "replay"]);
const forecast = z.object({
  week: z.int().min(1).max(lastWeek),
  mean: score,
  p10: score,
  p90: score,
  n: z.int().positive(),
  source: sourceSchema,
  as_of: z.number().nonnegative(),
  phase: z.enum(["pre_midterm", "post_midterm"]),
  model: z.string().trim().min(1),
  decision: z.string().trim().min(1).optional(),
}).refine(p => p.p10 <= p.p90);
export type WeeklyForecast = z.infer<typeof forecast>;

export function sourcePriority(source: WeeklyForecast["source"]): number {
  if (source === "terminal" || source === "final_retry") return 2;
  if (source === "live") return 1;
  return 0;
}

export function isLiveForecastSource(source: WeeklyForecast["source"]): boolean {
  return source !== "replay";
}

// A skewed sample can put the mean outside the middle 80%.
export const WeeklyForecasts = z.array(forecast.nullable().catch(null))
  .transform(rows => rows.filter(row => row != null)).catch([]);

/** Prefer live-ops evaluations (`terminal`/`final_retry`) over legacy, then newest within a tier. */
export function weeklySeries(saved: WeeklyForecast[] = [], current: WeeklyForecast[] = []) {
  const weeks = new Map<number, WeeklyForecast>();
  for (const p of [...saved, ...current]) {
    const old = weeks.get(p.week);
    if (!old) {
      weeks.set(p.week, p);
      continue;
    }
    const pr = sourcePriority(p.source);
    const oldPr = sourcePriority(old.source);
    if (pr > oldPr || (pr === oldPr && p.as_of >= old.as_of)) {
      weeks.set(p.week, p);
    }
  }
  const points = [...weeks.values()].sort((a, b) => a.week - b.week);
  const segments: WeeklyForecast[][] = [];
  for (const p of points) {
    const last = segments.at(-1);
    if (last && last.at(-1)!.week + 1 === p.week) last.push(p);
    else segments.push([p]);
  }
  return { points, segments };
}

/** Use the enclosing grade boundaries as the plot edges. Above SSSS add a numeric tick only. */
export function weeklyScale(points: WeeklyForecast[], final: number | null) {
  const values = points.flatMap(p => [p.p10, p.p90, p.mean]);
  if (final != null) values.push(final);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const low = grades.findLast(g => g.threshold <= min)!.threshold;
  const high = grades.find(g => g.threshold >= max && g.threshold > low)?.threshold
    ?? Math.max(low + 1000, Math.ceil(max / 1000) * 1000);
  const height = Math.min(210, Math.max(132, (high - low) / 60));
  const y = (score: number) => (high - score) / (high - low) * height;
  const ticks = grades.filter(g => low <= g.threshold && g.threshold <= high);
  if (high > grades.at(-1)!.threshold) ticks.push({ grade: "", threshold: high });
  // Thin very wide ranges while keeping both ends and every plotted value in scale.
  const labels = [ticks[0]];
  for (const tick of ticks.slice(1, -1)) {
    if (y(labels.at(-1)!.threshold) - y(tick.threshold) >= 15 && y(tick.threshold) >= 15) labels.push(tick);
  }
  labels.push(ticks.at(-1)!);
  return { labels, y, height };
}
