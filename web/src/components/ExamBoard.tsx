import { Crown, LoaderCircle, Package, Play, Zap } from "lucide-react";
import type { ReactNode } from "react";
import { CardIcon } from "@/components/ExamSetup";
import { CostPill, LimitPill, RuleBody, RuleCard, StatusChip, WithSource } from "@/components/RuleView";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { Action, ExamView, HandCard, Ranking } from "@/lib/exam";
import { CARD_TYPE, FLAG, STANCE, type StageItem, TURN_SHORT, TURN_STATUS, buffInfo, isStatus, n, statusLabel } from "@/lib/rules";
import { cn } from "@/lib/utils";

/**
 * The emulator's battle board, Finder-style: a status strip of key/values, statuses as tags (a dot and
 * a word), the hand as a list view with the solver's ranking in its columns, and a preview pane with
 * the selected card's rule. Game-facing words are the game's; rules render through RuleView.
 */

const compactNum = new Intl.NumberFormat("ja-JP", { notation: "compact", maximumFractionDigits: 1 });
/** A score for display: grouped digits, compact (978億) from 10 digits on so a misread fits its column, — when not finite. */
export const fmt = (v: number) =>
  !Number.isFinite(v) ? "—" : Math.abs(v) >= 1e9 ? compactNum.format(v) : Math.round(v).toLocaleString();

const TYPE_DOT: Record<string, string> = { vo: "bg-vo", da: "bg-da", vi: "bg-vi" };

function KV({ k, children }: { k: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
      <span className="text-muted-foreground">{k}</span>
      <span className="tabular-nums">{children}</span>
    </span>
  );
}

/** Score, turn and multiplier, 体力 and 元気, plays left, pass rank: one line of key/values. */
export function StatusStrip({ view, predicted }: { view: ExamView; predicted: { mean: number; p10?: number | null; p90?: number | null } | null }) {
  const cur = view.current_type ?? "";
  const mult = view.turns[view.turn - 1]?.mult;
  const pct = view.max_stamina ? Math.max(0, Math.min(100, (view.stamina / view.max_stamina) * 100)) : 0;
  return (
    <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1.5 text-[13px]">
      <KV k="スコア">
        <span className="text-base font-semibold">{fmt(view.score)}</span>
      </KV>
      {predicted != null && (
        <KV k="予測">
          {fmt(predicted.mean)}
          {predicted.p10 != null && predicted.p90 != null && (
            <span className="text-xs text-muted-foreground">
              {" "}
              {fmt(predicted.p10)}–{fmt(predicted.p90)}
            </span>
          )}
        </KV>
      )}
      <KV k="ターン">
        {view.done ? (
          "終了"
        ) : (
          <span className="inline-flex items-center gap-1.5">
            {view.turn}/{view.max_turns}
            <span aria-hidden className={cn("size-[7px] rounded-full", TYPE_DOT[cur] ?? "bg-muted-foreground")} />
            {TURN_SHORT[cur] ?? "?"} ×{n(mult)}
          </span>
        )}
      </KV>
      <KV k="体力">
        <span className="inline-flex items-center gap-1.5">
          {view.stamina}
          <span className="text-muted-foreground">/{view.max_stamina}</span>
          <span className="h-1 w-14 overflow-hidden rounded-full bg-secondary">
            <span className={cn("block h-full", pct < 25 ? "bg-destructive" : "bg-st-stamina")} style={{ width: `${pct}%` }} />
          </span>
        </span>
      </KV>
      <KV k="元気">{view.genki}</KV>
      {!view.done && <KV k="残り">{view.plays_left}</KV>}
      <KV k="合格">{view.pass_rank}位</KV>
    </div>
  );
}

/** One status from view.statuses as a tag: amounts, turns (好調, turn buffs), % or 回. */
function StatusTag({ k, v, level }: { k: string; v: number | string | boolean | null; level: number | null }) {
  if (k === "stance") return <StatusChip res={String(v)} label={`${STANCE[String(v)] ?? v}${level && level > 1 ? `${level}段階目` : ""}`} />;
  if (typeof v !== "number") return null;
  const b = buffInfo(k);
  const unit = isStatus(k)
    ? TURN_STATUS.has(k)
      ? "ターン"
      : ""
    : b.pct
      ? "%"
      : b.count || k === "cost_cut" || k.startsWith("add_") || b.ja === k
        ? ""
        : "ターン";
  return (
    <StatusChip
      res={k}
      tone={isStatus(k) ? k : (b.res ?? (b.bad ? "bad" : "debuff"))}
      label={statusLabel(k)}
      vals={unit === "ターン" ? { turns: v } : b.count ? { count: v } : { value: v, pct: unit === "%" }}
    >
      <span className="font-semibold tabular-nums">{n(v)}</span>
      {unit && <span className="text-muted-foreground">{unit}</span>}
    </StatusChip>
  );
}

export function StatusTags({ statuses }: { statuses: ExamView["statuses"] }) {
  const entries = Object.entries(statuses).filter(([k, v]) => k !== "stance_level" && v !== 0 && v !== null && v !== false && v !== "");
  if (!entries.length) return null;
  const level = typeof statuses.stance_level === "number" ? statuses.stance_level : null;
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px]" aria-label="ステータス">
      {entries.map(([k, v]) => (
        <StatusTag key={k} k={k} v={v} level={level} />
      ))}
    </div>
  );
}

/** Preview deltas other than score, as tags. */
function Deltas({ preview }: { preview: HandCard["preview"] }) {
  const out: [string, number | string][] = [];
  const st = Number(preview.stamina ?? 0);
  const gk = Number(preview.genki ?? 0);
  if (st) out.push(["stamina", st]);
  if (gk) out.push(["genki", gk]);
  const s = preview.statuses;
  if (s instanceof Object)
    for (const [k, v] of Object.entries(s)) if (v !== 0 && v !== null && v !== "" && k !== "stance_level") out.push([k, typeof v === "number" ? v : String(v)]);
  return (
    <span className="flex flex-wrap gap-x-2.5 gap-y-0.5">
      {out.map(([k, v]) =>
        k === "stance" ? (
          <StatusChip key={k} res={String(v)} label={`→${STANCE[String(v)] ?? v}`} />
        ) : (
          <StatusChip key={k} res={k} tone={isStatus(k) ? k : (buffInfo(k).res ?? "debuff")} label={statusLabel(k)}>
            <span className={cn("tabular-nums", typeof v === "number" && v < 0 && "text-destructive")}>
              {typeof v === "number" && v > 0 ? "+" : ""}
              {typeof v === "number" ? n(v) : v}
            </span>
          </StatusChip>
        ),
      )}
    </span>
  );
}

/** A hand row's スコア: the immediate gain, and under it in brackets the gain by this turn's end when that differs. */
function ScoreGain({ gain, endGain, on }: { gain: number; endGain: number | null; on: boolean }) {
  const sign = (v: number) => (v < 0 ? fmt(v) : `+${fmt(v)}`);
  if (endGain == null || endGain === gain) return <span className="block truncate">{sign(gain)}</span>;
  return (
    <span className="flex min-w-0 flex-col items-end leading-tight">
      <span className="max-w-full truncate">{sign(gain)}</span>
      <Tooltip>
        <TooltipTrigger asChild>
          <span className={cn("max-w-full truncate text-[11px]", on ? "text-primary-foreground/80" : "text-muted-foreground")}>
            ({sign(endGain)})
          </span>
        </TooltipTrigger>
        <TooltipContent>ターン終了時まで</TooltipContent>
      </Tooltip>
    </span>
  );
}

/** A card's type and flags as one muted line: アクティブ · レッスン中1回 · 重複不可. */
function meta(rule: NonNullable<HandCard["rule"]>): string {
  return [rule.type ? (CARD_TYPE[rule.type] ?? rule.type) : "", ...rule.flags.map((f) => FLAG[f] ?? f)].filter(Boolean).join(" · ");
}

const COLS =
  "grid grid-cols-[1.25rem_minmax(10rem,1.6fr)_6rem_4.5rem_minmax(7rem,2fr)_5.5rem_1.75rem] @max-[41rem]:grid-cols-[1.25rem_minmax(7rem,1fr)_4rem_5rem_1.75rem] items-center gap-x-3";

/**
 * A play's outcome spread on the hand's shared scale: a track from p10 to p90 of its rollouts' final
 * scores with the mean as a tick, so two plays with the same mean but different risk look different.
 */
function RangeBar({ lo, mean, hi, se, scale, on }: { lo: number; mean: number; hi: number; se?: number | null; scale: { lo: number; hi: number }; on: boolean }) {
  const span = Math.max(1, scale.hi - scale.lo);
  const at = (v: number) => `${Math.max(0, Math.min(100, ((v - scale.lo) / span) * 100))}%`;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="relative mt-0.5 block h-1.5 w-full" aria-label={`p10 ${fmt(lo)} – p90 ${fmt(hi)}`}>
          <span className={cn("absolute inset-x-0 top-1/2 h-px -translate-y-1/2", on ? "bg-primary-foreground/25" : "bg-border")} />
          <span
            className={cn("absolute top-1/2 h-[3px] -translate-y-1/2 rounded-full", on ? "bg-primary-foreground/60" : "bg-primary/35")}
            style={{ left: at(lo), width: `calc(${at(hi)} - ${at(lo)})` }}
          />
          <span
            className={cn("absolute top-0 h-1.5 w-0.5 -translate-x-1/2 rounded-full", on ? "bg-primary-foreground" : "bg-primary")}
            style={{ left: at(mean) }}
          />
        </span>
      </TooltipTrigger>
      <TooltipContent className="tabular-nums">
        p10–p90 {fmt(lo)}–{fmt(hi)}
        {se != null && ` · 平均 ±${fmt(se)}`}
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * The hand as a Finder list view. Click selects a playable row (the preview pane shows its rule); with `onPlay`,
 * double-click or the row's play button plays it, and without it the list is read-only and any row can be
 * selected. The solver's expected final score and gap to the best fill the 期待 column; スキップ is the last
 * row. `played` tags the play the player made (an assist showing a real battle).
 */
export function HandList({
  view,
  ranking,
  selected,
  busy = false,
  onSelect,
  onPlay,
  played,
  waiting,
}: {
  view: ExamView;
  ranking: Ranking | null;
  selected: number | "skip" | null;
  busy?: boolean;
  onSelect: (a: number | "skip") => void;
  onPlay?: (a: Action) => void;
  played?: Action | null;
  waiting?: string;
}) {
  const stat = new Map(ranking?.ranked.map((r, i) => [r.action, { ...r, rank: i }]));
  const best = ranking?.ranked[0]?.mean ?? null;
  // One scale for every row's range bar, so rows compare by position and width.
  const lows = ranking?.ranked.flatMap((r) => (r.p10 != null ? [r.p10] : [])) ?? [];
  const highs = ranking?.ranked.flatMap((r) => (r.p90 != null ? [r.p90] : [])) ?? [];
  const scale = lows.length ? { lo: Math.min(...lows), hi: Math.max(...highs) } : null;
  const rows: { key: number | "skip"; card: HandCard | null }[] = [
    ...view.hand.map((c) => ({ key: c.inst, card: c })),
    { key: "skip", card: null },
  ];
  return (
    <div role="listbox" aria-label="手札" className="@container flex flex-col overflow-hidden rounded-md border text-[13px]">
      <div className={cn(COLS, "h-7 border-b bg-secondary/60 px-2 text-[11px] text-muted-foreground")}>
        <span />
        <span>名前</span>
        <span className="@max-[41rem]:hidden">コスト</span>
        <span className="text-right">スコア</span>
        <span className="@max-[41rem]:hidden">変化</span>
        <span className="text-right">期待</span>
        <span />
      </div>
      {rows.map(({ key, card }, i) => {
        const r = stat.get(key);
        const on = selected === key;
        const playable = !view.turn_over && (card ? card.playable : !view.done);
        const gain = card ? card.preview.score_gain : 0;
        const endGain = card?.preview.turn_end_gain ?? null;
        return (
          <div
            key={key}
            role="option"
            aria-selected={on}
            aria-disabled={!playable}
            onClick={() => (playable || !onPlay) && onSelect(key)}
            onDoubleClick={() => playable && !busy && onPlay?.(key)}
            className={cn(
              COLS,
              "min-h-12 cursor-default px-2 py-1 select-none even:bg-stripe",
              on && "!bg-primary text-primary-foreground",
              !playable && !on && "text-muted-foreground",
              view.turn_over && !on && "opacity-60",
            )}
          >
            <span className={cn("text-[11px] tabular-nums", on ? "text-primary-foreground/80" : "text-muted-foreground")}>
              {r?.rank === 0 ? (
                <Crown className={cn("size-3.5", on ? "text-primary-foreground" : "text-primary")} aria-label="おすすめ" />
              ) : card ? (
                i + 1
              ) : (
                "S"
              )}
            </span>
            <span className="flex min-w-0 items-center gap-2">
              {card ? (
                <CardIcon src={card.icon} name={card.name} className={cn("size-10 @max-[41rem]:size-9", !playable && !view.turn_over && "opacity-50 grayscale")} />
              ) : (
                <span className="size-10 shrink-0 @max-[41rem]:size-9" />
              )}
              <span className="flex min-w-0 flex-col leading-tight">
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className={cn("truncate", r?.rank === 0 && "font-semibold")}>{card ? card.name : "スキップ"}</span>
                  {played === key && (
                    <span
                      className={cn(
                        "shrink-0 rounded-sm border px-1 text-[10px] leading-4",
                        on ? "border-primary-foreground/50 text-primary-foreground" : "border-primary/40 text-primary",
                      )}
                    >
                      実行
                    </span>
                  )}
                </span>
                {card?.rule && meta(card.rule) && (
                  <span className={cn("truncate text-[11px]", on ? "text-primary-foreground/80" : "text-muted-foreground")}>{meta(card.rule)}</span>
                )}
              </span>
            </span>
            <span className={cn("text-xs @max-[41rem]:hidden", on && "[&_*]:!text-primary-foreground")}>
              {card?.rule ? <CostPill cost={card.rule.cost} current={Number.isFinite(Number(card.cost)) ? Number(card.cost) : null} /> : null}
            </span>
            <span className="min-w-0 text-right tabular-nums">
              {card && !view.turn_over ? (
                card.playable ? (
                  <ScoreGain gain={gain} endGain={endGain} on={on} />
                ) : (
                  "不可"
                )
              ) : (
                ""
              )}
            </span>
            <span className={cn("text-xs @max-[41rem]:hidden", on && "[&_*]:!text-primary-foreground")}>
              {card?.playable && !view.turn_over && <Deltas preview={card.preview} />}
            </span>
            <span className="min-w-0 text-right tabular-nums">
              {r && (
                <span className="flex min-w-0 flex-col leading-tight">
                  <span className={cn("truncate", r.rank === 0 && "font-semibold")}>{fmt(r.mean)}</span>
                  {best != null && r.rank > 0 && (
                    <span className={cn("truncate text-[11px]", on ? "text-primary-foreground/80" : "text-destructive")}>{fmt(r.mean - best)}</span>
                  )}
                  {scale && r.p10 != null && r.p90 != null && (
                    <RangeBar lo={r.p10} mean={r.mean} hi={r.p90} se={r.se} scale={scale} on={on} />
                  )}
                </span>
              )}
            </span>
            <span className="flex justify-end">
              {onPlay && (
              <Button
                size="icon-xs"
                variant="ghost"
                aria-label={card ? `${card.name}を使う` : "スキップ"}
                disabled={!playable || busy}
                onClick={(e) => {
                  e.stopPropagation();
                  onPlay(key);
                }}
                className={cn(on && "text-primary-foreground hover:bg-primary-foreground/15 hover:text-primary-foreground")}
              >
                <Play />
              </Button>
              )}
            </span>
          </div>
        );
      })}
      {!ranking && waiting && (
        <div className="flex h-6 items-center gap-1.5 border-t px-2 text-[11px] text-muted-foreground" role="status">
          <LoaderCircle className="size-3 animate-spin motion-reduce:animate-none" />
          {waiting}
        </div>
      )}
      {ranking && (
        <div className="flex h-6 items-center border-t px-2 text-[11px] text-muted-foreground tabular-nums">
          {ranking.ranked.reduce((a, r) => a + (Number.isFinite(r.rollouts) ? r.rollouts : 0), 0).toLocaleString()} rollouts
          {ranking.took > 0 && ` · ${ranking.took.toFixed(2)} s`}
          {ranking.precomputed && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span className="ml-auto flex items-center gap-1 text-primary">
                  <Zap className={cn("size-3", ranking.precomputed.refining && "animate-pulse motion-reduce:animate-none")} />
                  事前計算
                </span>
              </TooltipTrigger>
              <TooltipContent className="tabular-nums">
                {ranking.precomputed.searched.toFixed(1)} s 探索 · {ranking.precomputed.age.toFixed(1)} s 前
                {ranking.precomputed.refining && " · 追加探索中"}
              </TooltipContent>
            </Tooltip>
          )}
        </div>
      )}
    </div>
  );
}

/** Finder's preview pane for the selected hand card: icon, name, then its rule. */
export function CardPreview({ card }: { card: HandCard }) {
  return (
    <div className="flex gap-3 rounded-md border p-3">
      <CardIcon src={card.icon} name={card.name} className="size-12" />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <span className="text-[13px] font-semibold">{card.name}</span>
        {card.rule ? (
          <RuleCard card={card.rule} current={Number.isFinite(Number(card.cost)) ? Number(card.cost) : null} />
        ) : (
          <ul className="text-xs">
            {card.effects.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function limits(it: StageItem): (number | null)[] {
  return it.rules.flatMap((r) => (r.do === "trigger" && r.limit != null ? [r.limit] : []));
}

/** The stage's P items as inspector rows: icon, name, uses left, then the rule. */
export function ItemList({ items }: { items: StageItem[] }) {
  return (
    <div className="flex flex-col divide-y">
      {items.map((it, i) => {
        const lim = limits(it);
        const spent = it.uses_left.length > 0 && it.uses_left.every((x) => x === 0);
        return (
          <div key={i} className={cn("flex flex-col gap-1.5 py-2 first:pt-0 last:pb-0", spent && "opacity-50")}>
            <div className="flex items-center gap-2">
              {it.icon ? (
                <CardIcon src={it.icon} name={it.name ?? ""} className="size-6" />
              ) : (
                <Package className="size-5 text-muted-foreground" />
              )}
              <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{it.name ?? "Pアイテム"}</span>
              {it.uses_left.length === 1 && <LimitPill limit={lim[0]} left={it.uses_left[0]} />}
            </div>
            <WithSource source={[it.text]} ruleText={it.rule_text}>
              <RuleBody rules={it.rules} left={it.uses_left.length > 1 ? it.uses_left : undefined} />
            </WithSource>
          </div>
        );
      })}
    </div>
  );
}
