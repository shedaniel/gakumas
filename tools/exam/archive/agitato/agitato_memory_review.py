"""Offline, paired memory-card substitutions on the December Agitato recordings."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import json
from math import sqrt
from statistics import mean, stdev
import subprocess

from agitato_ledger import direct, segment
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT, reconstruct
from gk.exam import _rust, produce_master
from gk.exam.stage import observed_turn_type

HISTORY = (174, 4, 54, 81)
SAVED = (174, 56, 172, 82)
AXES = ("Vocal", "Dance", "Visual")
ROUTE = [(True, "vi", 179), (False, "da", 250), (False, "vo", 330),
         (True, "vi", 550), (True, "vi", 800)]


def read(path):
    return json.loads(path.read_text())


def inventory(verbose):
    inv = read(DATA / "inventory/memories.json")
    assert inv["scraped_at"] == "2026-12-12T12:39:30+0900"
    assert inv["complete"] and len(inv["memories"]) == inv["total_shown"] == 177
    cards = {c["name"]: c for c in read(DATA / "master/cards.json")}
    abilities = {a["id"]: a for a in read(DATA / "master/memories.json")["abilities"]}
    names, early, benefits = {}, set(), {}
    print(inv["scraped_at"], Counter((m["plan"], m["phase"]) for m in inv["memories"]))
    for m in inv["memories"]:
        if m["plan"] != "センス":
            continue
        i = m["idx"]
        card, = [c for c in m["cards"] if c.get("produce")]
        name = card["name"]
        if cards[name]["plan"] not in ("センス", "フリー"):
            print("exclude", i, name, m["ocr"]["produce"]["plan_text"])
            continue
        assert cards[name]["id"] == card["id"]
        names[i] = name
        phase = m["ocr"]["produce"]["phase_text"]
        if m["phase"] == "ProduceStart":
            assert "開始時" in phase
            early.add(i)
        else:
            assert "後に獲得" in phase
        benefits[i] = Counter()
        for a in m["abilities"]:
            row = abilities[a["id"]]
            if row["trigger"].startswith("produce_start") and (
                    not row["produce_group_ids"] or "produce_group-001" in row["produce_group_ids"]):
                effect = row["effect"]
                benefits[i][effect["type"]] += effect["min"]
        if verbose:
            print(i, phase, name, cards[name]["unlock_plv"], *(a["text"] for a in m["abilities"]))
    print("eligible, early, max offer gate", len(names), len(early), max(cards[n]["unlock_plv"] for n in names.values()))
    active = DATA / "produce/loadout.json"
    for name in ("仕切り直し", "スポットライト", "覚醒", "最高傑作", "天賦の才", "精神統一", "静かな意志"):
        owners = [(m["idx"], m["plan"], m["phase"]) for m in inv["memories"] for c in m["cards"]
                  if c.get("produce") and c["name"].rstrip("+") == name]
        print(name, "offer gate", cards[name]["unlock_plv"], "carriers", owners)
    if active.exists():
        print("local report, may change", [(m["idx"], m["card"]["name"]) for m in read(active)["memories"]])
    setup, mid = segment("082537")["guard_audit"], segment("085909")["guard_audit"]
    for pos, popup in enumerate([setup[19], *mid[7:10]]):
        name = popup["screen_summary"].split("メモリー効果 | ")[1].split(" | ")[0]
        matches = [i for i in names if names[i] == name]
        timed = [i for i in matches if (i in early) == (pos == 0)]
        print(name, matches, "timing match", timed)
        assert timed == [HISTORY[pos]]
    second = segment("101342")["guard_audit"]
    for entry, pieces in [(setup[0], ("80 18.0%", "152 27.5%", "271")),
                          (setup[17], ("140 | 182 | 321",)), (setup[20], ("45/45 | 110",)),
                          (second[23], ("197", "152", "271")), (second[31], ("257 | 182 | 321",)),
                          (segment("101537")["guard_audit"][2], ("36/36 | 70",))]:
        assert all(part in entry["screen_summary"] for part in pieces)
    for stamp in (1797071374, 1797072730):
        path = next((DATA / "road/traces").glob(f"*Agitato*{stamp}.config.json"))
        print("later run", stamp, "known memory matches", sorted(set(read(path)["deck"]) & set(names.values())))
    for i in (4, 81):
        scans = read(DATA / f"inventory/raw/memories/{i:03}.json")["produce"]
        for scan in scans:
            print(i, "raw", [e["text"] for e in scan["elements"] if any(
                w in e.get("text", "") for w in ("初期", "レッスン", "確率", "集中", "体力回復"))])
    return names, early, benefits, cards


def projected(group, benefits, count):
    # Hold all unobserved rewards fixed. Correct the likely duplicated first row only in this sensitivity.
    total = sum((benefits[i] for i in group), Counter())
    opening = [total[k + "Addition"] for k in AXES]
    if 81 in group:
        opening[1] -= 15
    rates = [total[k + "GrowthRateAddition"] + r for k, r in zip(AXES, (180, 275, 180))]
    tiers = produce_master.load_hajime_legend()["lessons"]["tiers"]
    gained = [direct(tiers[str(j)], *row, True, rates) for j, row in enumerate(ROUTE[:count], 1)]
    stats = [sum(axis) for axis in zip(opening, *gained)]
    return opening, rates, total["ProducePointAdditionDisableTrigger"], stats


def stages():
    def trace(stamp):
        return next((DATA / "road/traces").glob(f"*Agitato*{stamp}.jsonl"))

    lesson = read(trace(1797064890).with_suffix(".config.json"))
    assert lesson["clear_score"] == 85 and lesson["perfect_score"] == 160
    lesson.update(stamina=30, max_stamina=45, turns=["vi"] * 8, perfect_score=250,
                  mults=dict(vo=1, da=1, vi=1), drinks=[])
    lesson["rules"]["items"] = lesson["rules"]["items"][:1]
    mid = read(trace(1797066028).with_suffix(".config.json"))
    result = json.loads(trace(1797066028).read_text().splitlines()[-1])
    assert result["score"] == 74393 and result["rivals"] == [23768, 16493, 7582, 6976]
    mid.update(stamina=45, max_stamina=45, exam_kind="midterm")
    mid["deck"] = ["一発勝負" if n == "発勝負" else n for n in mid["deck"]]
    final = read(DATA / "produce/reviews/20261212-175135.stage.json")
    path = trace(1797067443)
    with redirect_stdout(StringIO()):
        final["deck"] = reconstruct(path, final)
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if row["t"] > final["saved"] and row.get("play"):
            j = row["turn"] - 1
            final["turns"][j] = observed_turn_type(final["turns"][j], row["type"], row["mult"], final["mults"])
    assert final["turns"] == "vi vi vi vo da vo da vi da vo da vi".split()
    for stage, stats, kind, focus, boost in [(mid, (588, 458, 895), "midterm", 7, 12),
                                            (final, (1361, 928, 2422), "final", 8, 15)]:
        spec = produce_master.exam_spec(kind, idol=stage["idol"])
        assert spec.score_mults(*stats) == stage["mults"]
        items = stage["rules"]["items"]
        assert all(x[0]["do"] == "unknown" for x in items[-2:])
        items[-2:] = [[{"do": "stage_start", "then": [
            {"do": "gain", "res": "focus", "amount": focus},
            {"do": "buff", "kind": "score_boost", "value": boost}]}]]
    assert mid["turns"] == "vi da vi da vo vi vi vo da vi".split()
    assert [len(s["deck"]) for s in (lesson, mid, final)] == [13, 18, 25]
    return lesson, mid, final


def report(label, scores, base, target):
    diffs = [x-y for x, y in zip(scores, base, strict=True)]
    delta, width = mean(diffs), 1.96*stdev(diffs)/sqrt(len(diffs))
    print(label, round(mean(scores), 1), round(delta, 1), (round(delta-width, 1), round(delta+width, 1)),
          "hits", sum(x >= target for x in scores), flush=True)


def midterm_points(scores):
    # Isolate the passing score component. Never project a failed midterm into the final.
    grader = ROOT / "target/debug/examples/grade_observation"
    values = []
    for score in scores:
        obs = dict(pre_final_stats=[1361, 928, 2459], midterm=dict(score=round(score), rank=1),
                   final_exam=dict(score=175135, rank=3), evaluation=15893)
        out = subprocess.check_output([grader], input=json.dumps(obs), text=True)
        values.append(json.loads(out)["estimated_post_final"]["midterm_eval"])
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", action="store_true", help="include all eligible ability texts")
    parser.add_argument("--screen", action="store_true", help="exploratory single-slot screen on separate seeds")
    parser.add_argument("--grade", action="store_true", help="use the installed grade_observation example")
    parser.add_argument("--deals", type=int)
    args = parser.parse_args()
    n = args.deals if args.deals is not None else (64 if args.screen else 384)
    if n < 2:
        parser.error("need at least two deals")
    names, early, benefits, cards = inventory(args.inventory)
    lesson, mid, final = stages()
    offer = segment("082537")["history"][71]["recommendation"]
    assert "魅惑の視線" in [row["candidate"] for row in offer["ranked"]]
    assert offer["pick"] == "魅惑のパフォーマンス"
    for i in (174, 172, 4, 54, 81, 56, 82, 46, 9, 129, 149):
        print(i, names[i], cards[names[i]]["unlock_plv"], dict(benefits[i]))
    mod, lib = _rust.load(), _rust.library()
    model = _rust.resolve_policy_model(DATA / "models/q_v2.npz")
    seed = 12340000 if args.screen else 12350000
    assert projected(HISTORY, benefits, 5)[:3] == ([60, 30, 50], [180, 289, 180], 40)
    print("seed", seed, "deals", n)

    def evaluate(stage, deck, **changes):
        scores = mod.produce_eval_deck(lib, json.dumps(dict(stage, deck=deck, **changes)), deals=n,
                                       seed0=seed, workers=1, model=model)["scores"]
        return [min(250, x) for x in scores] if stage is lesson else scores

    def substitute(deck, old, new):
        out = deck.copy()
        if old is not None:
            index = out.index(names[old])
            out.pop(index)
        else:
            index = len(out)
        if new is not None:
            name = names[new]
            if "unique" in cards[name]["flags"] and any(c.rstrip("+") == name.rstrip("+") for c in out):
                return None
            out.insert(index, name)
        return out

    for label, stage, target, pool in (("W4", lesson, 250, early), ("W10", mid, 74393, early),
                                       ("final", final, 387597, names)):
        base = evaluate(stage, stage["deck"])
        report(label, base, base, target)
        old = 81 if stage is final else None
        if args.screen:
            tested = set()
            for i in sorted(pool):
                deck = substitute(stage["deck"], old, i)
                if deck is not None and names[i] not in tested:
                    tested.add(names[i])
                    report(f"{label} {i} {names[i]}", evaluate(stage, deck), base, target)
            continue
        deck = stage["deck"]

        def test(title, variant, ref=base, **changes):
            assert variant is not None
            scores = evaluate(stage, variant, **changes)
            report(f"{label} {title}", scores, ref, target)
            return scores

        if stage is not final:
            both = substitute(deck, None, 172)
            together = test("+172", both)
            if stage is mid:
                for arm, sample in (("recorded", base), ("+172", together)):
                    print(arm, "W10 first/pass", sum(x > 23768 for x in sample), sum(x > 7582 for x in sample))
                if args.grade:
                    report("W10 passing points +172", midterm_points(together), midterm_points(base), 2544)
            single = test("172 instead of 174", substitute(deck, 174, 172))
            report(f"{label} add 174 to 172", together, single, target)
            test("no 174", substitute(deck, 174, None))
            for i in (49, 51, 129):
                test(f"+{i}", substitute(deck, None, i))
            # A different W2 opportunity. No second copy of a unique delayed scorer.
            miss = deck.copy()
            miss.remove("魅惑のパフォーマンス" + ("+" if stage is mid else ""))
            without = test("miss W2", miss)
            test("miss W2 +172", substitute(miss, None, 172), without)
            alt = ["魅惑の視線" if c.rstrip("+") == offer["pick"] else c for c in deck]
            alt_score = test("W2 視線", alt)
            test("W2 視線 +172", substitute(alt, None, 172), alt_score)
            if stage is mid:
                test("172 for 楽観的", ["シュプレヒコール+" if c == "楽観的" else c for c in deck])
                test("saved without early 拍手", [c for c in both if c != names[82]])
                test("172 with one fewer trigger", both, rules={
                    **stage["rules"], "items": stage["rules"]["items"][:-1] + [[{
                        "do": "stage_start", "then": [{"do": "gain", "res": "focus", "amount": 6},
                                                     {"do": "buff", "kind": "score_boost", "value": 9}]}]]})
            continue

        for old in HISTORY:
            test(f"{old}->56", substitute(deck, old, 56))
            test(f"omit {old}", substitute(deck, old, None))
        for i in (9, 49, 51, 129, 149):
            test(f"81->{i}", substitute(deck, 81, i))
        # The fixed deck already has upgraded 拍手. Keep that one and charge both displaced slots.
        saved = substitute(substitute(deck, 4, 56), 81, None)
        test("saved, early 拍手+", saved)
        test("saved, only late 拍手", [names[82] if c == names[82]+"+" else c for c in saved])
        no_charm = substitute(deck, 46, None)
        miss = test("miss W2", no_charm)
        test("miss W2 81->46", substitute(no_charm, 81, 46), miss)
        test("miss W2 81->56", substitute(no_charm, 81, 56), miss)
        alt = ["魅惑の視線" if c == names[46] else c for c in deck]
        alt_score = test("W2 視線", alt)
        test("W2 視線 81->46", substitute(alt, 81, 46), alt_score)
        no_applause = [c for c in deck if c != names[82]+"+"]
        no_applause_scores = test("miss early 拍手", no_applause)
        test("miss early 拍手 81->82", substitute(no_applause, 81, 82), no_applause_scores)
        # Replay initial and lesson stats without double counting the historical bonuses.
        for group in (HISTORY, (174, 4, 172, 81), (174, 4, 172, 56), (174, 4, 172, 9),
                      (174, 4, 172, 129), (174, 4, 172, 46), SAVED):
            for count, stats in ((2, (588, 458, 895)), (5, (1361, 928, 2422))):
                opening, rates, points, subtotal = projected(group, benefits, count)
                before = projected(HISTORY, benefits, count)[-1]
                adjusted = [s+a-b for s, a, b in zip(stats, subtotal, before, strict=True)]
                print(group, opening, rates, points, count, adjusted, sum(adjusted))
                if group == (174, 4, 172, 81):
                    kind = "final" if count == 5 else "midterm"
                    spec = produce_master.exam_spec(kind, idol=stage["idol"])
                    mults = spec.score_mults(*adjusted)
                    if count == 5:
                        test("172 incl. static stat change", deck, mults=mults)
                    else:
                        scores = evaluate(mid, substitute(mid["deck"], None, 172), mults=mults)
                        report("W10 172 incl. static stat change", scores, evaluate(mid, mid["deck"]), 74393)


if __name__ == "__main__":
    main()
