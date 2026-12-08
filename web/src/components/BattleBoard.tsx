import { CircleAlert, Flag, Layers, Package, ScrollText } from "lucide-react";
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Empty, Panel } from "@/components/common";
import { CardPreview, HandList, ItemList, StatusStrip, StatusTags, fmt } from "@/components/ExamBoard";
import { ScoreTimeline } from "@/components/ExamTimeline";
import { CardIcon, MultFields, TYPE_BG, TYPE_LABEL, TYPE_TEXT } from "@/components/ExamSetup";
import { RuleBody, RuleCard, WithSource } from "@/components/RuleView";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ScrollArea } from "@/components/ui/scroll-area";
import { TURN_TYPES, turnType, type Action, type ExamView, type Ranking, type StagePatch } from "@/lib/exam";
import { loadRuleDb, type RuleDb } from "@/lib/rules";
import { cn } from "@/lib/utils";

/*
 * The battle display, shared by the Emulator and the Live page's battle assist. Every piece takes plain
 * props in the exam view / recommend shapes (lib/exam.ts) and owns no session: handlers are optional, and
 * a piece without them is read-only.
 */

/** Soft type-tinted turn tiles: Vo pink, Da blue, Vi orange, "?" grey (the current turn is solid). */
const TYPE_TILE: Record<string, string> = {
  vo: "border-vo/35 bg-vo/12 text-vo",
  da: "border-da/35 bg-da/12 text-da",
  vi: "border-vi/40 bg-vi/14 text-vi",
  "?": "border-border bg-secondary text-muted-foreground",
};

/**
 * Turn chips: type colour and multiplier, current one raised and kept in view, events flagged with
 * their text and rule on hover. With `onStage`, a chip opens a type picker and the Vo/Da/Vi fields below
 * set each type's multiplier (both edit the running session); without it the track is read-only.
 */
export function TurnTrack({ view, busy = false, onStage }: { view: ExamView; busy?: boolean; onStage?: (p: StagePatch) => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const events = new Map<number, ExamView["events_ahead"]>();
  for (const e of view.events_ahead) events.set(e.turn, [...(events.get(e.turn) ?? []), e]);
  // Centre the current turn in the track by scrolling the track only, so the page never jumps.
  const trackRef = useRef<HTMLDivElement>(null);
  const nowRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const track = trackRef.current;
    const el = nowRef.current;
    if (!track || !el) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    track.scrollTo({ left: el.offsetLeft - (track.clientWidth - el.offsetWidth) / 2, behavior: reduce ? "auto" : "smooth" });
  }, [view.turn, view.done]);
  const setType = (i: number, ty: (typeof TURN_TYPES)[number]) => {
    setOpen(null);
    if (onStage && turnType(view.turns[i]?.type) !== ty) onStage({ turns: view.turns.map((t, j) => (j === i ? ty : turnType(t.type))) });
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
          const look = cn(
            "relative flex h-10 min-w-12 flex-1 flex-col items-center justify-center gap-0.5 rounded-[5px] border tabular-nums transition-[filter,opacity] duration-150 ease-out hover:brightness-95 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:cursor-default motion-reduce:transition-none dark:hover:brightness-125",
            TYPE_TILE[ty],
            past && "opacity-45",
            now && cn(TYPE_BG[ty], "border-transparent text-white ring-2 ring-foreground/70 ring-offset-1 ring-offset-background"),
            open === i && !now && "brightness-95",
          );
          const inner = (
            <>
              <span className={cn("text-[10px] leading-none", now ? "text-white/85" : "opacity-75")}>{n}</span>
              <span className="text-xs leading-none font-semibold">×{+t.mult.toFixed(2)}</span>
              {ev && <Flag className="absolute top-1 right-1 size-2.5 opacity-70" />}
            </>
          );
          const label = `Turn ${n} ${TYPE_LABEL[ty]} ×${+t.mult.toFixed(2)}`;
          const ref = now ? (el: HTMLElement | null) => void (nowRef.current = el) : undefined;
          // Read-only tiles are divs: a disabled button gets no pointer events, so its event hover card would not open.
          const chip = onStage ? (
            <PopoverTrigger asChild>
              <button ref={ref} role="listitem" aria-current={now ? "step" : undefined} aria-label={label} disabled={busy} className={look}>
                {inner}
              </button>
            </PopoverTrigger>
          ) : (
            <div ref={ref} role="listitem" aria-current={now ? "step" : undefined} aria-label={label} className={cn(look, "cursor-default")}>
              {inner}
            </div>
          );
          const shown = ev ? (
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
          );
          if (!onStage) return <Fragment key={i}>{shown}</Fragment>;
          return (
            <Popover key={i} open={open === i} onOpenChange={(o) => setOpen(o ? i : null)}>
              {shown}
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
      {onStage && <MultFields mults={view.mults} lazy disabled={busy} onChange={(mults) => onStage({ mults })} className="max-w-sm" />}
    </div>
  );
}

/** 未対応 n with the lines the engine skips, in a hover card. */
function Unparsed({ lines }: { lines: string[] }) {
  if (!lines.length) return null;
  return (
    <HoverCard openDelay={200}>
      <HoverCardTrigger asChild>
        <span className="flex w-fit cursor-default items-center gap-1 text-xs text-warning">
          <CircleAlert className="size-3" /> 未対応 {lines.length}
        </span>
      </HoverCardTrigger>
      <HoverCardContent className="w-80 p-3">
        <ul className="flex flex-col gap-1 text-xs">
          {lines.map((l, i) => (
            <li key={i}>{l}</li>
          ))}
        </ul>
      </HoverCardContent>
    </HoverCard>
  );
}

/**
 * The board under a toolbar: turn track, the 予測スコア chart (when `timeline` or once any move has a
 * prediction), the status strip and tags, then the hand ranked by `ranking` with the selected card's rule.
 * `onPlay` adds play buttons and double-click; `played` marks the play the player made on this hand.
 */
export function BattleBoard({
  view,
  ranking,
  selected,
  onSelect,
  busy = false,
  onPlay,
  onStage,
  played,
  timeline = false,
  predicted,
  waiting,
  yFloor,
}: {
  view: ExamView;
  ranking: Ranking | null;
  selected: Action | null;
  onSelect: (a: Action) => void;
  busy?: boolean;
  onPlay?: (a: Action) => void;
  onStage?: (p: StagePatch) => void;
  played?: Action | null;
  timeline?: boolean;
  /** 予測 in the status strip when it is not the ranking's best (undefined: the best). */
  predicted?: { mean: number; p10?: number | null; p90?: number | null } | null;
  /** The hand's footer while no ranking applies to it (a live battle between decisions). */
  waiting?: string;
  yFloor?: number;
}) {
  const best = predicted === undefined ? (ranking?.ranked[0] ?? null) : predicted;
  const card = view.hand.find((c) => c.inst === selected);
  return (
    <div className="flex flex-col gap-4 p-3 sm:p-4">
      <TurnTrack view={view} busy={busy} onStage={onStage} />
      {(timeline || view.projection || view.timeline.some((p) => p.pred)) && <ScoreTimeline view={view} yFloor={yFloor} />}
      <div className="flex flex-col gap-2 border-y py-3">
        <StatusStrip view={view} predicted={best} />
        <StatusTags statuses={view.statuses} />
        <Unparsed lines={view.unparsed} />
      </div>
      {view.done ? (
        <div className="flex items-baseline gap-2 text-[13px]">
          <Flag className="size-3.5 self-center text-muted-foreground" /> 最終スコア <b className="text-base tabular-nums">{fmt(view.score)}</b>
        </div>
      ) : (
        <>
          <HandList view={view} ranking={ranking} selected={selected} busy={busy} onSelect={onSelect} onPlay={onPlay} played={played} waiting={waiting} />
          {card && <CardPreview card={card} />}
        </>
      )}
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

export type SideSection = "items" | "events" | "log" | "piles";

/**
 * The battle's side column: P items, events ahead (as rules), the log, then the piles, each a collapsible
 * section (open state remembered per section id). `sections` picks which, `scroll` false leaves the
 * scrolling to the parent.
 */
export function BattleSide({ view, sections = ["items", "events", "log", "piles"], scroll = true }: { view: ExamView; sections?: SideSection[]; scroll?: boolean }) {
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
    <Scroller scroll={scroll}>
      {sections.includes("items") && view.items.length > 0 && (
        <Panel id="exam.items" title="Pアイテム" icon={<Package />} summary={view.items.length}>
          <ItemList items={view.items} />
        </Panel>
      )}
      {sections.includes("events") && view.events_ahead.length > 0 && (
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
      {sections.includes("log") && (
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
      )}
      {sections.includes("piles") && piles.map(([title, pile]) => (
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
    </Scroller>
  );
}

function Scroller({ scroll, children }: { scroll: boolean; children: ReactNode }) {
  if (!scroll) return <div className="flex flex-col">{children}</div>;
  return <ScrollArea className="h-full [&_[data-slot=scroll-area-viewport]>div]:!block">{children}</ScrollArea>;
}
