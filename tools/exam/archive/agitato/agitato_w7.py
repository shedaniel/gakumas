"""Paired W10 sensitivity, holding the second Agitato run's W7 deck fixed."""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA
from gk.exam import produce_master, produce_pick


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=192)
    parser.add_argument("--seed", type=int, default=13400000)
    args = parser.parse_args()
    review = DATA / "produce/reviews"
    q = json.loads((review/"20261212-110428-offline-256.json").read_text())["state"]
    take = json.loads(next((DATA/"produce/runs").glob("20261212-135100-*Agitato*.json")).read_text())
    names = [e["recommendation"]["pick"] for e in take["history"]
             if (e.get("recommendation") or {}).get("action") == "confirm_card"]
    assert names == ["ひと呼吸", "楽観的+"]
    # W4 three in-combat 眠気 include two surplus copies. The opening Pile
    # inventory and W7 hand+draw totals establish the number to retain.
    def observed_count(file):
        elements = json.loads((review/file).read_text())["payload"]["elements"]
        return next(int(m[1]) for e in elements if (m := re.search(r"スキルカード\((\d+)\)", e.get("text") or "")))

    w4 = observed_count("20261212-101537-offers/1797071293844.json")
    w7 = observed_count("20261212-reopen-w7_grid.json")
    deck = q["deck"].copy()
    assert w7 == w4 + 1 + len(names)
    while len(deck) > w4+1:
        deck.remove("眠気")
    deck += names
    assert len(deck) == w7 and deck.count("眠気") == 1
    # Scenario inputs transcribed from W7's saved schedule. No live data.
    schedule = json.loads((review/"20261212-reopen-w7start.json").read_text())
    texts = [e.get("text") for e in schedule["payload"]["elements"]]
    stats0, growth = (755, 260, 670), (180, 214, 180)
    assert all(str(n) in texts for n in stats0)
    assert texts.count("18.0%") == 2 and "21.4%" in texts and "19/36" in texts
    mid = produce_master.exam_spec("midterm", idol=q["idol"])
    normal = produce_master.lesson_spec(7, sp=False, family=q["family"])
    special = produce_master.lesson_spec(7, sp=True, family=q["family"])
    from gk.agent.slot20 import challenge_lesson_limit
    cap = challenge_lesson_limit(q["items"])

    def project(ls, axis, score):
        each, remainder = divmod(score - ls.clear_score, 3)
        raw = [each] * 3
        raw[axis] += ls.clear_score + remainder
        return tuple(x + y*(1000+g)//1000 for x, y, g in zip(stats0, raw, growth, strict=True))

    vo = project(special, 0, special.perfect_score+cap)
    da = project(normal, 1, normal.perfect_score+cap)
    offset = max(0, mid.criteria["da"] - vo[1])
    def with_offset(st):
        return (st[0], st[1]+offset, st[2])

    turns = json.loads(next((DATA/"road/traces").glob("*Agitato*1797066028.config.json")).read_text())["turns"]
    assert len(turns) == mid.turns == 10
    print("W7 16-card inference", deck, "target", mid.criteria, "order", turns, flush=True)
    for label, hp, count, drinks in [("held", 36, 3, q["drinks"]), ("conservative", 25, 2, [])]:
        base = dict(idol=q["idol"], plan=q["plan"], week=10, exam_kind="midterm",
                    deck=deck, stamina=hp, max_stamina=36, turns=turns, items=q["items"],
                    drinks=drinks, events={str(g["turn"]): g["text"] for g in mid.gimmicks},
                    challenge_items=q["items"], challenge_triggers=dict(
                        school_end=3, every3=count, slot1=0, cards_acquired=count*3))
        for name, stats in [
            ("Vo SP 300", vo),
            ("Da normal 250", da),
            ("Da normal 190", project(normal, 1, 190)),
            ("Da normal 90", project(normal, 1, normal.clear_score)),
            ("Vo SP 300 +82 Da", with_offset(vo)),
            ("Da normal 250 +82 Da", with_offset(da)),
        ]:
            config = dict(base, mults=mid.score_mults(*stats))
            scores = produce_pick.eval_deck(config, deals=args.deals, seed0=args.seed, workers=1,
                                           policy_path=DATA/"models/q_v2.npz")["scores"]
            if name == "Vo SP 300":
                ref = scores
            diff = [v-b for v,b in zip(scores, ref, strict=True)]
            change = statistics.mean(diff)
            half = 1.96*statistics.stdev(diff)/math.sqrt(len(diff))
            print(label, name, stats, config["mults"], "mean", round(statistics.mean(scores)),
                  "change", round(change), "95% CI", [round(change-half), round(change+half)], flush=True)
            if name == "Vo SP 300 +82 Da":
                ref = scores


if __name__ == "__main__":
    main()
