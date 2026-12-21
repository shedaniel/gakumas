import { useMemo, useState } from "react";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import type { ProduceEvent } from "@/lib/produce";
import { gradeAt, gradeRange, nextGrade, statReadings, type decisionScale, type Option } from "@/lib/produceDecision";
import { cn } from "@/lib/utils";

const format = new Intl.NumberFormat("en", { maximumFractionDigits: 2 });
export const number = (n: number) => format.format(Math.abs(n) < 0.005 ? 0 : n);
export const signed = (n: number) => (n >= 0.005 ? "+" : "") + number(n);
type Scale = NonNullable<ReturnType<typeof decisionScale>>;

// Don't round a near miss into an apparent exact hit.
export function evaluationNumber(value: number) {
  const cutoff = nextGrade(value);
  return cutoff && number(value) === number(cutoff.threshold) ? "<" + number(cutoff.threshold) : number(value);
}

function position(scale: Scale, value: number) {
  return scale.high === scale.low ? 50 : (value - scale.low) / (scale.high - scale.low) * 100;
}

function GradeAxis({ scale }: { scale: Extract<Scale, { kind: "evaluation" }> }) {
  const { markers, low, high } = scale;
  const ticks = markers.map(g => ({ ...g, x: position(scale, g.threshold) }));
  const dense = ticks.some((tick, i) => i > 0 && tick.x - ticks[i - 1].x < 32);
  const next = nextGrade(high);
  return (
    <div className="mx-1" aria-label="Grade cutoffs" role="group">
      {ticks.length === 0 ? (
        <div className="flex flex-wrap justify-between gap-x-2">
          <span>← {gradeAt(low).grade} {number(gradeAt(low).threshold)}</span>
          {next && <span>{next.grade} {number(next.threshold)} →</span>}
        </div>
      ) : (
        <div className={dense ? "flex flex-wrap gap-x-3" : "relative h-5"}>
          {ticks.map(({ grade, threshold, x }) => (
            <span key={grade} className={cn("whitespace-nowrap", !dense && "absolute inset-x-0 flex")}>
              {!dense && <span style={{ flexGrow: x }} />}
              <span><b className="font-semibold text-foreground">{grade}</b> {number(threshold)}</span>
              {!dense && <span style={{ flexGrow: 100 - x }} />}
            </span>
          ))}
        </div>
      )}
      {(dense || ticks.length < 2) && high > low && <div aria-hidden className="flex justify-between text-[10px]">
        <span>{evaluationNumber(low)}</span><span>{evaluationNumber(high)}</span>
      </div>}
      <svg aria-hidden width="100%" height="5" className="overflow-visible">
        <line x2="100%" y1="4" y2="4" stroke="var(--border)" />
        {ticks.map(t => <line key={t.grade} x1={t.x + "%"} x2={t.x + "%"} y2="5" stroke="currentColor" />)}
      </svg>
    </div>
  );
}

function rangeLabel(low: number, high: number) {
  const { start, crossed } = gradeRange(low, high);
  return crossed.length ? [start, ...crossed].map(g => g.grade).join(" → ") : start.grade + " only";
}

function baseline(scale: Scale) {
  return scale.kind === "evaluation" || scale.baseline == null
    ? null : (scale.approximate ? "≈" : "") + number(scale.baseline);
}

export function EstimateAxis({ scale }: { scale: Scale }) {
  const evaluation = scale.kind === "evaluation";
  const terminal = scale.kind === "gain" && scale.terminal;
  return (
    <div className="space-y-1 border-b px-2 py-1 text-[11px] text-muted-foreground">
      <div className="flex flex-wrap items-center justify-between gap-x-2">
        <span>{evaluation ? "Predicted mean" : terminal ? "Projected E[Eval]" : "Exam points"}
          {!evaluation && scale.baseline != null && <> · {scale.label} <b className="text-foreground">{baseline(scale)}</b></>}
        </span>
        {(evaluation || scale.hasError) && <span className="inline-flex items-center gap-1">
          <svg width="22" height="10" aria-hidden className="text-primary">
            <path d="M1 2v6 M1 5h20 M21 2v6" stroke="currentColor" />
            <circle cx="11" cy="5" r="3" fill="currentColor" />
          </svg>
          {evaluation ? "95% CI for mean" : "±1 SE"}
        </span>}
      </div>
      {evaluation ? <GradeAxis scale={scale} /> : scale.high > scale.low && <div aria-hidden className="mx-1 grid grid-cols-3 text-[10px]">
        <span>{signed(scale.low)}</span><span className="text-center">{signed((scale.low + scale.high) / 2)}</span>
        <span className="text-right">{signed(scale.high)}</span>
      </div>}
    </div>
  );
}

/** Share the axis across choices, never across different objectives or decisions. */
export function EstimatePlot({ row, scale }: { row: Option; scale: Scale }) {
  const [open, setOpen] = useState(false);
  const { value, mean, se, evaluation: f } = row;
  const exam = scale.kind === "gain";
  const terminal = exam && scale.terminal;
  if (!exam && !f) return null;
  const point = f?.mean ?? value;
  if (point == null) return null;
  const low = f?.low ?? point - (se ?? 0);
  const high = f?.high ?? point + (se ?? 0);
  const x = (v: number) => position(scale, v) + "%";
  const interval = evaluationNumber(low) + "–" + evaluationNumber(high);
  const range = f && rangeLabel(low, high);
  const next = f && nextGrade(point);
  const gap = next && (next.threshold - point < 0.005 ? "<0.01" : number(next.threshold - point));
  const outcomes = f && f.p10 != null && f.p90 != null && f.p10 <= f.p90
    ? { interval: evaluationNumber(f.p10) + "–" + evaluationNumber(f.p90), grades: rangeLabel(f.p10, f.p90) } : null;
  const fields = (f ? [
    ["Mean final 評価値", evaluationNumber(point) + " · " + gradeAt(point).grade],
    ["95% CI for mean", interval],
    ["CI grades", range],
    ["Next grade", next ? next.grade + " " + number(next.threshold) + " · " + gap + " to go" : null],
    ["Simulations", number(f.n)],
    ["Outcomes p10–p90", outcomes?.interval],
    ["Outcome grades", outcomes?.grades],
  ] : [
    [exam ? scale.label : "", baseline(scale)],
    [terminal ? "Projected E[Eval]" : "Projected exam points", mean != null ? (terminal ? gradeAt(mean).grade + " · " + number(mean) : number(mean)) : null],
    [terminal ? "E[Eval] gain" : "Avg. gain", signed(point)],
    ["Gain standard error", se != null ? number(se) : null],
  ]).filter(([, n]) => n != null);
  return (
    <HoverCard open={open} onOpenChange={setOpen} openDelay={100} closeDelay={80}>
      <HoverCardTrigger asChild>
        <button type="button" aria-label={[row.label, ...fields.map(f => f.join(" "))].join(", ")}
          aria-description={f ? "Simulated play may differ from live play." : undefined}
          onClick={() => setOpen(true)}
          className="block w-full rounded px-1 text-[11px] hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring">
          <svg aria-hidden width="100%" height="24" className={cn("overflow-visible text-primary",
            exam && point < 0 && "text-destructive", exam && point === 0 && "text-muted-foreground")}>
            <line x2="100%" y1="12" y2="12" stroke="var(--border)" />
            {exam ? <line x1="50%" x2="50%" y1="2" y2="22" stroke="var(--muted-foreground)" strokeDasharray="2 2" />
              : scale.markers.map(({ grade, threshold }) => (
                <line key={grade} x1={x(threshold)} x2={x(threshold)} y1="1" y2="23"
                  stroke="var(--muted-foreground)" strokeDasharray="3 2" />
              ))}
            <line x1={exam ? "50%" : x(low)} x2={exam ? x(point) : x(high)} y1="12" y2="12"
              stroke="currentColor" strokeWidth="10" opacity=".2" />
            {high > low && <g stroke="currentColor" strokeWidth="1.5">
              <line x1={x(low)} x2={x(high)} y1="12" y2="12" />
              {[low, high].map(n => <line key={n} x1={x(n)} x2={x(n)} y1="8" y2="16" />)}
            </g>}
            <circle cx={x(point)} cy="12" r="3.5" fill="currentColor" stroke="var(--background)" />
          </svg>
          {f && <span className="flex flex-wrap items-baseline justify-between gap-x-2 text-left text-muted-foreground">
            <span className={cn("font-medium", gradeAt(low) !== gradeAt(high) && "text-primary")}>{range}</span>
            <span>95% CI {interval}</span>
          </span>}
          {!f && mean != null && <span className="block text-right text-muted-foreground">
            {terminal ? `E[Eval] ${gradeAt(mean).grade} · ${number(mean)}` : `Projected ${number(mean)}`}
          </span>}
        </button>
      </HoverCardTrigger>
      <HoverCardContent side="top" className="w-72 max-w-[calc(100vw-1rem)] space-y-1 text-xs tabular-nums motion-reduce:animate-none">
        <strong className="wrap-anywhere">{row.label}</strong>
        {fields.map(([label, n]) => <div key={label} className="flex flex-wrap justify-between gap-x-2">
          <span className="text-muted-foreground">{label}</span><span>{n}</span>
        </div>)}
        {f && <p className="text-muted-foreground">Simulated play may differ from live play.</p>}
      </HoverCardContent>
    </HoverCard>
  );
}

const stats = ["vo", "da", "vi"] as const;
const labels = { vo: "Vo", da: "Da", vi: "Vi" };
const dash = { vo: undefined, da: "6 2", vi: "2 2" };

export function StatHistory({ events, current }: { events: ProduceEvent[]; current?: ProduceEvent }) {
  const points = useMemo(() => statReadings(events, current), [events, current]);
  const [hover, setHover] = useState<number | null>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const first = points[0];
  const last = points.at(-1);
  if (!last || !points.some(p => stats.some(k => p[k] !== first[k]))) return null;
  const selected = points.find(p => p.step === (hover ?? pinned)) ?? last;
  const index = points.indexOf(selected);
  const max = Math.ceil(Math.max(...points.flatMap(p => stats.map(k => p[k]))) / 200) * 200;
  const x = (step: number) => (step - first.step) / (last.step - first.step) * 100;
  const y = (n: number) => 100 - n / max * 100;
  const line = (key: typeof stats[number]) => points.map((p, i) => {
    const start = !i || points[i - 1].step + 1 !== p.step;
    return start ? `M${x(p.step)} ${y(p[key])}` : `H${x(p.step)}V${y(p[key])}`;
  }).join("");
  const at = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const pos = (e.clientX - rect.left) / rect.width * 100;
    return points.reduce((a, b) => Math.abs(x(a.step) - pos) < Math.abs(x(b.step) - pos) ? a : b).step;
  };
  const select = (step: number) => {
    setHover(null);
    setPinned(step === last.step ? null : step);
  };
  const caption = [selected.week != null && "W" + selected.week, "#" + selected.step].filter(Boolean).join(" · ");
  return (
    <section aria-label="Recorded stats" className="border-b px-3 py-2 text-[11px] tabular-nums">
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <strong className="mr-auto font-medium">Stats · {caption}</strong>
        {stats.map(k => <span key={k} className="inline-flex items-center gap-1">
          <svg width="14" height="6" aria-hidden>
            <line x2="14" y1="3" y2="3" stroke={`var(--${k})`} strokeDasharray={dash[k]} strokeWidth="2" />
          </svg>
          {labels[k]} {number(selected[k])}
        </span>)}
      </div>
      <div className="mr-1 ml-9">
        <div role="slider" tabIndex={0} aria-label="Recorded stats by step" aria-valuemin={first.step} aria-valuemax={last.step}
          aria-valuenow={selected.step} aria-valuetext={[caption, ...stats.map(k => labels[k] + " " + selected[k])].join(", ")}
          className="relative h-20 cursor-crosshair touch-pan-y rounded-sm hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring"
          onPointerMove={e => { if (e.pointerType !== "touch") setHover(at(e)); }}
          onPointerLeave={() => setHover(null)} onClick={e => select(at(e))}
          onKeyDown={e => {
            const next = { ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1,
              Home: 0, End: points.length - 1, Escape: points.length - 1 }[e.key];
            if (next == null) return;
            e.preventDefault();
            select(points[Math.max(0, Math.min(points.length - 1, next))].step);
          }}>
          {[0, max / 2, max].map(n => <div key={n} aria-hidden className="absolute w-full border-t" style={{ top: y(n) + "%" }}>
            <span className="absolute right-full -translate-y-1/2 pr-2 text-[10px] text-muted-foreground">{number(n)}</span>
          </div>)}
          <svg aria-hidden className="absolute inset-0" width="100%" height="100%" viewBox="0 0 100 100" preserveAspectRatio="none">
            {stats.map(k => <path key={k} fill="none" stroke={`var(--${k})`} strokeWidth="2" strokeDasharray={dash[k]}
              vectorEffect="non-scaling-stroke" d={line(k)} />)}
          </svg>
          <svg aria-hidden width="100%" height="100%" className="absolute inset-0 overflow-visible">
            <line x1={x(selected.step) + "%"} x2={x(selected.step) + "%"} y2="100%" stroke="var(--muted-foreground)" />
            {stats.map(k => <circle key={k} r="3" cx={x(selected.step) + "%"} cy={y(selected[k]) + "%"}
              fill={`var(--${k})`} stroke="var(--background)" />)}
          </svg>
        </div>
        <div className="mt-1 flex justify-between text-[10px] text-muted-foreground">
          <span>Step {first.step}</span><span>{last.step}</span>
        </div>
      </div>
    </section>
  );
}
