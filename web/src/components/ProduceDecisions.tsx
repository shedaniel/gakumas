import { useMemo, useState } from "react";
import {
  Bed, ChartNoAxesColumn, Check, ChevronDown, ChevronLeft, ChevronRight, Coins, Dices,
  Dumbbell, Footprints, GraduationCap, Info, ShoppingBag, SkipForward,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { InventoryRow, useInventory } from "@/components/Inventory";
import type { ProduceEvent } from "@/lib/produce";
import { battleComparison, comparison, decisionScale, gradeAt, stopNotice, type Comparison, type DecisionSubject, type FinalRetryMeta } from "@/lib/produceDecision";
import { Badge } from "@/components/ui/badge";
import { DrinkForecast } from "@/components/DrinkForecast";
import type { ExamLive } from "@/lib/exam";
import { EstimateAxis, EstimatePlot, StatHistory, evaluationNumber, number, signed } from "@/components/ProduceCharts";

const metrics = {
  priority: ["Priority", "Higher scores mean a stronger preference among available options."],
  gain: ["Avg. gain", "Estimated change in upcoming exam points with the same deals and unchanged setup as reference. Card estimates can include deck adjustments."],
  lesson: ["Lesson value", "The solver ranks moves by lesson rewards and resources kept for later. Small differences can reflect HP and an earlier Perfect finish."],
  battle: ["Avg. move value", "The solver’s average rating across simulations can differ from exam points."],
};

const actionIcons = {
  skip: SkipForward, reroll: Dices, rest: Bed, lesson: Dumbbell, consult: ShoppingBag,
  class: GraduationCap, outing: Footprints, allowance: Coins,
};

function DecisionLabel({ catalogue, subject, label }: {
  catalogue: ReturnType<typeof useInventory>;
  subject?: DecisionSubject;
  label: string;
}) {
  if (!subject) return label;
  if (typeof subject === "string") {
    const Icon = actionIcons[subject];
    return <span className="inline-flex items-center gap-1.5 align-middle">
      <Icon aria-hidden className="mx-1 size-4 shrink-0 text-muted-foreground" />{label}
    </span>;
  }
  return <InventoryRow key={subject.kind + ":" + subject.slot + ":" + subject.name}
    catalogue={catalogue} {...subject} decisionLabel={label} />;
}

export function Scores({ entry }: { entry: Comparison }) {
  const catalogue = useInventory();
  const [expanded, setExpanded] = useState(false);
  const [details, setDetails] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const { metric, rows, reroll } = entry;
  const picked = rows.find(r => r.chosen);
  const available = rows.filter(r => !r.unavailable);
  const other = available.filter(r => !r.chosen).sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity))[0];
  const scale = decisionScale(entry);
  const evaluation = scale?.kind === "evaluation";
  const eventLabel = entry.eventAction === "preview_choice" ? "Preview"
    : entry.eventAction === "wait_event_effects" ? "Waiting" : entry.eventAction === "confirm_choice" ? "Confirmation"
    : entry.eventAction === "choose" ? "Recorded choice" : null;
  const hasDetails = !scale && rows.some(r => r.mean != null || r.se != null);
  const [heading, help] = entry.terminal && metric === "gain"
    ? ["E[Eval] gain", "Estimated change in final Produce E[Eval] relative to the baseline option across paired campaign simulations."]
    : metrics[metric];
  const explanation = evaluation
    ? "95% CI for simulated mean. Simulated play may differ from live play. Dashed lines mark grade cutoffs. Outcome percentiles describe individual runs."
    : [
      entry.lowestOffer ? "Estimated final exam points above the lowest-scoring P-item offer." : help,
      scale?.hasError && "Whiskers show one standard error of the average gain. Individual exam scores can vary more.",
      rows.some(r => r.value == null) && "Unscored choices have no verified priority. The check marks the recorded choice.",
      metric === "lesson" && entry.forecast && "The drink forecast counts the value of drinks still held at the end of the lesson.",
      metric === "lesson" && hasDetails && "Average score and standard error refer to the separate score forecast.",
      hasDetails && "A smaller standard error means a more precise estimate.",
    ].filter(Boolean).join(" ");
  const low = Math.min(0, ...rows.map(r => r.value ?? 0));
  const span = Math.max(0, ...rows.map(r => r.value ?? 0)) - low || 1;
  const zero = -low / span * 100;
  const visible = expanded ? rows : rows.filter((r, i) => i < 6 || r.chosen);
  const gap = !evaluation && entry.eventAction !== "preview_choice" && picked?.value != null && other?.value != null && available.every(r => r.value != null)
    ? picked.value - other.value : null;
  const precise = metric === "lesson" && gap != null && gap !== 0 && Math.abs(gap) < 0.01;
  const showValue = precise ? (v: number) => v.toLocaleString("en", { maximumFractionDigits: 6 }) : number;
  const difference = gap == null ? "" : precise ? (gap > 0 ? "+" : "") + showValue(gap) : signed(gap);
  const bestLabel = metric === "priority" ? "Highest priority" : metric === "gain" ? "Best average gain" : "Highest average value";
  return (
    <div className="space-y-2 text-xs tabular-nums">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="font-medium text-muted-foreground">{eventLabel ?? (entry.played ? "Played" : entry.pending ? "Pending" : "Recommendation")}</span>
        <strong className="min-w-0 text-sm font-semibold text-primary wrap-anywhere">
          <DecisionLabel catalogue={catalogue} subject={entry.subject} label={entry.choice} />
        </strong>
        {gap != null && other && (
          <span className="text-muted-foreground [overflow-wrap:anywhere]">
            {metric === "lesson" && gap === 0 ? "Same reported value as" : !precise && Math.abs(gap) < 0.005
              ? "Tied with" : (gap > 0 ? bestLabel + " · " : "") + difference + " vs"} {other.label}
          </span>
        )}
        {picked && available.length === 1 && rows.length > 1 && <span className="text-muted-foreground">Only available option</span>}
      </div>
      {entry.reason && <div className="text-muted-foreground [overflow-wrap:anywhere]">{entry.reason}</div>}
      <div className="overflow-hidden rounded-md border">
        <div className="flex items-center gap-2 border-b bg-stripe px-2 py-1 text-[11px] font-medium text-muted-foreground">
          <HoverCard open={helpOpen} onOpenChange={setHelpOpen} openDelay={150}>
            <HoverCardTrigger asChild>
              <button
                type="button"
                aria-description={explanation}
                className="mr-auto inline-flex min-h-6 items-center gap-1 rounded text-left hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() => setHelpOpen(true)}
              >
                {evaluation ? "Final Produce 評価値" : scale ? heading + " vs " + scale.label.toLowerCase() : rows.length + (rows.length === 1 ? " option" : " options")}
                <Info className="size-3 shrink-0" />
              </button>
            </HoverCardTrigger>
            <HoverCardContent className="text-xs leading-relaxed">{explanation}</HoverCardContent>
          </HoverCard>
          {!scale && <span className="text-right">{heading}</span>}
        </div>
        {scale && <EstimateAxis scale={scale} />}
        <ol className="divide-y">
          {visible.map((r, i) => (
            <li key={i} className={cn("px-2 py-1.5", r.chosen && "bg-primary-soft/60")}>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <div className="flex min-w-0 flex-[1_1_9rem] items-center gap-2">
                  <span className="flex w-3 shrink-0 justify-center text-[10px] text-muted-foreground">
                    {r.chosen ? <Check aria-label="Selected" className="size-3.5 text-primary" /> : rows.indexOf(r) + 1}
                  </span>
                  <span className={cn("min-w-0 wrap-anywhere", r.chosen && "font-semibold")}>
                    <DecisionLabel catalogue={catalogue} subject={r.subject} label={r.label} />
                  </span>
                </div>
                <div className="ml-auto flex flex-wrap items-center justify-end gap-x-2">
                  {r.unavailable && <span className="text-[11px] text-muted-foreground">Unavailable</span>}
                  <span className={cn("shrink-0 font-semibold", r.chosen && "text-primary",
                    !evaluation && (r.value ?? 0) < 0 && "text-destructive")}>
                    {evaluation ? r.evaluation ? gradeAt(r.evaluation.mean).grade + " · " + evaluationNumber(r.evaluation.mean) : "No estimate"
                      : r.value == null ? "Unscored" : scale ? signed(r.value) : showValue(r.value)}
                  </span>
                </div>
              </div>
              {scale ? <EstimatePlot row={r} scale={scale} /> : r.value != null && (
                <div aria-hidden className="relative my-1 ml-5 h-1 rounded-full bg-muted">
                  <div className={cn("absolute inset-y-0 rounded-full",
                    r.value < 0 ? "bg-destructive/65" : r.chosen ? "bg-primary" : "bg-muted-foreground/50")}
                    style={{ left: (Math.min(0, r.value) - low) / span * 100 + "%", width: Math.abs(r.value) / span * 100 + "%" }} />
                  {low < 0 && <div className="absolute -inset-y-0.5 w-px bg-foreground/50" style={{ left: zero + "%" }} />}
                </div>
              )}
              {evaluation && r.value != null && (
                <div className="ml-5 text-[11px] text-muted-foreground">
                  {metric === "gain" ? "Exam gain vs " + (entry.lowestOffer ? "lowest offer " : "unchanged ") + signed(r.value)
                    : heading + " " + showValue(r.value)}
                </div>
              )}
              {r.detail && <div className="ml-5 text-[11px] leading-4 text-muted-foreground [overflow-wrap:anywhere]">{r.detail}</div>}
              {details && (r.mean != null || r.se != null) && (
                <div className="ml-5 flex flex-wrap gap-x-3 text-[11px] leading-4 text-muted-foreground">
                  {r.mean != null && <span>Average score {number(r.mean)}</span>}
                  {r.se != null && <span>Standard error {number(r.se)}</span>}
                </div>
              )}
            </li>
          ))}
        </ol>
        {(hasDetails || expanded || visible.length < rows.length) && (
          <div className="flex flex-wrap border-t">
            {hasDetails && (
              <Button variant="ghost" size="xs" aria-expanded={details} className="h-7 flex-1 rounded-none text-muted-foreground"
                onClick={() => setDetails(v => !v)}>
                Score details
                <ChevronDown className={cn("transition-transform duration-150 motion-reduce:transition-none", details && "rotate-180")} />
              </Button>
            )}
            {(expanded || visible.length < rows.length) && (
              <Button variant="ghost" size="xs" aria-expanded={expanded} className="h-7 flex-1 rounded-none text-primary"
                onClick={() => setExpanded(v => !v)}>
                {expanded ? "Show fewer" : "All " + rows.length + " options"}
              </Button>
            )}
          </div>
        )}
      </div>
      {reroll && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
          <span className="font-medium text-foreground">Reroll{reroll.left != null && " · " + reroll.left + " left"}</span>
          <span>Expected exam gain over best offer <b>{signed(reroll.improvement)}</b></span>
          <span>Required <b>&gt; {signed(reroll.threshold)}</b></span>
        </div>
      )}
      {entry.finalRetry && <FinalRetryDetails meta={entry.finalRetry} />}
    </div>
  );
}

function fmtPct(p: number | null | undefined): string {
  if (p == null || !Number.isFinite(p)) return "—";
  return `${Math.round(p * 100)}%`;
}

function fmtPctRange(range: [number, number] | null): string | null {
  if (!range) return null;
  const lo = Math.round(range[0] * 100);
  const hi = Math.round(range[1] * 100);
  return lo === hi ? `${lo}%` : `${lo}%–${hi}%`;
}

function FinalRetryDetails({ meta }: { meta: FinalRetryMeta }) {
  const ssPlus = fmtPctRange(meta.ssPlusRange);
  const sss = fmtPctRange(meta.sssRange);
  const worse = fmtPctRange(meta.worseRange);
  const paymentLabel = meta.payment
    ? meta.payment.amount === 0
      ? "無料"
      : [
          meta.payment.display ?? meta.payment.currency,
          meta.payment.balance != null ? `bal ${meta.payment.balance}` : null,
        ].filter(Boolean).join(" · ")
    : null;
  const obs = meta.observed;

  return (
    <div className="space-y-2 text-xs tabular-nums">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border bg-stripe px-2.5 py-1.5 text-[11px]">
        {meta.lowerGain != null && (
          <span>
            <span className="text-muted-foreground">Lower net</span>{" "}
            <strong className={cn("font-semibold", meta.lowerGain > 0 ? "text-success" : meta.lowerGain < 0 ? "text-destructive" : "text-foreground")}>
              {signed(meta.lowerGain)}
            </strong>
          </span>
        )}
        {meta.improveProb != null && (
          <span>
            <span className="text-muted-foreground">Improve</span>{" "}
            <strong className="font-semibold">{fmtPct(meta.improveProb)}</strong>
          </span>
        )}
        {ssPlus && (
          <span>
            <span className="text-muted-foreground">SS+</span>{" "}
            <strong className="font-semibold">{ssPlus}</strong>
          </span>
        )}
        {sss && (
          <span>
            <span className="text-muted-foreground">SSS</span>{" "}
            <strong className="font-semibold">{sss}</strong>
          </span>
        )}
        {worse && (
          <span>
            <span className="text-muted-foreground">Worse</span>{" "}
            <strong className="font-semibold text-destructive">{worse}</strong>
          </span>
        )}
        {obs && (obs.score != null || obs.rank != null) && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="cursor-default">
                <span className="text-muted-foreground">Score / Rank</span>{" "}
                <strong className="font-semibold">
                  {obs.score != null ? obs.score.toLocaleString() : "—"}
                  {obs.rank != null ? ` · #${obs.rank}` : ""}
                </strong>
              </span>
            </TooltipTrigger>
            <TooltipContent className="space-y-0.5 text-xs tabular-nums">
              {obs.rivals.length > 0 && (
                <div>Rivals: {obs.rivals.map(v => v.toLocaleString()).join(" / ")}</div>
              )}
              {obs.midtermScore != null && <div>Midterm: {obs.midtermScore.toLocaleString()}</div>}
              {obs.rivalMult != null && <div>Rival mult: ×{obs.rivalMult.toFixed(2)}</div>}
            </TooltipContent>
          </Tooltip>
        )}
        {paymentLabel && (
          <span>
            <span className="text-muted-foreground">Payment</span>{" "}
            <strong className="font-semibold">{paymentLabel}</strong>
          </span>
        )}
        {meta.deals != null && (
          <span className="ml-auto text-muted-foreground">{meta.deals} deals</span>
        )}
      </div>

      {meta.scenarios.length > 0 && (
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full border-collapse text-[11px] tabular-nums">
            <thead>
              <tr className="border-b bg-stripe text-left text-muted-foreground">
                <th className="px-2 py-1 font-medium">Turns</th>
                <th className="px-2 py-1 font-medium">Opponents</th>
                <th className="px-2 py-1 text-right font-medium">Δ Eval</th>
                <th className="px-2 py-1 text-right font-medium">Lower</th>
                <th className="px-2 py-1 text-right font-medium">Impr%</th>
                <th className="px-2 py-1 text-right font-medium">Worse%</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {meta.scenarios.map((s, idx) => (
                <tr key={idx} className={cn(s.limiting && "bg-warning/15 font-semibold")}>
                  <td className="px-2 py-1">
                    <span className="inline-flex items-center gap-1">
                      {s.turns}
                      {s.limiting && (
                        <Badge className="h-4 border-transparent bg-warning/20 px-1 text-[10px] font-medium text-warning">
                          limiting
                        </Badge>
                      )}
                    </span>
                  </td>
                  <td className="px-2 py-1 text-muted-foreground">{s.opponents}</td>
                  <td className={cn("px-2 py-1 text-right", (s.delta ?? 0) > 0 ? "text-success" : (s.delta ?? 0) < 0 ? "text-destructive" : "")}>
                    {s.delta != null ? signed(s.delta) : "—"}
                  </td>
                  <td className={cn("px-2 py-1 text-right", (s.lowerGain ?? 0) > 0 ? "text-success" : (s.lowerGain ?? 0) < 0 ? "text-destructive" : "")}>
                    {s.lowerGain != null ? signed(s.lowerGain) : "—"}
                  </td>
                  <td className="px-2 py-1 text-right">{fmtPct(s.improveProb)}</td>
                  <td className="px-2 py-1 text-right text-muted-foreground">{fmtPct(s.worseProb)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function ProduceStopNotice({ status, events }: { status: string; events: ProduceEvent[] }) {
  const message = stopNotice(status, events);
  if (!message) return null;
  return (
    <div role="status" className="flex items-baseline gap-2 border-b bg-stripe px-3 py-2 text-xs">
      <strong className="shrink-0 font-semibold text-warning">Stopped</strong>
      <span className="min-w-0 [overflow-wrap:anywhere]">{message}</span>
    </div>
  );
}

/** Follow new comparisons until the viewer chooses an older step. Navigation taps never replace a comparison. */
export function ProduceDecisions({ events, exam, current }: {
  events: ProduceEvent[];
  exam?: ExamLive | null;
  current?: ProduceEvent;
}) {
  const saved = useMemo(() => events.map(comparison).filter(c => c !== null), [events]);
  const all = [...saved];
  const incoming = current && comparison(current);
  if (incoming && !all.some(c => c.id === incoming.id)) all.push(incoming);
  const battle = battleComparison(exam);
  if (battle) all.push(battle);
  return (
    <>
      {all.length > 0 && <DecisionList all={all} exam={exam} />}
      <StatHistory events={events} current={current} />
    </>
  );
}

function DecisionList({ all, exam }: {
  all: Comparison[];
  exam?: ExamLive | null;
}) {
  const [pinned, setPinned] = useState<string | null>(null);
  const latest = all.length - 1;
  const index = all.findIndex(c => c.id === pinned);
  const position = index < 0 ? latest : index;
  const entry = all[position];
  const jump = (i: number) => setPinned(i === latest ? null : all[i].id);
  return (
    <section aria-label="Decision comparison" className="space-y-2 border-b p-3">
      <div className="flex flex-wrap items-center gap-1">
        <ChartNoAxesColumn className="size-4 shrink-0 text-primary" />
        <h3 className="mr-auto text-[13px] font-semibold">Decisions</h3>
        <span className="px-1 text-[11px] text-muted-foreground tabular-nums">{position + 1} / {all.length}</span>
        {([-1, 1] as const).map(dir => {
          const label = dir < 0 ? "Previous decision" : "Next decision";
          return <Tooltip key={dir}>
            <TooltipTrigger asChild>
              <Button size="icon-xs" variant="outline" aria-label={label} disabled={!all[position + dir]} onClick={() => jump(position + dir)}>
                {dir < 0 ? <ChevronLeft /> : <ChevronRight />}
              </Button>
            </TooltipTrigger>
            <TooltipContent>{label}</TooltipContent>
          </Tooltip>;
        })}
        <Button variant="ghost" size="xs" className="text-primary" disabled={position === latest} onClick={() => jump(latest)}>Latest</Button>
      </div>
      <Select value={entry.id} onValueChange={id => setPinned(id === all[latest].id ? null : id)}>
        <SelectTrigger size="sm" aria-label="Produce decision" className="w-full min-w-0 text-xs">
          <SelectValue>{entry.context}</SelectValue>
        </SelectTrigger>
        <SelectContent position="popper" className="max-h-72 w-(--radix-select-trigger-width)">
          {[...all].reverse().map(c => (
            <SelectItem key={c.id} value={c.id} className="text-xs *:[span]:last:min-w-0 *:[span]:last:flex-wrap">
              <span className="shrink-0 text-muted-foreground">{c.context}</span>
              <span className="min-w-0 [overflow-wrap:anywhere]">{c.choice}</span>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {entry.rows.length > 0 && <Scores key={entry.id} entry={entry} />}
      {entry.forecast && <DrinkForecast key={"forecast-" + entry.id} forecast={entry.forecast} history={entry.id === "battle" ? exam?.history : undefined} />}
    </section>
  );
}
