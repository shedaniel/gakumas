import {
  Activity,
  ArrowUpRight,
  BookCheck,
  CheckCircle2,
  CloudOff,
  Database,
  FlaskConical,
  GitCommitHorizontal,
  History,
  LayoutGrid,
  Loader2,
  RotateCw,
  Search,
  SearchX,
  Trophy,
  type LucideIcon,
} from "lucide-react";
import { useMemo, useState } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, PropList, StatusBadge, type Tone } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { SetRow } from "@/lib/gbench";
import {
  useLabSummary,
  type ConstantStatus,
  type LabGbench,
  type LabMaster,
  type LabRules,
  type LabSummary,
  type LabTraces,
} from "@/lib/lab";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";
import type { ViewProps } from "./index";

type Section = "overview" | "master" | "rules" | "gbench" | "traces";
type ConstFilter = "all" | ConstantStatus;
type PartialTab = "cards" | "items";

const PILL_ITEM = "h-6 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold";

const dateFmt = new Intl.DateTimeFormat("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
const when = (t: number | null | undefined) => (t ? dateFmt.format(new Date(t * 1000)) : "—");
const pct1 = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
const num = (x: number | null | undefined) => (x == null ? "—" : Math.round(x).toLocaleString());
const fmtVal = (v: unknown): string => {
  if (v === null || v === undefined) return "—";
  if (Array.isArray(v)) return `(${v.map(fmtVal).join(", ")})`;
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : String(Number(v.toFixed(4)));
  return String(v);
};

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

function openReplay(name: string) {
  location.hash = `/replays/${encodeURIComponent(name)}/0`;
}

function openEmulator() {
  location.hash = "/emulator";
}

/** Green / amber / red pill matching Finder tokens in `src/index.css`. */
function ConstPill({ status }: { status: ConstantStatus }) {
  const cls =
    status === "ok"
      ? "bg-success-soft text-success"
      : status === "known"
        ? "bg-warning/15 text-warning"
        : "bg-destructive-soft text-destructive";
  const label = status === "ok" ? "ok" : status === "known" ? "known" : "diff";
  return <Badge className={cn("h-5 border-transparent px-1.5 text-[11px] font-medium", cls)}>{label}</Badge>;
}

/**
 * Lab (`#/lab`): read-only diagnostics dashboard covering master pin & 35 constants,
 * Rule DB coverage (cards/items & partial lists), gakumas-bench set scorecards, and trace fidelity.
 */
export function LabPage(_props: ViewProps) {
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);
  const load = useLabSummary(tick);
  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "lab.main" : "lab.main.narrow";
  const layout = useStoredLayout(layoutId);
  const railRef = usePanelRef();

  const [section, setSection] = useStored<Section>("lab.section", "overview");
  const data: LabSummary | null = load.state === "ok" ? load.data : null;

  const masterTone: Tone = !data
    ? "muted"
    : !data.master.loaded || data.master.stale || data.master.counts.diff > 0
      ? "warn"
      : data.master.counts.known > 0
        ? "info"
        : "ok";

  const navItems: { id: Section; label: string; icon: LucideIcon; badge?: string; tone?: Tone }[] = [
    { id: "overview", label: "Overview", icon: LayoutGrid },
    {
      id: "master",
      label: "Master",
      icon: GitCommitHorizontal,
      badge: data ? `${data.master.counts.ok}/${data.master.counts.total}` : undefined,
      tone: masterTone,
    },
    {
      id: "rules",
      label: "Rule DB",
      icon: BookCheck,
      badge: data ? num(data.rules.cards.total) : undefined,
      tone: data && data.rules.cards.available ? "ok" : "muted",
    },
    {
      id: "gbench",
      label: "Bench",
      icon: Trophy,
      badge: data ? `${data.gbench.sets.filter((s) => s.cached).length}/${data.gbench.sets.length}` : undefined,
      tone: data && data.gbench.sets.some((s) => s.cached) ? "info" : "muted",
    },
    {
      id: "traces",
      label: "Traces",
      icon: Activity,
      badge: data ? num(data.traces.total) : undefined,
      tone: "muted",
    },
  ];

  const rail = (
    <div className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="flex h-9 shrink-0 items-center justify-between border-b px-3">
        <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold">
          <FlaskConical className="size-3.5 text-muted-foreground" />
          Lab
        </span>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button size="icon" variant="ghost" aria-label="Reload" className="size-6 text-muted-foreground" onClick={reload}>
              <RotateCw className={cn("size-3.5", load.state === "loading" && "animate-spin motion-reduce:animate-none")} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Reload</TooltipContent>
        </Tooltip>
      </div>
      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        <nav className="flex flex-col gap-0.5 p-2">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = section === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setSection(item.id)}
                className={cn(
                  "flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[13px] transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active ? "bg-sidebar-accent font-medium text-foreground" : "text-sidebar-foreground hover:bg-sidebar-accent/70",
                )}
              >
                <Icon className="size-3.5 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{item.label}</span>
                {item.badge && (
                  <StatusBadge tone={item.tone ?? "muted"}>
                    <span className="tabular-nums">{item.badge}</span>
                  </StatusBadge>
                )}
              </button>
            );
          })}
        </nav>

        {data && (
          <div className="border-t px-3 py-3">
            <PropList
              rows={[
                ["Pin", <span key="pin" className="font-mono text-xs">{data.master.pin.commit?.slice(0, 8) ?? "—"}</span>],
                ["Date", data.master.pin.date ?? "—"],
                ["Cards", num(data.rules.cards.total)],
                ["Items", num(data.rules.items.total)],
                ["Traces", num(data.traces.total)],
              ]}
            />
          </div>
        )}
      </ScrollArea>
    </div>
  );

  const activeTitle = navItems.find((x) => x.id === section)?.label ?? "Overview";

  const content = (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <div className="flex h-9 shrink-0 items-center justify-between border-b px-3">
        <span className="text-[13px] font-semibold">{activeTitle}</span>
        <div className="flex items-center gap-2">
          {data?.master.stale && <StatusBadge tone="warn">Master stale</StatusBadge>}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button size="icon" variant="ghost" aria-label="Reload" className="size-7 text-muted-foreground" onClick={reload}>
                <RotateCw className={cn("size-3.5", load.state === "loading" && "animate-spin motion-reduce:animate-none")} />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Reload</TooltipContent>
          </Tooltip>
        </div>
      </div>

      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {load.state === "loading" && !data && <Empty icon={Loader2} spin>Loading</Empty>}
        {load.state === "error" && <Empty icon={CloudOff}>Diagnostics unavailable</Empty>}
        {data && (
          <div className="flex flex-col gap-5 p-4">
            {section === "overview" && (
              <>
                <KpiStrip data={data} onSelect={setSection} />
                <GbenchSection gbench={data.gbench} />
                <RulesSection rules={data.rules} compact />
                <MasterSection master={data.master} compact />
                <TracesSection traces={data.traces} compact />
              </>
            )}
            {section === "master" && <MasterSection master={data.master} />}
            {section === "rules" && <RulesSection rules={data.rules} />}
            {section === "gbench" && <GbenchSection gbench={data.gbench} />}
            {section === "traces" && <TracesSection traces={data.traces} />}
          </div>
        )}
      </ScrollArea>
    </div>
  );

  return (
    <div className="h-full min-h-0">
      <ResizablePanelGroup
        orientation={wide ? "horizontal" : "vertical"}
        id={layoutId}
        key={layoutId}
        {...layout}
      >
        <ResizablePanel
          id="rail"
          panelRef={railRef}
          defaultSize={wide ? 220 : 180}
          minSize={wide ? 170 : 120}
          maxSize={wide ? 300 : "45%"}
          groupResizeBehavior="preserve-pixel-size"
          collapsible
        >
          {rail}
        </ResizablePanel>
        <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(railRef.current)} />
        <ResizablePanel id="content" minSize={wide ? 420 : 220}>
          {content}
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}

function KpiStrip({ data, onSelect }: { data: LabSummary; onSelect: (s: Section) => void }) {
  const idolroad = data.gbench.sets.find((s) => s.set === "idolroad");
  const cardPct = data.rules.cards.total ? (data.rules.cards.ok + data.rules.cards.override) / data.rules.cards.total : 0;
  const fid = data.traces.fidelity;
  const fidPct = fid.compared ? fid.within_5pct / fid.compared : null;

  return (
    <div className="grid grid-cols-2 gap-2.5 xl:grid-cols-4">
      <KpiCard
        label="Master constants"
        value={`${data.master.counts.ok}/${data.master.counts.total}`}
        sub={data.master.stale ? "Stale extract" : data.master.pin.commit?.slice(0, 8) ?? "—"}
        tone={data.master.counts.diff > 0 || data.master.stale ? "warn" : "ok"}
        onClick={() => onSelect("master")}
      />
      <KpiCard
        label="Skill cards"
        value={pct1(cardPct)}
        sub={`${num(data.rules.cards.ok)}/${num(data.rules.cards.total)} · ${data.rules.cards.partial} partial`}
        tone={data.rules.cards.available ? "ok" : "muted"}
        onClick={() => onSelect("rules")}
      />
      <KpiCard
        label="idolroad convert"
        value={idolroad?.convertible ? `${idolroad.convertible.ok}/${idolroad.problems ?? 0}` : "—"}
        sub={idolroad?.hiro?.ratio != null ? `hiro ${pct1(idolroad.hiro.ratio)}` : "Uncached"}
        tone={idolroad?.convertible && idolroad.convertible.no === 0 ? "ok" : "info"}
        onClick={() => onSelect("gbench")}
      />
      <KpiCard
        label="Trace fidelity"
        value={fidPct != null ? pct1(fidPct) : "—"}
        sub={`${fid.exact} exact · ${num(data.traces.total)} traces`}
        tone={fidPct != null && fidPct >= 0.8 ? "ok" : "info"}
        onClick={() => onSelect("traces")}
      />
    </div>
  );
}

function KpiCard({
  label,
  value,
  sub,
  tone,
  onClick,
}: {
  label: string;
  value: string;
  sub: string;
  tone: Tone;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex flex-col gap-1 rounded-lg border bg-card p-3 text-left transition-colors hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">{label}</span>
        <span
          className={cn(
            "size-2 rounded-full",
            tone === "ok"
              ? "bg-success"
              : tone === "warn"
                ? "bg-destructive"
                : tone === "info"
                  ? "bg-primary"
                  : "bg-muted-foreground/40",
          )}
        />
      </div>
      <div className="text-lg font-semibold tabular-nums">{value}</div>
      <div className="truncate text-xs text-muted-foreground tabular-nums">{sub}</div>
    </button>
  );
}

function MasterSection({ master, compact }: { master: LabMaster; compact?: boolean }) {
  const [filter, setFilter] = useState<ConstFilter>("all");
  const [query, setQuery] = useState("");

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return master.constants.filter((c) => {
      if (filter !== "all" && c.status !== filter) return false;
      if (q && !c.name.toLowerCase().includes(q) && !c.field.toLowerCase().includes(q) && !c.note.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [master.constants, filter, query]);

  const shown = compact ? rows.slice(0, 10) : rows;

  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <GitCommitHorizontal className="size-4 text-muted-foreground" />
          <h2 className="text-sm font-semibold">Master pin & constants</h2>
          <Badge className="h-5 border-transparent bg-success-soft px-1.5 text-[11px] font-medium text-success tabular-nums">
            {master.counts.ok} ok
          </Badge>
          {master.counts.known > 0 && (
            <Badge className="h-5 border-transparent bg-warning/15 px-1.5 text-[11px] font-medium text-warning tabular-nums">
              {master.counts.known} known
            </Badge>
          )}
          {master.counts.diff > 0 && (
            <Badge className="h-5 border-transparent bg-destructive-soft px-1.5 text-[11px] font-medium text-destructive tabular-nums">
              {master.counts.diff} diff
            </Badge>
          )}
        </div>
        <StatusBadge tone={!master.loaded || master.stale ? "warn" : "ok"}>
          {!master.loaded ? "Missing" : master.stale ? "Stale" : "Synced"}
        </StatusBadge>
      </div>

      {/* Pin metadata */}
      <div className="grid grid-cols-1 gap-x-6 gap-y-1.5 rounded-lg border bg-secondary/40 px-3 py-2.5 text-xs sm:grid-cols-2 lg:grid-cols-4">
        <MetaPair label="Repo" value={master.pin.repo ?? "—"} />
        <MetaPair
          label="Pin"
          value={
            master.pin.commit ? (
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="cursor-default font-mono">{master.pin.commit.slice(0, 10)}</span>
                </TooltipTrigger>
                <TooltipContent className="font-mono text-xs">{master.pin.commit}</TooltipContent>
              </Tooltip>
            ) : (
              "—"
            )
          }
        />
        <MetaPair label="Date" value={master.pin.date ?? "—"} />
        <MetaPair label="Note" value={master.pin.note ?? "—"} />
      </div>

      {!compact && (
        <div className="flex flex-wrap items-center gap-2">
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            spacing={0}
            aria-label="Constant status"
            value={filter}
            onValueChange={(v) => v && setFilter(v as ConstFilter)}
          >
            <ToggleGroupItem value="all" className={PILL_ITEM}>
              All ({master.counts.total})
            </ToggleGroupItem>
            <ToggleGroupItem value="ok" className={PILL_ITEM}>
              OK ({master.counts.ok})
            </ToggleGroupItem>
            <ToggleGroupItem value="known" className={PILL_ITEM}>
              Known ({master.counts.known})
            </ToggleGroupItem>
            <ToggleGroupItem value="diff" className={PILL_ITEM}>
              Diff ({master.counts.diff})
            </ToggleGroupItem>
          </ToggleGroup>
          <div className="relative w-full sm:w-56">
            <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              type="search"
              aria-label="Search constants"
              placeholder="Search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="h-7 pl-7 text-xs"
            />
          </div>
        </div>
      )}

      <div className="overflow-hidden rounded-lg border">
        <Table className="text-xs">
          <TableHeader className="bg-sidebar/70">
            <TableRow>
              <TableHead className="h-8 w-16 px-2.5">Status</TableHead>
              <TableHead className="h-8 px-2.5">Constant</TableHead>
              <TableHead className="h-8 w-24 px-2.5 text-right">Code</TableHead>
              <TableHead className="h-8 w-24 px-2.5 text-right">Master</TableHead>
              <TableHead className="h-8 px-2.5">Field</TableHead>
              <TableHead className="h-8 px-2.5">Note</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.length === 0 ? (
              <TableRow>
                <TableCell colSpan={6}>
                  <Empty icon={SearchX}>No constants</Empty>
                </TableCell>
              </TableRow>
            ) : (
              shown.map((c) => (
                <TableRow key={c.name} className="h-8">
                  <TableCell className="px-2.5 py-1">
                    <ConstPill status={c.status} />
                  </TableCell>
                  <TableCell className="px-2.5 py-1 font-mono text-[11px]">{c.name}</TableCell>
                  <TableCell className="px-2.5 py-1 text-right font-mono tabular-nums">{fmtVal(c.code)}</TableCell>
                  <TableCell
                    className={cn(
                      "px-2.5 py-1 text-right font-mono tabular-nums",
                      c.status === "diff" && "font-semibold text-destructive",
                      c.status === "known" && "font-semibold text-warning",
                    )}
                  >
                    {fmtVal(c.master)}
                  </TableCell>
                  <TableCell className="max-w-52 truncate px-2.5 py-1 font-mono text-[11px] text-muted-foreground">
                    {c.field}
                  </TableCell>
                  <TableCell className="max-w-52 truncate px-2.5 py-1 text-muted-foreground">
                    {c.known || c.note || "—"}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
      {compact && rows.length > shown.length && (
        <div className="text-right text-xs text-muted-foreground tabular-nums">
          {shown.length} of {rows.length} constants
        </div>
      )}
    </section>
  );
}

function MetaPair({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex min-w-0 items-center justify-between gap-2 sm:flex-col sm:items-start sm:gap-0.5">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      <span className="min-w-0 truncate font-medium text-foreground">{value}</span>
    </div>
  );
}

function RulesSection({ rules, compact }: { rules: LabRules; compact?: boolean }) {
  const [tab, setTab] = useState<PartialTab>("cards");
  const [query, setQuery] = useState("");

  const q = query.trim().toLowerCase();
  const partialCards = useMemo(
    () =>
      rules.cards.partials.filter(
        (c) => !q || c.name.toLowerCase().includes(q) || c.source_text.some((s) => s.toLowerCase().includes(q)),
      ),
    [rules.cards.partials, q],
  );
  const partialItems = useMemo(
    () =>
      rules.items.partials.filter(
        (i) => !q || i.name.toLowerCase().includes(q) || i.source_text.some((s) => s.toLowerCase().includes(q)),
      ),
    [rules.items.partials, q],
  );

  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex items-center gap-2">
        <Database className="size-4 text-muted-foreground" />
        <h2 className="text-sm font-semibold">Rule DB</h2>
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <CoverageCard
          title="Skill cards"
          total={rules.cards.total}
          ok={rules.cards.ok}
          partial={rules.cards.partial}
          override={rules.cards.override}
        />
        <CoverageCard title="P items" total={rules.items.total} ok={rules.items.ok} partial={rules.items.partial} />
      </div>

      {!compact && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <ToggleGroup
              type="single"
              variant="outline"
              size="sm"
              spacing={0}
              aria-label="Partial rules"
              value={tab}
              onValueChange={(v) => v && setTab(v as PartialTab)}
            >
              <ToggleGroupItem value="cards" className={PILL_ITEM}>
                Partial cards ({rules.cards.partial})
              </ToggleGroupItem>
              <ToggleGroupItem value="items" className={PILL_ITEM}>
                Partial items ({rules.items.partial})
              </ToggleGroupItem>
            </ToggleGroup>
            <div className="relative w-full sm:w-56">
              <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                type="search"
                aria-label="Search partials"
                placeholder="Search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="h-7 pl-7 text-xs"
              />
            </div>
          </div>

          <div className="overflow-hidden rounded-lg border">
            {tab === "cards" ? (
              partialCards.length === 0 ? (
                <Empty icon={CheckCircle2}>No partial cards</Empty>
              ) : (
                <Table className="text-xs">
                  <TableHeader className="bg-sidebar/70">
                    <TableRow>
                      <TableHead className="h-8 px-2.5">Card</TableHead>
                      <TableHead className="h-8 w-24 px-2.5">Plan</TableHead>
                      <TableHead className="h-8 px-2.5">Source text</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {partialCards.map((c) => (
                      <TableRow key={c.name} className="h-8">
                        <TableCell className="px-2.5 py-1.5 font-medium">{c.name}</TableCell>
                        <TableCell className="px-2.5 py-1.5 text-muted-foreground">{c.plan || "—"}</TableCell>
                        <TableCell className="px-2.5 py-1.5 text-muted-foreground whitespace-normal">
                          {c.source_text.join(" / ") || "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )
            ) : partialItems.length === 0 ? (
              <Empty icon={CheckCircle2}>No partial items</Empty>
            ) : (
              <Table className="text-xs">
                <TableHeader className="bg-sidebar/70">
                  <TableRow>
                    <TableHead className="h-8 w-52 px-2.5">Item</TableHead>
                    <TableHead className="h-8 px-2.5">Source text</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {partialItems.slice(0, 150).map((it) => (
                    <TableRow key={it.name} className="h-8">
                      <TableCell className="px-2.5 py-1.5 font-medium">{it.name}</TableCell>
                      <TableCell className="px-2.5 py-1.5 text-muted-foreground whitespace-normal">
                        {it.source_text.join(" / ") || "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
          {tab === "items" && partialItems.length > 150 && (
            <div className="text-right text-xs text-muted-foreground tabular-nums">
              150 of {partialItems.length} partial items
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function CoverageCard({
  title,
  total,
  ok,
  partial,
  override,
}: {
  title: string;
  total: number;
  ok: number;
  partial: number;
  override?: number;
}) {
  const ov = override ?? 0;
  const okW = total ? (ok / total) * 100 : 0;
  const ovW = total ? (ov / total) * 100 : 0;
  const partW = total ? (partial / total) * 100 : 0;

  return (
    <div className="flex flex-col gap-2 rounded-lg border bg-card p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[13px] font-semibold">{title}</span>
        <span className="text-sm font-semibold tabular-nums">{num(total)}</span>
      </div>
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-secondary">
        <div className="bg-success" style={{ width: `${okW}%` }} />
        {ov > 0 && <div className="bg-primary" style={{ width: `${ovW}%` }} />}
        {partial > 0 && <div className="bg-warning" style={{ width: `${partW}%` }} />}
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
        <span className="inline-flex items-center gap-1 text-success">
          <span className="size-1.5 rounded-full bg-success" />
          {num(ok)} ok ({pct1(total ? ok / total : 0)})
        </span>
        {override !== undefined && (
          <span className="inline-flex items-center gap-1 text-primary">
            <span className="size-1.5 rounded-full bg-primary" />
            {num(ov)} override
          </span>
        )}
        <span className="inline-flex items-center gap-1 text-warning">
          <span className="size-1.5 rounded-full bg-warning" />
          {num(partial)} partial
        </span>
      </div>
    </div>
  );
}

function GbenchSection({ gbench }: { gbench: LabGbench }) {
  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Trophy className="size-4 text-muted-foreground" />
          <h2 className="text-sm font-semibold">gakumas-bench</h2>
        </div>
        <Button size="sm" variant="ghost" className="h-7 px-2 text-xs text-muted-foreground" onClick={openEmulator}>
          Emulator
          <ArrowUpRight data-icon="inline-end" className="size-3.5" />
        </Button>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        {gbench.sets.map((s) => (
          <GbenchSetCard key={s.set} s={s} />
        ))}
      </div>
    </section>
  );
}

function GbenchSetCard({ s }: { s: SetRow }) {
  const conv = s.convertible;
  const total = s.problems ?? 0;
  const okW = total && conv ? (conv.ok / total) * 100 : 0;
  const approxW = total && conv ? (conv.approx / total) * 100 : 0;
  const noW = total && conv ? (conv.no / total) * 100 : 0;
  const solvers = Object.entries(s.solvers ?? {});

  return (
    <div className="flex flex-col gap-2.5 rounded-lg border bg-card p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate text-[13px] font-semibold">{s.title || s.set}</span>
          <span className="font-mono text-[11px] text-muted-foreground">{s.set}</span>
        </div>
        <div className="flex items-center gap-1.5">
          {s.cached && total > 0 && <span className="text-xs text-muted-foreground tabular-nums">{total}</span>}
          <StatusBadge tone={s.cached ? "ok" : "muted"}>{s.cached ? "Cached" : "Uncached"}</StatusBadge>
        </div>
      </div>

      {s.cached && conv ? (
        <>
          <div className="flex h-2 w-full overflow-hidden rounded-full bg-secondary">
            <div className="bg-success" style={{ width: `${okW}%` }} />
            <div className="bg-warning" style={{ width: `${approxW}%` }} />
            <div className="bg-destructive" style={{ width: `${noW}%` }} />
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
            <span className="inline-flex items-center gap-1 text-success">
              <span className="size-1.5 rounded-full bg-success" />
              {conv.ok} ok
            </span>
            <span className="inline-flex items-center gap-1 text-warning">
              <span className="size-1.5 rounded-full bg-warning" />
              {conv.approx} approx
            </span>
            <span className="inline-flex items-center gap-1 text-destructive">
              <span className="size-1.5 rounded-full bg-destructive" />
              {conv.no} no
            </span>
            {s.hiro?.ratio != null && (
              <span className="ml-auto text-muted-foreground">
                hiro <strong className="font-semibold text-foreground">{pct1(s.hiro.ratio)}</strong> ({s.hiro.games})
              </span>
            )}
          </div>

          {solvers.length > 0 && (
            <div className="overflow-hidden rounded border">
              <Table className="text-xs">
                <TableHeader className="bg-sidebar/70">
                  <TableRow>
                    <TableHead className="h-7 px-2">Solver</TableHead>
                    <TableHead className="h-7 px-2 text-right">Ratio</TableHead>
                    <TableHead className="h-7 px-2 text-right">Shared</TableHead>
                    <TableHead className="h-7 px-2 text-right">hiro</TableHead>
                    <TableHead className="h-7 px-2 text-right">Games</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {solvers.map(([name, sv]) => {
                    const beats =
                      sv.ratio_shared != null && sv.hiro_shared != null && sv.ratio_shared >= sv.hiro_shared;
                    return (
                      <TableRow key={name} className="h-7">
                        <TableCell className="px-2 py-0.5 font-mono text-[11px]">{name}</TableCell>
                        <TableCell className="px-2 py-0.5 text-right font-medium tabular-nums">
                          {pct1(sv.ratio)}
                        </TableCell>
                        <TableCell
                          className={cn(
                            "px-2 py-0.5 text-right tabular-nums",
                            beats ? "font-semibold text-success" : "text-foreground",
                          )}
                        >
                          {pct1(sv.ratio_shared)}
                        </TableCell>
                        <TableCell className="px-2 py-0.5 text-right text-muted-foreground tabular-nums">
                          {pct1(sv.hiro_shared)}
                        </TableCell>
                        <TableCell className="px-2 py-0.5 text-right text-muted-foreground tabular-nums">
                          {sv.games}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </>
      ) : (
        <div className="text-xs text-muted-foreground">Not cached</div>
      )}
    </div>
  );
}

function TracesSection({ traces, compact }: { traces: LabTraces; compact?: boolean }) {
  const f = traces.fidelity;
  const rows = compact ? traces.recent.slice(0, 8) : traces.recent;

  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex items-center gap-2">
        <History className="size-4 text-muted-foreground" />
        <h2 className="text-sm font-semibold">Traces & fidelity</h2>
      </div>

      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <MiniStat label="Traces" value={num(traces.total)} sub={`${num(traces.complete)} complete`} />
        <MiniStat label="Final / Pass" value={`${num(traces.passed)} / ${num(traces.with_final)}`} sub={`${traces.resumes} resumes`} />
        <MiniStat
          label="HUD = Mirror"
          value={f.compared ? `${f.exact}/${f.compared}` : "—"}
          sub={f.compared ? `${pct1(f.within_5pct / f.compared)} within 5%` : "—"}
        />
        <MiniStat
          label="Median error"
          value={f.median_rel_err != null ? pct1(f.median_rel_err) : "—"}
          sub={f.median_abs_err != null ? `±${num(f.median_abs_err)} pt` : "—"}
        />
      </div>

      <div className="overflow-hidden rounded-lg border">
        {rows.length === 0 ? (
          <Empty icon={History}>No traces</Empty>
        ) : (
          <Table className="text-xs">
            <TableHeader className="bg-sidebar/70">
              <TableRow>
                <TableHead className="h-8 px-2.5">Idol</TableHead>
                <TableHead className="h-8 w-14 px-2.5 text-right">Stage</TableHead>
                <TableHead className="h-8 w-24 px-2.5">When</TableHead>
                <TableHead className="h-8 w-24 px-2.5 text-right">Score</TableHead>
                <TableHead className="h-8 w-24 px-2.5 text-right">HUD Δ</TableHead>
                <TableHead className="h-8 w-16 px-2.5 text-right">Rank</TableHead>
                <TableHead className="h-8 w-8 px-1" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((tr) => (
                <TableRow
                  key={tr.name}
                  className="h-8 cursor-pointer hover:bg-accent/60"
                  onClick={() => openReplay(tr.name)}
                >
                  <TableCell className="px-2.5 py-1 font-medium">{tr.idol}</TableCell>
                  <TableCell className="px-2.5 py-1 text-right tabular-nums">
                    {tr.stage != null ? `S${tr.stage}` : "—"}
                  </TableCell>
                  <TableCell className="px-2.5 py-1 text-muted-foreground tabular-nums">{when(tr.started)}</TableCell>
                  <TableCell className="px-2.5 py-1 text-right font-medium tabular-nums">
                    {tr.score != null ? num(tr.score) : num(tr.last_hud)}
                  </TableCell>
                  <TableCell
                    className={cn(
                      "px-2.5 py-1 text-right tabular-nums",
                      tr.hud_diff === 0 ? "text-success" : tr.hud_diff != null ? "text-muted-foreground" : "text-muted-foreground/50",
                    )}
                  >
                    {tr.hud_diff === 0 ? "0" : tr.hud_diff != null ? (tr.hud_diff > 0 ? `+${num(tr.hud_diff)}` : `−${num(-tr.hud_diff)}`) : "—"}
                  </TableCell>
                  <TableCell className="px-2.5 py-1 text-right tabular-nums">
                    {tr.rank != null ? (
                      <span className={cn(tr.rank === 1 && "font-semibold text-success")}>#{tr.rank}</span>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell className="px-1 py-1 text-right text-muted-foreground">
                    <ArrowUpRight className="inline size-3.5" />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>
    </section>
  );
}

function MiniStat({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="flex flex-col gap-0.5 rounded-lg border bg-secondary/40 px-3 py-2">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      <span className="text-sm font-semibold tabular-nums">{value}</span>
      <span className="text-[11px] text-muted-foreground tabular-nums">{sub}</span>
    </div>
  );
}
