import { useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { evaluationNumber, number } from "@/components/ProduceCharts";
import type { ProduceLive, ProduceRunDetail } from "@/lib/produce";
import { gradeAt } from "@/lib/produceDecision";
import {
  isLiveForecastSource,
  lastWeek,
  weeklyScale,
  weeklySeries,
  type WeeklyForecast,
} from "@/lib/produceWeekly";

const SOURCE_LABELS: Record<WeeklyForecast["source"], string> = {
  terminal: "Terminal",
  final_retry: "Final Retry",
  live: "Live",
  replay: "Replay",
};

const weeks = Array.from({ length: lastWeek }, (_, i) => i + 1);
const rating = (score: number) => gradeAt(score).grade + " " + evaluationNumber(score);
const left = 80;
const top = 10;

export function ProduceWeekly({ live, detail }: { live: ProduceLive | null; detail: ProduceRunDetail | null }) {
  const { points, segments } = weeklySeries(detail?.snapshot.weekly_forecasts, live?.weekly_forecasts);
  const result = live?.final_score ?? detail?.snapshot.final_score ?? detail?.summary.final_score;
  const final = result != null && result >= 0 ? result : null;
  if (!points.length) return null;
  return <WeeklyPlot points={points} segments={segments} final={final} />;
}

function WeeklyPlot({ points, segments, final }: ReturnType<typeof weeklySeries> & { final: number | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [hover, setHover] = useState<number | null>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  const latest = points.at(-1)!;
  const week = hover ?? pinned ?? latest.week;
  const point = points.find(p => p.week === week);
  const source = point ? SOURCE_LABELS[point.source] : "Replay";
  const phase = point?.phase === "pre_midterm" ? "Pre-midterm" : "Post-midterm";
  const range = point && evaluationNumber(point.p10) + "–" + evaluationNumber(point.p90);
  const details = point ? [source, ...(point.decision ? [point.decision] : []), "Mean " + rating(point.mean),
    "p10–p90 " + range, "n=" + number(point.n), phase, point.model, new Date(point.as_of * 1000).toLocaleString()] : ["No forecast"];
  if (final != null && week === lastWeek) details.push("Final " + rating(final));

  const scale = weeklyScale(points, final);
  const bottom = top + scale.height;
  const step = Math.max(1, (width - left - 14) / (lastWeek - 1));
  const x = (w: number) => left + step * (w - 1);
  const y = (score: number) => top + scale.y(score);
  const line = (rows: WeeklyForecast[], field: "mean" | "p10" | "p90") =>
    rows.map(p => x(p.week) + "," + y(p[field])).join(" ");
  const at = (e: MouseEvent<HTMLDivElement>) => {
    const pos = e.clientX - e.currentTarget.getBoundingClientRect().left;
    return Math.min(lastWeek, Math.max(1, 1 + Math.round((pos - left) / step)));
  };
  const stride = Math.ceil(32 / step);
  return (
    <section aria-label="Weekly Produce forecast" className="border-b px-3 py-2 text-[11px] tabular-nums">
      <div className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-muted-foreground">
        <span className="mr-auto text-xs">予測評価値 <strong className="ml-1 font-semibold text-foreground">{rating(latest.mean)}</strong> · W{latest.week}</span>
        <span className="inline-flex items-center gap-1">
          <svg aria-hidden width="18" height="10" className="text-warning">
            <rect x="0.5" y="0.5" width="17" height="9" rx="2" fill="currentColor" fillOpacity=".1" stroke="currentColor" strokeOpacity=".6" strokeDasharray="2 2" />
            <line x2="18" y1="5" y2="5" stroke="currentColor" strokeWidth="1.8" strokeDasharray="4 2" />
          </svg>
          Mean · p10–p90
        </span>
        {final != null && <span className="inline-flex items-center gap-1 text-primary">
          <span aria-hidden className="mx-0.5 size-2 rotate-45 border-2 border-current" />
          Final {rating(final)}
        </span>}
      </div>
      <div ref={box} role="slider" tabIndex={0} aria-label="Predicted final Produce evaluation by week"
        aria-valuemin={1} aria-valuemax={lastWeek} aria-valuenow={week} aria-valuetext={["W" + week, ...details].join(", ")}
        className="cursor-crosshair touch-pan-y rounded-sm select-none hover:bg-accent/30 focus-visible:ring-2 focus-visible:ring-ring"
        onPointerMove={e => { if (e.pointerType !== "touch") setHover(at(e)); }}
        onPointerLeave={() => setHover(null)}
        onClick={e => { setHover(null); setPinned(at(e)); }}
        onKeyDown={e => {
          const next = { ArrowLeft: week - 1, ArrowDown: week - 1, ArrowRight: week + 1, ArrowUp: week + 1,
            Home: 1, End: lastWeek, Escape: null }[e.key];
          if (next === undefined) return;
          e.preventDefault();
          setHover(null);
          setPinned(next === null ? null : Math.max(1, Math.min(lastWeek, next)));
        }}>
        <svg width="100%" height={bottom + 22} aria-hidden className="block text-[10px]">
          {width > 0 && <>
            {scale.labels.map(({ grade, threshold }) => (
              <g key={threshold} transform={`translate(0 ${y(threshold)})`}>
                <line x1={left} x2={x(lastWeek)} stroke="var(--border)" />
                <text x={left - 8} dy=".34em" textAnchor="end" className="fill-muted-foreground">
                  <tspan className="fill-foreground font-medium">{grade}</tspan> {number(threshold)}
                </text>
              </g>
            ))}
            {weeks.map(w => (
              <g key={w} transform={`translate(${x(w)} 0)`}>
                <line y1={top} y2={bottom} stroke="var(--border)" strokeDasharray="2 3" />
                {(w === lastWeek || w === 1 || ((w - 1) % stride === 0 && lastWeek - w >= stride)) &&
                  <text y={bottom + 16} textAnchor="middle" className="fill-muted-foreground">W{w}</text>}
              </g>
            ))}
            <line x1={x(week)} x2={x(week)} y1={top} y2={bottom} stroke="var(--muted-foreground)" strokeOpacity=".6" />
            {segments.map(rows => {
              const p = rows[0];
              return rows.length === 1 ? (
                <line key={p.week} x1={x(p.week)} x2={x(p.week)} y1={y(p.p10)} y2={y(p.p90)}
                  stroke="var(--warning)" strokeWidth="4" strokeOpacity=".55" />
              ) : (
                <g key={p.week} className="text-warning">
                  <polygon points={line(rows, "p90") + " " + line([...rows].reverse(), "p10")}
                    fill="currentColor" fillOpacity=".1" stroke="currentColor" strokeOpacity=".6" strokeDasharray="2 2" />
                  <polyline points={line(rows, "mean")} fill="none" stroke="currentColor" strokeWidth="1.8" strokeDasharray="4 2" />
                </g>
              );
            })}
            {points.map(p => <circle key={p.week} cx={x(p.week)} cy={y(p.mean)} r={week === p.week ? 3.5 : 2.25}
              fill={isLiveForecastSource(p.source) ? "var(--warning)" : "var(--background)"} stroke="var(--warning)" strokeWidth="1.5" />)}
            {final != null && <path transform={`translate(${x(lastWeek)} ${y(final)})`}
              d="M0 -7 L7 0 0 7 -7 0 Z" fill="none" stroke="var(--primary)" strokeWidth="2" />}
          </>}
        </svg>
      </div>
      <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-muted-foreground" title={details.join(" · ")}>
        <strong className="font-semibold text-foreground">W{week}</strong>
        {point ? <>
          <span className="inline-flex items-center gap-1">
            <span className={"size-1.5 rounded-full border border-warning " + (isLiveForecastSource(point.source) ? "bg-warning" : "")} />
            {source}
          </span>
          {point.decision && <span className="text-foreground/80">{point.decision}</span>}
          <strong className="font-medium text-foreground">{rating(point.mean)}</strong>
          <span>p10–p90 {range}</span>
          <span>{phase} · n={number(point.n)}</span>
        </> : <span>No forecast</span>}
      </div>
    </section>
  );
}
