import {
  CircleAlert,
  CircleCheck,
  History,
  Loader2,
  MousePointerClick,
  Play,
  PlugZap,
  RotateCcw,
  SlidersHorizontal,
  Square,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Empty, StatusBadge, type Tone } from "@/components/common";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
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
/** Radix selects and toggles cannot hold "", so a blank choice travels under this value. */
const BLANK = "∅";
const enc = (v: string) => (v === "" ? BLANK : v);
const dec = (v: string) => (v === BLANK ? "" : v);
/** A blank value as shown: the param's help says what blank means. */
const shown = (v: string) => v || "—";
const paramTitle = (name: string) => name.replace(/_/g, " ");

const splitList = (v: string) =>
  v
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/** The values a param offers: its fixed choices, else the server's suggestions. */
function listed(param: ProcParam) {
  return param.choices.length ? param.choices : param.options;
}

/**
 * The value the dialog opens with: the one last run with while the param still offers it, else the default,
 * else the first suggestion (a default the data does not list, such as an idol never scouted).
 */
function resolve(param: ProcParam, stored: string | undefined) {
  const list = listed(param);
  if (param.many) {
    const keep = (v: string) => splitList(v).filter((x) => !list.length || list.includes(x));
    return keep(stored ?? param.default).join(",");
  }
  const ok = (v: string) => !list.length || list.includes(v);
  if (stored !== undefined && ok(stored)) return stored;
  if (ok(param.default)) return param.default;
  return list[0] ?? param.default;
}

/** An on/off param: its only choices are 1 and 0. It shows as a switch. */
const isFlag = (p: ProcParam) => p.choices.length === 2 && p.choices.includes("1") && p.choices.includes("0");

function resolveAll(proc: Procedure, stored: Record<string, string>) {
  return Object.fromEntries(proc.params.map((prm) => [prm.name, resolve(prm, stored[prm.name])]));
}

/** One param's control: chips (a list), segmented buttons, a select, or free text when nothing is listed. */
function ParamControl({
  param,
  id,
  value,
  onChange,
}: {
  param: ProcParam;
  id: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const list = listed(param);
  if (param.many && list.length) {
    const picked = splitList(value);
    return (
      <ToggleGroup
        id={id}
        type="multiple"
        variant="outline"
        size="sm"
        spacing={1}
        aria-label={param.name}
        className="w-full flex-wrap justify-start"
        value={picked}
        onValueChange={(v) => onChange(list.filter((x) => v.includes(x)).join(","))}
      >
        {list.map((c) => (
          <ToggleGroupItem
            key={c}
            value={c}
            className="h-7 rounded-md px-2 text-xs data-[state=on]:border-primary/50 data-[state=on]:bg-primary-soft data-[state=on]:text-primary"
          >
            {c}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    );
  }
  if (list.length === 0) {
    return <Input id={id} className="h-8 text-[13px]" value={value} onChange={(e) => onChange(e.target.value)} />;
  }
  if (list.length > MAX_SEGMENTS || !param.choices.length) {
    return (
      <Select value={enc(value)} onValueChange={(v) => onChange(dec(v))}>
        <SelectTrigger id={id} className="h-8 w-full text-[13px]">
          <SelectValue />
        </SelectTrigger>
        <SelectContent className="max-h-72">
          {list.map((c) => (
            <SelectItem key={c} value={enc(c)} className={cn("text-[13px]", !c && "text-muted-foreground")}>
              {shown(c)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }
  return (
    <ToggleGroup
      id={id}
      type="single"
      variant="outline"
      size="sm"
      spacing={0}
      aria-label={param.name}
      className="justify-start"
      value={enc(value)}
      onValueChange={(v) => v && onChange(dec(v))}
    >
      {list.map((c) => (
        <ToggleGroupItem
          key={c}
          value={enc(c)}
          className="h-7 min-w-9 px-2 text-xs data-[state=on]:bg-accent data-[state=on]:font-semibold"
        >
          {shown(c)}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

/**
 * A procedure's params, opening with the values it last ran with in this browser (`gk.actions.args.<id>`),
 * else the defaults. Run remembers what it sends.
 */
function RunForm({
  proc,
  busy,
  onRun,
}: {
  proc: Procedure;
  busy: boolean;
  onRun: (id: string, args: Record<string, string>) => void;
}) {
  const [stored, setStored] = useStored<Record<string, string>>(`actions.args.${proc.id}`, {});
  const [args, setArgs] = useState(() => resolveAll(proc, stored));
  const defaults = resolveAll(proc, {});
  const isDefault = proc.params.every((p) => args[p.name] === defaults[p.name]);
  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy) return;
        setStored(args);
        onRun(proc.id, args);
      }}
    >
      <DialogHeader className="gap-1 px-4 pt-4 pr-10 pb-3">
        <DialogTitle className="text-[15px]">{proc.label}</DialogTitle>
        <DialogDescription className="font-mono text-xs">{proc.id}</DialogDescription>
      </DialogHeader>
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto border-t px-4 py-4">
        {proc.params.map((prm) => {
          const id = `param-${proc.id}-${prm.name}`;
          if (isFlag(prm)) {
            return (
              <div key={prm.name} className="grid gap-1">
                <div className="flex items-center justify-between gap-3">
                  <Label htmlFor={id} className="text-[13px] capitalize">
                    {paramTitle(prm.name)}
                  </Label>
                  <Switch
                    id={id}
                    checked={args[prm.name] === "1"}
                    onCheckedChange={(on) => setArgs({ ...args, [prm.name]: on ? "1" : "0" })}
                  />
                </div>
                <p className="text-xs text-muted-foreground">{prm.label}</p>
              </div>
            );
          }
          return (
            <div key={prm.name} className="grid gap-1.5">
              <Label htmlFor={id} className="text-[13px] capitalize">
                {paramTitle(prm.name)}
              </Label>
              <ParamControl
                param={prm}
                id={id}
                value={args[prm.name]}
                onChange={(v) => setArgs({ ...args, [prm.name]: v })}
              />
              <p className="text-xs text-muted-foreground">{prm.label}</p>
            </div>
          );
        })}
      </div>
      <DialogFooter className="m-0 flex-row items-center gap-2 p-3 sm:justify-start">
        <Button type="button" variant="ghost" size="sm" disabled={isDefault} onClick={() => setArgs(defaults)}>
          <RotateCcw data-icon="inline-start" /> Defaults
        </Button>
        <span className="flex-1" />
        <DialogClose asChild>
          <Button type="button" variant="outline" size="sm">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" size="sm" disabled={busy} autoFocus>
          <Play data-icon="inline-start" /> Run
        </Button>
      </DialogFooter>
    </form>
  );
}

/** One procedure: Run starts it, or opens its params first when it has any. The running one offers Stop. */
function ProcedureRow({
  proc,
  busy,
  active,
  onStart,
  onCancel,
}: {
  proc: Procedure;
  busy: boolean;
  active: boolean;
  onStart: (p: Procedure) => void;
  onCancel: () => void;
}) {
  const asks = proc.params.length > 0;
  return (
    <li className={cn("flex h-8 items-center gap-2 px-3 transition-colors hover:bg-accent/50", active && "bg-primary-soft")}>
      {active && <Loader2 className="size-3.5 shrink-0 animate-spin text-primary motion-reduce:animate-none" />}
      <span className={cn("min-w-0 flex-1 truncate text-[13px]", active && "font-medium text-primary")}>{proc.label}</span>
      {proc.hint && <span className="text-xs text-muted-foreground tabular-nums">{proc.hint}</span>}
      {active ? (
        <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={onCancel}>
          <Square data-icon="inline-start" /> Stop
        </Button>
      ) : (
        <Button
          size="sm"
          variant="outline"
          className="h-6 px-2 text-xs"
          disabled={busy}
          aria-haspopup={asks ? "dialog" : undefined}
          onClick={() => onStart(proc)}
        >
          {asks ? <SlidersHorizontal data-icon="inline-start" /> : <Play data-icon="inline-start" />}
          {asks ? "Run…" : "Run"}
        </Button>
      )}
    </li>
  );
}

/** Seconds since `since` (epoch s), ticking while `live`. */
function useElapsed(since: number, live: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!live) return;
    setNow(Date.now() / 1000);
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [live]);
  return Math.max(0, now - since);
}

function fmtElapsed(s: number) {
  const m = Math.floor(s / 60);
  const h = Math.floor(m / 60);
  const ss = String(Math.floor(s % 60)).padStart(2, "0");
  return h ? `${h}:${String(m % 60).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/** The current or last run: name, state, the args it used, elapsed time and latest step while running, Cancel. */
function RunHeader({ run, onCancel }: { run: ActionRun; onCancel: () => void }) {
  const busy = run.state === "running";
  const last = run.steps.at(-1);
  const elapsed = useElapsed(run.started, busy);
  return (
    <div className="flex shrink-0 flex-col border-b max-md:sticky max-md:top-0 max-md:z-10 max-md:bg-background">
      <div className="flex h-8 items-center gap-2 px-3">
        {busy && <Loader2 className="size-3.5 shrink-0 animate-spin text-primary motion-reduce:animate-none" />}
        <span className="min-w-0 truncate text-[13px] font-medium">{run.label}</span>
        <StatusBadge tone={STATE_TONE[run.state]}>{run.state}</StatusBadge>
        <span className="flex min-w-0 flex-1 gap-2 overflow-hidden">
          {Object.entries(run.args).map(([k, v]) => (
            <span key={k} className="shrink-0 text-xs text-muted-foreground max-sm:hidden">
              <span className="capitalize">{paramTitle(k)}</span>{" "}
              <span className="text-foreground tabular-nums">{shown(v)}</span>
            </span>
          ))}
        </span>
        {busy && <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{fmtElapsed(elapsed)}</span>}
        <Tooltip>
          <TooltipTrigger asChild>
            <span className="shrink-0 cursor-default text-xs text-muted-foreground tabular-nums">{run.steps.length}</span>
          </TooltipTrigger>
          <TooltipContent>Steps</TooltipContent>
        </Tooltip>
        {busy && (
          <Button size="sm" variant="outline" className="h-6 shrink-0 px-2 text-xs" onClick={onCancel}>
            <Square data-icon="inline-start" /> Cancel
          </Button>
        )}
      </div>
      {busy && last && (
        <div className="flex h-6 items-center gap-2 px-3 text-xs text-muted-foreground">
          <span className="flex size-3.5 shrink-0 items-center">
            <StepIcon kind={last.kind} />
          </span>
          <span className="min-w-0 flex-1 truncate">{last.text}</span>
        </div>
      )}
    </div>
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
  const [asking, setAsking] = useState<Procedure | null>(null);
  const [open, setOpen] = useState(false);
  // The catalogue is resent as hints change and after runs: follow it so the dialog lists the latest options.
  const current = asking && (procedures.find((p) => p.id === asking.id) ?? asking);
  if (!up) {
    return <Empty icon={PlugZap}>Actions service down</Empty>;
  }
  const start = (p: Procedure) => {
    if (p.params.length) {
      setAsking(p);
      setOpen(true);
    } else {
      onRun(p.id, {});
    }
  };
  return (
    <div className="flex h-full min-h-0 max-md:flex-col max-md:overflow-y-auto">
      <ScrollArea className="shrink-0 border-r md:w-[260px] max-md:border-r-0 max-md:border-b [&_[data-slot=scroll-area-viewport]>div]:!block">
        <ul className="py-1">
          {procedures.map((p) => (
            <ProcedureRow
              key={p.id}
              proc={p}
              busy={busy}
              active={busy && run?.proc === p.id}
              onStart={start}
              onCancel={onCancel}
            />
          ))}
        </ul>
      </ScrollArea>
      <div className="flex min-w-0 flex-1 flex-col md:min-h-0">
        {run ? (
          <>
            <RunHeader run={run} onCancel={onCancel} />
            <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
              {run.steps.length ? (
                <ol>
                  {[...run.steps].reverse().map((s, i) => (
                    <StepRow key={`${s.ts}-${i}`} step={s} />
                  ))}
                </ol>
              ) : (
                <Empty icon={Loader2} spin>
                  Starting
                </Empty>
              )}
            </ScrollArea>
          </>
        ) : (
          <Empty icon={History}>No runs yet</Empty>
        )}
      </div>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[min(88dvh,760px)] flex-col gap-0 overflow-hidden p-0 sm:max-w-md">
          {current && (
            <RunForm
              key={current.id}
              proc={current}
              busy={busy}
              onRun={(id, args) => {
                onRun(id, args);
                setOpen(false);
              }}
            />
          )}
        </DialogContent>
      </Dialog>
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
