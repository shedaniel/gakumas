import { MousePointer2 } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { useMedia } from "@/lib/useMedia";
import type { BusInput } from "@/lib/proto";

const IDLE_MS = 1500;
const PRESS_MS = 120;
const RELEASE_MS = 180;
/** The scroll fill settles back to solid this long after the last wheel input. */
const SCROLL_MS = 300;
/** One gradient band's trip through the arrow, in seconds. */
const FLOW_S = 0.7;
/** Where the arrow's tip sits inside the 28 px icon box. */
const TIP = "5px 5px";

type Api = { goto: (x: number, y: number) => void };

/**
 * Where the game's pointer last went, kept outside the component: the overlay remounts on stream reconnects and view
 * switches, and the real pointer stays put through those, so the cursor must too. Null until a real position is seen.
 */
let last: [number, number] | null = null;

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function restart(el: Element | null, keyframes: Keyframe[], options: KeyframeAnimationOptions) {
  if (!el) return;
  for (const a of el.getAnimations()) a.cancel();
  el.animate(keyframes, options);
}

/**
 * A blue pointer that follows procedure input over the game. Every event retargets it: positions glide from wherever
 * it is now, and a new press cancels the last one, so bulk runs never queue animations. It fades after 1.5 s idle.
 * Driven through refs, not React state, because scrapes send input several times a second.
 */
export function ActionCursor({
  subscribe,
  target,
}: {
  subscribe: (fn: (p: BusInput) => void) => () => void;
  /** Where a running action is about to tap; the cursor glides there ahead of the tap. */
  target?: [number, number];
}) {
  const posRef = useRef<HTMLDivElement>(null);
  const fadeRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const rippleRef = useRef<HTMLSpanElement>(null);
  const flowRef = useRef<SVGSVGElement>(null);
  const api = useRef<Api | null>(null);
  const still = useMedia("(prefers-reduced-motion: reduce)");
  const gid = `gk-scroll-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;

  useEffect(() => {
    let shown = false;
    let idle: number | undefined;
    let settle: number | undefined;

    const show = () => {
      if (!last) return; // never appear at the default spot
      shown = true;
      if (fadeRef.current) fadeRef.current.style.opacity = "1";
      window.clearTimeout(idle);
      idle = window.setTimeout(() => {
        shown = false;
        if (fadeRef.current) fadeRef.current.style.opacity = "0";
      }, IDLE_MS);
    };

    const goto = (x: number, y: number) => {
      const el = posRef.current;
      if (!el) return;
      last = [x, y];
      // Appearing from hidden jumps straight to the spot instead of gliding in from the last one.
      const jump = !shown;
      if (jump) el.style.transition = "none";
      el.style.left = `${x * 100}%`;
      el.style.top = `${y * 100}%`;
      if (jump) {
        void el.offsetWidth;
        el.style.transition = "";
      }
      show();
    };

    const pressDown = () => {
      if (reduced()) return;
      restart(bodyRef.current, [{ transform: "scale(1)" }, { transform: "scale(0.68)" }], {
        duration: PRESS_MS,
        easing: "ease-out",
        fill: "forwards",
      });
      restart(
        rippleRef.current,
        [
          { transform: "scale(0.3)", opacity: 0.75 },
          { transform: "scale(1.6)", opacity: 0 },
        ],
        { duration: 450, easing: "cubic-bezier(0.2, 0.7, 0.3, 1)" },
      );
    };

    const release = () => {
      if (reduced()) return;
      restart(bodyRef.current, [{ transform: "scale(0.68)" }, { transform: "scale(1.08)", offset: 0.7 }, { transform: "scale(1)" }], {
        duration: RELEASE_MS,
        easing: "ease-out",
      });
    };

    const tap = (holdMs: number) => {
      if (reduced()) return;
      pressDown();
      const down = PRESS_MS + Math.min(holdMs, 1000);
      const total = down + RELEASE_MS;
      restart(
        bodyRef.current,
        [
          { transform: "scale(1)", easing: "ease-out" },
          { transform: "scale(0.68)", offset: PRESS_MS / total },
          { transform: "scale(0.68)", offset: down / total, easing: "ease-out" },
          { transform: "scale(1.08)", offset: (down + RELEASE_MS * 0.7) / total },
          { transform: "scale(1)" },
        ],
        { duration: total },
      );
    };

    const nudge = (dy: number) => {
      if (reduced()) return;
      const d = dy > 0 ? 5 : -5;
      restart(fadeRef.current?.firstElementChild ?? null, [{ translate: "0 0" }, { translate: `0 ${d}px` }, { translate: "0 0" }], {
        duration: 200,
        easing: "ease-out",
      });
    };

    /** Swap the solid fill for the gradient flowing the way the wheel scrolls; back to solid once wheels stop. */
    const flow = (dy: number) => {
      const el = flowRef.current;
      if (!el) return;
      el.setAttribute("fill", `url(#${gid}-${dy > 0 ? "down" : "up"})`);
      el.style.opacity = "1";
      window.clearTimeout(settle);
      settle = window.setTimeout(() => {
        if (flowRef.current) flowRef.current.style.opacity = "0";
      }, SCROLL_MS);
    };

    api.current = { goto };
    const off = subscribe((p) => {
      switch (p.kind) {
        case "move":
        case "up":
          goto(p.x, p.y);
          if (p.kind === "up") release();
          break;
        case "down":
          goto(p.x, p.y);
          pressDown();
          break;
        case "tap":
          goto(p.x, p.y);
          tap((p.hold ?? 0) * 1000);
          break;
        case "wheel":
          if (p.x !== undefined && p.y !== undefined) goto(p.x, p.y);
          else if (last) goto(...last);
          else break;
          nudge(p.dy);
          if (p.dy) flow(p.dy);
          break;
      }
    });
    return () => {
      off();
      api.current = null;
      window.clearTimeout(idle);
      window.clearTimeout(settle);
    };
  }, [subscribe, gid]);

  const [tx, ty] = target ?? [];
  useEffect(() => {
    if (tx !== undefined && ty !== undefined) api.current?.goto(tx, ty);
  }, [tx, ty]);

  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-md" aria-hidden>
      <ScrollGradients id={gid} still={still} />
      <div
        ref={posRef}
        style={last ? { left: `${last[0] * 100}%`, top: `${last[1] * 100}%` } : undefined}
        className="absolute z-20 transition-[left,top] duration-100 ease-out motion-reduce:transition-none"
      >
        <div ref={fadeRef} className="opacity-0 transition-opacity duration-200 ease-out motion-reduce:transition-none">
          <div>
            <span
              ref={rippleRef}
              className="absolute -top-5 -left-5 size-10 rounded-full border-2 border-primary bg-primary/20 opacity-0"
            />
            <div ref={bodyRef} style={{ transformOrigin: TIP }} className="absolute -top-[5px] -left-[5px]">
              <MousePointer2 className="size-7 fill-primary text-white drop-shadow-md" strokeWidth={1.5} />
              <MousePointer2
                ref={flowRef}
                className="absolute inset-0 size-7 text-white opacity-0 transition-opacity duration-150 ease-out motion-reduce:transition-none"
                strokeWidth={1.5}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * The scroll fills: blue bands that repeat down (or up) the arrow and slide that way, so the fill flows with the
 * page. Wheel dy > 0 scrolls the view down to later items, and the bands run down with it. Reduced motion gets a
 * still gradient that darkens toward the scroll direction instead.
 */
function ScrollGradients({ id, still }: { id: string; still: boolean }) {
  const deep = { stopColor: "var(--primary)" };
  const light = { stopColor: "color-mix(in oklab, var(--primary) 35%, white)" };
  const band = (dir: "down" | "up") =>
    still ? (
      <linearGradient id={`${id}-${dir}`} x1="0" x2="0" y1={dir === "down" ? 0 : 1} y2={dir === "down" ? 1 : 0}>
        <stop offset="0" style={light} />
        <stop offset="1" style={deep} />
      </linearGradient>
    ) : (
      <linearGradient id={`${id}-${dir}`} x1="0" x2="0" y1="0" y2="0.5" spreadMethod="repeat">
        <stop offset="0" style={deep} />
        <stop offset="0.5" style={light} />
        <stop offset="1" style={deep} />
        <animateTransform
          attributeName="gradientTransform"
          type="translate"
          from={dir === "down" ? "0 0" : "0 0.5"}
          to={dir === "down" ? "0 0.5" : "0 0"}
          dur={`${FLOW_S}s`}
          repeatCount="indefinite"
        />
      </linearGradient>
    );
  return (
    <svg className="absolute size-0" focusable="false">
      <defs>
        {band("down")}
        {band("up")}
      </defs>
    </svg>
  );
}
