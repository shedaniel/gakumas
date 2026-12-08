import { Swords } from "lucide-react";
import { useEffect, useState } from "react";
import { BattleBoard, BattleSide } from "@/components/BattleBoard";
import { Empty, StatusBadge, type Tone } from "@/components/common";
import { ScrollArea } from "@/components/ui/scroll-area";
import { toAction, type Action, type ExamLive } from "@/lib/exam";

const resultTone = (r: string): Tone => (r === "合格" ? "ok" : r === "不合格" || r === "failed" ? "warn" : "muted");
const sourceLabel = (s: string) => (s === "road" ? "Road" : s === "produce" ? "Produce" : s);

/**
 * The battle assist on the Live page: the real battle the agent is playing (the `exam-live` feed), read-only
 * in the Emulator's pieces. The solver's top play is crowned, the play made is tagged 実行 and selected until
 * another row is clicked, and the side sections show P items, events ahead and the plays so far.
 */
export function LiveBattle({ live }: { live: ExamLive | null }) {
  const view = live?.view ?? null;
  const ranking = live?.recommend ?? null;
  const played = toAction(live?.played?.action);
  const top = toAction(ranking?.ranked[0]?.action);
  const [picked, setPicked] = useState<Action | null>(null);
  useEffect(() => setPicked(null), [live?.updated]);
  const selected = picked ?? played ?? top;
  const result = live && !live.active ? live.result : null;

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
          <BattleBoard view={view} ranking={ranking} selected={selected} onSelect={setPicked} played={played} timeline />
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
