import {
  ChevronFirst,
  ChevronLast,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  FileCheck2,
  History,
  ListChecks,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ScanText,
  Shuffle,
  Swords,
  TriangleAlert,
  X,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { BattleBoard, BattleSide } from "@/components/BattleBoard";
import { Empty, StatusBadge, SwitchRow, type Tone } from "@/components/common";
import { fmt } from "@/components/ExamBoard";
import { ReplayChart } from "@/components/ReplayChart";
import { StatusChip } from "@/components/RuleView";
import { Button } from "@/components/ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { toAction, type Action, type ExamView } from "@/lib/exam";
import { replayApi, ReplayError, type ConfigInfo, type FinalMark, type Replay, type ReplayStep, type TraceSummary } from "@/lib/replays";
import { save, useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";

const ALL = "all";
const AUTO = "auto";
const PLAY_MS = 900;

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

const date = new Intl.DateTimeFormat("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const when = (t: number) => (t ? date.format(new Date(t * 1000)) : "—");

/** `#/replays/<trace name>/<step>`: the trace and step a link opens. */
function readHash() {
  const [, , name, step] = location.hash.replace(/^#/, "").split("/");
  return { name: name ? decodeURIComponent(name) : null, step: Number.parseInt(step ?? "", 10) || 0 };
}

const onReplays = () => /^#\/?replays(\/|$)/.test(location.hash);

function writeHash(name: string | null, step: number) {
  if (!onReplays()) return;
  const h = name ? `#/replays/${encodeURIComponent(name)}/${step}` : "#/replays";
  if (location.hash !== h) history.replaceState(null, "", h);
}

const SOURCE: Record<ConfigInfo["source"], { label: string; tone: Tone }> = {
  snapshot: { label: "Snapshot", tone: "ok" },
  stage: { label: "Stage file", tone: "warn" },
  guess: { label: "Guessed", tone: "warn" },
  chosen: { label: "Chosen", tone: "info" },
  none: { label: "No config", tone: "warn" },
};

const NOTE_ICON = new Map<string, LucideIcon>([
  ["resume", RotateCcw],
  ["misplay", Shuffle],
  ["choice", ListChecks],
  ["warn", TriangleAlert],
  ["landed", Crosshair],
  ["read", ScanText],
]);

/**
 * Replays: the road agent's recorded battles (`data/road/traces`) stepped through next to the engine's replay
 * of them (`/api/road/traces*`). The list on the left, the player in the middle (transport, real vs engine
 * chart, the comparison, notes, the board with the agent's ranking and the card played), the engine's side
 * sections on the right. ←/→ step, space plays, Home/End jump; the trace and step are in the URL hash.
 */
export function ReplaysPage() {
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "replays.main" : "replays.main.narrow";
  const layout = useStoredLayout(layoutId);
  const listRef = usePanelRef();
  const sideRef = usePanelRef();

  const [list, setList] = useState<TraceSummary[] | null>(null);
  const [idol, setIdol] = useStored("replays.idol", ALL);
  const [stage, setStage] = useStored("replays.stage", ALL);
  const [completeOnly, setCompleteOnly] = useStored("replays.complete", false);
  const [name, setName] = useState<string | null>(() => readHash().name);
  const [step, setStep] = useState(() => readHash().step);
  const [configKey, setConfigKey] = useState<string | null>(null);
  const [replay, setReplay] = useState<Replay | null>(null);
  const [failed, setFailed] = useState<{ error: string; config: ConfigInfo | null } | null>(null);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [opening, setOpening] = useState(false);

  const loadList = useCallback(() => {
    setListError(null);
    replayApi
      .list()
      .then(setList)
      .catch((e) => setListError(e instanceof Error ? e.message : String(e)));
  }, []);
  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    const onHash = () => {
      if (!onReplays()) return;
      const h = readHash();
      if (h.name !== name) {
        setName(h.name);
        setConfigKey(null);
      }
      setStep(h.step);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [name]);

  useEffect(() => {
    setReplay(null);
    setFailed(null);
    setPlaying(false);
    if (!name) return;
    let live = true;
    setLoading(true);
    replayApi
      .replay(name, configKey)
      .then((r) => live && setReplay(r))
      .catch((e) => live && setFailed({ error: e instanceof Error ? e.message : String(e), config: e instanceof ReplayError ? e.config : null }))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [name, configKey]);

  const steps = replay?.steps ?? [];
  const last = Math.max(0, steps.length - 1);
  const at = Math.min(step, last);
  const cur: ReplayStep | null = steps[at] ?? null;
  useEffect(() => {
    writeHash(name, at);
  }, [name, at]);

  const go = useCallback((i: number) => setStep(Math.max(0, Math.min(i, last))), [last]);

  useEffect(() => {
    if (!playing) return;
    if (at >= last) {
      setPlaying(false);
      return;
    }
    const t = window.setTimeout(() => setStep(at + 1), PLAY_MS);
    return () => window.clearTimeout(t);
  }, [playing, at, last]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!steps.length || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t?.closest("input,textarea,select,[contenteditable],[role=slider],[role=listbox],[role=combobox],[role=dialog]")) return;
      if (e.key === "ArrowLeft") go(at - 1);
      else if (e.key === "ArrowRight") go(at + 1);
      else if (e.key === "Home") go(0);
      else if (e.key === "End") go(last);
      else if (e.key === " ") setPlaying((p) => (p ? false : at < last));
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [steps.length, at, last, go]);

  const pick = (n: string) => {
    if (n === name) return;
    setName(n);
    setStep(0);
    setConfigKey(null);
  };

  const openInEmulator = async () => {
    if (!name || !cur) return;
    setOpening(true);
    try {
      const v = await replayApi.session(name, cur.i, configKey);
      save("gk.exam.session", v.id);
      save("gk.exam.draft", v.config);
      save("gk.exam.stage", "");
      location.hash = "/emulator";
    } catch (e) {
      setFailed({ error: e instanceof Error ? e.message : String(e), config: null });
    } finally {
      setOpening(false);
    }
  };

  const resumeAt = useMemo(() => (replay?.marks ?? []).filter((m) => m.kind === "resume" && m.at > 0).map((m) => m.at), [replay]);
  const missedAt = useMemo(() => steps.flatMap((s, i) => (s.landed === false ? [i] : [])), [steps]);

  const view = useMemo<ExamView | null>(() => {
    if (!cur || !replay) return null;
    const log = replay.log.filter((l) => l.step <= at) as ExamView["log"];
    return { ...cur.view, log };
  }, [cur, replay, at]);

  const listPanel = (
    <TraceList
      list={list}
      error={listError}
      idol={idol}
      onIdol={(v) => {
        setIdol(v);
        setStage(ALL);
      }}
      stage={stage}
      onStage={setStage}
      completeOnly={completeOnly}
      onCompleteOnly={setCompleteOnly}
      selected={name}
      onPick={pick}
      onReload={loadList}
    />
  );

  const player = (
    <div className="flex h-full min-h-0 flex-col">
      <PlayerHeader
        summary={replay?.summary ?? list?.find((x) => x.name === name) ?? null}
        name={name}
        info={replay?.config ?? failed?.config ?? null}
        configKey={configKey}
        onConfig={setConfigKey}
        onToggleList={() => toggle(listRef.current)}
        onEmulator={cur ? () => void openInEmulator() : undefined}
        opening={opening}
      />
      {replay && steps.length > 0 && (
        <Transport at={at} last={last} step={cur} playing={playing} onPlaying={setPlaying} onGo={go} resumes={resumeAt} missed={missedAt} />
      )}
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {!name ? (
          <Centered>
            <Empty icon={History}>No replay</Empty>
          </Centered>
        ) : loading ? (
          <Centered>
            <Empty icon={Loader2} spin>
              Replaying
            </Empty>
          </Centered>
        ) : failed && !replay ? (
          <Centered>
            <div className="flex max-w-sm flex-col items-center gap-2 px-4 text-center">
              <Empty icon={TriangleAlert}>{failed.error}</Empty>
            </div>
          </Centered>
        ) : replay && cur && view ? (
          <div className="flex flex-col">
            {failed && (
              <button
                onClick={() => setFailed(null)}
                className="mx-3 mt-3 flex items-center gap-1 self-start rounded-full bg-destructive-soft px-2 py-0.5 text-xs text-destructive hover:opacity-80 sm:mx-4"
              >
                {failed.error}
                <X className="size-3" />
              </button>
            )}
            <div className="flex flex-col gap-4 px-3 pt-3 sm:px-4 sm:pt-4">
              <ReplayChart
                steps={steps}
                turns={cur.view.turns}
                final={replay.final.engine}
                gameFinal={replay.final.game?.score ?? null}
                resumes={resumeAt}
                current={at}
                onSeek={go}
              />
              <Compare step={cur} isLast={at === last} replay={replay} />
              <Notes step={cur} />
            </div>
            <Board view={view} step={cur} />
            {!wide && (
              <div className="border-t">
                <BattleSide view={view} scroll={false} />
              </div>
            )}
          </div>
        ) : (
          <Centered>
            <Empty icon={History}>No plays</Empty>
          </Centered>
        )}
      </ScrollArea>
    </div>
  );

  return (
    <div className="h-full min-h-0">
      <ResizablePanelGroup orientation={wide ? "horizontal" : "vertical"} id={layoutId} key={layoutId} {...layout}>
        <ResizablePanel
          id="list"
          panelRef={listRef}
          defaultSize={wide ? 300 : 240}
          minSize={wide ? 220 : 100}
          maxSize={wide ? 520 : "60%"}
          collapsible
          groupResizeBehavior="preserve-pixel-size"
          className="bg-sidebar/40"
        >
          {listPanel}
        </ResizablePanel>
        <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(listRef.current)} />
        <ResizablePanel id="player" minSize={wide ? 420 : 200}>
          {player}
        </ResizablePanel>
        {wide && view && (
          <>
            <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(sideRef.current)} />
            <ResizablePanel
              id="side"
              panelRef={sideRef}
              defaultSize={280}
              minSize={200}
              maxSize={480}
              collapsible
              groupResizeBehavior="preserve-pixel-size"
              className="bg-sidebar/40"
            >
              <BattleSide view={view} />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
    </div>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-48 items-center justify-center">{children}</div>;
}

/** The board at this step: the agent's ranking on the hand, the card that really left it tagged 実行. */
function Board({ view, step }: { view: ExamView; step: ReplayStep }) {
  const [pick, setPick] = useState<{ a: Action; at: number } | null>(null);
  const played = step.played;
  const sel = pick && pick.at === step.i ? pick.a : (played ?? toAction(step.ranking.ranked[0]?.action));
  return (
    <BattleBoard
      view={view}
      ranking={step.ranking.ranked.length ? step.ranking : null}
      selected={sel}
      onSelect={(a) => setPick({ a, at: step.i })}
      played={played}
    />
  );
}

function TraceList({
  list,
  error,
  idol,
  onIdol,
  stage,
  onStage,
  completeOnly,
  onCompleteOnly,
  selected,
  onPick,
  onReload,
}: {
  list: TraceSummary[] | null;
  error: string | null;
  idol: string;
  onIdol: (v: string) => void;
  stage: string;
  onStage: (v: string) => void;
  completeOnly: boolean;
  onCompleteOnly: (v: boolean) => void;
  selected: string | null;
  onPick: (name: string) => void;
  onReload: () => void;
}) {
  const idols = useMemo(() => [...new Set((list ?? []).map((x) => x.idol))].sort(), [list]);
  const stages = useMemo(() => {
    const s = new Set((list ?? []).filter((x) => idol === ALL || x.idol === idol).map((x) => (x.stage == null ? "x" : String(x.stage))));
    return [...s].sort((a, b) => (a === "x" ? 1 : b === "x" ? -1 : Number(a) - Number(b)));
  }, [list, idol]);
  const shown = (list ?? []).filter(
    (x) =>
      (idol === ALL || x.idol === idol) &&
      (stage === ALL || (stage === "x" ? x.stage == null : String(x.stage) === stage)) &&
      (!completeOnly || x.complete),
  );
  const rowRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    rowRef.current?.scrollIntoView({ block: "nearest" });
  }, [selected, list]);
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <History className="size-3.5 text-muted-foreground" />
        <span className="text-[13px] font-semibold">Replays</span>
        <span className="text-xs text-muted-foreground tabular-nums">{list ? shown.length : ""}</span>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon-xs" variant="ghost" className="ml-auto" aria-label="Reload" onClick={onReload}>
              <RefreshCw />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Reload</TooltipContent>
        </Tooltip>
      </div>
      <div className="flex flex-col gap-2 border-b px-3 py-2">
        <div className="flex gap-2">
          <Select value={idols.includes(idol) ? idol : ALL} onValueChange={onIdol}>
            <SelectTrigger size="sm" aria-label="Idol" className="h-7 min-w-0 flex-1 gap-1.5 px-2 text-[13px] shadow-none">
              <SelectValue placeholder="Idol" />
            </SelectTrigger>
            <SelectContent position="popper" align="start">
              <SelectItem value={ALL} className="text-[13px]">
                All idols
              </SelectItem>
              {idols.map((x) => (
                <SelectItem key={x} value={x} className="text-[13px]">
                  {x}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={stages.includes(stage) ? stage : ALL} onValueChange={onStage}>
            <SelectTrigger size="sm" aria-label="Stage" className="h-7 w-24 shrink-0 gap-1.5 px-2 text-[13px] shadow-none">
              <SelectValue placeholder="Stage" />
            </SelectTrigger>
            <SelectContent position="popper" align="end">
              <SelectItem value={ALL} className="text-[13px]">
                All
              </SelectItem>
              {stages.map((s) => (
                <SelectItem key={s} value={s} className="text-[13px]">
                  {s === "x" ? "Unknown" : `Stage ${s}`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <SwitchRow id="replays-complete" label="Complete only" checked={completeOnly} onChange={onCompleteOnly} />
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {error ? (
          <Empty icon={TriangleAlert}>{error}</Empty>
        ) : !list ? (
          <Empty icon={Loader2} spin>
            Loading
          </Empty>
        ) : !shown.length ? (
          <Empty icon={History}>No traces</Empty>
        ) : (
          <div role="listbox" aria-label="Traces" className="flex flex-col py-1">
            {shown.map((x) => {
              const on = x.name === selected;
              const score = x.final?.score ?? x.last_hud;
              return (
                <HoverCard key={x.name} openDelay={400} closeDelay={50}>
                  <HoverCardTrigger asChild>
                    <button
                      ref={on ? (el) => void (rowRef.current = el) : undefined}
                      role="option"
                      aria-selected={on}
                      onClick={() => onPick(x.name)}
                      className={cn(
                        "mx-1 grid h-8 grid-cols-[2.25rem_minmax(0,1fr)_auto] items-center gap-2 rounded-[5px] px-2 text-left text-[13px] transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none motion-reduce:transition-none",
                        on ? "bg-primary text-primary-foreground" : "hover:bg-accent",
                      )}
                    >
                      <span className={cn("text-xs font-semibold tabular-nums", !on && (x.stage == null ? "text-muted-foreground" : "text-stage"))}>
                        {x.stage ?? "?"}
                      </span>
                      <span className="flex min-w-0 items-baseline gap-1.5">
                        <span className="shrink-0 tabular-nums">{when(x.started)}</span>
                        <span className={cn("truncate text-xs", on ? "text-primary-foreground/75" : "text-muted-foreground")}>
                          {idol === ALL ? x.idol : x.complete ? "" : `T${x.first_turn ?? "?"}–${x.last_turn ?? "?"}`}
                        </span>
                      </span>
                      <span className="flex items-center gap-1.5 tabular-nums">
                        <Flags summary={x} on={on} />
                        {x.config && <FileCheck2 className={cn("size-3", on ? "opacity-80" : "text-muted-foreground")} aria-label="Config snapshot" />}
                        {x.final && <ResultTag game={x.final} on={on} compact />}
                        <span className={cn(!x.complete && !x.final && !on && "text-muted-foreground")}>{score != null ? fmt(score) : "—"}</span>
                      </span>
                    </button>
                  </HoverCardTrigger>
                  <HoverCardContent side="right" align="start" className="w-64 p-3">
                    <SummaryCard summary={x} />
                  </HoverCardContent>
                </HoverCard>
              );
            })}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}

function PlayerHeader({
  summary,
  name,
  info,
  configKey,
  onConfig,
  onToggleList,
  onEmulator,
  opening,
}: {
  summary: TraceSummary | null;
  name: string | null;
  info: ConfigInfo | null;
  configKey: string | null;
  onConfig: (k: string | null) => void;
  onToggleList: () => void;
  onEmulator?: () => void;
  opening: boolean;
}) {
  const src = info ? SOURCE[info.source] : null;
  return (
    <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2">
      <Tooltip>
        <TooltipTrigger asChild>
          <Button size="icon-xs" variant="ghost" aria-label="Toggle list" onClick={onToggleList}>
            <History />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Traces</TooltipContent>
      </Tooltip>
      {summary ? (
        <span className="flex min-w-0 items-baseline gap-2 text-[13px]">
          <b className="min-w-8 truncate font-semibold">{summary.idol}</b>
          <span className="shrink-0 text-muted-foreground">{summary.stage != null ? `Stage ${summary.stage}` : "Stage ?"}</span>
          <span className="min-w-0 truncate text-xs text-muted-foreground tabular-nums max-sm:hidden">{when(summary.started)}</span>
        </span>
      ) : (
        <span className="truncate text-[13px] text-muted-foreground">{name ?? ""}</span>
      )}
      {summary && !summary.complete && <StatusBadge tone="muted">Partial</StatusBadge>}
      {summary && (summary.final || summary.missed > 0 || summary.partial_hands > 0) && (
        <HoverCard openDelay={150}>
          <HoverCardTrigger asChild>
            <button className="flex shrink-0 cursor-default items-center gap-2 rounded-md px-1 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none">
              {summary.final && <ResultTag game={summary.final} />}
              {summary.final?.score != null && <span className="text-[13px] font-semibold tabular-nums">{fmt(summary.final.score)}</span>}
              <Flags summary={summary} />
            </button>
          </HoverCardTrigger>
          <HoverCardContent align="start" className="w-64 p-3">
            <SummaryCard summary={summary} />
          </HoverCardContent>
        </HoverCard>
      )}
      {info && src && (
        <HoverCard openDelay={150}>
          <HoverCardTrigger asChild>
            <button className="cursor-default rounded-md focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none">
              <StatusBadge tone={info.deck_missing.length && info.source === "snapshot" ? "warn" : src.tone}>
                {src.label}
                {info.key && info.source !== "snapshot" ? ` ${info.key.replace(/^.*-/, "")}` : ""}
              </StatusBadge>
            </button>
          </HoverCardTrigger>
          <HoverCardContent align="start" className="flex w-80 flex-col gap-2 p-3 text-xs">
            {info.note && <p className="text-muted-foreground">{info.note}</p>}
            {info.deck_missing.length > 0 && (
              <div className="flex flex-col gap-1">
                <span className="text-muted-foreground">Hand cards not in its deck</span>
                <span className="wrap-anywhere">{info.deck_missing.join(" · ")}</span>
              </div>
            )}
            {info.candidates.length > 0 && (
              <Select value={configKey ?? AUTO} onValueChange={(v) => onConfig(v === AUTO ? null : v)}>
                <SelectTrigger size="sm" aria-label="Stage config" className="h-7 gap-1.5 px-2 text-[13px] shadow-none">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent position="popper" align="start">
                  <SelectItem value={AUTO} className="text-[13px]">
                    Auto
                  </SelectItem>
                  {info.candidates.map((c) => (
                    <SelectItem key={c.key} value={c.key} className="text-[13px]">
                      {c.key}
                      {c.fit ? "" : " (turns differ)"}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </HoverCardContent>
        </HoverCard>
      )}
      {onEmulator && (
        <Button size="xs" variant="outline" className="ml-auto" onClick={onEmulator} disabled={opening}>
          {opening ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Swords data-icon="inline-start" />}
          Emulator
        </Button>
      )}
    </div>
  );
}

function Transport({
  at,
  last,
  step,
  playing,
  onPlaying,
  onGo,
  resumes,
  missed,
}: {
  at: number;
  last: number;
  step: ReplayStep | null;
  playing: boolean;
  onPlaying: (p: boolean) => void;
  onGo: (i: number) => void;
  /** Steps a resume mark sits before, and steps whose tap did not land: ticks under the track. */
  resumes: number[];
  missed: number[];
}) {
  const pos = (i: number) => ({ left: `${(i / Math.max(1, last)) * 100}%` });
  const btn = (label: string, icon: ReactNode, onClick: () => void, disabled: boolean, key?: string) => (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="icon-xs" variant="ghost" aria-label={label} onClick={onClick} disabled={disabled}>
          {icon}
        </Button>
      </TooltipTrigger>
      <TooltipContent>
        {label}
        {key && <span className="ml-1.5 text-muted-foreground">{key}</span>}
      </TooltipContent>
    </Tooltip>
  );
  return (
    <div className="flex h-10 shrink-0 items-center gap-1 border-b px-2">
      {btn("First", <ChevronFirst />, () => onGo(0), at === 0, "Home")}
      {btn("Back", <ChevronLeft />, () => onGo(at - 1), at === 0, "←")}
      {btn(playing ? "Pause" : "Play", playing ? <Pause /> : <Play />, () => onPlaying(!playing && at < last), at >= last && !playing, "Space")}
      {btn("Forward", <ChevronRight />, () => onGo(at + 1), at >= last, "→")}
      {btn("Last", <ChevronLast />, () => onGo(last), at >= last, "End")}
      <div className="relative mx-2 flex min-w-16 flex-1 items-center self-stretch">
        <Slider min={0} max={Math.max(1, last)} step={1} value={[at]} onValueChange={([v]) => onGo(v)} aria-label="Step" disabled={last === 0} />
        {(resumes.length > 0 || missed.length > 0) && (
          <div className="pointer-events-none absolute inset-x-[6px] bottom-1 h-1.5" aria-hidden>
            {resumes.map((i) => (
              <span key={`r${i}`} className="absolute top-0 h-1.5 w-0.5 -translate-x-1/2 rounded-full bg-warning" style={pos(i)} />
            ))}
            {missed.map((i) => (
              <span key={`m${i}`} className="absolute top-0.5 size-1 -translate-x-1/2 rounded-full bg-destructive" style={pos(i)} />
            ))}
          </div>
        )}
      </div>
      <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
        {at + 1}/{last + 1}
        {step && ` · T${step.turn}`}
      </span>
    </div>
  );
}

function same(a: number | null | undefined, b: number | null | undefined) {
  return a == null || b == null || a === b;
}

function Cell({ v, off }: { v: number | null | undefined; off?: boolean }) {
  return <span className={cn("text-right tabular-nums", off && "text-destructive")}>{v == null ? "—" : fmt(v)}</span>;
}

/** Real reads against the engine at this step: score before and after the play, 体力, 元気, statuses at a turn start. */
function Compare({ step, isLast, replay }: { step: ReplayStep; isLast: boolean; replay: Replay }) {
  const e = step.engine;
  const rows: [string, number | null | undefined, number | null | undefined][] = [
    ["スコア", step.hud.score, e.before],
    ["プレイ後", step.hud_next?.score, e.after],
    ["体力", step.hud.hp, e.stamina],
    ["元気", step.hud.genki, e.genki],
  ];
  const diff = (g: number | null | undefined, x: number | null | undefined) =>
    g == null || x == null ? "" : g === x ? "=" : g ? `${x > g ? "+" : ""}${(((x - g) / g) * 100).toFixed(1)}%` : `${x - g > 0 ? "+" : ""}${x - g}`;
  const card = step.card === "SKIP" ? "スキップ" : step.card;
  return (
    <div className="grid gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,15rem)_minmax(0,1fr)]">
      <div className="grid grid-cols-[auto_1fr_1fr_3.5rem] gap-x-3 gap-y-1 text-[13px]" role="table" aria-label="実際 vs エンジン">
        <span />
        <span className="text-right text-[11px] text-muted-foreground">実際</span>
        <span className="text-right text-[11px] text-muted-foreground">エンジン</span>
        <span />
        {rows.map(([k, g, x]) => (
          <div key={k} className="contents" role="row">
            <span className="text-muted-foreground">{k}</span>
            <Cell v={g} />
            <Cell v={x} off={!same(g, x)} />
            <span className={cn("text-right text-[11px] tabular-nums", same(g, x) ? "text-muted-foreground" : "text-destructive")}>{diff(g, x)}</span>
          </div>
        ))}
        {isLast && (
          <div className="contents" role="row">
            <span className="font-medium">最終</span>
            <Cell v={replay.final.game?.score} />
            <Cell v={replay.final.engine} off={!same(replay.final.game?.score, replay.final.engine)} />
            <span
              className={cn(
                "text-right text-[11px] tabular-nums",
                same(replay.final.game?.score, replay.final.engine) ? "text-muted-foreground" : "text-destructive",
              )}
            >
              {diff(replay.final.game?.score, replay.final.engine)}
            </span>
          </div>
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-2 text-[13px]">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-muted-foreground">実行</span>
          {card ? <b className="font-semibold">{card}</b> : <span className="text-muted-foreground">なし ({step.meant})</span>}
          {card && <span className="text-xs text-muted-foreground tabular-nums">スコア {step.gain >= 0 ? "+" : ""}{fmt(step.gain)}</span>}
          {step.landed === false && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="inline-flex cursor-default items-center gap-1 self-center rounded-full bg-destructive-soft px-1.5 py-px text-[11px] font-medium text-destructive">
                  <Crosshair className="size-3" />
                  ミス
                </span>
              </TooltipTrigger>
              <TooltipContent>The next read did not confirm this tap</TooltipContent>
            </Tooltip>
          )}
          {step.hand_partial && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="inline-flex cursor-default items-center gap-1 self-center text-[11px] text-warning tabular-nums">
                  <ScanText className="size-3" />
                  hand read {step.view.hand.length}/{step.hand_count ?? "?"}
                </span>
              </TooltipTrigger>
              <TooltipContent>Cards read / cards the hand reads saw</TooltipContent>
            </Tooltip>
          )}
          {step.mirror.before != null && step.mirror.after != null && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="cursor-default text-xs text-muted-foreground tabular-nums">
                  ミラー {fmt(step.mirror.before)}→{fmt(step.mirror.after)}
                </span>
              </TooltipTrigger>
              <TooltipContent>The agent's mirror during the battle (synced to the HUD)</TooltipContent>
            </Tooltip>
          )}
        </div>
        {step.status_cmp ? (
          step.status_cmp.length ? (
            <div className="flex flex-wrap gap-x-4 gap-y-1" aria-label="ステータス 実際 / エンジン">
              {step.status_cmp.map((s) => (
                <StatusChip key={s.name} res={s.name} label={s.name}>
                  <span className={cn("tabular-nums", s.game !== s.engine && s.game != null ? "text-destructive" : "font-semibold")}>
                    {s.game ?? "?"}
                    {s.game !== s.engine && <span className="font-normal"> / {s.engine}</span>}
                  </span>
                </StatusChip>
              ))}
            </div>
          ) : (
            <span className="text-xs text-muted-foreground">ステータスなし</span>
          )
        ) : (
          <span className="text-xs text-muted-foreground">ステータス未読</span>
        )}
        {isLast && replay.final.game && <Result game={replay.final.game} />}
      </div>
    </div>
  );
}

function Notes({ step }: { step: ReplayStep }) {
  if (!step.notes.length) return null;
  return (
    <ul className="flex flex-col gap-1 text-xs">
      {step.notes.map((n, i) => {
        const Icon = NOTE_ICON.get(n.kind) ?? TriangleAlert;
        return (
          <li
            key={i}
            className={cn("flex items-start gap-1.5", n.kind === "landed" ? "text-destructive" : n.kind === "warn" ? "text-warning" : "text-muted-foreground")}
          >
            <Icon className="mt-px size-3.5 shrink-0" />
            <span className="wrap-anywhere">{n.text}</span>
          </li>
        );
      })}
    </ul>
  );
}

const passed = (g: FinalMark) => (g.result === "合格" ? true : g.result === "不合格" ? false : null);

/** The result screen as a tag: 合格 (with rank) or 不合格. */
function ResultTag({ game, on, compact }: { game: FinalMark; on?: boolean; compact?: boolean }) {
  const ok = passed(game);
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center gap-1 text-xs font-medium tabular-nums",
        on ? "text-primary-foreground" : ok === true ? "text-success" : ok === false ? "text-destructive" : "text-muted-foreground",
      )}
    >
      <span className={cn("size-[7px] rounded-full", on ? "bg-primary-foreground" : ok === true ? "bg-success" : ok === false ? "bg-destructive" : "bg-muted-foreground/40")} />
      {compact && game.rank != null ? `${game.rank}位` : (game.result ?? "?")}
      {!compact && game.rank != null && ` ${game.rank}位`}
    </span>
  );
}

/** The game's final: result, our Pt, the rivals' and the mirror's. */
function Result({ game }: { game: FinalMark }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
      <span className="text-muted-foreground">結果</span>
      <ResultTag game={game} />
      {game.score != null && <b className="font-semibold tabular-nums">{fmt(game.score)}</b>}
      {game.rivals && game.rivals.length > 0 && (
        <span className="text-xs text-muted-foreground tabular-nums">ライバル {game.rivals.map((r) => fmt(r)).join(" · ")}</span>
      )}
      {game.mirror != null && <span className="text-xs text-muted-foreground tabular-nums">ミラー {fmt(game.mirror)}</span>}
    </div>
  );
}

/** Misplays and partial hand reads of a trace, as icon counts. */
function Flags({ summary, on }: { summary: TraceSummary; on?: boolean }) {
  if (!summary.missed && !summary.partial_hands) return null;
  return (
    <span className="flex shrink-0 items-center gap-1.5 text-[11px] tabular-nums">
      {summary.missed > 0 && (
        <span className={cn("flex items-center gap-0.5", on ? "text-primary-foreground" : "text-destructive")} aria-label={`${summary.missed} missed`}>
          <Crosshair className="size-3" />
          {summary.missed}
        </span>
      )}
      {summary.partial_hands > 0 && (
        <span className={cn("flex items-center gap-0.5", on ? "text-primary-foreground/80" : "text-warning")} aria-label={`${summary.partial_hands} partial hands`}>
          <ScanText className="size-3" />
          {summary.partial_hands}
        </span>
      )}
    </span>
  );
}

/** A trace's summary on hover: the result, rivals, and what went wrong. */
function SummaryCard({ summary }: { summary: TraceSummary }) {
  const g = summary.final;
  const rows: [string, ReactNode][] = [
    ["スコア", g?.score != null ? fmt(g.score) : summary.last_hud != null ? `${fmt(summary.last_hud)} (HUD)` : "—"],
    ...(g?.rivals?.length ? ([["ライバル", g.rivals.map((r) => fmt(r)).join(" · ")]] as [string, ReactNode][]) : []),
    ["ミラー", (g?.mirror ?? summary.last_mirror) != null ? fmt((g?.mirror ?? summary.last_mirror)!) : "—"],
    ["ターン", `T${summary.first_turn ?? "?"}–${summary.last_turn ?? "?"} / ${summary.total_turns ?? "?"}`],
    ["ミス", summary.missed],
    ["誤タップ", summary.misplays],
    ["手札部分読み", summary.partial_hands],
    ["再開", summary.resumes],
  ];
  return (
    <div className="flex flex-col gap-2 text-xs">
      <div className="flex items-center gap-2">
        {g ? <ResultTag game={g} /> : <span className="text-muted-foreground">結果なし</span>}
        <span className="ml-auto text-muted-foreground tabular-nums">{when(summary.started)}</span>
      </div>
      <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <span className="text-muted-foreground">{k}</span>
            <span className="text-right tabular-nums">{v}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
