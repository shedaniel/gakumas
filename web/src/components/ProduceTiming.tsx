import { Clock } from "lucide-react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { ProduceRunTiming } from "@/lib/produce";
import { cn } from "@/lib/utils";

const BUCKETS = [
  { key: "battle_s", label: "Battle", color: "bg-primary" },
  { key: "think_s", label: "Think", color: "bg-warning" },
  { key: "setup_s", label: "Setup", color: "bg-da" },
  { key: "wait_s", label: "Wait", color: "bg-muted-foreground/50" },
  { key: "scene_s", label: "Scene", color: "bg-success" },
  { key: "mem_s", label: "Mem", color: "bg-rarity-legend" },
] as const;

export function formatMinutes(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0.0m";
  return `${(seconds / 60).toFixed(1)}m`;
}

export function formatDurationHm(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0m";
  const totalMin = Math.round(seconds / 60);
  const hours = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  return hours > 0 ? `${hours}h ${String(mins).padStart(2, "0")}m` : `${mins}m`;
}

/** Compact 6-phase campaign timing strip (`Battle / Think / Setup / Wait / Scene / Mem`). */
export function ProduceTiming({ timing }: { timing: ProduceRunTiming | null | undefined }) {
  if (!timing || (timing.active_s <= 0 && timing.irl_s <= 0)) return null;

  const totalBucket = BUCKETS.reduce((sum, b) => sum + Math.max(0, timing[b.key]), 0);
  const denom = totalBucket > 0 ? totalBucket : Math.max(1, timing.active_s);
  const segLabel = timing.segments === 1 ? "1 seg" : `${timing.segments} segs`;

  return (
    <section aria-label="Campaign timing" className="space-y-1.5 border-b px-3 py-2.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
          <Clock className="size-3.5 shrink-0 text-muted-foreground" />
          Timing
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground tabular-nums">
          <span>
            Active <strong className="font-semibold text-foreground">{formatMinutes(timing.active_s)}</strong>
          </span>
          <span>
            IRL <strong className="font-semibold text-foreground">{formatDurationHm(timing.irl_s)}</strong>
          </span>
          <span>{Math.round(timing.active_pct)}%</span>
          <span>{segLabel}</span>
        </div>
      </div>

      <div className="flex h-2 w-full overflow-hidden rounded-full bg-secondary">
        {BUCKETS.map((bucket) => {
          const secs = Math.max(0, timing[bucket.key]);
          if (secs <= 0) return null;
          const pct = (secs / denom) * 100;
          return (
            <Tooltip key={bucket.key}>
              <TooltipTrigger asChild>
                <div
                  className={cn(
                    "h-full transition-[width] duration-150 ease-out motion-reduce:transition-none",
                    bucket.color,
                  )}
                  style={{ width: `${pct}%` }}
                />
              </TooltipTrigger>
              <TooltipContent className="tabular-nums">
                {bucket.label} · {formatMinutes(secs)} ({pct.toFixed(1)}%)
              </TooltipContent>
            </Tooltip>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] tabular-nums">
        {BUCKETS.map((bucket) => {
          const secs = Math.max(0, timing[bucket.key]);
          return (
            <span
              key={bucket.key}
              className={cn(
                "inline-flex items-center gap-1",
                secs > 0 ? "text-foreground" : "text-muted-foreground/60",
              )}
            >
              <span className={cn("size-2 shrink-0 rounded-full", bucket.color)} />
              <span className="text-muted-foreground">{bucket.label}</span>
              <span>{formatMinutes(secs)}</span>
            </span>
          );
        })}
      </div>
    </section>
  );
}
