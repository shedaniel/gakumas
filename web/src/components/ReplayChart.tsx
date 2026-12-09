import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { fmt } from "@/components/ExamBoard";
import { TURN_SHORT } from "@/lib/rules";
import type { ReplayStep } from "@/lib/replays";

const H = 150;
const PAD = { top: 8, right: 10, bottom: 16 };
const GAME = "var(--foreground)";
const ENGINE = "var(--primary)";
const RESUME = "var(--warning)";
const MISS = "var(--destructive)";
const typeFill = (t: string) => (t === "vo" || t === "da" || t === "vi" ? `var(--${t})` : "var(--muted-foreground)");
const compact = new Intl.NumberFormat("ja-JP", { notation: "compact", maximumFractionDigits: 1 });

function niceStep(top: number) {
  const p = 10 ** Math.floor(Math.log10(Math.max(top / 4, 1)));
  return [1, 2, 2.5, 5, 10, 20].map((m) => m * p).find((s) => Math.ceil(top / s) <= 5) ?? top;
}

type Point = {
  step: number;
  x: number;
  turn: number;
  type: string;
  game: number | null;
  engine: number;
  card: string | null;
  missed: boolean;
};

/** Each step on a turn axis: a turn is one unit wide and its plays share it evenly. */
function place(steps: ReplayStep[]): Point[] {
  const count = new Map<number, number>();
  for (const s of steps) count.set(s.turn, (count.get(s.turn) ?? 0) + 1);
  const seen = new Map<number, number>();
  return steps.map((s, i) => {
    const k = seen.get(s.turn) ?? 0;
    seen.set(s.turn, k + 1);
    return {
      step: i,
      x: s.turn - 1 + k / (count.get(s.turn) ?? 1),
      turn: s.turn,
      type: s.type ?? "?",
      game: s.hud.score ?? null,
      engine: s.engine.before,
      card: s.card ?? null,
      missed: s.landed === false,
    };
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

const diffPct = (engine: number, game: number | null) => (game ? `${engine >= game ? "+" : ""}${(((engine - game) / game) * 100).toFixed(1)}%` : "—");

/**
 * The real battle against its replay: the HUD score read before each play (solid, a dot per read; misreads
 * dropped) and the engine's score at the same point (dashed), on a turn axis with each turn's type along the
 * bottom. The engine's line ends on its final score at the last turn's end, the game's on the result screen's
 * score when the trace has one. Resumes are amber rules, taps that did not land red ticks on the axis. The
 * current step is a rule; hover for numbers, click to jump there.
 */
export function ReplayChart({
  steps,
  turns,
  final,
  gameFinal = null,
  resumes = [],
  current,
  onSeek,
}: {
  steps: ReplayStep[];
  turns: { type: string }[];
  final: number | null;
  /** The game's final score from the result screen. */
  gameFinal?: number | null;
  /** Steps a resume mark sits before. */
  resumes?: number[];
  current: number;
  onSeek: (step: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  const [hoverX, setHoverX] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    setW(Math.round(el.getBoundingClientRect().width));
    return () => ro.disconnect();
  }, []);

  const pts = useMemo(() => place(steps), [steps]);
  const nTurns = Math.max(1, turns.length, ...pts.map((p) => p.turn));
  const ends = final != null ? [...pts.map((p) => ({ x: p.x, y: p.engine })), { x: nTurns, y: final }] : pts.map((p) => ({ x: p.x, y: p.engine }));
  const reads = pts.filter((p) => p.game != null);
  const gameLine = [...reads.map((p) => ({ x: p.x, y: p.game! })), ...(gameFinal != null ? [{ x: nTurns, y: gameFinal }] : [])];
  const top = Math.max(1, ...ends.map((e) => (Number.isFinite(e.y) ? e.y : 0)), ...gameLine.map((p) => p.y));
  const tick = niceStep(top * 1.04);
  const yMax = Math.ceil((top * 1.04) / tick) * tick;
  const ticks = Array.from({ length: Math.round(yMax / tick) + 1 }, (_, i) => i * tick);
  const left = Math.max(34, 10 + 7 * Math.max(...ticks.map((t) => compact.format(t).length)));
  const pw = Math.max(1, w - left - PAD.right);
  const ph = H - PAD.top - PAD.bottom;
  const X = (x: number) => left + (x / nTurns) * pw;
  const Y = (y: number) => PAD.top + ph - (Math.min(y, yMax) / yMax) * ph;
  const line = (ps: { x: number; y: number }[]) => ps.map((p, i) => `${i ? "L" : "M"}${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join("");

  const hover = hoverX == null ? null : pts.reduce<Point | null>((b, p) => (!b || Math.abs(p.x - hoverX) < Math.abs(b.x - hoverX) ? p : b), null);
  const at = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return ((e.clientX - r.left - left) / pw) * nTurns;
  };
  const cur = pts[current];
  const hx = hover ? X(hover.x) : 0;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <Swatch>
            <line x1="0" y1="5" x2="16" y2="5" stroke={GAME} strokeWidth="2" />
            <circle cx="8" cy="5" r="2.5" fill={GAME} />
          </Swatch>
          実際 (HUD)
        </span>
        <span className="flex items-center gap-1.5">
          <Swatch>
            <line x1="0" y1="5" x2="16" y2="5" stroke={ENGINE} strokeWidth="2" strokeDasharray="4 2" />
          </Swatch>
          エンジン
        </span>
      </div>
      <div ref={box} className="relative" style={{ height: H }}>
        {w > 0 && (
          <svg
            width={w}
            height={H}
            className="block cursor-pointer touch-pan-y select-none"
            role="img"
            aria-label="実際とエンジンのスコア"
            onPointerMove={(e) => setHoverX(at(e))}
            onPointerLeave={() => setHoverX(null)}
            onPointerDown={(e) => {
              const x = at(e);
              const p = pts.reduce<Point | null>((b, q) => (!b || Math.abs(q.x - x) < Math.abs(b.x - x) ? q : b), null);
              if (p) onSeek(p.step);
            }}
          >
            {ticks.map((t) => (
              <g key={t}>
                <line x1={left} x2={w - PAD.right} y1={Y(t)} y2={Y(t)} stroke="var(--border)" strokeWidth="1" />
                <text x={left - 6} y={Y(t)} dy="0.32em" textAnchor="end" className="fill-muted-foreground text-[10px] tabular-nums">
                  {compact.format(t)}
                </text>
              </g>
            ))}
            {Array.from({ length: nTurns }, (_, i) => (
              <g key={i}>
                {i > 0 && <line x1={X(i)} x2={X(i)} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--border)" strokeWidth="1" strokeDasharray="2 3" />}
                <rect
                  x={X(i) + 1}
                  y={H - PAD.bottom + 5}
                  width={Math.max(1, pw / nTurns - 2)}
                  height={3}
                  rx={1.5}
                  fill={typeFill(turns[i]?.type ?? "?")}
                  opacity={cur && i === cur.turn - 1 ? 1 : 0.55}
                >
                  <title>{`T${i + 1} ${TURN_SHORT[turns[i]?.type ?? "?"] ?? "?"}`}</title>
                </rect>
              </g>
            ))}
            {cur && <line x1={X(cur.x)} x2={X(cur.x)} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--primary)" strokeOpacity="0.5" strokeWidth="2" />}
            <path d={line(ends)} fill="none" stroke={ENGINE} strokeWidth="2" strokeDasharray="4 2" strokeLinejoin="round" />
            {resumes.map((i) =>
              pts[i] ? (
                <g key={`r${i}`}>
                  <line x1={X(pts[i].x)} x2={X(pts[i].x)} y1={PAD.top} y2={H - PAD.bottom} stroke={RESUME} strokeWidth="1.5" strokeDasharray="3 2" />
                  <path d={`M${X(pts[i].x) - 4},${PAD.top - 1}h8l-4,5z`} fill={RESUME}>
                    <title>{`再開 T${pts[i].turn}`}</title>
                  </path>
                </g>
              ) : null,
            )}
            {pts
              .filter((p) => p.missed)
              .map((p) => (
                <path key={`m${p.step}`} d={`M${X(p.x)},${H - PAD.bottom - 1}l-3.5,-6h7z`} fill={MISS}>
                  <title>{`ミス ${p.step + 1}手目${p.card ? ` ${p.card}` : ""}`}</title>
                </path>
              ))}
            <path d={line(gameLine)} fill="none" stroke={GAME} strokeWidth="2" strokeLinejoin="round" />
            {gameFinal != null && (
              <circle cx={X(nTurns)} cy={Y(gameFinal)} r="3.5" fill="var(--background)" stroke={GAME} strokeWidth="2">
                <title>{`結果 ${fmt(gameFinal)}`}</title>
              </circle>
            )}
            {reads.map((p) => (
              <circle key={p.step} cx={X(p.x)} cy={Y(p.game!)} r={p.step === current ? 3.5 : 2} fill={GAME} />
            ))}
            {cur && <circle cx={X(cur.x)} cy={Y(cur.engine)} r="3.5" fill={ENGINE} stroke="var(--background)" strokeWidth="1.5" />}
            {hover && <line x1={hx} x2={hx} y1={PAD.top} y2={H - PAD.bottom} stroke="var(--foreground)" strokeOpacity="0.3" strokeWidth="1" pointerEvents="none" />}
          </svg>
        )}
        {hover && (
          <div
            className="pointer-events-none absolute top-1 z-10 w-max rounded-md border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-md"
            style={hx > w / 2 ? { right: w - hx + 10 } : { left: hx + 10 }}
          >
            <div className="mb-0.5 flex items-center gap-1.5 text-muted-foreground">
              <span className="size-[7px] rounded-full" style={{ background: typeFill(hover.type) }} />
              T{hover.turn} {TURN_SHORT[hover.type] ?? "?"} · {hover.step + 1}手目{hover.card ? ` · ${hover.card === "SKIP" ? "スキップ" : hover.card}` : ""}
            </div>
            <Row k="実際">{hover.game != null ? fmt(hover.game) : "—"}</Row>
            <Row k="エンジン">{fmt(hover.engine)}</Row>
            <Row k="差">{diffPct(hover.engine, hover.game)}</Row>
            {hover.missed && <div className="mt-0.5 text-destructive">ミス</div>}
          </div>
        )}
      </div>
    </div>
  );
}
