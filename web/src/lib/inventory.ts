import type { ExamLive } from "@/lib/exam";
import type { StageItem } from "@/lib/rules";

/** Group the run deck only. Order and duplicate slots are significant in battle. */
export function deckRows(names: string[]) {
  const counts = new Map<string, number>();
  for (const name of names) counts.set(name, (counts.get(name) ?? 0) + 1);
  return Array.from(counts, ([name, count]) => ({ name, count }));
}

export function itemUses(item: StageItem) {
  const limits = item.rules.flatMap(r => r.do === "trigger" && r.limit != null ? [r.limit] : []);
  const left = item.uses_left;
  if (!limits.length || limits.length !== left.length || left.some(n => n == null)) return null;
  return {
    spent: left.every(n => n === 0),
    left: left.join(" / "),
    limit: limits.length === 1 ? limits[0] : null,
  };
}

/** A pending recommendation isn't consumption. Never transfer a use to a namesake in another slot. */
export function drinkUsed(history: ExamLive["history"], slot: number, name: string) {
  return history.some(move => move.pending === false && move.action === "drink:" + slot && move.name === name);
}

/** The run snapshot keeps its starting slots until the battle ends. */
export function spentSlots(names: string[], exam?: Pick<ExamLive, "source" | "active" | "history"> | null) {
  return names.map((name, i) => !!exam?.active && exam.source === "produce" && drinkUsed(exam.history, i, name));
}
