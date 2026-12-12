import { Cpu, ExternalLink } from "lucide-react";
import { createContext, useContext, useId, useRef, useState, type ReactNode } from "react";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { ENGINE, FALLBACK, type StatusEntry, type StatusVals, useStatusCatalogue } from "@/lib/statuses";
import { n } from "@/lib/rules";
import { cn } from "@/lib/utils";

/**
 * A game status's official icon and its explanation card. `StatusChip` (RuleView) puts every status
 * through these: the icon replaces the dot when the catalogue has one, and hovering (or tapping, on
 * touch) shows the game's own explanation, the values it has now and how the engine models it.
 */

// Only opt in inside pinned previews. Other chips may already be inside a button.
export const KeyboardStatusHints = createContext(false);

/** The status icon, sized to the text (1.15em); `fallback` when there is none. */
export function StatusIcon({ entry, fallback, className }: { entry: StatusEntry | undefined; fallback?: ReactNode; className?: string }) {
  if (!entry?.iconUrl) return <>{fallback ?? null}</>;
  return <img src={entry.iconUrl} alt="" aria-hidden draggable={false} className={cn("size-[1.15em] shrink-0 select-none", className)} />;
}

function Placeholder({ ph, vals }: { ph: string; vals: StatusVals }) {
  const num = (v: string) => <span className="font-semibold text-st-impression tabular-nums">{v}</span>;
  if (ph === "turn") return vals.turns != null ? <>{num(n(vals.turns))}ターン</> : null;
  if (ph === "count") return vals.count != null ? <>{num(n(vals.count))}回</> : null;
  const v = ph === "value" ? (vals.value ?? vals.turns) : undefined;
  return num(v != null ? n(v) : "N");
}

/** The explanation as the game draws it: statuses it names get their icon, the numbers are filled in. */
export function StatusText({ text, self, vals }: { text: string; self: string; vals: StatusVals }) {
  const { byName, names } = useStatusCatalogue();
  const refs = names.filter((nm) => nm !== self && byName.get(nm)?.iconUrl);
  const esc = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(`(\\{(?:turn|value|value2|count)\\}${refs.length ? `|${refs.map(esc).join("|")}` : ""})`);
  return (
    <>
      {text.split(re).map((part, i) => {
        const ph = /^\{(\w+)\}$/.exec(part);
        if (ph) return <Placeholder key={i} ph={ph[1]} vals={vals} />;
        const ref = i % 2 === 1 ? byName.get(part) : undefined;
        if (ref)
          return (
            <span key={i} className="inline-flex items-baseline gap-0.5 rounded-sm bg-primary-soft px-0.5">
              <StatusIcon entry={ref} className="self-center" />
              {part}
            </span>
          );
        return (
          <span key={i} className="whitespace-pre-line">
            {part}
          </span>
        );
      })}
    </>
  );
}

/**
 * Wraps a status chip: on hover (desktop) or tap (touch) a card with the icon, the name, `detail` (the
 * chip's current value, as drawn), the official explanation and the engine's model. Without an entry or
 * a fallback text it renders the chip alone.
 */
export function StatusHover({ name, vals = {}, detail, children }: { name: string | null; vals?: StatusVals; detail?: ReactNode; children: ReactNode }) {
  const { byName, page } = useStatusCatalogue();
  const [open, setOpen] = useState(false);
  const touch = useRef(false);
  const keyboard = useContext(KeyboardStatusHints);
  const hintId = useId();
  const entry = name ? byName.get(name) : undefined;
  const fallback = name ? FALLBACK[name] : undefined;
  const engine = name ? ENGINE[name] : undefined;
  const text = entry?.text ?? fallback;
  if (!name || (!text && !engine)) return <>{children}</>;
  return (
    <HoverCard open={open} onOpenChange={setOpen} openDelay={250} closeDelay={80}>
      <HoverCardTrigger asChild>
        <span
          tabIndex={keyboard ? 0 : undefined}
          aria-describedby={keyboard && open ? hintId : undefined}
          className="cursor-help rounded-sm decoration-muted-foreground/50 decoration-dotted underline-offset-2 hover:bg-accent hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          onPointerDown={(e) => {
            touch.current = e.pointerType !== "mouse";
          }}
          onClick={(e) => {
            if (!touch.current) return;
            e.preventDefault();
            e.stopPropagation();
            setOpen((o) => !o);
          }}
        >
          {children}
        </span>
      </HoverCardTrigger>
      <HoverCardContent id={hintId} side="top" collisionPadding={8} className="flex max-h-(--radix-hover-card-content-available-height) w-72 max-w-[calc(100vw-1rem)] flex-col overflow-y-auto gap-2 p-3 text-[13px] leading-relaxed" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2">
          {entry?.iconUrl && <img src={entry.iconUrl} alt="" aria-hidden className="size-7 shrink-0" />}
          <span className={cn("font-medium", entry?.bad && "text-destructive")}>{name}</span>
          {detail != null && <span className="ml-auto flex items-baseline gap-0.5 whitespace-nowrap tabular-nums">{detail}</span>}
        </div>
        {text && (
          <p className="text-foreground/90">
            <StatusText text={text} self={name} vals={vals} />
            {entry?.text && page && (
              <a
                href={page}
                target="_blank"
                rel="noreferrer"
                title="wikiwiki 強化/低下状態一覧"
                className="ml-1.5 inline-flex translate-y-0.5 rounded-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              >
                <ExternalLink className="size-3" />
              </a>
            )}
          </p>
        )}
        {engine && (
          <p className="flex gap-1.5 border-t pt-2 text-xs text-muted-foreground">
            <Cpu className="mt-0.5 size-3 shrink-0" aria-label="エンジン" />
            <span>{engine}</span>
          </p>
        )}
      </HoverCardContent>
    </HoverCard>
  );
}
