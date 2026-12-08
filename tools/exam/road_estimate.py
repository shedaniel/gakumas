#!/usr/bin/env python3
"""Estimate how far the exam solver gets on each idol's アイドルへの道, offline, from scouted decks and master data.

    GK_DATA=<data dir> nice -n 19 server/.venv/bin/python tools/exam/road_estimate.py \
        [--idols A,B] [--stages 1-24] [--from-cleared 2] [--seeds 8] [--budget 0.5] [--jobs 4] \
        [--solver race] [--stop-after 3] [--out f.json] [--configs DIR]
    … --report f.json [g.json]   reprint the tables of saved runs (merged, later files win per idol)

Inputs: $GK_DATA/road/scout/<idol>.json (the `road-scout` action: deck with in-battle texts, the idol's P items,
the Vo/Da/Vi multipliers, 体力, the scouted stage's turn types and the master schedule it matched), and master
data (tools/exam/masterdata.py): each stage's events and stage P items for the idol's schedule, and the rivals.
This is the offline-study use of master data (docs/architecture.md, Master data); the road agent never reads it.

Per idol and stage 1..24 a stage config is built the way gakumas-bench problems are (gk.exam.gbench.convert):
  - schedule: the family the scouted stage matched (the main memory's おすすめ効果 picks it); on stages ≤ 20 the
    variant the idol's saved road/stages matched, else the scouted one where it exists, else 0001 (the only
    variant past 20);
  - events and stage P items: master text for that schedule and stage, compiled with our parser;
  - deck and customised cards: as scouted, minus trouble cards (a stage adds its own); P items: the scouted ones
    minus the scouted stage's own items (text-matched against master stage items);
  - turns: the count for that schedule and stage (TURNS, from gakumas-bench battle config ids and our saved
    stages); types drawn per seed as the game does: the first T−3 turns a shuffled multiset, the last three
    lowest → middle → highest multiplier; the multiset from the idol's 審査基準 (COUNTS, else proportional);
  - pass: score ≥ the rival at place 3's scoreMax (rank 3 or better); stage 24 is reported by its mean score.

Each game is tools/exam/bench.py's play(): the solver sees a reshuffled copy of the draw pile, `--budget`
seconds a decision. Per idol, stages run in order from (cleared − `--from-cleared`) up; after `--stop-after`
stages in a row with no pass and a mean under 60% of the bar, the rest are marked failed without playing.
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools" / "exam"))

from bench import play  # noqa: E402
from gk.exam import master, search  # noqa: E402
from gk.exam.compiler import compile_stage  # noqa: E402
from gk.exam.effects import load_cards, normalise  # noqa: E402

TYPES = ("vo", "da", "vi")
# Turn counts per schedule layout. The ≤ 20 stages come in two layouts: "a" (every 0002 variant, and the
# アノマリー families' 0001) and "b" (lesson_buff-0001, card_play_aggressive-0001, parameter_buff-0001,
# review-0001). Stages 21–27 are the same for all. From gakumas-bench battle config ids (turn_N) and our saved
# stages; lower stages come from saved stage files and scouts read from turn 1 (`known_turns`), else the other
# layout's count, else 12 (flagged `turns_guessed`).
TURNS_A = {8: 12, 9: 14, 10: 25, 11: 20, 12: 18, 13: 12, 14: 18, 15: 20, 16: 18,
           17: 15, 18: 18, 19: 20, 20: 11}
TURNS_B = {11: 12, 12: 20, 13: 18, 14: 18, 15: 15, 16: 10, 17: 20, 18: 18, 19: 20, 20: 20}
TURNS_HIGH = {21: 18, 22: 17, 23: 20, 24: 18, 25: 18, 26: 16, 27: 18}
LAYOUT_B = {"exam_lesson_buff-0001", "exam_card_play_aggressive-0001", "exam_parameter_buff-0001",
            "exam_review-0001"}
# (turns, 審査基準 pattern hi/mid/lo in %) → (hi, mid, lo) turn counts, from gakumas-bench's best-known runs
# (the multiset is the same on all 32 seeds of a problem).
COUNTS = {
    (10, "45/33/22"): (5, 3, 2), (11, "40/33/27"): (5, 3, 3), (11, "45/33/22"): (5, 3, 3),
    (11, "45/40/15"): (5, 4, 2), (11, "48/32/20"): (5, 3, 3), (12, "45/33/22"): (6, 3, 3),
    (12, "45/40/15"): (6, 4, 2), (12, "50/30/20"): (6, 3, 3), (14, "45/40/15"): (6, 5, 3),
    (15, "40/33/27"): (6, 5, 4), (15, "45/33/22"): (7, 5, 3), (15, "45/40/15"): (7, 5, 3),
    (16, "40/33/27"): (7, 5, 4), (16, "45/33/22"): (7, 5, 4), (16, "45/40/15"): (7, 6, 3),
    (16, "50/30/20"): (8, 5, 3), (17, "40/33/27"): (7, 5, 5), (17, "45/33/22"): (8, 5, 4),
    (17, "45/40/15"): (8, 6, 3), (17, "50/30/20"): (9, 5, 3), (18, "40/33/27"): (7, 6, 5),
    (18, "45/33/22"): (8, 6, 4), (18, "45/40/15"): (8, 7, 3), (18, "50/30/20"): (9, 5, 4),
    (20, "40/33/27"): (8, 7, 5), (20, "45/33/22"): (9, 6, 5), (20, "45/40/15"): (9, 8, 3),
    (20, "50/30/20"): (10, 6, 4), (25, "45/40/15"): (11, 10, 4),
}
PATTERNS = {"45/33/22": (45, 33, 22), "45/40/15": (45, 40, 15), "40/33/27": (40, 33, 27), "50/30/20": (50, 30, 20)}


def data_dir() -> Path:
    return Path(os.environ.get("GK_DATA") or ROOT / "data")


def turn_count(key: str, stage: int, known: dict[tuple[str, int], int]) -> int | None:
    if (key, stage) in known:
        return known[(key, stage)]
    if stage >= 21:
        return TURNS_HIGH.get(stage)
    same, other = (TURNS_B, TURNS_A) if key in LAYOUT_B else (TURNS_A, TURNS_B)
    if stage in same:
        return same[stage]
    alike = [t for (k, n), t in known.items() if n == stage and (k in LAYOUT_B) == (key in LAYOUT_B)]
    return alike[0] if alike else None


def turn_guess(key: str, stage: int, known: dict[tuple[str, int], int]) -> int:
    """A count for a stage no source has: the other layout's, else 12."""
    other = [t for (k, n), t in known.items() if n == stage] + \
        [t[stage] for t in (TURNS_A, TURNS_B) if stage in t]
    return other[0] if other else 12


def criteria(types: list[str], mults: dict[str, float]) -> tuple[str, tuple[float, float, float]]:
    """The 審査基準 pattern that gives the scouted turn types' counts: (name, (hi, mid, lo) weights)."""
    order = sorted(TYPES, key=lambda k: -mults[k])
    c = Counter(types)
    got = tuple(c[k] for k in order)
    n = len(types)
    for name in PATTERNS:
        if COUNTS.get((n, name)) == got:
            return name, tuple(x / 100 for x in PATTERNS[name])
    w = tuple(x / max(1, sum(got)) for x in got)
    return "×".join(str(x) for x in got) + f"/{n}", w


def type_counts(n: int, pattern: str, w: tuple[float, float, float]) -> tuple[int, int, int]:
    if (n, pattern) in COUNTS:
        return COUNTS[(n, pattern)]
    raw = [n * x for x in w]  # largest remainder, at least one each (the last three turns hold one of each)
    base = [max(1, math.floor(x)) for x in raw]
    while sum(base) < n:
        i = max(range(3), key=lambda i: raw[i] - base[i])
        base[i] += 1
    while sum(base) > n:
        i = max(range(3), key=lambda i: base[i] - raw[i])
        base[i] -= 1
    return tuple(base)


def turn_types(n: int, order: list[str], counts: tuple[int, int, int], rng: random.Random) -> list[str]:
    """First n−3 turns: the multiset shuffled; the last three: lowest, middle, highest multiplier."""
    pool = [t for t, k in zip(order, counts) for _ in range(k - 1)]
    rng.shuffle(pool)
    return pool + [order[2], order[1], order[0]]


def stage_items_of(road: dict, key: str, stage: int) -> list[list[str]]:
    return list((road.get("stage_items", {}).get(key, {}) or {}).get(str(stage), []))


def key_text(t) -> str:
    return re.sub(r"[^ぁ-んァ-ヶ一-龯\d%]", "", normalise("".join(t) if isinstance(t, list) else t))


def idol_items(scout: dict, road: dict) -> tuple[list, list]:
    """The idol's own P items among the scouted ones, with the rule DB's text (the P図鑑 read, as gbench.convert
    does): those whose name is in the DB and not a tower item (初星オブジェ / 初星ライト …). The rest are the
    scouted stage's items (its master stage items, or OCR fragments of them) and are dropped."""
    from gk.exam.stage import rule_db

    db = {re.sub(r"\s", "", k): v for k, v in (rule_db().get("items") or {}).items()}
    keep, dropped = [], []
    names = scout.get("item_names") or [None] * len(scout.get("items") or [])
    for name, text in zip(names, scout.get("items") or []):
        e = db.get(re.sub(r"\s", "", name or ""))
        if e and e.get("source_text") and not (name or "").startswith("初星"):
            keep.append(list(e["source_text"]))
        else:
            dropped.append(f"{name}: {text}")
    return keep, dropped


def schedule_key(scout: dict, road: dict, stage: int, binding: str | None = None) -> str | None:
    """The schedule of an idol's stage: the scouted family; on stages ≤ 20 the variant the idol's saved stages
    matched (`binding`, master.idol_binding: 氷渡香名江 played lesson_buff-0002 there, though her stage 25 scout is
    0001, the only variant past 20), else the scouted variant, else 0001."""
    key = (scout.get("reference") or {}).get("schedule")
    if not key:
        return None
    fam, var = key.rsplit("-", 1)
    first = [binding] if binding and binding.rsplit("-", 1)[0] == fam and stage <= 20 else []
    for k in (*first, f"{fam}-{var}", f"{fam}-0001"):
        if str(stage) in road["schedules"].get(k, {}):
            return k
    return None


def scout_deck(scout: dict) -> list[str]:
    """The scouted deck, with a pile past its header count trimmed of a copy of the pile above's tail (the fix in
    road.parse_piles, for scouts saved before it)."""
    piles = {k: list(v) for k, v in (scout.get("piles") or {}).items()}
    if not piles:
        return list(scout["deck"])
    for q, n in (scout.get("counts") or {}).items():
        lst = piles.get(q, [])
        others = [c for x in piles if x != q for c in piles[x]]
        while len(lst) > n and (i := next((i for i in range(len(lst) - 1, -1, -1)
                                            if others.count(lst[i]) >= lst.count(lst[i])), None)) is not None:
            lst.pop(i)
    return [c for q in ("手札", "山札", "捨札", "除外") for c in piles.get(q, [])]


def build_configs(scout: dict, road: dict, stages: list[int], known: dict) -> dict[int, dict]:
    lib = load_cards()
    deck = [n for n in scout_deck(scout) if not (n in lib and lib[n].card_type == "trouble")]
    items, _ = idol_items(scout, road)
    mults = {k: float(v) for k, v in scout["mults"].items()}
    pattern, w = criteria([t for t in scout["turns"] if t in TYPES], mults)  # a "?" turn is left out
    out = {}
    binding = master.idol_binding(data_dir() / "road" / "stages", scout["idol"])
    for n in stages:
        key = schedule_key(scout, road, n, binding)
        if not key:
            continue
        T = turn_count(key, n, known)
        guessed = not T
        T = T or turn_guess(key, n, known)
        rv = master.rivals(road, scout["idol"], key, n)
        bar = next((r["max"] for r in rv if r["place"] == 3), None)
        cfg = {"idol": scout["idol"], "stage": n, "stamina": int(scout["stamina"] or 30),
               "max_stamina": int(scout["stamina"] or 30), "mults": mults, "turns": ["?"] * T,
               "events": {str(t): x for t, x in master.schedule(road, key, n).items()},
               "items": items + stage_items_of(road, key, n), "extra_draw": 0, "deck": deck,
               "custom": scout.get("custom") or {}, "rivals": rv, "target": bar,
               "estimate": {"schedule": key, "turns": T, "turns_guessed": guessed, "criteria": pattern, "weights": w}}
        out[n] = compile_stage(cfg)
    base = compile_stage({"items": items, "custom": scout.get("custom") or {}, "events": {}})
    own = set((base.get("rules") or {}).get("partial") or [])
    for c in out.values():  # what is partial because of the stage, not the idol's own items or cards
        part = (c.get("rules") or {}).get("partial") or []
        c["estimate"]["partial_idol"] = [x for x in part if x in own]
        c["estimate"]["partial_stage"] = [x for x in part if x not in own]
    return out


def known_turns(data: Path) -> dict[tuple[str, int], int]:
    """(schedule, stage) → turns, from saved stage files read from turn 1 and from the scouts."""
    out = {}
    for p in list((data / "road" / "stages").glob("*.json")) + list((data / "road" / "scout").glob("*.json")):
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        ref = d.get("reference") or {}
        if ref.get("schedule") and int(d.get("from_turn") or 1) == 1 and isinstance(d.get("turns"), list) and d.get("stage"):
            out[(ref["schedule"], int(d["stage"]))] = len(d["turns"])
    return out


def game(job: tuple) -> dict:
    idol, n, cfg, seed, solver, budget = job
    est = cfg["estimate"]
    mults = cfg["mults"]
    order = sorted(TYPES, key=lambda k: -mults[k])
    counts = type_counts(est["turns"], est["criteria"], tuple(est["weights"]))
    types = turn_types(est["turns"], order, counts, random.Random(f"types:{idol}:{n}:{seed}"))
    c = {**cfg, "turns": types}
    t0 = time.time()
    try:
        r = play((f"{idol}-{n}", c, seed, solver, budget, 1))
    except Exception as e:  # noqa: BLE001
        return {"idol": idol, "stage": n, "seed": seed, "error": str(e)}
    return {"idol": idol, "stage": n, "seed": seed, "score": r["score"], "decisions": r["decisions"],
            "think": r["think"], "wall": time.time() - t0, "types": "".join(t[1] for t in types)}


def summarise(res: list[dict], configs: dict) -> dict:
    """Per idol and stage: n, mean, P(pass), the bar, partial rules."""
    out: dict = {}
    for (idol, n), cfg in configs.items():
        g = [r for r in res if r["idol"] == idol and r["stage"] == n and "score" in r]
        bar = cfg.get("target")
        row = {"bar": bar, "turns": cfg["estimate"]["turns"], "schedule": cfg["estimate"]["schedule"],
               "turns_guessed": cfg["estimate"].get("turns_guessed", False),
               "partial": cfg["estimate"]["partial_stage"], "partial_idol": cfg["estimate"]["partial_idol"],
               "n": len(g)}
        if g:
            sc = [r["score"] for r in g]
            row.update(mean=statistics.mean(sc), p10=sorted(sc)[len(sc) // 10],
                       p_pass=(sum(s >= bar for s in sc) / len(sc)) if bar else None)
        out.setdefault(idol, {})[n] = row
    return out


def highest(rows: dict, level: float) -> tuple[int | None, int | None]:
    """(the highest stage with P(pass) ≥ level, the last stage of an unbroken run of such stages from the first
    simulated one)."""
    played = sorted(n for n, r in rows.items() if r.get("p_pass") is not None)
    top = max((n for n in played if r_ok(rows[n], level)), default=None)
    run = None
    for n in played:
        if r_ok(rows[n], level):
            run = n
        else:
            break
    return top, run


def r_ok(row: dict, level: float) -> bool:
    return row.get("p_pass") is not None and row["p_pass"] >= level


def table(summary: dict, scouts: dict) -> str:
    lines = ["| Idol | Cleared now | Scouted stage, schedule | First stage with 0/n passes | p≥0.5 unbroken to | "
             "p≥0.8 unbroken to | Highest p≥0.5 | Stage 24 mean (bar) | Caveats |",
             "|---|---|---|---|---|---|---|---|---|"]
    for idol, rows in summary.items():
        sc = scouts.get(idol, {})
        prog = (sc.get("progress") or {}).get("cleared")
        h5, r5 = highest(rows, 0.5)
        _, r8 = highest(rows, 0.8)
        wall = min((n for n, r in rows.items() if r.get("p_pass") == 0 or r.get("stopped")), default=None)
        s24 = rows.get(24) or {}
        notes = []
        if part := sorted(n for n, r in rows.items() if r["partial"]):
            notes.append("stage rules partial on " + ",".join(map(str, part)))
        idol_part = next((r["partial_idol"] for r in rows.values() if r.get("partial_idol")), [])
        if idol_part:
            notes.append(f"{len(idol_part)} own item/card partial")
        if guess := sorted(n for n, r in rows.items() if r.get("turns_guessed")):
            notes.append("turn count guessed on " + ",".join(map(str, guess)))
        want = sum((sc.get("counts") or {}).values())
        got = len(scout_deck(sc)) if sc.get("piles") else len(sc.get("deck") or [])
        if want and want != got:
            notes.append(f"deck read {got}/{want}")
        if stop := sorted(n for n, r in rows.items() if r.get("stopped")):
            notes.append(f"{stop[0]}–{stop[-1]} not played (failed by extrapolation)")
        if s24.get("mean") is not None:
            mean24 = f"{s24['mean']:,.0f} ({s24['bar']:,})"
        else:
            mean24 = "not played" if s24.get("stopped") else "—"
        lines.append(f"| {idol} | {prog} | {sc.get('stage')}, {(sc.get('reference') or {}).get('schedule')} | "
                     f"{wall or 'none ≤ 24'} | {r5} | {r8} | {h5} | {mean24} | {'; '.join(notes) or '—'} |")
    return "\n".join(lines)


def detail(summary: dict) -> str:
    out = []
    for idol, rows in summary.items():
        out.append(f"\n{idol}")
        out.append(f"{'st':>3} {'T':>3} {'n':>2} {'P(pass)':>7} {'mean':>10} {'p10':>10} {'bar':>10}  partial")
        for n in sorted(rows):
            r = rows[n]
            p = "skip" if r.get("p_pass") is None else f"{r['p_pass']:.2f}"
            out.append(f"{n:3d} {r['turns']:3d} {r['n']:2d} {p:>7} {r.get('mean', 0):10,.0f} {r.get('p10', 0):10,.0f} "
                       f"{(r['bar'] or 0):10,}  {len(r['partial'])}")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--idols", default="")
    ap.add_argument("--stages", default="1-24")
    ap.add_argument("--from-cleared", type=int, default=2, help="start this many stages below the idol's cleared one")
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--budget", type=float, default=0.5)
    ap.add_argument("--solver", default=search.DEFAULT)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--stop-after", type=int, default=3)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--report", type=Path, nargs="+", help="reprint saved runs (later files win per idol)")
    ap.add_argument("--configs", type=Path, help="write each built stage config here (for the emulator / bench)")
    a = ap.parse_args()
    data = data_dir()
    road = master.load_road(data / "master" / "road.json")
    if not road:
        sys.exit("no master extract: run tools/exam/masterdata.py")
    if a.report:
        summary, scouts = {}, {}
        for f in a.report:
            saved = json.loads(f.read_text())
            summary.update({i: {int(n): r for n, r in rows.items()} for i, rows in saved["summary"].items()})
            scouts.update(saved["scouts"])
        print(table(summary, scouts))
        print(detail(summary))
        return
    lo, hi = (int(x) for x in a.stages.split("-"))
    want = [x for x in a.idols.split(",") if x]
    scouts = {}
    for p in sorted((data / "road" / "scout").glob("*.json")):
        if p.stem == "list":
            continue
        d = json.loads(p.read_text())
        if want and d["idol"] not in want:
            continue
        scouts[d["idol"]] = d
    known = known_turns(data)
    configs: dict[tuple[str, int], dict] = {}
    queue: dict[str, list[int]] = {}
    for idol, sc in scouts.items():
        cleared = (sc.get("progress") or {}).get("cleared") or 0
        start = max(lo, cleared - a.from_cleared)
        built = build_configs(sc, road, list(range(start, hi + 1)), known)
        for n, c in built.items():
            configs[(idol, n)] = c
            if a.configs:
                a.configs.mkdir(parents=True, exist_ok=True)
                (a.configs / f"{idol}-{n}.json").write_text(json.dumps(c, ensure_ascii=False, indent=1))
        queue[idol] = sorted(built)
        items, dropped = idol_items(sc, road)
        print(f"{idol}: stages {queue[idol][:1]}…{queue[idol][-1:]}, deck {len(sc['deck'])}, items kept "
              f"{len(items)} dropped {len(dropped)}, mults {sc['mults']}, 体力 {sc['stamina']}, "
              f"criteria {next(iter(built.values()))['estimate']['criteria'] if built else '-'}", flush=True)
    res: list[dict] = []
    done_stage: dict[tuple[str, int], int] = Counter()
    stopped: dict[str, int] = {}
    misses: Counter = Counter()
    pending = {idol: [(n, s) for n in queue[idol] for s in range(a.seed0, a.seed0 + a.seeds)] for idol in queue}
    t0 = time.time()
    with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
        live = {}
        order = list(pending)
        i = 0
        while live or any(pending.values()):
            while len(live) < a.jobs and any(pending.values()):
                idol = order[i % len(order)]
                i += 1
                if not pending[idol]:
                    continue
                n, s = pending[idol].pop(0)
                if idol in stopped and n > stopped[idol]:
                    pending[idol] = []
                    continue
                live[pool.submit(game, (idol, n, configs[(idol, n)], s, a.solver, a.budget))] = (idol, n)
            fin, _ = wait(live, return_when=FIRST_COMPLETED)
            for f in fin:
                idol, n = live.pop(f)
                r = f.result()
                res.append(r)
                done_stage[(idol, n)] += 1
                if "error" in r:
                    print(f"{idol} {n} seed {r['seed']}: {r['error']}", file=sys.stderr, flush=True)
                if done_stage[(idol, n)] == a.seeds:
                    g = [x["score"] for x in res if x["idol"] == idol and x["stage"] == n and "score" in x]
                    bar = configs[(idol, n)].get("target") or 0
                    p = sum(x >= bar for x in g) / len(g) if g else 0
                    m = statistics.mean(g) if g else 0
                    print(f"{time.time() - t0:6.0f}s {idol} {n}: P(pass) {p:.2f}, mean {m:,.0f}, bar {bar:,}",
                          flush=True)
                    misses[idol] = misses[idol] + 1 if (p == 0 and m < 0.6 * bar) else 0
                    if misses[idol] >= a.stop_after and idol not in stopped:
                        stopped[idol] = n
                if a.out and len(res) % 8 == 0:
                    save(a.out, res, configs, scouts, a, stopped)
    summary = save(a.out, res, configs, scouts, a, stopped) if a.out else summarise(res, configs)
    print(table(summary, scouts))
    print(detail(summary))


def save(path: Path, res: list[dict], configs: dict, scouts: dict, a, stopped: dict) -> dict:
    summary = summarise(res, configs)
    for idol, n in configs:  # stages past a stop: failed by extrapolation, not played
        if idol in stopped and n > stopped[idol]:
            summary[idol][n]["stopped"] = True
    slim = {k: {f: v.get(f) for f in ("idol", "stage", "progress", "mults", "stamina", "deck", "items", "custom",
                                      "reference", "turns", "setup", "counts", "item_names", "piles")} for k, v in scouts.items()}
    for k in slim:
        if slim[k].get("reference"):
            slim[k]["reference"] = {f: slim[k]["reference"].get(f) for f in ("schedule", "stage", "score")}
    path.write_text(json.dumps({"budget": a.budget, "seeds": a.seeds, "solver": a.solver, "results": res,
                                "summary": {i: {str(n): r for n, r in rows.items()} for i, rows in summary.items()},
                                "scouts": slim, "stopped": stopped}, ensure_ascii=False, indent=1))
    return summary


if __name__ == "__main__":
    main()
