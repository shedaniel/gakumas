"""Reconstruct the 2026-12-12 Agitato final and run matched-deal sensitivity checks offline."""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.exam import _rust  # noqa: E402

DATA = Path(os.environ.get("GK_DATA", ROOT / "data"))
# An OCR abbreviation in the final. Both base and temporarily upgraded hands
# appear for 大声援 and 楽観的. The earlier pile scans establish their base form.
ALIASES = {"発勝負": "一発勝負", "楽観的+": "楽観的", "大声援+": "大声援"}
CUTS = [
    (), ("楽観的",), ("バズワード",), ("楽観的", "バズワード"),
    ("楽観的", "バズワード", "準備運動+"), ("始まりの合図",),
]
SWAPS = [
    ("バズワード", "大声援"), ("バズワード", "静かな意志"),
    ("準備運動+", "天真爛漫"), ("準備運動+", "飛躍+"),
]
TARGETS = [182267, 300000, 390000]


def reconstruct(trace: Path, stage: dict) -> list[str]:
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    end = next(i for i, x in enumerate(rows) if x.get("kind") == "final" and x.get("score") == 175135)
    start = max(i for i in range(end) if rows[i].get("kind") == "final") + 1
    actions = rows[start:end]
    if (stage.get("stage_key") != "produce-final" or len(stage["deck"]) != 17
            or not rows[start - 1]["t"] < stage["saved"] <= actions[0]["t"]):
        raise ValueError("Use the dated final stage snapshot, not a later stage or the stale trace config.")
    print("Result", rows[end], "trace lines", start + 1, "to", end + 1)
    rules = json.loads((ROOT / "server/gk/exam/rules/cards.json").read_text())
    deck = stage["deck"].copy()
    plays = Counter()
    for x in actions:
        hand = [ALIASES.get(n, n) for n in x["hand"]]
        for n in hand:
            if n not in deck:
                deck.append(n)
        if x["play"] in rules:
            plays[x["play"]] += 1
        if x["turn"] >= 8:
            print(x["turn"], x["play"], x["hand"], x["sim_before"]["score"], x["sim_after"]["score"])
    for once in [False, True]:
        names = [n for n in deck if ("once" in rules[n]["flags"]) == once]
        print("once" if once else "repeatable", len(names), names)
    print("Known cards", len(deck), "of 26. Card plays", sum(plays.values()), plays)
    print("Final opening", actions[0]["sim_before"])
    print("Final turn", actions[-1]["sim_before"], actions[-1]["ranked"])
    return deck


def offers() -> None:
    for prefix in ("082537", "084016", "092213"):
        path = next((DATA / "produce/runs").glob(f"20261212-{prefix}-*Agitato*.json"))
        for event in json.loads(path.read_text())["history"]:
            rec = event.get("recommendation") or {}
            if rec.get("action") == "select_card" or event["screen"] == "consult":
                print(prefix, event["step"], rec.get("pick", rec.get("best")), [
                    (r.get("candidate"), r.get("delta_vs_base")) for r in rec.get("ranked", [])
                ])


def policy_replay(deck: list[str], stage: dict, deals: int, seed: int) -> None:
    """Ablate only the horizon-dependent price adjustments. Explicit turns, effects, multiplier
    and policy stay identical for both rankers and the fresh, independent final deals.
    """
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    # Check the desktop bridge against the explicit +8 Focus, +15% boost
    # observed in the first turn instead of trusting reset resume counters.
    expanded = dict(stage, deck=deck)
    counted = deepcopy(expanded)
    counted["rules"]["items"].pop()
    counted["challenge_items"] = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    counted["challenge_triggers"] = {"school_end": 3, "every3": 5, "cards_acquired": 15}
    parity = [
        mod.produce_eval_deck(lib, json.dumps(spec), deals=16, seed0=5000, workers=1, model=model)["scores"]
        for spec in (expanded, counted)
    ]
    if parity[0] != parity[1]:
        raise ValueError("Challenge counters disagree with observed exam effects. Rebuild gk-py and verify the rules.")
    print("Challenge counters reproduced all 16 explicit-passive deals.")
    w12 = json.loads(next((DATA / "produce/runs").glob("20261212-091931-*Agitato*.json")).read_text())
    last = json.loads(next((DATA / "produce/runs").glob("20261212-092213-*Agitato*.json")).read_text())
    for label, base, step, n in [
        ("W16 known final cards", deck.copy(), 95, deals),
        ("W13 earlier deck stress test", w12["deck"] + ["バズワード"], 36, min(deals, 512)),
    ]:
        offers = last["history"][step - 1]["recommendation"]
        candidates = [x["candidate"] for x in offers["ranked"]]
        assert offers["action"] == "select_card" and "バズワード" in candidates
        before = base.copy()
        before.remove("バズワード")
        removable = [name for name in base if name.rstrip("+") in (
            "バズワード", "楽観的", "国民的アイドル", "魅惑のパフォーマンス", "最高傑作",
        )]
        print(label, "recorded", offers["pick"], "ranking", offers["ranked"], flush=True)
        for horizon in [None, "final"]:
            spec = dict(stage, deck=before, plan="センス", exam_kind=horizon)
            opts = dict(seed0=5000, deals=32, workers=1, model=model)
            ranked = mod.produce_rank_cards(lib, json.dumps(spec), candidates, allow_skip=True, **opts)
            delete = mod.produce_rank_deletes(
                lib, json.dumps(dict(spec, deck=base)), removable=removable, allow_skip=True, **opts,
            )
            for kind, rows in [("add", ranked), ("delete", delete)]:
                print(horizon or "development", kind, "delta +/- SE",
                      [(r[0], round(r[2]), round(r[4])) for r in rows], flush=True)

        def evaluate(cards: list[str]) -> list[float]:
            return mod.produce_eval_deck(
                lib, json.dumps(dict(stage, deck=cards)), deals=n, seed0=seed, workers=1, model=model,
            )["scores"]

        reference = evaluate(base)
        # Same physical deck whether skipping this offer or cutting the just-added card.
        trials = {"keep バズワード": base, "skip / delete バズワード": before}
        for card in candidates:
            if card != "バズワード":
                trials[f"take {card}"] = before + [card]
        for card in removable:
            if card != "バズワード":
                cut = base.copy()
                cut.remove(card)
                trials[f"delete {card}"] = cut
        print("held out", seed, n, "hits ≥182267, ≥390000, ≥531375, ≥1078000")
        for label, test_deck in trials.items():
            scores = reference if test_deck == base else evaluate(test_deck)
            paired = [v - r for v, r in zip(scores, reference, strict=True)]
            delta = statistics.mean(paired)
            ci = 1.96 * statistics.stdev(paired) / math.sqrt(n)
            hits = [sum(s >= t for s in scores) for t in [182267, 390000, 531375, 1078000]]
            print(label, round(statistics.mean(scores)), round(delta),
                  (round(delta - ci), round(delta + ci)), hits, flush=True)


def legend_grade(stats: list[int], rivals: list[int]) -> Callable[[int], int]:
    """Regrade a fixed W10 result and field. Charge ties as losses."""
    import subprocess
    from functools import cache

    from agitato_pair import observed_setup
    grader = ROOT / "target/debug/examples/grade_observation"
    # The Lv60 rental fires after the exam. The extra Vi affects grading
    # only, and must never enter turn multipliers. All variants retain 15+ cards.
    after_exam = list(stats)
    after_exam[2] += observed_setup()["rental"]["exam_end_vi"]

    @cache
    def grade(score: int) -> int:
        observation = {"pre_final_stats": after_exam, "midterm": {"score": 74393, "rank": 1},
                       "final_exam": {"score": score, "rank": 1 + sum(x >= score for x in rivals)},
                       "evaluation": 15893}
        result = subprocess.run([grader], input=json.dumps(observation), text=True, capture_output=True, check=True)
        return json.loads(result.stdout)["estimated_post_final"]["total"]

    return grade


def minimum_score(grade: Callable[[int], int], target: int) -> int:
    low, high = 0, 2_000_000
    while low < high:
        mid = (low + high) // 2
        if grade(mid) >= target:
            high = mid
        else:
            low = mid + 1
    assert grade(low - 1) < target <= grade(low)
    return low


def grade_replay(deck: list[str], stage: dict, deals: int, seed: int) -> None:
    """Hold the recorded rivals and W10 result fixed and use the Rust Legend grader."""
    import time

    final = next(r for r in stage["rivals_seen"] if r["ours"] == 175135)
    rivals = final["rivals"]
    assert rivals[:3] == [387596, 256693, 143025]
    observed = json.loads(next((DATA / "produce/runs").glob("20261212-092213-*Agitato*.json")).read_text())
    assert observed["stats"] == {"vo": 1361, "da": 928, "vi": 2422}
    stats = [observed["stats"][k] for k in ("vo", "da", "vi")]

    grade = legend_grade(stats, rivals)
    thresholds = {}
    for label, target in [("SS", 16000), ("SS+", 18000), ("SSS", 20000), ("SSS+", 23000)]:
        thresholds[label] = minimum_score(grade, target)
    assert grade(175135) == 15893
    assert grade(182266) < 16000 <= grade(182267)
    assert grade(272133) < 18000 <= grade(272134)
    assert grade(rivals[0]) < 20000 <= grade(rivals[0] + 1)
    print("Score thresholds", thresholds, "estimated recorded grade", grade(175135),
          "at first place boundary", grade(rivals[0]), grade(rivals[0] + 1), flush=True)
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    for extra in ([], ["眠気"]):
        variants = {"as played": deck + extra}
        alt = deck + extra
        alt.remove("バズワード")
        variants["W16 swap"] = alt + ["静かな意志"]
        combined = variants["W16 swap"].copy()
        combined.remove("楽観的")
        variants["W16 swap + one cut"] = combined
        for n in [2, 3]:
            test = deck + extra
            for name in CUTS[n + 1]:
                test.remove(name)
            variants[f"remove {n}"] = test
        for label, cards in variants.items():
            assert len(cards) >= 15
            start = time.monotonic()
            scores = mod.produce_eval_deck(lib, json.dumps(dict(stage, deck=cards)), deals=deals,
                                           seed0=seed, workers=1, model=model)["scores"]
            hits = {k: sum(v >= t for v in scores) for k, t in thresholds.items()}
            flags = [int(v >= thresholds["SSS"]) for v in scores]
            if label == "as played":
                reference = flags
            paired = [100 * (x - y) for x, y in zip(flags, reference, strict=True)]
            pp, margin = statistics.mean(paired), 1.96 * statistics.stdev(paired) / math.sqrt(deals)
            # Wilson score interval for the conditional SSS probability.
            p, z = hits["SSS"] / deals, 1.96
            den = 1 + z*z/deals
            center = (p + z*z/(2*deals)) / den
            half = z * math.sqrt((p*(1-p) + z*z/(4*deals))/deals) / den
            print(extra or "omitted", label, "deals", deals, "mean", round(statistics.mean(scores)),
                  "grade hits", hits, "SSS %", round(100*p, 2),
                  "95% interval %", [round(100*t, 2) for t in (center-half, center+half)],
                  "paired pp", round(pp, 2), "95% CI", [round(pp - margin, 2), round(pp + margin, 2)],
                  "seconds", round(time.monotonic() - start, 2), flush=True)


def textbook_field(deck: list[str], stage: dict, deals: int, seed: int) -> None:
    """Bound only the final SP lesson and capped rival triggers, freezing earlier lessons."""
    import re
    from gk.exam import produce_master, produce_pick
    from gk.agent.slot20 import challenge_lesson_limit

    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    rows = json.loads(next((DATA / "produce/runs").glob("20261212-092213-*Agitato*.json")).read_text())
    setup = json.loads(next((DATA / "produce/runs").glob("20261212-082537-*Agitato*.json")).read_text())
    observed = [rows["stats"][k] for k in ("vo", "da", "vi")]
    growth = [float(x) for x in re.findall(r"(\d+\.\d+)%", setup["guard_audit"][0]["screen_summary"])]
    assert observed == [1361, 928, 2422] and growth == [18, 27.5, 18]
    # The in-lesson Da read includes an extra bonus beyond the setup display.
    assert "28.9%" in rows["guard_audit"][58]["screen_summary"]
    growth[1] = 28.9
    ex = produce_master.exam_spec("final", idol=stage["idol"])
    assert ex.score_mults(*observed) == stage["mults"]
    rivals = next(r["rivals"] for r in stage["rivals_seen"] if r["ours"] == 175135)
    slots = ["はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
    counts = dict(slot1=5, school_end=3, every3=5, cards_acquired=15)
    mirror, book = "メイクアップミラー", "ビジュアルの教科書"
    items = {i["name"]: i["lines"] for i in json.loads((DATA / "master/items.json").read_text())}
    growth_extra = float(items[book][0].split("+")[1].rstrip("%"))
    lesson_extra = float(items[book][2].split("増加")[-1].rstrip("%"))
    loss = int(next(x for x in items[mirror] if "ビジュアル上昇" in x).split("+")[1]) * counts["slot1"]
    scale = {slot: produce_pick.challenge_triggers([slot, *slots], counts)["rival_mult"] for slot in (mirror, book)}
    print("Capped rival multipliers", scale, "mirror Visual bonus", loss, flush=True)
    sp = json.loads((DATA / "master/produce_hajime_legend.json").read_text())["lessons"]["tiers"]["5"]["sp"]
    clear = sp["clear_score"]
    caps = {slot: sp["perfect_score"] + challenge_lesson_limit([slot, *slots]) for slot in (mirror, book)}

    def w16(score: int, vi_extra: float) -> list[int]:
        # Reconstructed on-screen lesson rule. Assign remainder to trained Vi.
        third, rem = divmod(score - clear, 3)
        raw = [third, third, clear + third + rem]
        return [(v * (1000 + round((growth[i] + (vi_extra if i == 2 else 0))*10))) // 1000
                for i, v in enumerate(raw)]

    for label, slot, original, score in [
        ("mirror", mirror, None, None), ("rivals only", book, None, None),
        ("both Perfect", book, caps[mirror], caps[book]),
        ("645 tracker sensitivity, growth", book, 645, 645),
        ("645 tracker sensitivity, growth + boost", book, 645, math.floor(645 * (1 + lesson_extra/100))),
    ]:
        stats = observed.copy()
        if score is not None:
            baseline = w16(original, 0)
            stats = [t+a-b for t, a, b in zip(stats, w16(score, growth_extra), baseline, strict=True)]
            stats[2] -= loss
        field = [round(x * scale[slot] / scale[mirror]) for x in rivals]

        grade = legend_grade(stats, field)
        low = minimum_score(grade, 20000)
        payload = dict(stage, deck=deck, mults=ex.score_mults(*stats))
        scores = mod.produce_eval_deck(lib, json.dumps(payload), deals=deals,
                                       seed0=seed, workers=1, model=model)["scores"]
        hits = [int(v >= low) for v in scores]
        if slot == mirror:
            base = hits
        delta = [100*(a-b) for a, b in zip(hits, base, strict=True)]
        mean = statistics.mean(delta)
        half = 1.96 * statistics.stdev(delta) / math.sqrt(deals)
        print(label, stats, "leader", field[0], "eval at actual score", grade(175135), "SSS threshold", low,
              "mean final", round(statistics.mean(scores)), "SSS", sum(hits), "/", deals,
              "paired pp", round(mean, 2), "95% CI", (round(mean-half, 2), round(mean+half, 2)), flush=True)


def compare(deck: list[str], stage: dict, deals: int, seed: int, offers_only: bool, policy: bool, grades: bool, textbook: bool) -> None:
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    spec = deepcopy(stage)
    # The two Challenge passives were unknown in the saved config. The live T1
    # mirror showed +13 focus and +15%. Preserve the existing +5 if >=21 R+
    # and supply just the missing +8 and +15%, constant across these short cuts.
    items = spec["rules"]["items"]
    if len(items) != 5 or any(group[0]["do"] != "unknown" for group in items[-2:]):
        raise ValueError("Expected the two missing Challenge passives in this capture.")
    items[-2:] = [[{"do": "stage_start", "then": [
        {"do": "gain", "res": "focus", "amount": 8},
        {"do": "buff", "kind": "score_boost", "value": 15},
    ]}]]
    if textbook:
        textbook_field(deck, spec, deals, seed)
        return
    if grades:
        grade_replay(deck, spec, deals, seed)
        return
    if policy:
        policy_replay(deck, spec, deals, seed)
        return
    for extra in [[], ["眠気"]]:
        print("Unresolved slot", extra or "omitted", "deals", deals, "seed", seed, "thresholds", TARGETS)
        trials = [(cut, None) for cut in (CUTS[:1] if offers_only else CUTS)]
        trials.extend(((old,), new) for old, new in SWAPS)
        for cut, replacement in trials:
            spec["deck"] = deck + extra
            for name in cut:
                spec["deck"].remove(name)
            if replacement:
                spec["deck"].append(replacement)
            result = mod.produce_eval_deck(lib, json.dumps(spec, ensure_ascii=False), deals=deals,
                                           seed0=seed, workers=1, model=model)
            scores = result["scores"]
            if not cut:
                base = scores
            diff = [a - b for a, b in zip(scores, base, strict=True)]
            mean = statistics.mean(diff)
            half = 1.96 * statistics.stdev(diff) / math.sqrt(len(diff))
            rates = [round(100 * sum(v >= t for v in scores) / len(scores), 1) for t in TARGETS]
            label = f"{cut[0]} → {replacement}" if replacement else cut or "base"
            print(label, "mean", round(statistics.mean(scores)), "paired delta", round(mean),
                  "95% CI", (round(mean - half), round(mean + half)), "hit %", rates, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--stage", type=Path, default=DATA / "produce/reviews/20261212-175135.stage.json")
    parser.add_argument("--offers-only", action="store_true")
    parser.add_argument("--textbook", action="store_true", help="bound W16 growth and capped rival effects")
    parser.add_argument("--grades", action="store_true", help="estimate conditional grade probabilities")
    parser.add_argument("--policy", action="store_true", help="compare final and development pricing")
    parser.add_argument("--deals", type=int, default=768)
    parser.add_argument("--seed", type=int, default=12030000)
    args = parser.parse_args()
    if args.deals < 2:
        parser.error("--deals must be at least 2")
    trace = args.trace or next((DATA / "road/traces").glob("*Agitato*1797067443.jsonl"))
    stage = json.loads(args.stage.read_text())
    deck = reconstruct(trace, stage)
    offers()
    compare(deck, stage, args.deals, args.seed, args.offers_only, args.policy, args.grades, args.textbook)


if __name__ == "__main__":
    main()
