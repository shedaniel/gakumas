import { CupSoda, Gem, Heart, Swords, Zap } from "lucide-react";
import { useMemo, useState } from "react";
import { BattleBoard, BattleSide } from "@/components/BattleBoard";
import { Empty, StatusBadge, type Tone } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { toAction, type Action, type ExamLive } from "@/lib/exam";
import { DrinkForecast } from "@/components/DrinkForecast";
import { battleComparison } from "@/lib/produceDecision";
import { Scores } from "@/components/ProduceDecisions";
import type { ProduceLive } from "@/lib/produce";
import { cn } from "@/lib/utils";

const resultTone = (r: string): Tone => (r === "合格" ? "ok" : r === "不合格" || r === "failed" ? "warn" : "muted");
const sourceLabel = (s: string) => (s === "road" ? "Road" : s === "produce" ? "Produce" : s);

/**
 * Where the feed's last message leaves the battle (docs/architecture.md, Exam live feed). The payload has no
 * message kind, so it is read from the history: a `pending` row exists only between `decide` and `played`.
 * - decided: `recommend` ranks the hand in `view` and `played` is about to be tapped.
 * - landed: `played` arrived; `view` is after the play, so the ranking is for a hand that is gone.
 * - searching: `start` or `synced`; the hand is new and the search is running.
 * - over: `end`, or an inactive feed.
 */
type Phase = "decided" | "landed" | "searching" | "over";

function phaseOf(live: ExamLive): Phase {
  if (!live.active) return "over";
  if (live.history.at(-1)?.pending && live.recommend) return "decided";
  return live.recommend ? "landed" : "searching";
}

const FOOTER: Partial<Record<Phase, string>> = { landed: "読み取り中", searching: "探索中" };

type BattleKind = "lesson" | "exam" | null;

function scenarioLabel(scenario: string, difficulty: string): string {
  const diff = difficulty.toLowerCase() === "legend" ? "レジェンド" : difficulty;
  return [scenario, diff].filter(Boolean).join(" ");
}

function classifyBattleKind(stage: string | number | null | undefined, produce: ProduceLive): BattleKind {
  if (typeof stage === "string" && stage.trim()) {
    if (/試験|exam|オーディション|audition/i.test(stage)) return "exam";
    if (/レッスン|lesson|追い込み/i.test(stage)) return "lesson";
  }
  if (produce.week > 0) {
    if (produce.weeks_to_exam === 0 || produce.week === produce.midterm_week || produce.week === produce.total_weeks) {
      return "exam";
    }
    return "lesson";
  }
  return null;
}

/** Compact produce run context shown above the battle board during an active produce run. */
function ProduceContextStrip({ produce, stage }: { produce: ProduceLive; stage: string | number | null | undefined }) {
  const examPhase = produce.week <= produce.midterm_week ? "中間" : "最終";
  const weeksToExam =
    produce.weeks_to_exam != null
      ? produce.weeks_to_exam
      : produce.week <= produce.midterm_week
        ? Math.max(0, produce.midterm_week - produce.week)
        : Math.max(0, produce.total_weeks - produce.week);

  const planParts = [produce.plan, produce.specialty].filter((s) => s && s.trim());
  const battleKind = classifyBattleKind(stage, produce);
  const runLabel = scenarioLabel(produce.scenario, produce.difficulty);

  return (
    <div className="flex flex-col gap-1.5 border-b bg-stripe/60 px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        {runLabel && (
          <Badge variant="secondary" className="h-4.5 px-1.5 text-[10px] font-medium">
            {runLabel}
          </Badge>
        )}
        {produce.idol && <span className="max-w-[200px] truncate font-semibold">{produce.idol}</span>}
        {planParts.length > 0 && (
          <Badge variant="outline" className="h-4.5 px-1.5 text-[10px] font-normal">
            {planParts.join(" · ")}
          </Badge>
        )}
        <div className="ml-auto flex shrink-0 items-center gap-1.5 text-[11px] tabular-nums">
          <span className="font-semibold">
            W{produce.week}/{produce.total_weeks}
          </span>
          <span className="text-muted-foreground">
            {examPhase}まで {weeksToExam}週
          </span>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] tabular-nums">
        <div className="flex items-center gap-2">
          <span>
            <span className="font-semibold text-vo">Vo</span> {produce.stats.vo}
          </span>
          <span>
            <span className="font-semibold text-da">Da</span> {produce.stats.da}
          </span>
          <span>
            <span className="font-semibold text-vi">Vi</span> {produce.stats.vi}
          </span>
        </div>
        <div className="ml-auto flex items-center gap-2.5">
          <span className="inline-flex items-center gap-1">
            <Heart className="size-3 text-success" />
            <span className="text-muted-foreground">体力</span>
            <span className="font-semibold">
              {produce.stamina != null && produce.max_stamina != null
                ? `${produce.stamina}/${produce.max_stamina}`
                : "—"}
            </span>
          </span>
          <span className="inline-flex items-center gap-1">
            <Zap className="size-3 text-warning" />
            <span className="font-semibold">
              {produce.p_points != null ? `${produce.p_points.toLocaleString()}P` : "—"}
            </span>
          </span>
        </div>
      </div>

      {(produce.items.length > 0 || produce.drinks.length > 0) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {produce.items.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <Gem className="size-3 shrink-0 text-muted-foreground" />
              {produce.items.map((item, idx) => (
                <Badge key={`${item}-${idx}`} variant="outline" className="h-4.5 px-1.5 text-[10px] font-normal">
                  {item}
                </Badge>
              ))}
            </div>
          )}
          {produce.drinks.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <CupSoda className="size-3 shrink-0 text-muted-foreground" />
              {produce.drinks.map((drink, idx) => (
                <span
                  key={`${drink}-${idx}`}
                  className={cn(
                    "inline-flex h-4.5 items-center rounded-md border px-1.5 text-[10px]",
                    battleKind === "lesson"
                      ? "border-dashed bg-secondary/40 text-muted-foreground"
                      : battleKind === "exam"
                        ? "border-primary/40 bg-primary-soft/60 font-medium text-foreground"
                        : "bg-background text-foreground",
                  )}
                >
                  {drink}
                </span>
              ))}
              {battleKind && (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span>
                      <StatusBadge tone={battleKind === "exam" ? "info" : "muted"}>
                        {battleKind === "exam" ? "使用可" : "温存"}
                      </StatusBadge>
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>
                    {battleKind === "exam" ? "試験中はPドリンク使用可" : "レッスン中はPドリンク温存"}
                  </TooltipContent>
                </Tooltip>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * The battle assist on the Live page: the real battle the agent is playing (the `exam-live` feed), read-only
 * in the Emulator's pieces. While the solver's ranking matches the hand on screen, its top play is crowned and
 * the play made is tagged 実行 and selected until another row is clicked; between plays the hand shows bare
 * with a 探索中 footer, and 予測 holds the last decision's forecast. The side sections show P items, events
 * ahead and the plays so far.
 */
export function LiveBattle({ live, produce }: { live: ExamLive | null; produce?: ProduceLive | null }) {
  const view = live?.view ?? null;
  const phase = live ? phaseOf(live) : "over";
  const decided = phase === "decided";
  const ranking = decided ? (live?.recommend ?? null) : null;
  const played = decided ? toAction(live?.played?.action) : null;
  // A click holds until the next decision (or until that card leaves the hand).
  const decision = decided ? `${live?.history.length}:${live?.updated}` : null;
  const [pick, setPick] = useState<{ a: Action; at: string | null } | null>(null);
  const inHand = (a: Action | null) => a === "skip" || (a != null && !!view?.hand.some((c) => c.inst === a));
  const picked = pick && (pick.at === decision || !decided) && inHand(pick.a) ? pick.a : null;
  const selected = picked ?? played ?? toAction(ranking?.ranked[0]?.action);
  const result = live && !live.active ? live.result : null;
  // Produce uses its complete move list, including wire actions such as drink:1.
  // Only cards and skip have selectable previews in the hand below.
  const comparison = battleComparison(live);
  const forecast = comparison?.forecast;
  const showMoves = comparison && comparison.rows.length > 0;
  const showProduce = !!produce && (produce.active || produce.in_battle) && live?.source !== "road";

  const predicted = useMemo(() => {
    if (!live) return undefined;
    if (decided) {
      if (!showMoves) return undefined;
      return ranking?.ranked.find(r => r.action === live.played?.action) ?? ranking?.ranked[0] ?? null;
    }
    const h = [...live.history].reverse().find((r) => !r.pending && r.predicted != null);
    return h ? { mean: h.predicted!, p10: h.p10, p90: h.p90 } : null;
  }, [decided, live, ranking, showMoves]);
  const yFloor = useMemo(() => Math.max(0, ...(live?.history ?? []).flatMap((h) => (h.p90 != null && Number.isFinite(h.p90) ? [h.p90] : []))), [live]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <Swords className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="text-[13px] font-semibold">Battle</span>
        <span className="min-w-0 truncate text-xs text-muted-foreground">
          {[live?.idol, live?.stage != null && live.stage !== "" ? `${live.stage}` : null].filter(Boolean).join(" ")}
        </span>
        {live?.source && <StatusBadge tone="muted">{sourceLabel(live.source)}</StatusBadge>}
        {live?.active ? (
          <StatusBadge tone="info">
            <span className="size-1.5 rounded-full bg-current" /> Live
          </StatusBadge>
        ) : result ? (
          <StatusBadge tone={resultTone(result)}>
            {result}
            {live?.rank != null && ` ${live.rank}位`}
          </StatusBadge>
        ) : null}
      </div>
      {view ? (
        <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
          {showProduce && produce && <ProduceContextStrip produce={produce} stage={live?.stage} />}
          {showMoves && <div className="border-b p-3"><Scores entry={comparison} /></div>}
          {forecast && <div className="border-b px-3 py-2"><DrinkForecast forecast={forecast} /></div>}
          <BattleBoard
            view={view}
            ranking={showMoves ? null : ranking}
            selected={selected}
            onSelect={(a) => setPick({ a, at: decision })}
            played={showMoves ? null : played}
            timeline
            predicted={predicted}
            waiting={view.done || (showMoves && decided) ? undefined : view.turn_over ? "ターン終了" : FOOTER[phase]}
            yFloor={yFloor}
          />
          <div className="border-t">
            <BattleSide view={view} sections={["items", "events", "log"]} scroll={false} />
          </div>
        </ScrollArea>
      ) : (
        <div className="flex flex-1 items-center justify-center">
          <Empty icon={Swords}>No battle</Empty>
        </div>
      )}
    </div>
  );
}
