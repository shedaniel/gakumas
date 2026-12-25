"""Compare support growth, starting values and SP exposure on fixed five-lesson routes."""
from __future__ import annotations

from collections import Counter
import json
import math
from functools import cache

from agitato_supports import DATA, audit, segment

STATS = ("Vocal", "Dance", "Visual")
OURS = (2, 1, 0, 2, 2)
VIDEO = (0, 0, 1, 0, 1)
VIDEO_GROWTH = (383, 385, 85)  # per thousand, reported in the reference video
ORIGINAL = ("3-0111", "3-0007", "3-0025", "3-0070", "3-0017")


def vector(card, level):
    effects = Counter()
    for sk in card["skills"]:
        if not sk["trigger"].startswith("produce_start"):
            continue
        levels = [x for x in sk["levels"] if x["card_level"] <= level]
        if levels:
            effect = max(levels, key=lambda x: x["card_level"])["effect"]
            assert effect["min"] == effect["max"]
            effects[effect["type"]] += effect["min"]
    growth = tuple(effects[f"{s}GrowthRateAddition"] for s in STATS)
    sp = tuple(effects[f"Lesson{s}SpChangeRatePermilAddition"] +
               effects["LessonSpChangeRatePermilAddition"] for s in STATS)
    opening = tuple(effects[f"{s}Addition"] for s in STATS)
    return (*growth, *sp, *opening, effects["MaxStaminaAddition"],
            effects["ProducePointAdditionDisableTrigger"] + effects["ProducePointAddition"])


def main():
    setup = audit()
    cards = {s["id"]: s for s in json.loads((DATA / "master/supports.json").read_text())["supports"]}
    inventory = json.loads((DATA / "inventory/supports.json").read_text())["supports"]
    assert len(inventory) == len({s["id"] for s in inventory}) == 99
    eligible = {x["id"][7:]: x for x in inventory if cards[x["id"]]["plan"] in ("センス", "フリー")}
    values = {}
    for name, inv in eligible.items():
        card = cards[inv["id"]]
        assert inv["level"] <= card["level_caps"][inv["limit_break"]]
        values[name] = vector(card, inv["level"])
    # The two dated rentals are not inferred from ownership.
    second = segment("101342")["guard_audit"]
    assert "132" in second[21]["screen_summary"] and "197" in second[23]["screen_summary"]
    assert "仲良しアルバム" in second[22]["screen_summary"]
    rental = vector(cards["s_card-3-0099"], setup["recorded_setup"]["rental"]["level"])
    alternative = vector(cards["s_card-3-0122"], 60)
    assert alternative[6] == 197 - 132
    tiers = json.loads((DATA / "master/produce_hajime_legend.json").read_text())["lessons"]["tiers"]
    initial_growth = tuple(g - values["3-0017"][i] for i, g in enumerate(setup["growth_permil"]))
    # Hold the difference between the observed growth and the resolved six cards fixed.
    outside = tuple(g - src for g, src in zip((180, 289, 180), setup["growth_permil"], strict=True))
    def add(a, b):
        return tuple(x+y for x, y in zip(a, b, strict=True))

    def combine(ids, friend=rental):
        for name in ids:
            friend = add(friend, values[name])
        return friend

    def rates(v):
        return add(add(initial_growth, outside), v[:3])

    @cache
    def gains(growth, route, sp):
        result = []
        for i, axis in enumerate(route, 1):
            ls = tiers[str(i)]["sp" if sp else "normal"]
            clear = ls["clear_score"]
            extra, rem = divmod(ls["perfect_score"] + 90 - clear, 3)
            raw = [extra] * 3
            raw[axis] += clear + rem
            result.append(sum(x*(1000+y)//1000 for x, y in zip(raw, growth, strict=True)))
        return result

    def expected_stats(v):
        odds = [min(1, 0.25 + v[3+i]/1000) for i in OURS]
        sp = gains(rates(v), OURS, True)
        normal = gains(rates(v), OURS, False)
        return sum(n+(h-n)*p for h, n, p in zip(sp, normal, odds, strict=True))

    def show(label, v):
        growth = rates(v)
        sp = gains(growth, OURS, True)
        expected = expected_stats(v)
        print(label, "growth ‰", growth, "SP extra ‰", v[3:6], "start (Vo/Da/Vi/HP/P)", v[6:],
              "perfect SP", sp, sum(sp), "expected if locked to axes", round(expected, 1),
              "plus opening", round(expected + sum(v[6:9]), 1), "video route", sum(gains(growth, VIDEO, True)))

    print("Eligible", len(eligible), "owned", len(inventory), "five-card sets", math.comb(len(eligible), 5))
    original = combine(ORIGINAL)
    assert rates(original) == (180, 289, 180)
    show("Recorded", original)
    show("Other rental", combine(ORIGINAL, alternative))
    for replacement in ("2-0000", "3-0003", "3-0011"):
        show(f"0025→{replacement}", combine([x for x in ORIGINAL if x != "3-0025"] + [replacement]))
    # Price the one-slot alternative on recorded lesson and card opportunities.
    # Count one confirmed W15 item award and a scenario covering all three
    # classes after the W2 item acquisition. No earlier item activation.
    pickup = segment("082537")["history"][62]
    assert pickup["recommendation"]["item"] == "とうちょーのきろく"
    assert "ビジュアル上昇+15" in setup["guard_receipts"]["092213[51]"]
    actual = setup["scenarios"]["inferred_actual"]["lessons"]
    difference = []
    swap = combine([x for x in ORIGINAL if x != "3-0025"] + ["2-0000"])
    for row in actual:
        vi = row["raw"][2]
        difference.append(vi * (1000 + rates(swap)[2]) // 1000 - row["gains"][2])
    assert [x["week"] for x in actual if x["SP"] and x["stat"] == "vi"] == [4, 14, 16]
    assert setup["card_confirmations_only"]["active"] == 5
    print("Recorded 0025→2-0000 lesson gains", difference, "sum", sum(difference))
    # The two cards' level-specific trigger amounts are verified from the
    # support ledger and master summary. Conditional counts below are scenarios.
    def benefits(key):
        support = cards["s_card-" + key]
        levels = {sk["trigger"]: max((x for x in sk["levels"] if x["card_level"] <= eligible[key]["level"]),
                                     key=lambda x: x["card_level"]) for sk in support["skills"]
                  if any(x["card_level"] <= eligible[key]["level"] for x in sk["levels"])}
        event_up, = [max(x["effect"]["min"] for x in sk["levels"]
                         if x["card_level"] <= eligible[key]["level"]) for sk in support["skills"]
                     if sk["levels"][0]["effect"]["type"] == "SupportCardEventParameterAdditionValueUp"]
        event, = [x["effects"][0]["min"] for x in support["events"] if x["number"] == 2]
        return ({k: v["effect"]["min"] for k, v in levels.items()}, event * (1000 + event_up) // 1000)

    old, old_second = benefits("3-0025")
    new, new_second = benefits("2-0000")
    lessons_vi = sum(x["stat"] == "vi" for x in actual)
    sp_vi = sum(x["SP"] and x["stat"] == "vi" for x in actual)
    trigger_card, = [v for k, v in old.items() if "active_skill" in k]
    trigger_exam, = [v for k, v in new.items() if k.startswith("end_audition")]
    class_item = next(x for x in json.loads((DATA / "master/items.json").read_text())
                      if x["name"] == pickup["recommendation"]["item"])
    per_class = int(next(t for t in class_item["lines"] if t.startswith("ビジュアル上昇+")).split("+")[1])
    for classes in (1, 2, 3):
        delta = (sum(difference) + swap[8] - original[8] + sp_vi * new["end_lesson-lesson_visual_sp"]
                 + 2 * trigger_exam - lessons_vi * old["end_lesson-lesson_visual"]
                 - setup["card_confirmations_only"]["active"] * trigger_card - per_class * classes)
        both = delta + new_second - old_second
        print("Class item awards", classes, "post-final Vi change excluding second events", delta,
              "if both second events", both, "pre-final if both", both - trigger_exam)
    for route in (OURS, VIDEO):
        points = gains(VIDEO_GROWTH, route, True)
        print("Reference growth on", route, points, sum(points))

    # Dynamic programming with no ranking heuristic. Two partial sets with
    # identical growth and SP bonuses have identical fixed-route yields. For
    # that specific objective only, retain the largest initial stat sum.
    for exclude in [set(), {"3-0004"}]:
        states = [{} for _ in range(6)]
        states[0][rental[:6]] = (sum(rental[6:9]), ())
        for name, value in values.items():
            if name in exclude:
                continue
            for k in range(5, 0, -1):
                for key, (start, ids) in states[k-1].items():
                    new = add(key, value[:6])
                    option = (start + sum(value[6:9]), ids + (name,))
                    if option > states[k].get(new, (-1, ())):
                        states[k][new] = option
        print("Excluded", exclude, "distinct growth/SP profiles", len(states[5]))
        _, best_open = max((expected_stats(v) + start, ids)
                           for v, (start, ids) in states[5].items())
        show(f"highest expected plus opening: {best_open}", combine(best_open))
        for label, condition in [
            ("growth ceiling", lambda v: True),
            ("preserve SP", lambda v: all(x >= y for x, y in zip(v[3:6], original[3:6], strict=True))),
        ]:
            options = [(sum(gains(rates(v), OURS, True)), start, ids)
                       for v, (start, ids) in states[5].items() if condition(v)]
            _, _, best = max(options)
            show(f"{label}: {best}", combine(best))


if __name__ == "__main__":
    main()
