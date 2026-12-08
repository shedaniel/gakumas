import { FastForward, Hand, Sparkles, SkipForward, Square, Undo2, Wand2 } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { BattleBoard } from "@/components/BattleBoard";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Toggle } from "@/components/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Action, ExamView, Ranking, StagePatch } from "@/lib/exam";
import { cn } from "@/lib/utils";

export const BUDGETS = ["0.5", "1", "2", "4"] as const;
export type Budget = (typeof BUDGETS)[number];

/** A running autoplay: the turn it started on and the plays made so far. */
export type AutoRun = { from: number; plays: number };

function SetHandDialog({ view, onSet, busy }: { view: ExamView; onSet: (names: string[]) => void; busy: boolean }) {
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [text, setText] = useState("");
  useEffect(() => {
    if (open) setPicked(view.hand.map((c) => c.name));
  }, [open, view.hand]);
  /** Every card that could be in hand now, once each. */
  const pool = useMemo(
    () => [...new Set([...view.hand.map((c) => c.name), ...view.deck, ...view.discard])].sort(),
    [view.hand, view.deck, view.discard],
  );
  const addTyped = () => {
    const names = text.split(/[,、\n]/).map((x) => x.trim()).filter(Boolean);
    if (names.length) setPicked((p) => [...p, ...names]);
    setText("");
  };
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="ghost" className="h-7 gap-1 px-2 text-[13px]" disabled={busy || view.done}>
          <Hand /> <span className="max-sm:sr-only">手札指定…</span>
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Hand</DialogTitle>
        </DialogHeader>
        <div className="flex min-h-9 flex-wrap gap-1 rounded-md border p-1.5">
          {picked.map((n, i) => (
            <button
              key={i}
              onClick={() => setPicked((p) => p.filter((_, j) => j !== i))}
              className="rounded bg-primary-soft px-1.5 py-0.5 text-xs text-primary transition-colors hover:bg-destructive-soft hover:text-destructive"
            >
              {n}
            </button>
          ))}
        </div>
        <Input
          value={text}
          placeholder="Card name"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), addTyped())}
          className="h-7 text-xs md:text-xs"
        />
        <div className="flex max-h-48 flex-wrap gap-1 overflow-y-auto">
          {pool.map((n) => (
            <button
              key={n}
              onClick={() => setPicked((p) => [...p, n])}
              className="rounded border px-1.5 py-0.5 text-xs transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
            >
              {n}
            </button>
          ))}
        </div>
        <DialogFooter>
          <Button size="sm" variant="ghost" onClick={() => setPicked([])}>
            Clear
          </Button>
          <Button
            size="sm"
            disabled={!picked.length}
            onClick={() => {
              onSet(picked);
              setOpen(false);
            }}
          >
            Set
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** A key hint inside a button. */
function Kbd({ children }: { children: string }) {
  return <kbd className="ml-0.5 hidden font-sans text-[11px] text-muted-foreground sm:inline">{children}</kbd>;
}

function ToolButton({ tip, children, ...props }: { tip: string; children: ReactNode } & React.ComponentProps<typeof Button>) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="sm" variant="ghost" className="h-7 gap-1 px-2 text-[13px]" {...props}>
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{tip}</TooltipContent>
    </Tooltip>
  );
}

export function ExamBattle({
  view,
  ranking,
  busy,
  thinking,
  budget,
  onBudget,
  auto,
  onAuto,
  onPlay,
  onUndo,
  onSetHand,
  onRecommend,
  onAutoplay,
  autoRun,
  onStop,
  onStage,
}: {
  view: ExamView;
  ranking: Ranking | null;
  busy: boolean;
  thinking: boolean;
  budget: Budget;
  onBudget: (b: Budget) => void;
  auto: boolean;
  onAuto: (on: boolean) => void;
  onPlay: (a: Action) => void;
  onUndo: () => void;
  onSetHand: (names: string[]) => void;
  onRecommend: () => void;
  onAutoplay: () => void;
  /** The browser-side autoplay in progress, if any. */
  autoRun: AutoRun | null;
  onStop: () => void;
  onStage: (p: StagePatch) => void;
}) {
  const [picked, setPicked] = useState<number | "skip" | null>(null);
  // Only playable rows can be selected. Until the user picks one, the selection is the solver's best
  // play in auto mode (once ranked), else the first playable card, else スキップ. A new hand clears it.
  const choices: (number | "skip")[] = view.done ? [] : [...view.hand.filter((c) => c.playable).map((c) => c.inst), "skip"];
  const top = ranking?.ranked[0]?.action;
  const best_ = top === "skip" ? "skip" : typeof top === "number" ? top : null;
  const fallback = auto && best_ !== null && choices.includes(best_) ? best_ : (choices[0] ?? null);
  const selected = picked !== null && choices.includes(picked) ? picked : fallback;
  const handKey = view.hand.map((c) => c.inst).join(",") + `|${view.turn}|${view.log.length}`;
  useEffect(() => setPicked(null), [handKey]);

  // Digits play the nth card, S skips, Z undoes, B asks for the best play, ↑↓ move the selection and
  // Enter plays it. Ignored while typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLElement && e.target.closest("input, textarea, [role=dialog]")) return;
      if (e.metaKey || e.ctrlKey || e.altKey || busy) return;
      const keys = choices;
      const n = Number(e.key);
      if (n >= 1 && n <= view.hand.length && view.hand[n - 1].playable) onPlay(view.hand[n - 1].inst);
      else if (e.key === "s" && !view.done) onPlay("skip");
      else if (e.key === "z" && view.can_undo) onUndo();
      else if (e.key === "b" && !view.done) onRecommend();
      else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && selected !== null) {
        e.preventDefault();
        const i = keys.indexOf(selected);
        setPicked(keys[Math.max(0, Math.min(keys.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))]);
      } else if (e.key === "Enter" && selected !== null && !view.done) onPlay(selected);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view, busy, selected, choices, onPlay, onUndo, onRecommend]);

  return (
    <div className="flex flex-col">
      <div className="sticky top-0 z-10 bg-background/95 backdrop-blur">
        <div className="flex h-9 items-center gap-0.5 border-b px-2">
          <ToolButton tip="スキップ (S)" onClick={() => onPlay("skip")} disabled={busy || view.done}>
            <SkipForward /> <span className="max-sm:sr-only">スキップ</span>
            <Kbd>S</Kbd>
          </ToolButton>
          <ToolButton tip="戻す (Z)" onClick={onUndo} disabled={busy || !view.can_undo}>
            <Undo2 /> <span className="max-sm:sr-only">戻す</span>
            <Kbd>Z</Kbd>
          </ToolButton>
          <SetHandDialog view={view} onSet={onSetHand} busy={busy} />
          <div className="ml-auto flex items-center gap-1">
            <ToggleGroup
              type="single"
              variant="outline"
              size="sm"
              spacing={0}
              aria-label="Search budget"
              value={budget}
              onValueChange={(v) => v && onBudget(v as Budget)}
              className="max-sm:hidden"
            >
              {BUDGETS.map((b) => (
                <ToggleGroupItem key={b} value={b} className="h-6 px-1.5 text-[11px] tabular-nums data-[state=on]:bg-accent data-[state=on]:font-semibold">
                  {b}s
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
            <Tooltip>
              <TooltipTrigger asChild>
                <Toggle
                  size="sm"
                  pressed={auto}
                  onPressedChange={onAuto}
                  aria-label="毎手おすすめ"
                  className="h-7 px-2 data-[state=on]:bg-primary-soft data-[state=on]:text-primary"
                >
                  <Wand2 />
                </Toggle>
              </TooltipTrigger>
              <TooltipContent>毎手おすすめを計算</TooltipContent>
            </Tooltip>
            <ToolButton tip="おすすめ (B)" onClick={onRecommend} disabled={busy || view.done}>
              <Sparkles className={cn(thinking && "animate-pulse text-primary")} /> <span className="max-sm:sr-only">おすすめ</span>
              <Kbd>B</Kbd>
            </ToolButton>
            {autoRun ? (
              <ToolButton tip="この手で停止" onClick={onStop} className="h-7 gap-1 px-2 text-[13px] text-primary">
                <Square className="fill-current" /> <span className="max-sm:sr-only">停止</span>
              </ToolButton>
            ) : (
              <ToolButton tip="最後まで自動プレイ" onClick={onAutoplay} disabled={busy || view.done}>
                <FastForward /> <span className="max-sm:sr-only">自動</span>
              </ToolButton>
            )}
          </div>
        </div>
        {autoRun && (
          <div
            role="progressbar"
            aria-label="自動プレイ"
            aria-valuemin={0}
            aria-valuemax={view.max_turns - autoRun.from + 1}
            aria-valuenow={Math.max(0, view.turn - autoRun.from)}
            className="flex h-8 animate-in items-center gap-3 border-b bg-primary-soft/40 px-3 text-xs duration-150 fade-in-0 motion-reduce:animate-none"
          >
            <FastForward className="size-3.5 shrink-0 text-primary" />
            <span className="shrink-0 tabular-nums">
              {Math.min(view.turn, view.max_turns)}/{view.max_turns}
            </span>
            <span className="h-1 min-w-16 flex-1 overflow-hidden rounded-full bg-secondary">
              <span
                className="block h-full rounded-full bg-primary transition-[width] duration-200 ease-out motion-reduce:transition-none"
                style={{ width: `${(Math.max(0, view.turn - autoRun.from) / Math.max(1, view.max_turns - autoRun.from + 1)) * 100}%` }}
              />
            </span>
            <span className="shrink-0 text-muted-foreground tabular-nums">{autoRun.plays}手</span>
          </div>
        )}
      </div>

      <BattleBoard
        view={view}
        ranking={ranking}
        selected={selected}
        onSelect={setPicked}
        busy={busy}
        onPlay={onPlay}
        onStage={onStage}
        timeline={auto}
      />
    </div>
  );
}

