import { ProduceWeekly } from "@/components/ProduceWeekly";
import { ProduceTiming } from "@/components/ProduceTiming";
import { ProduceInventory } from "@/components/Inventory";
import {
  Activity,
  CloudOff,
  Compass,
  Heart,
  History,
  Loader2,
  PanelLeft,
  Play,
  RotateCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Trophy,
  X,
  Zap,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, Panel, StatusBadge, type Tone } from "@/components/common";
import { ProduceDecisions, ProduceStopNotice } from "@/components/ProduceDecisions";
import { describeStep } from "@/lib/produceDecision";
import type { ExamLive } from "@/lib/exam";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  accountGuardCapabilityKind,
  formatDenyCounts,
  useProduceRunDetail,
  useProduceRuns,
  type ProduceEvent,
  type ProduceLive,
  type ProduceGuardEntry,
  type ProduceRunDetail,
  type ProduceRunSummary,
} from "@/lib/produce";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";
import type { ViewProps } from "./index";

const STAT_CAP = 3000;

const dateFmt = new Intl.DateTimeFormat("ja-JP", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const timeFmt = new Intl.DateTimeFormat("ja-JP", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

const fmtDate = (t: number | null | undefined) => (t ? dateFmt.format(new Date(t * 1000)) : "—");
const fmtTime = (t: number | null | undefined) => (t ? timeFmt.format(new Date(t * 1000)) : "—");
const fmtDelta = (n: number) => (n > 0 ? `+${n.toFixed(1)}` : n < 0 ? `−${Math.abs(n).toFixed(1)}` : "±0.0");

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

function runStatusPill(status: string, dryRun: boolean): { label: string; tone: Tone } {
  switch (status) {
    case "done":
      return { label: "done", tone: "ok" };
    case "running":
      return { label: "running", tone: "info" };
    case "dry_run":
    case "dry_run_done":
      return { label: "dry_run", tone: "info" };
    case "guard_blocked":
      return { label: "guard_blocked", tone: "warn" };
    case "failed":
      return { label: "failed", tone: "warn" };
    default:
      if (dryRun) return { label: "dry_run", tone: "muted" };
      return { label: status || "unknown", tone: "muted" };
  }
}

function screenTone(screen: string | null | undefined): Tone {
  if (screen === "danger") return "warn";
  if (screen === "result") return "ok";
  if (screen === "card_pick" || screen === "drink_pick" || screen === "consult" || screen === "lesson_or_exam") {
    return "info";
  }
  return "muted";
}

/**
 * Produce (`#/produce`): M4 定期公演『初』 レジェンド run browser, quick-launch bar,
 * weekly Vo/Da/Vi/Stamina/P-points header, deck & P-drinks, guard audit, and step timeline.
 */
export function ProducePage({ gw }: ViewProps) {
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);
  const runsLoad = useProduceRuns(tick);
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "produce.main" : "produce.main.narrow";
  const layout = useStoredLayout(layoutId);
  const listRef = usePanelRef();

  const [storedRunId, setStoredRunId] = useStored<string>("produce.run", "");
  const [runFilter, setRunFilter] = useStored<"all" | "done" | "live" | "shadow">("produce.filter", "all");
  const [runQuery, setRunQuery] = useStored<string>("produce.search", "");

  const runs = runsLoad.state === "ok" ? runsLoad.data : [];

  const filteredRuns = useMemo(() => {
    const q = runQuery.trim().toLowerCase();
    return runs.filter((r) => {
      if (runFilter === "done" && r.status !== "done" && !(r.final_score != null && r.final_score > 0)) return false;
      if (runFilter === "live" && r.dry_run) return false;
      if (runFilter === "shadow" && r.ag_denies <= 0) return false;
      if (q) {
        const hay = `${r.idol} ${r.run_id} ${r.plan} ${r.final_rank ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [runs, runFilter, runQuery]);

  const activeRunId = useMemo(() => {
    if (runs.length === 0) return null;
    if (storedRunId && runs.some((r) => r.run_id === storedRunId)) return storedRunId;
    return filteredRuns[0]?.run_id ?? runs[0].run_id;
  }, [runs, filteredRuns, storedRunId]);

  const selectRun = (runId: string) => {
    setStoredRunId(runId);
    if (!filteredRuns.some((r) => r.run_id === runId)) {
      setRunFilter("all");
      setRunQuery("");
    }
  };

  const detailLoad = useProduceRunDetail(activeRunId, tick);

  // Auto-refresh when a produce action finishes, and poll while produce-play runs and tab is visible.
  const runState = gw.run?.state;
  const runProc = gw.run?.proc;
  useEffect(() => {
    if (runState && runState !== "running" && runProc?.startsWith("produce-")) {
      setTick((t) => t + 1);
    }
  }, [runState, runProc]);

  useEffect(() => {
    if (runState !== "running" || !runProc?.startsWith("produce-")) return;
    const id = window.setInterval(() => {
      if (!document.hidden) setTick((t) => t + 1);
    }, 3000);
    const onVis = () => {
      if (!document.hidden) setTick((t) => t + 1);
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [runState, runProc]);

  const actionsUp = Boolean(gw.layers.actions);
  const busy = gw.run?.state === "running";
  const canRun = actionsUp && !busy;
  const runTip = !actionsUp ? "Actions service offline" : busy ? `Running ${gw.run?.label ?? ""}` : null;

  const launchScout = () => {
    if (!canRun) return;
    gw.runAction("produce-scout", {});
  };

  const launchDryRun = () => {
    if (!canRun) return;
    gw.runAction("produce-play", { scenario: "初", difficulty: "legend", dry_run: "1" });
  };

  const latestStep = gw.run?.steps.at(-1);

  const listPane = (
    <div className="flex h-full min-h-0 flex-col bg-sidebar">
      {/* Header (36 px) */}
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2.5">
        <Sparkles className="size-3.5 shrink-0 text-primary" />
        <span className="text-[13px] font-semibold">Produce</span>
        {runsLoad.state === "ok" && (
          <span className="text-xs text-muted-foreground tabular-nums">
            {filteredRuns.length === runs.length ? runs.length : `${filteredRuns.length}/${runs.length}`}
          </span>
        )}
        <div className="ml-auto flex items-center gap-0.5">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon"
                variant="ghost"
                aria-label="Reload"
                className="size-7 text-muted-foreground"
                onClick={reload}
              >
                <RotateCw
                  className={cn(
                    "size-3.5",
                    runsLoad.state === "loading" && "animate-spin motion-reduce:animate-none",
                  )}
                />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Reload</TooltipContent>
          </Tooltip>
        </div>
      </div>

      {/* Quick-launch bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b bg-background/60 p-2">
        <ActionButton
          size="sm"
          variant="outline"
          className="h-7 flex-1 px-2 text-xs"
          disabled={!canRun}
          reason={runTip}
          onClick={launchScout}
        >
          <Compass data-icon="inline-start" />
          Scout Screen
        </ActionButton>
        <ActionButton
          size="sm"
          variant="default"
          className="h-7 flex-1 px-2 text-xs"
          disabled={!canRun}
          reason={runTip}
          onClick={launchDryRun}
        >
          <Play data-icon="inline-start" />
          Dry-Run 初 Legend
        </ActionButton>
      </div>

      {/* Live active-run strip */}
      {busy && gw.run && (
        <div className="flex shrink-0 flex-col gap-1 border-b bg-primary-soft/60 px-2.5 py-2 text-xs">
          <div className="flex items-center gap-1.5">
            <Loader2 className="size-3.5 shrink-0 animate-spin text-primary motion-reduce:animate-none" />
            <span className="min-w-0 flex-1 truncate font-medium text-foreground">{gw.run.label}</span>
            <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">
              {gw.run.steps.length} steps
            </span>
            <Button
              size="sm"
              variant="destructive"
              className="h-6 px-2 text-[11px]"
              onClick={() => gw.cancelAction()}
            >
              <Square data-icon="inline-start" />
              Cancel
            </Button>
          </div>
          {latestStep && (
            <p className="m-0 truncate text-[11px] text-muted-foreground" title={latestStep.text}>
              {latestStep.text}
            </p>
          )}
        </div>
      )}

      {/* Filter & search bar */}
      <div className="flex shrink-0 flex-col gap-1.5 border-b px-2 py-1.5">
        <ToggleGroup
          type="single"
          variant="outline"
          size="sm"
          spacing={0}
          aria-label="Run filter"
          value={runFilter}
          onValueChange={(v) => v && setRunFilter(v as "all" | "done" | "live" | "shadow")}
          className="w-full"
        >
          {(
            [
              ["all", "All"],
              ["done", "Done"],
              ["live", "Live"],
              ["shadow", "Shadow"],
            ] as const
          ).map(([val, label]) => (
            <ToggleGroupItem
              key={val}
              value={val}
              className="h-6 flex-1 px-1.5 text-[11px] data-[state=on]:bg-accent data-[state=on]:font-semibold"
            >
              {label}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={runQuery}
            onChange={(e) => setRunQuery(e.target.value)}
            placeholder="Idol or run ID"
            aria-label="Search runs"
            className="h-7 bg-background pr-6 pl-7 text-xs"
          />
          {runQuery && (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label="Clear search"
                  onClick={() => setRunQuery("")}
                  className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                >
                  <X className="size-3" />
                </button>
              </TooltipTrigger>
              <TooltipContent>Clear</TooltipContent>
            </Tooltip>
          )}
        </div>
      </div>

      {/* Runs list */}
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {runsLoad.state === "loading" && runs.length === 0 && (
          <Empty icon={Loader2} spin>
            Loading
          </Empty>
        )}
        {runsLoad.state === "error" && <Empty icon={CloudOff}>Runs unavailable</Empty>}
        {runsLoad.state === "ok" && runs.length === 0 && <Empty icon={Sparkles}>No runs</Empty>}
        {runsLoad.state === "ok" && runs.length > 0 && filteredRuns.length === 0 && (
          <Empty icon={Search}>No matching runs</Empty>
        )}
        {filteredRuns.length > 0 && (
          <div className="flex flex-col gap-0.5 p-1.5">
            {filteredRuns.map((run) => (
              <RunListRow
                key={run.run_id}
                run={run}
                selected={run.run_id === activeRunId}
                onSelect={() => setStoredRunId(run.run_id)}
              />
            ))}
          </div>
        )}
      </ScrollArea>
    </div>
  );

  const detailPane = (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* Detail header (36 px) */}
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2.5">
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="icon"
              variant="ghost"
              aria-label="Runs list"
              className="size-7 text-muted-foreground"
              onClick={() => toggle(listRef.current)}
            >
              <PanelLeft className="size-3.5" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Runs list</TooltipContent>
        </Tooltip>

        {detailLoad.state === "ok" ? (
          <DetailHeaderBar detail={detailLoad.data} onSelectRun={selectRun} />
        ) : (
          <span className="text-[13px] font-semibold text-muted-foreground">Run Detail</span>
        )}

        <div className="ml-auto flex items-center gap-1">
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon"
                variant="ghost"
                aria-label="Reload detail"
                className="size-7 text-muted-foreground"
                onClick={reload}
              >
                <RotateCw
                  className={cn(
                    "size-3.5",
                    detailLoad.state === "loading" && "animate-spin motion-reduce:animate-none",
                  )}
                />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Reload</TooltipContent>
          </Tooltip>
        </div>
      </div>

      {/* Detail body */}
      <div className="min-h-0 flex-1 overflow-hidden">
        {runsLoad.state === "ok" && runs.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center">
            <Empty icon={Sparkles}>No produce runs yet</Empty>
            <p className="m-0 max-w-xs text-xs text-muted-foreground">
              Run Scout Screen or Dry-Run 初 Legend to record a produce run.
            </p>
            <div className="flex items-center gap-2">
              <ActionButton
                size="sm"
                variant="outline"
                className="h-7 px-2.5 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={launchScout}
              >
                <Compass data-icon="inline-start" />
                Scout Screen
              </ActionButton>
              <ActionButton
                size="sm"
                variant="default"
                className="h-7 px-2.5 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={launchDryRun}
              >
                <Play data-icon="inline-start" />
                Dry-Run 初 Legend
              </ActionButton>
            </div>
          </div>
        ) : detailLoad.state === "loading" ? (
          <Empty icon={Loader2} spin>
            Loading
          </Empty>
        ) : detailLoad.state === "error" ? (
          <Empty icon={CloudOff}>Run unavailable</Empty>
        ) : detailLoad.state === "ok" ? (
          <RunDetailBody key={detailLoad.data.run_id} detail={detailLoad.data}
            live={gw.produceLive?.run_id === detailLoad.data.run_id ? gw.produceLive : null}
            exam={gw.produceLive?.active && gw.produceLive.in_battle && gw.produceLive.run_id === detailLoad.data.run_id ? gw.examLive : null} />
        ) : (
          <Empty icon={Sparkles}>Select a run</Empty>
        )}
      </div>
    </div>
  );

  return (
    <ResizablePanelGroup
      key={layoutId}
      id={layoutId}
      orientation={wide ? "horizontal" : "vertical"}
      {...layout}
      className="h-full min-h-0 w-full"
    >
      <ResizablePanel
        id="produce-list"
        panelRef={listRef}
        defaultSize={wide ? 300 : 240}
        minSize={wide ? 240 : 140}
        maxSize={wide ? 460 : 420}
        groupResizeBehavior="preserve-pixel-size"
        collapsible
      >
        {listPane}
      </ResizablePanel>
      <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(listRef.current)} />
      <ResizablePanel id="produce-detail" minSize={wide ? 360 : 220}>
        {detailPane}
      </ResizablePanel>
    </ResizablePanelGroup>
  );
}

function RunListRow({
  run,
  selected,
  onSelect,
}: {
  run: ProduceRunSummary;
  selected: boolean;
  onSelect: () => void;
}) {
  const pill = runStatusPill(run.status, run.dry_run);
  const shadowTip = formatDenyCounts(run.ag_deny_counts);
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        "flex w-full flex-col gap-1 rounded-md px-2.5 py-2 text-left transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
        selected ? "bg-accent text-foreground" : "hover:bg-sidebar-accent/70 text-foreground",
      )}
    >
      <div className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 truncate text-xs font-semibold">
          {run.idol || "Auto"}
        </span>
        {run.is_pb && (
          <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-success-soft px-1 py-0.5 text-[10px] font-semibold text-success">
            PB
          </span>
        )}
        {run.ag_denies > 0 && (
          <span
            className="inline-flex shrink-0 items-center gap-0.5 rounded bg-warning/15 px-1 py-0.5 text-[10px] font-medium text-warning tabular-nums"
            title={shadowTip ? `Shadow denies: ${shadowTip}` : `${run.ag_denies} shadow deny(s)`}
          >
            <ShieldAlert className="size-3" />
            {run.ag_denies}
          </span>
        )}
        {run.guard_blocks > 0 && (
          <span
            className="inline-flex shrink-0 items-center gap-0.5 rounded bg-destructive-soft px-1 py-0.5 text-[10px] font-medium text-destructive tabular-nums"
            title={`${run.guard_blocks} guard block(s)`}
          >
            <ShieldAlert className="size-3" />
            {run.guard_blocks}
          </span>
        )}
        <StatusBadge tone={pill.tone}>{pill.label}</StatusBadge>
      </div>
      <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground tabular-nums">
        <span className="truncate">
          {run.scenario} {run.difficulty}
        </span>
        <span>
          W{run.week}/{run.max_weeks}
        </span>
        {run.segments > 1 && <span>{run.segments} segs</span>}
        {run.final_score != null && run.final_score > 0 ? (
          <span className="font-medium text-foreground">
            {run.final_rank ? `${run.final_rank} ` : ""}
            {run.final_score.toLocaleString()}
          </span>
        ) : (
          <span>{run.steps_count} steps</span>
        )}
        {!run.is_pb && run.pb_delta != null && run.pb_delta < 0 && (
          <span className="text-muted-foreground">−{Math.abs(run.pb_delta).toLocaleString()}</span>
        )}
        <span className="ml-auto shrink-0">{fmtDate(run.updated ?? run.started)}</span>
      </div>
    </button>
  );
}

function DetailHeaderBar({
  detail,
  onSelectRun,
}: {
  detail: ProduceRunDetail;
  onSelectRun: (runId: string) => void;
}) {
  const { summary } = detail;
  const pill = runStatusPill(summary.status, summary.dry_run);
  const shadowDenies = detail.account_guard_summary?.denies ?? summary.ag_denies;
  const shadowTip = formatDenyCounts(detail.account_guard_summary?.deny_counts ?? summary.ag_deny_counts);

  return (
    <div className="flex min-w-0 items-center gap-1.5 overflow-hidden">
      <span className="truncate text-[13px] font-semibold">{summary.idol || "Auto"}</span>
      <span className="shrink-0 text-xs text-muted-foreground">
        {summary.scenario} {summary.difficulty}
      </span>
      {summary.plan && (
        <Badge variant="outline" className="h-5 shrink-0 px-1.5 text-[11px] font-normal">
          {summary.plan}
        </Badge>
      )}
      <StatusBadge tone={pill.tone}>{pill.label}</StatusBadge>
      {summary.dry_run && pill.label !== "dry_run" && (
        <StatusBadge tone="muted">dry_run</StatusBadge>
      )}
      {summary.segments > 1 && (
        <Badge variant="outline" className="h-5 shrink-0 px-1.5 text-[11px] font-normal tabular-nums">
          {summary.segments} segs
        </Badge>
      )}
      {summary.final_rank && (
        <Badge className="h-5 shrink-0 border-transparent bg-primary-soft px-1.5 text-[11px] font-semibold text-primary tabular-nums">
          {summary.final_rank}
          {summary.final_score != null ? ` · ${summary.final_score.toLocaleString()}` : ""}
        </Badge>
      )}
      {summary.is_pb && (
        <Badge className="h-5 shrink-0 gap-1 border-transparent bg-success-soft px-1.5 text-[11px] font-semibold text-success">
          <Trophy className="size-3" />
          PB
        </Badge>
      )}
      {!summary.is_pb && summary.pb_delta != null && summary.idol_pb_run_id && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              onClick={() => onSelectRun(summary.idol_pb_run_id!)}
              className="inline-flex h-5 shrink-0 items-center rounded border px-1.5 text-[11px] font-medium text-muted-foreground tabular-nums transition-colors hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              {summary.pb_delta < 0
                ? `−${Math.abs(summary.pb_delta).toLocaleString()} vs PB`
                : `+${summary.pb_delta.toLocaleString()} vs PB`}
            </button>
          </TooltipTrigger>
          <TooltipContent className="tabular-nums">
            PB: {summary.idol_pb_rank ? `${summary.idol_pb_rank} ` : ""}
            {summary.idol_pb_score?.toLocaleString() ?? "—"}
          </TooltipContent>
        </Tooltip>
      )}
      {shadowDenies > 0 && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Badge className="h-5 shrink-0 gap-1 border-transparent bg-warning/15 px-1.5 text-[11px] font-medium text-warning tabular-nums">
              <ShieldAlert className="size-3" />
              {shadowDenies}
            </Badge>
          </TooltipTrigger>
          <TooltipContent>
            {shadowTip ? `Shadow denies: ${shadowTip}` : `${shadowDenies} shadow deny(s)`}
          </TooltipContent>
        </Tooltip>
      )}
    </div>
  );
}

function RunDetailBody({ detail, exam, live }: { detail: ProduceRunDetail; exam: ExamLive | null; live: ProduceLive | null }) {
  const { summary, snapshot, events } = detail;
  const [guardFilter, setGuardFilter] = useState<"all" | "blocked" | "shadow">("all");

  const timeline: ProduceEvent[] = useMemo(() => {
    if (events.length > 0) return events;
    return snapshot.history;
  }, [events, snapshot.history]);

  const { blockedEntries, shadowEntries, allowedEntries } = useMemo(() => {
    const blocked: ProduceGuardEntry[] = [];
    const shadow: ProduceGuardEntry[] = [];
    const allowed: ProduceGuardEntry[] = [];

    for (const entry of snapshot.guard_audit) {
      if (entry.decision === "block" || entry.event === "guard_blocked") {
        blocked.push(entry);
      } else if (entry.account_guard?.allowed === false) {
        shadow.push(entry);
      } else {
        allowed.push(entry);
      }
    }

    // Include guard_blocked events from JSONL if not already present in guard_audit
    for (const ev of timeline) {
      if (ev.event === "guard_blocked") {
        const dup = blocked.some(
          (b) =>
            b.category === ev.category &&
            b.matched_text === ev.matched_text &&
            b.reason === ev.reason,
        );
        if (!dup) {
          blocked.push({
            ts: ev.ts,
            decision: "block",
            event: "guard_blocked",
            category: ev.category,
            matched_text: ev.matched_text,
            reason: ev.reason,
            block_reason: null,
            label: ev.label,
            tap_reason: ev.tap_reason,
            in_consult_shop: null,
            screen_summary: null,
            account_guard: null,
          });
        }
      }
    }

    if (snapshot.guard_block && blocked.length === 0) {
      blocked.push({ ...snapshot.guard_block, decision: "block" });
    }

    return { blockedEntries: blocked, shadowEntries: shadow, allowedEntries: allowed };
  }, [snapshot.guard_audit, snapshot.guard_block, timeline]);

  const agSummary = detail.account_guard_summary;
  const agMode = agSummary?.mode ?? summary.ag_mode;
  const agDenyEntries = useMemo(() => {
    const counts = agSummary?.deny_counts ?? summary.ag_deny_counts;
    return Object.entries(counts)
      .filter(([, n]) => n > 0)
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [agSummary?.deny_counts, summary.ag_deny_counts]);
  const campaignDenies = agSummary?.denies ?? summary.ag_denies;
  const campaignChecks = agSummary?.checks ?? summary.ag_checks;
  const hasGuardEntries = blockedEntries.length > 0 || shadowEntries.length > 0 || allowedEntries.length > 0;
  const showBlocked = guardFilter === "all" || guardFilter === "blocked";
  const showShadow = guardFilter === "all" || guardFilter === "shadow";
  const showAllowed = guardFilter === "all";

  const staminaPct =
    summary.stamina != null && summary.max_stamina && summary.max_stamina > 0
      ? Math.min(100, Math.max(0, Math.round((summary.stamina / summary.max_stamina) * 100)))
      : null;

  return (
    <ScrollArea className="h-full [&_[data-slot=scroll-area-viewport]>div]:!block">
      <div className="flex flex-col">
        {/* Weekly Vo / Da / Vi / Stamina / P-points header */}
        <div className="grid grid-cols-2 gap-2 border-b bg-stripe/60 p-3 sm:grid-cols-3 lg:grid-cols-6">
          <MetricCard
            label="Week"
            value={`W${summary.week}/${summary.max_weeks}`}
            sub={`Midterm W${snapshot.midterm_week}`}
            icon={<Activity className="size-3.5 text-primary" />}
          />
          <StatCard label="Vo" value={summary.stats.vo} colorClass="text-vo" barClass="bg-vo" />
          <StatCard label="Da" value={summary.stats.da} colorClass="text-da" barClass="bg-da" />
          <StatCard label="Vi" value={summary.stats.vi} colorClass="text-vi" barClass="bg-vi" />
          <div className="flex flex-col gap-1 rounded-md border bg-background px-2.5 py-2">
            <div className="flex items-center justify-between text-[11px] text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <Heart className="size-3 text-st-stamina" />
                Stamina
              </span>
              {staminaPct != null && <span className="tabular-nums">{staminaPct}%</span>}
            </div>
            <div className="text-sm font-semibold tabular-nums">
              {summary.stamina != null ? summary.stamina : "—"}
              <span className="text-xs font-normal text-muted-foreground">
                /{summary.max_stamina ?? "—"}
              </span>
            </div>
            <div className="h-1 w-full overflow-hidden rounded-full bg-secondary">
              <div
                className="h-full rounded-full bg-st-stamina"
                style={{ width: `${staminaPct ?? 0}%` }}
              />
            </div>
          </div>
          <MetricCard
            label="P-Points"
            value={summary.p_points != null ? `${summary.p_points} P` : "—"}
            sub={fmtDate(summary.updated ?? summary.started)}
            icon={<Zap className="size-3.5 text-warning" />}
          />
        </div>

        <ProduceStopNotice status={summary.status} events={timeline} />
        <ProduceTiming timing={detail.timing} />
        <ProduceWeekly live={live} detail={detail} />
        <ProduceDecisions events={timeline} exam={exam} />

        <ProduceInventory run={snapshot} exam={exam} />

        {/* Guard Audit */}
        <Panel
          id="produce.guard"
          title="Guard Audit"
          icon={
            blockedEntries.length > 0 ? (
              <ShieldAlert className="text-destructive" />
            ) : shadowEntries.length > 0 || campaignDenies > 0 ? (
              <ShieldAlert className="text-warning" />
            ) : (
              <ShieldCheck className="text-success" />
            )
          }
          summary={
            <span className="inline-flex items-center gap-1.5">
              {agMode && (
                <Badge variant="outline" className="h-5 px-1.5 text-[10px] font-normal">
                  {agMode}
                </Badge>
              )}
              {blockedEntries.length > 0 && (
                <StatusBadge tone="warn">{blockedEntries.length} blocked</StatusBadge>
              )}
              {shadowEntries.length > 0 && (
                <Badge className="h-5 border-transparent bg-warning/15 px-1.5 text-[11px] font-medium text-warning tabular-nums">
                  {shadowEntries.length} shadow
                </Badge>
              )}
              {blockedEntries.length === 0 && shadowEntries.length === 0 && (
                <StatusBadge tone="ok">0 blocked · {allowedEntries.length} ok</StatusBadge>
              )}
            </span>
          }
        >
          {!hasGuardEntries && campaignChecks === 0 ? (
            <Empty icon={ShieldCheck}>No guard events</Empty>
          ) : (
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <ToggleGroup
                  type="single"
                  variant="outline"
                  size="sm"
                  spacing={0}
                  aria-label="Guard entries filter"
                  value={guardFilter}
                  onValueChange={(v) => v && setGuardFilter(v as "all" | "blocked" | "shadow")}
                >
                  <ToggleGroupItem value="all" className="h-6 px-2 text-[11px] data-[state=on]:bg-accent data-[state=on]:font-semibold">
                    All ({blockedEntries.length + shadowEntries.length + allowedEntries.length})
                  </ToggleGroupItem>
                  <ToggleGroupItem value="blocked" className="h-6 px-2 text-[11px] data-[state=on]:bg-accent data-[state=on]:font-semibold">
                    Blocked ({blockedEntries.length})
                  </ToggleGroupItem>
                  <ToggleGroupItem value="shadow" className="h-6 px-2 text-[11px] data-[state=on]:bg-accent data-[state=on]:font-semibold">
                    Shadow ({shadowEntries.length})
                  </ToggleGroupItem>
                </ToggleGroup>

                {campaignChecks > 0 && (
                  <div className="ml-auto flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground tabular-nums">
                    <span>
                      {agSummary && (agSummary.segments ?? 1) > 1
                        ? `Campaign: ${campaignDenies}/${campaignChecks} (${shadowEntries.length}/${summary.ag_checks} seg)`
                        : `${campaignDenies}/${campaignChecks} denied`}
                    </span>
                    {agDenyEntries.map(([kind, count]) => (
                      <Badge
                        key={kind}
                        className="h-5 border-transparent bg-warning/15 px-1.5 text-[10px] font-medium text-warning tabular-nums"
                      >
                        {kind} ×{count}
                      </Badge>
                    ))}
                  </div>
                )}
              </div>

              {showBlocked &&
                blockedEntries.map((entry, idx) => (
                  <div
                    key={`block-${idx}`}
                    className="flex flex-col gap-1 rounded-md border border-destructive/30 bg-destructive-soft/70 px-3 py-2 text-xs"
                  >
                    <div className="flex items-center gap-2">
                      <ShieldAlert className="size-3.5 shrink-0 text-destructive" />
                      <span className="font-semibold text-destructive">guard_blocked</span>
                      {entry.category && (
                        <Badge className="h-5 border-transparent bg-destructive/15 px-1.5 text-[11px] font-medium text-destructive">
                          {entry.category}
                        </Badge>
                      )}
                      {entry.ts && (
                        <span className="ml-auto text-[11px] text-muted-foreground tabular-nums">
                          {fmtTime(entry.ts)}
                        </span>
                      )}
                    </div>
                    {(entry.block_reason ?? entry.reason) && (
                      <div className="text-foreground">{entry.block_reason ?? entry.reason}</div>
                    )}
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
                      {entry.matched_text && (
                        <span>
                          Matched: <code className="font-mono text-destructive">{entry.matched_text}</code>
                        </span>
                      )}
                      {entry.label && <span>Tap: 「{entry.label}」</span>}
                      {(entry.tap_reason ?? (entry.block_reason ? entry.reason : null)) && (
                        <span>Reason: {entry.tap_reason ?? entry.reason}</span>
                      )}
                    </div>
                  </div>
                ))}

              {showShadow &&
                shadowEntries.map((entry, idx) => {
                  const ag = entry.account_guard;
                  const capKind = accountGuardCapabilityKind(ag?.capability);
                  const tapReason = entry.reason ?? entry.tap_reason;
                  return (
                    <div
                      key={`shadow-${idx}`}
                      className="flex flex-col gap-1 rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        <ShieldAlert className="size-3.5 shrink-0 text-warning" />
                        <Badge className="h-5 border-transparent bg-warning/20 px-1.5 text-[11px] font-medium text-warning">
                          {ag?.deny ?? "unknown"}
                        </Badge>
                        {ag?.lease && (
                          <Badge variant="outline" className="h-5 px-1.5 text-[10px] font-normal">
                            {ag.lease}
                          </Badge>
                        )}
                        {capKind && (
                          <Badge variant="outline" className="h-5 px-1.5 font-mono text-[10px] font-normal">
                            {capKind}
                          </Badge>
                        )}
                        {entry.label && <span className="font-medium text-foreground">「{entry.label}」</span>}
                        {entry.ts && (
                          <span className="ml-auto text-[11px] text-muted-foreground tabular-nums">
                            {fmtTime(entry.ts)}
                          </span>
                        )}
                      </div>
                      {ag?.reason && <div className="text-foreground">{ag.reason}</div>}
                      {tapReason && (
                        <div className="truncate text-[11px] text-muted-foreground">{tapReason}</div>
                      )}
                    </div>
                  );
                })}

              {showBlocked && guardFilter === "blocked" && blockedEntries.length === 0 && (
                <Empty icon={ShieldCheck}>No blocked events</Empty>
              )}
              {showShadow && guardFilter === "shadow" && shadowEntries.length === 0 && (
                <Empty icon={ShieldCheck}>No shadow denies</Empty>
              )}

              {showAllowed && allowedEntries.length > 0 && (
                <div className="overflow-hidden rounded-md border">
                  {allowedEntries.map((entry, idx) => {
                    const desc = entry.tap_reason ?? entry.reason;
                    return (
                      <div
                        key={`allow-${idx}`}
                        className={cn(
                          "flex items-center gap-2 px-2.5 py-1.5 text-xs",
                          idx % 2 === 1 && "bg-stripe",
                        )}
                      >
                        <ShieldCheck className="size-3.5 shrink-0 text-success" />
                        <span className="font-medium">{entry.label || "tap"}</span>
                        {desc && (
                          <span className="min-w-0 flex-1 truncate text-muted-foreground">
                            {desc}
                          </span>
                        )}
                        <span className="ml-auto shrink-0 text-[11px] text-muted-foreground tabular-nums">
                          {fmtTime(entry.ts)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </Panel>

        {/* Chronological Step / Pick Timeline */}
        <Panel
          id="produce.timeline"
          title="Timeline"
          icon={<History />}
          summary={<span className="tabular-nums">{timeline.length} events</span>}
        >
          {timeline.length === 0 ? (
            <Empty icon={History}>No events</Empty>
          ) : (
            <div className="overflow-hidden rounded-md border">
              {timeline.map((ev, idx) => (
                <TimelineRow key={`ev-${idx}-${ev.ts ?? idx}`} ev={ev} idx={idx} />
              ))}
            </div>
          )}
        </Panel>
      </div>
    </ScrollArea>
  );
}

function TimelineRow({ ev, idx }: { ev: ProduceEvent; idx: number }) {
  if (ev.event === "guard_blocked") {
    return (
      <div className="flex flex-col gap-1 border-b bg-destructive-soft/60 px-3 py-2 text-xs last:border-b-0">
        <div className="flex items-center gap-2">
          <ShieldAlert className="size-3.5 shrink-0 text-destructive" />
          <StatusBadge tone="warn">guard_blocked</StatusBadge>
          {ev.category && <span className="font-medium text-destructive">{ev.category}</span>}
          {ev.matched_text && (
            <code className="font-mono text-[11px] text-destructive">{ev.matched_text}</code>
          )}
          <span className="ml-auto text-[11px] text-muted-foreground tabular-nums">{fmtTime(ev.ts)}</span>
        </div>
        {ev.reason && <div className="pl-5 text-foreground">{ev.reason}</div>}
      </div>
    );
  }

  const { decision: rec, badge, summary, detail } = describeStep(ev);
  const tap = ev.planned_tap;

  return (
    <div
      className={cn(
        "flex flex-col gap-1 border-b px-3 py-2 text-xs last:border-b-0",
        idx % 2 === 1 && "bg-stripe",
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-7 shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums">
          #{ev.step ?? idx + 1}
        </span>
        {ev.week != null && (
          <span className="shrink-0 font-medium text-muted-foreground tabular-nums">W{ev.week}</span>
        )}
        <StatusBadge tone={screenTone(ev.screen)}>{badge}</StatusBadge>

        <span className="min-w-0 font-medium text-foreground [overflow-wrap:anywhere]">{summary}</span>

        {rec?.delta != null && (
          <span
            className={cn(
              "shrink-0 font-mono text-[11px] font-semibold tabular-nums",
              rec.delta > 0 ? "text-success" : rec.delta < 0 ? "text-destructive" : "text-muted-foreground",
            )}
          >
            Δ {fmtDelta(rec.delta)}
          </span>
        )}

        {rec?.delta == null && rec?.score != null && (
          <span className="shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums">
            {rec.score.toFixed(1)}
          </span>
        )}

        <span className="ml-auto shrink-0 text-[11px] text-muted-foreground tabular-nums">
          {fmtTime(ev.ts)}
        </span>
      </div>

      {(tap || detail) && (
        <div className="flex flex-wrap items-center gap-2 pl-9 text-[11px] text-muted-foreground">
          {tap && (
            <span className="inline-flex items-center gap-1 text-foreground">
              <Badge variant="outline" className="h-4 px-1 text-[10px] font-normal">
                planned
              </Badge>
              <span>「{tap.label || "tap"}」</span>
            </span>
          )}
          {detail && (
            <span className="truncate">{detail}</span>
          )}
        </div>
      )}
    </div>
  );
}

function MetricCard({
  label,
  value,
  sub,
  icon,
}: {
  label: string;
  value: string;
  sub?: string;
  icon: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-0.5 rounded-md border bg-background px-2.5 py-2">
      <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
        {icon}
        <span>{label}</span>
      </div>
      <div className="text-sm font-semibold tabular-nums">{value}</div>
      {sub && <div className="truncate text-[11px] text-muted-foreground tabular-nums">{sub}</div>}
    </div>
  );
}

function StatCard({
  label,
  value,
  colorClass,
  barClass,
}: {
  label: string;
  value: number;
  colorClass: string;
  barClass: string;
}) {
  const pct = Math.min(100, Math.max(0, Math.round((value / STAT_CAP) * 100)));
  return (
    <div className="flex flex-col gap-1 rounded-md border bg-background px-2.5 py-2">
      <div className="flex items-center justify-between text-[11px]">
        <span className={cn("font-semibold", colorClass)}>{label}</span>
        <span className="text-muted-foreground tabular-nums">{pct}%</span>
      </div>
      <div className="text-sm font-semibold tabular-nums">
        {value.toLocaleString()}
        <span className="text-[11px] font-normal text-muted-foreground">/{STAT_CAP}</span>
      </div>
      <div className="h-1 w-full overflow-hidden rounded-full bg-secondary">
        <div className={cn("h-full rounded-full", barClass)} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function ActionButton({
  reason,
  disabled,
  children,
  ...props
}: React.ComponentProps<typeof Button> & { reason: string | null }) {
  const btn = (
    <Button {...props} disabled={disabled}>
      {children}
    </Button>
  );
  if (!disabled || !reason) return btn;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex flex-1">{btn}</span>
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  );
}
