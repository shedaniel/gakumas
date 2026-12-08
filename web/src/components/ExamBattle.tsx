import { CircleAlert, FastForward, Flag, Hand, Layers, Package, ScrollText, Sparkles, SkipForward, Square, Undo2, Wand2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Empty, Panel } from "@/components/common";
import { CardPreview, HandList, ItemList, StatusStrip, StatusTags, fmt } from "@/components/ExamBoard";
import { ScoreTimeline } from "@/components/ExamTimeline";
import { CardIcon, MultFields, TYPE_BG, TYPE_LABEL, TYPE_TEXT } from "@/components/ExamSetup";
import { RuleBody, RuleCard, WithSource } from "@/components/RuleView";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Toggle } from "@/components/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { TURN_TYPES, turnType, type Action, type ExamView, type Ranking, type StagePatch } from "@/lib/exam";
import { loadRuleDb, type RuleDb } from "@/lib/rules";
import { cn } from "@/lib/utils";

/** Soft type-tinted turn tiles: Vo pink, Da blue, Vi orange, "?" grey (the current turn is solid). */
const TYPE_TILE: Record<string, string> = {
  vo: "border-vo/35 bg-vo/12 text-vo",
  da: "border-da/35 bg-da/12 text-da",
  vi: "border-vi/40 bg-vi/14 text-vi",
  "?": "border-border bg-secondary text-muted-foreground",
};

export const BUDGETS = ["0.5", "1", "2", "4"] as const;
export type Budget = (typeof BUDGETS)[number];

/** A running autoplay: the turn it started on and the plays made so far. */
export type AutoRun = { from: number; plays: number };

/**
 * Turn chips: type colour and multiplier, current one raised and kept in view, events flagged with
 * their text and rule on hover. A chip opens a type picker, and the Vo/Da/Vi fields below set each
 * type's multiplier; both edit the running session.
 */
function TurnTrack({ view, busy, onStage }: { view: ExamView; busy: boolean; onStage: (p: StagePatch) => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const events = new Map<number, ExamView["events_ahead"]>();
  for (const e of view.events_ahead) events.set(e.turn, [...(events.get(e.turn) ?? []), e]);
  // Centre the current turn in the track by scrolling the track only, so the page never jumps.
  const trackRef = useRef<HTMLDivElement>(null);
  const nowRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const track = trackRef.current;
    const el = nowRef.current;
    if (!track || !el) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    track.scrollTo({ left: el.offsetLeft - (track.clientWidth - el.offsetWidth) / 2, behavior: reduce ? "auto" : "smooth" });
  }, [view.turn, view.done]);
  const setType = (i: number, ty: (typeof TURN_TYPES)[number]) => {
    setOpen(null);
    if (turnType(view.turns[i]?.type) !== ty) onStage({ turns: view.turns.map((t, j) => (j === i ? ty : turnType(t.type))) });
  };
  return (
    <div className="flex flex-col gap-2">
      <div ref={trackRef} className="relative flex gap-1 overflow-x-auto p-1 pb-1.5" role="list" aria-label="Turns">
        {view.turns.map((t, i) => {
          const n = i + 1;
          const ty = turnType(t.type);
          const past = n < view.turn || view.done;
          const now = n === view.turn && !view.done;
          const ev = events.get(n);
          const chip = (
            <PopoverTrigger asChild>
              <button
                ref={now ? nowRef : undefined}
                role="listitem"
                aria-current={now ? "step" : undefined}
                aria-label={`Turn ${n} ${TYPE_LABEL[ty]} ×${+t.mult.toFixed(2)}`}
                disabled={busy}
                className={cn(
                  "relative flex h-10 min-w-12 flex-1 flex-col items-center justify-center gap-0.5 rounded-[5px] border tabular-nums transition-[filter,opacity] duration-150 ease-out hover:brightness-95 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:cursor-default motion-reduce:transition-none dark:hover:brightness-125",
                  TYPE_TILE[ty],
                  past && "opacity-45",
                  now && cn(TYPE_BG[ty], "border-transparent text-white ring-2 ring-foreground/70 ring-offset-1 ring-offset-background"),
                  open === i && !now && "brightness-95",
                )}
              >
                <span className={cn("text-[10px] leading-none", now ? "text-white/85" : "opacity-75")}>{n}</span>
                <span className="text-xs leading-none font-semibold">×{+t.mult.toFixed(2)}</span>
                {ev && <Flag className="absolute top-1 right-1 size-2.5 opacity-70" />}
              </button>
            </PopoverTrigger>
          );
          return (
            <Popover key={i} open={open === i} onOpenChange={(o) => setOpen(o ? i : null)}>
              {ev ? (
                <HoverCard open={hover === i && open !== i} onOpenChange={(o) => setHover(o ? i : hover === i ? null : hover)} openDelay={200} closeDelay={50}>
                  <HoverCardTrigger asChild>{chip}</HoverCardTrigger>
                  <HoverCardContent side="bottom" className="flex w-80 flex-col gap-3 p-3">
                    {ev.map((e, j) => (
                      <div key={j} className="flex flex-col gap-1.5">
                        <div className="flex items-baseline gap-1.5 text-xs font-medium">
                          <Flag className="size-3 shrink-0 self-center text-muted-foreground" />
                          <span className="wrap-anywhere">{e.text}</span>
                        </div>
                        {e.rules?.length ? <RuleBody rules={e.rules} /> : null}
                      </div>
                    ))}
                  </HoverCardContent>
                </HoverCard>
              ) : (
                chip
              )}
              <PopoverContent side="bottom" className="w-auto flex-row gap-0 p-1" aria-label={`Turn ${n} type`}>
                {TURN_TYPES.map((x) => (
                  <button
                    key={x}
                    onClick={() => setType(i, x)}
                    aria-pressed={x === ty}
                    className={cn(
                      "flex h-7 w-9 items-center justify-center rounded-sm text-xs font-semibold transition-colors duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none motion-reduce:transition-none",
                      x === ty ? cn(TYPE_BG[x], "text-white hover:opacity-90", x === "?" && "hover:bg-muted-foreground/60") : TYPE_TEXT[x],
                    )}
                  >
                    {TYPE_LABEL[x]}
                  </button>
                ))}
              </PopoverContent>
            </Popover>
          );
        })}
      </div>
      <MultFields mults={view.mults} lazy disabled={busy} onChange={(mults) => onStage({ mults })} className="max-w-sm" />
    </div>
  );
}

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
  const best = ranking?.ranked[0] ?? null;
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
  const card = view.hand.find((c) => c.inst === selected);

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

      <div className="flex flex-col gap-4 p-3 sm:p-4">
        <TurnTrack view={view} busy={busy} onStage={onStage} />
        {(auto || view.timeline.some((p) => p.pred)) && <ScoreTimeline view={view} />}
        <div className="flex flex-col gap-2 border-y py-3">
          <StatusStrip view={view} predicted={best} />
          <StatusTags statuses={view.statuses} />
          {view.unparsed.length > 0 && (
            <HoverCard openDelay={200}>
              <HoverCardTrigger asChild>
                <span className="flex w-fit cursor-default items-center gap-1 text-xs text-warning">
                  <CircleAlert className="size-3" /> 未対応 {view.unparsed.length}
                </span>
              </HoverCardTrigger>
              <HoverCardContent className="w-80 p-3">
                <ul className="flex flex-col gap-1 text-xs">
                  {view.unparsed.map((l, i) => (
                    <li key={i}>{l}</li>
                  ))}
                </ul>
              </HoverCardContent>
            </HoverCard>
          )}
        </div>

        {view.done ? (
          <div className="flex items-baseline gap-2 text-[13px]">
            <Flag className="size-3.5 self-center text-muted-foreground" /> 最終スコア <b className="text-base tabular-nums">{fmt(view.score)}</b>
          </div>
        ) : (
          <>
            <HandList view={view} ranking={ranking} selected={selected} busy={busy} onSelect={setPicked} onPlay={onPlay} />
            {card && <CardPreview card={card} />}
          </>
        )}
      </div>
    </div>
  );
}

/** The rule DB once loaded, for pile hovers. */
function useRuleDb(): RuleDb | null {
  const [db, setDb] = useState<RuleDb | null>(null);
  useEffect(() => {
    let live = true;
    void loadRuleDb().then((d) => live && setDb(d));
    return () => {
      live = false;
    };
  }, []);
  return db;
}

const TURN_DOT: Record<string, string> = { vo: "bg-vo", da: "bg-da", vi: "bg-vi" };

/** Right column: events ahead (as rules), the log, then the piles. */
export function ExamSide({ view }: { view: ExamView }) {
  const db = useRuleDb();
  const icons = useMemo(() => new Map(view.hand.map((c) => [c.name, c.icon])), [view.hand]);
  const piles: [string, string[]][] = [
    ["山札", view.deck],
    ["捨札", view.discard],
    ["除外", view.removed],
    ["保留", view.held],
  ];
  const typeOf = (t: number) => view.turns[t - 1]?.type ?? "";
  return (
    <ScrollArea className="h-full [&_[data-slot=scroll-area-viewport]>div]:!block">
      {view.items.length > 0 && (
        <Panel id="exam.items" title="Pアイテム" icon={<Package />} summary={view.items.length}>
          <ItemList items={view.items} />
        </Panel>
      )}
      {view.events_ahead.length > 0 && (
        <Panel id="exam.events" title="イベント" icon={<Flag />} summary={view.events_ahead.length}>
          <ol className="flex flex-col gap-2.5">
            {view.events_ahead.map((e, i) => (
              <li key={i} className="flex gap-2">
                <span className="flex h-5 w-8 shrink-0 items-center gap-1 text-xs text-muted-foreground tabular-nums">
                  <span aria-hidden className={cn("size-[7px] rounded-full", TURN_DOT[typeOf(e.turn)] ?? "bg-muted-foreground/60")} />
                  {e.turn}
                </span>
                <div className="min-w-0 flex-1">
                  {e.rules?.length ? (
                    <WithSource source={[e.text]} ruleText={e.rule_text ?? undefined}>
                      <RuleBody rules={e.rules} />
                    </WithSource>
                  ) : (
                    <span className="text-xs wrap-anywhere">{e.text}</span>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </Panel>
      )}
      <Panel id="exam.log" title="ログ" icon={<ScrollText />} summary={view.log.length || undefined}>
        {view.log.length ? (
          <ol className="flex flex-col text-xs">
            {[...view.log].reverse().map((l, i) => (
              <li
                key={i}
                className={cn(
                  "flex gap-2 border-b border-border/50 py-1 last:border-b-0",
                  (l.kind === "turn" || l.kind === "end") && "font-semibold",
                  l.kind === "event" && "text-primary",
                  l.kind === "turn_end" && "text-muted-foreground",
                )}
              >
                <span className="flex w-5 shrink-0 items-center justify-end gap-1 text-muted-foreground tabular-nums">
                  {l.kind === "turn" && <span className={cn("size-1.5 rounded-full", TURN_DOT[typeOf(l.turn)] ?? "bg-muted-foreground")} />}
                  {l.turn}
                </span>
                {l.kind === "play" && <CardIcon src={l.icon} name={l.name ?? ""} className="mt-px size-4" />}
                <span className="min-w-0 wrap-anywhere">{l.text}</span>
              </li>
            ))}
          </ol>
        ) : (
          <Empty icon={ScrollText}>No plays</Empty>
        )}
      </Panel>
      {piles.map(([title, pile]) => (
        <Panel key={title} id={`exam.pile.${title}`} title={title} icon={<Layers />} summary={pile.length} defaultOpen={title === "山札"}>
          {pile.length ? (
            <div className="flex flex-col">
              {pile.map((n, i) => {
                const rule = db?.cards[n];
                const row = (
                  <div className="flex h-7 cursor-default items-center gap-2 rounded px-1 text-xs hover:bg-accent/60">
                    <CardIcon src={icons.get(n) ?? (rule?.icon ? `/zukan/${rule.icon}` : null)} name={n} className="size-5" />
                    <span className="min-w-0 truncate">{n}</span>
                  </div>
                );
                return rule ? (
                  <HoverCard key={i} openDelay={300} closeDelay={50}>
                    <HoverCardTrigger asChild>{row}</HoverCardTrigger>
                    <HoverCardContent side="left" className="w-80 p-3">
                      <div className="mb-2 text-[13px] font-semibold">{n}</div>
                      <RuleCard card={rule} />
                    </HoverCardContent>
                  </HoverCard>
                ) : (
                  <div key={i}>{row}</div>
                );
              })}
            </div>
          ) : (
            <Empty icon={Layers}>Empty</Empty>
          )}
        </Panel>
      ))}
    </ScrollArea>
  );
}
