import { Crown, FastForward, Flag, Hand, Heart, Layers, ScrollText, Sparkles, SkipForward, Square, Undo2, Zap } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Empty, Panel } from "@/components/common";
import { CardIcon, TYPE_BG, TYPE_LABEL, TYPE_TEXT, turnType, unparsed } from "@/components/ExamSetup";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { Action, ExamCard, ExamView, HandCard, Ranking, Scalar } from "@/lib/exam";
import { cn } from "@/lib/utils";

export const BUDGETS = ["0.5", "1", "2", "4"] as const;
export type Budget = (typeof BUDGETS)[number];

/** A running autoplay: the turn it started on and the plays made so far. */
export type AutoRun = { from: number; plays: number };

const fmt = (n: number) => Math.round(n).toLocaleString();

/** Rule text in a mono block, as the compiler renders it. */
function RuleText({ text }: { text?: string | null }) {
  if (!text) return null;
  return (
    <pre className="mt-2 rounded-md bg-muted px-2 py-1.5 font-mono text-[11px] leading-snug whitespace-pre-wrap text-muted-foreground">
      {text}
    </pre>
  );
}

/**
 * Turn chips: number, type colour and multiplier, with a bar for the multiplier against the stage's largest.
 * The current turn is ringed and kept in view, past turns fade, and turns with an event carry a flag.
 */
function TurnTrack({ view }: { view: ExamView }) {
  const events = new Map<number, ExamView["events_ahead"]>();
  for (const e of view.events_ahead) events.set(e.turn, [...(events.get(e.turn) ?? []), e]);
  const top = Math.max(...view.turns.map((t) => t.mult), 0) || 1;
  const nowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    nowRef.current?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [view.turn]);
  return (
    <div className="-mx-1 flex gap-1 overflow-x-auto px-1 pt-1 pb-2" role="list" aria-label="Turns">
      {view.turns.map((t, i) => {
        const n = i + 1;
        const ty = turnType(t.type);
        const past = n < view.turn || view.done;
        const now = n === view.turn && !view.done;
        const ev = events.get(n);
        const chip = (
          <div
            ref={now ? nowRef : undefined}
            role="listitem"
            aria-current={now ? "step" : undefined}
            aria-label={`Turn ${n} ${TYPE_LABEL[ty]} ×${t.mult}`}
            className={cn(
              "relative flex h-12 min-w-12 flex-1 flex-col items-center justify-center overflow-hidden rounded-md text-white tabular-nums",
              TYPE_BG[ty],
              past && "opacity-35",
              now && "ring-2 ring-foreground ring-offset-2 ring-offset-background",
            )}
          >
            <span className="text-[10px] leading-none opacity-85">
              {n} · {TYPE_LABEL[ty]}
            </span>
            <span className="text-[13px] leading-tight font-semibold">×{+t.mult.toFixed(2)}</span>
            <span aria-hidden className="absolute inset-x-0 bottom-0 h-1 bg-black/15">
              <span className="block h-full bg-white/70" style={{ width: `${(t.mult / top) * 100}%` }} />
            </span>
            {ev && <Flag className="absolute top-0.5 right-0.5 size-3 fill-white/80 text-white" />}
          </div>
        );
        return ev ? (
          <HoverCard key={i} openDelay={150} closeDelay={50}>
            <HoverCardTrigger asChild>{chip}</HoverCardTrigger>
            <HoverCardContent side="bottom" className="w-72 p-3">
              {ev.map((e, j) => (
                <div key={j} className="text-xs">
                  <div className="font-medium">
                    <span className="mr-1.5 text-muted-foreground tabular-nums">T{e.turn}</span>
                    {e.text}
                  </div>
                  <RuleText text={e.rule_text} />
                </div>
              ))}
            </HoverCardContent>
          </HoverCard>
        ) : (
          <div key={i} className="contents">
            {chip}
          </div>
        );
      })}
    </div>
  );
}

function Stat({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-1.5 text-[13px] tabular-nums" aria-label={label}>
      <span className="text-muted-foreground [&_svg]:size-3.5">{icon}</span>
      {children}
    </div>
  );
}

/** Non-score preview entries worth showing on a card: nonzero, labelled in the game's words where known. */
const PREVIEW_LABEL = new Map([
  ["stamina", "体力"],
  ["genki", "元気"],
  ["score", "スコア"],
  ["focus", "集中"],
  ["good", "好調"],
  ["perfect", "絶好調"],
  ["motivation", "やる気"],
  ["impression", "好印象"],
  ["fullpower", "全力値"],
  ["enthusiasm", "熱意"],
  ["stance_level", "指針段階"],
  ["cost_cut", "消費体力削減"],
  ["debuff_immune", "低下状態無効"],
  ["half_cost", "消費体力減少"],
  ["double_cost", "消費体力増加"],
  ["score_down", "スコア上昇量減少"],
  ["score_boost", "スコア上昇量増加"],
  ["bad", "不調"],
  ["anxiety", "不安"],
  ["no_genki", "元気増加無効"],
]);
function previewChips(preview: HandCard["preview"]) {
  const flat: [string, Scalar][] = [];
  for (const [k, v] of Object.entries(preview)) {
    if (v instanceof Object) flat.push(...Object.entries(v));
    else flat.push([k, v]);
  }
  return flat
    .filter(([k, v]) => k !== "score_gain" && v !== 0 && v !== null && v !== false && v !== "")
    .map(([k, v]) => {
      const label = PREVIEW_LABEL.get(k) ?? k;
      if (v === true) return label;
      return Number.isFinite(Number(v)) ? `${label} ${Number(v) > 0 ? "+" : ""}${v}` : `${label} ${v}`;
    });
}

function HandTile({
  card,
  cat,
  index,
  rank,
  busy,
  onPlay,
}: {
  card: HandCard;
  cat?: ExamCard;
  /** 1-based; the digit key that plays it. */
  index: number;
  rank: number | null;
  busy: boolean;
  onPlay: () => void;
}) {
  const gain = card.preview.score_gain;
  const chips = previewChips(card.preview);
  return (
    <HoverCard openDelay={350} closeDelay={50}>
      <HoverCardTrigger asChild>
        <button
          onClick={onPlay}
          disabled={!card.playable || busy}
          aria-label={`Play ${card.name}`}
          className={cn(
            "group/card relative flex w-32 shrink-0 flex-col items-center gap-1 rounded-lg border bg-card p-2 text-center transition-[background-color,transform,box-shadow] duration-150 ease-out hover:-translate-y-0.5 hover:bg-accent/60 hover:shadow-md focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-40 motion-reduce:transition-none motion-reduce:hover:translate-y-0",
            rank === 0 && "border-primary bg-primary-soft ring-2 ring-primary",
          )}
        >
          {rank !== null && (
            <span
              className={cn(
                "absolute -top-2 -left-2 flex size-5 items-center justify-center rounded-full text-[11px] font-semibold tabular-nums shadow-sm",
                rank === 0 ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground ring-1 ring-border",
              )}
            >
              {rank === 0 ? <Crown className="size-3" /> : rank + 1}
            </span>
          )}
          {index <= 9 && (
            <kbd className="absolute top-1.5 left-1.5 font-sans text-[10px] text-muted-foreground/70 tabular-nums">{index}</kbd>
          )}
          <span className="absolute top-1.5 right-1.5 flex items-center gap-0.5 rounded bg-secondary px-1 text-[11px] tabular-nums">
            <Heart aria-hidden className="size-2.5 text-muted-foreground" />
            {card.cost}
          </span>
          <CardIcon src={card.icon ?? cat?.icon} name={card.name} className="mt-2 size-14" />
          <span className="line-clamp-2 min-h-[2lh] text-[11px] leading-tight wrap-anywhere">{card.name}</span>
          <span className="text-base leading-none font-semibold tabular-nums">
            {gain == null || gain === "" ? "—" : `+${Number.isFinite(Number(gain)) ? fmt(Number(gain)) : gain}`}
          </span>
          <span className="flex min-h-4 flex-wrap justify-center gap-x-1.5 text-[10px] text-muted-foreground tabular-nums">
            {chips.map((c) => (
              <span key={c}>{c}</span>
            ))}
          </span>
        </button>
      </HoverCardTrigger>
      <HoverCardContent side="top" className="w-80 p-3">
        <div className="mb-1.5 flex items-center gap-2 text-[13px] font-semibold">
          {card.name}
          {unparsed(cat) && <span className="text-xs font-normal text-warning">unparsed</span>}
        </div>
        <ul className="flex flex-col gap-1 text-xs">
          {(card.effects.length ? card.effects : (cat?.effects ?? [])).map((x, i) => (
            <li key={i}>{x}</li>
          ))}
        </ul>
        <RuleText text={card.rule_text ?? cat?.rule_text} />
      </HoverCardContent>
    </HoverCard>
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
        <Button size="sm" variant="outline" disabled={busy || view.done}>
          <Hand data-icon="inline-start" /> Set hand…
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

export function ExamBattle({
  view,
  cards,
  ranking,
  busy,
  auto,
  onStop,
  thinking,
  budget,
  onBudget,
  onPlay,
  onUndo,
  onSetHand,
  onRecommend,
  onAutoplay,
}: {
  view: ExamView;
  cards: Map<string, ExamCard>;
  ranking: Ranking | null;
  busy: boolean;
  auto: AutoRun | null;
  onStop: () => void;
  thinking: boolean;
  budget: Budget;
  onBudget: (b: Budget) => void;
  onPlay: (a: Action) => void;
  onUndo: () => void;
  onSetHand: (names: string[]) => void;
  onRecommend: () => void;
  onAutoplay: () => void;
}) {
  const rankOf = (a: Action) => {
    const i = ranking?.ranked.findIndex((r) => r.action === a) ?? -1;
    return i < 0 ? null : i;
  };
  const skipRank = rankOf("skip");
  const staminaPct = view.max_stamina ? Math.max(0, Math.min(100, (view.stamina / view.max_stamina) * 100)) : 0;
  const statuses = Object.entries(view.statuses).filter(([, v]) => v !== 0 && v !== null && v !== false);
  const cur = turnType(view.current_type);

  // Digits play the nth card, S skips, Z undoes. Ignored while typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLElement && e.target.closest("input, textarea, [role=dialog]")) return;
      if (e.metaKey || e.ctrlKey || e.altKey || busy) return;
      const n = Number(e.key);
      if (n >= 1 && n <= view.hand.length && view.hand[n - 1].playable) onPlay(view.hand[n - 1].inst);
      else if (e.key === "s" && !view.done) onPlay("skip");
      else if (e.key === "z" && view.can_undo) onUndo();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view, busy, onPlay, onUndo]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <TurnTrack view={view} />

      <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
        <div className="flex flex-col">
          <span className="text-xs text-muted-foreground">
            Turn {view.turn}/{view.max_turns}
            {!view.done && <span className={cn("ml-1.5 font-semibold", TYPE_TEXT[cur])}>{TYPE_LABEL[cur]}</span>}
          </span>
          <span className="text-3xl leading-none font-semibold tabular-nums">{fmt(view.score)}</span>
        </div>
        <div className="flex min-w-40 flex-1 flex-col gap-1">
          <Stat icon={<Heart />} label="体力">
            <span>
              {view.stamina}
              <span className="text-muted-foreground">/{view.max_stamina}</span>
            </span>
            <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary">
              <span
                className={cn("block h-full rounded-full", staminaPct < 25 ? "bg-destructive" : "bg-success")}
                style={{ width: `${staminaPct}%` }}
              />
            </span>
          </Stat>
          <div className="flex gap-4">
            <Stat icon={<Zap />} label="元気">
              元気 {view.genki}
            </Stat>
            <Stat icon={<Layers />} label="Plays left">
              {view.plays_left}
            </Stat>
          </div>
        </div>
        <div className="flex flex-col items-end text-xs text-muted-foreground tabular-nums">
          <span>Pass {view.pass_rank}</span>
          {ranking?.ranked[0] && ranking.ranked[0].rollouts > 0 && (
            <span>
              Predicted <span className="text-sm font-semibold text-foreground">{fmt(ranking.ranked[0].mean)}</span>
            </span>
          )}
        </div>
      </div>

      {statuses.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {statuses.map(([k, v]) => (
            <span key={k} className="rounded-full bg-secondary px-2 py-0.5 text-xs tabular-nums">
              {PREVIEW_LABEL.get(k) ?? k} <span className="font-semibold">{v === true ? "" : String(v)}</span>
            </span>
          ))}
        </div>
      )}

      {view.unparsed.length > 0 && (
        <HoverCard openDelay={200}>
          <HoverCardTrigger asChild>
            <span className="w-fit cursor-default rounded-md bg-destructive-soft px-2 py-0.5 text-xs text-destructive">
              {view.unparsed.length} unparsed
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

      {view.done ? (
        <div className="flex items-center gap-2 rounded-lg border bg-secondary px-3 py-2 text-[13px]">
          <Flag className="size-4 text-muted-foreground" /> Final {fmt(view.score)}
        </div>
      ) : (
        <div className="flex flex-wrap gap-3 pt-2">
          {view.hand.length ? (
            view.hand.map((c, i) => (
              <HandTile
                key={c.inst}
                card={c}
                cat={cards.get(c.name)}
                index={i + 1}
                rank={rankOf(c.inst)}
                busy={busy}
                onPlay={() => onPlay(c.inst)}
              />
            ))
          ) : (
            <Empty icon={Hand}>Empty hand</Empty>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={() => onPlay("skip")}
          disabled={busy || view.done}
          className={cn(skipRank === 0 && "border-primary text-primary ring-2 ring-primary")}
        >
          <SkipForward data-icon="inline-start" /> SKIP
        </Button>
        <Button size="sm" variant="ghost" onClick={onUndo} disabled={busy || !view.can_undo}>
          <Undo2 data-icon="inline-start" /> Undo
        </Button>
        <SetHandDialog view={view} onSet={onSetHand} busy={busy} />
        <div className="ml-auto flex items-center gap-2">
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            spacing={0}
            aria-label="Search budget"
            value={budget}
            onValueChange={(v) => v && onBudget(v as Budget)}
          >
            {BUDGETS.map((b) => (
              <ToggleGroupItem key={b} value={b} className="h-7 px-2 text-xs tabular-nums data-[state=on]:bg-accent data-[state=on]:font-semibold">
                {b}s
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
          <Button size="sm" onClick={onRecommend} disabled={busy || view.done}>
            <Sparkles data-icon="inline-start" className={cn(thinking && "animate-pulse")} /> Best play
          </Button>
          {auto ? (
            <Button size="sm" variant="outline" onClick={onStop}>
              <Square data-icon="inline-start" /> Stop
            </Button>
          ) : (
            <Button size="sm" variant="secondary" onClick={onAutoplay} disabled={busy || view.done}>
              <FastForward data-icon="inline-start" /> Autoplay
            </Button>
          )}
        </div>
      </div>

      {auto && (
        <div className="flex animate-in items-center gap-3 rounded-lg border bg-primary-soft/50 px-3 py-2 text-xs duration-150 fade-in-0 motion-reduce:animate-none">
          <FastForward className="size-3.5 shrink-0 text-primary" />
          <span className="shrink-0 tabular-nums">
            T{view.turn}/{view.max_turns}
          </span>
          <span className="h-1.5 min-w-16 flex-1 overflow-hidden rounded-full bg-secondary">
            <span
              className="block h-full rounded-full bg-primary"
              style={{ width: `${(Math.max(0, view.turn - auto.from) / Math.max(1, view.max_turns - auto.from + 1)) * 100}%` }}
            />
          </span>
          <span className="shrink-0 text-muted-foreground tabular-nums">{auto.plays} plays</span>
        </div>
      )}

      {ranking && ranking.ranked.length > 0 && (
        <div className="flex flex-col rounded-lg border">
          <div className="flex h-8 items-center border-b px-3 text-xs text-muted-foreground">
            <span className="flex-1">Ranking</span>
            <span className="tabular-nums">{ranking.took.toFixed(2)} s</span>
          </div>
          {ranking.ranked.map((r, i) => {
            // Bars span the spread between the worst and best mean, so close calls still read apart.
            const means = ranking.ranked.map((x) => x.mean);
            const best = Math.max(...means);
            const lo = Math.min(...means) * 0.95;
            const span = best - lo || 1;
            const skip = r.action === "skip";
            const inHand = skip ? undefined : view.hand.find((c) => c.inst === Number(r.action));
            return (
              <button
                key={`${r.action}`}
                onClick={() => onPlay(r.action === "skip" ? "skip" : Number(r.action))}
                disabled={busy}
                className={cn(
                  "relative flex h-8 items-center gap-2 px-3 text-left text-[13px] transition-colors hover:bg-accent/60 focus-visible:bg-accent/60 focus-visible:outline-none disabled:opacity-50",
                  i === 0 && "font-semibold",
                )}
              >
                <span
                  aria-hidden
                  className={cn("absolute inset-y-1 left-0 rounded-r", i === 0 ? "bg-primary-soft" : "bg-secondary")}
                  style={{ width: `${Math.max(2, ((r.mean - lo) / span) * 100)}%` }}
                />
                <span className="relative w-4 text-xs text-muted-foreground tabular-nums">{i === 0 ? <Crown className="size-3 text-primary" /> : i + 1}</span>
                {skip ? (
                  <SkipForward className="relative size-5 shrink-0 p-0.5 text-muted-foreground" />
                ) : (
                  <CardIcon src={inHand?.icon ?? cards.get(r.name)?.icon} name={r.name} className="relative size-5" />
                )}
                <span className="relative min-w-0 flex-1 truncate">{skip ? "SKIP" : r.name}</span>
                <span className="relative tabular-nums">{fmt(r.mean)}</span>
                <span className="relative w-16 text-right text-xs font-normal text-muted-foreground tabular-nums">
                  {i === 0 ? "" : `−${fmt(best - r.mean)}`}
                </span>
                <span className="relative w-14 text-right text-xs font-normal text-muted-foreground tabular-nums max-sm:hidden">{r.rollouts}×</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** Right column: log first, then the piles. */
export function ExamSide({ view, cards }: { view: ExamView; cards: Map<string, ExamCard> }) {
  const piles: [string, string[]][] = [
    ["Deck", view.deck],
    ["Discard", view.discard],
    ["Removed", view.removed],
    ["Held", view.held],
  ];
  return (
    <ScrollArea className="h-full [&_[data-slot=scroll-area-viewport]>div]:!block">
      <Panel id="exam.log" title="Log" icon={<ScrollText />} summary={view.log.length || undefined}>
        {view.log.length ? (
          <ol className="flex flex-col text-xs">
            {[...view.log].reverse().map((l, i) => (
              <li
                key={i}
                className={cn(
                  "flex gap-2 border-b border-border/50 py-1 last:border-b-0",
                  l.kind === "turn" && "font-semibold text-muted-foreground",
                )}
              >
                <span className="w-5 shrink-0 text-right text-muted-foreground tabular-nums">{l.turn}</span>
                <span className="min-w-0 wrap-anywhere">{l.text}</span>
              </li>
            ))}
          </ol>
        ) : (
          <Empty icon={ScrollText}>No plays</Empty>
        )}
      </Panel>
      {view.events_ahead.length > 0 && (
        <Panel id="exam.events" title="Events" icon={<Flag />} summary={view.events_ahead.length}>
          <ol className="flex flex-col gap-1 text-xs">
            {view.events_ahead.map((e, i) => (
              <li key={i} className="flex gap-2">
                <span className="w-5 shrink-0 text-right text-muted-foreground tabular-nums">{e.turn}</span>
                <span className="min-w-0 wrap-anywhere">{e.text}</span>
              </li>
            ))}
          </ol>
        </Panel>
      )}
      {piles.map(([title, pile]) => (
        <Panel key={title} id={`exam.pile.${title}`} title={title} icon={<Layers />} summary={pile.length} defaultOpen={title === "Deck"}>
          {pile.length ? (
            <div className="flex flex-col">
              {pile.map((n, i) => (
                <div key={i} className="flex h-7 items-center gap-2 text-xs" title={cards.get(n)?.effects.join("\n")}>
                  <CardIcon src={cards.get(n)?.icon} name={n} className="size-5" />
                  <span className="min-w-0 truncate">{n}</span>
                </div>
              ))}
            </div>
          ) : (
            <Empty icon={Layers}>Empty</Empty>
          )}
        </Panel>
      ))}
    </ScrollArea>
  );
}
