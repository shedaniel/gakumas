"""Bounded offline W4/W10/W18 search controls for the likely Agitato memory set."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import nullcontext, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import random
from statistics import mean
import subprocess
import time

from agitato_memory_review import HISTORY, inventory, projected, segment, stages
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import ROOT
from agitato_search import MODEL, stats
from gk.exam import _rust, compiler, produce_master, produce_pick, sim

ARMS = {
    "recorded": (HISTORY, False),
    "early": ((174, 4, 172, 81), False),
    "duplicate": ((174, 4, 172, 46), False),
    "alternative": ((174, 4, 172, 81), True),
    "insurance": ((174, 4, 172, 46), True),
}


def scenarios():
    with redirect_stdout(StringIO()):
        names, early, benefits, cards = inventory(False)
    lesson, mid, final = stages()
    assert names[172] == names[54] == "シュプレヒコール+" and 172 in early and 54 not in early
    assert names[81] == "至高のエンタメ+" and names[46] == "魅惑のパフォーマンス+" and 46 not in early
    assert "unique" in cards[names[46]]["flags"]
    offer = segment("082537")["history"][71]["recommendation"]
    assert offer["pick"] == "魅惑のパフォーマンス" and "魅惑の視線" in [r["candidate"] for r in offer["ranked"]]
    assert mid["deck"].count("一発勝負") == 1 and "unique" in cards["一発勝負"]["flags"]
    m = produce_master.exam_spec("midterm", idol=mid["idol"])
    f = produce_master.exam_spec("final", idol=mid["idol"])
    mid["pass_line"] = round(m.target_score(m.rank_threshold) * 1.83)
    # The older recording mislabelled W10 as the final. Correct the scheduled gimmicks too.
    mid["rules"]["events"] = {g["turn"]: compiler.compile_text(g["text"])[0] for g in m.gimmicks}
    for label, (group, swap) in ARMS.items():
        states = []
        for phase, stage, n, observed, spec in (
            (4, lesson, 0, None, None), (10, mid, 2, (588, 458, 895), m), (18, final, 5, (1361, 928, 2422), f)
        ):
            deck = stage["deck"].copy()
            if swap:
                deck = ["魅惑の視線" if c.rstrip("+") == offer["pick"] else c for c in deck]
            if 172 in group and phase <= 10:
                deck.append(names[172])
            if 46 in group and phase == 18:
                idx = deck.index(names[81])
                deck.pop(idx)
                if swap:
                    deck.insert(idx, names[46])
            assert all(sum(x.rstrip("+") == c.rstrip("+") for x in deck) == 1
                       for c in deck if "unique" in cards[c]["flags"])
            assert deck.count(names[172]) == (phase == 18 or 172 in group)
            assert deck.count(names[4]) == (phase == 18)
            assert deck.count(names[46]) == ((not swap and phase > 4) or (phase == 18 and 46 in group))
            stats_now = None
            mults = stage["mults"]
            if observed:
                base = projected(HISTORY, benefits, n)[3]
                variant = projected(group, benefits, n)[3]
                stats_now = [x+b-a for x,a,b in zip(observed,base,variant,strict=True)]
                mults = spec.score_mults(*stats_now)
            states.append(dict(stage, phase=phase, deck=deck, stats=stats_now, mults=mults))
        yield label, states


def combat(stage, seed, group, rollouts, model):
    phase = stage["phase"]
    seed = seed*100 + phase
    deck = stage["deck"]
    cards, drinks = sim.load_cards(), sim.load_drinks()
    rng = random.Random(seed)
    s = sim.new_state([cards[c] for c in deck], [stage["mults"][t] for t in stage["turns"]],
                      stage["stamina"], rng, max_stamina=45, lib=cards, start=False,
                      drinks=[drinks[d] for d in stage["drinks"]], is_lesson=phase==4,
                      clear_score=85 if phase==4 else None, perfect_score=250 if phase==4 else None)
    # Align the initial order of all unaffected copies. The engine draws from the end.
    copies = Counter()
    def key(i):
        name = deck[i].rstrip("+")
        copies[name] += 1
        priority = hashlib.blake2b(f"{seed}:{name}:{copies[name]}".encode(), digest_size=8).digest()
        return cards[deck[i]].start_in_hand, priority
    s.deck = sorted(range(len(deck)), key=key)
    items = list(stage["rules"]["items"])
    if phase == 4:
        # Use one common uniform draw. All other recorded conditional memory effects are
        # inapplicable in these stages (other lessons remain fixed in the stat projection).
        threshold, text = (.35, "消費体力減少2ターン") if 81 in group else (.50, "好調2ターン")
        if random.Random(f"memory:{seed}").random() < threshold:
            items.append([dict(do="stage_start", then=compiler.compile_text(text)[0])])
    sim.add_stage(s, stage["rules"]["events"], items, stage["turns"])
    sim.begin(s, rng)
    if phase != 4:
        assert s.focus == (7 if phase == 10 else 13)
        assert s.pct["score_boost"][0][0] == (12 if phase == 10 else 15)
    sim.set_battle_utility(s, produce_pick.battle_utility_for_week(
        phase, is_lesson=phase==4, stamina=stage["stamina"], max_stamina=45,
        fail_score=stage.get("pass_line", 0) if phase==10 else 0))
    exam = s._exam.clone_exam(seed=seed)
    score = exam.play_game(budget=0, max_rollouts=rollouts if phase != 4 else 16,
                           workers=1, seed=seed, model=model, solver="race",
                           objective="lesson" if phase==4 else "mean")["score"]
    return min(score, 250) if phase==4 else score


def evaluate(states, group, seed, rollouts, model):
    w4, mid = [combat(stage, seed, group, rollouts, model) for stage in states[:2]]
    rank = lambda score, field: 1 + sum(v >= score for v in field)
    mid_rank = rank(mid, [23768, 16493, 7582, 6976])
    if mid_rank > 3:
        after = states[1]["stats"].copy()
        final, final_rank = 0, 0
    else:
        after = [x + {1: 80, 2: 40, 3: 20}[mid_rank] - 80 for x in states[-1]["stats"]]
        spec = produce_master.exam_spec("final", idol=states[-1]["idol"])
        stage = dict(states[-1], mults=spec.score_mults(*after))
        final = combat(stage, seed, group, rollouts, model)
        final_rank = rank(final, [387596, 256693, 143025, 121901])
    after[2] += 37
    obs = dict(pre_final_stats=after, midterm=dict(score=mid, rank=mid_rank),
               final_exam=dict(score=final, rank=final_rank), evaluation=15893)
    grade = json.loads(subprocess.check_output(
        [ROOT / "target/debug/examples/grade_observation"], input=json.dumps(obs), text=True))
    return dict(w4=w4, midterm=mid, midrank=mid_rank, final=final, place=final_rank,
                grade=grade["estimated_post_final"]["total"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=12351000)
    ap.add_argument("--pairs", type=int, default=8)
    ap.add_argument("--rollouts", type=int, default=128)
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--reports", type=Path, nargs="+", help="combine saved per-seed JSONL files")
    args = ap.parse_args()
    if args.reports:
        saved = [json.loads(line) for path in args.reports for line in path.read_text().splitlines()]
        seeds = {row["seed"] for row in saved}
        if len(seeds) != len(saved) or len(seeds) < 2 or max(seeds)-min(seeds)+1 != len(seeds):
            raise ValueError("expected at least two consecutive seeds with no repeats")
        if any(set(row["results"]) != set(ARMS) for row in saved):
            raise ValueError("unaligned memory alternatives")
        return report([row["results"] for row in saved])
    assert args.pairs >= 2 and args.rollouts > 0
    variants = dict(scenarios())
    model = _rust.resolve_policy_model(MODEL)
    assert model is not None
    for k, phases in variants.items():
        print(k, "slots", [len(s["deck"]) for s in phases], "stats", [s["stats"] for s in phases])
    t0 = time.monotonic()
    rows = []
    with args.out.open("x") if args.out else nullcontext() as out:
        for seed in range(args.seed, args.seed+args.pairs):
            values = {k: evaluate(v, ARMS[k][0], seed, args.rollouts, model) for k,v in variants.items()}
            if out:
                print(json.dumps(dict(seed=seed, results=values)), file=out, flush=True)
            rows.append(values)
            if len(rows) >= 2 and time.monotonic()-t0 > args.seconds:
                break
    print("pairs", len(rows), "first", args.seed, "elapsed", round(time.monotonic()-t0, 2))
    report(rows)


def report(rows):
    print("paired openings", len(rows))
    for k in ARMS:
        v = [x[k] for x in rows]
        print(k, "SS+ hits", sum(x["grade"]>=18000 for x in v), "means",
              [round(mean(x[t] for x in v)) for t in ("w4", "midterm", "final", "grade")],
              "fails", sum(not 1 <= x["place"] <= 3 for x in v), "SSS", sum(x["grade"]>=20000 for x in v),
              "W4 perfect", sum(x["w4"]==250 for x in v), "W10 first", sum(x["midrank"]==1 for x in v))
    for new, old in (("early", "recorded"), ("duplicate", "early"), ("insurance", "alternative"),
                     ("insurance", "recorded")):
        print(new, "-", old, "paired grade", stats([x[new]["grade"]-x[old]["grade"] for x in rows]),
              "paired SS+ pp", stats([100*(int(x[new]["grade"]>=18000)-int(x[old]["grade"]>=18000)) for x in rows]),
              "paired midterm", stats([x[new]["midterm"]-x[old]["midterm"] for x in rows]))


if __name__ == "__main__":
    main()
