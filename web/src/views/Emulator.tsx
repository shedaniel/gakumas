import { PanelLeft, Swords, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, StatusBadge } from "@/components/common";
import { BUDGETS, ExamBattle, ExamSide, type Budget } from "@/components/ExamBattle";
import { EMPTY_STAGE, ExamSetup } from "@/components/ExamSetup";
import { Button } from "@/components/ui/button";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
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

  // Resume the remembered session once; forget it if the server no longer has it.
  useEffect(() => {
    if (!sessionId || view) return;
    examApi
      .session(sessionId)
      .then(show)
      .catch(() => setSessionId(null))
      .finally(() => setMocked(examApi.mocked));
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
  const autoplay = () => void run(() => examApi.autoplay(id, Number(budget))).then(show);
  const recommend = useCallback(() => {
    setThinking(true);
    void run(() => examApi.recommend(id, Number(budget))).then((r) => {
      setThinking(false);
      if (r) setRanking(r);
    });
  }, [run, id, budget]);
  // 毎手おすすめ: rank the plays again whenever the battle moves on.
  const [auto, setAuto] = useStored("exam.auto", false);
  useEffect(() => {
    if (auto && view && !view.done && !ranking && !busy && !thinking && !error) recommend();
  }, [auto, view, ranking, busy, thinking, error, recommend]);
  const close = () => {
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
          {[draft.idol, draft.stage].filter(Boolean).join(" ")} · {view.id}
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
            busy={busy}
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
                  busy={busy}
                  thinking={thinking}
                  budget={BUDGETS.includes(budget) ? budget : "1"}
                  onBudget={setBudget}
                  auto={auto}
                  onAuto={setAuto}
                  onPlay={play}
                  onUndo={undo}
                  onSetHand={setHand}
                  onRecommend={recommend}
                  onAutoplay={autoplay}
                  onStage={setStage}
                />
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
              defaultSize={wide ? 280 : 240}
              minSize={wide ? 200 : 100}
              maxSize={wide ? 480 : "60%"}
              collapsible
              groupResizeBehavior="preserve-pixel-size"
              className="bg-sidebar/40"
            >
              <ExamSide view={view} />
            </ResizablePanel>
          </>
        )}
      </ResizablePanelGroup>
    </div>
  );
}
