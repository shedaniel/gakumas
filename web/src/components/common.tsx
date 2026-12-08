import { ChevronRight, type LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

export type Tone = "muted" | "ok" | "warn" | "info";

const toneClass: Record<Tone, string> = {
  muted: "bg-secondary text-muted-foreground",
  ok: "bg-success-soft text-success",
  warn: "bg-destructive-soft text-destructive",
  info: "bg-primary-soft text-primary",
};

/** A Badge in one of the four status tones used across the console. */
export function StatusBadge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <Badge className={cn("border-transparent font-medium", toneClass[tone])}>{children}</Badge>;
}

/** Centred icon and short noun for an empty list, panel or table. */
export function Empty({ icon: Icon, spin, children }: { icon: LucideIcon; spin?: boolean; children: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1.5 px-3 py-6 text-[13px] text-muted-foreground">
      <Icon className={cn("size-5 opacity-60", spin && "animate-spin motion-reduce:animate-none")} />
      {children}
    </div>
  );
}

export function Dot({ on }: { on: boolean | null }) {
  return (
    <span
      className={cn(
        "inline-block size-[7px] shrink-0 rounded-full",
        on === null ? "bg-muted-foreground/40" : on ? "bg-success" : "bg-destructive",
      )}
    />
  );
}

/** Key/value rows, right-aligned values, like Finder's info pane. */
export function PropList({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1.5 text-[13px]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="m-0 truncate text-right tabular-nums">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Single-choice segmented control on top of ToggleGroup. */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  disabled,
  label,
}: {
  options: { value: T; label: string; disabled?: boolean }[];
  value: T;
  onChange: (v: T) => void;
  disabled?: boolean;
  label: string;
}) {
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      size="sm"
      spacing={0}
      aria-label={label}
      value={value}
      disabled={disabled}
      onValueChange={(v) => v && onChange(v as T)}
      className="w-full"
    >
      {options.map((o) => (
        <ToggleGroupItem
          key={o.value}
          value={o.value}
          disabled={o.disabled}
          className="flex-1 data-[state=on]:bg-accent data-[state=on]:font-semibold"
        >
          {o.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}

export function SwitchRow({
  id,
  label,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <Label htmlFor={id} className="text-[13px] font-normal">
        {label}
      </Label>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

function useStoredOpen(key: string, initial: boolean): [boolean, (v: boolean) => void] {
  const [open, setOpen] = useState(() => {
    try {
      const v = localStorage.getItem(`gk.panel.${key}`);
      return v === null ? initial : v === "1";
    } catch {
      return initial;
    }
  });
  const set = (v: boolean) => {
    setOpen(v);
    try {
      localStorage.setItem(`gk.panel.${key}`, v ? "1" : "0");
    } catch {
      /* storage unavailable: keep it in memory */
    }
  };
  return [open, set];
}

/** Collapsible inspector section. `summary` stays visible in the header while collapsed. */
export function Panel({
  id,
  title,
  icon,
  summary,
  defaultOpen = true,
  children,
}: {
  id: string;
  title: string;
  icon: ReactNode;
  summary?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useStoredOpen(id, defaultOpen);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="border-b last:border-b-0">
      <CollapsibleTrigger className="group/panel flex h-10 w-full items-center gap-2 px-4 text-left transition-colors hover:bg-accent/60 focus-visible:bg-accent/60 focus-visible:outline-none">
        <span className="text-muted-foreground [&_svg]:size-4">{icon}</span>
        <span className="text-[13px] font-semibold">{title}</span>
        <span className="ml-auto flex min-w-0 items-center gap-2 truncate text-xs text-muted-foreground">{summary}</span>
        <ChevronRight className="size-3.5 shrink-0 text-muted-foreground transition-transform duration-200 ease-out group-data-[state=open]/panel:rotate-90 motion-reduce:transition-none" />
      </CollapsibleTrigger>
      <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down motion-reduce:animate-none">
        <div className="px-4 pt-1 pb-4">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  );
}
