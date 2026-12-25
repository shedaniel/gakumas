"""Audit the December 12 formation, receipts and fixed-lesson stat sensitivities offline."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_pair import observed_setup

ROOT = Path(__file__).resolve().parents[4]
DATA = Path(os.environ.get("GK_DATA", ROOT / "data"))


def segment(stamp: str) -> dict:
    path, = (DATA / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
    return json.loads(path.read_text())


def audit() -> dict:
    setup = observed_setup()
    master = json.loads((DATA / "master/supports.json").read_text())
    idol = json.loads((DATA / "master/produce_hajime_legend.json").read_text())
    pin = json.loads((ROOT / "server/gk/exam/master_pin.json").read_text())["commit"]
    assert master["commit"] == pin == idol["commit"]
    info = idol["idols"]["i_card-kllj-3-022"]
    records = {x["id"]: x for x in master["supports"]}
    inventory = json.loads((DATA / "inventory/supports.json").read_text())["supports"]
    owned = {x["id"]: x for x in inventory}
    formation = [owned[f"s_card-3-{n:04}"] for n in (111, 7, 25, 70, 17)] + [setup["rental"]]
    assert [(x["level"], x["limit_break"]) for x in formation] == [(40, 0)]*4 + [(50, 2), (60, 4)]
    start = Counter()
    rows = []
    for slot in formation:
        card = records[slot["id"]]
        assert card["name"] == slot["name"] and slot["level"] <= card["level_caps"][slot["limit_break"]]
        skills = []
        event_bonus = upgrade_bonus = 0
        for skill in card["skills"]:
            levels = [x for x in skill["levels"] if x["card_level"] <= slot["level"]]
            if not levels:
                continue
            lv = max(levels, key=lambda x: x["card_level"])
            effect = lv["effect"]
            amount = effect["min"]
            assert amount == effect["max"]
            skills.append({"text": lv["text"], "count_cap": lv["count"],
                           "unlock_level": lv["card_level"], "trigger": skill["trigger"]})
            if not skill["trigger"].startswith("produce_start"):
                continue
            if effect["type"] == "SupportCardEventParameterAdditionValueUp":
                event_bonus = amount
            elif effect["type"] == "SupportCardProduceCardUpgradeProbabilityUp":
                upgrade_bonus = amount
            else:
                start[effect["type"]] += amount
        events = []
        for event in card["events"]:
            if event["card_level"] > slot["level"]:
                continue
            event_stats = [e["min"] * (1000 + event_bonus) // 1000 for e in event["effects"]
                           if e["type"] in ("VisualAddition", "DanceAddition", "VocalAddition")]
            events.append({"number": event["number"], "gate": event["card_level"],
                           "base": event["text"], "if_fired_stat": sum(event_stats)})
        rows.append({"id": slot["id"], "name": slot["name"], "level": slot["level"],
                     "limit_break": slot["limit_break"], "skills": skills, "event_if_fired": events,
                     "upgrade_permil": card["upgrade_permil"] * (1000 + upgrade_bonus) // 1000})
    axes = ["vo", "da", "vi"]
    kinds = ["Vocal", "Dance", "Visual"]
    stat_start = [info["base_stats"][k] + start[t + "Addition"] for k, t in zip(axes, kinds, strict=True)]
    growth = [info["growth_rate_permil"][k] + start[t + "GrowthRateAddition"]
              for k, t in zip(axes, kinds, strict=True)]
    receipts = {}
    runs = {k: segment(k) for k in ("082537", "084016", "085909", "091931", "092213")}
    for stamp, indexes in {"082537": [23, 75], "084016": [2, 6, 7, 42, 53, 54, 62, 79],
                           "085909": [10], "091931": [8], "092213": [5, 36, 42, 51, 52, 58, 66, 83]}.items():
        for n in indexes:
            rec = runs[stamp]["guard_audit"][n]
            receipts[f"{stamp}[{n}]"] = rec["label"] + " | " + rec["screen_summary"]
    cards = json.loads((ROOT / "server/gk/exam/rules/cards.json").read_text())
    confirmations = Counter()
    for run in runs.values():
        for step in run["history"]:
            rec = step["recommendation"] or {}
            if rec.get("action") == "confirm_card" and rec.get("pick") in cards:
                confirmations[cards[rec["pick"]]["type"]] += 1
    # Separate card confirmations from confirmed triggers. A repeated OCR
    # or a changed card can prevent a one-to-one correspondence.
    assert "28.9%" in receipts["084016[53]"] and "28.9%" in receipts["092213[58]"]
    observed = [180, 289, 180]
    assert "18.0%" in receipts["084016[54]"]
    tiers = idol["lessons"]["tiers"]
    route = [(2, True), (1, False), (0, False), (2, True), (2, True)]
    simulated = [(2, True), (1, True), (1, True), (1, True), (2, True)]

    def lessons(path, rates, *, all_perfect=False, old_model=False):
        outcomes = []
        for i, (axis, sp) in enumerate(path, 1):
            tier = tiers[str(i)]
            lesson = tier["sp" if sp else "normal"]
            clear = lesson["clear_score"]
            cap = lesson["perfect_score"] + 90
            score = cap if all_perfect or i != 1 else 179  # W4 score inferred from the three visible changes
            each, rem = divmod(score - clear, 3)
            raw = [each] * 3
            raw[axis] += clear + (0 if old_model else rem)
            amounts = [(n * (1000 + r) + (500 if old_model else 0)) // 1000
                       for n, r in zip(raw, rates, strict=True)]
            outcomes.append({"week": tier["week"], "SP": sp, "stat": axes[axis],
                             "cap": cap, "score": score, "raw": raw, "gains": amounts, "sum": sum(amounts)})
        return {"total": sum(x["sum"] for x in outcomes), "lessons": outcomes}

    scenarios = {
        "inferred_actual": lessons(route, observed),
        "without_extra_growth": lessons(route, growth),
        "all_perfect": lessons(route, observed, all_perfect=True),
        "all_sp_and_perfect": lessons([(a, True) for a, _ in route], observed, all_perfect=True),
        "old_sim_12080001": lessons(simulated, growth, all_perfect=True, old_model=True),
        "old_sim_only_growth_changed": lessons(simulated, observed, all_perfect=True, old_model=True),
        "same_route_sim_rounding": lessons(route, observed, old_model=True),
    }
    return {
        "supports": rows, "support_start_effects": start, "idol_plus_support_stats": stat_start,
        "idol_plus_support_hp": info["stamina"] + start["MaxStaminaAddition"],
        "idol_plus_support_p": idol["scenario"]["settings"]["initial_produce_point"] + start["ProducePointAdditionDisableTrigger"],
        "growth_permil": growth, "recorded_setup": setup,
        "initial_stat_residual": [x-y for x, y in zip(setup["before_drink_stats"], stat_start, strict=True)],
        "card_confirmations_only": confirmations, "guard_receipts": receipts, "scenarios": scenarios,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
