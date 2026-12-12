"""Validate and summarize paired Agitato simulator runs emitted by --reroll-pairs."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import random
import statistics


def interval(k, n):
    """Wilson score interval, as percentages."""
    p, z = k/n, 1.96
    den = 1 + z*z/n
    center = (p + z*z/(2*n)) / den
    half = z * math.sqrt((p*(1-p) + z*z/(4*n))/n) / den
    return [round(100 * max(0, center-half), 2), round(100 * min(1, center+half), 2)]


def validate(left, right):
    assert left["seed"] == right["seed"]
    assert not left.get("offer_rerolls")
    decisions = right.get("offer_rerolls", [])
    spent = []
    for decision in decisions:
        assert decision["budget_before"] == 5 - len(spent) > 0
        if decision["replacement"] is not None:
            assert decision["expected_best"] - decision["current_best"] > (
                decision["reserve_cost"] + decision["uncertainty_margin"])
            spent.append(decision)
    if spent:
        # Verify the exact same ordinary offers through the first redraw.
        first = spent[0]
        original = first["offers"]
        week = first["week"]
        cards = [c["card"] + ("+" if c["upgraded"] else "") for c in right["offers"]]
        j = next(i+3 for i, c in enumerate(right["offers"])
                 if c["week"] == week and cards[i:i+3] == original and cards[i+3:i+6] == first["replacement"])
        assert left["offers"][:j] == right["offers"][:j]
        assert left["trace"][:week-1] == right["trace"][:week-1]
    else:
        assert left == {k: v for k, v in right.items() if k != "offer_rerolls"}
    for a, b in zip(left["exams"], right["exams"]):
        # Multipliers change if card choices move Challenge counters. Strip
        # them back off to check the paired underlying random opponent draws.
        assert a["kind"] == b["kind"] and a["max_stamina"] == b["max_stamina"] == 45
        for x, y in zip(a["rivals"], b["rivals"], strict=True):
            assert abs(x / a["rival_mult"] - y / b["rival_mult"]) <= 1.0
    for run in (left, right):
        assert all(w["action"] in ("相談", "特別指導") for w in run["trace"] if w["week"] == 17)
    return spent


def summarize(runs, rarities):
    n = len(runs)
    completed = [r for r in runs if r["failed_week"] is None]
    finals = [ex for r in runs for ex in r["exams"] if ex["kind"] == "final"]
    counts = Counter("passed" if r["failed_week"] is None else f"W{r['failed_week']}" for r in runs)
    result = {
        "seeds": n, "mean": round(statistics.mean(r["eval_score"] for r in runs), 1),
        "median": statistics.median(r["eval_score"] for r in runs),
        "grades": dict(Counter(r["grade"] for r in runs)), "outcomes": dict(counts),
        "mean_midterm": round(statistics.mean(r["midterm_score"] for r in runs)),
        "mean_final_if_reached": round(statistics.mean(ex["score"] for ex in finals)) if finals else None,
        "final_places": dict(Counter(ex["rank"] for ex in finals)),
        "at_least_21_R_plus": sum(sum(rarities[k].upper() in ("R", "SR", "SSR", "LEGEND") for k in ex["deck"]) >= 21
                                  for ex in finals),
        "W17": dict(Counter(w["action"] for r in runs for w in r["trace"] if w["week"] == 17)),
    }
    for grade, threshold in (("SS", 16000), ("SS+", 18000), ("SSS", 20000), ("SSS+", 23000)):
        k = sum(r["eval_score"] >= threshold for r in completed)
        result[grade] = {"passes": k, "percent": round(100*k/n, 2), "95%": interval(k, n)}
    return result


def explore(rows, rarities):
    """Pilot-selected comparisons only. A shared trait is not an effect estimate."""
    cards = ("最高傑作", "魅惑の視線", "大胆不敵", "エキサイト", "パンプアップ", "楽観的")
    leaders = []
    groups = {}
    orders = Counter()
    for left, right in rows:
        for budget, r in zip((0, 5), (left, right), strict=True):
            if not r["exams"] or r["exams"][-1]["kind"] != "final":
                continue
            ex = r["exams"][-1]
            order = tuple(ex["turn_types"])
            orders[" ".join(order)] += 1
            assert r["eval_score"] == sum(r["eval_breakdown"][k] for k in (
                "stats_eval", "midterm_eval", "final_eval", "rank_bonus"))
            assert ex["rank"] == 1 + sum(x > ex["score"] for x in ex["rivals"])
            leaders.append(max(ex["rivals"]))
            label = "SSS+" if r["eval_score"] >= 23000 else "SSS" if r["eval_score"] >= 20000 else "others"
            groups.setdefault(label, []).append((budget, r, ex))
    summary = {
        "orders": dict(orders),
        "simulated_leader_min_median_max": [min(leaders), statistics.median(leaders), max(leaders)],
    }
    for key, group in groups.items():
        values = []
        for budget, r, ex in group:
            week17 = next(w for w in r["trace"] if w["week"] == 17)
            assert "→" in week17["detail"]
            opening, closing = week17["detail"].split("| P=")[1].split(" |")[0].split("→")
            names = {n.rstrip("+") for n in ex["deck"]}
            values.append({
                "seed": r["seed"], "budget": budget, "grade": r["eval_score"], "first": int(ex["rank"] == 1),
                "beats_recorded_leader": int(ex["score"] > 387596),
                "top_rival": max(ex["rivals"]), "rival_mult": ex["rival_mult"],
                "midterm": r["midterm_score"], "final": ex["score"], "before_final": sum(ex["stats"]),
                **dict(zip(("vo", "da", "vi"), ex["stats"], strict=True)),
                "cards": len(ex["deck"]), "drinks": len(ex["drinks"]), "end_hp": ex["end_stamina"],
                "21_R_plus": int(sum(rarities[n].upper() in {"R", "SR", "SSR", "LEGEND"}
                                     for n in ex["deck"]) >= 21),
                "SP": sum(t["action"] == "SPレッスン" for t in r["trace"]),
                "W17_shop": int(week17["action"] == "相談"), "W17_net_spend": int(opening)-int(closing),
                "W17_left": int(closing), "deletes": r["delete_count"],
                **{name: int(name in names) for name in cards},
                "all_six": int(set(cards).issubset(names)),
            })
        binary = ("first", "beats_recorded_leader", "21_R_plus", "W17_shop", *cards, "all_six")
        summary[key] = {
            "runs": len(group), "counts": {k: sum(v[k] for v in values) for k in binary},
            "means": {k: round(statistics.mean(v[k] for v in values), 2)
                      for k in values[0] if k not in (*binary, "seed", "budget")},
            "higher_grade_runs": values if key != "others" else [],
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paired", type=Path)
    args = parser.parse_args()
    data = json.loads((Path(__file__).resolve().parents[2] / "server/gk/exam/rules/cards.json").read_text())
    rarities = {k: r["rarity"] for k, r in data.items()}
    rows = sorted((json.loads(line) for line in args.paired.read_text().splitlines()), key=lambda r: r[0]["seed"])
    seeds = [a["seed"] for a, b in rows]
    if not rows or len(set(seeds)) != len(rows):
        raise ValueError("expected distinct matched pairs")
    events = [validate(a, b) for a, b in rows]
    deltas = [b["eval_score"]-a["eval_score"] for a, b in rows]
    rng = random.Random(12200000)
    draws = sorted(sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(10000))
    result = {
        "seeds": seeds, "zero": summarize([a for a, b in rows], rarities),
        "five": summarize([b for a, b in rows], rarities),
        "spent": dict(Counter(len(s) for s in events)), "first_redraw_week": dict(Counter(s[0]["week"] for s in events if s)),
        "mean_difference": round(statistics.mean(deltas), 1),
        "median_difference": statistics.median(deltas),
        "paired_bootstrap_95%": [round(draws[i], 1) for i in (250, 9749)],
        "higher": sum(x > 0 for x in deltas), "ties": deltas.count(0), "lower": sum(x < 0 for x in deltas),
    }
    for label, target in (("SS+", 18000), ("SSS", 20000), ("SSS+", 23000)):
        changes = [int(b["failed_week"] is None and b["eval_score"] >= target)
                   - int(a["failed_week"] is None and a["eval_score"] >= target) for a, b in rows]
        samples = sorted(100 * sum(rng.choices(changes, k=len(rows))) / len(rows) for _ in range(10000))
        result[label + "_changes"] = {
            "gained": changes.count(1), "lost": changes.count(-1),
            "difference_pp": round(100 * statistics.mean(changes), 2),
            "paired_95%_pp": [round(samples[i], 2) for i in (250, 9749)] if any(changes) else None,
        }
    result["exploratory"] = explore(rows, rarities)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
