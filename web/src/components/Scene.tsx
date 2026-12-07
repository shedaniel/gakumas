import { Bell, Clock, ScanSearch, MousePointerClick, PanelTop, CircleDot, Square, Type, type LucideIcon } from "lucide-react";
import { Empty } from "@/components/common";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { ElementKind, Scene, SceneElement } from "@/lib/proto";
import { cn } from "@/lib/utils";

const KIND: Record<ElementKind, { icon: LucideIcon; box: string; label: string }> = {
  dialog: { icon: PanelTop, box: "border-2 border-chart-4", label: "Dialog" },
  button: { icon: MousePointerClick, box: "border-2 border-primary", label: "Button" },
  icon: { icon: CircleDot, box: "border-2 border-success", label: "Icon" },
  badge: { icon: Bell, box: "rounded-full border-2 border-destructive", label: "Badge" },
  timer: { icon: Clock, box: "border-2 border-chart-2", label: "Timer" },
  tile: { icon: Square, box: "rounded-md border-2 border-chart-5", label: "Tile" },
  text: { icon: Type, box: "border border-dashed border-white/45", label: "Text" },
};

const ORDER: ElementKind[] = ["dialog", "button", "icon", "tile", "timer", "badge", "text"];

/** Elements in reading order of importance: what can be acted on first, plain text last. */
export function sortedElements(scene: Scene): SceneElement[] {
  return [...scene.elements].sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || a.box[1] - b.box[1]);
}

/** The smallest element whose box contains the point (normalised 0..1), or null. */
export function hitTest(scene: Scene, p: { x: number; y: number }): SceneElement | null {
  let best: SceneElement | null = null;
  let bestArea = Infinity;
  for (const e of scene.elements) {
    const [x, y, w, h] = e.box;
    if (p.x < x || p.x > x + w || p.y < y || p.y > y + h) continue;
    if (w * h < bestArea) [best, bestArea] = [e, w * h];
  }
  return best;
}

/** Kind, text and state of the hot element, pinned above its box (below it near the top edge). */
function BoxLabel({ e }: { e: SceneElement }) {
  const k = KIND[e.kind];
  const [x, y] = e.box;
  const state = [e.state, e.badge && "badge"].filter(Boolean).join(" · ");
  return (
    <span
      className={cn(
        "absolute z-10 flex max-w-[16rem] items-center gap-1 rounded bg-black/80 px-1.5 py-0.5 text-[11px] whitespace-nowrap text-white shadow-sm",
        y < 0.05 ? "top-full mt-0.5" : "bottom-full mb-0.5",
        x > 0.6 ? "right-0" : "left-0",
      )}
    >
      <k.icon className="size-3 shrink-0 opacity-75" />
      <span className="min-w-0 truncate">{e.text || k.label}</span>
      {e.text && <span className="shrink-0 opacity-60">{k.label}</span>}
      {state && <span className="shrink-0 opacity-60">· {state}</span>}
    </span>
  );
}

/**
 * Boxes over the live game for everything perception recognised. Never takes the pointer, so taps reach the game:
 * `hover` comes from LiveView's pointer position through `hitTest`.
 */
export function SceneOverlay({
  scene,
  highlight,
  hover,
  point,
}: {
  scene: Scene;
  /** Picked from the Scene list: others dim. */
  highlight: SceneElement | null;
  /** Under the pointer: labelled, others stay. */
  hover?: SceneElement | null;
  /** Where a running action is about to tap. */
  point?: [number, number];
}) {
  const hotEl = highlight ?? hover ?? null;
  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-md">
      {point && (
        <div
          style={{ left: `${point[0] * 100}%`, top: `${point[1] * 100}%` }}
          className="absolute z-10 size-7 -translate-1/2 animate-in rounded-full border-[3px] border-primary bg-primary/25 ring-2 ring-white duration-150 zoom-in-50 motion-reduce:animate-none"
        />
      )}
      {scene.elements.map((e, i) => {
        const [x, y, w, h] = e.box;
        const hot = e === hotEl;
        return (
          <div
            key={i}
            style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
            className={cn(
              "absolute rounded-[3px]",
              KIND[e.kind].box,
              e.state === "dim" && "opacity-50",
              hot && "bg-white/25 ring-2 ring-white",
              highlight && !hot && "opacity-30",
            )}
          >
            {e.badge && <span className="absolute -top-1 -right-1 size-2 rounded-full bg-destructive ring-1 ring-white" />}
            {hot && <BoxLabel e={e} />}
          </div>
        );
      })}
    </div>
  );
}

function fmtAge(seconds: number) {
  return seconds < 60 ? `${Math.max(0, Math.round(seconds))} s` : `${Math.round(seconds / 60)} min`;
}

/** The scene as a list. Hovering a row picks out its box on the overlay. */
export function SceneTable({
  scene,
  clockOffset,
  onHighlight,
}: {
  scene: Scene | null;
  clockOffset: number;
  onHighlight: (e: SceneElement | null) => void;
}) {
  if (!scene) {
    return <Empty icon={ScanSearch}>No scene</Empty>;
  }
  const age = Date.now() / 1000 + clockOffset - scene.ts;
  return (
    <Table className="text-[13px]" onMouseLeave={() => onHighlight(null)}>
      <TableHeader className="sticky top-0 z-10 bg-background">
        <TableRow className="hover:bg-transparent">
          <TableHead className="h-8 px-3 text-xs font-medium text-muted-foreground">Kind</TableHead>
          <TableHead className="h-8 w-full px-3 text-xs font-medium text-muted-foreground">
            Text <span className="font-normal">· read in {scene.ms} ms, {fmtAge(age)} ago</span>
          </TableHead>
          <TableHead className="h-8 px-3 text-xs font-medium text-muted-foreground">State</TableHead>
          <TableHead className="h-8 px-3 text-right text-xs font-medium text-muted-foreground">Score</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sortedElements(scene).map((e, i) => {
          const k = KIND[e.kind];
          return (
            <TableRow
              key={i}
              tabIndex={0}
              className={cn(
                "border-0 outline-none even:bg-stripe hover:bg-accent focus-visible:bg-primary-soft focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:ring-inset",
                e.kind === "text" && "text-muted-foreground",
              )}
              onMouseEnter={() => onHighlight(e)}
              onFocus={() => onHighlight(e)}
              onBlur={() => onHighlight(null)}
            >
              <TableCell className="px-3 py-1">
                <span className="inline-flex items-center gap-1.5">
                  <k.icon className="size-3.5 opacity-70" />
                  {k.label}
                </span>
              </TableCell>
              <TableCell className="px-3 py-1">{e.text || "—"}</TableCell>
              <TableCell className="px-3 py-1 whitespace-nowrap">
                {[e.state, e.badge && "badge"].filter(Boolean).join(" · ") || "—"}
              </TableCell>
              <TableCell className="px-3 py-1 text-right tabular-nums">{e.score.toFixed(2)}</TableCell>
            </TableRow>
          );
        })}
      </TableBody>
    </Table>
  );
}
