import { ChevronDown, MousePointer2 } from "lucide-react";
import { useEffect, useRef } from "react";
import { useMedia } from "@/lib/useMedia";
import type { BusInput } from "@/lib/proto";

const IDLE_MS = 1500;
const PRESS_MS = 110;
const RELEASE_MS = 240;
/** The scroll badge leaves this long after the last wheel input. */
const SCROLL_MS = 300;
/** A glide first reaches its target after this long, then settles with a small overshoot. */
const ARRIVE_S = 0.09;
/** Overshoot past the target in px, capped at 12% of the distance travelled. */
const OVERSHOOT_PX = 6;
/** The arc bows out by 18% of the distance, at most this many px. */
const BEND_PX = 36;
/** The arrow leans into horizontal motion, at most this many degrees. */
const LEAN_DEG = 14;
/** Where the arrow's tip sits inside the 28 px icon box. */
const TIP = 5;

type P = [number, number];
type Api = { goto: (x: number, y: number) => void };
/** One glide along a quadratic bezier, in normalised coordinates, timed by an underdamped spring. */
type Glide = { from: P; ctrl: P; to: P; t0: number; z: number; w: number; wd: number; end: number };

/**
 * Where the game's pointer last went, kept outside the component: the overlay remounts on stream reconnects and view
 * switches, and the real pointer stays put through those, so the cursor must too. Null until a real position is seen.
 */
let last: P | null = null;

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** Progress of a unit step through a spring starting at rest; passes 1 once, then rings down. */
const springAt = (g: Glide, t: number) =>
  1 - Math.exp(-g.z * g.w * t) * (Math.cos(g.wd * t) + ((g.z * g.w) / g.wd) * Math.sin(g.wd * t));

const bezier = (g: Glide, s: number): P => {
  const u = 1 - s;
  return [
    u * u * g.from[0] + 2 * u * s * g.ctrl[0] + s * s * g.to[0],
    u * u * g.from[1] + 2 * u * s * g.ctrl[1] + s * s * g.to[1],
  ];
};

function play(el: Element | null, keyframes: Keyframe[], options: KeyframeAnimationOptions, keep = false) {
  if (!el) return;
  for (const a of el.getAnimations()) {
    // Keep where an interrupted pop was, so the next one starts from there instead of jumping.
    if (keep) a.commitStyles();
    a.cancel();
  }
  return el.animate(keyframes, options);
}

/**
 * A blue pointer that follows procedure input over the game. Every event retargets it: it springs along a slight arc
 * from wherever it is now, and a new press cancels the last one, so bulk runs never queue animations. It pops in when
 * input starts and shrinks away after 1.5 s idle. Driven through refs and transforms, not React state or layout,
 * because scrapes send input several times a second.
 */
export function ActionCursor({
  subscribe,
  target,
}: {
  subscribe: (fn: (p: BusInput) => void) => () => void;
  /** Where a running action is about to tap; the cursor glides there ahead of the tap. */
  target?: [number, number];
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const posRef = useRef<HTMLDivElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const leanRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const wheelRef = useRef<HTMLDivElement>(null);
  const chevronRef = useRef<HTMLDivElement>(null);
  const api = useRef<Api | null>(null);
  const still = useMedia("(prefers-reduced-motion: reduce)");

  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    let size: P = [box.clientWidth, box.clientHeight];
    let cur: P | null = last;
    let glide: Glide | null = null;
    let lean = 0;
    let prev: { at: number; x: number } | null = null;
    let frame = 0;
    let shown = false;
    let idle: number | undefined;
    let settle: number | undefined;
    let scrolling = 0;

    const place = () => {
      if (!cur || !posRef.current) return;
      posRef.current.style.transform = `translate3d(${cur[0] * size[0]}px, ${cur[1] * size[1]}px, 0)`;
    };
    place();

    const tick = (now: number) => {
      frame = 0;
      if (glide) {
        const t = (now - glide.t0) / 1000;
        if (t >= glide.end) {
          cur = glide.to;
          glide = null;
        } else cur = bezier(glide, springAt(glide, t));
        place();
      }
      // Lean into horizontal speed, tail trailing behind the tip; eased so it swings rather than snaps.
      const x = (cur?.[0] ?? 0) * size[0];
      const vx = prev && now > prev.at ? ((x - prev.x) / (now - prev.at)) * 1000 : 0;
      prev = { at: now, x };
      lean += (clamp(vx * 0.005, -LEAN_DEG, LEAN_DEG) - lean) * 0.3;
      if (!glide && Math.abs(lean) < 0.05) lean = 0;
      if (leanRef.current) leanRef.current.style.transform = `rotate(${lean.toFixed(2)}deg)`;
      if (glide || lean) frame = requestAnimationFrame(tick);
      else prev = null;
    };

    const appear = () => {
      if (still) {
        if (popRef.current) popRef.current.style.opacity = "1";
        return;
      }
      play(
        popRef.current,
        [
          { opacity: 0, transform: "scale(0.3)" },
          { opacity: 1, transform: "scale(1.14)", offset: 0.55 },
          { opacity: 1, transform: "scale(1)" },
        ],
        { duration: 300, easing: "cubic-bezier(0.2, 0.8, 0.3, 1)", fill: "forwards" },
        true,
      );
    };

    const vanish = () => {
      if (still) {
        if (popRef.current) popRef.current.style.opacity = "0";
        return;
      }
      play(popRef.current, [{ opacity: 0, transform: "scale(0.55)" }], { duration: 260, easing: "ease-in", fill: "forwards" }, true);
    };

    const show = () => {
      if (!last) return; // never appear at the default spot
      if (!shown) appear();
      shown = true;
      window.clearTimeout(idle);
      idle = window.setTimeout(() => {
        shown = false;
        vanish();
      }, IDLE_MS);
    };

    const goto = (x: number, y: number) => {
      last = [x, y];
      const from = cur;
      const dpx = from ? Math.hypot((x - from[0]) * size[0], (y - from[1]) * size[1]) : 0;
      if (!shown) {
        cancelAnimationFrame(frame);
        frame = 0;
        glide = null;
        lean = 0;
        prev = null;
        if (leanRef.current) leanRef.current.style.transform = "";
        cur = [x, y];
        place();
      } else if (!from || still || dpx < 1.5) {
        // Reduced motion and sub-pixel moves land straight on the spot.
        glide = null;
        cur = [x, y];
        place();
      } else {
        const dx = (x - from[0]) * size[0];
        const dy = (y - from[1]) * size[1];
        // Bow the path upward (or left, for a straight vertical move), like a hand lifting between points.
        const side = dx > 0 ? 1 : -1;
        const bend = Math.min(dpx * 0.18, BEND_PX) / dpx;
        const ctrl: P = [(from[0] + x) / 2 + (dy * side * bend) / size[0], (from[1] + y) / 2 - (Math.abs(dx) * bend) / size[1]];
        // Damping from the overshoot wanted, frequency so the first pass hits the target at ARRIVE_S.
        const os = clamp(OVERSHOOT_PX / dpx, 0.01, 0.12);
        const lnos = Math.log(os);
        const z = -lnos / Math.sqrt(Math.PI ** 2 + lnos ** 2);
        const root = Math.sqrt(1 - z * z);
        const w = (Math.PI - Math.atan2(root, z)) / (ARRIVE_S * root);
        glide = { from, ctrl, to: [x, y], t0: performance.now(), z, w, wd: w * root, end: 6 / (z * w) };
        if (!frame) frame = requestAnimationFrame(tick);
      }
      show();
    };

    /** Time left until the cursor first reaches where it is heading, so press feedback lands on arrival. */
    const arrival = () => (glide ? Math.max(0, ARRIVE_S * 1000 - (performance.now() - glide.t0)) : 0);

    /** A ring and a soft disc that burst at the tapped spot and stay there, even if the cursor moves on. */
    const ripple = (delay: number) => {
      if (!last || !box) return;
      const at = `translate3d(${last[0] * size[0]}px, ${last[1] * size[1]}px, 0)`;
      const wrap = document.createElement("div");
      wrap.className = "absolute top-0 left-0 z-10";
      wrap.style.transform = at;
      const ring = document.createElement("span");
      ring.className = "absolute -top-7 -left-7 size-14 rounded-full border-2 border-primary opacity-0 shadow-[0_0_0_1px_white,inset_0_0_0_1px_white]";
      const disc = document.createElement("span");
      disc.className = "absolute -top-5 -left-5 size-10 rounded-full bg-primary/45 opacity-0";
      wrap.append(disc, ring);
      wrap.dataset.ripple = "";
      box.append(wrap);
      // Fast scrapes tap 8 times a second; drop the oldest bursts rather than stacking them.
      const all = box.querySelectorAll(":scope > [data-ripple]");
      for (let i = 0; i < all.length - 4; i++) all[i].remove();
      const timing = { delay, fill: "backwards" as const, easing: "cubic-bezier(0.15, 0.7, 0.3, 1)" };
      disc.animate(
        [
          { transform: "scale(0.2)", opacity: 0.9 },
          { transform: "scale(1.1)", opacity: 0 },
        ],
        { ...timing, duration: 360 },
      );
      ring
        .animate(
          [
            { transform: "scale(0.25)", opacity: 1, borderWidth: "5px" },
            { transform: "scale(1.3)", opacity: 0, borderWidth: "1.5px" },
          ],
          { ...timing, duration: 520 },
        )
        .finished.then(() => wrap.remove(), () => wrap.remove());
    };

    const press = (delay: number) => {
      if (still) return;
      play(bodyRef.current, [{ transform: "scale(1)" }, { transform: "scale(0.7)" }], {
        delay,
        duration: PRESS_MS,
        easing: "ease-out",
        fill: "both",
      });
      ripple(delay);
    };

    /** Spring back with a wobble: a quick overshoot, a small dip, then rest. */
    const releaseFrames = (from: number): Keyframe[] => [
      { transform: `scale(${from})`, easing: "cubic-bezier(0.3, 0, 0.2, 1)" },
      { transform: "scale(1.14)", offset: 0.4 },
      { transform: "scale(0.96)", offset: 0.7 },
      { transform: "scale(1)" },
    ];

    const release = () => {
      if (still) return;
      play(bodyRef.current, releaseFrames(0.7), { duration: RELEASE_MS });
    };

    const tap = (holdMs: number) => {
      if (still) return;
      const delay = arrival();
      const down = PRESS_MS + Math.min(holdMs, 1000);
      const total = down + RELEASE_MS;
      const r = releaseFrames(0.7).slice(1);
      play(
        bodyRef.current,
        [
          { transform: "scale(1)", easing: "ease-out" },
          { transform: "scale(0.7)", offset: PRESS_MS / total },
          { transform: "scale(0.7)", offset: down / total, easing: "cubic-bezier(0.3, 0, 0.2, 1)" },
          { ...r[0], offset: (down + RELEASE_MS * 0.4) / total },
          { ...r[1], offset: (down + RELEASE_MS * 0.7) / total },
          r[2],
        ],
        { delay, duration: total, fill: "backwards" },
      );
      ripple(delay);
    };

    /** A badge beside the arrow with a chevron streaming the way the view scrolls; it leaves once wheels stop. */
    const wheel = (dy: number) => {
      const badge = wheelRef.current;
      const chev = chevronRef.current;
      if (!badge || !chev) return;
      const dir = dy > 0 ? 1 : -1;
      chev.style.rotate = dir > 0 ? "0deg" : "180deg";
      if (scrolling !== dir) {
        scrolling = dir;
        if (still) badge.style.opacity = "1";
        else {
          play(
            badge,
            [
              { opacity: 0, transform: "scale(0.4)" },
              { opacity: 1, transform: "scale(1.1)", offset: 0.6 },
              { opacity: 1, transform: "scale(1)" },
            ],
            { duration: 240, easing: "cubic-bezier(0.2, 0.8, 0.3, 1)", fill: "forwards" },
            true,
          );
          // The chevron's own frame is "down"; the 180° rotate above makes the same motion read as up.
          play(
            chev.firstElementChild,
            [
              { transform: "translateY(-7px)", opacity: 0 },
              { transform: "translateY(0)", opacity: 1, offset: 0.4 },
              { transform: "translateY(7px)", opacity: 0 },
            ],
            { duration: 520, easing: "cubic-bezier(0.4, 0, 0.6, 1)", iterations: Infinity },
          );
        }
      }
      if (!still) play(posRef.current?.querySelector("[data-nudge]") ?? null, [{ translate: "0 0" }, { translate: `0 ${dir * 4}px` }, { translate: "0 0" }], { duration: 200, easing: "ease-out" });
      window.clearTimeout(settle);
      settle = window.setTimeout(() => {
        scrolling = 0;
        if (still) badge.style.opacity = "0";
        else
          play(badge, [{ opacity: 0, transform: "scale(0.6)" }], { duration: 180, easing: "ease-in", fill: "forwards" }, true)?.finished.then(
            () => {
              if (!scrolling) for (const a of chev.firstElementChild?.getAnimations() ?? []) a.cancel();
            },
            () => {},
          );
      }, SCROLL_MS);
    };

    const ro = new ResizeObserver(() => {
      size = [box.clientWidth, box.clientHeight];
      place();
    });
    ro.observe(box);

    api.current = { goto };
    const off = subscribe((p) => {
      switch (p.kind) {
        case "move":
          goto(p.x, p.y);
          break;
        case "up":
          goto(p.x, p.y);
          release();
          break;
        case "down":
          goto(p.x, p.y);
          press(arrival());
          break;
        case "tap":
          goto(p.x, p.y);
          tap((p.hold ?? 0) * 1000);
          break;
        case "wheel":
          if (p.x !== undefined && p.y !== undefined) goto(p.x, p.y);
          else if (last) goto(...last);
          else break;
          if (p.dy) wheel(p.dy);
          break;
      }
    });
    return () => {
      off();
      ro.disconnect();
      api.current = null;
      cancelAnimationFrame(frame);
      window.clearTimeout(idle);
      window.clearTimeout(settle);
    };
  }, [subscribe, still]);

  const [tx, ty] = target ?? [];
  useEffect(() => {
    if (tx !== undefined && ty !== undefined) api.current?.goto(tx, ty);
  }, [tx, ty]);

  return (
    <div ref={boxRef} className="pointer-events-none absolute inset-0 overflow-hidden rounded-md" aria-hidden>
      <div ref={posRef} className="absolute top-0 left-0 z-20 will-change-transform">
        <div ref={popRef} style={{ transformOrigin: "0 0", opacity: 0 }}>
          <div data-nudge>
            <div ref={leanRef} style={{ transformOrigin: "0 0" }}>
              <div ref={bodyRef} style={{ transformOrigin: "0 0" }}>
                <MousePointer2
                  style={{ translate: `-${TIP}px -${TIP}px` }}
                  className="absolute size-7 fill-primary text-white drop-shadow-md"
                  strokeWidth={1.5}
                />
              </div>
            </div>
            <div
              ref={wheelRef}
              style={{ opacity: 0, transformOrigin: "0 50%" }}
              className="absolute top-1.5 left-[22px] flex h-6 w-4 items-center justify-center overflow-hidden rounded-full bg-primary shadow-md ring-[1.5px] ring-white"
            >
              <div ref={chevronRef} className="flex">
                <ChevronDown className="size-3.5 text-white" strokeWidth={3} />
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
