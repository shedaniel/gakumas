import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Bot,
  Cog,
  Loader2,
  NotebookPen,
  Play,
  Replace,
  Search,
  SearchX,
  Tag,
  Trophy,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { usePanelRef } from "react-resizable-panels";
import { Empty, PropList } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { StageConfig } from "@/lib/exam";
import {
  MISS_KINDS,
  STATUSES,
  Unconvertible,
  gbenchApi,
  missKind,
  missText,
  type Convertible,
  type MissKind,
  type ProblemRow,
  type SetDetail,
  type SetRow,
} from "@/lib/gbench";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";

// ---------------------------------------------------------------------------------------------
// Small shared shapes, also used by the Emulator's Battle header.

const STATUS_DOT: Record<Convertible, string> = { ok: "bg-success", approx: "bg-warning", no: "bg-destructive" };

/** Finder-style tag for a conversion status: a dot and the word. */
export function ConvTag({ status, className }: { status: Convertible; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 text-xs", status === "no" && "text-muted-foreground", className)}>
      <span className={cn("size-[7px] shrink-0 rounded-full", STATUS_DOT[status])} />
      {status}
    </span>
  );
}

/** A conversion status that lists its reasons on hover (what was left out, or why it cannot play). */
export function ConvHover({ status, reasons, children }: { status: Convertible; reasons: string[]; children: ReactNode }) {
  if (!reasons.length) return <>{children}</>;
  return (
    <HoverCard openDelay={150} closeDelay={80}>
      <HoverCardTrigger asChild>{children}</HoverCardTrigger>
      <HoverCardContent align="start" className="w-96">
        <div className="mb-1.5 text-xs font-semibold">{status === "no" ? "Not convertible" : "Left out"}</div>
        <Reasons reasons={reasons} />
      </HoverCardContent>
    </HoverCard>
  );
}

function Reasons({ reasons }: { reasons: string[] }) {
  return (
    <ul className="flex flex-col gap-1 text-xs leading-snug">
      {reasons.map((r, i) => (
        <li key={i} className="flex gap-1.5">
          <span className="mt-[5px] size-1 shrink-0 rounded-full bg-muted-foreground/60" />
          <span className="min-w-0 break-words">{r}</span>
        </li>
      ))}
    </ul>
  );
}

const MISS_ICON: Record<MissKind, LucideIcon> = { conversion: Replace, engine: Cog, solver: Bot, other: Tag };

const pct = (r: number | null | undefined) => (r == null ? "—" : `${(r * 100).toFixed(1)}%`);
const pts = (n: number | null | undefined) => (n == null ? "—" : Math.round(n).toLocaleString());

/** "tower.8" sorts as tower, 8. */
const stageKey = (s: string | null | undefined): [string, number] => {
  const m = /^(.*?)(\d+)$/.exec(s ?? "");
  return m ? [m[1], Number(m[2])] : [s ?? "", -1];
};

/** The idol's name, or the idol card's id (`i_card-shro-3-012` → shro-3-012) when the server has no name. */
const idolOf = (p: ProblemRow) => p.idol ?? p.idol_card?.replace(/^i_card-/, "") ?? "—";

const fold = (s: string) => s.normalize("NFKC").toLowerCase();

// ---------------------------------------------------------------------------------------------

type SortKey = "stage" | "idol" | "plan" | "status" | "ours" | "hiro" | "gap" | "miss";
type Sort = { key: SortKey; desc: boolean };
type MissFilter = MissKind | "none" | "";

const STATUS_RANK: Record<Convertible, number> = { ok: 0, approx: 1, no: 2 };

function compare(a: ProblemRow, b: ProblemRow, key: SortKey, solver: string): number {
  const ours = (p: ProblemRow) => p.results[solver]?.ratio ?? null;
  const nullable = (x: number | null, y: number | null) => (x == null ? (y == null ? 0 : 1) : y == null ? -1 : x - y);
  switch (key) {
    case "stage": {
      const [pa, na] = stageKey(a.stage);
      const [pb, nb] = stageKey(b.stage);
      return pa.localeCompare(pb) || na - nb;
    }
    case "idol":
      return (a.idol ?? "").localeCompare(b.idol ?? "", "ja");
    case "plan":
      return (a.plan ?? "").localeCompare(b.plan ?? "", "ja");
    case "status":
      return STATUS_RANK[a.convertible] - STATUS_RANK[b.convertible];
    case "ours":
      return nullable(ours(a), ours(b));
    case "hiro":
      return nullable(a.hiro?.ratio ?? null, b.hiro?.ratio ?? null);
    case "gap": {
      const gap = (p: ProblemRow) => (ours(p) != null && p.hiro?.ratio != null ? p.hiro.ratio - ours(p)! : null);
      return nullable(gap(a), gap(b));
    }
    case "miss":
      return a.miss.length - b.miss.length;
  }
}

/** Stage, Idol, Plan, Status, Ours, hiro, Miss, Note; phones drop Plan, Miss and Note. */
const COLS =
  "grid-cols-[4.5rem_minmax(0,1fr)_4.25rem_3.5rem_3.5rem] sm:grid-cols-[minmax(4.5rem,0.8fr)_minmax(5rem,1fr)_4.5rem_4.5rem_4rem_4rem_5.5rem_1.5rem]";
const WIDE_ONLY = "hidden sm:flex";

/**
 * gakumas-bench problem browser: pick a set, filter and sort its problems, inspect one, and open a slot of it
 * in the Emulator. `onOpen` gets the converted stage config and the slot; it starts the session.
 */
export function BenchBrowser({
  open,
  onOpenChange,
  onOpen,
  busy,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onOpen: (config: StageConfig, slot: number) => Promise<void>;
  busy: boolean;
}) {
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "gbench.main" : "gbench.main.narrow";
  const layout = useStoredLayout(layoutId);
  const detailRef = usePanelRef();

  const [sets, setSets] = useState<SetRow[] | null>(null);
  const [setName, setSetName] = useStored("gbench.set", "idolroad");
  const [detail, setDetail] = useState<SetDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useStored<Convertible | "">("gbench.status", "");
  const [miss, setMiss] = useStored<MissFilter>("gbench.miss", "");
  const [solverPref, setSolver] = useStored("gbench.solver", "race");
  const [sort, setSort] = useStored<Sort>("gbench.sort", { key: "stage", desc: false });
  const [query, setQuery] = useState("");
  const [selectedId, setSelectedId] = useStored<string | null>("gbench.problem", null);

  useEffect(() => {
    if (!open) return;
    gbenchApi.sets().then(setSets, (e) => setError(e instanceof Error ? e.message : String(e)));
  }, [open]);

  // A set that is not cached is fetched by the server on this request (a few seconds).
  useEffect(() => {
    if (!open || !setName) return;
    let stale = false;
    setLoading(true);
    setError(null);
    gbenchApi
      .set(setName)
      .then((d) => !stale && setDetail(d))
      .catch((e) => !stale && (setDetail(null), setError(e instanceof Error ? e.message : String(e))))
      .finally(() => !stale && setLoading(false));
    return () => void (stale = true);
  }, [open, setName]);

  const solvers = Object.keys(detail?.solvers ?? {});
  const solver = solvers.includes(solverPref) ? solverPref : (solvers[0] ?? solverPref);

  const shown = useMemo(() => {
    const q = fold(query.trim());
    const rows = (detail?.problems ?? []).filter((p) => {
      if (status && p.convertible !== status) return false;
      if (miss === "none" ? p.miss.length > 0 : miss && !p.miss.some((t) => missKind(t) === miss)) return false;
      if (!q) return true;
      const hay = [p.id, p.name, p.stage, p.idol, p.plan, p.mechanic, p.note, ...p.miss, ...p.reasons, ...(p.deck ?? []), ...(p.items ?? [])];
      return hay.some((x) => x && fold(x).includes(q));
    });
    const dir = sort.desc ? -1 : 1;
    return rows.sort((a, b) => dir * compare(a, b, sort.key, solver) || compare(a, b, "stage", solver));
  }, [detail, status, miss, query, sort, solver]);

  const selected = detail?.problems.find((p) => p.id === selectedId) ?? null;
  const setRow: SetRow | null = detail ? { ...detail, problems: detail.problems.length } : (sets?.find((s) => s.set === setName) ?? null);

  const header = (
    <div className="flex h-11 shrink-0 items-center gap-2 border-b pr-12 pl-3">
      <Trophy className="size-4 text-muted-foreground" />
      <DialogTitle className="sr-only text-[13px] font-semibold sm:not-sr-only">gakumas-bench</DialogTitle>
      <DialogDescription className="sr-only">Problem sets</DialogDescription>
      <ToggleGroup
        type="single"
        variant="outline"
        size="sm"
        spacing={0}
        aria-label="Set"
        value={setName}
        onValueChange={(x) => x && (setSetName(x), setSelectedId(null))}
        className="min-w-0 overflow-x-auto sm:ml-2"
      >
        {(sets ?? []).map((s) => (
          <ToggleGroupItem key={s.set} value={s.set} className={itemClass}>
            {s.title || s.set}
            {s.problems != null && <span className="text-muted-foreground tabular-nums">{s.problems}</span>}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
      {setRow && <SetSummary row={setRow} solver={solver} />}
    </div>
  );

  const toolbar = (
    <div className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b px-2 py-1">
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
      <Filter
        label="Status"
        value={status}
        onChange={setStatus}
        options={STATUSES.map((s) => ({ value: s, label: <ConvTag status={s} /> }))}
      />
      <Filter
        label="Miss"
        value={miss}
        onChange={(v) => setMiss(v)}
        options={[
          ...MISS_KINDS.map((k) => {
            const Icon = MISS_ICON[k];
            return { value: k as MissFilter, label: <><Icon className="size-3.5" />{k}</>, tip: `Has a ${k} miss tag` };
          }),
          { value: "none" as MissFilter, label: "none", tip: "No miss tags" },
        ]}
      />
      {solvers.length > 0 && (
        <Select value={solver} onValueChange={setSolver}>
          <Tooltip>
            <TooltipTrigger asChild>
              <SelectTrigger size="sm" aria-label="Solver" className="h-7 gap-1 px-2 text-xs shadow-none">
                <Bot className="size-3.5 text-muted-foreground" />
                <SelectValue />
              </SelectTrigger>
            </TooltipTrigger>
            <TooltipContent>Our solver</TooltipContent>
          </Tooltip>
          <SelectContent position="popper" align="end">
            {solvers.map((s) => (
              <SelectItem key={s} value={s} className="text-[13px]">
                {s}
                <span className="text-xs text-muted-foreground tabular-nums">{detail?.solvers[s]?.games} games</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
      <span className="ml-auto pr-1 text-xs text-muted-foreground tabular-nums">
        {shown.length}
        {detail && shown.length !== detail.problems.length && ` / ${detail.problems.length}`}
      </span>
    </div>
  );

  const sortHead = (key: SortKey, label: string, right?: boolean) => (
    <button
      onClick={() => setSort(sort.key === key ? { key, desc: !sort.desc } : { key, desc: key === "ours" || key === "hiro" || key === "gap" || key === "miss" })}
      className={cn(
        "flex min-w-0 items-center gap-0.5 rounded-sm px-1 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
        right && "justify-end",
        sort.key === key && "text-foreground",
      )}
    >
      <span className="truncate">{label}</span>
      {sort.key === key && (sort.desc ? <ArrowDown className="size-3 shrink-0" /> : <ArrowUp className="size-3 shrink-0" />)}
    </button>
  );

  const list = (
    <div className="flex h-full min-w-0 flex-col">
      <div className={cn("grid h-7 shrink-0 items-center gap-x-1 border-b px-2 text-xs text-muted-foreground", COLS)}>
        {sortHead("stage", "Stage")}
        {sortHead("idol", "Idol")}
        <span className={WIDE_ONLY}>{sortHead("plan", "Plan")}</span>
        {sortHead("status", "Status")}
        {sortHead("ours", "Ours", true)}
        {sortHead("hiro", "hiro", true)}
        <span className={WIDE_ONLY}>{sortHead("miss", "Miss")}</span>
        <span className={cn(WIDE_ONLY, "justify-center")}>
          <NotebookPen className="size-3.5" aria-label="Note" />
        </span>
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {loading && !detail ? (
          <Empty icon={Loader2} spin>
            Loading
          </Empty>
        ) : error && !detail ? (
          <Empty icon={AlertTriangle}>{error}</Empty>
        ) : shown.length ? (
          <div role="listbox" aria-label="Problems">
            {shown.map((p, i) => (
              <Row key={p.id} p={p} solver={solver} odd={i % 2 === 1} selected={p.id === selectedId} onSelect={() => setSelectedId(p.id)} />
            ))}
          </div>
        ) : (
          <Empty icon={SearchX}>No matches</Empty>
        )}
      </ScrollArea>
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[88vh] w-[min(1400px,calc(100%-2rem))] flex-col gap-0 overflow-hidden p-0 sm:max-w-none">
        {header}
        {toolbar}
        <div className="min-h-0 flex-1">
          <ResizablePanelGroup orientation={wide ? "horizontal" : "vertical"} id={layoutId} key={layoutId} {...layout}>
            <ResizablePanel id="list" minSize={wide ? 480 : 160}>
              {list}
            </ResizablePanel>
            <ResizableHandle disableDoubleClick onDoubleClick={() => (detailRef.current?.isCollapsed() ? detailRef.current.expand() : detailRef.current?.collapse())} />
            <ResizablePanel
              id="detail"
              panelRef={detailRef}
              defaultSize={wide ? 420 : 320}
              minSize={wide ? 300 : 140}
              maxSize={wide ? 720 : "70%"}
              collapsible
              groupResizeBehavior="preserve-pixel-size"
              className="bg-sidebar/40"
            >
              {selected && detail ? (
                <ProblemDetail key={`${detail.set}/${selected.id}`} set={detail.set} p={selected} onOpen={onOpen} busy={busy} />
              ) : (
                <div className="flex h-full items-center justify-center">
                  <Empty icon={Trophy}>No problem</Empty>
                </div>
              )}
            </ResizablePanel>
          </ResizablePanelGroup>
        </div>
      </DialogContent>
    </Dialog>
  );
}

const itemClass = "h-7 gap-1.5 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold";

function Filter<T extends string>({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: T | "";
  onChange: (v: T | "") => void;
  options: { value: T; label: ReactNode; tip?: string }[];
}) {
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      size="sm"
      spacing={0}
      aria-label={label}
      value={value || "all"}
      onValueChange={(x) => onChange(!x || x === "all" ? "" : (x as T))}
    >
      <ToggleGroupItem value="all" className={itemClass}>
        All
      </ToggleGroupItem>
      {options.map((o) => {
        const item = (
          <ToggleGroupItem key={o.value} value={o.value} aria-label={o.tip} className={itemClass}>
            {o.label}
          </ToggleGroupItem>
        );
        return o.tip ? (
          <Tooltip key={o.value}>
            <TooltipTrigger asChild>{item}</TooltipTrigger>
            <TooltipContent>{o.tip}</TooltipContent>
          </Tooltip>
        ) : (
          item
        );
      })}
    </ToggleGroup>
  );
}

/** The set's counts and headline ratios: ours vs best-known on the games hiro also played, next to hiro's. */
function SetSummary({ row, solver }: { row: SetRow; solver: string }) {
  const s = row.solvers[solver];
  const c = row.convertible;
  return (
    <div className="ml-auto hidden min-w-0 items-center gap-3 truncate text-xs text-muted-foreground tabular-nums md:flex">
      {c && (
        <span className="flex items-center gap-2">
          {STATUSES.map((k) => (
            <span key={k} className="flex items-center gap-1">
              <span className={cn("size-[7px] rounded-full", STATUS_DOT[k])} />
              {c[k]}
            </span>
          ))}
        </span>
      )}
      {s && (
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="text-foreground">
              {solver} {pct(s.ratio_shared)} <span className="text-muted-foreground">vs hiro {pct(s.hiro_shared)}</span>
            </span>
          </TooltipTrigger>
          <TooltipContent>
            Geometric mean of score ÷ best-known on the {s.shared_games} games hiro also played. All {s.games}: {pct(s.ratio)}
          </TooltipContent>
        </Tooltip>
      )}
      {!s && row.hiro && <span>hiro {pct(row.hiro.ratio)}</span>}
    </div>
  );
}

function Row({ p, solver, odd, selected, onSelect }: { p: ProblemRow; solver: string; odd: boolean; selected: boolean; onSelect: () => void }) {
  const ours = p.results[solver]?.ratio ?? null;
  const hiro = p.hiro?.ratio ?? null;
  const behind = ours != null && hiro != null && ours < hiro;
  const kinds = new Map<MissKind, string[]>();
  for (const t of p.miss) kinds.set(missKind(t), [...(kinds.get(missKind(t)) ?? []), missText(t)]);
  return (
    <div
      role="option"
      aria-selected={selected}
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onSelect())}
      className={cn(
        "grid h-7 cursor-default items-center gap-x-1 px-2 text-[13px] outline-none hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset",
        COLS,
        odd && "bg-stripe",
        selected && "bg-primary text-primary-foreground hover:bg-primary [&_.text-muted-foreground]:text-primary-foreground/75",
      )}
    >
      <span className="truncate px-1 tabular-nums">{p.stage ?? "—"}</span>
      <span className={cn("truncate px-1", !p.idol && "text-xs text-muted-foreground")}>{idolOf(p)}</span>
      <span className={cn(WIDE_ONLY, "truncate px-1 text-xs")}>{p.plan ?? "—"}</span>
      <ConvHover status={p.convertible} reasons={p.reasons}>
        <span className="px-1">
          <ConvTag status={p.convertible} />
        </span>
      </ConvHover>
      <span className={cn("px-1 text-right text-xs tabular-nums", behind && !selected && "text-destructive", ours == null && "text-muted-foreground")}>
        {pct(ours)}
      </span>
      <span className="px-1 text-right text-xs text-muted-foreground tabular-nums">{pct(hiro)}</span>
      <span className={cn(WIDE_ONLY, "items-center gap-1.5 px-1")}>
        {[...kinds].map(([k, tags]) => {
          const Icon = MISS_ICON[k];
          return (
            <Tooltip key={k}>
              <TooltipTrigger asChild>
                <span className="flex items-center gap-0.5 text-xs text-muted-foreground tabular-nums">
                  <Icon className="size-3.5" />
                  {tags.length > 1 && tags.length}
                </span>
              </TooltipTrigger>
              <TooltipContent className="max-w-96">
                {tags.map((t, i) => (
                  <div key={i}>{t}</div>
                ))}
              </TooltipContent>
            </Tooltip>
          );
        })}
      </span>
      <span className={cn(WIDE_ONLY, "justify-center")}>{p.note && <NotebookPen className="size-3.5 text-muted-foreground" aria-label="Note" />}</span>
    </div>
  );
}

function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="border-b px-4 py-3 last:border-b-0">
      <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-muted-foreground">
        {title}
        {aside && <span className="ml-auto font-normal tabular-nums">{aside}</span>}
      </div>
      {children}
    </section>
  );
}

function ProblemDetail({
  set,
  p,
  onOpen,
  busy,
}: {
  set: string;
  p: ProblemRow;
  onOpen: (config: StageConfig, slot: number) => Promise<void>;
  busy: boolean;
}) {
  const slots = p.best_known?.slots ?? 32;
  // Slots we have a score on come first in the picker's eye: they are marked with that score.
  const played = useMemo(() => {
    const m = new Map<number, number>();
    for (const r of Object.values(p.results)) for (const [s, v] of Object.entries(r.scores)) if (!m.has(Number(s))) m.set(Number(s), v);
    return m;
  }, [p]);
  const [slot, setSlot] = useState(0);
  const [opening, setOpening] = useState(false);
  const [refused, setRefused] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const open = async () => {
    setOpening(true);
    setRefused(null);
    setError(null);
    try {
      const config = await gbenchApi.problem(set, p.id, slot);
      await onOpen(config, slot);
    } catch (e) {
      if (e instanceof Unconvertible) setRefused(e.reasons);
      else setError(e instanceof Error ? e.message : String(e));
    } finally {
      setOpening(false);
    }
  };

  const solvers = Object.entries(p.results);
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-4">
        <span className="truncate text-[13px] font-semibold">{p.id}</span>
        <ConvHover status={p.convertible} reasons={p.reasons}>
          <span>
            <ConvTag status={p.convertible} />
          </span>
        </ConvHover>
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        <Section title="Problem">
          <PropList
            rows={[
              ["Name", <span title={p.name}>{p.name}</span>],
              ["Stage", p.stage ?? "—"],
              ["Idol", idolOf(p)],
              ["Plan", p.plan ?? "—"],
              ["Mechanic", p.mechanic ?? "—"],
              ["Turns", p.turns],
              ["Deck", `${p.deck_size}枚`],
              ["Best-known", `${pts(p.best_known?.mean)} mean · ${pts(p.best_known?.slot0)} slot 0`],
            ]}
          />
        </Section>
        {p.reasons.length > 0 && (
          <Section title={p.convertible === "no" ? "Not convertible" : "Left out"}>
            <div className={cn("rounded-md px-2.5 py-2", p.convertible === "no" ? "bg-destructive-soft" : "bg-muted")}>
              <Reasons reasons={p.reasons} />
            </div>
          </Section>
        )}
        <Section title="Results" aside="÷ best-known">
          {!solvers.length && !p.hiro ? (
            <span className="text-xs text-muted-foreground">—</span>
          ) : (
          <div className="grid grid-cols-[1fr_auto_auto_auto] gap-x-3 gap-y-1 text-[13px] tabular-nums">
            <span className="text-xs text-muted-foreground" />
            <span className="text-right text-xs text-muted-foreground">Ratio</span>
            <span className="text-right text-xs text-muted-foreground">Mean</span>
            <span className="text-right text-xs text-muted-foreground">Slots</span>
            {solvers.map(([name, r]) => (
              <div key={name} className="contents">
                <span>
                  {name}
                  {r.budget != null && <span className="text-xs text-muted-foreground"> {r.budget}s</span>}
                </span>
                <span className="text-right">{pct(r.ratio)}</span>
                <span className="text-right">{pts(r.mean)}</span>
                <span className="text-right text-muted-foreground">{Object.keys(r.scores).length}</span>
              </div>
            ))}
            {p.hiro && (
              <div className="contents text-muted-foreground">
                <span>hiro</span>
                <span className="text-right">{pct(p.hiro.ratio)}</span>
                <span className="text-right">{pts(p.hiro.slot0)}</span>
                <span className="text-right">1</span>
              </div>
            )}
          </div>
          )}
        </Section>
        {p.miss.length > 0 && (
          <Section title="Miss">
            <ul className="flex flex-col gap-1.5 text-xs leading-snug">
              {p.miss.map((t, i) => {
                const k = missKind(t);
                const Icon = MISS_ICON[k];
                return (
                  <li key={i} className="flex gap-1.5">
                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Icon className="mt-px size-3.5 shrink-0 text-muted-foreground" aria-label={k} />
                      </TooltipTrigger>
                      <TooltipContent>{k}</TooltipContent>
                    </Tooltip>
                    <span className="min-w-0 break-words">{missText(t)}</span>
                  </li>
                );
              })}
            </ul>
          </Section>
        )}
        {p.note && (
          <Section title="Note">
            <p className="text-xs leading-relaxed whitespace-pre-wrap">{p.note}</p>
          </Section>
        )}
        {p.deck && (
          <Section title="Deck" aside={p.deck.length}>
            <div className="flex flex-wrap gap-1">
              {p.deck.map((c, i) => (
                <span key={i} className="rounded-sm bg-muted px-1.5 py-0.5 text-xs">
                  {c}
                </span>
              ))}
            </div>
          </Section>
        )}
        {p.items && p.items.length > 0 && (
          <Section title="Pアイテム">
            <ul className="flex flex-col gap-0.5 text-xs">
              {p.items.map((c, i) => (
                <li key={i}>{c}</li>
              ))}
            </ul>
          </Section>
        )}
      </ScrollArea>
      <div className="flex shrink-0 flex-col gap-2 border-t px-4 py-2.5">
        {refused && (
          <div className="animate-in rounded-md bg-destructive-soft px-2.5 py-2 text-destructive duration-150 fade-in-0 motion-reduce:animate-none">
            <div className="mb-1 text-xs font-semibold">Not convertible</div>
            <Reasons reasons={refused.length ? refused : ["—"]} />
          </div>
        )}
        {error && <div className="truncate text-xs text-destructive">{error}</div>}
        <div className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground">Slot</span>
          <Select value={String(slot)} onValueChange={(v) => (setSlot(Number(v)), setRefused(null))}>
            <SelectTrigger size="sm" aria-label="Slot" className="h-7 w-40 text-xs shadow-none">
              <SelectValue />
            </SelectTrigger>
            <SelectContent position="popper" className="max-h-72">
              {Array.from({ length: slots }, (_, s) => (
                <SelectItem key={s} value={String(s)} className="text-[13px] tabular-nums">
                  {s}
                  {played.has(s) && <span className="text-xs text-muted-foreground">{pts(played.get(s))}</span>}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button size="sm" className="ml-auto" disabled={busy || opening} onClick={() => void open()}>
            {opening ? <Loader2 data-icon="inline-start" className="animate-spin motion-reduce:animate-none" /> : <Play data-icon="inline-start" />}
            Open
          </Button>
        </div>
      </div>
    </div>
  );
}
