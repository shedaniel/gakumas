import { AlertTriangle, Minus, Play, Plus, Search, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Empty } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  MULT_TYPES,
  TURN_TYPES,
  multOf,
  type ExamCard,
  type Mults,
  type MultType,
  type StageConfig,
  type StageSummary,
  type TurnType,
} from "@/lib/exam";
import { cn } from "@/lib/utils";

export const TYPE_LABEL: Record<TurnType, string> = { vo: "Vo", da: "Da", vi: "Vi", "?": "?" };
/** Solid fill for a turn of each type; "?" (unknown) stays grey. */
export const TYPE_BG: Record<TurnType, string> = { vo: "bg-vo", da: "bg-da", vi: "bg-vi", "?": "bg-muted-foreground/50" };
export const TYPE_TEXT: Record<TurnType, string> = { vo: "text-vo", da: "text-da", vi: "text-vi", "?": "text-muted-foreground" };

const fold = (s: string) => s.normalize("NFKC").toLowerCase();

/** A card the sim could not parse fully: `parsed` is null/false, or the card is unknown to the catalogue. */
export const unparsed = (c: ExamCard | undefined) => !c || c.parsed === null || c.parsed === false;

export const EMPTY_STAGE: StageConfig = {
  idol: "",
  stage: "",
  stamina: 30,
  pass_rank: null,
  mults: { vo: 1, da: 1, vi: 1 },
  turns: Array.from({ length: 6 }, (): TurnType => "?"),
  events: {},
  items: [],
  extra_draw: 0,
  deck: [],
  custom: {},
};

/** Card icon, or a lettered square when the catalogue has none. */
export function CardIcon({ src, name, className }: { src?: string | null; name: string; className?: string }) {
  const [failed, setFailed] = useState<string>();
  return src && src !== failed ? (
    <img src={src} onError={() => setFailed(src)} alt="" draggable={false} loading="lazy" className={cn("shrink-0 rounded-sm bg-muted object-cover", className)} />
  ) : (
    <span
      aria-hidden
      className={cn("flex shrink-0 items-center justify-center rounded-sm bg-muted text-[11px] text-muted-foreground", className)}
    >
      {name.slice(0, 1)}
    </span>
  );
}

/**
 * A multiplier field that keeps the raw text while typing. Valid positive numbers go out on every
 * change, or only on blur / Enter with `lazy` (for edits that hit the server).
 */
export function MultInput({
  value,
  onChange,
  lazy,
  className,
  ...rest
}: { value: number; onChange: (n: number) => void; lazy?: boolean; className?: string } & Pick<
  React.ComponentProps<"input">,
  "aria-label" | "disabled"
>) {
  const [raw, setRaw] = useState<string | null>(null);
  const commit = (text: string) => {
    const n = Number(text);
    if (text.trim() !== "" && Number.isFinite(n) && n > 0 && n !== value) onChange(n);
  };
  return (
    <Input
      type="number"
      step={0.01}
      min={0}
      inputMode="decimal"
      value={raw ?? String(+value.toFixed(4))}
      onChange={(e) => {
        setRaw(e.target.value);
        if (!lazy) commit(e.target.value);
      }}
      onBlur={() => {
        if (lazy && raw !== null) commit(raw);
        setRaw(null);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        else if (e.key === "Escape") {
          setRaw(null);
          requestAnimationFrame(() => (e.target as HTMLInputElement).blur());
        }
      }}
      className={cn("h-7 px-1.5 text-xs md:text-xs tabular-nums", className)}
      {...rest}
    />
  );
}

/** Vo / Da / Vi multiplier fields, labelled in the type's colour. */
export function MultFields({
  mults,
  onChange,
  lazy,
  disabled,
  className,
}: {
  mults: Mults;
  onChange: (m: Partial<Mults>) => void;
  lazy?: boolean;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <div className={cn("grid grid-cols-3 gap-2", className)}>
      {MULT_TYPES.map((ty: MultType) => (
        <label key={ty} className="flex min-w-0 items-center gap-1">
          <span className={cn("w-5 shrink-0 text-xs font-semibold", TYPE_TEXT[ty])}>{TYPE_LABEL[ty]}</span>
          <span className="text-xs text-muted-foreground">×</span>
          <MultInput
            aria-label={`${TYPE_LABEL[ty]} multiplier`}
            value={mults[ty]}
            lazy={lazy}
            disabled={disabled}
            onChange={(n) => onChange({ [ty]: n })}
            className="min-w-0 flex-1"
          />
        </label>
      ))}
    </div>
  );
}

/** Saved stages by idol, each idol's stages in stage-number order; unnumbered ones last. */
function byIdol(stages: StageSummary[]) {
  const groups = new Map<string, StageSummary[]>();
  for (const s of stages) {
    const k = s.idol || "—";
    groups.set(k, [...(groups.get(k) ?? []), s]);
  }
  const num = (s: StageSummary) => (s.stage == null || s.stage === "" || isNaN(Number(s.stage)) ? Infinity : Number(s.stage));
  return [...groups].map(([idol, list]) => [idol, list.sort((a, b) => num(a) - num(b) || a.key.localeCompare(b.key))] as const);
}

const savedAt = (t: number) => new Date(t * 1000).toLocaleDateString([], { month: "numeric", day: "numeric" });

/** Events as "turn: text" lines, the way they are edited. */
const eventsText = (e: Record<string, string>) =>
  Object.entries(e)
    .sort(([a], [b]) => Number(a) - Number(b))
    .map(([t, x]) => `${t}: ${x}`)
    .join("\n");
const parseEvents = (s: string) =>
  Object.fromEntries(
    s
      .split("\n")
      .map((l) => l.match(/^\s*(\d+)\s*[:：]\s*(.+?)\s*$/))
      .filter((m) => m !== null)
      .map((m) => [m[1], m[2]]),
  );

export function ExamSetup({
  stages,
  stageKey,
  onStageKey,
  draft,
  onDraft,
  cards,
  seed,
  onSeed,
  onStart,
  busy,
}: {
  stages: StageSummary[];
  stageKey: string;
  onStageKey: (key: string) => void;
  draft: StageConfig;
  onDraft: (c: StageConfig) => void;
  cards: Map<string, ExamCard>;
  seed: string;
  onSeed: (s: string) => void;
  onStart: () => void;
  busy: boolean;
}) {
  const set = (patch: Partial<StageConfig>) => onDraft({ ...draft, ...patch });
  // Events and items are edited as free text and parsed on every change; keep the raw text so typing isn't eaten.
  const [eventsRaw, setEventsRaw] = useState<string | null>(null);
  const [itemsRaw, setItemsRaw] = useState<string | null>(null);

  const setTurnCount = (n: number) => {
    const turns = draft.turns.slice(0, n);
    while (turns.length < n) turns.push("?");
    set({ turns });
  };
  const setTurn = (i: number, ty: TurnType) => set({ turns: draft.turns.map((t, j) => (j === i ? ty : t)) });

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <span className="text-[13px] font-semibold">Stage</span>
        <Select value={stageKey || "custom"} onValueChange={(k) => onStageKey(k === "custom" ? "" : k)}>
          <SelectTrigger size="sm" aria-label="Saved stage" className="ml-auto h-7 max-w-52 min-w-0 flex-1 text-xs shadow-none">
            <SelectValue />
          </SelectTrigger>
          <SelectContent position="popper" align="end">
            <SelectItem value="custom" className="text-[13px]">
              Custom
            </SelectItem>
            {byIdol(stages).map(([idol, list]) => (
              <SelectGroup key={idol}>
                <SelectLabel className="text-xs">{idol}</SelectLabel>
                {list.map((s) => (
                  <SelectItem key={s.key} value={s.key} className="text-[13px]">
                    {[s.idol, s.stage].filter((x) => x != null && x !== "").join(" ") || s.key}
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {s.turns}T · {s.deck_size}枚{s.saved ? ` · ${savedAt(s.saved)}` : ""}
                    </span>
                  </SelectItem>
                ))}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        <div className="flex flex-col gap-4 p-3">
          <div className="grid grid-cols-4 gap-2">
            <Field label="Turns">
              <NumInput value={draft.turns.length} min={1} max={20} onChange={setTurnCount} />
            </Field>
            <Field label="体力">
              <NumInput value={draft.stamina} min={1} max={200} onChange={(stamina) => set({ stamina })} />
            </Field>
            <Field label="Pass">
              <Input
                value={draft.pass_rank ?? ""}
                onChange={(e) => {
                  const v = e.target.value.trim();
                  set({ pass_rank: v === "" ? null : Number.isFinite(Number(v)) ? Number(v) : v });
                }}
                className="h-7 px-2 text-xs md:text-xs tabular-nums"
              />
            </Field>
            <Field label="Seed">
              <Input
                value={seed}
                placeholder="random"
                inputMode="numeric"
                onChange={(e) => onSeed(e.target.value.replace(/\D/g, ""))}
                className="h-7 px-2 text-xs md:text-xs tabular-nums"
              />
            </Field>
          </div>

          <div className="flex flex-col gap-1">
            <Label className="text-xs text-muted-foreground">Multipliers</Label>
            <MultFields mults={draft.mults} onChange={(m) => set({ mults: { ...draft.mults, ...m } })} />
          </div>

          <div className="flex flex-col gap-1">
            <Label className="text-xs text-muted-foreground">Turn track</Label>
            <div className="flex flex-col">
              {draft.turns.map((t, i) => (
                <div key={i} className="flex h-8 items-center gap-2">
                  <span className="w-5 text-right text-xs text-muted-foreground tabular-nums">{i + 1}</span>
                  <div className="flex overflow-hidden rounded-md border" role="radiogroup" aria-label={`Turn ${i + 1} type`}>
                    {TURN_TYPES.map((ty) => {
                      const on = t === ty;
                      return (
                        <button
                          key={ty}
                          role="radio"
                          aria-checked={on}
                          onClick={() => setTurn(i, ty)}
                          className={cn(
                            "h-6 w-8 border-r text-[11px] font-semibold transition-colors duration-150 last:border-r-0 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none motion-reduce:transition-none",
                            on ? cn(TYPE_BG[ty], "text-white hover:opacity-90", ty === "?" && "hover:bg-muted-foreground/60") : "text-muted-foreground",
                          )}
                        >
                          {TYPE_LABEL[ty]}
                        </button>
                      );
                    })}
                  </div>
                  <span className="text-xs text-muted-foreground tabular-nums">×{+multOf(draft.mults, t).toFixed(2)}</span>
                </div>
              ))}
            </div>
          </div>

          <Field label="Events">
            <Textarea
              rows={3}
              placeholder="3: 手札をすべて強化"
              value={eventsRaw ?? eventsText(draft.events)}
              onChange={(e) => {
                setEventsRaw(e.target.value);
                set({ events: parseEvents(e.target.value) });
              }}
              onBlur={() => setEventsRaw(null)}
              className="min-h-16 text-xs md:text-xs"
            />
          </Field>
          <Field label="P items">
            <Textarea
              rows={2}
              value={itemsRaw ?? draft.items.join("\n")}
              onChange={(e) => {
                setItemsRaw(e.target.value);
                set({ items: e.target.value.split("\n").map((l) => l.trim()).filter(Boolean) });
              }}
              onBlur={() => setItemsRaw(null)}
              className="min-h-12 text-xs md:text-xs"
            />
          </Field>

          <DeckBuilder deck={draft.deck} onDeck={(deck) => set({ deck })} cards={cards} />
        </div>
      </ScrollArea>
      <div className="flex shrink-0 items-center gap-2 border-t p-2">
        <span className="text-xs text-muted-foreground tabular-nums">
          {draft.turns.length}T · {draft.deck.length}枚
        </span>
        <Button size="sm" className="ml-auto" onClick={onStart} disabled={busy || !draft.deck.length || !draft.turns.length}>
          <Play data-icon="inline-start" /> Start
        </Button>
      </div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1">
      <span className="text-xs text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

function NumInput({ value, min, max, onChange }: { value: number; min: number; max: number; onChange: (n: number) => void }) {
  return (
    <Input
      type="number"
      min={min}
      max={max}
      value={value}
      onChange={(e) => {
        const n = Math.round(Number(e.target.value));
        if (Number.isFinite(n)) onChange(Math.min(max, Math.max(min, n)));
      }}
      className="h-7 px-2 text-xs md:text-xs tabular-nums"
    />
  );
}

/** The deck as name × count rows, plus a catalogue search to add cards. */
function DeckBuilder({ deck, onDeck, cards }: { deck: string[]; onDeck: (d: string[]) => void; cards: Map<string, ExamCard> }) {
  const [query, setQuery] = useState("");
  const counts = useMemo(() => {
    const m = new Map<string, number>();
    for (const n of deck) m.set(n, (m.get(n) ?? 0) + 1);
    return [...m];
  }, [deck]);
  const hits = useMemo(() => {
    const q = fold(query.trim());
    if (!q) return [];
    return [...cards.values()].filter((c) => fold(c.name).includes(q) || c.effects.some((x) => fold(x).includes(q))).slice(0, 40);
  }, [cards, query]);

  const add = (name: string) => onDeck([...deck, name]);
  const removeOne = (name: string) => {
    const i = deck.lastIndexOf(name);
    if (i >= 0) onDeck(deck.filter((_, j) => j !== i));
  };
  const unknown = counts.filter(([n]) => unparsed(cards.get(n))).length;

  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2">
        <Label className="text-xs text-muted-foreground">Deck</Label>
        {unknown > 0 && (
          <span className="flex items-center gap-1 text-xs text-warning">
            <AlertTriangle className="size-3" /> {unknown}
          </span>
        )}
        {deck.length > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button size="icon-xs" variant="ghost" aria-label="Clear deck" className="ml-auto text-muted-foreground" onClick={() => onDeck([])}>
                <Trash2 />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Clear</TooltipContent>
          </Tooltip>
        )}
      </div>
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          aria-label="Search cards"
          placeholder="Add card"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="h-7 pl-7 text-xs md:text-xs"
        />
      </div>
      {query.trim() && (
        <div className="flex max-h-56 flex-col overflow-y-auto rounded-md border">
          {hits.length ? (
            hits.map((c) => (
              <button
                key={c.name}
                onClick={() => add(c.name)}
                title={c.effects.join("\n")}
                className="flex h-8 shrink-0 items-center gap-2 px-2 text-left text-xs transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
              >
                <CardIcon src={c.icon} name={c.name} className="size-6" />
                <span className="min-w-0 flex-1 truncate">{c.name}</span>
                {unparsed(c) && <AlertTriangle className="size-3 shrink-0 text-warning" />}
                <span className="text-muted-foreground tabular-nums">{c.cost}</span>
                <Plus className="size-3.5 shrink-0 text-muted-foreground" />
              </button>
            ))
          ) : (
            <Empty icon={Search}>No matches</Empty>
          )}
        </div>
      )}
      <div className="flex flex-col">
        {counts.map(([name, n]) => {
          const c = cards.get(name);
          const bad = unparsed(c);
          return (
            <div key={name} className="group/row flex h-8 items-center gap-2 rounded-md px-1 hover:bg-accent/60">
              <CardIcon src={c?.icon} name={name} className="size-6" />
              <span className="min-w-0 flex-1 truncate text-xs" title={c?.effects.join("\n")}>
                {name}
              </span>
              {bad && (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <AlertTriangle className="size-3 shrink-0 text-warning" aria-label="Unparsed" />
                  </TooltipTrigger>
                  <TooltipContent>{c ? "Effects not fully parsed" : "Not in catalogue"}</TooltipContent>
                </Tooltip>
              )}
              <Button size="icon-xs" variant="ghost" aria-label={`Remove ${name}`} onClick={() => removeOne(name)}>
                <Minus />
              </Button>
              <span className="w-4 text-center text-xs tabular-nums">{n}</span>
              <Button size="icon-xs" variant="ghost" aria-label={`Add ${name}`} onClick={() => add(name)}>
                <Plus />
              </Button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
