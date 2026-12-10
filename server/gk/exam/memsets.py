"""Rank アイドルへの道 memory sets (one Main + the stage's Subs) by simulation, offline.

Input: an idol's memory catalogue (`<data dir>/road/memories/<idol>.json`, docs/research/memory-catalogue.md) and,
per plan family, a base stage config (events, the stage's own P items, turns, rivals, `target`), which the
caller builds (tools/exam/memsets.py does it from master data, as road_estimate.py does).

    mems = memories(catalogue)                      # cards resolved to rule DB names
    table, warn = stagepct.resolve(road, idol, stage, pct_samples(catalogue))   # the stage's exam config
    model = StatModel.fit(mems)                     # fallback without a table: stat → stage % per plan
    result = rank(catalogue, bases, subs=3, stage_table=table, ...)   # result["sets"][0] is the best

A set's battle config: deck = the Main's cards + the Subs' cards + the Main plan's basic cards, minus
`restricted` cards, with one copy of each 重複不可 card (the most upgraded, as the game keeps; the Sub order does
not matter); items = the Main's items + the stage's items of the Main's plan family; Vo/Da/Vi and 体力 = the Main's
`as_main` + the Subs' `as_sub` (a Sub adds floor(stat / 5)). The stage %: the agent's read (`measured`), else
computed from the stats with the stage's exam config (`stage_table`, gk.exam.stagepct: exact, from master
data). Only without a config: a read in the catalogue (the Main alone, or the Main + its ref Sub), else a robust
monotone fit of every (stat, %) sample of that plan, with how far the set lies beyond the samples; past
`beyond_limit` the set's % is `unresolved`.

Evaluation is simulation only. `utility` per game = score on a max-score stage (MAX_SCORE_STAGES), else
BIG × [score ≥ target] + score, so a mean of it ranks by P(rank wanted), then the mean. Every set plays the same
seeds (paired: `stage.build(config, seed)` and the turn-type draw use only the seed). The search (`rank`):

1. enumerate every set (Subs from `answers.sub_groups`, else the Main's plan), merge sets with the same config,
   and drop a set when another with the same deck, items, plan and 体力 has every multiplier ≥ (same turn-type
   order; skipped when a rule tests the score);
2. screen with greedy self-play (`search.playout`): every class when there are at most `exhaustive`, else a beam
   local search (neighbours swap one Sub or the Main) from each Main's ステージ総合力-top set, then `probe` random
   unplayed sets as a check;
3. successive halving on paired seeds (n0, 2·n0, … up to `seeds`), keeping the better half and anything within
   2 SE of the leader; the `finalists` are played again on held-out seeds;
4. the finalists (and the ステージ総合力 top set, for reference) are played by `race` (`rollouts` a decision,
   ROLLOUTS by default, deterministic) on fresh seeds, `race_block` at a time. Race reorders them only once its
   top leads the runner-up by `race_z` paired SE; else greedy's order stands and the top is marked unresolved.

`rerank` plays a result's finalists again with the % the agent read on the preview.
"""
from __future__ import annotations

import itertools
import json
import logging
import math
import multiprocessing as mp
import os
import random
import re
import statistics
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import _rust, search, sim, stagepct
from .compiler import compile_stage
from .rulelang import card_db, item_db, stage_source
from .stage import build

log = logging.getLogger("gk.exam.memsets")

TYPES = ("vo", "da", "vi")
MAX_SCORE_STAGES = {24}   # as gk.agent.road: stages scored for points, not rank
RACE_Z = 2.0
BIG = 1e9                 # utility weight of reaching the target (above any score)
RACE_SEED_OFFSET = 100000  # race seeds apart from the greedy screen's: the finalists are re-tested on fresh draws
# The おすすめ効果 (plan) of the Main → the road schedule family (docs/architecture.md, Master data).
PLAN_FAMILY = {"集中": "exam_lesson_buff", "好調": "exam_parameter_buff", "好印象": "exam_review",
               "やる気": "exam_card_play_aggressive", "強気": "exam_concentration", "全力": "exam_full_power"}
# The 2 basic cards a battle deck gets on top of the memories', by the Main's plan. Read from the 2026-12-09
# scouts (road/scout/*.json): 好印象 莉波 美鈴 咲季 リーリヤ ことね; やる気 千奈 星南 広 佑芽; 集中 手毬 香名江; 好調 麻央.
# 強気 / 全力 have no scout; the catalogue's `basics` overrides (memory-catalogue.md, Ranker needs).
BASICS = {"好印象": ("目線の基本", "盛り上げの基本"), "やる気": ("意識の基本", "アイコンタクトの基本"),
          "集中": ("表情の基本", "リアクションの基本"), "好調": ("ステージングの基本", "振る舞いの基本")}
ROLLOUTS = 128
WEAK_SCORE = 0.5          # a catalogue match score below this is flagged as a weak read


# ───────────────────────────── catalogue → memories ─────────────────────────────

def _key(name: str) -> str:
    """A name with OCR variants folded: spaces, +, ♪/』, !/！ dropped; 一 → ー, 三 → ミ, 八 → ハ, 二 → ニ (the rule
    DB's names are OCR'd: 輝くキ三へ, 虹色ドリーマ一, かましちゃえ』 / かましちゃえ♪ +, 草笛八一モ二一)."""
    s = re.sub(r"[\s+＋』『♪!！]", "", name or "")
    return s.translate(str.maketrans("一三八二", "ーミハニ"))


@lru_cache(maxsize=4)
def _card_index(mt: int) -> dict[tuple[str, bool], str]:
    out: dict[tuple[str, bool], str] = {}
    for n, e in card_db().items():
        out.setdefault((_key(n), bool(e.get("upgraded"))), n)
    return out


def _db_mtime() -> int:
    from .rulelang import rules_dir
    p = rules_dir() / "cards.json"
    return int(p.stat().st_mtime) if p.exists() else 0


@lru_cache(maxsize=1)
def _zukan_names() -> dict[int, str]:
    """P図鑑 card id → name (the catalogue's `id`), when the zukan is on this box; else {}."""
    from .effects import zukan_path
    try:
        return {c["id"]: c["name"] for c in json.loads(zukan_path().read_text())["kinds"]["card"]}
    except (OSError, ValueError, KeyError):
        return {}


def resolve_card(entry: dict) -> tuple[str | None, str | None]:
    """(rule DB name, note) of a catalogue card {name, upgraded, id}: the exact name, else the P図鑑 id's name,
    else the name with OCR variants folded, at the entry's upgrade state (`upgraded`, else a + in the name). A
    match at the other upgrade state is used and noted; nothing found is (None, note)."""
    db = card_db()
    idx = _card_index(_db_mtime())
    name = entry.get("name") or ""
    up = entry.get("upgraded")
    up = bool(up) if up is not None else "+" in name
    if name in db and bool(db[name].get("upgraded")) == up:
        return name, None
    tries = [name]
    if entry.get("id") is not None and (zn := _zukan_names().get(int(entry["id"]))):
        tries.insert(0, zn)
    for t in tries:
        if t and (n := idx.get((_key(t), up))):
            return n, None
    for t in tries:
        if t and (n := idx.get((_key(t), not up))):
            return n, f"{name or entry.get('id')}: only the {'base' if up else 'upgraded'} card is in the DB"
    return None, f"{name or entry.get('id')}: not in the card rule DB"


@dataclass(frozen=True)
class Memory:
    key: str
    group: str
    plan: str
    power: int | None
    cards: tuple[tuple[str, bool], ...]     # (rule DB name, restricted), in order
    items: tuple[str, ...]                  # item rule DB names
    item_texts: tuple[tuple[str, ...], ...]
    as_main: dict | None
    as_sub: dict | None
    dup_marks: tuple[str, ...] = ()        # cards the picker marked 重複 with this memory as Sub on its ref_main
    custom: tuple[tuple[str, str], ...] = ()   # (card name, JSON of its customisation: gk.exam.customs), when given
    notes: tuple[str, ...] = ()


def memories(cat: dict) -> dict[str, Memory]:
    """key → Memory, with card and item names resolved to the rule DBs. What cannot be resolved or was read
    weakly is kept in `notes` (and left out of the deck), never guessed."""
    items = {re.sub(r"\s", "", k): (k, v) for k, v in item_db().items()}
    out = {}
    for m in cat.get("memories") or []:
        notes, cards, custom, dups = [], [], [], []
        sub = m.get("as_sub") or {}
        off = set(sub.get("restricted") or [])
        for i, c in enumerate(m.get("cards") or []):
            name, note = resolve_card(c)
            if note:
                notes.append(note)
            if c.get("score") is not None and c["score"] < WEAK_SCORE:
                notes.append(f"{c.get('name')}: weak read ({c['score']:.2f})")
            if c.get("restricted") is None and i not in off:
                notes.append(f"{c.get('name')}: 制限 unread, taken as not restricted")
            if name:
                cards.append((name, bool(c.get("restricted")) or i in off))
                if i in set(sub.get("duplicate") or []):
                    dups.append(name)
                if c.get("custom"):
                    custom.append((name, json.dumps(c["custom"], ensure_ascii=False, sort_keys=True)))
        names, texts = [], []
        for it in m.get("items") or []:
            raw = it.get("name") or ""
            nm = raw + ("+" if it.get("upgraded") and not raw.endswith("+") else "")
            hit = items.get(re.sub(r"\s", "", nm)) or items.get(re.sub(r"\s", "", raw))
            if hit and hit[1].get("source_text"):
                names.append(hit[0])
                texts.append(tuple(hit[1]["source_text"]))
            else:
                notes.append(f"item {raw}: not in the item rule DB, left out")
        out[m["key"]] = Memory(key=m["key"], group=m.get("group") or "", plan=m.get("plan") or "",
                               power=m.get("power"), cards=tuple(cards), items=tuple(names),
                               item_texts=tuple(texts), as_main=m.get("as_main"), as_sub=m.get("as_sub"),
                               dup_marks=tuple(dups), custom=tuple(custom), notes=tuple(notes))
    return out


# ───────────────────────────── stats → stage % ─────────────────────────────

def _pav(xs: list[float], ys: list[float]) -> list[float]:
    """Pool-adjacent-violators: the non-decreasing least-squares fit of ys (xs sorted, distinct)."""
    blocks: list[list[float]] = []   # [sum, count]
    for y in ys:
        blocks.append([y, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, n = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += n
    out = []
    for s, n in blocks:
        out += [s / n] * int(n)
    return out


@dataclass
class Fit:
    """A monotone map stat → %: piecewise linear through the PAV fit of the per-stat medians of the samples.
    Outside the samples it follows a power law from the end point, with the Theil–Sen slope of log % on log stat
    over all the samples (robust; never the end segment's slope, which sent 好印象 Vi 2527 to 7560%). The call
    returns (%, beyond): how far x lies outside the samples, as a fraction of the end stat (0 inside)."""
    xs: list[float]
    ys: list[float]
    power: float

    @classmethod
    def of(cls, points: list[tuple[float, float]]) -> Fit | None:
        by: dict[float, list[float]] = {}
        for x, y in points:
            by.setdefault(float(x), []).append(float(y))
        xs = sorted(by)
        if not xs:
            return None
        lp = sorted((math.log(x), math.log(y)) for x, y in points if x > 0 and y > 0)
        slopes = [(q[1] - p[1]) / (q[0] - p[0]) for p, q in itertools.combinations(lp, 2) if q[0] > p[0]]
        power = max(0.0, statistics.median(slopes)) if slopes else 1.0
        return cls(xs, _pav(xs, [statistics.median(by[x]) for x in xs]), power)

    def __call__(self, x: float) -> tuple[float, float]:
        xs, ys = self.xs, self.ys
        if x > xs[-1]:
            return ys[-1] * (x / xs[-1]) ** self.power, x / xs[-1] - 1
        if x < xs[0]:
            return (ys[0] * (x / xs[0]) ** self.power if x > 0 else ys[0]), 1 - x / xs[0]
        for i in range(len(xs) - 1):
            if xs[i] <= x <= xs[i + 1]:
                t = (x - xs[i]) / (xs[i + 1] - xs[i])
                return ys[i] + t * (ys[i + 1] - ys[i]), 0.0
        return ys[-1], 0.0


@dataclass
class StatModel:
    """Per plan and stat, the fit of every (stat, %) sample: each `as_main`, and each `as_sub` that carries the
    preview's % (ref_main + that Sub: a whole-set read). The fallback when the stage has no exam config
    (gk.exam.stagepct). The % is not a function of the stat alone: every stat under its 審査基準 criterion cuts
    all three (stagepct), so a fitted % is an estimate; the agent re-ranks the finalists with the % it reads
    (`rank(measured=)`)."""
    fits: dict[tuple[str, str], Fit]

    @classmethod
    def fit(cls, mems: dict[str, Memory]) -> StatModel:
        pts: dict[tuple[str, str], list] = {}
        for m in mems.values():
            a = m.as_main or {}
            for k in TYPES:
                if a.get(k) is not None and a.get(f"{k}_pct") is not None:
                    pts.setdefault((m.plan, k), []).append((a[k], a[f"{k}_pct"]))
            b = m.as_sub or {}
            ref = mems.get(b.get("ref_main") or "")
            ra = (ref.as_main or {}) if ref else {}
            for k in TYPES:
                if b.get(f"{k}_pct") is not None and b.get(k) is not None and ra.get(k) is not None:
                    pts.setdefault((ref.plan, k), []).append((ra[k] + b[k], b[f"{k}_pct"]))
        return cls({k: f for k, v in pts.items() if (f := Fit.of(v))})

    def pct(self, plan: str, k: str, x: float) -> tuple[float | None, float]:
        f = self.fits.get((plan, k))
        return f(x) if f else (None, math.inf)


# ───────────────────────────── sets ─────────────────────────────

@dataclass(frozen=True)
class MemSet:
    main: str
    subs: tuple[str, ...]     # sorted: the Sub order does not change the deck (see build_deck)

    def members(self) -> list[str]:
        return [self.main, *self.subs]


def can_main(m: Memory) -> bool:
    """It has its own stats and 体力 as Main (a null 体力 is unknown, never 0) and a known plan."""
    a = m.as_main or {}
    return all(a.get(k) is not None for k in TYPES + ("stamina",)) and m.plan in PLAN_FAMILY


def can_sub(m: Memory) -> bool:
    b = m.as_sub or {}
    return all(b.get(k) is not None for k in TYPES + ("stamina",))


_SMALL = str.maketrans("ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ", "あいうえおつやゆよわアイウエオツヤユヨワ")


def group_key(name: str) -> str:
    """A P idol group name with OCR variants folded: `_key` plus small kana as large (the catalogue reads
    がむしゃら as がむしやら) and every space dropped (Yellow Big Bang! / YellowBigBang!)."""
    return _key(name).translate(_SMALL).replace(" ", "").replace("\u3000", "")


def unknown_sub_groups(mems: dict[str, Memory], sub_groups: dict | None) -> list[str]:
    """`answers.sub_groups` names that match no catalogue group, even folded."""
    have = {group_key(m.group) for m in mems.values()}
    return sorted({g for gs in (sub_groups or {}).values() for g in gs if group_key(g) not in have})


def sub_pool(mems: dict[str, Memory], main: str, cross_plan: bool, sub_groups: dict | None = None) -> list[str]:
    """The memories that may be the Main's Subs: any with `cross_plan`; else the groups the catalogue's
    `answers.sub_groups` lists for the Main's plan (names compared by `group_key`); else the Main's plan."""
    p = mems[main].plan
    groups = (sub_groups or {}).get(p)
    keys = {group_key(g) for g in groups} if groups is not None else None

    def ok(m: Memory) -> bool:
        if cross_plan:
            return True
        return group_key(m.group) in keys if keys is not None else m.plan == p
    return sorted(k for k, m in mems.items() if k != main and can_sub(m) and ok(m))


def enumerate_sets(mems: dict[str, Memory], subs: int, cross_plan: bool = False,
                   sub_groups: dict | None = None) -> list[MemSet]:
    """Every set: any memory that can be Main, `subs` Subs from its `sub_pool`. When fewer than `subs` are
    allowed, all of them (a slot stays empty)."""
    out = []
    for main in sorted(k for k, m in mems.items() if can_main(m)):
        pool = sub_pool(mems, main, cross_plan, sub_groups)
        for c in itertools.combinations(pool, min(subs, len(pool))):
            out.append(MemSet(main, tuple(c)))
    return out


def implausible_power(mems: dict[str, Memory]) -> set[str]:
    """Memories whose ステージ総合力 read is not believable: missing, or off a robust line of power on Vo + Da + Vi
    (`as_main`; Theil–Sen slope, median intercept) by more than 35% of the line and 5 robust SD. On the real
    ことね catalogue the line is about 610 + 3.39 × stats; 716506, 52921, 17017 and 194 are off it (OCR), and
    学園生活#4's 1653 at stats 226 is on it. Without two memories with stats: over twice the median power."""
    def total(m: Memory) -> float:
        a = m.as_main or {}
        return sum(a.get(k) or 0 for k in TYPES) if all(a.get(k) is not None for k in TYPES) else 0
    pts = sorted((total(m), m.power) for m in mems.values() if m.power and total(m) > 0)
    slopes = [(q[1] - p[1]) / (q[0] - p[0]) for p, q in itertools.combinations(pts, 2) if q[0] > p[0]]
    vals = [m.power for m in mems.values() if m.power]
    med = statistics.median(vals) if vals else 0
    if len(pts) < 2 or not slopes:
        return {k for k, m in mems.items() if not m.power or m.power > 2 * med}
    slope = statistics.median(slopes)
    icpt = statistics.median(y - slope * x for x, y in pts)
    mad = statistics.median(abs(y - slope * x - icpt) for x, y in pts) * 1.4826
    bad = set()
    for k, m in mems.items():
        if not m.power:
            bad.add(k)
        elif total(m) > 0:
            pred = icpt + slope * total(m)
            if abs(m.power - pred) > max(0.35 * abs(pred), 5 * mad):
                bad.add(k)
        elif m.power > 2 * med:
            bad.add(k)
    return bad


def power_top(mems: dict[str, Memory], subs: int, cross_plan: bool = False, main: str | None = None,
              sub_groups: dict | None = None) -> MemSet | None:
    """The set the game's ステージ総合力 picks (form_deck): the highest-power Main, then the highest-power Subs.
    Implausible powers (`implausible_power`) rank last."""
    bad = implausible_power(mems)

    def pw(k):
        return (k in bad, -(mems[k].power or 0), k)
    mains = [main] if main else sorted((k for k, m in mems.items() if can_main(m)), key=pw)
    if not mains:
        return None
    pool = sorted(sub_pool(mems, mains[0], cross_plan, sub_groups), key=pw)
    return MemSet(mains[0], tuple(sorted(pool[:subs])))


def base_name(name: str) -> str:
    return _key(name)


def build_deck(mems: dict[str, Memory], s: MemSet, basics: dict | None = None) -> tuple[list[str], list[str]]:
    """(deck, notes): the Main's cards, the Subs' cards, the Main plan's 2 basics; `restricted` cards left out;
    a 重複不可 card (rule flag `unique`) kept once, as its most upgraded copy. That is the game's deck in the
    real ことね catalogue: a Sub's copy is marked 重複 when an earlier copy is the same or upgraded (21/21 and
    4/4) and not when it is the upgraded one (0/4), and the stage 26 battle deck of 世界一可愛い私#0 + #1, #2,
    #4 holds one みんな大好き+ (base in #1, + in #2). So the slot order of the Subs does not change the deck."""
    db = card_db()
    notes = []
    plan = mems[s.main].plan
    bas = (basics or {}).get(plan) or BASICS.get(plan)
    if bas is None:
        notes.append(f"no basic cards known for {plan}")
    cards = [n for k in s.members() for n, r in mems[k].cards if not r]
    best: dict[str, int] = {}
    for i, n in enumerate(cards):
        if "unique" in (db.get(n, {}).get("flags") or []):
            b = base_name(n)
            if b not in best or (db.get(n, {}).get("upgraded") and not db.get(cards[best[b]], {}).get("upgraded")):
                best[b] = i
    keep = set(best.values())
    deck = [n for i, n in enumerate(cards) if i in keep or "unique" not in (db.get(n, {}).get("flags") or [])]
    return deck + list(bas or ()), notes


def set_sums(mems: dict[str, Memory], s: MemSet) -> dict:
    """{vo, da, vi, stamina}: the Main's `as_main` + each Sub's `as_sub` (None where one is unread)."""
    a = mems[s.main].as_main or {}
    out = {}
    for k in TYPES + ("stamina",):
        v = a.get(k)
        for sub in s.subs:
            v = None if v is None else v + ((mems[sub].as_sub or {}).get(k) or 0)
        out[k] = v
    return out


def pct_samples(cat: dict, measured: dict[str, dict] | None = None, stage: int | None = None) -> dict:
    """stage → [(stats, %)]: every catalogue preview with all three % (the Main alone; ref_main + one Sub), on the
    catalogue's stage, and each `measured` read (set key → {vo_pct, …}) on `stage`, with the set's summed stats.
    `stagepct.resolve` identifies the stage's exam config from them."""
    mems = memories(cat)
    out: dict[int, list] = {}

    def add(st, stats: dict, pcts: dict) -> None:
        if st is None or any(stats.get(k) is None or pcts.get(f"{k}_pct") is None for k in TYPES):
            return
        out.setdefault(int(st), []).append((tuple(int(stats[k]) for k in TYPES),
                                            tuple(int(pcts[f"{k}_pct"]) for k in TYPES)))
    for m in mems.values():
        a = m.as_main or {}
        add(cat.get("stage"), a, a)
        b = m.as_sub or {}
        ref = mems.get(b.get("ref_main") or "")
        if ref and ref.as_main:
            add(cat.get("stage"), {k: None if ref.as_main.get(k) is None or b.get(k) is None
                                   else ref.as_main[k] + b[k] for k in TYPES}, b)
    for key, read in (measured or {}).items():
        s = parse_set_key(key)
        if all(k in mems for k in s.members()):
            add(stage, set_sums(mems, s), read)
    return out


def set_stats(mems: dict[str, Memory], s: MemSet, model: StatModel, measured: dict | None = None,
              beyond_limit: float = 0.1, read_stage: int | None = None,
              table: stagepct.StageTable | None = None) -> dict:
    """{vo, da, vi, stamina, mults, source: {stat: measured|computed|read|fit}, beyond: {stat: fraction},
    extrapolated, unresolved, missing}. Stats and 体力: the Main's `as_main` + each Sub's `as_sub`. The %:
    `measured` (`{vo_pct, da_pct, vi_pct, stamina}`, the agent's preview read) when given; else computed from the
    stats with the stage's exam config (`table`, gk.exam.stagepct: exact); without a table, a read: the Main alone
    (`as_main`), or the Main + one Sub whose `ref_main` is this Main (`as_sub`); else the fit, with how far it lies
    beyond the samples. A fitted stat more than `beyond_limit` past them makes the set `unresolved`: its % is a
    guess. `read_stage`: the catalogue's stage when it is not the stage ranked; then every read and fit source is
    marked `…@stage N` and unresolved."""
    plan = mems[s.main].plan
    out: dict = {"mults": {}, "source": {}, "beyond": {}, "extrapolated": [], "missing": []}
    out.update(set_sums(mems, s))
    a = mems[s.main].as_main or {}
    one = (mems[s.subs[0]].as_sub or {}) if len(s.subs) == 1 else None
    read = a if not s.subs else one if one and one.get("ref_main") == s.main else {}
    computed = None
    if table is not None and all(out[k] is not None for k in TYPES):
        computed = dict(zip(TYPES, table.pct([out[k] for k in TYPES])))
    for k in TYPES:
        m = (measured or {}).get(f"{k}_pct")
        if m is not None:
            pct, src, beyond = float(m), "measured", 0.0
        elif computed is not None:
            pct, src, beyond = float(computed[k]), "computed", 0.0
        elif read.get(f"{k}_pct") is not None:
            pct, src, beyond = float(read[f"{k}_pct"]), "read", 0.0
        else:
            pct, beyond = model.pct(plan, k, out[k])
            src = "fit"
        if pct is None:
            out["missing"].append(k)
            pct = 100.0
        if beyond > 0:
            out["extrapolated"].append(k)
        if read_stage is not None and src not in ("measured", "computed"):
            src = f"{src}@stage {read_stage}"
        out["source"][k] = src
        out["beyond"][k] = round(beyond, 3) if beyond != math.inf else None
        out["mults"][k] = round(pct / 100, 4)
    out["unresolved"] = bool(out["missing"]) or any(
        b is None or b > beyond_limit for b in out["beyond"].values()) or any(
        "@stage" in x for x in out["source"].values())
    if computed is not None and measured:
        out["computed"] = computed
    out["how"] = table.how if "computed" in out["source"].values() else None
    return out


def _custom(mems: dict[str, Memory], s: MemSet) -> tuple[dict, list[str]]:
    out, notes = {}, []
    for k in s.members():
        for name, value in mems[k].custom:
            value = json.loads(value)
            if name in out and value != out[name]:
                notes.append(f"{name}: two customised versions, kept {s.members()[0]}'s")
                continue
            out.setdefault(name, value)
    return out, notes


_COMPILED: dict[str, dict] = {}


def set_config(mems: dict[str, Memory], s: MemSet, bases: dict[str, dict], model: StatModel,
               basics: dict | None = None, measured: dict | None = None, beyond_limit: float = 0.1,
               read_stage: int | None = None, table: stagepct.StageTable | None = None) -> dict | None:
    """The set's battle config: the base config of the Main's plan with this deck, items, multipliers, 体力
    and customised cards, compiled (cached by its text: events, items, custom). None without a base."""
    m = mems[s.main]
    base = bases.get(m.plan)
    if base is None:
        return None
    deck, notes = build_deck(mems, s, basics)
    st = set_stats(mems, s, model, measured, beyond_limit, read_stage, table)
    custom, cn = _custom(mems, s)
    items = [list(t) for t in m.item_texts] + list(base.get("items") or [])
    cfg = {k: v for k, v in base.items() if k not in ("rules",)}
    stamina = int((measured or {}).get("stamina") or st["stamina"])
    cfg.update(deck=deck, items=items, custom=custom, mults=st["mults"], stamina=stamina, max_stamina=stamina)
    src = stage_source(cfg)
    if src not in _COMPILED:
        _COMPILED[src] = compile_stage(cfg)["rules"]
    cfg["rules"] = _COMPILED[src]
    cfg["memset"] = {"main": s.main, "subs": list(s.subs), "stats": st,
                     "notes": notes + cn + [n for k in s.members() for n in mems[k].notes]}
    return cfg


def signature(cfg: dict) -> str:
    """Two sets with this equal play the same battle."""
    return json.dumps([sorted(Counter(cfg["deck"]).items()), cfg["items"], cfg["custom"], cfg["mults"],
                       cfg["stamina"], cfg.get("events"), cfg.get("turns"), cfg.get("type_counts")],
                      ensure_ascii=False, sort_keys=True)


def _order(mults: dict) -> tuple[str, ...]:
    return tuple(sorted(TYPES, key=lambda k: (-mults[k], TYPES.index(k))))


def score_keyed(cfg: dict) -> bool:
    """Some rule of the battle (event, item, customised or deck card) is conditioned on the score."""
    return _score_keyed((cfg.get("rules") or {}).get("source"), tuple(sorted(set(cfg["deck"]))),
                        json.dumps(cfg.get("rules") or {}, ensure_ascii=False) if not cfg.get("rules") else "")


@lru_cache(maxsize=4096)
def _score_keyed(source: str | None, deck: tuple[str, ...], rules_text: str) -> bool:
    db = card_db()
    texts = [rules_text or json.dumps((_COMPILED.get(source) or {}), ensure_ascii=False)]
    texts += [json.dumps(db.get(n, {}).get("rules") or [], ensure_ascii=False) for n in deck]
    return any('"res": "score"' in t for t in texts)


def dominated(a: dict, b: dict) -> bool:
    """Config a can never beat b: the same deck, items, customised cards, stage and 体力, the same turn-type
    order, and b's multipliers all ≥ a's (one >). 体力 must be equal, since rules test 体力 both ways (「体力が
    50%以下の場合」), and neither may test the score (`score_keyed`), which the multipliers move."""
    same = (sorted(Counter(a["deck"]).items()) == sorted(Counter(b["deck"]).items()) and a["items"] == b["items"]
            and a["custom"] == b["custom"] and a.get("events") == b.get("events")
            and a["stamina"] == b["stamina"] and _order(a["mults"]) == _order(b["mults"]))
    if not same or score_keyed(a):
        return False
    va = [a["mults"][k] for k in TYPES]
    vb = [b["mults"][k] for k in TYPES]
    return all(y >= x for x, y in zip(va, vb)) and any(y > x for x, y in zip(va, vb))


# ───────────────────────────── play ─────────────────────────────

def seeded(cfg: dict, seed: int) -> dict:
    """The config for one seed: with `type_counts` (hi, mid, lo) and `turn_count`, the turn types are drawn as
    the game does (road_estimate.turn_types): the first T−3 a shuffled multiset, the last three lowest → middle
    → highest multiplier, highest = the set's highest stat. The draw uses only the seed and the type order."""
    tc = cfg.get("type_counts")
    if not tc:
        return cfg
    order = _order(cfg["mults"])
    pool = [t for t, k in zip(order, tc) for _ in range(k - 1)]
    random.Random(f"types:{seed}").shuffle(pool)
    return {**cfg, "turns": pool + [order[2], order[1], order[0]]}


def utility(score: float, target: float | None, max_score: bool) -> float:
    return score if max_score or not target else BIG * (score >= target) + score


def _greedy(job: tuple) -> list[float]:
    cfg, seeds = job
    out = []
    for seed in seeds:
        s, rng = build(seeded(cfg, seed), seed)
        out.append(float(search.playout(s, rng, search.weights_for(s))))
    return out


def _race(job: tuple) -> float:
    """One game played by the real search: each decision on a copy whose draw pile is reshuffled by a hidden
    rng, `rollouts` rollouts (deterministic), answers to choice points from the search (as bench.py)."""
    cfg, seed, rollouts, solver, objective = job
    s, rng = build(seeded(cfg, seed), seed)
    hidden = random.Random(f"hide:{seed}")
    k = 0
    while not s.done:
        acts = sim.legal_actions(s)
        forced = ()
        if len(acts) == 1:
            a = acts[0]
        else:
            view = s.copy()
            hidden.shuffle(view.deck)
            st = search.evaluate(view, 600.0, random.Random(f"{solver}:{seed}:{k}"), max_rollouts=rollouts,
                                 solver=solver, workers=1, objective=objective,
                                 target=cfg.get("target") if objective == "target" else None)
            a = search.best(st)
            forced = st.choices.get(a, ())
            k += 1
        s.forced = forced
        sim.step(s, a, rng)
        s.forced = ()
    return float(s.score)


def _stage_payload(cfg: dict) -> dict:
    """Minimal compiled stage dict accepted by `gk_py.rollout_deck` / `PyExam.from_stage_json`."""
    return {
        "stamina": int(cfg["stamina"]),
        "max_stamina": int(cfg.get("max_stamina") or cfg["stamina"]),
        "extra_draw": int(cfg.get("extra_draw") or 0),
        "deck": list(cfg.get("deck") or ()),
        "mults": cfg["mults"],
        "turns": list(cfg.get("turns") or ()),
        "type_counts": cfg.get("type_counts"),
        "rules": cfg.get("rules"),
    }


def _stage_group_key(cfg: dict) -> str:
    p = _stage_payload(cfg)
    p.pop("deck", None)
    return json.dumps(p, ensure_ascii=False, sort_keys=True)


def _contiguous_runs(seeds: list[int]) -> list[tuple[int, int]]:
    """Split `seeds` into contiguous `(seed0, count)` runs."""
    if not seeds:
        return []
    runs: list[tuple[int, int]] = []
    start = prev = int(seeds[0])
    count = 1
    for raw in seeds[1:]:
        x = int(raw)
        if x == prev + 1:
            count += 1
            prev = x
        else:
            runs.append((start, count))
            start = prev = x
            count = 1
    runs.append((start, count))
    return runs


def _quantile_sorted(xs: list[float], q: float) -> float:
    k = (len(xs) - 1) * q
    i = int(k)
    return xs[i] + (xs[min(i + 1, len(xs) - 1)] - xs[i]) * (k - i)


def rollout_decks(cfg: dict, decks: list[list[str]], *, n_deals: int = 16, seed0: int = 0,
                  coupled: bool = True, workers: int = 1) -> list[dict]:
    """Evaluate candidate decks on a shared compiled stage config using Rust coupled deals when available.

    Returns one `{mean, p10, p50, p90, sd, scores}` dict per deck (matching `gk_py.rollout_deck`).
    """
    if not decks:
        return []
    mod = _rust.load()
    lib = _rust.library() if mod is not None else None
    if mod is not None and lib is not None:
        try:
            stage_json = json.dumps(_stage_payload({**cfg, "deck": []}), ensure_ascii=False)
            return list(mod.rollout_deck(
                lib,
                stage_json,
                [list(d) for d in decks],
                n_deals=int(n_deals),
                seed0=int(seed0),
                coupled=bool(coupled),
                workers=max(1, int(workers)),
            ))
        except Exception as exc:  # noqa: BLE001
            log.warning("Rust rollout_deck fallback to Python: %s", exc)
    seeds = list(range(int(seed0), int(seed0) + int(n_deals)))
    rows = []
    for d in decks:
        sc = _greedy(({**cfg, "deck": list(d)}, seeds))
        srt = sorted(sc)
        n = len(sc)
        mean = sum(sc) / n if n else 0.0
        sd = math.sqrt(sum((x - mean) ** 2 for x in sc) / (n - 1)) if n > 1 else 0.0
        rows.append({
            "mean": mean,
            "p10": _quantile_sorted(srt, 0.1) if srt else 0.0,
            "p50": _quantile_sorted(srt, 0.5) if srt else 0.0,
            "p90": _quantile_sorted(srt, 0.9) if srt else 0.0,
            "sd": sd,
            "scores": sc,
        })
    return rows


class Runner:
    """Runs games via Rust `gk_py` (`rollout_deck` + `play_game`, releasing GIL across threads) when
    available, or falls back to Python in `jobs` forked processes (or inline when jobs ≤ 1)."""

    def __init__(self, jobs: int = 1):
        self.jobs = jobs
        self._rust_mod = _rust.load()
        self._rust_lib = _rust.library() if self._rust_mod is not None else None
        self._use_rust = self._rust_mod is not None and self._rust_lib is not None
        if self._use_rust:
            self.pool = None
            self._tpool = ThreadPoolExecutor(max_workers=jobs) if jobs > 1 else None
        else:
            self.pool = ProcessPoolExecutor(jobs, mp_context=mp.get_context("fork")) if jobs > 1 else None
            self._tpool = None
        self.games = 0
        self.race_games = 0

    def _rust_greedy_group(self, group: tuple) -> list[tuple[str, list[float]]]:
        stage_json, items, seed0, count = group
        decks = [list(cfg["deck"]) for _, cfg in items]
        try:
            rows = self._rust_mod.rollout_deck(
                self._rust_lib,
                stage_json,
                decks,
                n_deals=count,
                seed0=seed0,
                coupled=True,
                workers=1,
            )
            return [(cid, [float(v) for v in row["scores"]]) for (cid, _), row in zip(items, rows)]
        except Exception as exc:  # noqa: BLE001
            log.warning("Rust memsets greedy group fallback to Python: %s", exc)
            seeds = list(range(seed0, seed0 + count))
            return [(cid, _greedy((cfg, seeds))) for cid, cfg in items]

    def _rust_race_one(self, job: tuple) -> float:
        cfg, seed, rollouts, solver, objective = job
        if solver != "race":
            return _race(job)
        try:
            scfg = seeded(cfg, seed)
            stage_json = json.dumps(_stage_payload(scfg), ensure_ascii=False)
            exam = self._rust_mod.PyExam.from_stage_json(self._rust_lib, stage_json, seed=int(seed))
            target = cfg.get("target") if objective == "target" else None
            res = exam.play_game(
                budget=600.0,
                max_rollouts=int(rollouts),
                target=None if target is None else float(target),
                objective=objective,
                workers=1,
                seed=int(seed),
            )
            return float(res["score"])
        except Exception as exc:  # noqa: BLE001
            log.warning("Rust memsets race fallback to Python: %s", exc)
            return _race(job)

    def greedy(self, work: list[tuple[str, dict, list[int]]]) -> dict[str, list[float]]:
        if self._use_rust:
            self.games += sum(len(seeds) for _, _, seeds in work)
            groups: dict[tuple[str, int, int], tuple[str, list[tuple[str, dict]]]] = {}
            order: list[tuple[str, int, int]] = []
            for cid, cfg, seeds in work:
                if not seeds:
                    continue
                gkey = _stage_group_key(cfg)
                for seed0, count in _contiguous_runs(seeds):
                    k = (gkey, seed0, count)
                    if k not in groups:
                        stage_json = json.dumps(_stage_payload({**cfg, "deck": []}), ensure_ascii=False)
                        groups[k] = (stage_json, [])
                        order.append(k)
                    groups[k][1].append((cid, cfg))
            jobs = [(groups[k][0], groups[k][1], k[1], k[2]) for k in order]
            it = self._tpool.map(self._rust_greedy_group, jobs) if self._tpool else map(self._rust_greedy_group, jobs)
            out: dict[str, list[float]] = {}
            for batch in it:
                for cid, scores in batch:
                    out.setdefault(cid, []).extend(scores)
            return out
        chunks = [(cid, cfg, seeds[i:i + 8]) for cid, cfg, seeds in work for i in range(0, len(seeds), 8)]
        self.games += sum(len(c[2]) for c in chunks)
        jobs = [(c[1], c[2]) for c in chunks]
        it = self.pool.map(_greedy, jobs) if self.pool else map(_greedy, jobs)
        out = {}
        for (cid, _, _), r in zip(chunks, it):
            out.setdefault(cid, []).extend(r)
        return out

    def race(self, work: list[tuple]) -> list[float]:
        self.race_games += len(work)
        if self._use_rust:
            return list(self._tpool.map(self._rust_race_one, work) if self._tpool else map(self._rust_race_one, work))
        return list(self.pool.map(_race, work) if self.pool else map(_race, work))

    def close(self):
        if self.pool:
            self.pool.shutdown()
        if self._tpool:
            self._tpool.shutdown()


# ───────────────────────────── the search over sets ─────────────────────────────

@dataclass
class Cls:
    """One distinct battle config and the sets that give it."""
    cid: str
    cfg: dict
    sets: list[MemSet]
    scores: list[float] = field(default_factory=list)   # greedy, seeds seed0, seed0+1, …
    race: list[float] = field(default_factory=list)


def _summ(xs: list[float], target, max_score) -> dict:
    if not xs:
        return {}
    srt = sorted(xs)

    def q(p: float) -> float:
        return srt[min(len(srt) - 1, int(p * len(srt)))]
    u = [utility(x, target, max_score) for x in xs]
    return {"n": len(xs), "mean": statistics.mean(xs), "p10": q(0.1), "p50": q(0.5), "p90": q(0.9),
            "p_target": (sum(x >= target for x in xs) / len(xs)) if target else None,
            "utility": statistics.mean(u), "finals": [round(x) for x in srt]}


def _paired(a: list[float], b: list[float], target, max_score) -> tuple[float, float]:
    """(mean of utility(a) − utility(b) over the common seeds, its SE)."""
    n = min(len(a), len(b))
    d = [utility(a[i], target, max_score) - utility(b[i], target, max_score) for i in range(n)]
    if n < 2:
        return (d[0] if d else 0.0), float("inf")
    return statistics.mean(d), statistics.stdev(d) / math.sqrt(n)


HELD_OUT_OFFSET = 200000   # greedy check seeds for the finalists, apart from the ones that picked them


def set_key(s: MemSet) -> str:
    return " + ".join(s.members())


def parse_set_key(key: str) -> MemSet:
    """`Main + Sub + …` (any Sub order, spaces around + optional) → the MemSet."""
    main, *subs = [x.strip() for x in key.split(" + ")]
    return MemSet(main, tuple(sorted(subs)))


def rank(cat: dict, bases: dict[str, dict], *, subs: int = 3, cross_plan: bool = False, seeds: int = 200,
         n0: int = 16, seed0: int = 0, exhaustive: int = 256, beam: int = 8, pool_size: int = 32,
         max_sets: int = 2000, finalists: int = 3, race_seeds: int = 32, race_block: int = 8,
         race_z: float = RACE_Z, probe: int = 64, rollouts: int = ROLLOUTS, solver: str = "race",
         play_objective: str = "mean", beyond_limit: float = 0.1, only: list[MemSet] | None = None,
         measured: dict[str, dict] | None = None, jobs: int = 1, log=None,
         stage_table: stagepct.StageTable | None = None, fit_pct: bool = False) -> dict:
    """Rank the catalogue's sets on a stage (`bases`: plan → base config, all of one stage). See the module
    docstring for the method. `race_seeds` = 0 skips the race. `only` ranks just these sets (all played);
    `measured` maps `set_key(set)` → the agent's read {vo_pct, da_pct, vi_pct, stamina?} (`rerank`).
    `stage_table` (stagepct.resolve) computes every set's % exactly; without it the % is fitted (`fit_pct`: on
    purpose, so no warning). Each row's `pct_how` says how the table's config was found. Returns a
    JSON-able dict, best set first."""
    t0 = time.time()
    log = log or (lambda *_: None)
    if not bases:
        raise ValueError("no base stage config: nothing to play the sets on")
    mems = memories(cat)
    model = StatModel.fit(mems)
    basics = cat.get("basics")
    sub_groups = (cat.get("answers") or {}).get("sub_groups")
    stage = next(iter(bases.values())).get("stage")
    max_score = stage in MAX_SCORE_STAGES
    target = next(iter(bases.values())).get("target")
    no_main = sorted(k for k, m in mems.items() if not can_main(m))
    no_sub = sorted(k for k, m in mems.items() if not can_sub(m))
    bad_power = sorted(implausible_power(mems))
    for what, keys in (("cannot be Main (stats or 体力 unread)", no_main), ("cannot be Sub (no as_sub)", no_sub),
                       ("implausible ステージ総合力", bad_power)):
        if keys:
            log(f"warning: {len(keys)} {what}: {', '.join(keys)}")
    bad_groups = unknown_sub_groups(mems, sub_groups)
    if bad_groups:
        log(f"warning: answers.sub_groups names no catalogue group: {', '.join(bad_groups)}")
    read_stage = cat.get("stage") if cat.get("stage") not in (None, stage) else None
    if stage_table is not None:
        t = stage_table.describe()
        log(f"stage %: computed with exam config {t['config']} ({t['how']}: {t['basis']})")
        for n in t["notes"]:
            log(f"warning: stage %: {n}")
    else:
        log("stage %: fitted from the catalogue reads (asked for)" if fit_pct else
            "warning: no exam config for this stage: the % is fitted from the catalogue reads, not computed")
        if read_stage is not None:
            log(f"warning: the catalogue's % were read on stage {read_stage}, not {stage}: every % is unresolved")
    all_sets = list(only) if only is not None else enumerate_sets(mems, subs, cross_plan, sub_groups)
    reads = {parse_set_key(k): v for k, v in (measured or {}).items()}
    stray = sorted(set_key(x) for x in set(reads) - set(all_sets))
    if stray:
        raise ValueError(f"measured reads for sets that are not ranked: {'; '.join(stray)}")
    classes: dict[str, Cls] = {}
    of_set: dict[MemSet, str] = {}
    skipped = []
    for s in all_sets:
        cfg = set_config(mems, s, bases, model, basics, reads.get(s), beyond_limit, read_stage, stage_table)
        if cfg is None:
            skipped.append(s)
            continue
        st = cfg["memset"]["stats"]
        if st.get("computed") and any(st["computed"][k] != round(st["mults"][k] * 100) for k in TYPES):
            log(f"warning: {set_key(s)}: read {[round(st['mults'][k] * 100) for k in TYPES]}% but computed "
                f"{[st['computed'][k] for k in TYPES]}%: the read is used")
        sig = signature(cfg)
        if sig not in classes:
            classes[sig] = Cls(f"c{len(classes)}", cfg, [])
        classes[sig].sets.append(s)
        of_set[s] = sig
    if not classes:
        raise ValueError(f"no set has a base stage config: bases for {sorted(bases)}, Mains' plans "
                         f"{sorted({mems[s.main].plan for s in all_sets}) or 'none (no memory can be Main)'}")
    by_shape: dict[str, list[str]] = {}
    for sig, c in classes.items():
        shape = json.dumps([sorted(Counter(c.cfg["deck"]).items()), c.cfg["items"], c.cfg["custom"],
                            c.cfg["stamina"], _order(c.cfg["mults"])], ensure_ascii=False)
        by_shape.setdefault(shape, []).append(sig)
    dom: dict[str, str] = {}
    if only is None:
        for sigs in by_shape.values():
            for a in sigs:
                for b in sigs:
                    if a != b and dominated(classes[a].cfg, classes[b].cfg):
                        dom[a] = b
                        break
    live = [sig for sig in classes if sig not in dom]

    def rep(sig: str | None) -> str | None:
        while sig in dom:
            sig = dom[sig]
        return sig
    log(f"{len(all_sets)} sets, {len(classes)} distinct configs, {len(dom)} dominated, {len(live)} to rank"
        f"{'' if not skipped else f', {len(skipped)} without a base config'}")

    runner = Runner(jobs)
    seed_list = list(range(seed0, seed0 + seeds))

    def evaluate(sigs: list[str], n: int) -> None:
        work = [(sig, classes[sig].cfg, seed_list[len(classes[sig].scores):n]) for sig in sigs
                if len(classes[sig].scores) < n]
        for sig, r in runner.greedy(work).items():
            classes[sig].scores.extend(r)

    def u(sig: str) -> float:
        sc = classes[sig].scores
        return statistics.mean(utility(x, target, max_score) for x in sc) if sc else -math.inf

    n0 = min(n0, seeds)
    base_set = power_top(mems, subs, cross_plan, sub_groups=sub_groups) if only is None else None
    base_sig = of_set.get(base_set) if base_set else None   # played as is, dominated or not: the reference
    converged = None
    probe_info = None
    held: dict[str, list[float]] = {}
    race_order = None
    race_resolved = False
    try:
        if len(live) <= exhaustive or only is not None:
            mode = "exhaustive" if only is None else "given"
            pool = list(live)
            evaluate(pool, n0)
        else:
            mode = "local"
            liveset = set(live)

            def norm(s: MemSet | None) -> str | None:
                sig = rep(of_set.get(s)) if s else None
                return sig if sig in liveset else None

            starts = {norm(power_top(mems, subs, cross_plan, main=k, sub_groups=sub_groups))
                      for k, m in mems.items() if can_main(m)}
            starts.discard(None)
            seen = set(starts)
            evaluate(list(starts), n0)
            cur = sorted(seen, key=u, reverse=True)[:beam]
            converged = False
            while len(seen) < max_sets:
                nb = set()
                for sig in cur:
                    for s in classes[sig].sets[:1]:
                        for t in neighbours(mems, s, subs, cross_plan, sub_groups):
                            x = norm(t)
                            if x and x not in seen:
                                nb.add(x)
                nb = sorted(nb)[: max(0, max_sets - len(seen))]
                if not nb:
                    converged = True
                    break
                seen.update(nb)
                evaluate(nb, n0)
                new = sorted(seen, key=u, reverse=True)[:beam]
                log(f"  local search: {len(seen)} played, best {u(new[0]):,.0f}")
                if set(new) == set(cur):
                    converged = True
                    break
                cur = new
            best_seen = sorted(seen, key=u, reverse=True)
            edge = u(best_seen[min(pool_size, len(best_seen)) - 1])
            rest_live = sorted(liveset - seen)
            sample = random.Random(f"probe:{seed0}").sample(rest_live, min(probe, len(rest_live)))
            evaluate(sample, n0)
            probe_info = {"n": len(sample), "beat_top": sum(u(x) > u(best_seen[0]) for x in sample),
                          "beat_pool": sum(u(x) > edge for x in sample)}
            seen.update(sample)
            log(f"  probe: {probe_info}")
            pool = sorted(seen, key=u, reverse=True)[:pool_size]
        n = n0
        while True:
            pool.sort(key=u, reverse=True)
            if n >= seeds:
                break
            n = min(seeds, n * 2)
            lead = pool[0]
            keep = pool[: max(finalists, math.ceil(len(pool) / 2))]
            for sig in pool[len(keep):]:
                d, se = _paired(classes[sig].scores, classes[lead].scores, target, max_score)
                if d + 2 * se >= 0 and len(keep) < max(finalists, math.ceil(len(pool) * 3 / 4)):
                    keep.append(sig)
            pool = keep
            evaluate(pool, n)
            log(f"  halving: {len(pool)} sets at {n} seeds")
        if base_sig and base_sig in classes:
            evaluate([base_sig], seeds)
        final = pool[:finalists]
        greedy_order = list(final)
        if len(final) > 1:
            ho = list(range(seed0 + HELD_OUT_OFFSET, seed0 + HELD_OUT_OFFSET + seeds))
            res = runner.greedy([(sig, classes[sig].cfg, ho) for sig in final])
            held = {sig: res[sig] for sig in final}
        racing = final + ([base_sig] if base_sig and base_sig not in final else [])
        race_list = list(range(seed0 + RACE_SEED_OFFSET, seed0 + RACE_SEED_OFFSET + race_seeds))
        done = 0
        while race_seeds > 0 and racing and done < race_seeds:
            block = race_list[done:done + race_block]
            work = [(classes[sig].cfg, sd, rollouts, solver, play_objective) for sig in racing for sd in block]
            res = runner.race(work)
            for i, sig in enumerate(racing):
                classes[sig].race.extend(res[i * len(block):(i + 1) * len(block)])
            done += len(block)
            race_order = sorted(final, key=lambda sig: statistics.mean(
                utility(x, target, max_score) for x in classes[sig].race), reverse=True)
            z = None
            if len(race_order) > 1:
                d, se = _paired(classes[race_order[0]].race, classes[race_order[1]].race, target, max_score)
                z = d / se if 0 < se < float("inf") else (math.inf if d > 0 and se == 0 else None)
            log(f"  race: {len(racing)} sets × {done} seeds, top z {z if z is None else round(z, 2)}")
            if len(race_order) < 2 or (z is not None and z >= race_z):
                race_resolved = True
                break
        if race_order and race_resolved:
            final = race_order
    finally:
        runner.close()

    played = [sig for sig in classes if classes[sig].scores]
    rest = sorted((sig for sig in played if sig not in final), key=lambda sig: (len(classes[sig].scores), u(sig)),
                  reverse=True)
    ordered = final + rest
    top = final[0] if final else None
    second = final[1] if len(final) > 1 else None
    stab = {"mode": mode, "sets": len(all_sets), "configs": len(classes), "dominated": len(dom), "live": len(live),
            "played_configs": len(played), "played_sets": sum(len(classes[s].sets) for s in played),
            "fraction_played": round(sum(len(classes[s].sets) for s in played) / max(1, len(all_sets)), 4),
            "local_search_converged": converged, "probe": probe_info, "greedy_games": runner.games,
            "race_games": runner.race_games, "seconds": round(time.time() - t0, 1),
            "top_from": "race" if race_order and race_resolved else "greedy"}
    if top and second:
        d, se = _paired(held[top], held[second], target, max_score)
        stab["held_out_greedy_z"] = round(d / se, 2) if 0 < se < float("inf") else None
        stab["held_out_greedy_bootstrap"] = bootstrap_top([held[s] for s in final], target, max_score)
        stab["held_out_keeps_order"] = sorted(final, key=lambda s: -statistics.mean(
            utility(x, target, max_score) for x in held[s])) == final
        if classes[top].race and classes[second].race:
            d, se = _paired(classes[top].race, classes[second].race, target, max_score)
            stab["race_z"] = round(d / se, 2) if 0 < se < float("inf") else None
            stab["race_bootstrap"] = bootstrap_top([classes[s].race for s in final], target, max_score)
            stab["race_seeds_played"] = len(classes[top].race)
            stab["race_agrees_with_greedy"] = race_order == greedy_order
    if not top:
        stab["top_resolved"] = False
    elif second is None:
        stab["top_resolved"] = True
    elif race_seeds > 0:
        stab["top_resolved"] = race_resolved
    else:
        stab["top_resolved"] = (stab.get("held_out_greedy_z") or 0) >= race_z
    stab["top_pct_unresolved"] = bool(top and classes[top].cfg["memset"]["stats"]["unresolved"])
    base_deck = classes[base_sig].cfg["deck"] if base_sig else []
    rows = [row(classes[sig], mems, base_deck, target, max_score, held.get(sig)) for sig in ordered]
    return {"idol": cat.get("idol"), "stage": stage, "max_score": max_score, "target": target, "subs": subs,
            "cross_plan": cross_plan, "sub_groups": sub_groups, "seeds": seeds, "seed0": seed0, "n0": n0,
            "race_seeds": race_seeds, "rollouts": rollouts, "solver": solver, "play_objective": play_objective,
            "beyond_limit": beyond_limit,
            "objective": "mean" if max_score or not target else "P(score >= target), then mean",
            "baseline": row(classes[base_sig], mems, base_deck, target, max_score) if base_sig else None,
            "finalists": [set_key(classes[sig].sets[0]) for sig in final],
            "memories_not_main": no_main, "memories_not_sub": no_sub, "implausible_power": bad_power,
            "unknown_sub_groups": bad_groups, "pct_read_stage": read_stage,
            "stage_table": stage_table.describe() if stage_table else None,
            "stability": stab, "sets": rows}


def rerank(cat: dict, bases: dict[str, dict], result: dict, measured: dict[str, dict], **kw) -> dict:
    """Rank a result's finalists again with the stats the agent read on the preview: `measured` maps each
    finalist's key (`result["finalists"]`) → {vo_pct, da_pct, vi_pct, stamina?}. A finalist without a read
    keeps its computed (or fitted) %."""
    sets = [parse_set_key(k) for k in result["finalists"]]
    kw.setdefault("finalists", len(sets))
    return rank(cat, bases, only=sets, measured=measured, **kw)


def neighbours(mems: dict[str, Memory], s: MemSet, subs: int, cross_plan: bool,
               sub_groups: dict | None = None) -> list[MemSet]:
    """Sets one change away: one Sub swapped for another allowed memory, or the Main replaced (by a Sub, which
    then leaves the Subs, or by any other memory)."""
    out = []
    for i, _ in enumerate(s.subs):
        for new in sub_pool(mems, s.main, cross_plan, sub_groups):
            if new not in s.subs:
                out.append(MemSet(s.main, tuple(sorted(s.subs[:i] + (new,) + s.subs[i + 1:]))))
    for new in sorted(k for k, m in mems.items() if can_main(m) and k != s.main):
        pool = set(sub_pool(mems, new, cross_plan, sub_groups))
        rest = [k for k in s.subs if k != new] + ([s.main] if new in s.subs else [])
        rest = [k for k in rest if k in pool]
        if len(rest) == min(subs, len(pool)):
            out.append(MemSet(new, tuple(sorted(rest))))
    return out


def bootstrap_top(samples: list[list[float]], target, max_score, n: int = 1000) -> float | None:
    """P(the first stays the best) when the seeds are resampled (paired: one index draw for all)."""
    m = min((len(x) for x in samples), default=0)
    if m < 2 or len(samples) < 2:
        return None
    us = [[utility(x, target, max_score) for x in xs[:m]] for xs in samples]
    rng = random.Random(0)
    hits = 0
    for _ in range(n):
        idx = [rng.randrange(m) for _ in range(m)]
        means = [sum(u[i] for i in idx) for u in us]
        hits += means[0] >= max(means[1:])
    return round(hits / n, 3)


def row(c: Cls, mems: dict[str, Memory], base_deck: list[str], target, max_score,
        held: list[float] | None = None) -> dict:
    st = c.cfg["memset"]["stats"]
    diff_in = Counter(c.cfg["deck"]) - Counter(base_deck)
    diff_out = Counter(base_deck) - Counter(c.cfg["deck"])
    s0 = c.sets[0]
    return {"key": set_key(s0), "main": s0.main, "subs": list(s0.subs), "same_battle": [x.members() for x in c.sets[1:]],
            "plan": mems[s0.main].plan, "power": [mems[k].power for k in s0.members()],
            "deck": c.cfg["deck"], "deck_vs_power_top": {"in": sorted(diff_in.elements()),
                                                         "out": sorted(diff_out.elements())},
            "items": c.cfg["items"][:len(mems[s0.main].items)], "mults": c.cfg["mults"], "stamina": c.cfg["stamina"],
            "stats": {k: st[k] for k in TYPES}, "pct_source": st["source"], "pct_how": st.get("how"),
            "pct_beyond": st["beyond"],
            "extrapolated": st["extrapolated"], "pct_unresolved": st["unresolved"], "missing_pct": st["missing"],
            "greedy": _summ(c.scores, target, max_score), "greedy_held_out": _summ(held or [], target, max_score),
            "race": _summ(c.race, target, max_score),
            "notes": sorted(set(c.cfg["memset"]["notes"]))}


def load_catalogue(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def memories_dir() -> Path:
    root = Path(os.environ["GK_DATA"]) if os.environ.get("GK_DATA") else Path(__file__).resolve().parents[3] / "data"
    return root / "road" / "memories"


def default_sub_slots(stage: int) -> int:
    """Default アイドルへの道 Sub slots by stage tier when `subs_by_stage` has not recorded `stage`:
    stages 1–9 take 1 Sub, 10–18 take 2, and 19+ take 3."""
    return 1 if stage <= 9 else 2 if stage <= 18 else 3


def sub_slots(cat: dict, stage: int, given: int | None = None) -> int:
    """Sub slots on a stage: `given` (0 is a real answer), else the catalogue's `subs_by_stage`,
    else the Idol Road stage tier (`default_sub_slots`)."""
    if given is not None:
        return given
    v = (cat.get("subs_by_stage") or {}).get(str(stage))
    return int(v) if v is not None else default_sub_slots(stage)
