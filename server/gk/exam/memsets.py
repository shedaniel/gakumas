"""Rank アイドルへの道 memory sets (one Main + the stage's Subs) by simulation, offline.

Input: an idol's memory catalogue (`<data dir>/road/memories/<idol>.json`, docs/research/memory-catalogue.md) and,
per plan family, a base stage config (events, the stage's own P items, turns, rivals, `target`), which the
caller builds (tools/exam/memsets.py does it from master data, as road_estimate.py does).

    mems = memories(catalogue)                      # cards resolved to rule DB names
    model = StatModel.fit(mems)                     # stat → stage % per plan, monotone
    result = rank(catalogue, bases, subs=3, ...)    # the search below; result["sets"][0] is the best

A set's battle config: deck = the Main's cards + the Subs' cards + the Main plan's basic cards, minus
`restricted` cards and minus a second copy of a 重複不可 card; items = the Main's items + the stage's items of the
Main's plan family; Vo/Da/Vi = the Main's `as_main` + the Subs' `as_sub` deltas, turned into the stage % by the
monotone fit of the catalogue's (stat, %) samples for that plan; 体力 likewise summed.

Evaluation is simulation only. `utility` per game = score on a max-score stage (MAX_SCORE_STAGES), else
BIG × [score ≥ target] + score, so a mean of it ranks by P(rank wanted), then the mean. Every set plays the same
seeds (paired: `stage.build(config, seed)` and the turn-type draw use only the seed), so differences between sets
are tight. The search over sets (`rank`):

1. enumerate every set, build each one's battle config, merge sets with the same config, and drop a set when
   another with the same deck, items, plan and 体力 has every multiplier ≥ (the same turn-type order): exact
   dominance, since a higher multiplier never lowers a score the same plays reach (skipped when a rule tests
   the score);
2. screen with greedy self-play (`search.playout`): every class when there are at most `exhaustive` of them,
   else a beam local search (neighbours swap one Sub or the Main) from each Main's ステージ総合力-top set, then
   `probe` random unplayed sets as a check on what the local search missed;
3. successive halving on paired seeds (n0, 2·n0, … up to `seeds`), keeping the better half and anything within
   2 SE of the leader;
4. the `finalists` best (and the ステージ総合力 top set, for reference) are played by the real search (`race`,
   `rollouts` a decision, deterministic) on fresh seeds, `race_block` at a time, until the top leads the
   runner-up by `race_z` paired SE or `race_seeds` are played, and ranked by the same utility.

The result says what fraction of sets was played, whether the local search converged, the greedy paired z of
the top over the runner-up, a seed-bootstrap P(top stays top), and whether race kept greedy's order.
"""
from __future__ import annotations

import itertools
import json
import math
import multiprocessing as mp
import os
import random
import re
import statistics
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import search, sim
from .compiler import compile_stage
from .rulelang import card_db, item_db, stage_source
from .stage import build

TYPES = ("vo", "da", "vi")
MAX_SCORE_STAGES = {24}   # as gk.agent.road: stages scored for points, not rank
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
WEAK_SCORE = 0.5          # a catalogue match score below this is flagged as a weak read


# ───────────────────────────── catalogue → memories ─────────────────────────────

def _key(name: str) -> str:
    """A name with OCR variants folded: spaces, +, ♪/』, !/！ dropped; 一 → ー, 三 → ミ (the rule DB's names
    are OCR'd: 輝くキ三へ, 虹色ドリーマ一, かましちゃえ』 / かましちゃえ♪ +)."""
    s = re.sub(r"[\s+＋』『♪!！]", "", name or "")
    return s.replace("一", "ー").replace("三", "ミ")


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
    custom: tuple[tuple[str, tuple[str, ...]], ...] = ()   # (card name, customised lines), when given
    notes: tuple[str, ...] = ()


def memories(cat: dict) -> dict[str, Memory]:
    """key → Memory, with card and item names resolved to the rule DBs. What cannot be resolved or was read
    weakly is kept in `notes` (and left out of the deck), never guessed."""
    items = {re.sub(r"\s", "", k): (k, v) for k, v in item_db().items()}
    out = {}
    for m in cat.get("memories") or []:
        notes, cards, custom = [], [], []
        for c in m.get("cards") or []:
            name, note = resolve_card(c)
            if note:
                notes.append(note)
            if c.get("score") is not None and c["score"] < WEAK_SCORE:
                notes.append(f"{c.get('name')}: weak read ({c['score']:.2f})")
            if c.get("restricted") is None:
                notes.append(f"{c.get('name')}: 制限 unread, taken as not restricted")
            if name:
                cards.append((name, bool(c.get("restricted"))))
                if c.get("custom"):
                    custom.append((name, tuple(c["custom"])))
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
                               custom=tuple(custom), notes=tuple(notes))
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
    """A monotone (non-decreasing) map stat → %, piecewise linear through the PAV fit of the samples.
    Outside the samples it extends the end segment's slope (one sample: proportional) and says so."""
    xs: list[float]
    ys: list[float]

    @classmethod
    def of(cls, points: list[tuple[float, float]]) -> Fit | None:
        by: dict[float, list[float]] = {}
        for x, y in points:
            by.setdefault(float(x), []).append(float(y))
        xs = sorted(by)
        if not xs:
            return None
        return cls(xs, _pav(xs, [statistics.mean(by[x]) for x in xs]))

    def __call__(self, x: float) -> tuple[float, bool]:
        xs, ys = self.xs, self.ys
        if len(xs) == 1:
            return (ys[0] if x == xs[0] else ys[0] * x / xs[0] if xs[0] else ys[0]), x != xs[0]
        if x < xs[0] or x > xs[-1]:
            i = 0 if x < xs[0] else len(xs) - 2
            slope = max(0.0, (ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]))
            end = 0 if x < xs[0] else -1
            return max(0.0, ys[end] + slope * (x - xs[end])), True
        for i in range(len(xs) - 1):
            if xs[i] <= x <= xs[i + 1]:
                t = (x - xs[i]) / (xs[i + 1] - xs[i])
                return ys[i] + t * (ys[i + 1] - ys[i]), False
        return ys[-1], False


@dataclass
class StatModel:
    """Per plan and stat, the fit of the `as_main` samples (the % differs by the Main's plan family on the
    same stage: mp-gam-tile Da 2957 → 3262% under 好調, mp-main Da 4001 → 2962% under 好印象)."""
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

    def pct(self, plan: str, k: str, x: float) -> tuple[float | None, bool]:
        f = self.fits.get((plan, k))
        return f(x) if f else (None, True)


# ───────────────────────────── sets ─────────────────────────────

@dataclass(frozen=True)
class MemSet:
    main: str
    subs: tuple[str, ...]     # sorted: the Sub order is ours to pick (see build_deck)

    def members(self) -> list[str]:
        return [self.main, *self.subs]


def can_main(m: Memory) -> bool:
    a = m.as_main or {}
    return all(a.get(k) is not None for k in TYPES) and m.plan in PLAN_FAMILY


def can_sub(m: Memory) -> bool:
    return m.as_sub is not None


def sub_pool(mems: dict[str, Memory], main: str, cross_plan: bool) -> list[str]:
    p = mems[main].plan
    return sorted(k for k, m in mems.items() if k != main and can_sub(m) and (cross_plan or m.plan == p))


def enumerate_sets(mems: dict[str, Memory], subs: int, cross_plan: bool = False) -> list[MemSet]:
    """Every set: any memory with `as_main` as Main, `subs` Subs from the rest (the Main's plan only unless
    `cross_plan`). When fewer than `subs` are allowed, all of them (a slot stays empty)."""
    out = []
    for main in sorted(k for k, m in mems.items() if can_main(m)):
        pool = sub_pool(mems, main, cross_plan)
        for c in itertools.combinations(pool, min(subs, len(pool))):
            out.append(MemSet(main, tuple(c)))
    return out


def power_top(mems: dict[str, Memory], subs: int, cross_plan: bool = False, main: str | None = None) -> MemSet | None:
    """The set the game's ステージ総合力 picks (form_deck): the highest-power Main, then the highest-power Subs."""
    def pw(k):
        return (-(mems[k].power or 0), k)
    mains = [main] if main else sorted((k for k, m in mems.items() if can_main(m)), key=pw)
    if not mains:
        return None
    pool = sorted(sub_pool(mems, mains[0], cross_plan), key=pw)
    return MemSet(mains[0], tuple(sorted(pool[:subs])))


def base_name(name: str) -> str:
    return _key(name)


def build_deck(mems: dict[str, Memory], s: MemSet, basics: dict | None = None) -> tuple[list[str], list[str]]:
    """(deck, notes): the Main's cards, the Subs' cards, the Main plan's 2 basics; `restricted` cards left out
    and a 重複不可 card (rule flag `unique`, upgraded or not) kept once. The Main's copy wins; among Subs the
    upgraded copy wins, since the Sub order is ours to choose (ASSUMPTION: the game marks the later slot's copy
    重複)."""
    db = card_db()
    notes = []
    plan = mems[s.main].plan
    bas = (basics or {}).get(plan) or BASICS.get(plan)
    if bas is None:
        notes.append(f"no basic cards known for {plan}")
    deck = [n for n, r in mems[s.main].cards if not r]
    seen = {base_name(n) for n in deck if "unique" in (db.get(n, {}).get("flags") or [])}
    sub_cards = [n for k in s.subs for n, r in mems[k].cards if not r]
    # upgraded first among the Subs' unique cards, stable otherwise
    order = sorted(range(len(sub_cards)), key=lambda i: (not db.get(sub_cards[i], {}).get("upgraded"), i))
    keep = [False] * len(sub_cards)
    for i in order:
        n = sub_cards[i]
        if "unique" in (db.get(n, {}).get("flags") or []):
            b = base_name(n)
            if b in seen:
                continue
            seen.add(b)
        keep[i] = True
    deck += [n for n, k in zip(sub_cards, keep) if k]
    deck += list(bas or ())
    return deck, notes


def set_stats(mems: dict[str, Memory], s: MemSet, model: StatModel) -> dict:
    """{vo, da, vi, stamina, mults: {vo, da, vi}, extrapolated: [stat …], missing: [stat …]}."""
    a = mems[s.main].as_main or {}
    plan = mems[s.main].plan
    out: dict = {"mults": {}, "extrapolated": [], "missing": []}
    for k in TYPES + ("stamina",):
        v = a.get(k) or 0
        for sub in s.subs:
            v += (mems[sub].as_sub or {}).get(k) or 0
        out[k] = v
    for k in TYPES:
        exact = a.get(f"{k}_pct") if not s.subs and a.get(f"{k}_pct") is not None else None
        pct, extra = (exact, False) if exact is not None else model.pct(plan, k, out[k])
        if pct is None:
            out["missing"].append(k)
            pct = 100.0
        if extra:
            out["extrapolated"].append(k)
        out["mults"][k] = round(pct / 100, 4)
    return out


def _custom(mems: dict[str, Memory], s: MemSet) -> tuple[dict, list[str]]:
    out, notes = {}, []
    for k in s.members():
        for name, lines in mems[k].custom:
            if name in out and list(lines) != out[name]:
                notes.append(f"{name}: two customised versions, kept {s.members()[0]}'s")
                continue
            out.setdefault(name, list(lines))
    return out, notes


_COMPILED: dict[str, dict] = {}


def set_config(mems: dict[str, Memory], s: MemSet, bases: dict[str, dict], model: StatModel,
               basics: dict | None = None) -> dict | None:
    """The set's battle config: the base config of the Main's plan with this deck, items, multipliers, 体力
    and customised cards, compiled (cached by its text: events, items, custom). None without a base."""
    m = mems[s.main]
    base = bases.get(m.plan)
    if base is None:
        return None
    deck, notes = build_deck(mems, s, basics)
    st = set_stats(mems, s, model)
    custom, cn = _custom(mems, s)
    items = [list(t) for t in m.item_texts] + list(base.get("items") or [])
    cfg = {k: v for k, v in base.items() if k not in ("rules",)}
    cfg.update(deck=deck, items=items, custom=custom, mults=st["mults"],
               stamina=int(st["stamina"] or 30), max_stamina=int(st["stamina"] or 30))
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


class Runner:
    """Runs games in `jobs` processes (fork), or in this process when jobs ≤ 1."""

    def __init__(self, jobs: int = 1):
        self.jobs = jobs
        self.pool = ProcessPoolExecutor(jobs, mp_context=mp.get_context("fork")) if jobs > 1 else None
        self.games = 0
        self.race_games = 0

    def greedy(self, work: list[tuple[str, dict, list[int]]]) -> dict[str, list[float]]:
        chunks = [(cid, cfg, seeds[i:i + 8]) for cid, cfg, seeds in work for i in range(0, len(seeds), 8)]
        self.games += sum(len(c[2]) for c in chunks)
        jobs = [(c[1], c[2]) for c in chunks]
        it = self.pool.map(_greedy, jobs) if self.pool else map(_greedy, jobs)
        out: dict[str, list[float]] = {}
        for (cid, _, _), r in zip(chunks, it):
            out.setdefault(cid, []).extend(r)
        return out

    def race(self, work: list[tuple]) -> list[float]:
        self.race_games += len(work)
        return list(self.pool.map(_race, work) if self.pool else map(_race, work))

    def close(self):
        if self.pool:
            self.pool.shutdown()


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
            "utility": statistics.mean(u)}


def _paired(a: list[float], b: list[float], target, max_score) -> tuple[float, float]:
    """(mean of utility(a) − utility(b) over the common seeds, its SE)."""
    n = min(len(a), len(b))
    d = [utility(a[i], target, max_score) - utility(b[i], target, max_score) for i in range(n)]
    if n < 2:
        return (d[0] if d else 0.0), float("inf")
    return statistics.mean(d), statistics.stdev(d) / math.sqrt(n)


def rank(cat: dict, bases: dict[str, dict], *, subs: int = 3, cross_plan: bool = False, seeds: int = 200,
         n0: int = 16, seed0: int = 0, exhaustive: int = 256, beam: int = 8, pool_size: int = 32,
         max_sets: int = 2000, finalists: int = 3, race_seeds: int = 32, race_block: int = 8,
         race_z: float = 2.0, probe: int = 64, rollouts: int = 32, solver: str = "race",
         play_objective: str = "mean", jobs: int = 1, log=None) -> dict:
    """Rank the catalogue's sets on a stage (`bases`: plan → base config, all of one stage). See the module
    docstring for the method. `race_seeds` = 0 skips the race. Returns a JSON-able dict, best set first."""
    t0 = time.time()
    log = log or (lambda *_: None)
    mems = memories(cat)
    model = StatModel.fit(mems)
    basics = cat.get("basics")
    stage = next(iter(bases.values())).get("stage") if bases else None
    max_score = stage in MAX_SCORE_STAGES
    all_sets = enumerate_sets(mems, subs, cross_plan)
    classes: dict[str, Cls] = {}
    of_set: dict[MemSet, str] = {}
    skipped = []
    for s in all_sets:
        cfg = set_config(mems, s, bases, model, basics)
        if cfg is None:
            skipped.append(s)
            continue
        sig = signature(cfg)
        if sig not in classes:
            classes[sig] = Cls(f"c{len(classes)}", cfg, [])
        classes[sig].sets.append(s)
        of_set[s] = sig
    # exact dominance
    by_shape: dict[str, list[str]] = {}
    for sig, c in classes.items():
        shape = json.dumps([sorted(Counter(c.cfg["deck"]).items()), c.cfg["items"], c.cfg["custom"],
                            c.cfg["stamina"], _order(c.cfg["mults"])], ensure_ascii=False)
        by_shape.setdefault(shape, []).append(sig)
    dom: dict[str, str] = {}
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
    target = next(iter(bases.values())).get("target") if bases else None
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
    base_set = power_top(mems, subs, cross_plan)
    base_sig = of_set.get(base_set) if base_set else None   # played as is, dominated or not: the reference
    converged = None
    probe_info = None
    try:
        if len(live) <= exhaustive:
            mode = "exhaustive"
            pool = list(live)
            evaluate(pool, n0)
        else:
            mode = "local"
            liveset = set(live)

            def norm(s: MemSet | None) -> str | None:
                sig = rep(of_set.get(s)) if s else None
                return sig if sig in liveset else None

            starts = {norm(power_top(mems, subs, cross_plan, main=k)) for k, m in mems.items() if can_main(m)}
            starts.discard(None)
            seen = set(starts)
            evaluate(list(starts), n0)
            cur = sorted(seen, key=u, reverse=True)[:beam]
            converged = False
            while len(seen) < max_sets:
                nb = set()
                for sig in cur:
                    for s in classes[sig].sets[:1]:
                        for t in neighbours(mems, s, subs, cross_plan):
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
        # successive halving on paired seeds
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
        # the real search on the finalists (+ the ステージ総合力 top set, for reference)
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
            final.sort(key=lambda sig: statistics.mean(utility(x, target, max_score) for x in classes[sig].race),
                       reverse=True)
            z = None
            if len(final) > 1:
                d, se = _paired(classes[final[0]].race, classes[final[1]].race, target, max_score)
                z = d / se if 0 < se < float("inf") else None
            log(f"  race: {len(racing)} sets × {done} seeds, top z {z if z is None else round(z, 2)}")
            if z is not None and z >= race_z:
                break
    finally:
        runner.close()

    played = [sig for sig in classes if classes[sig].scores]
    rest = sorted((sig for sig in played if sig not in final), key=lambda sig: (len(classes[sig].scores), u(sig)),
                  reverse=True)
    ordered = final + rest
    # stability
    top, second = (final + [None, None])[:2]
    stab = {"mode": mode, "sets": len(all_sets), "configs": len(classes), "dominated": len(dom), "live": len(live),
            "played_configs": len(played), "played_sets": sum(len(classes[s].sets) for s in played),
            "fraction_played": round(sum(len(classes[s].sets) for s in played) / max(1, len(all_sets)), 4),
            "local_search_converged": converged, "probe": probe_info, "greedy_games": runner.games,
            "race_games": runner.race_games,
            "seconds": round(time.time() - t0, 1)}
    g1 = greedy_order[0] if greedy_order else None
    g2 = greedy_order[1] if len(greedy_order) > 1 else None
    if g1 and g2:
        d, se = _paired(classes[g1].scores, classes[g2].scores, target, max_score)
        stab["greedy_top_z"] = round(d / se, 2) if se and se != float("inf") else None
        stab["greedy_bootstrap_top"] = bootstrap_top([classes[s].scores for s in greedy_order], target, max_score)
    if race_seeds > 0 and top and second and classes[top].race:
        d, se = _paired(classes[top].race, classes[second].race, target, max_score)
        stab["race_top_z"] = round(d / se, 2) if se and se != float("inf") and se > 0 else None
        stab["race_bootstrap_top"] = bootstrap_top([classes[s].race for s in final], target, max_score)
        stab["race_kept_greedy_order"] = final == greedy_order
        stab["race_seeds_played"] = len(classes[top].race)
    base_deck = classes[base_sig].cfg["deck"] if base_sig else []
    rows = [row(classes[sig], mems, base_deck, target, max_score) for sig in ordered]
    return {"idol": cat.get("idol"), "stage": stage, "max_score": max_score, "target": target, "subs": subs,
            "cross_plan": cross_plan, "seeds": seeds, "seed0": seed0, "n0": n0, "race_seeds": race_seeds,
            "rollouts": rollouts, "solver": solver, "play_objective": play_objective,
            "objective": "mean" if max_score or not target else "P(score >= target), then mean",
            "baseline": row(classes[base_sig], mems, base_deck, target, max_score) if base_sig else None,
            "stability": stab, "sets": rows}


def neighbours(mems: dict[str, Memory], s: MemSet, subs: int, cross_plan: bool) -> list[MemSet]:
    """Sets one change away: one Sub swapped for another allowed memory, or the Main replaced (by a Sub, which
    then leaves the Subs, or by any other memory)."""
    out = []
    for i, old in enumerate(s.subs):
        for new in sub_pool(mems, s.main, cross_plan):
            if new not in s.subs:
                out.append(MemSet(s.main, tuple(sorted(s.subs[:i] + (new,) + s.subs[i + 1:]))))
    for new in sorted(k for k, m in mems.items() if can_main(m) and k != s.main):
        pool = set(sub_pool(mems, new, cross_plan))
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


def row(c: Cls, mems: dict[str, Memory], base_deck: list[str], target, max_score) -> dict:
    st = c.cfg["memset"]["stats"]
    diff_in = Counter(c.cfg["deck"]) - Counter(base_deck)
    diff_out = Counter(base_deck) - Counter(c.cfg["deck"])
    s0 = c.sets[0]
    return {"main": s0.main, "subs": list(s0.subs), "same_battle": [x.members() for x in c.sets[1:]],
            "plan": mems[s0.main].plan, "power": [mems[k].power for k in s0.members()],
            "deck": c.cfg["deck"], "deck_vs_power_top": {"in": sorted(diff_in.elements()),
                                                         "out": sorted(diff_out.elements())},
            "items": c.cfg["items"][:len(mems[s0.main].items)], "mults": c.cfg["mults"], "stamina": c.cfg["stamina"],
            "stats": {k: st[k] for k in TYPES}, "extrapolated": st["extrapolated"], "missing_pct": st["missing"],
            "greedy": _summ(c.scores, target, max_score), "race": _summ(c.race, target, max_score),
            "notes": sorted(set(c.cfg["memset"]["notes"]))}


def load_catalogue(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


def memories_dir() -> Path:
    root = Path(os.environ["GK_DATA"]) if os.environ.get("GK_DATA") else Path(__file__).resolve().parents[3] / "data"
    return root / "road" / "memories"
