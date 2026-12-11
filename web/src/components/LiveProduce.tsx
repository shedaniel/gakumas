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
import type { ProduceEvent, ProduceLive } from "@/lib/produce";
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

type ParsedDecision = {
  summary: string;
  delta: number | null;
  score: number | null;
  reason: string | null;
};

type RankedOption = {
  label: string;
  sub: string | null;
  delta: number | null;
  score: number | null;
  winRate: number | null;
  chosen: boolean;
};

const asNum = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const asStr = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null);

function parseDecision(rec: Record<string, unknown> | null | undefined): ParsedDecision | null {
  if (!rec || typeof rec !== "object") return null;

  const best = rec.best && typeof rec.best === "object" ? (rec.best as Record<string, unknown>) : null;
  if (best) {
    const kind = asStr(best.kind) ?? "consult";
    const target = asStr(best.target);
    return {
      summary: target ? `${kind}: ${target}` : kind,
      delta: asNum(best.delta_vs_base),
      score: null,
      reason: asStr(best.reason),
    };
  }

  if ("pick" in rec) {
    const pick = asStr(rec.pick);
    return {
      summary: pick ? `Pick ${pick}` : "Skip",
      delta: asNum(rec.delta_vs_base),
      score: asNum(rec.mean_score),
      reason: asStr(rec.reason),
    };
  }

  if ("upgrade" in rec) {
    return {
      summary: `Upgrade ${asStr(rec.upgrade) ?? "—"}`,
      delta: asNum(rec.delta_vs_base),
      score: null,
      reason: asStr(rec.reason),
    };
  }

  if ("delete" in rec) {
    const del = asStr(rec.delete);
    return {
      summary: del ? `Delete ${del}` : "Skip delete",
      delta: asNum(rec.delta_vs_base),
      score: null,
      reason: asStr(rec.reason),
    };
  }

  if ("change" in rec) {
    const ch = asStr(rec.change);
    return {
      summary: ch ? `Change ${ch}` : "Skip change",
      delta: asNum(rec.delta_vs_base),
      score: null,
      reason: asStr(rec.reason),
    };
  }

  const kind = asStr(rec.kind);
  if (kind) {
    const stat = asStr(rec.stat);
    const label = asStr(rec.label);
    return {
      summary: [kind, stat?.toUpperCase(), label].filter(Boolean).join(" · "),
      delta: asNum(rec.delta_vs_base),
      score: asNum(rec.score),
      reason: asStr(rec.reason),
    };
  }

  const action = asStr(rec.action);
  if (action) {
    const detail = asStr(rec.choice) ?? asStr(rec.label) ?? (asStr(rec.rank) ? `Rank ${asStr(rec.rank)}` : null);
    return {
      summary: detail ? `${action}: ${detail}` : action,
      delta: asNum(rec.delta_vs_base),
      score: asNum(rec.score),
      reason: asStr(rec.reason),
    };
  }

  return null;
}

function parseRankedOptions(rec: Record<string, unknown> | null | undefined): RankedOption[] {
  if (!rec || typeof rec !== "object") return [];
  const rawList = Array.isArray(rec.ranked)
    ? rec.ranked
    : Array.isArray(rec.options)
      ? rec.options
      : null;
  if (!rawList || rawList.length === 0) return [];

  const bestObj = rec.best && typeof rec.best === "object" ? (rec.best as Record<string, unknown>) : null;
  const chosenName =
    asStr(rec.pick) ??
    asStr(rec.upgrade) ??
    asStr(rec.delete) ??
    asStr(rec.change) ??
    asStr(bestObj?.target) ??
    asStr(bestObj?.kind) ??
    asStr(rec.kind);

  const out: RankedOption[] = [];
  for (let i = 0; i < rawList.length && out.length < 8; i++) {
    const item = rawList[i];
    if (!item || typeof item !== "object") continue;
    const row = item as Record<string, unknown>;

    // Card / drink / upgrade / delete / change evaluation row
    if ("candidate" in row) {
      const cand = asStr(row.candidate);
      const replaced = asStr(row.replaced);
      const sub = replaced ? `replace ${replaced}` : null;
      const isChosen = (cand !== null && cand === chosenName) || (cand === null && "pick" in rec && rec.pick === null);
      out.push({
        label: cand ?? "Skip",
        sub,
        delta: asNum(row.delta_vs_base),
        score: asNum(row.mean_score),
        winRate: asNum(row.win_rate_vs_base),
        chosen: isChosen || i === 0,
      });
      continue;
    }

    // Week schedule or consult action row
    const kind = asStr(row.kind);
    if (kind) {
      const target = asStr(row.target);
      const stat = asStr(row.stat);
      const sp = row.sp === true;
      const price = asNum(row.price);
      const label = target
        ? `${kind}: ${target}`
        : [sp ? "SP" : null, kind, stat?.toUpperCase()].filter(Boolean).join(" ");
      const subParts = [price != null ? `${price}P` : null, asStr(row.reason)].filter(Boolean);
      const isChosen =
        (target != null && target === chosenName) ||
        (bestObj != null && kind === asStr(bestObj.kind) && target === asStr(bestObj.target)) ||
        (stat != null && kind === asStr(rec.kind) && stat === asStr(rec.stat)) ||
        i === 0;
      out.push({
        label,
        sub: subParts.length > 0 ? subParts.join(" · ") : null,
        delta: asNum(row.delta_vs_base),
        score: asNum(row.score),
        winRate: null,
        chosen: isChosen,
      });
    }
  }
  return out;
}

/**
 * Live produce assist panel on the Live page (`produce` bus topic / `GET /api/produce/live`).
 * Shows live run header, Vo/Da/Vi vitals, stamina, P-points, held drinks/items/deck,
 * current screen decision with ranked candidates/deltas, and recent decision log.
 */
export function LiveProduce({
  live,
  hideHeader = false,
}: {
  live: ProduceLive | null;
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

  const decision = useMemo(() => parseDecision(live?.recommendation), [live?.recommendation]);
  const ranked = useMemo(() => parseRankedOptions(live?.recommendation), [live?.recommendation]);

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

        {/* Current Decision & Ranked Candidates */}
        <div className="flex flex-col gap-2 border-b px-3 py-2.5">
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] font-semibold tracking-wide text-muted-foreground uppercase">
              Decision
            </span>
            {live.screen && <StatusBadge tone={screenTone(live.screen)}>{screenLabel(live.screen)}</StatusBadge>}
            {decision?.delta != null && (
              <span
                className={cn(
                  "ml-auto text-xs font-semibold tabular-nums",
                  decision.delta > 0
                    ? "text-success"
                    : decision.delta < 0
                      ? "text-destructive"
                      : "text-muted-foreground",
                )}
              >
                {fmtDelta(decision.delta)}
              </span>
            )}
            {decision?.delta == null && decision?.score != null && (
              <span className="ml-auto text-xs font-semibold text-primary tabular-nums">
                {decision.score.toFixed(1)}
              </span>
            )}
          </div>

          {decision || live.planned_tap ? (
            <div className="flex flex-col gap-1">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <span className="min-w-0 truncate font-medium">
                  {decision?.summary ?? live.planned_tap?.label ?? "—"}
                </span>
                {live.planned_tap?.label && decision?.summary !== live.planned_tap.label && (
                  <span className="shrink-0 truncate text-[11px] text-muted-foreground">
                    → {live.planned_tap.label}
                  </span>
                )}
              </div>
              {(decision?.reason || live.planned_tap?.reason) && (
                <div className="truncate text-[11px] text-muted-foreground" title={decision?.reason ?? live.planned_tap?.reason}>
                  {decision?.reason ?? live.planned_tap?.reason}
                </div>
              )}
            </div>
          ) : (
            <div className="text-xs text-muted-foreground">Waiting for screen</div>
          )}

          {ranked.length > 0 && (
            <div className="mt-0.5 flex flex-col divide-y overflow-hidden rounded-md border">
              {ranked.map((opt, idx) => (
                <div
                  key={`${opt.label}-${idx}`}
                  className={cn(
                    "flex items-center gap-2 px-2 py-1 text-xs",
                    opt.chosen ? "bg-primary-soft/60 font-medium" : "bg-background",
                  )}
                >
                  <span className="w-4 shrink-0 text-[10px] text-muted-foreground tabular-nums">
                    #{idx + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate">{opt.label}</div>
                    {opt.sub && <div className="truncate text-[10px] text-muted-foreground">{opt.sub}</div>}
                  </div>
                  {opt.delta != null ? (
                    <span
                      className={cn(
                        "shrink-0 text-[11px] font-semibold tabular-nums",
                        opt.delta > 0
                          ? "text-success"
                          : opt.delta < 0
                            ? "text-destructive"
                            : "text-muted-foreground",
                      )}
                    >
                      {fmtDelta(opt.delta)}
                    </span>
                  ) : opt.score != null ? (
                    <span className="shrink-0 text-[11px] font-semibold text-primary tabular-nums">
                      {opt.score.toFixed(1)}
                    </span>
                  ) : null}
                  {opt.winRate != null && (
                    <span className="w-9 shrink-0 text-right text-[10px] text-muted-foreground tabular-nums">
                      {Math.round(opt.winRate * 100)}%
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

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
          title="Decisions"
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
  const dec = parseDecision(ev.recommendation);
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
