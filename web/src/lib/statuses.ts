import { useSyncExternalStore } from "react";
import { z } from "zod";
import { STANCE, STATUS, buffInfo, isStatus } from "@/lib/rules";

/**
 * The exam status catalogue (`GET /api/statuses`, built by tools/exam/status_icons.py): each status's icon
 * (cropped from the game's status list, else the wiki's) and the game's explanation as quoted on wikiwiki
 * (`page`). Keyed by the game's name (好調, 消費体力減少, メタモルフォーゼ（支度）…). Fetched once per page load;
 * when it is missing, chips keep their dots and the hand-written notes below. {turn} / {value} / {count}
 * in a text are filled from the battle.
 */

const Entry = z.object({
  text: z.string().nullish().catch(null),
  icon: z.string().nullish().catch(null),
  bad: z.boolean().catch(false),
  icon_from: z.string().nullish().catch(null),
});
export type StatusEntry = z.infer<typeof Entry> & { name: string; iconUrl: string | null };

const Catalogue = z.object({
  updated: z.number().catch(0),
  page: z.string().nullish().catch(null),
  statuses: z.record(z.string(), Entry).catch({}),
});

type Cat = { byName: Map<string, StatusEntry>; names: string[]; page: string | null };
const EMPTY: Cat = { byName: new Map(), names: [], page: null };
let cat: Cat = EMPTY;
let started = false;
const listeners = new Set<() => void>();

function load() {
  if (started) return;
  started = true;
  fetch("/api/statuses", { cache: "no-cache" })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => {
      if (!d) return;
      const c = Catalogue.parse(d);
      const byName = new Map<string, StatusEntry>();
      for (const [name, e] of Object.entries(c.statuses))
        byName.set(name, { ...e, name, iconUrl: e.icon ? `/status/${e.icon}?v=${c.updated}` : null });
      // longest first, so a prefix match picks 好調増加量増加 over 好調
      cat = { byName, names: [...byName.keys()].sort((a, b) => b.length - a.length), page: c.page ?? null };
      listeners.forEach((f) => f());
    })
    .catch(() => {
      started = false;
    });
}

function subscribe(f: () => void) {
  listeners.add(f);
  load();
  return () => listeners.delete(f);
}

export function useStatusCatalogue(): Cat {
  return useSyncExternalStore(subscribe, () => cat);
}

/** Status names (or explanations) looked up by a key the game or the rule DB supplies at run time. */
type ByName = Readonly<Record<string, string>>;

/** Our status keys → the game's name, where `STATUS` words differ or are not statuses of their own. */
const KEY_NAME: ByName = {
  ...STATUS,
  score: "スコア",
  metamorphosis: "メタモルフォーゼ（支度）",
  no_active: "スキルカード使用不可",
  no_mental: "スキルカード使用不可",
  no_card: "スキルカード使用不可",
  stance: "指針",
};
const ALIAS: ByName = {
  メタモルフォーゼ: "メタモルフォーゼ（支度）",
  アクティブ使用不可: "スキルカード使用不可",
  メンタル使用不可: "スキルカード使用不可",
  パラメータ: "スコア",
};

/** The name a chip stands for: its label (minus →, ≠ and suffixes like 2段階目 / 状態 / に変更), else its key. */
export function statusName(c: Cat, res: string, label?: string): string | null {
  const known = (s: string) => c.byName.has(s) || s in FALLBACK;
  for (const raw of [label, isStatus(res) ? undefined : STANCE[res], KEY_NAME[res], buffInfo(res).ja]) {
    if (!raw) continue;
    const s = raw.replace(/^[→≠]/, "");
    const a = ALIAS[s] ?? s;
    if (known(a)) return a;
    const hit = c.names.find((nm) => nm.length >= 2 && s.startsWith(nm)) ?? Object.keys(FALLBACK).find((nm) => s.startsWith(nm));
    if (hit) return ALIAS[hit] ?? hit;
  }
  return null;
}

/** Hand-written explanations for what master data does not list as a status (game wording style). */
export const FALLBACK: ByName = {
  発動予約: "指定のターンに、予約された効果が発動する",
  応援: "ステージの応援効果が発動する（内容はステージごとに異なる）",
  "メタモルフォーゼ（支度）": "{turn}の間、集中と好調と絶好調の増加量を1追加・スコア上昇量が25%減少\nメタモルフォーゼ（支度）終了後、メタモルフォーゼ（披露）になる",
  "メタモルフォーゼ（披露）": "スコア上昇量を25%増加・集中と好調と絶好調の増加量が1減少",
  体力: "スキルカードの使用で消費する。元気がある場合は元気から先に消費される（体力消費は除く）",
  スコア: "スキルカードやステータスの効果で上昇する。順位はこの値で決まる",
  指針: "強気・温存・全力・のんびりのいずれかの状態",
};

/** How gk.exam models it, where the engine adds something the game's text leaves out (docs/architecture.md, Simulator). */
export const ENGINE: ByName = {
  好調: "スコア ×(1 + 0.5)。ターン終了時に1減少",
  絶好調: "好調の倍率に 好調ターン×10% を加算（好調中のみ）",
  不調: "スコア ×0.667",
  集中: "ヒットごとに ceil(集中 × (1 + 集中強化)) を加算",
  好印象: "ターン終了時、好印象 × (1 + 好印象強化) のヒット（集中・好調・指針も乗る）のあと1減少",
  やる気: "元気獲得に やる気 × 倍率 を加算",
  元気: "通常コストは元気から支払い、足りない分を体力から。赤い体力コストは体力のみ",
  体力: "コストが体力 + 元気以下なら使用可。休憩で+2",
  熱意: "ヒットに熱意を加算し、ターン終了時に0",
  全力値: "ターン開始時に10以上なら10消費して全力",
  消費体力減少: "コスト ×½（切り上げ）",
  消費体力増加: "コスト ×2",
  消費体力削減: "コストから値を引く（下限0）",
  消費体力追加: "コストに値を足す",
  パラメータ上昇量増加: "スコア ×(1 + Σ増加%)",
  パラメータ上昇量減少: "スコア ×max(0, 1 − Σ減少%)",
  スランプ: "ヒットのスコアが0（好印象のヒットも）",
  気まぐれ: "2ターン目から、ターン開始のドロー後に手札の体力コストが1–15のランダムになる（そのターンのみ）",
  弱気: "元気獲得から値を引く（下限0）",
  手札減少: "ターン開始のドローが値だけ減る（効果のドローは減らない）",
  不安: "やる気による元気 ×0.67",
  元気増加無効: "元気が増えない（固定元気は増える）",
  低下状態無効: "低下状態の付与を1回につき1つ打ち消す（自分のカードの元気増加無効も）",
  スキルカード使用数追加: "このターンに使えるスキルカードが増える",
  強気: "コスト ×2・スコア ×2（2段階目 ×2.5、使用ごとに体力1）",
  温存: "コスト・スコア ×0.5（2段階目 ×0.25）",
  全力: "スコア ×3。次のターン開始時に解除",
  のんびり: "コスト・スコア ×0",
  "メタモルフォーゼ（支度）": "スコア ×0.75、集中・好調・絶好調の獲得+1。⌊ターン数/2⌋ 経過で披露へ",
  "メタモルフォーゼ（披露）": "スコア ×1.25、集中・好調・絶好調の獲得−1",
  スコア: "ceil(ceil(値 + 集中 + 熱意) × 好調 × 指針 × 増加% × 減少% × 不調) × ターン倍率",
};

/** Values a status shows now, to fill the explanation's placeholders. */
export type StatusVals = { value?: number; turns?: number; count?: number; pct?: boolean };
