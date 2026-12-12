import {
  AlertTriangle,
  ArrowDownUp,
  Check,
  CloudOff,
  Flag,
  Layers,
  RotateCw,
  Search,
  SearchX,
  Trophy,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty } from "@/components/common";
import { StatusHover, StatusIcon } from "@/components/StatusInfo";
import { Button } from "@/components/ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  Catalogue,
  IdolList,
  Rankings,
  estimate,
  idolUrl,
  imageUrl,
  splitKey,
  useFetched,
  type Dist,
  type MemCard,
  type Memory,
  type Read,
  type SetRow,
  type StageRanking,
} from "@/lib/memories";
import { useZukanIndex, type ZukanIndex } from "@/lib/catalogue";
import { useStatusCatalogue } from "@/lib/statuses";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";

/** Folds full/half width and case; drops spaces and the + of 強化, so "輝くキミへ" finds "輝くキ三へ +" only by name. */
const fold = (s: string) => s.normalize("NFKC").toLowerCase();
const cardKey = (s: string) => fold(s).replace(/[\s+＋]/g, "");
const WEAK = 0.5;

type Sort = "power" | "index" | "main" | "sub";
const SORTS: { value: Sort; label: string }[] = [
  { value: "power", label: "総合力" },
  { value: "index", label: "Key" },
  { value: "main", label: "Main stats" },
  { value: "sub", label: "Sub gain" },
];
const total = (s: { vo?: number | null; da?: number | null; vi?: number | null } | null | undefined) =>
  s ? (s.vo ?? 0) + (s.da ?? 0) + (s.vi ?? 0) : -Infinity;
const keyIndex = (k: string) => Number(/#(\d+)$/.exec(k)?.[1] ?? 0);
const COMPARE: Record<Sort, (a: Memory, b: Memory) => number> = {
  power: (a, b) => (b.power ?? -1) - (a.power ?? -1) || keyIndex(a.key) - keyIndex(b.key),
  index: (a, b) => keyIndex(a.key) - keyIndex(b.key),
  main: (a, b) => total(b.as_main) - total(a.as_main),
  sub: (a, b) => total(b.as_sub) - total(a.as_sub),
};

const STATS = [
  { k: "vo", label: "Vo", cls: "text-vo" },
  { k: "da", label: "Da", cls: "text-da" },
  { k: "vi", label: "Vi", cls: "text-vi" },
] as const;

const n0 = (x: number | null | undefined) => (x == null ? "—" : Math.round(x).toLocaleString());
const signed = (x: number | null | undefined) => (x == null ? "—" : x > 0 ? `+${x.toLocaleString()}` : x < 0 ? `−${(-x).toLocaleString()}` : "±0");
/** Scores in 万 with one decimal: 204,614 → 20.5万. */
const man = (x: number | null | undefined) => (x == null ? "—" : `${(x / 10000).toFixed(1)}万`);
const pct = (x: number | null | undefined) => (x == null ? "—" : `${Math.round(x * 100)}%`);

function when(t: number | null | undefined) {
  if (!t) return null;
  return new Date(t * 1000).toLocaleString(undefined, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

/**
 * Memories: an idol's アイドルへの道 memory catalogue (`/api/memories/<idol>`) as rows grouped by P idol, and the
 * set ranker's cached rankings per stage beside it. Selecting a set tints its memories; clicking a memory chip
 * scrolls to that memory. Below 1024 px the rankings stack under the list.
 */
export function MemoriesPage() {
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);
  const idols = useFetched("/api/memories", IdolList, tick);
  const [stored, setIdol] = useStored("mem.idol", "");
  const list = idols.state === "ok" ? idols.data : [];
  const idol = list.find((x) => x.file === stored)?.file ?? list[0]?.file ?? null;
  const cat = useFetched(idol ? idolUrl(idol) : null, Catalogue, tick);
  const rank = useFetched(idol ? `${idolUrl(idol)}/rankings` : null, Rankings, tick);
  const zukan = useZukanIndex();
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "memories.main" : "memories.main.narrow";
  const layout = useStoredLayout(layoutId);
  const rankRef = usePanelRef();

  const [query, setQuery] = useState("");
  const [plan, setPlan] = useStored("mem.plan", "");
  const [group, setGroup] = useState("");
  const [card, setCard] = useState("");
  const [sort, setSort] = useStored<Sort>("mem.sort", "power");
  const [selSet, setSelSet] = useState<string | null>(null);
  const [focus, setFocus] = useState<string | null>(null);

  useEffect(() => {
    setGroup("");
    setCard("");
    setSelSet(null);
    setFocus(null);
  }, [idol]);

  const data = cat.state === "ok" ? cat.data : null;
  const v = data?.mtime ?? null;
  const byKey = useMemo(() => new Map((data?.memories ?? []).map((m) => [m.key, m])), [data]);
  const plans = useMemo(() => [...new Set((data?.groups ?? []).map((g) => g.plan).filter(Boolean))], [data]);

  const matches = useCallback(
    (m: Memory) => {
      const q = fold(query.trim());
      const names = [...m.cards, ...m.items].map((c) => c.name);
      return (
        (!plan || m.plan === plan) &&
        (!group || m.group === group) &&
        (!card || m.cards.some((c) => cardKey(c.name) === card)) &&
        (!q || fold(m.key).includes(q) || names.some((x) => fold(x).includes(q)) || names.some((x) => cardKey(x).includes(cardKey(q))))
      );
    },
    [query, plan, group, card],
  );

  const groups = useMemo(() => {
    if (!data) return [];
    const order = data.groups.map((g) => g.p_idol);
    for (const m of data.memories) if (!order.includes(m.group)) order.push(m.group);
    return order
      .map((name) => ({
        name,
        info: data.groups.find((g) => g.p_idol === name),
        all: data.memories.filter((m) => m.group === name),
        shown: data.memories.filter((m) => m.group === name && matches(m)).sort(COMPARE[sort] ?? COMPARE.power),
      }))
      .filter((g) => g.all.length);
  }, [data, matches, sort]);
  const shownCount = groups.reduce((s, g) => s + g.shown.length, 0);
  const filtering = !!query.trim() || !!plan || !!group || !!card;

  const inSet = useMemo(() => new Set(selSet ? splitKey(selSet) : []), [selSet]);

  /** Scroll to a memory and ring it; filters that hide it are cleared. */
  const focusMemory = (k: string) => {
    const m = byKey.get(k);
    if (m && !matches(m)) {
      setQuery("");
      setPlan("");
      setGroup("");
      setCard("");
    }
    setFocus(k);
  };
  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!focus) return;
    const id = requestAnimationFrame(() => {
      const el = listRef.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(focus)}"]`);
      el?.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    });
    return () => cancelAnimationFrame(id);
  }, [focus, groups]);

  const reloadButton = (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button size="icon" variant="ghost" aria-label="Reload" className="size-6 text-muted-foreground" onClick={reload}>
          <RotateCw />
        </Button>
      </TooltipTrigger>
      <TooltipContent>Reload</TooltipContent>
    </Tooltip>
  );

  const toolbar = (
    <div className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b px-2 py-1">
      <Select value={idol ?? ""} onValueChange={setIdol} disabled={!list.length}>
        <SelectTrigger size="sm" aria-label="Idol" className="h-7 max-w-56 min-w-0 gap-1.5 px-2 text-[13px] shadow-none">
          <SelectValue placeholder="Idol" />
        </SelectTrigger>
        <SelectContent position="popper" align="start">
          {list.map((x) => (
            <SelectItem key={x.file} value={x.file} className="text-[13px]">
              <span>{x.idol}</span>
              <span className="text-xs text-muted-foreground tabular-nums">{x.memories}</span>
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <div className="relative w-full sm:w-52">
        <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          aria-label="Search"
          placeholder="Search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="h-7 pl-7 text-[13px] md:text-[13px]"
        />
      </div>
      {plans.length > 1 && (
        <ToggleGroup
          type="single"
          variant="outline"
          size="sm"
          spacing={0}
          aria-label="Plan"
          value={plan || "all"}
          onValueChange={(x) => setPlan(!x || x === "all" ? "" : x)}
        >
          <ToggleGroupItem value="all" className={itemClass}>
            All
          </ToggleGroupItem>
          {plans.map((p) => (
            <ToggleGroupItem key={p} value={p} className={cn(itemClass, "gap-1")}>
              <PlanIcon plan={p} />
              {p}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      )}
      {data && data.groups.length > 1 && (
        <Select value={group || "all"} onValueChange={(x) => setGroup(x === "all" ? "" : x)}>
          <SelectTrigger size="sm" aria-label="P idol" className="h-7 max-w-48 min-w-0 gap-1 px-2 text-xs shadow-none">
            <SelectValue />
          </SelectTrigger>
          <SelectContent position="popper" align="start">
            <SelectItem value="all" className="text-[13px]">
              All P idols
            </SelectItem>
            {data.groups.map((g) => (
              <SelectItem key={g.p_idol} value={g.p_idol} className="text-[13px]">
                <PlanIcon plan={g.plan} />
                {g.p_idol}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      {card && (
        <button
          onClick={() => setCard("")}
          className="inline-flex h-7 items-center gap-1 rounded-md border bg-primary-soft px-2 text-xs text-primary transition-colors duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
        >
          {cardLabel(card, data)}
          <X className="size-3" aria-label="Clear" />
        </button>
      )}
      <Select value={sort} onValueChange={(x) => setSort(x as Sort)}>
        <Tooltip>
          <TooltipTrigger asChild>
            <SelectTrigger size="sm" aria-label="Sort" className="h-7 gap-1 px-2 text-xs shadow-none">
              <ArrowDownUp className="size-3.5 text-muted-foreground" />
              <SelectValue />
            </SelectTrigger>
          </TooltipTrigger>
          <TooltipContent>Sort</TooltipContent>
        </Tooltip>
        <SelectContent position="popper" align="end">
          {SORTS.map((o) => (
            <SelectItem key={o.value} value={o.value} className="text-[13px]">
              {o.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );

  if (idols.state !== "ok" || !list.length || cat.state === "none" || cat.state === "error") {
    const state = idols.state === "ok" ? (list.length ? cat.state : "none") : idols.state;
    return (
      <div className="flex h-full flex-col">
        {toolbar}
        <div className="flex flex-1 items-center justify-center">
          {state === "none" && <Empty icon={Layers}>No catalogue</Empty>}
          {state === "error" && <Empty icon={CloudOff}>Unavailable</Empty>}
        </div>
        {state !== "loading" && <div className="flex h-7 shrink-0 items-center justify-end border-t px-1">{reloadButton}</div>}
      </div>
    );
  }

  const memList = (
    <div className="flex h-full flex-col">
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        <div ref={listRef}>
          {data && shownCount === 0 && <Empty icon={SearchX}>No matches</Empty>}
          {groups.map(
            (g) =>
              g.shown.length > 0 && (
                <section key={g.name}>
                  <GroupHeader
                    name={g.name}
                    plan={g.info?.plan ?? g.all[0]?.plan ?? ""}
                    card={g.info?.card}
                    item={g.info?.item}
                    count={g.shown.length}
                    of={g.all.length}
                    on={group === g.name}
                    onClick={() => setGroup(group === g.name ? "" : g.name)}
                  />
                  {g.shown.map((m) => (
                    <MemoryRow
                      key={m.key}
                      m={m}
                      v={v}
                      zukan={zukan}
                      inSet={inSet.has(m.key) ? (splitKey(selSet ?? "")[0] === m.key ? "main" : "sub") : null}
                      focused={focus === m.key}
                      cardOn={card}
                      onCard={(name) => setCard(card === cardKey(name) ? "" : cardKey(name))}
                      onClick={() => setFocus(focus === m.key ? null : m.key)}
                    />
                  ))}
                </section>
              ),
          )}
        </div>
      </ScrollArea>
      <div className="flex h-7 shrink-0 items-center justify-center gap-1.5 border-t px-1 text-xs text-muted-foreground tabular-nums">
        <span className="w-6" />
        <span className="flex-1 truncate text-center">
          {filtering ? `${shownCount} of ${data?.memories.length ?? 0}` : (data?.memories.length ?? 0)} memories
          {data?.stage != null && ` · stage ${data.stage}`}
          {data?.scraped && (
            <>
              {" · "}
              <Tooltip>
                <TooltipTrigger asChild>
                  <time dateTime={new Date(data.scraped * 1000).toISOString()}>{when(data.scraped)}</time>
                </TooltipTrigger>
                <TooltipContent>Scraped</TooltipContent>
              </Tooltip>
            </>
          )}
        </span>
        {reloadButton}
      </div>
    </div>
  );

  const rankings = (
    <RankingsPanel
      load={rank}
      byKey={byKey}
      v={v}
      zukan={zukan}
      selected={selSet}
      onSelect={(k) => setSelSet(selSet === k ? null : k)}
      onMemory={focusMemory}
      onToggle={() => toggle(rankRef.current)}
      catalogueStage={data?.stage ?? null}
    />
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {toolbar}
      <div className="min-h-0 flex-1">
        <ResizablePanelGroup orientation={wide ? "horizontal" : "vertical"} id={layoutId} key={layoutId} {...layout}>
          <ResizablePanel id="list" minSize={wide ? 360 : 140}>
            {memList}
          </ResizablePanel>
          <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(rankRef.current)} />
          <ResizablePanel
            id="rankings"
            panelRef={rankRef}
            defaultSize={wide ? 460 : 340}
            minSize={wide ? 320 : 160}
            maxSize={wide ? 820 : "85%"}
            collapsible
            groupResizeBehavior="preserve-pixel-size"
            className="bg-sidebar/40"
          >
            {rankings}
          </ResizablePanel>
        </ResizablePanelGroup>
      </div>
    </div>
  );
}

const itemClass = "h-7 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold";

function cardLabel(key: string, data: Catalogue | null) {
  for (const m of data?.memories ?? []) for (const c of m.cards) if (cardKey(c.name) === key) return c.name.replace(/\s*[+＋]$/, "");
  return key;
}

/** A plan (好印象, 好調, 集中…) by its status icon; hovering explains it. */
function PlanIcon({ plan }: { plan: string | null | undefined }) {
  const { byName } = useStatusCatalogue();
  if (!plan) return null;
  return <StatusIcon entry={byName.get(plan)} fallback={<span className="size-[7px] shrink-0 rounded-full bg-muted-foreground/50" />} />;
}

function PlanTag({ plan }: { plan: string }) {
  return (
    <StatusHover name={plan}>
      <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
        <PlanIcon plan={plan} />
        <span>{plan}</span>
      </span>
    </StatusHover>
  );
}

function GroupHeader({
  name,
  plan,
  card,
  item,
  count,
  of,
  on,
  onClick,
}: {
  name: string;
  plan: string;
  card?: string | null;
  item?: string | null;
  count: number;
  of: number;
  on: boolean;
  onClick: () => void;
}) {
  return (
    <div className="sticky top-0 z-10 flex h-8 items-center gap-2 border-b bg-background/95 px-3 text-[13px] backdrop-blur-sm">
      <button
        onClick={onClick}
        aria-pressed={on}
        className={cn(
          "min-w-0 truncate rounded px-1 font-semibold transition-colors duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
          on && "bg-accent",
        )}
      >
        {name}
      </button>
      {plan && <PlanTag plan={plan} />}
      {(card || item) && (
        <span className="hidden min-w-0 truncate text-xs text-muted-foreground md:inline">{[card, item].filter(Boolean).join(" · ")}</span>
      )}
      <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">{count === of ? of : `${count}/${of}`}</span>
    </div>
  );
}

function MemoryRow({
  m,
  v,
  zukan,
  inSet,
  focused,
  cardOn,
  onCard,
  onClick,
}: {
  m: Memory;
  v: number | null;
  zukan: ZukanIndex | null;
  inSet: "main" | "sub" | null;
  focused: boolean;
  cardOn: string;
  onCard: (name: string) => void;
  onClick: () => void;
}) {
  return (
    <div
      data-key={m.key}
      onClick={onClick}
      className={cn(
        "relative flex flex-wrap items-start gap-x-3 gap-y-1.5 border-b px-3 py-2 transition-colors duration-150 hover:bg-accent/50 motion-reduce:transition-none",
        inSet && "bg-primary-soft hover:bg-primary-soft",
        focused && "ring-2 ring-primary ring-inset",
      )}
    >
      <Thumb m={m} v={v} />
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex items-baseline gap-2 text-[13px]">
          <span className="truncate font-medium">{m.key}</span>
          {inSet && (
            <span className="shrink-0 rounded-sm bg-primary px-1 text-[10px] leading-4 font-semibold text-primary-foreground">
              {inSet === "main" ? "Main" : "Sub"}
            </span>
          )}
          <span className="ml-auto shrink-0 text-xs text-muted-foreground">総合力</span>
          <span className="shrink-0 font-semibold tabular-nums">{n0(m.power)}</span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {m.cards.map((c, i) => (
            <CardIcon
              key={i}
              c={c}
              entry={c.id != null ? zukan?.cards.get(c.id) : zukan?.byName.get(c.name)}
              zv={zukan?.v ?? ""}
              dup={!!m.as_sub?.duplicate?.includes(i)}
              restricted={!!c.restricted || !!m.as_sub?.restricted?.includes(i)}
              on={cardOn === cardKey(c.name)}
              onClick={() => onCard(c.name)}
            />
          ))}
          {m.items.length > 0 && <span className="mx-1 h-6 w-px bg-border" />}
          {m.items.map((c, i) => (
            <CardIcon key={`i${i}`} c={c} entry={c.id != null ? zukan?.items.get(c.id) : undefined} zv={zukan?.v ?? ""} item />
          ))}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <MainStats m={m} />
          <SubStats m={m} />
        </div>
      </div>
    </div>
  );
}

function Thumb({ m, v, small }: { m: Memory; v: number | null; small?: boolean }) {
  const cls = small ? "h-[18px] w-8" : "h-[42px] w-[72px] sm:h-[55px] sm:w-24";
  if (!m.thumb) return <span className={cn(cls, "shrink-0 rounded-sm bg-muted")} />;
  const img = <img src={imageUrl(m.thumb, v)} alt="" loading="lazy" draggable={false} className={cn(cls, "shrink-0 rounded-sm object-cover")} />;
  if (small || !m.preview) return img;
  return (
    <HoverCard openDelay={300} closeDelay={60}>
      <HoverCardTrigger asChild>{img}</HoverCardTrigger>
      <HoverCardContent side="right" className="w-[300px] p-1.5">
        <img src={imageUrl(m.preview, v)} alt={m.key} className="w-full rounded-sm" />
      </HoverCardContent>
    </HoverCard>
  );
}

function CardIcon({
  c,
  entry,
  zv,
  item,
  dup,
  restricted,
  on,
  onClick,
  size = "md",
}: {
  c: MemCard;
  entry: { icon: string; name: string; id: number } | undefined;
  zv: string;
  item?: boolean;
  dup?: boolean;
  restricted?: boolean;
  on?: boolean;
  onClick?: () => void;
  size?: "md" | "sm";
}) {
  const weak = c.score != null && c.score < WEAK;
  const box = size === "sm" ? "size-7" : item ? "size-8" : "size-9";
  const trigger = (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onClick?.();
      }}
      aria-label={c.name}
      className={cn(
        "relative shrink-0 rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
        onClick ? "cursor-pointer" : "cursor-default",
        on && "ring-2 ring-primary",
      )}
    >
      {entry ? (
        <img
          src={`/zukan/${entry.icon}${zv}`}
          alt=""
          loading="lazy"
          draggable={false}
          className={cn(box, "rounded-sm transition-opacity duration-150", restricted && "opacity-35 grayscale")}
        />
      ) : (
        <span className={cn(box, "flex items-center justify-center overflow-hidden rounded-sm bg-muted p-0.5 text-[9px] leading-tight", restricted && "opacity-40")}>
          {c.name.slice(0, 4)}
        </span>
      )}
      {c.upgraded && (
        <span className="absolute -top-1 -right-1 flex size-3.5 items-center justify-center rounded-full bg-vo text-[10px] leading-none font-bold text-white">+</span>
      )}
      {restricted && (
        <span className="absolute inset-x-0 bottom-0 rounded-b-sm bg-foreground/70 text-center text-[8px] leading-3 text-background">制限</span>
      )}
      {weak && !restricted && <span className="absolute -bottom-0.5 -left-0.5 size-2 rounded-full bg-warning ring-1 ring-background" />}
      {c.custom?.length ? <span className="absolute -top-0.5 -left-0.5 size-2 rounded-full bg-primary ring-1 ring-background" /> : null}
    </button>
  );
  return (
    <HoverCard openDelay={250} closeDelay={60}>
      <HoverCardTrigger asChild>{trigger}</HoverCardTrigger>
      <HoverCardContent side="top" className="flex w-64 flex-col gap-1.5 p-3 text-[13px]">
        <div className="flex items-center gap-2">
          {entry && <img src={`/zukan/${entry.icon}${zv}`} alt="" className="size-9 shrink-0 rounded-sm" />}
          <span className="min-w-0 font-medium wrap-anywhere">{c.name || "—"}</span>
        </div>
        <div className="flex flex-wrap gap-1 text-xs">
          {c.upgraded && <Tag>強化</Tag>}
          {restricted && <Tag tone="muted">制限</Tag>}
          {dup && <Tag tone="muted">重複</Tag>}
          {c.custom?.length ? <Tag tone="info">カスタム</Tag> : null}
          {weak && <Tag tone="warn">weak read</Tag>}
        </div>
        {c.custom?.length ? (
          <ul className="flex flex-col gap-0.5 text-xs">
            {c.custom.map((x, i) => (
              <li key={i}>{x}</li>
            ))}
          </ul>
        ) : null}
        <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
          {c.score != null && (
            <>
              <span>Match</span>
              <span className="text-right text-foreground tabular-nums">{c.score.toFixed(2)}</span>
            </>
          )}
          {c.runner_up && (
            <>
              <span>Next</span>
              <span className="truncate text-right">
                {c.runner_up[0]} <span className="tabular-nums">{c.runner_up[1].toFixed(2)}</span>
              </span>
            </>
          )}
          {c.id != null && (
            <>
              <span>P図鑑</span>
              <span className="text-right tabular-nums">{c.id}</span>
            </>
          )}
        </div>
      </HoverCardContent>
    </HoverCard>
  );
}

function Tag({ tone = "default", children }: { tone?: "default" | "muted" | "info" | "warn"; children: ReactNode }) {
  return (
    <span
      className={cn(
        "rounded-sm px-1.5 leading-5",
        tone === "default" && "bg-vo/15 text-vo",
        tone === "muted" && "bg-secondary text-muted-foreground",
        tone === "info" && "bg-primary-soft text-primary",
        tone === "warn" && "bg-warning/15 text-warning",
      )}
    >
      {children}
    </span>
  );
}

function MainStats({ m }: { m: Memory }) {
  const s = m.as_main;
  return (
    <div className="flex flex-wrap items-baseline gap-x-2">
      <span className="w-7 shrink-0 text-muted-foreground">Main</span>
      {s ? (
        <>
          {STATS.map(({ k, label, cls }) => (
            <span key={k} className="flex items-baseline gap-1 tabular-nums">
              <span className={cn("font-semibold", cls)}>{label}</span>
              <span>{n0(s[k])}</span>
              <span className="text-muted-foreground">{s[`${k}_pct`] != null ? `${s[`${k}_pct`]}%` : ""}</span>
            </span>
          ))}
          <span className="tabular-nums">
            <span className="text-muted-foreground">体力</span> {n0(s.stamina)}
          </span>
        </>
      ) : (
        <span className="text-muted-foreground">—</span>
      )}
    </div>
  );
}

function SubStats({ m }: { m: Memory }) {
  const s = m.as_sub;
  const body = (
    <div className="flex flex-wrap items-baseline gap-x-2">
      <span className="w-7 shrink-0 text-muted-foreground">Sub</span>
      {s ? (
        <>
          {STATS.map(({ k, label, cls }) => (
            <span key={k} className="flex items-baseline gap-1 tabular-nums">
              <span className={cn("font-semibold", cls)}>{label}</span>
              <span className={cn((s[k] ?? 0) < 0 && "text-destructive")}>{signed(s[k])}</span>
            </span>
          ))}
          <span className="tabular-nums">
            <span className="text-muted-foreground">体力</span> {signed(s.stamina)}
          </span>
        </>
      ) : (
        <span className="text-muted-foreground">—</span>
      )}
    </div>
  );
  if (!s?.ref_main) return body;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{body}</TooltipTrigger>
      <TooltipContent>
        on {s.ref_main}
        {s.vo_pct != null && ` · ${s.vo_pct}/${s.da_pct}/${s.vi_pct}%`}
      </TooltipContent>
    </Tooltip>
  );
}

// ───────────────────────────── rankings ─────────────────────────────

function RankingsPanel({
  load,
  byKey,
  v,
  zukan,
  selected,
  onSelect,
  onMemory,
  onToggle,
  catalogueStage,
}: {
  load: ReturnType<typeof useFetched<Rankings>>;
  byKey: Map<string, Memory>;
  v: number | null;
  zukan: ZukanIndex | null;
  selected: string | null;
  onSelect: (key: string) => void;
  onMemory: (key: string) => void;
  onToggle: () => void;
  catalogueStage: number | null;
}) {
  const stages = load.state === "ok" ? load.data.stages : [];
  const [want, setWant] = useStored<number | null>("mem.stage", null);
  const st = stages.find((s) => s.stage === want) ?? stages[stages.length - 1] ?? null;

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-2">
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon" variant="ghost" aria-label="Rankings" className="size-6 text-muted-foreground" onClick={onToggle}>
              <Trophy />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Rankings</TooltipContent>
        </Tooltip>
        <span className="text-[13px] font-semibold">Rankings</span>
        {stages.length > 0 && (
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            spacing={0}
            aria-label="Stage"
            value={String(st?.stage ?? "")}
            onValueChange={(x) => x && setWant(Number(x))}
            className="ml-auto"
          >
            {stages.map((s) => (
              <ToggleGroupItem key={s.stage} value={String(s.stage)} className={itemClass}>
                {s.stage}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
        )}
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {load.state === "loading" ? null : load.state === "error" ? (
          <Empty icon={CloudOff}>Unavailable</Empty>
        ) : !st ? (
          <Empty icon={Trophy}>No rankings</Empty>
        ) : st.error ? (
          <Empty icon={AlertTriangle}>Unreadable</Empty>
        ) : (
          <StageView
            st={st}
            byKey={byKey}
            v={v}
            zukan={zukan}
            selected={selected}
            onSelect={onSelect}
            onMemory={onMemory}
            catalogueStage={catalogueStage}
          />
        )}
      </ScrollArea>
    </div>
  );
}

type Scale = { lo: number; hi: number };

function StageView({
  st,
  byKey,
  v,
  zukan,
  selected,
  onSelect,
  onMemory,
  catalogueStage,
}: {
  st: StageRanking;
  byKey: Map<string, Memory>;
  v: number | null;
  zukan: ZukanIndex | null;
  selected: string | null;
  onSelect: (key: string) => void;
  onMemory: (key: string) => void;
  catalogueStage: number | null;
}) {
  const meta = st.meta;
  const stab = meta?.stability;
  const warns = meta?.warnings ?? [];
  const baseKey = st.baseline?.key ?? st.chosen?.baseline ?? null;
  const chosenKey = st.chosen?.order[0] ?? null;
  const finalists = new Set(st.finalists);
  const rerank = useMemo(() => {
    const rows = st.rerank?.sets ?? [];
    const order = st.chosen?.order;
    if (!order?.length) return rows;
    return [...rows].sort((a, b) => (order.indexOf(a.key) + 1 || 99) - (order.indexOf(b.key) + 1 || 99));
  }, [st]);
  const ranked = st.sets;
  const baseInList = ranked.some((r) => r.key === baseKey);

  const scale = useMemo<Scale>(() => {
    const ds = [...rerank, ...ranked, ...(st.baseline ? [st.baseline] : [])].flatMap((r) => [r.greedy, r.race]).filter((d): d is Dist => !!d);
    const lo = Math.min(...ds.map((d) => d.p10 ?? d.mean ?? Infinity));
    const hi = Math.max(...ds.map((d) => d.p90 ?? d.mean ?? -Infinity));
    return Number.isFinite(lo) && Number.isFinite(hi) && hi > lo ? { lo, hi } : { lo: 0, hi: 1 };
  }, [rerank, ranked, st.baseline]);
  const baseRow = st.rerank?.sets.find((r) => r.key === baseKey) ?? st.baseline ?? null;
  const baseMean = baseRow ? (estimate(baseRow)?.mean ?? null) : null;
  const played = stab?.fraction_played ?? null;
  const card = (r: SetRow, i: number, measured?: Read | null) => (
    <SetCard
      key={`${r.key}-${i}`}
      r={r}
      n={i + 1}
      byKey={byKey}
      v={v}
      zukan={zukan}
      scale={scale}
      baseMean={baseMean}
      isBase={r.key === baseKey}
      isChosen={r.key === chosenKey}
      isFinalist={finalists.has(r.key)}
      measured={measured}
      selected={selected === r.key}
      onSelect={() => onSelect(r.key)}
      onMemory={onMemory}
      readStage={meta?.pct_read_stage ?? catalogueStage}
    />
  );

  return (
    <div className="flex flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-2 text-xs text-muted-foreground tabular-nums">
        <span className="font-semibold text-foreground">Stage {st.stage}</span>
        {meta?.max_score ? <span>Max score</span> : meta?.target != null && <span>Target {man(meta.target)}</span>}
        {meta?.total_sets != null && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span>
                {meta.total_sets.toLocaleString()} sets{played != null && ` · ${pct(played)} played`}
              </span>
            </TooltipTrigger>
            <TooltipContent>
              {stab?.sets != null && `${stab.sets.toLocaleString()} enumerated · `}
              {stab?.local_search_converged ? "local search converged" : (stab?.mode ?? "")}
            </TooltipContent>
          </Tooltip>
        )}
        {stab?.top_resolved === false && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="text-warning">Top unresolved</span>
            </TooltipTrigger>
            <TooltipContent>
              top from {stab.top_from ?? "?"} · race z {stab.race_z ?? "—"} · held-out z {stab.held_out_greedy_z ?? "—"}
            </TooltipContent>
          </Tooltip>
        )}
        {!st.current && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="text-warning">Older catalogue</span>
            </TooltipTrigger>
            <TooltipContent>Ranked from the catalogue of {when(st.mtime)}</TooltipContent>
          </Tooltip>
        )}
        {warns.length > 0 && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="inline-flex items-center gap-1 text-warning">
                <AlertTriangle className="size-3" /> {warns.length}
              </span>
            </TooltipTrigger>
            <TooltipContent className="max-w-80">{warns.join(" · ")}</TooltipContent>
          </Tooltip>
        )}
      </div>
      {rerank.length > 0 && (
        <Section title="Measured" right={st.chosen?.at ? when(st.chosen.at) : null}>
          {rerank.map((r, i) => card(r, i, st.measured?.[r.key]))}
        </Section>
      )}
      <Section title="Ranked" right={ranked.length ? `top ${ranked.length}` : null}>
        {st.baseline && !baseInList && card(st.baseline, -1)}
        {ranked.map((r) => card(r, r.rank ?? 0, st.measured?.[r.key]))}
      </Section>
    </div>
  );
}

function Section({ title, right, children }: { title: string; right?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="sticky top-0 z-10 flex h-8 items-center gap-2 border-b bg-sidebar/95 px-3 text-xs font-semibold text-muted-foreground backdrop-blur-sm">
        {title}
        {right && <span className="ml-auto font-normal tabular-nums">{right}</span>}
      </div>
      {children}
    </section>
  );
}

function SetCard({
  r,
  n,
  byKey,
  v,
  zukan,
  scale,
  baseMean,
  isBase,
  isChosen,
  isFinalist,
  measured,
  selected,
  onSelect,
  onMemory,
  readStage,
}: {
  r: SetRow;
  n: number;
  byKey: Map<string, Memory>;
  v: number | null;
  zukan: ZukanIndex | null;
  scale: Scale;
  baseMean: number | null;
  isBase: boolean;
  isChosen: boolean;
  isFinalist: boolean;
  measured?: Read | null;
  selected: boolean;
  onSelect: () => void;
  onMemory: (key: string) => void;
  readStage: number | null;
}) {
  const keys = [r.main, ...r.subs];
  const diff = r.deck_vs_baseline;
  return (
    <div
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        "flex flex-col gap-1.5 border-b px-3 py-2 text-xs outline-none transition-colors duration-150 hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset motion-reduce:transition-none",
        selected && "bg-accent hover:bg-accent",
        isChosen && "border-l-2 border-l-success",
      )}
    >
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="w-6 shrink-0 font-semibold text-muted-foreground tabular-nums">{n > 0 ? `#${n}` : "—"}</span>
        {isChosen && (
          <Badge icon={<Check className="size-3" />} cls="bg-success-soft text-success" tip="Live runs form this set first">
            Chosen
          </Badge>
        )}
        {isBase && (
          <Badge cls="bg-secondary text-foreground" tip="ステージ総合力 top set: what the game's own sort would form">
            総合力
          </Badge>
        )}
        {isFinalist && <Badge icon={<Flag className="size-3" />} cls="bg-primary-soft text-primary" tip="Finalist: previewed and re-ranked with the read %" />}
        {r.pct_unresolved && (
          <Badge
            icon={<AlertTriangle className="size-3" />}
            cls="bg-warning/15 text-warning"
            tip={`% unresolved: ${STATS.map(({ k, label }) => `${label} ${r.pct_source?.[k] ?? "?"}${r.pct_beyond?.[k] ? ` +${pct(r.pct_beyond[k])}` : ""}`).join(", ")}`}
          >
            %?
          </Badge>
        )}
        {r.pct_other_stage && (
          <Badge cls="bg-warning/15 text-warning" tip="% read on another stage">
            @{readStage ?? "?"}
          </Badge>
        )}
        <span className="ml-auto flex items-baseline gap-1 tabular-nums">
          {r.stamina != null && <span className="text-muted-foreground">体力 {r.stamina}</span>}
        </span>
      </div>
      <div className="flex flex-wrap gap-1">
        {keys.map((k, i) => (
          <MemoryChip key={k} k={k} main={i === 0} m={byKey.get(k)} v={v} onClick={() => onMemory(k)} />
        ))}
      </div>
      <DistBar label="G" tip="Greedy self-play" d={r.greedy} scale={scale} baseMean={baseMean} />
      {r.race?.mean != null && <DistBar label="R" tip="Race (search) play" d={r.race} scale={scale} baseMean={baseMean} strong />}
      {measured && (
        <div className="flex flex-wrap items-baseline gap-2 tabular-nums">
          <span className="text-muted-foreground">Read</span>
          {STATS.map(({ k, label, cls }) => (
            <span key={k}>
              <span className={cn("font-semibold", cls)}>{label}</span> {measured[`${k}_pct`] ?? "—"}%
            </span>
          ))}
          {measured.stamina != null && <span className="text-muted-foreground">体力 {measured.stamina}</span>}
        </div>
      )}
      {selected && (
        <div className="mt-1 flex flex-col gap-2 border-t pt-2 animate-in fade-in-0 duration-150 motion-reduce:animate-none">
          {diff && !isBase && (
            <div className="flex flex-col gap-1">
              <span className="text-muted-foreground">vs 総合力</span>
              {diff.in.length === 0 && diff.out.length === 0 ? (
                <span className="text-muted-foreground">Same deck</span>
              ) : (
                <>
                  <DeckDiff sign="+" names={diff.in} zukan={zukan} />
                  <DeckDiff sign="−" names={diff.out} zukan={zukan} />
                </>
              )}
            </div>
          )}
          <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 tabular-nums">
            {r.stats && (
              <>
                <span className="text-muted-foreground">Stats</span>
                <span>
                  {STATS.map(({ k, label, cls }) => (
                    <span key={k} className="mr-2">
                      <span className={cn("font-semibold", cls)}>{label}</span> {n0(r.stats?.[k])}
                    </span>
                  ))}
                </span>
              </>
            )}
            {r.mults && (
              <>
                <span className="text-muted-foreground">×</span>
                <span>
                  {STATS.map(({ k, label, cls }) => (
                    <span key={k} className="mr-2">
                      <span className={cn("font-semibold", cls)}>{label}</span> {r.mults?.[k]?.toFixed(1) ?? "—"}
                      <span className="text-muted-foreground">{r.pct_source?.[k] && r.pct_source[k] !== "measured" ? ` ${r.pct_source[k]}` : ""}</span>
                    </span>
                  ))}
                </span>
              </>
            )}
            {r.deck && (
              <>
                <span className="text-muted-foreground">Deck</span>
                <span>{r.deck.length}</span>
              </>
            )}
          </div>
          {r.deck && (
            <div className="flex flex-wrap gap-0.5">
              {r.deck.map((name, i) => {
                const e = zukan?.byName.get(name);
                return <CardIcon key={i} c={deckCard(name)} entry={e} zv={zukan?.v ?? ""} size="sm" />;
              })}
            </div>
          )}
          {r.notes?.length ? <div className="text-muted-foreground">{r.notes.join(" · ")}</div> : null}
        </div>
      )}
    </div>
  );
}

/** A battle deck entry is a bare name; the + on its end is the 強化 mark. */
const deckCard = (name: string): MemCard => ({
  name,
  upgraded: /[+＋]$/.test(name),
  id: null,
  score: null,
  restricted: null,
  runner_up: null,
  custom: null,
});

function Badge({ icon, cls, tip, children }: { icon?: ReactNode; cls: string; tip: string; children?: ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className={cn("inline-flex h-5 items-center gap-0.5 rounded-sm px-1.5 text-[11px] font-medium", cls)}>
          {icon}
          {children}
        </span>
      </TooltipTrigger>
      <TooltipContent>{tip}</TooltipContent>
    </Tooltip>
  );
}

function MemoryChip({ k, main, m, v, onClick }: { k: string; main: boolean; m: Memory | undefined; v: number | null; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className={cn(
        "inline-flex h-6 max-w-full min-w-0 items-center gap-1 rounded-md border bg-background pr-1.5 pl-0.5 transition-colors duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
        main && "border-primary/50 font-semibold",
      )}
    >
      {m ? <Thumb m={m} v={v} small /> : <span className="h-[18px] w-8 rounded-sm bg-muted" />}
      <span className="truncate">{k}</span>
    </button>
  );
}

/** p10–p90 as a band, the mean as a tick, on the panel's shared scale; the 総合力 set's mean as a dashed rule. */
function DistBar({ label, tip, d, scale, baseMean, strong }: { label: string; tip: string; d: Dist | null | undefined; scale: Scale; baseMean: number | null; strong?: boolean }) {
  if (!d || d.mean == null) return null;
  const x = (val: number) => `${Math.max(0, Math.min(100, ((val - scale.lo) / (scale.hi - scale.lo)) * 100))}%`;
  const lo = d.p10 ?? d.mean;
  const hi = d.p90 ?? d.mean;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="flex items-center gap-2 tabular-nums">
          <span className="w-3 shrink-0 text-center font-semibold text-muted-foreground">{label}</span>
          <div className="relative h-3 min-w-16 flex-1">
            <div className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-muted" />
            <div
              className={cn("absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full", strong ? "bg-primary/45" : "bg-muted-foreground/35")}
              style={{ left: x(lo), width: `calc(${x(hi)} - ${x(lo)})` }}
            />
            {baseMean != null && <div className="absolute inset-y-0 border-l border-dashed border-foreground/40" style={{ left: x(baseMean) }} />}
            <div className={cn("absolute inset-y-0 w-0.5 -translate-x-1/2 rounded-full", strong ? "bg-primary" : "bg-foreground/70")} style={{ left: x(d.mean) }} />
          </div>
          <span className={cn("w-12 shrink-0 text-right", strong && "font-semibold")}>{man(d.mean)}</span>
          <span className="w-9 shrink-0 text-right text-muted-foreground">{d.p_target != null ? pct(d.p_target) : ""}</span>
        </div>
      </TooltipTrigger>
      <TooltipContent>
        {tip}: mean {n0(d.mean)} · p10 {n0(d.p10)} · p90 {n0(d.p90)}
        {d.p_target != null && ` · P(target) ${pct(d.p_target)}`}
        {d.n != null && ` · n ${d.n}`}
      </TooltipContent>
    </Tooltip>
  );
}

function DeckDiff({ sign, names, zukan }: { sign: "+" | "−"; names: string[]; zukan: ZukanIndex | null }) {
  if (!names.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className={cn("w-3 shrink-0 text-center font-semibold", sign === "+" ? "text-success" : "text-destructive")}>{sign}</span>
      {names.map((name, i) => {
        const e = zukan?.byName.get(name);
        return (
          <span
            key={i}
            className={cn("inline-flex items-center gap-1 rounded-sm py-0.5 pr-1.5 pl-0.5", sign === "+" ? "bg-success-soft" : "bg-destructive-soft")}
          >
            {e ? <img src={`/zukan/${e.icon}${zukan?.v ?? ""}`} alt="" className="size-5 rounded-sm" /> : <span className="size-5 rounded-sm bg-muted" />}
            <span>{name}</span>
          </span>
        );
      })}
    </div>
  );
}
