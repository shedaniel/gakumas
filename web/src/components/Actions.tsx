import { CircleAlert, CircleCheck, Inbox, Loader2, MousePointerClick, Play, Square } from "lucide-react";
import { StatusBadge, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import type { ActionRun, Procedure } from "@/lib/proto";
import { cn } from "@/lib/utils";

const STATE_TONE: Record<ActionRun["state"], Tone> = {
  running: "info",
  done: "ok",
  failed: "warn",
  cancelled: "muted",
};

function StepIcon({ kind }: { kind: ActionRun["steps"][number]["kind"] }) {
  if (kind === "tap") return <MousePointerClick className="size-3.5 text-primary" />;
  if (kind === "done") return <CircleCheck className="size-3.5 text-success" />;
  if (kind === "error") return <CircleAlert className="size-3.5 text-destructive" />;
  return <span className="size-3.5" />;
}

function fmtTime(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
}

/** Procedures to run on the game, and the steps of the current or last run. */
export function ActionsPanel({
  procedures,
  run,
  up,
  onRun,
  onCancel,
}: {
  procedures: Procedure[];
  run: ActionRun | null;
  up: boolean;
  onRun: (id: string) => void;
  onCancel: () => void;
}) {
  const busy = run?.state === "running";
  if (!up) {
    return (
      <div className="px-3 py-6 text-center text-[13px] text-muted-foreground">
        <Inbox className="mx-auto mb-1 size-5 opacity-60" />
        Actions service down
      </div>
    );
  }
  return (
    <div className="grid min-h-full grid-cols-[minmax(0,260px)_minmax(0,1fr)] max-md:grid-cols-1">
      <ul className="border-r py-1 max-md:border-r-0 max-md:border-b">
        {procedures.map((p) => {
          const active = busy && run?.proc === p.id;
          return (
            <li key={p.id} className="flex items-center gap-2 px-3 py-1 hover:bg-accent">
              <span className="min-w-0 flex-1 truncate text-[13px]">{p.label}</span>
              {p.hint && <span className="text-xs text-muted-foreground tabular-nums">{p.hint}</span>}
              <Button
                size="sm"
                variant={active ? "secondary" : "outline"}
                className="h-6 px-2 text-xs"
                disabled={busy}
                onClick={() => onRun(p.id)}
              >
                {active ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}
                Run
              </Button>
            </li>
          );
        })}
      </ul>
      <div className="min-w-0">
        {run ? (
          <>
            <div className="flex items-center gap-2 px-3 pt-1.5 pb-1">
              <span className="text-[13px] font-medium">{run.label}</span>
              <StatusBadge tone={STATE_TONE[run.state]}>{run.state}</StatusBadge>
              <div className="flex-1" />
              {busy && (
                <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={onCancel}>
                  <Square data-icon="inline-start" /> Cancel
                </Button>
              )}
            </div>
            <ol className="pb-1">
              {[...run.steps].reverse().map((s, i) => (
                <li
                  key={`${s.ts}-${i}`}
                  className={cn(
                    "flex items-center gap-2 px-3 py-0.5 text-[13px] even:bg-stripe",
                    s.kind === "info" && "text-muted-foreground",
                  )}
                >
                  <span className="w-16 shrink-0 text-xs text-muted-foreground tabular-nums">{fmtTime(s.ts)}</span>
                  <StepIcon kind={s.kind} />
                  <span className="min-w-0 truncate">{s.text}</span>
                </li>
              ))}
            </ol>
          </>
        ) : (
          <div className="px-3 py-6 text-center text-[13px] text-muted-foreground">No runs yet</div>
        )}
      </div>
    </div>
  );
}
