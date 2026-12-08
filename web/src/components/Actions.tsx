import {
  CircleAlert,
  CircleCheck,
  History,
  Loader2,
  MousePointerClick,
  Play,
  PlugZap,
  Square,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { Empty, StatusBadge, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { ActionRun, ProcParam, Procedure } from "@/lib/proto";
import { useStored } from "@/lib/storage";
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
  if (kind === "warn") return <TriangleAlert className="size-3.5 text-warning" />;
  if (kind === "error") return <CircleAlert className="size-3.5 text-destructive" />;
  return <span className="size-3.5" />;
}

function fmtTime(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
}

/** Choices up to this many show as segmented buttons; more use a select. */
const MAX_SEGMENTS = 6;

/** One param's control: segmented buttons, a select, or free text when it has no choices. */
function ParamControl({
  param,
  value,
  disabled,
  onChange,
}: {
  param: ProcParam;
  value: string;
  disabled: boolean;
  onChange: (v: string) => void;
}) {
  if (param.choices.length === 0) {
    return (
      <Input
        aria-label={param.label}
        className="h-6 w-24 px-2 text-xs"
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }
  if (param.choices.length > MAX_SEGMENTS) {
    return (
      <Select value={value} onValueChange={onChange} disabled={disabled}>
        <SelectTrigger size="sm" aria-label={param.label} className="min-w-16 px-2 text-xs data-[size=sm]:h-6">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {param.choices.map((c) => (
            <SelectItem key={c} value={c} className="text-xs">
              {c}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      size="sm"
      spacing={0}
      aria-label={param.label}
      value={value}
      disabled={disabled}
      onValueChange={(v) => v && onChange(v)}
    >
      {param.choices.map((c) => (
        <ToggleGroupItem
          key={c}
          value={c}
          className="h-6 min-w-6 px-1.5 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold"
        >
          {c}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

/** A stored value counts only while the param still accepts it; otherwise its default applies. */
function resolve(param: ProcParam, stored: string | undefined) {
  if (stored === undefined) return param.default;
  return param.choices.length === 0 || param.choices.includes(stored) ? stored : param.default;
}

function ProcedureRow({
  proc,
  busy,
  active,
  onRun,
}: {
  proc: Procedure;
  busy: boolean;
  active: boolean;
  onRun: (id: string, args: Record<string, string>) => void;
}) {
  const [stored, setStored] = useStored<Record<string, string>>(`actions.args.${proc.id}`, {});
  const args = Object.fromEntries(proc.params.map((prm) => [prm.name, resolve(prm, stored[prm.name])]));
  return (
    <li className="transition-colors hover:bg-accent/50">
      <div className="flex h-8 items-center gap-2 px-3">
        <span className="min-w-0 flex-1 truncate text-[13px]">{proc.label}</span>
        {proc.hint && <span className="text-xs text-muted-foreground tabular-nums">{proc.hint}</span>}
        <Button
          size="sm"
          variant={active ? "secondary" : "outline"}
          className="h-6 px-2 text-xs"
          disabled={busy}
          onClick={() => onRun(proc.id, args)}
        >
          {active ? <Loader2 data-icon="inline-start" className="animate-spin" /> : <Play data-icon="inline-start" />}
          Run
        </Button>
      </div>
      {proc.params.map((prm) => (
        <div key={prm.name} className="flex h-7 items-center gap-2 pr-3 pl-6">
          <Tooltip>
            <TooltipTrigger asChild>
              <span className="min-w-0 flex-1 cursor-default truncate text-xs text-muted-foreground capitalize">
                {prm.name}
              </span>
            </TooltipTrigger>
            <TooltipContent side="left">{prm.label}</TooltipContent>
          </Tooltip>
          <ParamControl
            param={prm}
            value={args[prm.name]}
            disabled={busy}
            onChange={(v) => setStored({ ...stored, [prm.name]: v })}
          />
        </div>
      ))}
    </li>
  );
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
  onRun: (id: string, args: Record<string, string>) => void;
  onCancel: () => void;
}) {
  const busy = run?.state === "running";
  if (!up) {
    return (
      <Empty icon={PlugZap}>Actions service down</Empty>
    );
  }
  return (
    <div className="flex h-full min-h-0 max-md:flex-col max-md:overflow-y-auto">
      <ScrollArea className="shrink-0 border-r md:w-[260px] max-md:border-r-0 max-md:border-b [&_[data-slot=scroll-area-viewport]>div]:!block">
        <ul className="py-1">
          {procedures.map((p) => (
            <ProcedureRow key={p.id} proc={p} busy={busy} active={busy && run?.proc === p.id} onRun={onRun} />
          ))}
        </ul>
      </ScrollArea>
      <div className="flex min-w-0 flex-1 flex-col md:min-h-0">
        {run ? (
          <>
            <div className="flex h-8 shrink-0 items-center gap-2 border-b px-3 max-md:sticky max-md:top-0 max-md:z-10 max-md:bg-background">
              <span className="min-w-0 truncate text-[13px] font-medium">{run.label}</span>
              <StatusBadge tone={STATE_TONE[run.state]}>{run.state}</StatusBadge>
              <span className="flex min-w-0 flex-1 gap-2 overflow-hidden">
                {Object.entries(run.args).map(([k, v]) => (
                  <span key={k} className="shrink-0 text-xs text-muted-foreground max-sm:hidden">
                    <span className="capitalize">{k}</span> <span className="text-foreground tabular-nums">{v}</span>
                  </span>
                ))}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{run.steps.length}</span>
              {busy && (
                <Button size="sm" variant="outline" className="h-6 shrink-0 px-2 text-xs" onClick={onCancel}>
                  <Square data-icon="inline-start" /> Cancel
                </Button>
              )}
            </div>
            <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
              {run.steps.length ? (
                <ol>
                  {[...run.steps].reverse().map((s, i) => (
                    <StepRow key={`${s.ts}-${i}`} step={s} />
                  ))}
                </ol>
              ) : (
                <Empty icon={Loader2} spin>Starting</Empty>
              )}
            </ScrollArea>
          </>
        ) : (
          <Empty icon={History}>No runs yet</Empty>
        )}
      </div>
    </div>
  );
}

/** One run step: one line, clipped; a click opens the full text. */
function StepRow({ step }: { step: ActionRun["steps"][number] }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="even:bg-stripe">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className={cn(
          "flex min-h-7 w-full items-start gap-2 px-3 py-1 text-left text-[13px] transition-colors hover:bg-accent/60 focus-visible:bg-accent/60 focus-visible:outline-none",
          step.kind === "info" && "text-muted-foreground",
          step.kind === "warn" && "text-warning",
        )}
      >
        <span className="w-16 shrink-0 pt-px text-xs text-muted-foreground tabular-nums">{fmtTime(step.ts)}</span>
        <span className="flex h-5 shrink-0 items-center">
          <StepIcon kind={step.kind} />
        </span>
        <span className={cn("min-w-0 flex-1", open ? "wrap-anywhere whitespace-pre-wrap" : "truncate")}>{step.text}</span>
      </button>
    </li>
  );
}
