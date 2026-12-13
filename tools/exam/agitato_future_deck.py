"""Export decision-time snapshots or verify and summarize matched offline campaigns."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean, stdev
import sys

from agitato_second_review import segment
from agitato_early_shop import check, compact


def snapshot(week):
    stamp, steps = {5: ("134007", (1,)), 13: ("162741", (4, 8)), 17: ("171938", ())}[week]
    saved = segment(stamp)
    assert saved["week"] == week and not saved["custom_cards"]
    keys = ("idol week stats stamina max_stamina p_points deck items drinks challenge_triggers "
            "consult_upgrade_count consult_delete_count midterm_result").split()
    state = {k: saved[k] for k in keys}
    if week == 17:
        # Hypothetical boundary checks, not a claim about W17 stock.
        assert len(state["deck"]) == 26 and state["p_points"] == 270
        return dict(state, actions=["Skip", {"Take": {"card": "情熱ターン"}}])
    # Only the recorded card slot and two named services. At W13 the earlier
    # label was the base title. A later receipt must not improve the forecast.
    offers = {o["kind"]: o for i in steps
              for o in saved["history"][i-1]["recommendation"]["options"]}
    buy = offers["buy_card"]
    assert (buy["target"], buy["price"], state["p_points"]) == {
        5: ("情熱ターン", 50, 330), 13: ("静かな意志", 110, 420)
    }[week]
    actions = ["Skip", {"Buy": {"card": buy["target"], "price": buy["price"]}}]
    for key, action in (("delete", "Remove"), ("upgrade", "Upgrade")):
        offer = offers[key]
        assert state["deck"].count(offer["target"]) == 1 and offer["price"] == 100
        actions.append({action: {"index": state["deck"].index(offer["target"]), "price": offer["price"]}})
    return dict(state, actions=actions)


def checked(rows):
    controls, trial = rows[:3], rows[3]
    check(controls)
    base = controls[0]
    x, y = trial["trial"], base["trial"]
    assert x["policy"] == "Projected" and x["week"] == 5
    assert all(x[k] == y[k] for k in ("week", "points", "rare", "cards"))
    assert trial["run"]["trace"][:4] == base["run"]["trace"][:4]
    assert trial["run"]["seed"] == base["run"]["seed"]
    for a, b in zip(trial["run"]["exams"], base["run"]["exams"]):
        assert a["kind"] == b["kind"]
        for u, v in zip(a["rivals"], b["rivals"], strict=True):
            assert abs(u/a["rival_mult"] - v/b["rival_mult"]) <= 1
    quotes = x["projection"]["ranked"]
    assert x["chosen"] == ("Save" if quotes[0]["action"] == "Skip" else quotes[0]["action"])
    for q in quotes:
        assert [r["seed"] for r in q["samples"]] == [r["seed"] for r in quotes[0]["samples"]]
        assert all(r["remaining"] >= 0 for r in q["samples"])
        assert abs(q["expected_grade"] - sum(r["weight"]*r["grade"] for r in q["samples"])) < 1e-6
    assert len({r["reward"] for r in rows if r["final_rare"] is not None}) <= 1
    for r in controls:
        if r["trial"]["chosen"] == x["chosen"]:
            assert r["run"] == trial["run"]
    return list(map(compact, rows))


def estimates(path):
    data = json.loads(path.read_text())
    baseline = next(q["samples"] for q in data["ranked"] if q["action"] == "Skip")
    for q in data["ranked"]:
        trials = q["samples"]
        n = len(trials)
        assert n > 1 and all(abs(r["weight"]-1/n) < 1e-10 for r in trials)
        assert [r["seed"] for r in trials] == [r["seed"] for r in baseline]
        changes = [a["grade"]-b["grade"] for a, b in zip(trials, baseline, strict=True)]
        print(path.name, q["action"], "n", n, "evaluation", round(q["expected_grade"], 1),
              "vs skip", round(mean(changes), 1), "SE", round(stdev(changes)/n**.5, 1),
              "passed", sum(r["passed"] for r in trials), "active", sum(r["active"] for r in trials))


def summary(rows):
    assert rows and len({row[0]["seed"] for row in rows}) == len(rows)
    for group in zip(*rows, strict=True):
        print(group[0]["policy"], "n", len(group), "pass", sum(x["passed"] for x in group),
              "active", sum(x["activated"] for x in group),
              "SS+", sum(x["passed"] and x["evaluation"] >= 18000 for x in group),
              "min", min(x["evaluation"] for x in group),
              "mean", mean(x["evaluation"] for x in group), "seconds", mean(x["seconds"] for x in group))
    for i in range(3):
        ds = [r[3]["evaluation"]-r[i]["evaluation"] for r in rows]
        print("Projected vs", rows[0][i]["policy"], mean(ds), "SE", stdev(ds)/len(ds)**.5 if len(ds)>1 else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=int, choices=(5, 13, 17))
    parser.add_argument("--pair", action="store_true")
    parser.add_argument("--estimates", action="store_true")
    parser.add_argument("--without-item", action="store_true")
    parser.add_argument("--one-sleepy", action="store_true")
    parser.add_argument("paths", nargs="*", type=Path)
    args = parser.parse_args()
    if args.snapshot:
        print(json.dumps(snapshot(args.snapshot), ensure_ascii=False))
    elif args.without_item or args.one_sleepy:
        state = json.load(sys.stdin)
        if args.without_item:
            assert state["week"] == 17
            state["items"].remove("はつぼしメダル（橙）")
        else:
            # The two later 眠気 appear in the resumed battle read. Service
            # indices must still refer to the same copies after removing them.
            assert state["week"] == 5 and state["deck"][9:11] == ["眠気", "眠気"]
            assert all(v.get("index", 0) < 9 for a in state["actions"] if isinstance(a, dict)
                       for v in a.values())
            del state["deck"][9:11]
        print(json.dumps(state, ensure_ascii=False))
    elif args.estimates:
        for path in args.paths:
            estimates(path)
    elif args.pair:
        controls, projected = args.paths
        for a, b in zip(controls.read_text().splitlines(), projected.read_text().splitlines(), strict=True):
            print(json.dumps(checked(json.loads(a) + json.loads(b)), ensure_ascii=False))
    else:
        summary([json.loads(line) for p in args.paths for line in p.read_text().splitlines()])
