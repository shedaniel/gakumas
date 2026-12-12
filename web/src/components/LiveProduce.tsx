import {
  CupSoda,
  Gem,
  Heart,
  History,
  Layers,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Swords,
  Zap,
} from "lucide-react";
import { useMemo } from "react";
import { Empty, Panel, StatusBadge, type Tone } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useProduceRunDetail, type ProduceEvent, type ProduceLive } from "@/lib/produce";
import type { ExamLive } from "@/lib/exam";
import { parseRecommendation } from "@/lib/produceDecision";
import { ProduceDecisions, ProduceStopNotice } from "@/components/ProduceDecisions";
import { cn } from "@/lib/utils";

const STAT_CAP = 3000;
const DRINK_SLOTS = 3;

const fmtDelta = (n: number) => (n > 0 ? `+${n.toFixed(1)}` : n < 0 ? `−${Math.abs(n).toFixed(1)}` : "±0.0");

function statusPill(status: string, active: boolean, dryRun: boolean): { label: string; tone: Tone } {
  if (active) return { label: "Live", tone: "info" };
  switch (status) {
    case "done":
      return { label: "done", tone: "ok" };
    case "dry_run":
    case "dry_run_done":
      return { label: "dry_run", tone: "info" };
    case "guard_blocked":
      return { label: "guard_blocked", tone: "warn" };
    case "failed":
      return { label: "failed", tone: "warn" };
    case "stopped":
    case "max_steps":
      return { label: status, tone: "muted" };
    default:
      if (dryRun) return { label: "dry_run", tone: "muted" };
      return { label: status || "idle", tone: "muted" };
  }
}

function screenLabel(screen: string | null | undefined): string {
  switch (screen) {
    case "week_schedule":
      return "Schedule";
    case "card_pick":
      return "Card Pick";
    case "drink_pick":
      return "Drink Pick";
    case "consult":
      return "相談";
    case "upgrade_pick":
      return "Upgrade";
    case "delete_pick":
      return "Delete";
    case "change_pick":
      return "Change";
    case "event_choice":
      return "Event";
    case "lesson_or_exam":
      return "Battle";
    case "popup_reward":
      return "Reward";
    case "setup_wizard":
    case "setup_modal":
    case "scenario_select":
      return "Setup";
    case "lobby":
      return "Lobby";
    case "result":
      return "Result";
    case "danger":
      return "Danger";
    default:
      return screen || "—";
  }
}

function screenTone(screen: string | null | undefined): Tone {
  if (screen === "danger") return "warn";
  if (screen === "result") return "ok";
  if (
    screen === "card_pick" ||
    screen === "drink_pick" ||
    screen === "consult" ||
    screen === "lesson_or_exam" ||
    screen === "upgrade_pick" ||
    screen === "delete_pick" ||
    screen === "change_pick"
  ) {
    return "info";
  }
  return "muted";
}

function scenarioLabel(scenario: string, difficulty: string): string {
  const diff = difficulty.toLowerCase() === "legend" ? "レジェンド" : difficulty;
  return [scenario, diff].filter(Boolean).join(" ");
}

/**
 * Live produce assist panel on the Live page (`produce` bus topic / `GET /api/produce/live`).
 * Shows live run header, Vo/Da/Vi vitals, stamina, P-points, held drinks/items/deck,
 * current screen decision with ranked candidates/deltas, and recent decision log.
 */
export function LiveProduce({
  live,
  exam,
  hideHeader = false,
}: {
  live: ProduceLive | null;
  exam: ExamLive | null;
  hideHeader?: boolean;
}) {
  const pill = live ? statusPill(live.status, live.active, live.dry_run) : { label: "idle", tone: "muted" as Tone };

  const deckCounts = useMemo(() => {
    const map = new Map<string, number>();
    for (const card of live?.deck ?? []) {
      map.set(card, (map.get(card) ?? 0) + 1);
    }
    return [...map.entries()];
  }, [live?.deck]);

  // Recent bus entries omit the options. Refresh the saved comparisons on a new scored
  // step, not on every popup. The current full recommendation fills the gap while loading.
  const scored = live?.recent_steps.findLast(ev => {
    if (ev.screen === "lesson_or_exam" && ev.drink_reserve) return true;
    const rec = ev.recommendation;
    return rec && (rec.score != null || rec.delta_vs_base != null || rec.best || rec.reroll || rec.action === "no_available_choice");
  });
  const detail = useProduceRunDetail(live?.run_id ?? null, scored?.step ?? 0);
  const run = detail.state === "ok" && detail.data.run_id === live?.run_id ? detail.data : null;
  const decision = parseRecommendation(live?.recommendation);

  const recent = useMemo(() => {
    const rows = live?.recent_steps ?? [];
    return [...rows].reverse();
  }, [live?.recent_steps]);

  const hasWeights = useMemo(() => {
    const w = live?.stat_weights;
    if (!w) return false;
    return Math.abs(w.vo - 1) > 0.01 || Math.abs(w.da - 1) > 0.01 || Math.abs(w.vi - 1) > 0.01;
  }, [live?.stat_weights]);

  if (!live || !live.run_id) {
    return (
      <div className="flex h-full min-h-0 flex-col">
        {!hideHeader && (
          <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
            <Sparkles className="size-3.5 shrink-0 text-muted-foreground" />
            <span className="text-[13px] font-semibold">Produce</span>
          </div>
        )}
        <div className="flex flex-1 items-center justify-center">
          <Empty icon={Sparkles}>No produce run</Empty>
        </div>
      </div>
    );
  }

  const staminaPct =
    live.stamina != null && live.max_stamina && live.max_stamina > 0
      ? Math.min(100, Math.max(0, Math.round((live.stamina / live.max_stamina) * 100)))
      : null;
  const staminaBarColor =
    staminaPct == null
      ? "bg-muted-foreground/40"
      : staminaPct < 32
        ? "bg-destructive"
        : staminaPct < 55
          ? "bg-warning"
          : "bg-success";

  const examPhase = live.week <= live.midterm_week ? "中間" : "最終";
  const weeksToExam =
    live.weeks_to_exam != null
      ? live.weeks_to_exam
      : live.week <= live.midterm_week
        ? Math.max(0, live.midterm_week - live.week)
        : Math.max(0, live.total_weeks - live.week);

  return (
    <div className="flex h-full min-h-0 flex-col">
      {!hideHeader && (
        <div className="flex h-9 shrink-0 items-center gap-1.5 border-b px-3">
          <Sparkles className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="text-[13px] font-semibold">Produce</span>
          <span className="min-w-0 truncate text-xs text-muted-foreground">
            {live.idol || "Auto"}
          </span>
          {live.plan && (
            <Badge variant="outline" className="h-5 shrink-0 px-1.5 text-[10px] font-normal">
              {live.plan}
            </Badge>
          )}
          <div className="ml-auto flex shrink-0 items-center gap-1.5">
            {live.guard_blocks > 0 && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="inline-flex items-center gap-0.5 rounded bg-destructive-soft px-1.5 py-0.5 text-[10px] font-medium text-destructive tabular-nums">
                    <ShieldAlert className="size-3" />
                    {live.guard_blocks}
                  </span>
                </TooltipTrigger>
                <TooltipContent>{live.guard_blocks} guard block(s)</TooltipContent>
              </Tooltip>
            )}
            <StatusBadge tone={pill.tone}>
              {live.active && <span className="size-1.5 rounded-full bg-current" />}
              {pill.label}
            </StatusBadge>
          </div>
        </div>
      )}

      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {/* Run header + Week progress */}
        <div className="flex flex-col gap-2 border-b bg-stripe/60 px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs font-semibold">{live.idol || "Auto"}</span>
            <span className="text-[11px] text-muted-foreground">
              {scenarioLabel(live.scenario, live.difficulty)}
            </span>
            {live.plan && (
              <Badge variant="outline" className="h-4.5 px-1.5 text-[10px] font-normal">
                {live.plan}
              </Badge>
            )}
            {live.dry_run && <StatusBadge tone="muted">dry_run</StatusBadge>}
            {live.in_battle && (
              <StatusBadge tone="info">
                <Swords className="size-2.5" /> Battle
              </StatusBadge>
            )}
            {live.final_rank && (
              <Badge className="h-4.5 border-transparent bg-primary-soft px-1.5 text-[10px] font-semibold text-primary tabular-nums">
                {live.final_rank}
                {live.final_score != null ? ` · ${live.final_score.toLocaleString()}` : ""}
              </Badge>
            )}
            {hideHeader && (
              <span className="ml-auto">
                <StatusBadge tone={pill.tone}>
                  {live.active && <span className="size-1.5 rounded-full bg-current" />}
                  {pill.label}
                </StatusBadge>
              </span>
            )}
          </div>

          <div className="flex items-center gap-2 text-xs tabular-nums">
            <span className="font-semibold">
              W{live.week} / {live.total_weeks}
            </span>
            <span className="text-[11px] text-muted-foreground">
              {examPhase}まで {weeksToExam}週
            </span>
            <span className="ml-auto flex items-center gap-1 text-[11px] text-muted-foreground">
              {live.guard_blocks > 0 ? (
                <span className="inline-flex items-center gap-0.5 text-destructive">
                  <ShieldAlert className="size-3" /> {live.guard_blocks}
                </span>
              ) : (
                <span className="inline-flex items-center gap-0.5 text-success">
                  <ShieldCheck className="size-3" /> 0
                </span>
              )}
              {live.step > 0 && <span>· #{live.step}</span>}
            </span>
          </div>

          {/* Stamina + P-points */}
          <div className="grid grid-cols-2 gap-2">
            <div className="flex flex-col gap-1 rounded-md border bg-background px-2 py-1.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="inline-flex items-center gap-1 text-muted-foreground">
                  <Heart className="size-3 text-success" />
                  体力
                </span>
                <span className="font-semibold tabular-nums">
                  {live.stamina != null && live.max_stamina != null
                    ? `${live.stamina}/${live.max_stamina}`
                    : "—"}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={cn("h-full rounded-full", staminaBarColor)}
                  style={{ width: `${staminaPct ?? 0}%` }}
                />
              </div>
            </div>

            <div className="flex flex-col justify-between rounded-md border bg-background px-2 py-1.5">
              <div className="flex items-center justify-between text-[11px]">
                <span className="inline-flex items-center gap-1 text-muted-foreground">
                  <Zap className="size-3 text-warning" />
                  Pポイント
                </span>
                <span className="font-semibold tabular-nums">
                  {live.p_points != null ? live.p_points.toLocaleString() : "—"}
                </span>
              </div>
              <div className="flex items-center justify-between text-[10px] text-muted-foreground tabular-nums">
                <span>Deck {live.deck.length}</span>
                <span>Items {live.items.length}</span>
              </div>
            </div>
          </div>

          {/* Vo / Da / Vi stats */}
          <div className="grid grid-cols-3 gap-1.5">
            {(
              [
                { key: "vo", label: "Vo", color: "bg-vo", text: "text-vo" },
                { key: "da", label: "Da", color: "bg-da", text: "text-da" },
                { key: "vi", label: "Vi", color: "bg-vi", text: "text-vi" },
              ] as const
            ).map(({ key, label, color, text }) => {
              const val = live.stats[key] ?? 0;
              const pct = Math.min(100, Math.round((val / STAT_CAP) * 100));
              const weight = live.stat_weights[key] ?? 1;
              return (
                <div key={key} className="flex flex-col gap-1 rounded-md border bg-background px-2 py-1.5">
                  <div className="flex items-baseline justify-between gap-1">
                    <span className={cn("text-[11px] font-semibold", text)}>{label}</span>
                    <span className="text-xs font-semibold tabular-nums">{val}</span>
                  </div>
                  <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
                    <div className={cn("h-full rounded-full", color)} style={{ width: `${pct}%` }} />
                  </div>
                  {hasWeights && (
                    <span className="text-[10px] text-muted-foreground tabular-nums">
                      ×{weight.toFixed(2)}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* Guard block alert */}
        {live.guard_block && (
          <div className="flex items-start gap-2 border-b bg-destructive-soft px-3 py-2 text-xs text-destructive">
            <ShieldAlert className="mt-0.5 size-3.5 shrink-0" />
            <div className="min-w-0 flex-1">
              <div className="font-semibold">
                Guard blocked{live.guard_block.category ? ` · ${live.guard_block.category}` : ""}
              </div>
              <div className="truncate text-[11px] opacity-90">
                {[live.guard_block.matched_text, live.guard_block.reason].filter(Boolean).join(" — ")}
              </div>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-2 text-xs">
          <span className="text-muted-foreground">{live.active ? "Now" : "Last step"}</span>
          <StatusBadge tone={screenTone(live.screen)}>{screenLabel(live.screen)}</StatusBadge>
          <span className="font-medium [overflow-wrap:anywhere]">{live.planned_tap?.label || decision?.summary || "—"}</span>
          {!live.in_battle && (live.planned_tap?.reason || decision?.reason) && (
            <div className="w-full text-[11px] text-muted-foreground [overflow-wrap:anywhere]">
              {live.planned_tap?.reason || decision?.reason}
            </div>
          )}
        </div>
        <ProduceStopNotice status={live.status} events={live.recent_steps} />
        <ProduceDecisions
          key={live.run_id}
          events={run?.events.length ? run.events : run?.snapshot.history ?? []}
          current={{ step: live.step, week: live.week, screen: live.screen, recommendation: live.recommendation, planned_tap: live.planned_tap }}
          exam={live.active && live.in_battle ? exam : null}
        />

        {/* Held P-Drinks (3 slots) */}
        <div className="flex flex-col gap-1.5 border-b px-3 py-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">
            <CupSoda className="size-3" />
            <span>P-Drinks</span>
            <span className="ml-auto font-normal tabular-nums">
              {live.drinks.length}/{DRINK_SLOTS}
            </span>
          </div>
          <div className="grid grid-cols-3 gap-1.5">
            {Array.from({ length: DRINK_SLOTS }, (_, i) => {
              const drink = live.drinks[i] ?? null;
              return (
                <div
                  key={i}
                  title={drink ?? undefined}
                  className={cn(
                    "truncate rounded-md border px-2 py-1 text-[11px]",
                    drink
                      ? "bg-background font-medium text-foreground"
                      : "border-dashed bg-stripe/50 text-muted-foreground",
                  )}
                >
                  {drink ?? "—"}
                </div>
              );
            })}
          </div>
        </div>

        {/* P-Items */}
        {live.items.length > 0 && (
          <Panel
            id="live.produce.items"
            title="P-Items"
            icon={<Gem className="size-3.5" />}
            summary={<span className="tabular-nums">{live.items.length}</span>}
            defaultOpen={live.items.length <= 6}
          >
            <div className="flex flex-wrap gap-1 px-3 py-2">
              {live.items.map((item, idx) => (
                <Badge key={`${item}-${idx}`} variant="outline" className="h-5 px-1.5 text-[11px] font-normal">
                  {item}
                </Badge>
              ))}
            </div>
          </Panel>
        )}

        {/* Deck */}
        <Panel
          id="live.produce.deck"
          title="Deck"
          icon={<Layers className="size-3.5" />}
          summary={<span className="tabular-nums">{live.deck.length}</span>}
          defaultOpen={false}
        >
          {deckCounts.length > 0 ? (
            <div className="flex flex-wrap gap-1 px-3 py-2">
              {deckCounts.map(([card, count]) => {
                const upgraded = card.endsWith("+");
                return (
                  <span
                    key={card}
                    className={cn(
                      "inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px]",
                      upgraded
                        ? "border-primary/40 bg-primary-soft/50 text-primary"
                        : "bg-background text-foreground",
                    )}
                  >
                    <Layers className="size-2.5 shrink-0 opacity-60" />
                    <span className="max-w-[160px] truncate">{card}</span>
                    {count > 1 && <span className="text-[10px] text-muted-foreground tabular-nums">×{count}</span>}
                  </span>
                );
              })}
            </div>
          ) : (
            <div className="px-3 py-2 text-xs text-muted-foreground">Empty deck</div>
          )}
        </Panel>

        {/* Recent Decision Log */}
        <Panel
          id="live.produce.decisions"
          title="Recent steps"
          icon={<History className="size-3.5" />}
          summary={<span className="tabular-nums">{recent.length}</span>}
          defaultOpen={true}
        >
          {recent.length > 0 ? (
            <div className="flex flex-col divide-y">
              {recent.map((ev, idx) => (
                <RecentStepRow key={`${ev.step ?? idx}-${ev.ts ?? idx}`} ev={ev} />
              ))}
            </div>
          ) : (
            <div className="flex items-center gap-1.5 px-3 py-2 text-xs text-muted-foreground">
              <History className="size-3" /> No decisions yet
            </div>
          )}
        </Panel>
      </ScrollArea>
    </div>
  );
}

function RecentStepRow({ ev }: { ev: ProduceEvent }) {
  const isBlock = ev.event === "guard_blocked";
  const dec = parseRecommendation(ev.recommendation);
  const label = isBlock
    ? [ev.category, ev.matched_text ?? ev.reason].filter(Boolean).join(": ") || "guard_blocked"
    : dec?.summary ?? ev.planned_tap?.label ?? ev.event ?? "—";

  return (
    <div
      className={cn(
        "flex items-center gap-1.5 px-3 py-1.5 text-[11px]",
        isBlock && "bg-destructive-soft/70 text-destructive",
      )}
    >
      <span className="w-7 shrink-0 text-[10px] text-muted-foreground tabular-nums">
        {ev.step != null ? `#${ev.step}` : "—"}
      </span>
      <span className="w-7 shrink-0 text-[10px] text-muted-foreground tabular-nums">
        {ev.week != null ? `W${ev.week}` : ""}
      </span>
      <StatusBadge tone={isBlock ? "warn" : screenTone(ev.screen)}>
        {isBlock ? "Block" : screenLabel(ev.screen)}
      </StatusBadge>
      <span className="min-w-0 flex-1 truncate" title={label}>
        {label}
      </span>
      {dec?.delta != null ? (
        <span
          className={cn(
            "shrink-0 font-semibold tabular-nums",
            dec.delta > 0 ? "text-success" : dec.delta < 0 ? "text-destructive" : "text-muted-foreground",
          )}
        >
          {fmtDelta(dec.delta)}
        </span>
      ) : dec?.score != null ? (
        <span className="shrink-0 font-semibold text-primary tabular-nums">{dec.score.toFixed(1)}</span>
      ) : null}
    </div>
  );
}
