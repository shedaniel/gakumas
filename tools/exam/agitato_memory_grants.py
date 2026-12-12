"""Reproduce the full five-redraw runs with the three midterm memory grants restored."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import statistics

from agitato_order_probe import build
from agitato_order_results import rows, grade
from agitato_budget_results import compare, outcome, summarize
from produce_deck_review import DATA, ROOT

ARCHIVE = DATA / "produce/reviews/20261212-agitato-redraws"
LABELS = [("pilot", 12200000, 32), ("replication", 12210000, 64)]


def grants():
    run = next((DATA/"produce/runs").glob("20261212-085909-*Agitato*.json"))
    audit = json.loads(run.read_text())["guard_audit"]
    result = []
    for item in audit[7:10]:
        header, name, repeat, *_ = item["screen_summary"].split(" | ")
        assert header == "メモリー効果" and name == repeat
        result.append(name)
    assert result == ["国民的アイドル+", "シュプレヒコール+", "至高のエンタメ+"]
    return result


def replay(path):
    build(path, memory_grants=grants())
    env = dict(os.environ)
    env.pop("GK_AUDIT_CARDS", None)
    for label, start, count in LABELS:
        with (path/f"{label}.jsonl").open("wb") as f:
            subprocess.run([path/"probe", str(start), "--reroll-pairs", str(count), "3"],
                           input=(ARCHIVE/"setup.json").read_bytes(), stdout=f, env=env,
                           cwd=ROOT, check=True, timeout=15*count)


def report(path):
    cards = json.loads((ROOT/"server/gk/exam/rules/cards.json").read_text())
    names = [n.rstrip("+") for n in grants()]
    assert all("unique" in cards[n]["flags"] for n in grants())

    def rare(deck):
        return sum(cards[n]["rarity"].upper() in {"R", "SR", "SSR", "LEGEND"} for n in deck)

    def effects(r):
        return rare(r["final_deck"]) >= 21

    def predictions(r):
        # Count possible insertions only. No invented extra slot when a unique card is already there.
        existing = {n.rstrip("+") for n in r["final_deck"]}
        return rare(r["final_deck"]) + sum(n not in existing for n in names) >= 21

    def missed_lessons(r):
        picked = {a["week"] for a in r["acquisitions"] if a["source"] == "pick"}
        return sum(1 for w in r["trace"] if w["action"] in ("レッスン", "SPレッスン") and w["week"] not in picked)

    def before(r):
        return (r["trace"][:9], [e for e in r["acquisitions"] if e["week"] < 10],
                [e for e in r.get("offer_rerolls", []) if e["week"] < 10])

    result = {}
    all_runs = []
    for label, start, count in LABELS:
        controls = {b["seed"]: b for _, b in rows(ARCHIVE/f"{label}.jsonl")}
        pairs = sorted(rows(path/f"{label}.jsonl"), key=lambda pair: pair[0]["seed"])
        assert [r["seed"] for r, in pairs] == list(range(start, start+count))
        group = []
        for (run,) in pairs:
            base = controls[run["seed"]]
            assert before(base) == before(run)
            mid, final, actual, older = run["exams"]
            assert {k: v for k, v in mid.items() if k != "moves"} == base["exams"][0]
            assert mid["rank"] <= 3
            absent = [name for name in names if name not in {n.rstrip("+") for n in mid["deck"]}]
            delta = run["trace"][9]["deck_size"] - base["trace"][9]["deck_size"]
            assert delta == len(absent), (run["seed"], absent, delta)
            assert grade(run, final) == run["eval_score"]
            assert run["final_deck"] == final["deck"]
            for ex in (actual, older):
                for k in ("deck", "drinks", "stats", "stamina", "mults", "rivals", "rival_mult"):
                    assert ex[k] == final[k]
                assert sorted(ex["turn_types"]) == sorted(final["turn_types"])
            for a,b in zip(base["exams"][1]["rivals"], final["rivals"], strict=True):
                assert abs(a/base["exams"][1]["rival_mult"] - b/final["rival_mult"]) <= 1.0
            group.append((base, run, delta))
        all_runs.extend(group)
        result[label] = group

    result["combined"] = all_runs
    for label, group in list(result.items()):
        zero, updated, deltas = map(list, zip(*group, strict=True))
        A = [outcome(x) for x in zero]
        B = [outcome(x) for x in updated]
        summary = dict(original=summarize(A), restored=summarize(B), paired=compare(A, B))
        summary["W10_distinct_additions"] = dict(Counter(deltas))
        summary["W10_duplicate_count"] = {
            name: sum(any(x.rstrip("+") == name for x in r["exams"][0]["deck"]) for r in zero) for name in names
        }
        summary["activation_gain"] = sum(effects(b) and not effects(a) for a, b, _ in group)
        summary["activation_loss"] = sum(not effects(b) and effects(a) for a, b, _ in group)
        summary["static_insertions_21_R_plus"] = sum(map(predictions, zero))
        for key, records in [("original", zero), ("restored", updated)]:
            summary[key].update({
                "21_R_plus": sum(map(effects, records)),
                "mean_deck": statistics.mean(r["deck_size"] for r in records),
                "mean_R_plus": statistics.mean(rare(r["final_deck"]) for r in records),
                "activation_by_grade": dict(Counter(
                    f"active={effects(r)},SS+={r['eval_score'] >= 18000 and not r['failed_week']}" for r in records)),
                "lessons_without_pick": sum(map(missed_lessons, records)),
                "mean_deletes": statistics.mean(r["delete_count"] for r in records),
                "legend": dict(Counter(next(a["card"] for a in r["acquisitions"]
                                          if a["week"] == 10 and a["source"] == "pick") for r in records)),
            })
        for i, name in [(2, "dec12"), (3, "earlier")]:
            alternate = [outcome(x, x["exams"][i]) for x in updated]
            summary[name] = summarize(alternate)
            summary[name+"_vs_fixed"] = compare(B, alternate)
        result[label] = summary

    old_orders = {b["seed"]: b for _, b in rows(ARCHIVE/"orders/representative.jsonl")}
    subset = [(old_orders[new["seed"]], new) for old, new, _ in all_runs if new["seed"] in old_orders]
    assert len(subset) == 16
    result["matched_orders_16"] = {}
    for i, name in [(1, "fixed"), (2, "dec12"), (3, "earlier")]:
        a = [outcome(x, x["exams"][i]) for x, _ in subset]
        b = [outcome(x, x["exams"][i]) for _, x in subset]
        result["matched_orders_16"][name] = dict(original=summarize(a), restored=summarize(b), paired=compare(a,b))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.replay:
        replay(args.path.resolve())
    report(args.path.resolve())
