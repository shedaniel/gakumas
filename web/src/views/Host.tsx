import {
  AlertTriangle,
  CloudOff,
  Cpu,
  FileText,
  HardDrive,
  Loader2,
  MemoryStick,
  RotateCw,
  Search,
  SearchX,
  Server,
  ShieldAlert,
  Smartphone,
  Terminal,
  X,
  Zap,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { usePanelRef, type PanelImperativeHandle } from "react-resizable-panels";
import { Empty, PropList, StatusBadge, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  HOST_UNITS,
  useHostStatus,
  type HostAdb,
  type HostDisk,
  type HostRam,
  type HostRuntime,
  type HostUnit,
  type HostUnitName,
} from "@/lib/host";
import { useStored, useStoredLayout } from "@/lib/storage";
import { useMedia } from "@/lib/useMedia";
import { cn } from "@/lib/utils";
import type { ViewProps } from "./index";

type LogLevel = "error" | "warn" | "info";
type LevelFilter = "all" | "warn" | "error";

const PILL_ITEM = "h-6 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold";
const LINE_CHOICES = [80, 200, 500] as const;

const dateFmt = new Intl.DateTimeFormat("ja-JP", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

function toggle(panel: PanelImperativeHandle | null) {
  if (!panel) return;
  if (panel.isCollapsed()) panel.expand();
  else panel.collapse();
}

function fmtBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KiB", "MiB", "GiB", "TiB"];
  let val = bytes / 1024;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val >= 100 ? Math.round(val) : val.toFixed(1)} ${units[idx]}`;
}

function fmtUptime(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const s = Math.max(0, Math.floor(seconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s % 60}s`;
  return `${s}s`;
}

function fmtMtime(ts: number | null | undefined): string {
  return ts ? dateFmt.format(new Date(ts * 1000)) : "—";
}

function unitTone(state: string): Tone {
  if (state === "active") return "ok";
  if (state === "failed") return "warn";
  if (state === "activating" || state === "reloading") return "info";
  return "muted";
}

function classifyLogLine(line: string): LogLevel {
  if (/\b(ERROR|CRITICAL|FATAL|EXCEPTION)\b|Traceback \(most recent call last\)/i.test(line)) {
    return "error";
  }
  if (/\b(WARNING|WARN)\b/i.test(line)) {
    return "warn";
  }
  return "info";
}

function splitJournalLine(line: string): { ts: string | null; rest: string } {
  // journalctl -o short-iso starts with e.g. "2026-12-10T22:21:40+09:00 "
  const m = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:?\d{2}|Z))\s+(.*)$/.exec(line);
  if (!m) return { ts: null, rest: line };
  return { ts: m[1].slice(11, 19), rest: m[2] };
}

function isHostUnit(u: string): u is HostUnitName {
  return (HOST_UNITS as readonly string[]).includes(u);
}

/**
 * Host (`#/host`): read-only systemd user unit status, disk (`statvfs`) & RAM gauges,
 * runtime / Rust `gk_py` card, and allowlisted `journalctl --user` log viewer.
 */
export function HostPage({ gw }: ViewProps) {
  const [storedUnit, setStoredUnit] = useStored<string>("host.unit", "gk-actions");
  const selectedUnit: HostUnitName = isHostUnit(storedUnit) ? storedUnit : "gk-actions";
  const [lines, setLines] = useStored<number>("host.lines", 80);
  const [autoPoll, setAutoPoll] = useStored<boolean>("host.autoPoll", true);
  const [tick, setTick] = useState(0);
  const [query, setQuery] = useState("");
  const [levelFilter, setLevelFilter] = useState<LevelFilter>("all");

  const reload = () => setTick((t) => t + 1);
  const { data, loading, error } = useHostStatus(selectedUnit, lines, tick, autoPoll);

  const wide = useMedia("(min-width: 1024px)");
  const layoutId = wide ? "host.main" : "host.main.narrow";
  const layout = useStoredLayout(layoutId);
  const railRef = usePanelRef();

  const units = data?.systemd.units ?? [];
  const activeUnit = units.find((u) => u.unit === selectedUnit) ?? null;

  const rawLines = data?.logs?.lines ?? [];
  const filteredLines = useMemo(() => {
    const q = query.trim().toLowerCase();
    return rawLines
      .map((line, index) => ({ line, index, level: classifyLogLine(line) }))
      .filter((item) => {
        if (levelFilter === "error" && item.level !== "error") return false;
        if (levelFilter === "warn" && item.level === "info") return false;
        if (q && !item.line.toLowerCase().includes(q)) return false;
        return true;
      });
  }, [rawLines, query, levelFilter]);

  const queueLen = gw.connected ? gw.queue.length : (data?.runtime.queue_len ?? 0);

  const rail = (
    <div className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="flex h-9 shrink-0 items-center justify-between border-b px-3">
        <span className="inline-flex min-w-0 items-center gap-1.5 text-[13px] font-semibold">
          <Server className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate">Host</span>
          {data?.hostname && (
            <span className="truncate font-mono text-[11px] font-normal text-muted-foreground">{data.hostname}</span>
          )}
        </span>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              size="icon"
              variant="ghost"
              aria-label="Reload"
              className="size-6 text-muted-foreground"
              onClick={reload}
            >
              <RotateCw className={cn("size-3.5", loading && "animate-spin motion-reduce:animate-none")} />
            </Button>
          </TooltipTrigger>
          <TooltipContent>Reload</TooltipContent>
        </Tooltip>
      </div>

      <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
        {!data && loading && <Empty icon={Loader2} spin>Loading</Empty>}
        {!data && error && <Empty icon={CloudOff}>Host status unavailable</Empty>}
        {data && (
          <div className="flex flex-col divide-y">
            {/* Systemd user units */}
            <section className="p-2">
              <div className="flex items-center justify-between px-1.5 pb-1.5">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  Services
                </span>
                {!data.systemd.available && <StatusBadge tone="warn">No systemd</StatusBadge>}
              </div>
              <div className="flex flex-col gap-0.5">
                {units.map((u) => (
                  <UnitRow
                    key={u.unit}
                    unit={u}
                    selected={u.unit === selectedUnit}
                    onSelect={() => setStoredUnit(u.unit)}
                  />
                ))}
              </div>
              {data.restart_note && (
                <div className="mt-2 flex items-start gap-1.5 rounded-md border bg-background/60 px-2 py-1.5 text-[11px] text-muted-foreground">
                  <ShieldAlert className="mt-0.5 size-3.5 shrink-0 text-warning" />
                  <span className="leading-snug">{data.restart_note}</span>
                </div>
              )}
            </section>

            {/* Android ADB device health (shown only when gamehost runs on ADB) */}
            {data.adb && (
              <section className="flex flex-col gap-2 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                    <Smartphone className="size-3.5" />
                    Android ADB Device
                  </span>
                  <StatusBadge tone={data.adb.alive ? "ok" : "warn"}>
                    {data.adb.alive ? "online" : "offline"}
                  </StatusBadge>
                </div>
                <AdbCard adb={data.adb} />
              </section>
            )}

            {/* Disk & RAM */}
            <section className="flex flex-col gap-2.5 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <HardDrive className="size-3.5" />
                Storage &amp; RAM
              </div>
              <div className="flex flex-col gap-2">
                {data.disks.map((d) => (
                  <DiskBar key={d.name} disk={d} />
                ))}
                <RamBar ram={data.ram} />
              </div>
            </section>

            {/* Runtime & Rust engine */}
            <section className="flex flex-col gap-2 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <Cpu className="size-3.5" />
                Runtime
              </div>
              <RuntimeCard runtime={data.runtime} queueLen={queueLen} />
            </section>
          </div>
        )}
      </ScrollArea>
    </div>
  );

  const content = (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <Terminal className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="font-mono text-[13px] font-semibold">{selectedUnit}</span>
        {activeUnit && <StatusBadge tone={unitTone(activeUnit.active_state)}>{activeUnit.active_state}</StatusBadge>}
        <span className="hidden text-xs tabular-nums text-muted-foreground sm:inline">
          {query || levelFilter !== "all" ? `${filteredLines.length}/${rawLines.length}` : `${rawLines.length}`}
        </span>

        <div className="ml-auto flex items-center gap-2">
          <div className="relative w-36 sm:w-48">
            <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter"
              aria-label="Filter logs"
              className="h-7 pr-6 pl-7 text-xs"
            />
            {query && (
              <button
                type="button"
                aria-label="Clear filter"
                onClick={() => setQuery("")}
                className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            )}
          </div>

          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            spacing={0}
            aria-label="Log level"
            value={levelFilter}
            onValueChange={(v) => v && setLevelFilter(v as LevelFilter)}
            className="hidden md:inline-flex"
          >
            <ToggleGroupItem value="all" className={PILL_ITEM}>
              All
            </ToggleGroupItem>
            <ToggleGroupItem value="warn" className={PILL_ITEM}>
              Warn+
            </ToggleGroupItem>
            <ToggleGroupItem value="error" className={PILL_ITEM}>
              Error
            </ToggleGroupItem>
          </ToggleGroup>

          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            spacing={0}
            aria-label="Line count"
            value={String(lines)}
            onValueChange={(v) => v && setLines(Number(v))}
            className="hidden xl:inline-flex"
          >
            {LINE_CHOICES.map((n) => (
              <ToggleGroupItem key={n} value={String(n)} className={cn(PILL_ITEM, "tabular-nums")}>
                {n}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>

          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <Switch
              id="host-autopoll"
              checked={autoPoll}
              onCheckedChange={setAutoPoll}
              aria-label="Auto-poll"
            />
            <span className="hidden sm:inline">Live</span>
          </label>

          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                size="icon"
                variant="ghost"
                aria-label="Refresh logs"
                className="size-7 text-muted-foreground"
                onClick={reload}
              >
                <RotateCw className={cn("size-3.5", loading && "animate-spin motion-reduce:animate-none")} />
              </Button>
            </TooltipTrigger>
            <TooltipContent>Refresh</TooltipContent>
          </Tooltip>
        </div>
      </div>

      <ScrollArea className="min-h-0 flex-1">
        {!data && loading && <Empty icon={Loader2} spin>Loading</Empty>}
        {!data && error && <Empty icon={CloudOff}>{error}</Empty>}
        {data?.logs?.error && <Empty icon={AlertTriangle}>{data.logs.error}</Empty>}
        {data && !data.logs?.error && rawLines.length === 0 && <Empty icon={FileText}>No log entries</Empty>}
        {data && !data.logs?.error && rawLines.length > 0 && filteredLines.length === 0 && (
          <Empty icon={SearchX}>No matches</Empty>
        )}
        {data && !data.logs?.error && filteredLines.length > 0 && (
          <div className="divide-y divide-border/40 font-mono text-xs leading-5">
            {filteredLines.map(({ line, index, level }) => {
              const { ts, rest } = splitJournalLine(line);
              return (
                <div
                  key={index}
                  className={cn(
                    "flex gap-2.5 px-3 py-0.5 hover:bg-accent/40",
                    level === "error" && "bg-destructive-soft/70 text-destructive",
                    level === "warn" && "bg-warning/10 text-warning",
                  )}
                >
                  {ts && (
                    <span
                      className={cn(
                        "shrink-0 select-none tabular-nums",
                        level === "info" ? "text-muted-foreground" : "opacity-80",
                      )}
                    >
                      {ts}
                    </span>
                  )}
                  <span className="min-w-0 break-all whitespace-pre-wrap">{rest}</span>
                </div>
              );
            })}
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
          defaultSize={wide ? 320 : 260}
          minSize={wide ? 260 : 160}
          maxSize={wide ? 460 : "55%"}
          groupResizeBehavior="preserve-pixel-size"
          collapsible
        >
          {rail}
        </ResizablePanel>
        <ResizableHandle disableDoubleClick onDoubleClick={() => toggle(railRef.current)} />
        <ResizablePanel id="content" minSize={wide ? 380 : 200}>
          {content}
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}

function UnitRow({
  unit,
  selected,
  onSelect,
}: {
  unit: HostUnit;
  selected: boolean;
  onSelect: () => void;
}) {
  const tone = unitTone(unit.active_state);
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        "flex w-full flex-col gap-0.5 rounded-md px-2 py-1.5 text-left transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring",
        selected ? "bg-sidebar-accent text-foreground" : "text-sidebar-foreground hover:bg-sidebar-accent/70",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex min-w-0 items-center gap-1.5">
          <span className={cn("truncate font-mono text-xs", selected && "font-semibold")}>{unit.unit}</span>
          {unit.restart_safety === "kills_game" && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="inline-flex text-warning">
                  <AlertTriangle className="size-3" />
                </span>
              </TooltipTrigger>
              <TooltipContent>Restarting kills game</TooltipContent>
            </Tooltip>
          )}
        </span>
        <StatusBadge tone={tone}>{unit.active_state}</StatusBadge>
      </div>
      <div className="flex items-center gap-2.5 text-[11px] tabular-nums text-muted-foreground">
        <span>{unit.pid ? `PID ${unit.pid}` : unit.sub_state || "—"}</span>
        <span>{fmtBytes(unit.memory_bytes)}</span>
        <span className="ml-auto">{unit.uptime_s != null ? fmtUptime(unit.uptime_s) : "—"}</span>
      </div>
    </button>
  );
}

function GaugeRow({
  label,
  title,
  usedPct,
  detail,
  warn,
  elevated,
}: {
  label: string;
  title?: string;
  usedPct: number;
  detail: string;
  warn?: boolean;
  elevated?: boolean;
}) {
  const clamped = Math.max(0, Math.min(100, usedPct));
  const fillClass = warn ? "bg-destructive" : elevated ? "bg-warning" : "bg-primary";
  return (
    <div className="flex flex-col gap-1" title={title}>
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 font-medium">
          <span className="font-mono">{label}</span>
          {warn && <StatusBadge tone="warn">{Math.round(clamped)}%</StatusBadge>}
        </span>
        <span className="truncate text-[11px] tabular-nums text-muted-foreground">{detail}</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-secondary">
        <div className={cn("h-full rounded-full", fillClass)} style={{ width: `${clamped}%` }} />
      </div>
    </div>
  );
}

function DiskBar({ disk }: { disk: HostDisk }) {
  if (!disk.ok) {
    return (
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span className="font-mono">{disk.label}</span>
        <span>unavailable</span>
      </div>
    );
  }
  const detail = `${fmtBytes(disk.used_bytes)} / ${fmtBytes(disk.total_bytes)} (${disk.used_pct.toFixed(1)}%)`;
  return (
    <GaugeRow
      label={disk.label}
      title={disk.path}
      usedPct={disk.used_pct}
      detail={detail}
      warn={disk.warn}
      elevated={!disk.warn && disk.used_pct >= disk.warn_pct - 10}
    />
  );
}

function RamBar({ ram }: { ram: HostRam }) {
  if (!ram.ok) {
    return (
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1">
          <MemoryStick className="size-3" />
          RAM
        </span>
        <span>unavailable</span>
      </div>
    );
  }
  const detail = `${fmtBytes(ram.used_bytes)} / ${fmtBytes(ram.total_bytes)} (${ram.used_pct.toFixed(1)}%)`;
  return (
    <GaugeRow
      label="RAM"
      title={`Available: ${fmtBytes(ram.available_bytes)}`}
      usedPct={ram.used_pct}
      detail={detail}
      warn={ram.used_pct >= 90}
      elevated={ram.used_pct >= 75 && ram.used_pct < 90}
    />
  );
}

function fmtDim(size: [number, number] | null | undefined): string | null {
  return size ? `${size[0]}×${size[1]}` : null;
}

function AdbCard({ adb }: { adb: HostAdb }) {
  const deviceLabel = [adb.model, adb.android_version ? `Android ${adb.android_version}` : null]
    .filter(Boolean)
    .join(" · ");

  const srcSize =
    fmtDim(adb.override_size) ??
    (adb.viewport_rect ? `${adb.viewport_rect.w}×${adb.viewport_rect.h}` : null) ??
    fmtDim(adb.physical_size);
  const dstSize = fmtDim(adb.video_size);
  const viewportText =
    srcSize && dstSize ? `${srcSize} → ${dstSize}` : (srcSize ?? dstSize ?? "—");
  const viewportTitle = [
    adb.physical_size ? `Physical: ${adb.physical_size[0]}×${adb.physical_size[1]}` : null,
    adb.override_size ? `Override: ${adb.override_size[0]}×${adb.override_size[1]}` : null,
    adb.cutout_top != null ? `Cutout top: ${adb.cutout_top}px` : null,
  ]
    .filter(Boolean)
    .join(" · ");

  const batteryTone: Tone =
    adb.battery_level == null ? "muted" : adb.battery_level <= 20 ? "warn" : "ok";
  const tempTone: Tone =
    adb.temperature_c == null ? "muted" : adb.temperature_c >= 42 ? "warn" : "ok";

  const pktText =
    adb.video_packets != null || adb.decoded_frames != null
      ? `${adb.video_packets?.toLocaleString() ?? "—"} / ${adb.decoded_frames?.toLocaleString() ?? "—"}`
      : "—";

  return (
    <PropList
      rows={[
        [
          "Device",
          <span key="dev" className="font-mono text-xs" title={adb.serial ?? undefined}>
            {deviceLabel || adb.serial || "—"}
          </span>,
        ],
        ...(adb.serial && deviceLabel
          ? [
              [
                "Serial",
                <span key="ser" className="font-mono text-xs text-muted-foreground">
                  {adb.serial}
                </span>,
              ] as [string, ReactNode],
            ]
          : []),
        [
          "Battery",
          adb.battery_level != null ? (
            <span key="bat" className="inline-flex items-center gap-1.5 tabular-nums">
              <span className={cn("font-mono text-xs", batteryTone === "warn" && "text-warning")}>
                {adb.battery_level}%
              </span>
              {adb.charging && (
                <StatusBadge tone="ok">
                  <Zap className="size-2.5" />
                  charging
                </StatusBadge>
              )}
            </span>
          ) : (
            "—"
          ),
        ],
        [
          "Temp",
          adb.temperature_c != null ? (
            <span
              key="tmp"
              className={cn("font-mono text-xs tabular-nums", tempTone === "warn" && "text-warning")}
            >
              {adb.temperature_c.toFixed(1)} °C
            </span>
          ) : (
            "—"
          ),
        ],
        [
          "Viewport",
          <span key="vp" className="font-mono text-xs tabular-nums" title={viewportTitle || undefined}>
            {viewportText}
          </span>,
        ],
        [
          "Audio",
          <span key="aud" className="font-mono text-xs">
            {adb.audio_source || "—"}
          </span>,
        ],
        [
          "Pkts / frames",
          <span key="pkts" className="font-mono text-xs tabular-nums">
            {pktText}
          </span>,
        ],
      ]}
    />
  );
}

function RuntimeCard({ runtime, queueLen }: { runtime: HostRuntime; queueLen: number }) {
  const rust = runtime.rust;
  const git = runtime.git;
  const gitLabel = git.branch && git.commit ? `${git.branch}@${git.commit}` : (git.commit ?? "—");
  const soName = rust.so_path ? rust.so_path.split("/").pop() : null;

  return (
    <PropList
      rows={[
        [
          "gk_py",
          rust.loaded ? (
            <Tooltip key="rust">
              <TooltipTrigger asChild>
                <span className="inline-flex items-center gap-1.5">
                  <StatusBadge tone="ok">{rust.version ? `v${rust.version}` : "loaded"}</StatusBadge>
                </span>
              </TooltipTrigger>
              <TooltipContent className="font-mono text-xs">{rust.so_path ?? "gk_py"}</TooltipContent>
            </Tooltip>
          ) : (
            <StatusBadge key="rust" tone="warn">
              missing
            </StatusBadge>
          ),
        ],
        [
          "Extension",
          <span key="so" className="font-mono text-xs" title={rust.so_path ?? undefined}>
            {soName ? `${soName} · ${fmtMtime(rust.so_mtime)}` : "—"}
          </span>,
        ],
        [
          "Git",
          <span key="git" className="font-mono text-xs">
            {gitLabel}
          </span>,
        ],
        [
          "Python",
          <span key="py" className="font-mono text-xs">
            {runtime.python || "—"}
          </span>,
        ],
        ["Action queue", String(queueLen)],
      ]}
    />
  );
}
