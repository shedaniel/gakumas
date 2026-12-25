"""Current-star support breakpoints for Agitato. Reads saved inventory and master data only."""
from __future__ import annotations

import argparse
from collections import Counter
from functools import cache
import json
from pathlib import Path

from agitato_growth import STATS, vector
from agitato_supports import DATA, audit, segment

REFERENCE = ("3-0111", "3-0007", "3-0025", "3-0070", "3-0017")
CURRENT = REFERENCE[:-1] + ("3-0115",)
ROUTES = {"Vi finish": (2, 1, 0, 2, 2), "Da finish": (2, 1, 0, 2, 1)}
PICKS = {"2-0000": ("3-0025", [40, 41, 45]), "3-0052": ("3-0115", [1, 15, 20, 30, 35, 40]),
         "3-0078": ("3-0115", [20, 30, 35, 40]), "3-0059": ("3-0115", [1, 10, 20, 40]),
         "3-0012": ("3-0115", [20, 30, 40]), "2-0007": ("3-0115", [1, 10, 30]),
         "2-0024": ("3-0115", [1, 10, 30])}


def active(card, level):
    for skill in card["skills"]:
        available = [s for s in skill["levels"] if s["card_level"] <= level]
        if available:
            yield skill["trigger"], max(available, key=lambda s: s["card_level"])


def cap(inv, card):
    lb = inv["limit_break"]
    if lb is None or not 0 <= lb < len(card["level_caps"]):
        return None
    ceiling = card["level_caps"][lb]
    if (inv["ocr"].get("cap") != ceiling or inv["level"] > ceiling or
            inv["name"] != card["name"] or inv["plan"] != card["plan"]):
        return None
    return ceiling


def breakpoints(inv, card, master):
    ceiling = cap(inv, card)
    if ceiling is None:
        return []
    before = inv["level"]
    table = dict(master["level_exp"][card["level_exp_id"]])
    out = []
    for lv in range(before + 1, ceiling + 1):
        upgrades = [s["text"] for _, s in active(card, lv) if s["card_level"] == lv
                    and s["effect"]["type"] != "SupportCardProduceCardUpgradeProbabilityUp"]
        events = [s["text"] for s in card["events"] if s["card_level"] == lv]
        if upgrades or events:
            out.append(dict(level=lv, total_exp_gap=table[lv]-table[before], skills=upgrades, events=events))
    return out


def estimate(card, level, axis, special):
    """Unaffected by chance of other map events. Count the matching unconditional lesson bonus."""
    name = STATS[axis]
    match = {"end_lesson-lesson_" + name.lower()}
    if special:
        match.add("end_lesson-lesson_" + name.lower() + "_sp")
    return sum(s["effect"]["min"] for trigger, s in active(card, level)
               if trigger in match and s["effect"]["type"] == name+"Addition" and not s["count"])


def reward_check(n):
    """Isolate one event's possible final-deck cost, independently of level and growth."""
    import hashlib
    from statistics import mean, stdev
    import random
    import sys as _sys
    from pathlib import Path as _Path
    _EXAM_DIR = str(_Path(__file__).resolve().parents[2])
    if _EXAM_DIR not in _sys.path:
        _sys.path.insert(0, _EXAM_DIR)
    from agitato_search import capture, MODEL
    from gk.exam import _rust, sim

    stage = capture()
    model = _rust.resolve_policy_model(MODEL)
    cards = sim.load_cards()
    drinks = [sim.load_drinks()[name] for name in stage["drinks"]]
    assert model is not None
    print("Conditional final with event card only. Same draws, fixed stats,", n, "deals.")
    for extra in (None, "お姉ちゃんだもの！", "奥義、受け流し！", "静かな意志+"):
        results = []
        for seed in range(12384000, 12384000+n):
            rng = random.Random(seed)
            names = stage["deck"].copy()
            if extra and extra != "静かな意志+":
                assert extra not in names
                names.append(extra)
            s = sim.new_state([cards[c] for c in names], [stage["mults"][t] for t in stage["turns"]],
                              45, rng, lib=cards, start=False, drinks=drinks)
            def order(idx):
                # New cards append after the existing identity list. Only their draw position varies.
                return cards[names[idx]].start_in_hand, hashlib.blake2b(
                    f"{seed}:{idx}".encode(), digest_size=8).digest()
            s.deck = sorted(range(len(names)), key=order)
            sim.add_stage(s, stage["rules"]["events"], stage["rules"]["items"], stage["turns"])
            sim.begin(s, rng)
            assert s.focus == 13 and s.pct["score_boost"][0][0] == 15
            if extra == "静かな意志+":
                # A generated card after the deal is different from one taking up a starting slot.
                assert len(s.hand) < 5
                s.hand.append(sim._new_card(s, cards[extra]))
                s._flush()
            results.append(s._exam.playout(seed=seed+80000, model=model)[0])
        if not extra:
            base = results
        diff = [a-b for a,b in zip(results,base,strict=True)]
        delta = mean(diff)
        interval = 1.96 * stdev(diff) / n**.5
        print(extra or "base", round(mean(results)), round(delta),
              (round(delta-interval), round(delta+interval)))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, help="new JSON file with the audited levels and skill breakpoints")
    args.add_argument("--reward-deals", type=int, default=0, help="optional Rust q_v2 event-card sensitivity")
    opts = args.parse_args()
    out = opts.out
    if opts.reward_deals:
        if opts.reward_deals < 2:
            args.error("need two or more deals")
        reward_check(opts.reward_deals)
    master = json.loads((DATA/"master/supports.json").read_text())
    legend = json.loads((DATA/"master/produce_hajime_legend.json").read_text())
    inv = json.loads((DATA/"inventory/supports.json").read_text())
    memories = json.loads((DATA/"inventory/memories.json").read_text())
    records = {s["id"][7:]: s for s in master["supports"]}
    owned = {s["id"][7:]: s for s in inv["supports"]}
    assert len(owned) == len(inv["supports"]) == 99 and len(memories["memories"]) == 177
    assert legend["commit"] == master["commit"]
    assert all(row["level_caps"][0] == {"SSR": 40, "SR": 30, "R": 20}[row["rarity"]]
               for row in records.values() if row["level_caps"])
    report = {}
    for k, supply in owned.items():
        card = records[k]
        ceiling = cap(supply, card)
        issues = [flag for flag in ("cap_matches", "plan_matches", "rarity_matches")
                  if supply["ocr"].get(flag) is False]
        if ceiling is None:
            issues.append("unverified cap")
        if supply["confidence"] < .8:
            issues.append("lower name confidence")
        xp = dict(master["level_exp"][card["level_exp_id"]])
        report[k] = dict(name=card["name"], compatible=card["plan"] in ("センス", "フリー"),
                         rarity=card["rarity"], owned_level=supply["level"], stars=supply["limit_break"],
                         cap=ceiling, name_confidence=supply["confidence"], flags=issues,
                         to_cap_exp=xp[ceiling]-xp[supply["level"]] if ceiling else None,
                         breakpoints=breakpoints(supply, card, master))
    eligible = {k: r for k, r in report.items() if r["compatible"] and r["cap"] is not None}
    can_raise = [k for k,r in eligible.items() if r["owned_level"] < r["cap"]]
    assert len(eligible) == 64 and len(can_raise) == 50
    print(inv["scraped_at"], "eligible", len(eligible), "can raise", Counter(eligible[k]["rarity"] for k in can_raise))
    print("review flags", [(k, r["flags"]) for k, r in report.items() if r["flags"]])
    assert all(eligible[k]["owned_level"] == eligible[k]["cap"] for k in set(REFERENCE+CURRENT))
    proof = segment("101342")["guard_audit"]
    assert "お嬢様おでかけセット" in proof[20]["screen_summary"] and "仲良しアルバム" in proof[22]["screen_summary"]
    prompt = json.loads((DATA/"produce/reviews/20261212-reopen-resume_prompt.json").read_text())["payload"]
    rates = sorted([e for e in prompt["elements"] if "%" in e.get("text", "")], key=lambda e: e["box"][0])
    current_growth = tuple(round(float(e["text"].rstrip("%"))*10) for e in rates)
    assert current_growth == (180, 214, 180)
    tiers = legend["lessons"]["tiers"]

    @cache
    def contribution(k, level):
        card = records[k]
        values = vector(card, level)
        per_lesson = tuple(estimate(card, level, a, sp) for a in range(3) for sp in (False, True))
        exam = sum(row["effect"]["min"] for trigger, row in active(card, level)
                   if trigger == "end_audition" and row["effect"]["type"] in {s+"Addition" for s in STATS})
        return (*values, *per_lesson, exam)

    def calculate(ids, overrides=None):
        overrides = overrides or {}
        roster = [(k, overrides.get(k, owned[k]["level"])) for k in ids]
        assert len(set(ids)) == 5 and "3-0122" not in ids
        assert all(k in eligible and owned[k]["level"] <= l <= eligible[k]["cap"] for k,l in roster)
        effects = list(zip(*(contribution(k, l) for k, l in [*roster, ("3-0122", 60)]), strict=True))
        return tuple(map(sum, effects))

    current = calculate(CURRENT)
    assert current[3:6] == (420, 210, 630)

    def estimate_route(effects, route):
        rates = [current_growth[i] + effects[i] - current[i] for i in range(3)]
        value = sum(effects[6:9]) + effects[-1]  # opening and one pre-final midterm reward
        for i, a in enumerate(route, 1):
            p = min(1., .25 + effects[a+3]/1000)
            for special, chance in ((False, 1-p), (True, p)):
                lesson = tiers[str(i)]["sp" if special else "normal"]
                third, rem = divmod(lesson["perfect_score"] + 90 - lesson["clear_score"], 3)
                raw = [third]*3
                raw[a] += lesson["clear_score"] + rem
                grown = sum(n*(1000+r)//1000 for n, r in zip(raw, rates, strict=True))
                value += chance * (grown + effects[11+2*a+int(special)])
        return value

    baseline = [estimate_route(current,r) for r in ROUTES.values()]
    print("Controlled marginal pre-final stat points, excluding map events and conditionals", list(ROUTES))
    for k in can_raise:
        row = eligible[k]
        if row["flags"] or k == "3-0122":
            continue
        opportunities = []
        for old in CURRENT:
            ids = tuple(k if x==old else x for x in CURRENT)
            for level in {row["owned_level"], row["cap"], *(l["level"] for l in row["breakpoints"])}:
                eff = calculate(ids, {k: level})
                delta = [round(estimate_route(eff,route)-b,1) for route,b in zip(ROUTES.values(), baseline, strict=True)]
                opportunities.append(dict(dropped=old, level=level, delta=delta, sp=eff[3:6],
                                          opening=eff[6:9], hp=eff[9], points=eff[10]))
                if k in PICKS and old==PICKS[k][0] and level in PICKS[k][1]:
                    print(k, row["name"], "for", old, "Lv", level, "delta", delta, "SP‰", eff[3:6])
        row["screen"] = sorted(opportunities, key=lambda a:(a["dropped"], a["level"]))

    for axis, route in enumerate(ROUTES):
        best = [(max((z["delta"][axis] for z in row.get("screen",[]) if z["level"] == row["cap"]),default=-999),
                 k,row["name"]) for k,row in eligible.items()]
        print(route, "top ceilings before other effects", sorted(best, reverse=True)[:6])

    # Reproduce the earlier completed route for the SR, where item and card opportunities were seen.
    reference = audit()
    rows = reference["scenarios"]["inferred_actual"]["lessons"]
    assert reference["card_confirmations_only"]["active"] == 5
    for level in (40, 41, 45):
        eff = contribution("2-0000", level)
        vi = sum(row["raw"][2]*(1180+eff[2])//1000-row["gains"][2] for row in rows)
        # Three SP Vi lessons. Lose initial 52, +2 on five actives and 4 if both second events fire.
        head = vi + eff[-1] + 3*(eff[16]-4) - 52 - 10 - 4
        print("SR Lv", level, "growth adds", vi, "pre-final", [head-45,head-15],
              "after exams", [head-45+eff[-1],head-15+eff[-1]])
    if out:
        with out.open("x") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
