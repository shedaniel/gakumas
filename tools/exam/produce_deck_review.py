"""Reconstruct the 2026-12-12 Agitato final and run matched-deal sensitivity checks offline."""
from __future__ import annotations

import argparse
from collections import Counter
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
        print("held out", seed, n, "hits ≥182267, ≥390000, ≥541000, ≥1155000")
        for label, test_deck in trials.items():
            scores = reference if test_deck == base else evaluate(test_deck)
            paired = [v - r for v, r in zip(scores, reference, strict=True)]
            delta = statistics.mean(paired)
            ci = 1.96 * statistics.stdev(paired) / math.sqrt(n)
            hits = [sum(s >= t for s in scores) for t in [182267, 390000, 541000, 1155000]]
            print(label, round(statistics.mean(scores)), round(delta),
                  (round(delta - ci), round(delta + ci)), hits, flush=True)


def compare(deck: list[str], stage: dict, deals: int, seed: int, offers_only: bool, policy: bool) -> None:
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
    compare(deck, stage, args.deals, args.seed, args.offers_only, args.policy)


if __name__ == "__main__":
    main()
