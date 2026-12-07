import { BookOpen, CloudOff, MousePointerClick, RotateCw, Search, SearchX, Sparkles } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, PropList } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Toggle } from "@/components/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Zukan, type ZukanEntry } from "@/lib/proto";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";

type Entry = ZukanEntry;
type Catalogue = Zukan;

type Kind = keyof Catalogue["kinds"];
const KINDS: { id: Kind; label: string }[] = [
  { id: "card", label: "スキルカード" },
  { id: "item", label: "Pアイテム" },
  { id: "drink", label: "Pドリンク" },
];
/** Folds full/half width and case, so "ｐ" finds "P" and "+3" finds "＋3". */
const fold = (s: string) => s.normalize("NFKC").toLowerCase();

const TYPES = ["フリー", "センス", "ロジック", "アノマリー"];

/** The plan type inside an OCR'd type string ("」フリー", "アノマリ"), or "" if none is recognisable. */
const planType = (raw: string) => TYPES.find((t) => fold(raw).includes(fold(t).replace(/ー$/, ""))) ?? "";

type Load = { state: "loading" } | { state: "none" } | { state: "error" } | { state: "ok"; data: Catalogue };

function useCatalogue(): [Load, () => void] {
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const fetchIt = useCallback(async () => {
    try {
      const res = await fetch("/api/zukan", { cache: "no-cache" });
      if (res.status === 404) return setLoad({ state: "none" });
      if (!res.ok) return setLoad({ state: "error" });
      setLoad({ state: "ok", data: Zukan.parse(await res.json()) });
    } catch {
      setLoad({ state: "error" });
    }
  }, []);
  useEffect(() => void fetchIt(), [fetchIt]);
  return [load, fetchIt];
}

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

/** The base/強化 twin of a skill card: same name with or without the trailing "+". */
const twinName = (e: Entry) => (e.upgraded ? e.name.replace(/[+＋]$/, "") : `${e.name}+`);

/**
 * P図鑑: every skill card, P item and P drink from the last scrape, as an icon grid with a detail panel.
 * Kind, 強化 and type filter are remembered per browser. Below 1024 px the detail stacks under the grid.
 */
export function ZukanPage() {
  const [load, reload] = useCatalogue();
  const wide = useMedia("(min-width: 1024px)");
  const [kind, setKind] = useStored<Kind>("zukan.kind", "card");
  const [upgraded, setUpgraded] = useStored("zukan.upgraded", false);
  const [type, setType] = useStored("zukan.type", "");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Partial<Record<Kind, number>>>({});
  const detailRef = usePanelRef();
  const layoutId = wide ? "zukan.main" : "zukan.main.narrow";
  const layout = useStoredLayout(layoutId);

  const data = load.state === "ok" ? load.data : null;
  const v = data ? `?v=${data.updated}` : "";
  const all = data?.kinds[kind] ?? [];
  const pool = kind === "card" ? all.filter((e) => e.upgraded === upgraded) : all;

  const shown = useMemo(() => {
    const q = fold(query.trim());
    return pool.filter(
      (e) => (!type || planType(e.type) === type) && (!q || fold(e.name).includes(q) || e.effects.some((x) => fold(x).includes(q))),
    );
  }, [pool, query, type]);

  const current = shown.find((e) => e.id === selected[kind]) ?? null;
  const select = (e: Entry | null) => setSelected((s) => ({ ...s, [kind]: e?.id }));
  const twin = useMemo(() => {
    if (kind !== "card" || !current) return null;
    const name = twinName(current);
    return all.find((e) => e.upgraded !== current.upgraded && e.name === name) ?? null;
  }, [all, current, kind]);

  /** Flip 強化 and keep the same card selected in its other form. */
  const setUp = (on: boolean) => {
    setUpgraded(on);
    if (twin && twin.upgraded === on) select(twin);
  };

  const counts = useMemo(
    () =>
      Object.fromEntries(
        KINDS.map(({ id }) => {
          const list = data?.kinds[id] ?? [];
          return [id, id === "card" ? list.filter((e) => !e.upgraded).length : list.length];
        }),
      ) as Record<Kind, number>,
    [data],
  );

  const filtering = !!query.trim() || !!type;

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
      <Tabs value={kind} onValueChange={(x) => setKind(x as Kind)} className="gap-0">
        <TabsList variant="line" className="h-7">
          {KINDS.map((k) => (
            <TabsTrigger key={k.id} value={k.id} className="text-[13px]">
              {k.label}
              {data && <span className="text-xs text-muted-foreground tabular-nums">{counts[k.id]}</span>}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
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
      <ToggleGroup
        type="single"
        variant="outline"
        size="sm"
        spacing={0}
        aria-label="Type"
        value={type || "all"}
        onValueChange={(x) => x && setType(x === "all" ? "" : x)}
      >
        {["all", ...TYPES].map((t) => (
          <ToggleGroupItem
            key={t}
            value={t}
            className="h-7 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold"
          >
            {t === "all" ? "All" : t}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
      {kind === "card" && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Toggle
              size="sm"
              pressed={upgraded}
              onPressedChange={setUp}
              aria-label="強化"
              className="h-7 gap-1.5 px-2 text-[13px]"
            >
              <Sparkles data-icon="inline-start" /> 強化
            </Toggle>
          </TooltipTrigger>
          <TooltipContent>Upgraded cards</TooltipContent>
        </Tooltip>
      )}
    </div>
  );

  if (load.state !== "ok") {
    return (
      <div className="flex h-full flex-col">
        {toolbar}
        <div className="flex flex-1 items-center justify-center">
          {load.state === "none" && <Empty icon={BookOpen}>No scrape yet</Empty>}
          {load.state === "error" && <Empty icon={CloudOff}>Unavailable</Empty>}
        </div>
        {load.state !== "loading" && <div className="flex h-7 shrink-0 items-center justify-end border-t px-1">{reloadButton}</div>}
      </div>
    );
  }

  const scraped = data ? new Date(data.updated * 1000) : null;
  const grid = (
    <div className="flex h-full flex-col">
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {shown.length ? (
          <Grid entries={shown} current={current} onSelect={select} v={v} />
        ) : (
          <Empty icon={SearchX}>No matches</Empty>
        )}
      </ScrollArea>
      <div className="flex h-7 shrink-0 items-center justify-center gap-1.5 border-t px-1 text-xs text-muted-foreground tabular-nums">
        <span className="w-6" />
        <span className="flex-1 truncate text-center">
          {filtering ? `${shown.length} of ${pool.length}` : pool.length} items
          {scraped && (
            <>
              {" · "}
              <Tooltip>
                <TooltipTrigger asChild>
                  <time dateTime={scraped.toISOString()}>
                    {scraped.toLocaleString(undefined, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}
                  </time>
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

  const detail = (
    <ScrollArea className="h-full [&_[data-slot=scroll-area-viewport]>div]:!block">
      {current ? (
        <Detail entry={current} twin={twin} kind={kind} v={v} onTwin={() => twin && setUp(twin.upgraded)} />
      ) : (
        <Empty icon={MousePointerClick}>No selection</Empty>
      )}
    </ScrollArea>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      {toolbar}
      <div className="min-h-0 flex-1">
        <ResizablePanelGroup orientation={wide ? "horizontal" : "vertical"} id={layoutId} key={layoutId} {...layout}>
          <ResizablePanel id="grid" minSize={wide ? 280 : 120}>
            {grid}
          </ResizablePanel>
          <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(detailRef.current)} />
          <ResizablePanel
            id="detail"
            panelRef={detailRef}
            defaultSize={wide ? 360 : 300}
            minSize={wide ? 260 : 140}
            maxSize={wide ? 640 : "80%"}
            collapsible
            groupResizeBehavior="preserve-pixel-size"
            className="bg-sidebar/40"
          >
            {detail}
          </ResizablePanel>
        </ResizablePanelGroup>
      </div>
    </div>
  );
}

/** Finder-style icon grid. Arrow keys move the selection once a tile has focus. */
function Grid({
  entries,
  current,
  onSelect,
  v,
}: {
  entries: Entry[];
  current: Entry | null;
  onSelect: (e: Entry) => void;
  v: string;
}) {
  const ref = useRef<HTMLDivElement>(null);

  const onKey = (ev: KeyboardEvent) => {
    const el = ref.current;
    if (!el) return;
    const cols = getComputedStyle(el).gridTemplateColumns.split(" ").length;
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[ev.key];
    if (!step) return;
    ev.preventDefault();
    const i = current ? entries.indexOf(current) : -1;
    const next = entries[Math.min(entries.length - 1, Math.max(0, i + step))];
    if (!next) return;
    onSelect(next);
    const tile = el.querySelector<HTMLElement>(`[data-id="${next.id}"]`);
    tile?.focus();
    tile?.scrollIntoView({ block: "nearest" });
  };

  return (
    <div
      ref={ref}
      role="listbox"
      aria-label="Entries"
      onKeyDown={onKey}
      className="grid grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-x-1 gap-y-2 p-3"
    >
      {entries.map((e) => {
        const on = e === current;
        return (
          <button
            key={e.id}
            data-id={e.id}
            role="option"
            aria-selected={on}
            tabIndex={on || (!current && e === entries[0]) ? 0 : -1}
            onClick={() => onSelect(e)}
            className="group/tile flex min-w-0 flex-col items-center gap-1 rounded-md p-1 outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
          >
            <span
              className={cn(
                "rounded-md p-1 transition-colors duration-150 group-hover/tile:bg-accent/70 motion-reduce:transition-none",
                on && "bg-accent group-hover/tile:bg-accent",
              )}
            >
              <img src={`/zukan/${e.icon}${v}`} alt="" loading="lazy" draggable={false} className="size-14 rounded-sm" />
            </span>
            <span
              className={cn(
                "line-clamp-2 max-w-full rounded px-1 text-center text-[11px] leading-tight wrap-anywhere",
                on && "bg-primary text-primary-foreground",
              )}
            >
              {e.name || "—"}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function Detail({
  entry,
  twin,
  kind,
  v,
  onTwin,
}: {
  entry: Entry;
  twin: Entry | null;
  kind: Kind;
  v: string;
  onTwin: () => void;
}) {
  const rows: [string, ReactNode][] = [
    ["Type", planType(entry.type) || entry.type || "—"],
    ["Unlock", entry.unlock ? `PLv ${entry.unlock}` : "—"],
  ];
  if (kind === "card") rows.push(["強化", entry.upgraded ? "Yes" : "No"]);
  rows.push(["ID", entry.id]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <img
        key={entry.panel}
        src={`/zukan/${entry.panel}${v}`}
        onError={(e) => (e.currentTarget.style.visibility = "hidden")}
        alt={entry.name}
        draggable={false}
        className="aspect-[512/220] w-full rounded-md border bg-background object-contain"
      />
      <h2 className="text-base leading-snug font-semibold wrap-anywhere">{entry.name || "—"}</h2>
      {entry.effects.length > 0 && (
        <ul className="flex flex-col gap-1.5 text-[13px]">
          {entry.effects.map((x, i) => (
            <li key={i} className="flex gap-2">
              <span className="mt-[7px] size-1 shrink-0 rounded-full bg-muted-foreground/60" />
              <span className="min-w-0 wrap-anywhere">{x}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="border-t pt-3">
        <PropList rows={rows} />
      </div>
      {twin && (
        <button
          onClick={onTwin}
          className="flex items-center gap-2 rounded-md border p-1.5 text-left transition-colors duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none motion-reduce:transition-none"
        >
          <img src={`/zukan/${twin.icon}${v}`} alt="" draggable={false} className="size-9 rounded-sm" />
          <span className="min-w-0 flex-1 truncate text-[13px]">{twin.name}</span>
          {twin.upgraded && <Sparkles className="size-3.5 shrink-0 text-muted-foreground" />}
        </button>
      )}
    </div>
  );
}
