import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { fmt } from "@/components/ExamBoard";
import type { ExamView, Projection, TimelinePoint } from "@/lib/exam";
import { TURN_SHORT } from "@/lib/rules";
import { useStored } from "@/lib/storage";

const H = 140;
const PAD = { top: 8, right: 8, bottom: 16 };
/** A turn type's token colour; "?" and anything else is muted. */
const typeFill = (t: string) => (t === "vo" || t === "da" || t === "vi" ? `var(--${t})` : "var(--muted-foreground)");
const compact = new Intl.NumberFormat("ja-JP", { notation: "compact", maximumFractionDigits: 1 });
const CALIB = "var(--chart-5)";

/** The smallest round tick step (1, 2, 2.5 or 5 × 10ⁿ) that covers `top` in at most 5 steps. */
function niceStep(top: number) {
  const p = 10 ** Math.floor(Math.log10(Math.max(top / 4, 1)));
  return [1, 2, 2.5, 5, 10, 20].map((m) => m * p).find((s) => Math.ceil(top / s) <= 5) ?? top;
}

type Placed = TimelinePoint & { x: number; last: boolean };
type FanPoint = Projection["turns"][number] & { x: number };
type Hit = { kind: "past"; p: Placed } | { kind: "future"; f: FanPoint };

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

function Swatch({ children }: { children: ReactNode }) {
  return (
    <svg width="16" height="10" aria-hidden className="shrink-0">
      {children}
    </svg>
  );
}

function Row({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-muted-foreground">{k}</span>
      <span className="tabular-nums">{children}</span>
    </div>
  );
}

/**
 * A fan chart on a turn axis. Left of now, the score so far (solid). Right of now, the projected score at
 * each turn end for the recommended play (`view.projection`): the median and p25–p75 / p10–p90 bands, which
 * widen with the turns left and end at the final-score distribution. The thin dashed line is each move's
 * predicted final score (予測最終スコアの推移) inside a light outlined band of that prediction's p10–p90,
 * toggled from its legend entry (kept per browser). It is a calibration check: it rises over a battle because the
 * rollouts play weaker than the search. Each turn's type runs along the bottom; hover or tap for numbers.
 */
export function ScoreTimeline({ view, yFloor = 0 }: { view: ExamView; yFloor?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  const [hoverX, setHoverX] = useState<number | null>(null);
  const [calib, setCalib] = useStored("exam.chart.calib", true);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    setW(Math.round(el.getBoundingClientRect().width));
    return () => ro.disconnect();
  }, []);

  const pts = useMemo(() => place(view), [view]);
  const now = pts[pts.length - 1];
  const proj = !view.done && now ? view.projection : null;
  // The fan starts at the current score (no spread yet) and has one point per turn end ahead.
  const fan: FanPoint[] = proj
    ? [
        { turn: now.turn, x: now.x, p10: now.score, p25: now.score, p50: now.score, p75: now.score, p90: now.score },
        ...proj.turns.map((t) => ({ ...t, x: t.turn })),
      ]
    : [];
  const final = proj?.turns[proj.turns.length - 1] ?? null;
  const latest = [...pts].reverse().find((p) => p.pred)?.pred ?? null;
  const top = Math.max(
    1,
    Number.isFinite(yFloor) ? yFloor : 0,
    ...pts.map((p) => Math.max(p.score, calib ? (p.pred?.p90 ?? 0) : 0)),
    ...fan.map((f) => f.p90),
  );
  const step = niceStep(top * 1.04);
  const yMax = Math.ceil((top * 1.04) / step) * step;
  const turns = Math.max(1, view.max_turns);
  const ticks = Array.from({ length: Math.round(yMax / step) + 1 }, (_, i) => i * step);
  const left = Math.max(34, 10 + 7 * Math.max(...ticks.map((t) => compact.format(t).length)));
  const pw = Math.max(1, w - left - PAD.right);
  const ph = H - PAD.top - PAD.bottom;
  const X = (x: number) => left + (x / turns) * pw;
  const Y = (y: number) => PAD.top + ph - (y / yMax) * ph;
  const path = <T extends { x: number }>(ps: T[], f: (p: T) => number) =>
    ps.map((p, i) => `${i ? "L" : "M"}${X(p.x).toFixed(1)},${Y(f(p)).toFixed(1)}`).join("");
  const band = (lo: (f: FanPoint) => number, hi: (f: FanPoint) => number) =>
    `${path(fan, hi)}${[...fan].reverse().map((f) => `L${X(f.x).toFixed(1)},${Y(lo(f)).toFixed(1)}`).join("")}Z`;
  // Runs of consecutive searched moves: the calibration line breaks where a move was not searched.
  const runs: Placed[][] = [];
  pts.forEach((p, i) => {
    if (!p.pred) return;
    if (i > 0 && pts[i - 1].pred && runs.length) runs[runs.length - 1].push(p);
    else runs.push([p]);
  });

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    setHoverX(((e.clientX - r.left - left) / pw) * turns);
  };
  const hits: Hit[] = [...pts.map((p) => ({ kind: "past", p }) as Hit), ...fan.slice(1).map((f) => ({ kind: "future", f }) as Hit)];
  const at = (h: Hit) => (h.kind === "past" ? h.p.x : h.f.x);
  const hover = hoverX == null ? null : hits.reduce<Hit | null>((b, h) => (!b || Math.abs(at(h) - hoverX) < Math.abs(at(b) - hoverX) ? h : b), null);
  const hx = hover ? X(hover.kind === "past" ? hover.p.x : hover.f.x) : 0;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-[13px]">
        <span className="text-muted-foreground">予測スコア</span>
        {final ? (
          <span className="tabular-nums">
            <b className="font-semibold">{fmt(final.p50)}</b>
            <span className="text-xs text-muted-foreground">
              {" "}
              {fmt(final.p10)}–{fmt(final.p90)}
            </span>
          </span>
        ) : (
          latest && <b className="font-semibold tabular-nums">{fmt(latest.mean)}</b>
        )}
        <span className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
          <span className="flex items-center gap-1.5">
            <Swatch>
              <line x1="0" y1="5" x2="16" y2="5" stroke="var(--muted-foreground)" strokeWidth="2" />
            </Swatch>
            スコア
          </span>
          <span className="flex items-center gap-1.5">
            <Swatch>
              <rect x="0" y="0" width="16" height="10" rx="2" fill="var(--primary)" opacity="0.12" />
              <rect x="0" y="2.5" width="16" height="5" fill="var(--primary)" opacity="0.2" />
              <line x1="0" y1="5" x2="16" y2="5" stroke="var(--primary)" strokeWidth="2" />
            </Swatch>
            予測 p10–p90
          </span>
          <button
            type="button"
            aria-pressed={calib}
            onClick={() => setCalib(!calib)}
            className="-mx-1 flex items-center gap-1.5 rounded px-1 transition-opacity duration-150 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none aria-[pressed=false]:opacity-45 aria-[pressed=false]:line-through motion-reduce:transition-none"
          >
            <Swatch>
              <rect x="0.5" y="1.5" width="15" height="7" rx="1.5" fill={CALIB} fillOpacity="0.08" stroke={CALIB} strokeOpacity="0.5" strokeDasharray="1.5 1.5" />
              <line x1="0" y1="5" x2="16" y2="5" stroke={CALIB} strokeWidth="1.5" strokeDasharray="3 2" />
            </Swatch>
            予測最終スコアの推移
          </button>
        </span>
      </div>
      <div ref={box} className="relative" style={{ height: H }}>
        {w > 0 && (
          <svg
            width={w}
            height={H}
            className="block touch-pan-y select-none"
            role="img"
            aria-label="スコアと予測"
            onPointerMove={onMove}
            onPointerDown={onMove}
            onPointerLeave={() => setHoverX(null)}
          >
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={w - PAD.right} y1={Y(t)} y2={Y(t)} stroke="var(--border)" strokeWidth="1" />
                <text x={left - 6} y={Y(t)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[10px] tabular-nums">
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
            {fan.length > 1 && (
              <g>
                <path d={band((f) => f.p10, (f) => f.p90)} fill="var(--primary)" opacity="0.12" />
                <path d={band((f) => f.p25, (f) => f.p75)} fill="var(--primary)" opacity="0.2" />
                <path d={path(fan, (f) => f.p50)} fill="none" stroke="var(--primary)" strokeWidth="2" strokeLinejoin="round" />
              </g>
            )}
            {calib &&
              runs.map((r, i) =>
                r.length > 1 ? (
                  <g key={i}>
                    <path
                      d={`${path(r, (p) => p.pred!.p90)}${[...r].reverse().map((p) => `L${X(p.x).toFixed(1)},${Y(p.pred!.p10).toFixed(1)}`).join("")}Z`}
                      fill={CALIB}
                      fillOpacity="0.07"
                      stroke={CALIB}
                      strokeOpacity="0.45"
                      strokeWidth="1"
                      strokeDasharray="1.5 2"
                      strokeLinejoin="round"
                    />
                    <path d={path(r, (p) => p.pred!.mean)} fill="none" stroke={CALIB} strokeWidth="1.5" strokeDasharray="3 2" strokeLinejoin="round" />
                  </g>
                ) : (
                  <g key={i}>
                    <line x1={X(r[0].x)} x2={X(r[0].x)} y1={Y(r[0].pred!.p10)} y2={Y(r[0].pred!.p90)} stroke={CALIB} strokeOpacity="0.45" strokeWidth="1" />
                    <circle cx={X(r[0].x)} cy={Y(r[0].pred!.mean)} r="2" fill={CALIB} />
                  </g>
                ),
              )}
            <path d={path(pts, (p) => p.score)} fill="none" stroke="var(--muted-foreground)" strokeWidth="2" strokeLinejoin="round" />
            {now && <circle cx={X(now.x)} cy={Y(now.score)} r="3" fill="var(--muted-foreground)" />}
            {hover && (
              <g pointerEvents="none">
                <line x1={hx} x2={hx} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--foreground)" strokeOpacity="0.35" strokeWidth="1" />
                {hover.kind === "past" ? (
                  <>
                    {calib && hover.p.pred && <circle cx={hx} cy={Y(hover.p.pred.mean)} r="3.5" fill={CALIB} stroke="var(--background)" strokeWidth="2" />}
                    <circle cx={hx} cy={Y(hover.p.score)} r="4" fill="var(--muted-foreground)" stroke="var(--background)" strokeWidth="2" />
                  </>
                ) : (
                  <circle cx={hx} cy={Y(hover.f.p50)} r="4" fill="var(--primary)" stroke="var(--background)" strokeWidth="2" />
                )}
              </g>
            )}
          </svg>
        )}
        {hover && (
          <div
            className="pointer-events-none absolute top-1 z-10 w-max rounded-md border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-md"
            style={hx > w / 2 ? { right: w - hx + 10 } : { left: hx + 10 }}
          >
            {hover.kind === "past" ? (
              <>
                <div className="mb-0.5 flex items-center gap-1.5 text-muted-foreground">
                  <span className="size-[7px] rounded-full" style={{ background: typeFill(hover.p.type) }} />
                  T{hover.p.turn} {TURN_SHORT[hover.p.type] ?? "?"} · {hover.p.move ? `${hover.p.move}手後` : "開始"}
                  {hover.p.last && (view.done ? " · 終了" : " · 現在")}
                </div>
                <Row k="スコア">{fmt(hover.p.score)}</Row>
                {hover.p.pred ? (
                  <>
                    <Row k="予測最終">{fmt(hover.p.pred.mean)}</Row>
                    <Row k="p10–p90">
                      {fmt(hover.p.pred.p10)}–{fmt(hover.p.pred.p90)}
                    </Row>
                    {hover.p.pred.name && <Row k="おすすめ">{hover.p.pred.name}</Row>}
                  </>
                ) : (
                  <div className="text-muted-foreground">未計算</div>
                )}
              </>
            ) : (
              <>
                <div className="mb-0.5 flex items-center gap-1.5 text-muted-foreground">
                  <span className="size-[7px] rounded-full" style={{ background: typeFill(view.turns[hover.f.turn - 1]?.type ?? "?") }} />
                  T{hover.f.turn} 終了時 · 予測{hover.f.turn === view.max_turns && " (最終)"}
                </div>
                <Row k="中央値">{fmt(hover.f.p50)}</Row>
                <Row k="p25–p75">
                  {fmt(hover.f.p25)}–{fmt(hover.f.p75)}
                </Row>
                <Row k="p10–p90">
                  {fmt(hover.f.p10)}–{fmt(hover.f.p90)}
                </Row>
                {proj?.name && <Row k="この手から">{proj.name}</Row>}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
