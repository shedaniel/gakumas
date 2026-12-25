"""Validate archived full-run replay parity and summarize matched final orders and late hands."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from statistics import mean, stdev
import subprocess

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def paired(first, second):
    delta = [b-a for a, b in zip(first, second, strict=True)]
    m = mean(delta)
    half = 1.96*stdev(delta)/math.sqrt(len(delta))
    return [round(x, 2) for x in (m, m-half, m+half)]


def hands(ex):
    moves = ex["moves"]
    turns = defaultdict(list)
    for move in moves:
        turns[move["turn"]].append(move)
    end = turns[12]
    assert moves[-1]["after"] == ex["score"] and len(turns) == 12
    late = [m for m in moves if m["turn"] >= 8]
    vi = [m for m in late if m["kind"] == "vi"]
    last_vi = {m["turn"] for m in vi}
    def attack(m):
        return any(name == m["play"] for name, _ in m["attacks"])
    def opportunities(seq):
        return sum(not m["play"].startswith("drink:") for m in seq)
    masterpiece = [m for m in moves if m["play"].rstrip("+") == "最高傑作"]
    skipped = [m for m in moves if "最高傑作" in m["hand"] and m["play"] != "最高傑作"]
    return {
        "masterpiece_holder": int("最高傑作" in ex["deck"]),
        "masterpiece_unused": len(skipped),
        "masterpiece_low_good": sum(m["good"] < 5 for m in skipped),
        "score": ex["score"], "T12_opening_attack": int(bool(end[0]["attacks"])),
        "T12_attack_possible": int(any(m["attacks"] for m in end)),
        "T12_attack_played": int(any(attack(m) for m in end)),
        "T12_ready_score": max([v for _, v in end[0]["attacks"]], default=0),
        "T12_actions": opportunities(end), "T12_score": ex["score"]-end[0]["score"],
        "T12_focus": end[0]["focus"], "T12_good": end[0]["good"],
        "T12_hp": end[0]["hp"], "T12_pile": end[0]["pile"],
        "late_plays": opportunities(late), "late_attack_plays": sum(map(attack, late)),
        "late_attack_turns": sum(any(attack(m) for m in turns[t]) for t in range(8, 13)),
        "late_vi_open_attack": sum(bool(turns[t][0]["attacks"]) for t in last_vi)/len(last_vi),
        "late_vi_attack": sum(any(attack(m) for m in turns[t]) for t in last_vi)/len(last_vi),
        "late_vi_plays": sum(map(attack, vi)), "late_vi_actions": opportunities(vi),
        "late_vi_score": sum(m["after"]-m["score"] for m in vi),
        "late_turns_any_held": sum(any(m["held"] for m in turns[t]) for t in range(8, 13)),
        "late_pile_below9": sum(turns[t][0]["pile"] < 9 for t in range(8, 13)),
        "masterpiece_plays": len(masterpiece), "masterpiece_short": sum(m["pile"] < 9 for m in masterpiece),
        "masterpiece_active": sum(m["pile"] >= 9 for m in masterpiece),
        "masterpiece_early": sum(m["pile"] >= 9 and m["turn"] <= 9 for m in masterpiece),
        "masterpiece_unplayable": sum(
            any("最高傑作" in m["hand"] and "最高傑作" not in [a for a, _ in m["attacks"]] for m in turn)
            for turn in turns.values()),
    }


def grade(run, ex):
    old_rank = run["final_rank"]
    bonus = (160, 80, 40)[old_rank-1] if old_rank in (1, 2, 3) else 0
    # Keep the real support triggers that fired on exam completion, stripping only
    # the original placement bonus so the Rust grader can replay the new rank.
    assert max(run["stats"]) < 3000
    payload = dict(pre_final_stats=[v-bonus for v in run["stats"]],
                   midterm=dict(score=run["midterm_score"], rank=run["midterm_rank"]),
                   final_exam=dict(score=ex["score"], rank=ex["rank"]), evaluation=run["eval_score"])
    out = subprocess.check_output([ROOT/"target/debug/examples/grade_observation"],
                                  input=json.dumps(payload), text=True)
    return json.loads(out)["estimated_post_final"]["total"]


def describe(metrics):
    if not metrics:
        return {}
    return {"n": len(metrics), **{k: round(mean(r[k] for r in metrics), 3) for k in metrics[0]}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    root = DATA/"produce/reviews/20261212-agitato-redraws"
    original = {pair[0]["seed"]: pair for p in ("pilot", "replication") for pair in rows(root/f"{p}.jsonl")}
    order_names = ["fixed", "Dec12", "earlier"]
    representative = rows(args.path/"representative.jsonl")
    assert sorted(p[0]["seed"] for p in representative) == list(range(12210000, 12210016))
    extras = [p for file in sorted(args.path.glob("winner-*.jsonl")) for p in rows(file)]
    grade_by_seed, metrics = {}, defaultdict(list)
    winner_rows = []
    for i, pair in enumerate(representative + extras):
        seed = pair[0]["seed"]
        expected = original[seed]
        assert len(pair) == len(expected) == 2
        for arm, (run, saved) in enumerate(zip(pair, expected, strict=True)):
            exams = run["exams"]
            assert [e["kind"] for e in exams] == ["midterm", "final", "final", "final"]
            # Every recorded value outside the two alternative endings and new
            # audit fields must be identical, including custom purchases and RNG.
            fixed = [dict(e) for e in exams[:2]]
            for e in fixed:
                e.pop("moves")
            assert dict(run, exams=fixed) == saved, (seed, arm)
            values = []
            for label, ex in zip(order_names, exams[1:], strict=True):
                for key in ("deck", "stats", "stamina", "mults", "rivals", "drinks", "rival_mult"):
                    assert ex[key] == fixed[1][key], (seed, arm, label, key)
                assert Counter(ex["turn_types"]) == Counter(fixed[1]["turn_types"])
                value = grade(run, ex)
                m = hands(ex)
                m.update(grade=value, pass_rate=int(ex["rank"] <= 3), ss_plus=int(value >= 18000),
                         sss=int(value >= 20000), first=int(ex["rank"] == 1))
                if i < len(representative):
                    metrics[f"{arm}:{label}"].append(m)
                if run["eval_score"] >= 20000:
                    metrics[f"winners:{label}"].append(m)
                    winner_rows.append((seed, label, ex["score"], ex["rank"], value))
                elif i < len(representative):
                    metrics[f"other:{label}"].append(m)
                values.append(value)
            assert values[0] == run["eval_score"]
            grade_by_seed[seed, arm] = values
    print("Selected original winners", winner_rows)
    assert len(winner_rows) == 18
    for arm in (0, 1):
        scores = [grade_by_seed[p[0]["seed"], arm] for p in representative]
        print("Order shift, evaluation", arm, paired([s[0] for s in scores], [(s[1]+s[2])/2 for s in scores]))
    for label, i in zip(order_names, range(3), strict=True):
        print("Paired redraw effect", label, paired(*[
            [grade_by_seed[p[0]["seed"], arm][i] for p in representative] for arm in (0, 1)
        ]))
    controls = rows(args.path/"cards.jsonl")
    assert sorted(row[0]["seed"] for row in controls) == list(range(12220000, 12220048))
    for (run,) in controls:
        for label, ex in zip(("recorded", "swap", "cut"), run["exams"], strict=True):
            m = hands(ex)
            m.update(ss_plus=int(ex["score"] >= 272134), sss=int(ex["score"] >= 387597))
            metrics[f"control:{label}"].append(m)
    for label in ("swap", "cut"):
        for key in ("score", "T12_attack_possible", "T12_score", "late_vi_plays", "masterpiece_active"):
            print(label, key, paired(*[[m[key] for m in metrics[f"control:{x}"]] for x in ("recorded", label)]))
    for name, seq in sorted(metrics.items()):
        result = describe(seq)
        holders = [m for m in seq if m["masterpiece_holder"]]
        if holders:
            result["holder_count"] = len(holders)
            result["early_per_holder"] = round(mean(m["masterpiece_early"] for m in holders), 3)
        print(name, json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
