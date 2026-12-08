import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { fmt } from "@/components/ExamBoard";
import type { ExamView, TimelinePoint } from "@/lib/exam";
import { TURN_SHORT } from "@/lib/rules";

const H = 132;
const PAD = { top: 8, right: 8, bottom: 16, left: 34 };
/** A turn type's token colour; "?" and anything else is muted. */
const typeFill = (t: string) => (t === "vo" || t === "da" || t === "vi" ? `var(--${t})` : "var(--muted-foreground)");
const compact = new Intl.NumberFormat("ja-JP", { notation: "compact", maximumFractionDigits: 1 });

/** The smallest round tick step (1, 2, 2.5 or 5 × 10ⁿ) that covers `top` in at most 5 steps. */
function niceStep(top: number) {
  const p = 10 ** Math.floor(Math.log10(Math.max(top / 4, 1)));
  return [1, 2, 2.5, 5, 10, 20].map((m) => m * p).find((s) => Math.ceil(top / s) <= 5) ?? top;
}

type Placed = TimelinePoint & { x: number; last: boolean };

/**
 * Where each move sits on a turn axis: a turn is one unit wide and its moves share it evenly, so the axis
 * stays fixed (0 … max_turns) while the battle fills it. The finished battle's last point sits at the end.
 */
function place(view: ExamView): Placed[] {
  const pts = view.timeline;
  const count = new Map<number, number>();
  for (const p of pts) count.set(p.turn, (count.get(p.turn) ?? 0) + 1);
  const seen = new Map<number, number>();
  return pts.map((p, i) => {
    const last = i === pts.length - 1;
    const k = seen.get(p.turn) ?? 0;
    seen.set(p.turn, k + 1);
    const x = last && view.done ? view.max_turns : p.turn - 1 + k / (count.get(p.turn) ?? 1);
    return { ...p, x, last };
  });
}

/**
 * The solver's predicted final score after each move (mean line, p10–p90 band of its rollouts: draw luck)
 * against the score so far, on a turn axis with each turn's type along the bottom. Points without a
 * search leave a gap in the band and line; hover (or tap) a move for its numbers.
 */
export function ScoreTimeline({ view }: { view: ExamView }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  const [hover, setHover] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    setW(Math.round(el.getBoundingClientRect().width));
    return () => ro.disconnect();
  }, []);

  const pts = useMemo(() => place(view), [view]);
  const preds = pts.filter((p) => p.pred);
  const latest = preds[preds.length - 1]?.pred ?? null;
  const top = Math.max(1, ...pts.map((p) => Math.max(p.score, p.pred?.p90 ?? 0)));
  const step = niceStep(top * 1.04);
  const yMax = Math.ceil((top * 1.04) / step) * step;
  const turns = Math.max(1, view.max_turns);
  const pw = Math.max(1, w - PAD.left - PAD.right);
  const ph = H - PAD.top - PAD.bottom;
  const X = (x: number) => PAD.left + (x / turns) * pw;
  const Y = (y: number) => PAD.top + ph - (y / yMax) * ph;
  const line = (ps: Placed[], f: (p: Placed) => number) => ps.map((p, i) => `${i ? "L" : "M"}${X(p.x).toFixed(1)},${Y(f(p)).toFixed(1)}`).join("");
  // Runs of consecutive searched moves: band and mean line break where a move was not searched.
  const runs: Placed[][] = [];
  pts.forEach((p, i) => {
    if (!p.pred) return;
    if (i > 0 && pts[i - 1].pred && runs.length) runs[runs.length - 1].push(p);
    else runs.push([p]);
  });
  const ticks = Array.from({ length: Math.round(yMax / step) + 1 }, (_, i) => i * step);
  const h = hover !== null ? pts[hover] : null;

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - r.left - PAD.left) / pw) * turns;
    let best = 0;
    pts.forEach((p, i) => Math.abs(p.x - x) < Math.abs(pts[best].x - x) && (best = i));
    setHover(pts.length ? best : null);
  };

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-[13px]">
        <span className="text-muted-foreground">予測スコア</span>
        {latest && (
          <span className="tabular-nums">
            <b className="font-semibold">{fmt(latest.mean)}</b>
            <span className="text-xs text-muted-foreground">
              {" "}
              {fmt(latest.p10)}–{fmt(latest.p90)}
            </span>
          </span>
        )}
        <span className="ml-auto flex items-center gap-3 text-[11px] text-muted-foreground">
          <span className="flex items-center gap-1.5">
            <svg width="16" height="10" aria-hidden>
              <rect x="0" y="1" width="16" height="8" rx="2" fill="var(--primary)" opacity="0.16" />
              <line x1="0" y1="5" x2="16" y2="5" stroke="var(--primary)" strokeWidth="2" />
            </svg>
            予測 p10–p90
          </span>
          <span className="flex items-center gap-1.5">
            <svg width="16" height="10" aria-hidden>
              <line x1="0" y1="5" x2="16" y2="5" stroke="var(--muted-foreground)" strokeWidth="2" />
            </svg>
            スコア
          </span>
        </span>
      </div>
      <div ref={box} className="relative" style={{ height: H }}>
        {w > 0 && (
          <svg
            width={w}
            height={H}
            className="block touch-pan-y select-none"
            role="img"
            aria-label="予測スコアの推移"
            onPointerMove={onMove}
            onPointerDown={onMove}
            onPointerLeave={() => setHover(null)}
          >
            {ticks.map((t) => (
              <g key={t}>
                <line x1={PAD.left} x2={w - PAD.right} y1={Y(t)} y2={Y(t)} stroke="var(--border)" strokeWidth="1" />
                <text x={PAD.left - 6} y={Y(t)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[10px] tabular-nums">
                  {compact.format(t)}
                </text>
              </g>
            ))}
            {view.turns.map((t, i) => (
              <g key={i}>
                {i > 0 && <line x1={X(i)} x2={X(i)} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--border)" strokeWidth="1" strokeDasharray="2 3" />}
                <rect
                  x={X(i) + 1}
                  y={H - PAD.bottom + 5}
                  width={Math.max(1, pw / turns - 2)}
                  height={3}
                  rx={1.5}
                  fill={typeFill(t.type)}
                  opacity={!view.done && i === view.turn - 1 ? 1 : 0.55}
                >
                  <title>{`T${i + 1} ${TURN_SHORT[t.type] ?? "?"}`}</title>
                </rect>
              </g>
            ))}
            {runs.map((r, i) => (
              <g key={i}>
                <path
                  d={`${line(r, (p) => p.pred!.p90)}${[...r].reverse().map((p) => `L${X(p.x).toFixed(1)},${Y(p.pred!.p10).toFixed(1)}`).join("")}Z`}
                  fill="var(--primary)"
                  opacity="0.16"
                />
                <path d={line(r, (p) => p.pred!.mean)} fill="none" stroke="var(--primary)" strokeWidth="2" strokeLinejoin="round" />
                {r.length === 1 && <circle cx={X(r[0].x)} cy={Y(r[0].pred!.mean)} r="2.5" fill="var(--primary)" />}
              </g>
            ))}
            <path d={line(pts, (p) => p.score)} fill="none" stroke="var(--muted-foreground)" strokeWidth="2" strokeLinejoin="round" />
            {h && (
              <g pointerEvents="none">
                <line x1={X(h.x)} x2={X(h.x)} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--foreground)" strokeOpacity="0.35" strokeWidth="1" />
                {h.pred && <circle cx={X(h.x)} cy={Y(h.pred.mean)} r="4" fill="var(--primary)" stroke="var(--background)" strokeWidth="2" />}
                <circle cx={X(h.x)} cy={Y(h.score)} r="4" fill="var(--muted-foreground)" stroke="var(--background)" strokeWidth="2" />
              </g>
            )}
          </svg>
        )}
        {h && (
          <div
            className="pointer-events-none absolute top-1 z-10 w-max rounded-md border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-md"
            style={X(h.x) > w / 2 ? { right: w - X(h.x) + 10 } : { left: X(h.x) + 10 }}
          >
            <div className="mb-0.5 flex items-center gap-1.5 text-muted-foreground">
              <span className="size-[7px] rounded-full" style={{ background: typeFill(h.type) }} />
              T{h.turn} {TURN_SHORT[h.type] ?? "?"} · {h.move ? `${h.move}手後` : "開始"}{h.last && (view.done ? " · 終了" : " · 現在")}
            </div>
            {h.pred ? (
              <>
                <div className="flex justify-between gap-4">
                  <span className="text-muted-foreground">予測</span>
                  <span className="font-semibold tabular-nums">{fmt(h.pred.mean)}</span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-muted-foreground">p10–p90</span>
                  <span className="tabular-nums">
                    {fmt(h.pred.p10)}–{fmt(h.pred.p90)}
                  </span>
                </div>
                {h.pred.se != null && (
                  <div className="flex justify-between gap-4">
                    <span className="text-muted-foreground">平均の誤差</span>
                    <span className="tabular-nums">±{fmt(h.pred.se)}</span>
                  </div>
                )}
                {h.pred.name && (
                  <div className="flex justify-between gap-4">
                    <span className="text-muted-foreground">おすすめ</span>
                    <span>{h.pred.name}</span>
                  </div>
                )}
              </>
            ) : (
              <div className="text-muted-foreground">未計算</div>
            )}
            <div className="flex justify-between gap-4">
              <span className="text-muted-foreground">スコア</span>
              <span className="tabular-nums">{fmt(h.score)}</span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
