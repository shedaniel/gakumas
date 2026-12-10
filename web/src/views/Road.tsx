import {
  ArrowUpRight,
  Check,
  CloudOff,
  Compass,
  Flag,
  History,
  Layers,
  ListOrdered,
  Loader2,
  Lock,
  PanelRight,
  Play,
  Plus,
  RotateCw,
  Shuffle,
  Sparkles,
  Square,
  Star,
  Target,
  Trash2,
  Trophy,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, Panel, PropList, StatusBadge, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  useRoadOverview,
  type PassStatus,
  type RoadDealRecord,
  type RoadIdol,
  type RoadOverview,
  type RoadStageCell,
  type RoadTraceRef,
} from "@/lib/road";
import type { ActionQueueItem } from "@/lib/proto";
import { save, useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";
import type { ViewProps } from "./index";

type Filter = "all" | "unlocked" | "active";

const FILTER_ITEM = "h-6 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold";

const STATUS_META: Record<PassStatus, { label: string; tone: Tone }> = {
  rank1: { label: "1st", tone: "ok" },
  pass: { label: "Pass", tone: "info" },
  cleared: { label: "Cleared", tone: "ok" },
  fail: { label: "Fail", tone: "warn" },
  unplayed: { label: "Unplayed", tone: "muted" },
};

const dateFmt = new Intl.DateTimeFormat("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const when = (t: number | null | undefined) => (t ? dateFmt.format(new Date(t * 1000)) : "—");
const pts = (n: number | null | undefined) => (n == null ? "—" : Math.round(n).toLocaleString());
const shortPts = (n: number | null | undefined) =>
  n == null ? "—" : n >= 10000 ? `${(n / 10000).toFixed(1)}万` : Math.round(n).toLocaleString();
const signedPts = (n: number | null | undefined) =>
  n == null ? "—" : n > 0 ? `+${Math.round(n).toLocaleString()}` : n < 0 ? `−${Math.round(-n).toLocaleString()}` : "±0";

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

function openReplay(name: string) {
  location.hash = `/replays/${encodeURIComponent(name)}/0`;
}

function openMemories(idol: string) {
  save("gk.mem.idol", idol);
  location.hash = "/memories";
}

function defaultStageFor(idol: RoadIdol): number {
  const maxStage = idol.stages.find((s) => s.max_score && s.tries > 0);
  if (maxStage) return maxStage.stage;
  const lastTried = [...idol.stages].reverse().find((s) => s.tries > 0);
  if (lastTried) return lastTried.stage;
  if (idol.cleared != null) return Math.min(27, Math.max(1, idol.cleared));
  return 1;
}

/**
 * Road (`#/road`): all-idol × stages 1–27 progress matrix with stage 24 highlighted as max-score,
 * plus right-hand detail inspector (targets, deals, recent traces linking to `#/replays`, and one-click
 * `road-clear` / `road-scout` / `road-memories` triggers).
 */
export function RoadPage({ gw }: ViewProps) {
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);
  const load = useRoadOverview(tick);
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "road.main" : "road.main.narrow";
  const layout = useStoredLayout(layoutId);
  const detailRef = usePanelRef();

  const [filter, setFilter] = useStored<Filter>("road.filter", "all");
  const [selIdol, setSelIdol] = useStored<string>("road.idol", "");
  const [selStage, setSelStage] = useStored<number>("road.stage", 24);

  // Auto-refresh overview when a road action finishes.
  const runState = gw.run?.state;
  const runProc = gw.run?.proc;
  useEffect(() => {
    if (runState && runState !== "running" && runProc?.startsWith("road-")) {
      setTick((t) => t + 1);
    }
  }, [runState, runProc]);

  const data: RoadOverview | null = load.state === "ok" ? load.data : null;

  const idols = useMemo(() => {
    const all = data?.idols ?? [];
    if (filter === "unlocked") return all.filter((x) => !x.locked);
    if (filter === "active") return all.filter((x) => x.traces_count > 0 || x.memory_count > 0);
    return all;
  }, [data, filter]);

  const activeIdol = useMemo(() => {
    const all = data?.idols ?? [];
    return (
      all.find((x) => x.idol === selIdol) ??
      (data?.current?.idol ? all.find((x) => x.idol === data.current?.idol) : undefined) ??
      all.find((x) => x.traces_count > 0) ??
      all[0] ??
      null
    );
  }, [data, selIdol]);

  const activeCell = useMemo(() => {
    if (!activeIdol) return null;
    return activeIdol.stages.find((s) => s.stage === selStage) ?? activeIdol.stages[0] ?? null;
  }, [activeIdol, selStage]);

  const selectCell = (idol: RoadIdol, stage: number) => {
    setSelIdol(idol.idol);
    setSelStage(stage);
    if (detailRef.current?.isCollapsed()) detailRef.current.expand();
  };

  const selectIdol = (idol: RoadIdol) => {
    setSelIdol(idol.idol);
    setSelStage(defaultStageFor(idol));
    if (detailRef.current?.isCollapsed()) detailRef.current.expand();
  };

  const actionsUp = Boolean(gw.layers.actions);
  const busy = gw.run?.state === "running";
  const canRun = actionsUp && !busy;
  const runTip = !actionsUp ? "Actions service offline" : busy ? `Running ${gw.run?.label ?? ""}` : null;
  const queueTip = !actionsUp ? "Actions service offline" : null;

  const trigger = (proc: string, args: Record<string, string>) => {
    if (!canRun) return;
    gw.runAction(proc, args);
  };

  const enqueue = (proc: string, args: Record<string, string>) => {
    if (!actionsUp) return;
    gw.queueAction(proc, args);
  };

  const stageNums = useMemo(() => Array.from({ length: data?.stages ?? 27 }, (_, i) => i + 1), [data?.stages]);
  const maxStages = useMemo(() => new Set(data?.max_score_stages ?? [24]), [data?.max_score_stages]);

  const matrixPanel = (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* Toolbar (36 px) */}
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2.5">
        <ToggleGroup
          type="single"
          variant="outline"
          size="sm"
          spacing={0}
          aria-label="Idol filter"
          value={filter}
          onValueChange={(v) => v && setFilter(v as Filter)}
        >
          <ToggleGroupItem value="all" className={FILTER_ITEM}>
            All
          </ToggleGroupItem>
          <ToggleGroupItem value="unlocked" className={FILTER_ITEM}>
            Unlocked
          </ToggleGroupItem>
          <ToggleGroupItem value="active" className={FILTER_ITEM}>
            Active
          </ToggleGroupItem>
        </ToggleGroup>

        {data && (
          <div className="hidden items-center gap-3 text-xs text-muted-foreground tabular-nums md:flex">
            <span>
              {data.totals.unlocked}/{data.totals.idols} idols
            </span>
            <span className="inline-flex items-center gap-1">
              <Star className="size-3 text-warning" />
              {data.totals.stars.toLocaleString()}/{data.totals.max_stars.toLocaleString()}
            </span>
            <span>{data.totals.traces.toLocaleString()} traces</span>
          </div>
        )}

        <div className="ml-auto flex items-center gap-1">
          <QueuePopover
            queue={gw.queue}
            actionsUp={actionsUp}
            onRemove={gw.removeQueuedAction}
            onClear={gw.clearActionQueue}
          />
          <ActionButton
            size="sm"
            variant="outline"
            className="h-7 px-2 text-xs"
            disabled={!canRun}
            reason={runTip}
            onClick={() => trigger("road-scout", { idols: "", stage: "", master_check: "1" })}
          >
            <Compass data-icon="inline-start" />
            Scout all
          </ActionButton>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button size="icon" variant="ghost" aria-label="Reload" className="size-7 text-muted-foreground" onClick={reload}>
                <RotateCw className={cn("size-3.5", load.state === "loading" && "animate-spin motion-reduce:animate-none")} />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Reload</TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon"
                variant="ghost"
                aria-label="Inspector"
                className="size-7 text-muted-foreground"
                onClick={() => toggle(detailRef.current)}
              >
                <PanelRight className="size-3.5" />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Inspector</TooltipContent>
          </Tooltip>
        </div>
      </div>

      {/* Matrix body */}
      <div className="min-h-0 flex-1 overflow-auto">
        {load.state === "loading" && !data && <Empty icon={Loader2} spin>Loading</Empty>}
        {load.state === "error" && <Empty icon={CloudOff}>Road data unavailable</Empty>}
        {data && idols.length === 0 && <Empty icon={Flag}>No idols</Empty>}
        {data && idols.length > 0 && (
          <table className="w-max min-w-full border-collapse text-xs">
            <thead className="sticky top-0 z-20 bg-sidebar/95 backdrop-blur-xs">
              <tr className="border-b">
                <th className="sticky left-0 z-30 h-8 min-w-[186px] border-r bg-sidebar px-2.5 text-left font-medium text-muted-foreground">
                  Idol
                </th>
                {stageNums.map((n) => {
                  const isMax = maxStages.has(n);
                  const isSelCol = activeCell?.stage === n;
                  return (
                    <th
                      key={n}
                      className={cn(
                        "h-8 w-[30px] min-w-[30px] px-0.5 text-center font-medium tabular-nums",
                        isMax
                          ? "border-x border-primary/25 bg-primary-soft/60 text-primary"
                          : isSelCol
                            ? "bg-accent/70 text-foreground"
                            : "text-muted-foreground",
                      )}
                    >
                      {isMax ? (
                        <Tooltip>
                          <TooltipTrigger asChild>
                            <span className="inline-flex items-center justify-center gap-0.5 font-semibold">
                              <Trophy className="size-2.5" />
                              {n}
                            </span>
                          </TooltipTrigger>
                          <TooltipContent>Stage {n} · Max score</TooltipContent>
                        </Tooltip>
                      ) : (
                        n
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {idols.map((idol, idx) => {
                const selectedRow = activeIdol?.idol === idol.idol;
                return (
                  <tr
                    key={idol.idol}
                    className={cn(
                      "border-b transition-colors duration-150",
                      idx % 2 === 1 && "bg-stripe/60",
                      selectedRow && "bg-primary-soft/25",
                      idol.locked && "opacity-55",
                    )}
                  >
                    <td
                      className={cn(
                        "sticky left-0 z-10 h-8 border-r px-2.5 py-0",
                        selectedRow ? "bg-primary-soft/45" : idx % 2 === 1 ? "bg-stripe" : "bg-background",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => selectIdol(idol)}
                        className="flex h-full w-full items-center gap-1.5 text-left outline-none hover:text-primary focus-visible:text-primary"
                      >
                        {idol.locked ? (
                          <Lock className="size-3 shrink-0 text-muted-foreground" />
                        ) : (
                          <span
                            className={cn(
                              "size-1.5 shrink-0 rounded-full",
                              idol.cleared != null && idol.cleared >= 24
                                ? "bg-success"
                                : idol.traces_count > 0
                                  ? "bg-primary"
                                  : "bg-muted-foreground/35",
                            )}
                          />
                        )}
                        <span className={cn("min-w-0 flex-1 truncate text-[13px]", selectedRow && "font-semibold")}>
                          {idol.idol}
                        </span>
                        <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">
                          {idol.cleared != null ? `S${idol.cleared}` : "—"}
                        </span>
                        {idol.memory_count > 0 && (
                          <Tooltip>
                            <TooltipTrigger asChild>
                              <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-secondary px-1 py-0.5 text-[10px] text-muted-foreground tabular-nums">
                                <Layers className="size-2.5" />
                                {idol.memory_count}
                              </span>
                            </TooltipTrigger>
                            <TooltipContent>{idol.memory_count} memories</TooltipContent>
                          </Tooltip>
                        )}
                      </button>
                    </td>
                    {idol.stages.map((cell) => {
                      const isSel = selectedRow && activeCell?.stage === cell.stage;
                      const isLive =
                        busy && data.current?.idol === idol.idol && data.current?.stage === cell.stage;
                      return (
                        <td
                          key={cell.stage}
                          className={cn(
                            "h-8 p-[2px] text-center align-middle",
                            cell.max_score && "border-x border-primary/20 bg-primary-soft/20",
                          )}
                        >
                          <MatrixCell
                            idol={idol.idol}
                            cell={cell}
                            selected={isSel}
                            live={isLive}
                            onClick={() => selectCell(idol, cell.stage)}
                          />
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Footer legend + live run strip */}
      <div className="flex h-8 shrink-0 items-center gap-3 border-t bg-sidebar/50 px-2.5 text-[11px] text-muted-foreground">
        <div className="flex items-center gap-2.5 overflow-hidden">
          <LegendChip cls="bg-success-soft text-success font-semibold" glyph="1" label="1st" />
          <LegendChip cls="bg-primary-soft text-primary font-medium" glyph="2" label="Pass" />
          <LegendChip cls="bg-success-soft/45 text-success/80" glyph="✓" label="Cleared" />
          <LegendChip cls="bg-destructive-soft text-destructive" glyph="×" label="Fail" />
          <span className="hidden items-center gap-1 sm:inline-flex">
            <Trophy className="size-3 text-primary" />
            <span>24 Max</span>
          </span>
        </div>
        {busy && gw.run && (
          <div className="ml-auto flex min-w-0 items-center gap-2">
            <Loader2 className="size-3 shrink-0 animate-spin text-primary motion-reduce:animate-none" />
            <span className="truncate font-medium text-foreground">{gw.run.label}</span>
            {gw.run.steps.at(-1) && (
              <span className="hidden max-w-52 truncate lg:inline">{gw.run.steps.at(-1)?.text}</span>
            )}
            {gw.queue.length > 0 && (
              <span className="shrink-0 rounded bg-primary-soft px-1.5 py-0.5 text-[10px] font-medium text-primary tabular-nums">
                +{gw.queue.length} queued
              </span>
            )}
            <Button size="sm" variant="outline" className="h-5 px-1.5 text-[11px]" onClick={() => gw.cancelAction()}>
              <Square data-icon="inline-start" className="size-2.5" />
              Cancel
            </Button>
          </div>
        )}
        {!busy && gw.queue.length > 0 && (
          <div className="ml-auto flex items-center gap-1.5">
            <span className="rounded bg-primary-soft px-1.5 py-0.5 text-[10px] font-medium text-primary tabular-nums">
              {gw.queue.length} queued
            </span>
          </div>
        )}
      </div>
    </div>
  );

  const detailPanel = (
    <RoadDetail
      idol={activeIdol}
      cell={activeCell}
      actionsUp={actionsUp}
      canRun={canRun}
      busy={busy}
      runTip={runTip}
      queueTip={queueTip}
      queue={gw.queue}
      onRun={trigger}
      onQueue={enqueue}
      onRemoveQueue={gw.removeQueuedAction}
      onClearQueue={gw.clearActionQueue}
      onCancel={() => gw.cancelAction()}
      onClose={() => detailRef.current?.collapse()}
    />
  );

  return (
    <div className="h-full min-h-0">
      <ResizablePanelGroup
        orientation={wide ? "horizontal" : "vertical"}
        id={layoutId}
        key={layoutId}
        {...layout}
      >
        <ResizablePanel id="matrix" minSize={wide ? 420 : 200}>
          {matrixPanel}
        </ResizablePanel>
        <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(detailRef.current)} />
        <ResizablePanel
          id="inspector"
          panelRef={detailRef}
          defaultSize={wide ? 340 : 320}
          minSize={wide ? 260 : 180}
          maxSize={wide ? 520 : "80%"}
          groupResizeBehavior="preserve-pixel-size"
          collapsible
        >
          {detailPanel}
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}

function LegendChip({ cls, glyph, label }: { cls: string; glyph: string; label: string }) {
  return (
    <span className="inline-flex shrink-0 items-center gap-1">
      <span className={cn("inline-flex size-4 items-center justify-center rounded-[3px] text-[10px]", cls)}>{glyph}</span>
      <span>{label}</span>
    </span>
  );
}

function MatrixCell({
  idol,
  cell,
  selected,
  live,
  onClick,
}: {
  idol: string;
  cell: RoadStageCell;
  selected: boolean;
  live: boolean;
  onClick: () => void;
}) {
  const tone =
    cell.pass_status === "rank1"
      ? "bg-success-soft text-success font-semibold hover:bg-success-soft/80"
      : cell.pass_status === "pass"
        ? "bg-primary-soft text-primary font-medium hover:bg-primary-soft/80"
        : cell.pass_status === "cleared"
          ? "bg-success-soft/45 text-success/80 hover:bg-success-soft/70"
          : cell.pass_status === "fail"
            ? "bg-destructive-soft text-destructive font-medium hover:bg-destructive-soft/80"
            : "bg-secondary/60 text-muted-foreground/35 hover:bg-accent hover:text-muted-foreground";

  const glyph =
    cell.pass_status === "rank1"
      ? "1"
      : cell.pass_status === "pass"
        ? cell.best_rank != null
          ? String(cell.best_rank)
          : "✓"
        : cell.pass_status === "cleared"
          ? "✓"
          : cell.pass_status === "fail"
            ? cell.best_rank != null
              ? String(cell.best_rank)
              : "×"
            : "·";

  const button = (
    <button
      type="button"
      onClick={onClick}
      aria-label={`${idol} stage ${cell.stage}`}
      className={cn(
        "relative flex h-[24px] w-[26px] items-center justify-center rounded-[4px] text-[11px] tabular-nums transition-colors duration-150 outline-none focus-visible:ring-2 focus-visible:ring-ring motion-reduce:transition-none",
        tone,
        selected && "ring-2 ring-primary ring-inset",
        live && "ring-2 ring-warning",
      )}
    >
      {glyph}
      {(cell.has_ranking || cell.has_stage_config) && cell.pass_status === "unplayed" && (
        <span
          className={cn(
            "absolute right-0.5 bottom-0.5 size-1 rounded-full",
            cell.has_ranking ? "bg-primary" : "bg-muted-foreground/50",
          )}
        />
      )}
    </button>
  );

  const hasDetail =
    cell.best_score != null || cell.target_rank1 != null || cell.tries > 0 || cell.has_stage_config || cell.has_ranking;
  if (!hasDetail) return button;

  return (
    <HoverCard openDelay={180} closeDelay={60}>
      <HoverCardTrigger asChild>{button}</HoverCardTrigger>
      <HoverCardContent side="top" align="center" className="w-56 p-2.5">
        <div className="mb-1.5 flex items-center justify-between gap-2">
          <span className="truncate text-xs font-semibold">
            {idol} · S{cell.stage}
          </span>
          <StatusBadge tone={STATUS_META[cell.pass_status].tone}>{STATUS_META[cell.pass_status].label}</StatusBadge>
        </div>
        <PropList
          rows={[
            ["Best", cell.best_score != null ? `${pts(cell.best_score)}${cell.best_rank != null ? ` (#${cell.best_rank})` : ""}` : "—"],
            ["1st target", pts(cell.target_rank1)],
            ["3rd target", pts(cell.target_rank3)],
            ["Tries", cell.tries > 0 ? String(cell.tries) : "0"],
            ...(cell.deals ? ([["Deals", `${cell.deals.count} (${cell.deals.tries} tries)`]] as [string, string][]) : []),
          ]}
        />
      </HoverCardContent>
    </HoverCard>
  );
}

function ActionButton({
  reason,
  disabled,
  children,
  ...props
}: React.ComponentProps<typeof Button> & { reason?: string | null }) {
  const btn = (
    <Button disabled={disabled} {...props}>
      {children}
    </Button>
  );
  if (!disabled || !reason) return btn;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex">{btn}</span>
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  );
}

function queueArgsSummary(item: ActionQueueItem): string {
  const parts: string[] = [];
  if (item.args.idol) parts.push(item.args.idol);
  else if (item.args.idols) parts.push(item.args.idols);
  if (item.args.stage) parts.push(`S${item.args.stage}`);
  else if (item.args.upto) parts.push(`→${item.args.upto}`);
  if (item.args.scenario) parts.push(item.args.scenario);
  return parts.join(" · ");
}

function QueueList({
  queue,
  actionsUp,
  onRemove,
  onClear,
}: {
  queue: ActionQueueItem[];
  actionsUp: boolean;
  onRemove: (id: string) => void;
  onClear: () => void;
}) {
  if (queue.length === 0) {
    return <Empty icon={ListOrdered}>Queue empty</Empty>;
  }
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-col divide-y rounded-md border">
        {queue.map((item, idx) => {
          const detail = queueArgsSummary(item);
          return (
            <div key={item.id} className="flex min-h-7 items-center gap-2 px-2 py-1 text-xs">
              <span className="w-4 shrink-0 text-[11px] text-muted-foreground tabular-nums">{idx + 1}.</span>
              <div className="min-w-0 flex-1">
                <div className="truncate font-medium">{item.label || item.proc}</div>
                {detail && <div className="truncate text-[11px] text-muted-foreground">{detail}</div>}
              </div>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    size="icon"
                    variant="ghost"
                    aria-label="Remove queued job"
                    disabled={!actionsUp}
                    className="size-6 shrink-0 text-muted-foreground hover:text-destructive"
                    onClick={() => onRemove(item.id)}
                  >
                    <X className="size-3" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent>Remove</TooltipContent>
              </Tooltip>
            </div>
          );
        })}
      </div>
      <div className="flex justify-end pt-0.5">
        <Button
          size="sm"
          variant="ghost"
          disabled={!actionsUp}
          className="h-6 px-2 text-xs text-muted-foreground hover:text-destructive"
          onClick={onClear}
        >
          <Trash2 data-icon="inline-start" className="size-3" />
          Clear
        </Button>
      </div>
    </div>
  );
}

function QueuePopover({
  queue,
  actionsUp,
  onRemove,
  onClear,
}: {
  queue: ActionQueueItem[];
  actionsUp: boolean;
  onRemove: (id: string) => void;
  onClear: () => void;
}) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button size="sm" variant="outline" className="h-7 gap-1.5 px-2 text-xs">
          <ListOrdered data-icon="inline-start" />
          Queue
          {queue.length > 0 && (
            <span className="rounded bg-primary-soft px-1 text-[10px] font-semibold text-primary tabular-nums">
              {queue.length}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 p-2.5">
        <div className="mb-2 flex items-center justify-between text-xs font-semibold">
          <span>Queue</span>
          <span className="font-normal text-muted-foreground tabular-nums">{queue.length}</span>
        </div>
        <QueueList queue={queue} actionsUp={actionsUp} onRemove={onRemove} onClear={onClear} />
      </PopoverContent>
    </Popover>
  );
}

function RoadDetail({
  idol,
  cell,
  actionsUp,
  canRun,
  busy,
  runTip,
  queueTip,
  queue,
  onRun,
  onQueue,
  onRemoveQueue,
  onClearQueue,
  onCancel,
  onClose,
}: {
  idol: RoadIdol | null;
  cell: RoadStageCell | null;
  actionsUp: boolean;
  canRun: boolean;
  busy: boolean;
  runTip: string | null;
  queueTip: string | null;
  queue: ActionQueueItem[];
  onRun: (proc: string, args: Record<string, string>) => void;
  onQueue: (proc: string, args: Record<string, string>) => void;
  onRemoveQueue: (id: string) => void;
  onClearQueue: () => void;
  onCancel: () => void;
  onClose: () => void;
}) {
  if (!idol || !cell) {
    return (
      <div className="flex h-full flex-col bg-sidebar/30">
        <div className="flex h-9 shrink-0 items-center border-b px-3 text-[13px] font-semibold">Inspector</div>
        <Empty icon={Flag}>Select a stage</Empty>
      </div>
    );
  }

  const clearArgs = {
    idol: idol.idol,
    stage: String(cell.stage),
    upto: String(cell.stage),
    rank: "1",
    memsets: "1",
    fast: "1",
    master_check: "1",
  };
  const climbArgs = {
    idol: idol.idol,
    stage: "",
    upto: "27",
    rank: "1",
    memsets: "1",
    fast: "1",
    master_check: "1",
  };

  const delta1 =
    cell.best_score != null && cell.target_rank1 != null ? cell.best_score - cell.target_rank1 : null;
  const pct1 =
    cell.best_score != null && cell.target_rank1 && cell.target_rank1 > 0
      ? Math.min(100, Math.round((cell.best_score / cell.target_rank1) * 100))
      : null;

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      {/* Header (36 px) */}
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <span className="min-w-0 truncate text-[13px] font-semibold">{idol.idol}</span>
        <span className="shrink-0 rounded bg-secondary px-1.5 py-0.5 text-xs font-medium tabular-nums">
          S{cell.stage}
        </span>
        {cell.max_score && <StatusBadge tone="info">Max</StatusBadge>}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon" variant="ghost" aria-label="Close inspector" className="ml-auto size-6 text-muted-foreground" onClick={onClose}>
              <X className="size-3.5" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Close</TooltipContent>
        </Tooltip>
      </div>

      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {/* Actions */}
        <Panel
          id="road.actions"
          title="Actions"
          icon={<Play />}
          summary={busy ? <StatusBadge tone="info">Running</StatusBadge> : undefined}
        >
          <div className="flex flex-col gap-1.5">
            <div className="flex gap-1.5">
              <ActionButton
                size="sm"
                variant="default"
                className="h-7 flex-1 justify-start px-2 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={() => onRun("road-clear", clearArgs)}
              >
                <Play data-icon="inline-start" />
                Clear S{cell.stage}
              </ActionButton>
              <ActionButton
                size="sm"
                variant="secondary"
                className="h-7 shrink-0 px-2 text-xs"
                disabled={!actionsUp}
                reason={queueTip}
                onClick={() => onQueue("road-clear", clearArgs)}
              >
                <Plus data-icon="inline-start" />
                Queue
              </ActionButton>
            </div>
            <div className="flex gap-1.5">
              <ActionButton
                size="sm"
                variant="outline"
                className="h-7 flex-1 justify-start px-2 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={() => onRun("road-clear", climbArgs)}
              >
                <Sparkles data-icon="inline-start" />
                Climb → 27
              </ActionButton>
              <ActionButton
                size="sm"
                variant="secondary"
                className="h-7 shrink-0 px-2 text-xs"
                disabled={!actionsUp}
                reason={queueTip}
                onClick={() => onQueue("road-clear", climbArgs)}
              >
                <Plus data-icon="inline-start" />
                Queue
              </ActionButton>
            </div>
            <div className="grid grid-cols-2 gap-1.5">
              <ActionButton
                size="sm"
                variant="outline"
                className="h-7 justify-start px-2 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={() =>
                  onRun("road-scout", {
                    idols: idol.idol,
                    stage: String(cell.stage),
                    master_check: "1",
                  })
                }
              >
                <Compass data-icon="inline-start" />
                Scout S{cell.stage}
              </ActionButton>
              <ActionButton
                size="sm"
                variant="outline"
                className="h-7 justify-start px-2 text-xs"
                disabled={!canRun}
                reason={runTip}
                onClick={() => onRun("road-memories", { idol: idol.idol, subs: "1" })}
              >
                <Layers data-icon="inline-start" />
                Memories
              </ActionButton>
            </div>
          </div>
          {busy && (
            <Button size="sm" variant="destructive" className="mt-2 h-7 w-full text-xs" onClick={onCancel}>
              <Square data-icon="inline-start" />
              Cancel run
            </Button>
          )}
          {idol.memory_file && (
            <Button
              size="sm"
              variant="ghost"
              className="mt-1.5 h-7 w-full justify-between px-2 text-xs text-muted-foreground"
              onClick={() => openMemories(idol.memory_file ?? idol.idol)}
            >
              <span className="inline-flex items-center gap-1.5">
                <Layers className="size-3.5" />
                Memories ({idol.memory_count})
              </span>
              <ArrowUpRight className="size-3.5" />
            </Button>
          )}
        </Panel>

        {/* Action Queue */}
        {queue.length > 0 && (
          <Panel
            id="road.queue"
            title="Queue"
            icon={<ListOrdered />}
            summary={<StatusBadge tone="info">{queue.length}</StatusBadge>}
          >
            <QueueList queue={queue} actionsUp={actionsUp} onRemove={onRemoveQueue} onClear={onClearQueue} />
          </Panel>
        )}

        {/* Stage target vs best */}
        <Panel
          id="road.stage"
          title="Stage"
          icon={<Target />}
          summary={<StatusBadge tone={STATUS_META[cell.pass_status].tone}>{STATUS_META[cell.pass_status].label}</StatusBadge>}
        >
          {pct1 != null && (
            <div className="mb-3">
              <div className="mb-1 flex items-center justify-between text-xs tabular-nums">
                <span className="font-medium">{pts(cell.best_score)}</span>
                <span className={cn(delta1 != null && delta1 >= 0 ? "text-success" : "text-destructive")}>
                  {signedPts(delta1)}
                </span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
                <div
                  className={cn(
                    "h-full rounded-full transition-all duration-200 motion-reduce:transition-none",
                    delta1 != null && delta1 >= 0 ? "bg-success" : "bg-primary",
                  )}
                  style={{ width: `${pct1}%` }}
                />
              </div>
            </div>
          )}
          <PropList
            rows={[
              ["Best", cell.best_score != null ? pts(cell.best_score) : "—"],
              ["Rank", cell.best_rank != null ? `#${cell.best_rank}` : "—"],
              ["1st target", pts(cell.target_rank1)],
              ["3rd target", pts(cell.target_rank3)],
              ["Tries", String(cell.tries)],
              ["Turns", cell.turns != null ? String(cell.turns) : "—"],
              [
                "Mults",
                cell.mults ? (
                  <span className="inline-flex gap-1.5">
                    <span className="text-vo">{cell.mults.vo != null ? `${Math.round(cell.mults.vo * 100)}%` : "—"}</span>
                    <span className="text-da">{cell.mults.da != null ? `${Math.round(cell.mults.da * 100)}%` : "—"}</span>
                    <span className="text-vi">{cell.mults.vi != null ? `${Math.round(cell.mults.vi * 100)}%` : "—"}</span>
                  </span>
                ) : (
                  "—"
                ),
              ],
              ["Ranking", cell.has_ranking ? "Cached" : "—"],
            ]}
          />
        </Panel>

        {/* Deals */}
        <Panel
          id="road.deals"
          title="Deals"
          icon={<Shuffle />}
          summary={cell.deals ? `${cell.deals.count} · ${cell.deals.tries}` : "0"}
        >
          {!cell.deals || cell.deals.records.length === 0 ? (
            <Empty icon={Shuffle}>No deals</Empty>
          ) : (
            <div className="flex flex-col gap-1.5">
              {cell.deals.records.map((rec) => (
                <DealRow key={rec.key} rec={rec} />
              ))}
            </div>
          )}
        </Panel>

        {/* Recent traces */}
        <Panel
          id="road.traces"
          title="Traces"
          icon={<History />}
          summary={String(cell.recent_traces.length)}
        >
          {cell.recent_traces.length === 0 ? (
            <Empty icon={History}>No traces</Empty>
          ) : (
            <div className="-mx-1 flex flex-col">
              {cell.recent_traces.map((tr) => (
                <TraceRow key={tr.name} tr={tr} />
              ))}
            </div>
          )}
        </Panel>

        {/* Idol summary */}
        <Panel
          id="road.idol"
          title="Idol"
          icon={<Star />}
          defaultOpen={false}
          summary={idol.stars != null ? `${idol.stars}/${idol.max_stars}` : undefined}
        >
          <PropList
            rows={[
              ["Cleared", idol.cleared != null ? `Stage ${idol.cleared}` : "—"],
              ["Stars", idol.stars != null ? `${idol.stars} / ${idol.max_stars}` : "—"],
              ["Plan", idol.recommended ?? "—"],
              ["Schedule", idol.schedule ? <span className="font-mono text-xs">{idol.schedule}</span> : "—"],
              ["Memories", String(idol.memory_count)],
              ["Ranked", idol.ranked_stages.length ? idol.ranked_stages.join(", ") : "—"],
              ["Traces", String(idol.traces_count)],
            ]}
          />
        </Panel>
      </ScrollArea>
    </div>
  );
}

function DealRow({ rec }: { rec: RoadDealRecord }) {
  const label = rec.memset || rec.key;
  const content = (
    <div className="flex flex-col gap-1 rounded-md border bg-secondary/40 px-2.5 py-1.5 text-xs transition-colors hover:bg-accent/60">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-medium">{label}</span>
        <span className="shrink-0 tabular-nums text-muted-foreground">{rec.tries}×</span>
      </div>
      <div className="flex items-center gap-2 text-[11px] text-muted-foreground tabular-nums">
        <span className="font-medium text-foreground">{shortPts(rec.best_score)}</span>
        {rec.best_rank != null && <span>#{rec.best_rank}</span>}
        <span>
          Order {rec.order_known}/{rec.deck_size}
        </span>
        {rec.latest_trace && <ArrowUpRight className="ml-auto size-3 shrink-0" />}
      </div>
    </div>
  );
  if (!rec.latest_trace) return content;
  return (
    <button
      type="button"
      onClick={() => openReplay(rec.latest_trace!)}
      className="w-full text-left outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-md"
    >
      {content}
    </button>
  );
}

function TraceRow({ tr }: { tr: RoadTraceRef }) {
  const passed = tr.result === "合格" || tr.rank === 1;
  return (
    <button
      type="button"
      onClick={() => openReplay(tr.name)}
      className="flex h-8 w-full items-center gap-2 rounded px-2 text-left text-xs transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
    >
      <span className={cn("size-1.5 shrink-0 rounded-full", passed ? "bg-success" : tr.result ? "bg-destructive" : "bg-muted-foreground/40")} />
      <span className="shrink-0 text-muted-foreground tabular-nums">{when(tr.started)}</span>
      <span className="min-w-0 flex-1 truncate font-medium tabular-nums">
        {tr.score != null ? pts(tr.score) : tr.last_hud != null ? `${pts(tr.last_hud)}…` : "—"}
      </span>
      {tr.rank != null && (
        <span className={cn("shrink-0 tabular-nums", tr.rank === 1 ? "font-semibold text-success" : "text-muted-foreground")}>
          #{tr.rank}
        </span>
      )}
      {tr.complete && <Check className="size-3 shrink-0 text-muted-foreground" />}
      <ArrowUpRight className="size-3 shrink-0 text-muted-foreground" />
    </button>
  );
}
