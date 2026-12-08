import { Loader2, Swords, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, StatusBadge } from "@/components/common";
import { BUDGETS, ExamBattle, ExamSide, type AutoRun, type Budget } from "@/components/ExamBattle";
import { EMPTY_STAGE, ExamSetup } from "@/components/ExamSetup";
import { Button } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ExamError, StageConfig, examApi, type Action, type ExamCard, type ExamView, type Ranking, type StageSummary } from "@/lib/exam";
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
  const [auto, setAuto] = useState<AutoRun | null>(null);
  const stopAuto = useRef(false);
  useEffect(() => () => void (stopAuto.current = true), []);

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
  /** On a phone the stacked setup panel crowds out the battle; fold it away once one starts. */
  const startBattle = (v: ExamView | undefined) => {
    show(v);
    if (v && !wide) setupRef.current?.collapse();
  };

  useEffect(() => {
    void run(async () => {
      const [c, s] = await Promise.all([examApi.cards(), examApi.stages()]);
      setCards(c);
      setStages(s);
    });
  }, [run]);

  // Resume the remembered session once; forget it if the server no longer has it.
  useEffect(() => {
    if (!sessionId || view) return;
    examApi
      .session(sessionId)
      .then(startBattle)
      // Forget it only when the server says it is gone, not on a network blip.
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

  const start = () =>
    run(async () => startBattle(await examApi.start(draft, seed ? Number(seed) : undefined)));

  const id = view?.id ?? "";
  const play = useCallback((a: Action) => void run(() => examApi.play(id, a)).then(show), [run, id, show]);
  const undo = useCallback(() => void run(() => examApi.undo(id)).then(show), [run, id, show]);
  const setHand = (names: string[]) => void run(() => examApi.hand(id, names)).then(show);
  /**
   * Autoplay one search-and-play at a time (recommend, then play the top action), so the battle, ranking and
   * progress update as it goes and Stop takes effect after the current play.
   */
  const autoplay = async () => {
    if (!view || view.done) return;
    stopAuto.current = false;
    const from = view.turn;
    setAuto({ from, plays: 0 });
    setError(null);
    let v = view;
    let plays = 0;
    try {
      while (!v.done && !stopAuto.current) {
        const r = await examApi.recommend(v.id, Number(budget));
        const best = r.ranked[0];
        if (!best || stopAuto.current) break;
        v = await examApi.play(v.id, best.action === "skip" ? "skip" : Number(best.action));
        plays += 1;
        setView(v);
        setRanking(null);
        setAuto({ from, plays });
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setMocked(examApi.mocked);
      setAuto(null);
    }
  };
  const recommend = () => {
    setThinking(true);
    void run(() => examApi.recommend(id, Number(budget))).then((r) => {
      setThinking(false);
      if (r) setRanking(r);
    });
  };
  const close = () => {
    stopAuto.current = true;
    setView(null);
    setRanking(null);
    setSessionId(null);
  };

  const header = (
    <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
      <span className="text-[13px] font-semibold">Battle</span>
      {view && (
        <span className="min-w-0 truncate text-xs text-muted-foreground tabular-nums">
          {[draft.idol, draft.stage].filter((x) => x != null && x !== "").join(" ") || "Custom"}
          {view.seed != null && ` · seed ${view.seed}`}
        </span>
      )}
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
            busy={busy || !!auto}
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
                  cards={catalogue}
                  ranking={ranking}
                  busy={busy || !!auto}
                  auto={auto}
                  onStop={() => (stopAuto.current = true)}
                  thinking={thinking}
                  budget={BUDGETS.includes(budget) ? budget : "1"}
                  onBudget={setBudget}
                  onPlay={play}
                  onUndo={undo}
                  onSetHand={setHand}
                  onRecommend={recommend}
                  onAutoplay={() => void autoplay()}
                />
              ) : resuming ? (
                <div className="flex h-full min-h-48 items-center justify-center">
                  <Empty icon={Loader2} spin>Loading</Empty>
                </div>
              ) : (
                <div className="flex h-full min-h-48 items-center justify-center">
                  <Empty icon={Swords}>No battle</Empty>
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
              defaultSize={wide ? 280 : 200}
              minSize={wide ? 200 : 100}
              maxSize={wide ? 480 : "60%"}
              collapsible
              groupResizeBehavior="preserve-pixel-size"
              className="bg-sidebar/40"
            >
              <ExamSide view={view} cards={catalogue} />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
    </div>
  );
}
