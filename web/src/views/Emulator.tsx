import { Loader2, PanelLeft, Swords, Trophy, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, StatusBadge } from "@/components/common";
import { BattleSide } from "@/components/BattleBoard";
import { BenchBrowser, ConvHover, ConvTag } from "@/components/BenchBrowser";
import { BUDGETS, ExamBattle, type AutoRun, type Budget } from "@/components/ExamBattle";
import { EMPTY_STAGE, ExamSetup } from "@/components/ExamSetup";
import { Button } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  ExamError,
  StageConfig,
  examApi,
  turnType,
  type Action,
  type ExamCard,
  type ExamView,
  type Ranking,
  type StagePatch,
  type StageSummary,
} from "@/lib/exam";
import { GbenchTag } from "@/lib/gbench";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

/**
 * Emulator: play a stage/exam battle against the server-side sim (server/gk/exam) without the game.
 * Setup on the left, the battle in the middle, log and piles on the right. The session id, stage
 * draft, seed and search budget are remembered per browser, so a reload resumes the same battle.
 */
export function EmulatorPage() {
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "exam.main" : "exam.main.narrow";
  const layout = useStoredLayout(layoutId);
  const setupRef = usePanelRef();
  const sideRef = usePanelRef();

  const [cards, setCards] = useState<ExamCard[]>([]);
  const [stages, setStages] = useState<StageSummary[]>([]);
  const [stageKey, setStageKey] = useStored("exam.stage", "");
  const [storedDraft, setDraft] = useStored<StageConfig>("exam.draft", EMPTY_STAGE);
  const draft = useMemo(() => StageConfig.catch(EMPTY_STAGE).parse(storedDraft), [storedDraft]);
  const [seed, setSeed] = useStored("exam.seed", "");
  const [budget, setBudget] = useStored<Budget>("exam.budget", "1");
  const [sessionId, setSessionId] = useStored<string | null>("exam.session", null);

  const [view, setView] = useState<ExamView | null>(null);
  const [ranking, setRanking] = useState<Ranking | null>(null);
  const [busy, setBusy] = useState(false);
  const [thinking, setThinking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mocked, setMocked] = useState(false);
  const [resuming, setResuming] = useState(() => !!sessionId);
  const [autoRun, setAutoRun] = useState<AutoRun | null>(null);
  const stopAuto = useRef(false);
  /** Bumped when the battle is closed or the page unmounts, so a running autoplay drops its last result. */
  const autoGen = useRef(0);
  useEffect(() => () => void (stopAuto.current = true, autoGen.current++), []);

  const catalogue = useMemo(() => new Map(cards.map((c) => [c.name, c])), [cards]);

  /** Runs one API call with the busy flag, error pill and mock flag kept in step. */
  const run = useCallback(async <T,>(f: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await f();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return undefined;
    } finally {
      setMocked(examApi.mocked);
      setBusy(false);
    }
  }, []);

  const show = useCallback(
    (v: ExamView | undefined) => {
      if (!v) return;
      setView(v);
      setRanking(null);
      setSessionId(v.id);
    },
    [setSessionId],
  );

  useEffect(() => {
    void run(async () => {
      const [c, s] = await Promise.all([examApi.cards(), examApi.stages()]);
      setCards(c);
      setStages(s);
    });
  }, [run]);

  // Resume the remembered session once. Forget it only when the server says it is gone, not on a network blip.
  useEffect(() => {
    if (!sessionId || view) return;
    examApi
      .session(sessionId)
      .then(show)
      .catch((e) => {
        if (e instanceof ExamError) setSessionId(null);
        else setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        setMocked(examApi.mocked);
        setResuming(false);
      });
  }, []);

  const pickStage = (key: string) => {
    setStageKey(key);
    if (!key) return;
    void run(async () => setDraft(await examApi.stage(key)));
  };

  /** Starts a battle and folds Setup away so the board gets the room; double-click its edge to reopen. */
  const start = () =>
    run(async () => {
      show(await examApi.start(draft, seed ? Number(seed) : undefined));
      fold.current = true;
    });
  /** A gakumas-bench problem: its config becomes the draft and starts at once, seeded by the slot like a bench run. */
  const [benchOpen, setBenchOpen] = useState(false);
  const bench = useMemo(() => {
    const r = GbenchTag.safeParse((draft as { gbench?: unknown }).gbench);
    return r.success ? r.data : null;
  }, [draft]);
  const openBench = async (config: StageConfig, slot: number) => {
    const v = await examApi.start(config, slot);
    stopAuto.current = true;
    autoGen.current++;
    setStageKey("");
    setDraft(config);
    setSeed(String(slot));
    show(v);
    setMocked(examApi.mocked);
    setBenchOpen(false);
    fold.current = true;
  };
  // After the side panel mounts (it resets the group's layout), so one frame later.
  const fold = useRef(false);
  useEffect(() => {
    if (!fold.current || !view) return;
    fold.current = false;
    const raf = requestAnimationFrame(() => setupRef.current?.collapse());
    return () => cancelAnimationFrame(raf);
  }, [view, setupRef]);

  const id = view?.id ?? "";
  const play = useCallback((a: Action) => void run(() => examApi.play(id, a)).then(show), [run, id, show]);
  const undo = useCallback(() => void run(() => examApi.undo(id)).then(show), [run, id, show]);
  const setHand = (names: string[]) => void run(() => examApi.hand(id, names)).then(show);
  /** Live stage edits; mirrored into the draft when it is the same track, so a restart keeps them. */
  const setStage = (patch: StagePatch) =>
    void run(() => examApi.setStage(id, patch)).then((v) => {
      show(v);
      if (v && v.turns.length === draft.turns.length)
        setDraft({ ...draft, mults: v.mults, turns: v.turns.map((t) => turnType(t.type)) });
    });
  /**
   * Autoplay from the browser one search-and-play at a time (recommend, then play the top action), so the
   * board and progress update each play and Stop takes effect after the current one.
   */
  const autoplay = async () => {
    if (!view || view.done || autoRun) return;
    stopAuto.current = false;
    const gen = autoGen.current;
    const from = view.turn;
    setAutoRun({ from, plays: 0 });
    setError(null);
    let v = view;
    let plays = 0;
    try {
      while (!v.done && !stopAuto.current) {
        const r = await examApi.recommend(v.id, Number(budget));
        const top = r.ranked[0];
        if (!top || stopAuto.current) break;
        v = await examApi.play(v.id, top.action === "skip" ? "skip" : Number(top.action));
        plays += 1;
        if (gen !== autoGen.current) return;
        setView(v);
        setRanking(null);
        setAutoRun({ from, plays });
      }
    } catch (e) {
      if (gen === autoGen.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      setMocked(examApi.mocked);
      setAutoRun(null);
    }
  };
  /** Shows a ranking. The server stored it as the current move's prediction; mirror that so the chart needn't refetch. */
  const take = useCallback((r: Ranking, sid: string) => {
    setRanking(r);
    const top = r.ranked[0];
    const p10 = top?.p10;
    const p90 = top?.p90;
    setView((v) => {
      if (!v || v.id !== sid || !v.timeline.length) return v;
      const next = { ...v, projection: r.projection ?? v.projection };
      if (!top || p10 == null || p90 == null) return next;
      const pred = { mean: top.mean, p10, p50: top.p50, p90, se: top.se, name: top.name };
      return { ...next, timeline: [...v.timeline.slice(0, -1), { ...v.timeline[v.timeline.length - 1], pred }] };
    });
  }, []);
  const recommend = useCallback(() => {
    setThinking(true);
    void run(() => examApi.recommend(id, Number(budget))).then((r) => {
      setThinking(false);
      if (r) take(r, id);
    });
  }, [run, id, budget, take]);
  // A precomputed ranking that the server keeps refining: fetch it once more when the refinement is done,
  // unless the battle has moved on (a new view clears the ranking, which cancels this).
  useEffect(() => {
    if (!ranking?.precomputed?.refining || !view) return;
    const at = view;
    let stale = false;
    const t = setTimeout(() => {
      void examApi
        .recommend(at.id, Number(budget))
        .then((r) => !stale && take(r, at.id))
        .catch(() => {});
    }, Number(budget) * 1000 + 250);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [ranking, view, budget, take]);
  // 毎手おすすめ: rank the plays again whenever the battle moves on.
  const [auto, setAuto] = useStored("exam.auto", false);
  useEffect(() => {
    if (auto && !autoRun && view && !view.done && !ranking && !busy && !thinking && !error) recommend();
  }, [auto, autoRun, view, ranking, busy, thinking, error, recommend]);
  const close = () => {
    stopAuto.current = true;
    autoGen.current++;
    setView(null);
    setRanking(null);
    setSessionId(null);
  };

  const header = (
    <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
      <Tooltip>
        <TooltipTrigger asChild>
          <Button size="icon-xs" variant="ghost" aria-label="Setup" className="-ml-1.5" onClick={() => toggle(setupRef.current)}>
            <PanelLeft />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Setup</TooltipContent>
      </Tooltip>
      <span className="text-[13px] font-semibold">Battle</span>
      {view && (
        <span className="truncate text-xs text-muted-foreground">
          {[draft.idol, draft.stage].filter((x) => x != null && x !== "").join(" ") || "Custom"}
          {view.seed != null && ` · seed ${view.seed}`}
        </span>
      )}
      {view && bench && (
        <ConvHover status={bench.status} reasons={bench.reasons}>
          <button
            onClick={() => setBenchOpen(true)}
            aria-label="gakumas-bench"
            className="flex min-w-0 shrink-0 items-center gap-1.5 rounded-sm px-1 text-xs text-muted-foreground hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
          >
            <Trophy className="size-3.5" />
            <span className="tabular-nums">
              {bench.id} · slot {bench.slot}
              {bench.best_known != null && ` · best ${bench.best_known.toLocaleString()}`}
            </span>
            {bench.status !== "ok" && <ConvTag status={bench.status} className="text-warning" />}
          </button>
        </ConvHover>
      )}
      {!(view && bench) && <Tooltip>
        <TooltipTrigger asChild>
          <Button size="icon-xs" variant="ghost" aria-label="gakumas-bench" onClick={() => setBenchOpen(true)}>
            <Trophy />
          </Button>
        </TooltipTrigger>
        <TooltipContent>gakumas-bench</TooltipContent>
      </Tooltip>}
      {mocked && (
        <Tooltip>
          <TooltipTrigger asChild>
            <span>
              <StatusBadge tone="warn">Mock</StatusBadge>
            </span>
          </TooltipTrigger>
          <TooltipContent>/api/exam not available; toy in-browser sim</TooltipContent>
        </Tooltip>
      )}
      {error && (
        <button
          onClick={() => setError(null)}
          className="ml-auto flex max-w-[60%] animate-in items-center gap-1 truncate rounded-full bg-destructive-soft px-2 py-0.5 text-xs text-destructive duration-150 fade-in-0 hover:opacity-80 motion-reduce:animate-none"
        >
          <span className="truncate">{error}</span>
          <X className="size-3 shrink-0" />
        </button>
      )}
      {view && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon-xs" variant="ghost" aria-label="Close battle" className={error ? "" : "ml-auto"} onClick={close}>
              <X />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Close</TooltipContent>
        </Tooltip>
      )}
    </div>
  );

  return (
    <div className="h-full min-h-0">
      <ResizablePanelGroup orientation={wide ? "horizontal" : "vertical"} id={layoutId} key={layoutId} {...layout}>
        <ResizablePanel
          id="setup"
          panelRef={setupRef}
          defaultSize={wide ? 320 : 360}
          minSize={wide ? 260 : 120}
          maxSize={wide ? 520 : "70%"}
          collapsible
          groupResizeBehavior="preserve-pixel-size"
          className="bg-sidebar/40"
        >
          <ExamSetup
            stages={stages}
            stageKey={stageKey}
            onStageKey={pickStage}
            draft={draft}
            onDraft={setDraft}
            cards={catalogue}
            seed={seed}
            onSeed={setSeed}
            onStart={start}
            busy={busy || !!autoRun}
          />
        </ResizablePanel>
        <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(setupRef.current)} />
        <ResizablePanel id="battle" minSize={wide ? 420 : 200}>
          <div className="flex h-full flex-col">
            {header}
            <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
              {view ? (
                <ExamBattle
                  view={view}
                  ranking={ranking}
                  busy={busy || !!autoRun}
                  thinking={thinking}
                  budget={BUDGETS.includes(budget) ? budget : "1"}
                  onBudget={setBudget}
                  auto={auto}
                  onAuto={setAuto}
                  onPlay={play}
                  onUndo={undo}
                  onSetHand={setHand}
                  onRecommend={recommend}
                  onAutoplay={() => void autoplay()}
                  autoRun={autoRun}
                  onStop={() => (stopAuto.current = true)}
                  onStage={setStage}
                />
              ) : resuming ? (
                <div className="flex h-full min-h-48 items-center justify-center">
                  <Empty icon={Loader2} spin>
                    Loading
                  </Empty>
                </div>
              ) : (
                <div className="flex h-full min-h-48 items-center justify-center">
                  <div className="flex flex-col items-center gap-2">
                    <Empty icon={Swords}>No battle</Empty>
                    <Button size="sm" variant="outline" onClick={() => setBenchOpen(true)}>
                      <Trophy data-icon="inline-start" />
                      gakumas-bench
                    </Button>
                  </div>
                </div>
              )}
            </ScrollArea>
          </div>
        </ResizablePanel>
        {view && (
          <>
            <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(sideRef.current)} />
            <ResizablePanel
              id="side"
              panelRef={sideRef}
              defaultSize={wide ? 280 : 240}
              minSize={wide ? 200 : 100}
              maxSize={wide ? 480 : "60%"}
              collapsible
              groupResizeBehavior="preserve-pixel-size"
              className="bg-sidebar/40"
            >
              <BattleSide view={view} />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
      <BenchBrowser open={benchOpen} onOpenChange={setBenchOpen} onOpen={openBench} busy={busy || !!autoRun} />
    </div>
  );
}
