import { CupSoda, Gem, Layers } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Empty, Panel } from "@/components/common";
import { CardIcon } from "@/components/ExamSetup";
import { ItemBody, LimitPill, RuleBody, RuleCard, WithSource } from "@/components/RuleView";
import { KeyboardStatusHints } from "@/components/StatusInfo";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { RARITY_EDGE, useRuleDb, useZukanIndex } from "@/lib/catalogue";
import type { ExamLive, HandCard } from "@/lib/exam";
import { deckRows, itemUses, spentSlots } from "@/lib/inventory";
import type { ProduceSnapshot } from "@/lib/produce";
import type { Rarity } from "@/lib/proto";
import type { StageItem } from "@/lib/rules";
import { cn } from "@/lib/utils";

type Kind = "card" | "item" | "drink";
const labels = { card: "スキルカード", item: "Pアイテム", drink: "Pドリンク" };

export function useInventory() {
  const db = useRuleDb();
  const index = useZukanIndex();
  return { db, index };
}

type RowProps = {
  catalogue: ReturnType<typeof useInventory>;
  kind: Kind;
  name: string;
  count?: number;
  slot?: number;
  used?: boolean;
  stage?: StageItem;
  icon?: string | null;
  compact?: boolean;
  trailing?: ReactNode;
  /** Wrapped comparison text, including action and slot. */
  decisionLabel?: string;
  hand?: HandCard;
};

const overlay = "w-80 max-w-[calc(100vw-1rem)] overflow-y-auto overscroll-contain p-3 text-xs wrap-anywhere duration-150 ease-out motion-reduce:animate-none";

/** Hover gives a preview. Activation pins a focusable copy with the source and rule controls. */
export function InventoryRow({
  catalogue: { db, index }, kind, name, count = 1, slot, used, stage, icon, compact, trailing, decisionLabel, hand,
}: RowProps) {
  const [pinned, setPinned] = useState(false);
  const [hover, setHover] = useState(false);
  const entries = kind === "card" ? index?.byName : kind === "item" ? index?.itemNames : index?.drinkNames;
  const baseCard = kind === "card" && db && Object.hasOwn(db.cards, name) ? db.cards[name] : undefined;
  const other = kind === "item" ? db?.items : kind === "drink" ? db?.drinks : undefined;
  const base = baseCard ?? (other && Object.hasOwn(other, name) ? other[name] : undefined);
  const canonical = typeof base?.alias_of === "string" ? base.alias_of : name;
  const entry = entries?.get(name) ?? entries?.get(canonical);
  const card = hand?.rule ?? baseCard;
  const rule = card ?? base;
  const path = rule?.icon || base?.icon || entry?.icon;
  const src = stage?.icon || icon || hand?.icon || (path ? `/zukan/${path}${index?.v ?? ""}` : null);
  const rarity = rule?.rarity || entry?.card?.rarity || entry?.rarity;
  const upgraded = rule?.upgraded || entry?.upgraded || /[+＋]$/.test(name);
  const uses = stage && itemUses(stage);
  const spent = used || uses?.spent;
  const title = canonical || stage?.text || labels[kind];
  const state = spent ? "Used" : uses ? (uses.limit != null
    ? <LimitPill left={stage?.uses_left[0]} limit={uses.limit} />
    : "残り " + uses.left) : count > 1 ? "×" + count : null;
  const meta = [slot != null ? labels[kind] + " " + (slot + 1) : labels[kind], rarity, rule?.plan || entry?.type, upgraded && "強化"].filter(Boolean).join(" · ");

  const label = decisionLabel?.replaceAll("＋", "+").replace(name, () => canonical);
  const Fallback = kind === "drink" ? CupSoda : kind === "item" ? Gem : Layers;
  if (label && !rule && !entry && !src) {
    return <span className="inline-flex min-w-0 items-center gap-1.5 wrap-anywhere">
      <Fallback className="mx-1 size-4 shrink-0 text-muted-foreground" />{label}
    </span>;
  }

  function art(large = false) {
    return (
      <span className="relative shrink-0 overflow-hidden rounded-sm">
        {label && !src ? <Fallback className={large ? "size-11" : "size-6"} /> :
          <CardIcon src={src} name={title} className={large ? "size-11" : "size-6"} />}
        {rarity && <span className={cn("absolute inset-x-0 bottom-0 h-0.5", RARITY_EDGE[rarity as Rarity])} />}
      </span>
    );
  }

  function effects() {
    const rules = stage?.rules.length ? stage.rules : rule?.rules;
    const source = stage?.text ? [stage.text] : rule?.source_text.length ? rule.source_text : entry?.effects ?? [];
    if (card) return <RuleCard card={card} source={!!card.source_text.length} />;
    const spec = stage ? stage.item_spec : other?.[name]?.item_spec;
    if (spec) return <WithSource source={source}><ItemBody spec={spec} stage={!!stage} /></WithSource>;
    if (rules?.length) {
      const body = <RuleBody rules={rules} left={uses ? stage?.uses_left : undefined} />;
      return source.length
        ? <WithSource source={source} ruleText={stage?.rule_text ?? rule?.rule_text}>{body}</WithSource>
        : body;
    }
    return source.length ? <ul className="leading-5">{source.map((line, i) => <li key={i}>{line}</li>)}</ul>
      : <span className="text-muted-foreground">—</span>;
  }

  const detail = () => (
    <div className="space-y-2.5">
      <div className="flex items-center gap-2.5 border-b pb-2.5">
        {art(true)}
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-semibold">{canonical || labels[kind]}</div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">{meta}</div>
        </div>
        {state && <span className="text-muted-foreground tabular-nums">{state}</span>}
      </div>
      {effects()}
    </div>
  );

  return (
    <Popover open={pinned} onOpenChange={open => { setPinned(open); setHover(false); }}>
      <HoverCard open={hover && !pinned} onOpenChange={setHover} openDelay={220} closeDelay={120}>
        <HoverCardTrigger asChild onFocus={event => event.preventDefault()}>
          <PopoverTrigger asChild>
            <button type="button"
              aria-label={compact ? [meta, title, spent && "Used"].filter(Boolean).join(" · ") : undefined}
              // Keep Emulator and Replay shortcuts away from the preview trigger.
              onKeyDown={event => { if (event.key !== "Escape") event.stopPropagation(); }}
              className={cn(
                "min-w-0 items-center rounded-md text-left hover:bg-accent focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring focus-visible:outline-none",
                label ? "inline-flex min-h-7 max-w-full gap-1.5 align-middle" : "flex h-8 gap-2 text-xs",
                !label && (compact ? "w-8 justify-center" : "w-full px-1.5"),
                (hover || pinned) && "bg-accent",
              )}>
              {slot != null && !compact && !label && <span className="w-3 shrink-0 text-center text-[11px] text-muted-foreground tabular-nums">{slot + 1}</span>}
              <span className={cn("flex shrink-0", spent && "opacity-50 grayscale")}>{art()}</span>
              {label ? <span className="min-w-0 text-balance wrap-anywhere">{label}</span> : !compact && <>
                <span className={cn("min-w-0 flex-1 truncate", upgraded && "font-medium text-primary", spent && "text-muted-foreground line-through")}>
                  {title}
                </span>
                {state && <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums">{state}</span>}
                {trailing}
              </>}
            </button>
          </PopoverTrigger>
        </HoverCardTrigger>
        <HoverCardContent side="bottom" collisionPadding={8} className={cn(overlay, "max-h-(--radix-hover-card-content-available-height)")}>
          {detail()}
        </HoverCardContent>
      </HoverCard>
      <PopoverContent
        aria-label={title}
        side="bottom"
        collisionPadding={8}
        className={cn(overlay, "max-h-(--radix-popover-content-available-height)")}
        onOpenAutoFocus={event => {
          // Start on the dialog so the first status hint doesn't cover the rule.
          if (event.target instanceof HTMLElement) {
            event.preventDefault();
            event.target.focus({ preventScroll: true });
          }
        }}
      >
        <KeyboardStatusHints value={true}>{detail()}</KeyboardStatusHints>
      </PopoverContent>
    </Popover>
  );
}

export function InventoryList({ kind, names, pileIcons, compact = false, used = [] }: {
  kind: Kind;
  names: string[];
  pileIcons?: Map<string, string | null | undefined>;
  compact?: boolean;
  used?: boolean[];
}) {
  const catalogue = useInventory();
  const grouped = kind === "card" && !pileIcons;
  const rows = grouped ? deckRows(names) : names.map(name => ({ name, count: 1 }));
  if (!rows.length) return <Empty icon={kind === "drink" ? CupSoda : kind === "item" ? Gem : Layers}>Empty</Empty>;
  return (
    <ol aria-label={labels[kind]} className={cn(compact ? "flex flex-wrap" : "grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-x-3")}>
      {rows.map(({ name, count }, i) => (
        <li key={grouped ? name : i + ":" + name} className="min-w-0">
          <InventoryRow catalogue={catalogue} kind={kind} name={name} count={count} compact={compact}
            slot={kind === "drink" ? i : undefined} used={used[i]} icon={pileIcons?.get(name)} />
        </li>
      ))}
    </ol>
  );
}

export function StageItems({ items }: { items: StageItem[] }) {
  const catalogue = useInventory();
  return (
    <ul>
      {items.map((stage, i) => (
        <li key={i + ":" + (stage.name || stage.text)}>
          <InventoryRow catalogue={catalogue} kind="item" name={stage.name ?? ""} stage={stage} />
        </li>
      ))}
    </ul>
  );
}

export function ProduceInventory({ run, live = false, exam }: {
  run: Pick<ProduceSnapshot, "deck" | "items" | "drinks">;
  live?: boolean;
  exam?: ExamLive | null;
}) {
  const used = spentSlots(run.drinks, exam);
  const prefix = live ? "live.produce." : "produce.";
  return (
    <>
      <Panel id={prefix + "drinks"} title="P-Drinks" icon={<CupSoda />} summary={used.filter(u => !u).length + "/3"}>
        <InventoryList kind="drink" names={run.drinks} used={used} />
      </Panel>
      <Panel id={prefix + "items"} title="P-Items" icon={<Gem />} summary={run.items.length} defaultOpen={!!run.items.length && (!live || run.items.length <= 6)}>
        <InventoryList kind="item" names={run.items} />
      </Panel>
      <Panel id={prefix + "deck"} title="Deck" icon={<Layers />} summary={run.deck.length} defaultOpen={!live}>
        <InventoryList kind="card" names={run.deck} />
      </Panel>
    </>
  );
}
