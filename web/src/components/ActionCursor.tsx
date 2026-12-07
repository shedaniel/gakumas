import { MousePointer2 } from "lucide-react";
import { useEffect, useRef } from "react";
import type { BusInput } from "@/lib/proto";

const IDLE_MS = 1500;
const PRESS_MS = 120;
const RELEASE_MS = 180;
/** Where the arrow's tip sits inside the 28 px icon box. */
const TIP = "5px 5px";

type Api = { goto: (x: number, y: number) => void };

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
  const api = useRef<Api | null>(null);

  useEffect(() => {
    let shown = false;
    let idle: number | undefined;

    const show = () => {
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
          else show();
          nudge(p.dy);
          break;
      }
    });
    return () => {
      off();
      api.current = null;
      window.clearTimeout(idle);
    };
  }, [subscribe]);

  const [tx, ty] = target ?? [];
  useEffect(() => {
    if (tx !== undefined && ty !== undefined) api.current?.goto(tx, ty);
  }, [tx, ty]);

  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-md" aria-hidden>
      <div
        ref={posRef}
        className="absolute top-1/2 left-1/2 z-20 transition-[left,top] duration-100 ease-out motion-reduce:transition-none"
      >
        <div ref={fadeRef} className="opacity-0 transition-opacity duration-200 ease-out motion-reduce:transition-none">
          <div>
            <span
              ref={rippleRef}
              className="absolute -top-5 -left-5 size-10 rounded-full border-2 border-primary bg-primary/20 opacity-0"
            />
            <div ref={bodyRef} style={{ transformOrigin: TIP }} className="absolute -top-[5px] -left-[5px]">
              <MousePointer2
                className="size-7 fill-primary text-white drop-shadow-md"
                strokeWidth={1.5}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
