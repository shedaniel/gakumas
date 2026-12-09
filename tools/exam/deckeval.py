#!/usr/bin/env python3
"""How well do cheap deck evaluators rank deck variants, and at what cost? (produce-run deck decisions)

    server/.venv/bin/python tools/exam/deckeval.py --stage 氷渡香名江-24 [--variants 24] [--ref-seeds 16]
        [--ref-rollouts 64] [--model v.npz] [--jobs 6] [--data DIR] [--out res.json] [--report res.json]

Variants of the stage's deck: the deck itself, one card removed, one card of the plan (or フリー) added, one
swapped (seeded). The reference value of a variant is its mean final over `--ref-seeds` seeds played by the
real search (`race` at `--ref-rollouts` a decision, workers 1, as memsets.py's race), the same seeds for
every variant (common random numbers). Each estimator is scored by Spearman ρ against the reference over
the variants, the share of variant pairs it orders as the reference does (pairs whose reference gap is
over 2 paired s.e.), and its CPU seconds per deck evaluation:
- `greedy@n`: mean final of n tuned-greedy playouts from turn 1 (seeds shared across variants);
- `model@n`: n playouts greedy on the learned value (`--model`);
- `value@n`: the learned value of the turn-1 state, averaged over n deals (no playout at all);
- `race@r`: one race-played game per seed at r rollouts a decision, `--ref-seeds` seeds.
The reference's own noise is the split-half ρ (even vs odd seeds).
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gk.exam import learned, search, sim  # noqa: E402
from gk.exam.compiler import ensure_compiled  # noqa: E402
from gk.exam.memsets import _race  # noqa: E402
from gk.exam.stage import build, catalogue  # noqa: E402
from learn_value import card_pool  # noqa: E402


def variants(cfg: dict, n: int, seed: int = 0) -> list[tuple[str, list[str]]]:
    lib, _ = catalogue()
    deck = list(cfg["deck"])
    plans = [lib[x].plan for x in deck if x in lib and lib[x].plan not in ("", "フリー")]
    pool = card_pool(max(set(plans), key=plans.count) if plans else "フリー")
    r = random.Random(seed)
    out = [("base", deck)]
    seen = {tuple(sorted(deck))}
    while len(out) < n:
        kind = r.choice(("-", "+", "~", "^"))
        d = list(deck)
        if kind == "^":   # an upgrade: a card to its + version, same place in the deck
            ups = [k for k, x in enumerate(d) if not x.endswith("+") and x + "+" in lib]
            if not ups:
                continue
            k = r.choice(ups)
            gone, new = d[k], d[k] + "+"
            d[k] = new
        if kind in "-~":
            gone = d.pop(r.randrange(len(d)))
        if kind in "+~":
            new = r.choice(pool)
            d.append(new)
        label = {"-": lambda: f"-{gone}", "+": lambda: f"+{new}", "~": lambda: f"{gone}→{new}",
                 "^": lambda: f"^{new}"}[kind]()
        if tuple(sorted(d)) in seen:
            continue
        seen.add(tuple(sorted(d)))
        out.append((label, d))
    return out


class KeyedRng(random.Random):
    """The game's rng with every reshuffle coupled across deck variants: the pile is sorted by
    hash(seed, cycle, card identity), cycle counting this rng's shuffles, the identity the card's name and
    copy number in the starting deck (cards made in battle: their instance id). Removing or adding a card
    leaves every other card's relative order in every cycle (sim.py is untouched: it calls rng.shuffle)."""

    def __init__(self, seed, ident: dict):
        super().__init__(f"play:{seed}")
        self.salt = seed
        self.ident = ident
        self.cycle = 0

    def shuffle(self, x, *a, **k):
        import hashlib
        self.cycle += 1
        x.sort(key=lambda i: hashlib.blake2b(f"{self.salt}:{self.cycle}:{self.ident.get(i, ('gen', i))}".encode(),
                                             digest_size=8).digest())


def build_keyed(cfg: dict, seed: int, full: bool = False):
    """stage.build with a deal coupled across deck variants: each card instance's place in the draw pile
    comes from a hash of (seed, name, copy number), so the cards two decks share keep their relative order,
    and the game's rng is seeded independently of the deck size (common random numbers for decks)."""
    import hashlib
    from gk.exam import stage as stg
    from gk.exam.rulelang import stage_rules
    deck, lib = stg._cards(cfg)
    mults, types = stg._turns(cfg)
    s = sim.new_state(deck, mults, int(cfg.get("stamina") or 30), random.Random(0), lib=lib, start=False,
                      max_stamina=int(cfg.get("max_stamina") or 0) or None)
    seen: dict = {}

    def key(i):
        n = s.cards[i].name.rstrip("+")   # an upgrade keeps its card's place
        seen[n] = seen.get(n, 0) + 1
        return hashlib.blake2b(f"{seed}:{n}:{seen[n]}".encode(), digest_size=8).digest()

    keys = {i: key(i) for i in range(len(s.cards))}
    innate = sorted((i for i in s.deck if s.cards[i].start_in_hand), key=keys.get)
    rest = sorted((i for i in s.deck if not s.cards[i].start_in_hand), key=keys.get)
    s.deck = rest + innate
    events, items, _ = stage_rules(cfg)
    sim.add_stage(s, events=events, items=items, turn_types=types, extra_draw=int(cfg.get("extra_draw") or 0), now=0)
    if full:
        cnt: dict = {}
        ident = {}
        for i, c in enumerate(s.cards):
            n = c.name.rstrip("+")
            cnt[n] = cnt.get(n, 0) + 1
            ident[i] = (n, cnt[n])
        rng = KeyedRng(seed, ident)
    else:
        rng = random.Random(f"play:{seed}")
    sim.begin(s, rng)
    return s, rng


_M: dict = {}


def _model(path):
    if path not in _M:
        _M[path] = learned.Model.load(path)
    return _M[path]


def job(j: tuple) -> tuple:
    kind, cfg, seed, arg = j
    t0 = time.process_time()
    if kind == "race":
        v = _race((cfg, seed, arg, "race", "mean"))
    elif kind in ("greedy", "keyed", "full"):
        s, rng = build(cfg, seed) if kind == "greedy" else build_keyed(cfg, seed, kind == "full")
        v = float(search.playout(s, rng, search.weights_for(s)))
    elif kind == "model":
        s, rng = build(cfg, seed)
        v = learned.playout(s, rng, _model(arg))
    elif kind == "value":
        s, _ = build(cfg, seed)
        v = _model(arg).value(s)
    else:
        raise ValueError(kind)
    return v, time.process_time() - t0


def spearman(a: list[float], b: list[float]) -> float:
    def ranks(x):
        o = sorted(range(len(x)), key=x.__getitem__)
        r = [0.0] * len(x)
        for i, k in enumerate(o):
            r[k] = i
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else float("nan")


def pair_acc(ref: list[list[float]], est: list[float]) -> tuple[float, int]:
    """Share of variant pairs with a clear reference order (paired gap > 2 s.e.) that `est` orders the same."""
    ok = tot = 0
    for i in range(len(ref)):
        for j in range(i + 1, len(ref)):
            d = [x - y for x, y in zip(ref[i], ref[j])]
            m = statistics.mean(d)
            se = statistics.stdev(d) / math.sqrt(len(d)) if len(d) > 1 else math.inf
            if abs(m) > 2 * se:
                tot += 1
                ok += (est[i] - est[j]) * m > 0
    return (ok / tot if tot else float("nan")), tot


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True)
    ap.add_argument("--variants", type=int, default=24)
    ap.add_argument("--ref-seeds", type=int, default=16)
    ap.add_argument("--ref-rollouts", type=int, default=64)
    ap.add_argument("--race-cheap", type=int, default=8, help="rollouts a decision of the cheap race estimator")
    ap.add_argument("--greedy", default="16,64,256")
    ap.add_argument("--model")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--data", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    if a.report:
        res = json.loads(a.report.read_text())
    else:
        from gk.config import CONFIG
        base = ensure_compiled(json.loads(((a.data or CONFIG.data) / "road" / "stages" / f"{a.stage}.json").read_text()))
        vs = variants(base, a.variants)
        cfgs = [{**base, "deck": d} for _, d in vs]
        ng = max(int(x) for x in a.greedy.split(","))
        work = []
        for i, c in enumerate(cfgs):
            work += [("ref", i, ("race", c, 1000 + k, a.ref_rollouts)) for k in range(a.ref_seeds)]
            work += [("race", i, ("race", c, 1000 + k, a.race_cheap)) for k in range(a.ref_seeds)]
            work += [("greedy", i, ("greedy", c, 5000 + k, None)) for k in range(ng)]
            work += [("keyed", i, ("keyed", c, 5000 + k, None)) for k in range(ng)]
            work += [("full", i, ("full", c, 5000 + k, None)) for k in range(ng)]
            if a.model:
                work += [("model", i, ("model", c, 5000 + k, a.model)) for k in range(ng // 4)]
                work += [("value", i, ("value", c, 5000 + k, a.model)) for k in range(16)]
        work.sort(key=lambda w: w[0] not in ("ref", "race"))
        t0 = time.time()
        with ProcessPoolExecutor(a.jobs, mp_context=mp.get_context("fork")) as pool:
            got = list(pool.map(job, [w[2] for w in work], chunksize=1))
        print(f"{len(work)} jobs in {time.time() - t0:.0f}s", file=sys.stderr)
        res = {"stage": a.stage, "labels": [l for l, _ in vs], "decks": [d for _, d in vs], "rows": {}}
        for (kind, i, _), (v, cpu) in zip(work, got):
            res["rows"].setdefault(kind, [[] for _ in vs])[i].append([v, cpu])
        res["race_cheap"] = a.race_cheap
        res["ref_rollouts"] = a.ref_rollouts
        if a.out:
            a.out.write_text(json.dumps(res, ensure_ascii=False))
    report(res, a.greedy)


def report(res: dict, greedy: str) -> None:
    rows = res["rows"]
    ref = [[v for v, _ in x] for x in rows["ref"]]
    refm = [statistics.mean(x) for x in ref]
    ev = [statistics.mean(x[0::2]) for x in ref]
    od = [statistics.mean(x[1::2]) for x in ref]
    sd = statistics.mean(statistics.stdev(x) for x in ref)
    print(f"stage {res['stage']}: {len(ref)} variants, reference race@{res['ref_rollouts']} × {len(ref[0])} seeds; "
          f"mean {statistics.mean(refm):.0f}, range {min(refm):.0f}–{max(refm):.0f}, per-game sd {sd:.0f}; "
          f"split-half ρ {spearman(ev, od):.3f}")
    print(f"{'estimator':14s} {'ρ':>6s} {'pairs ok':>9s} {'(n)':>5s} {'CPU s/deck':>11s} {'decks/s/core':>13s}")
    cands = [("race@%d" % res["race_cheap"], rows.get("race"), None)]
    for n in (int(x) for x in greedy.split(",")):
        cands.append((f"greedy@{n}", rows.get("greedy"), n))
    if "model" in rows:
        nm = len(rows["model"][0])
        for n in sorted({max(1, nm // 4), nm}):
            cands.append((f"model@{n}", rows["model"], n))
    if "value" in rows:
        for n in (1, 16):
            cands.append((f"value@{n}", rows["value"], n))
    rc = statistics.mean(sum(c for _, c in x) for x in rows["ref"])
    print(f"{'reference':14s} {'':6s} {'':9s} {'':5s} {rc:11.3f} {1 / rc:13.4f}")
    for kind in ("greedy", "keyed", "full"):
        rr = rows.get(kind)
        if rr:
            b = [v for v, _ in rr[0]]
            psd, usd = [], []
            for x in rr[1:]:
                xs = [v for v, _ in x]
                psd.append(statistics.stdev([p - q for p, q in zip(xs, b)]))
                usd.append(math.sqrt(statistics.variance(xs) + statistics.variance(b)))
            print(f"CRN {kind:7s}: sd of the paired difference to the base deck {statistics.mean(psd):.0f} vs "
                  f"unpaired {statistics.mean(usd):.0f} (variance ×{(statistics.mean(psd) / statistics.mean(usd)) ** 2:.2f})")
    for n in (int(x) for x in greedy.split(",")):
        cands.append((f"keyed@{n}", rows.get("keyed"), n))
        cands.append((f"full@{n}", rows.get("full"), n))
    for name, rr, n in cands:
        if not rr:
            continue
        rr = [x[:n] if n else x for x in rr]
        est = [statistics.mean(v for v, _ in x) for x in rr]
        cpu = statistics.mean(sum(c for _, c in x) for x in rr)
        acc, tot = pair_acc(ref, est)
        print(f"{name:14s} {spearman(refm, est):6.3f} {acc:9.3f} {tot:5d} {cpu:11.3f} {1 / cpu if cpu else 0:13.2f}")


if __name__ == "__main__":
    main()
