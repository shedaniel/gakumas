import { Swords } from "lucide-react";
import { useMemo, useState } from "react";
import { BattleBoard, BattleSide } from "@/components/BattleBoard";
import { Empty, StatusBadge, type Tone } from "@/components/common";
import { ScrollArea } from "@/components/ui/scroll-area";
import { toAction, type Action, type ExamLive } from "@/lib/exam";

const resultTone = (r: string): Tone => (r === "合格" ? "ok" : r === "不合格" || r === "failed" ? "warn" : "muted");
const sourceLabel = (s: string) => (s === "road" ? "Road" : s === "produce" ? "Produce" : s);

/**
 * Where the feed's last message leaves the battle (docs/architecture.md, Exam live feed). The payload has no
 * message kind, so it is read from the history: a `pending` row exists only between `decide` and `played`.
 * - decided: `recommend` ranks the hand in `view` and `played` is about to be tapped.
 * - landed: `played` arrived; `view` is after the play, so the ranking is for a hand that is gone.
 * - searching: `start` or `synced`; the hand is new and the search is running.
 * - over: `end`, or an inactive feed.
 */
type Phase = "decided" | "landed" | "searching" | "over";

function phaseOf(live: ExamLive): Phase {
  if (!live.active) return "over";
  if (live.history.at(-1)?.pending && live.recommend) return "decided";
  return live.recommend ? "landed" : "searching";
}

const FOOTER: Partial<Record<Phase, string>> = { landed: "読み取り中", searching: "探索中" };

/**
 * The battle assist on the Live page: the real battle the agent is playing (the `exam-live` feed), read-only
 * in the Emulator's pieces. While the solver's ranking matches the hand on screen, its top play is crowned and
 * the play made is tagged 実行 and selected until another row is clicked; between plays the hand shows bare
 * with a 探索中 footer, and 予測 holds the last decision's forecast. The side sections show P items, events
 * ahead and the plays so far.
 */
export function LiveBattle({ live }: { live: ExamLive | null }) {
  const view = live?.view ?? null;
  const phase = live ? phaseOf(live) : "over";
  const decided = phase === "decided";
  const ranking = decided ? (live?.recommend ?? null) : null;
  const played = decided ? toAction(live?.played?.action) : null;
  // A click holds until the next decision (or until that card leaves the hand).
  const decision = decided ? `${live?.history.length}:${live?.updated}` : null;
  const [pick, setPick] = useState<{ a: Action; at: string | null } | null>(null);
  const inHand = (a: Action | null) => a === "skip" || (a != null && !!view?.hand.some((c) => c.inst === a));
  const picked = pick && (pick.at === decision || !decided) && inHand(pick.a) ? pick.a : null;
  const selected = picked ?? played ?? toAction(ranking?.ranked[0]?.action);
  const result = live && !live.active ? live.result : null;

  // Between decisions the last landed decision's forecast still stands for the state on screen (the play it
  // ranked has been made), so 予測 keeps it instead of blinking out.
  const predicted = useMemo(() => {
    if (decided || !live) return undefined;
    const h = [...live.history].reverse().find((r) => !r.pending && r.predicted != null);
    return h ? { mean: h.predicted!, p10: h.p10, p90: h.p90 } : null;
  }, [decided, live]);
  const yFloor = useMemo(() => Math.max(0, ...(live?.history ?? []).flatMap((h) => (h.p90 != null && Number.isFinite(h.p90) ? [h.p90] : []))), [live]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3">
        <Swords className="size-3.5 shrink-0 text-muted-foreground" />
        <span className="text-[13px] font-semibold">Battle</span>
        <span className="min-w-0 truncate text-xs text-muted-foreground">
          {[live?.idol, live?.stage != null && live.stage !== "" ? `${live.stage}` : null].filter(Boolean).join(" ")}
        </span>
        {live?.source && <StatusBadge tone="muted">{sourceLabel(live.source)}</StatusBadge>}
        {live?.active ? (
          <StatusBadge tone="info">
            <span className="size-1.5 rounded-full bg-current" /> Live
          </StatusBadge>
        ) : result ? (
          <StatusBadge tone={resultTone(result)}>
            {result}
            {live?.rank != null && ` ${live.rank}位`}
          </StatusBadge>
        ) : null}
      </div>
      {view ? (
        <ScrollArea className="min-h-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block">
          <BattleBoard
            view={view}
            ranking={ranking}
            selected={selected}
            onSelect={(a) => setPick({ a, at: decision })}
            played={played}
            timeline
            predicted={predicted}
            waiting={view.done ? undefined : view.turn_over ? "ターン終了" : FOOTER[phase]}
            yFloor={yFloor}
          />
          <div className="border-t">
            <BattleSide view={view} sections={["items", "events", "log"]} scroll={false} />
          </div>
        </ScrollArea>
      ) : (
        <div className="flex flex-1 items-center justify-center">
          <Empty icon={Swords}>No battle</Empty>
        </div>
      )}
    </div>
  );
}
