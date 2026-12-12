"""Reconcile the December Agitato recording and frozen paired simulator controls by week."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("GK_DATA", ROOT / "data"))
KEYS = ("vo", "da", "vi")
LESSONS = (4, 7, 12, 14, 16)
FIXTURE = Path(__file__).with_name("agitato_week_controls.json")


def segment(stamp):
    p, = (DATA / "produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
    return json.loads(p.read_text())


def minus(after, before):
    return [a-b for a, b in zip(after, before, strict=True)]


def live():
    a, b, c, d, e = (segment(s) for s in ("082537", "084016", "085909", "091931", "092213"))

    def audit(run, i, *expected):
        raw = run["guard_audit"][i]["screen_summary"]
        if any(str(x) not in raw for x in expected):
            raise ValueError(f"Check {run['run_id']} guard entry {i}")

    def schedule(run, step):
        row = run["history"][step-1]
        assert row["step"] == step and row["screen"] == "week_schedule"
        return [row["stats"][k] for k in KEYS]

    audit(a, 0, "80 18.0%", "152 27.5%", "271", "18.0%")
    audit(a, 17, "140 | 182 | 321")
    audit(a, 23, "140 | 186 | 323")
    audit(a, 41, "240 | 200 | 327")
    audit(b, 0, "376", "261")
    audit(b, 2, "376 | 265 | 534", "+4")
    audit(b, 6, "SPレッスン終了", "+13")
    audit(b, 52, "PERFECT")
    audit(b, 53, "28.9%")
    audit(b, 54, "588 | 450", "797")
    audit(c, 6, "74,393")
    audit(c, 12, "+80")
    audit(e, 2, "PERFECT")
    audit(e, 3, "622")
    audit(e, 5, "1199", "+4")
    audit(e, 10, "920 | 626")
    audit(e, 12, "1231")
    audit(e, 29, "1233", "280")
    audit(e, 34, "748", "1026")
    audit(e, 36, "1026 | 1669", "+4")
    audit(e, 42, "1701", "SPレッスン終了")
    audit(e, 56, "1718", "455", "710", "800")
    audit(e, 57, "455 UP!", "2173", "1718")
    audit(e, 58, "2390", "28.9%", "18.0%", "1361")
    audit(e, 66, "1361 | 928 | 2422", "SPレッスン終了")
    audit(e, 83, "1361 | 3928 | 2459", "上昇+37", "15枚以上")
    assert e["final_score"] == 15893
    # Keys are the LAST completed week. Skip boundaries with missing axes instead of
    # differencing OCR defaults. W12 uses Vo/Da before W13 and Vi on its opening screen.
    return {0: [140, 186, 323], 1: [240, 200, 327], 2: schedule(a, 86), 3: schedule(a, 108),
            4: schedule(b, 15), 5: schedule(b, 45), 6: schedule(b, 68),
            9: schedule(b, 117), 11: schedule(d, 34), 12: [920, 626, 1231],
            14: schedule(e, 62), 15: schedule(e, 82), 17: schedule(e, 107),
            18: [1401, 968, 2499]}


def controlled(path, index, opening, name):
    run = json.loads(path.read_text().splitlines()[index])
    return {"name": name, "seed": run["seed"], "opening": opening,
            "evaluation": run["eval_breakdown"], "scores": [run["midterm_score"], run["final_score"]],
            "places": [run["midterm_rank"], run["final_rank"]],
            "trace": [[x["week"], x["action"], x["stats"], x["detail"].split(",")[0]
                       if x["week"] in LESSONS else ""] for x in run["trace"]]}


def controls(paths):
    if not paths:
        return json.loads(FIXTURE.read_text())
    early, inferred, rental = paths
    return [controlled(early, 0, [140, 109, 323], "early fail"),
            controlled(inferred, 0, [140, 109, 323], "five supports"),
            controlled(rental, 0, [140, 186, 323], "rental 40"),
            controlled(rental, 1, [140, 186, 323], "rental 60")]


def direct(tier, sp, chosen, score, live_rules, rates=None):
    """Check the observed split/floor hypothesis separately from the archived emulator's rounding."""
    ls = tier["sp" if sp else "normal"]
    clear, cap = ls["clear_score"], ls["perfect_score"] + 90
    assert clear <= score and ls["overflow_split"] == "equal_all_three"
    third, remainder = divmod(min(score, cap) - clear, 3)
    raw = [third] * 3
    raw[KEYS.index(chosen)] += clear + (remainder if live_rules else 0)
    rates = rates or ((180, 289, 180) if live_rules else (140, 235, 180))
    return [(v*(1000+r)+(0 if live_rules else 500))//1000 for v, r in zip(raw, rates, strict=True)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls", nargs=3, type=Path, metavar=("EARLY", "GLASS", "RENTALS"),
                        help="recompute from original per-run JSONL dumps instead of the historical summary")
    parser.add_argument("--export", type=Path, help="write a compact copy of the supplied control summaries")
    args = parser.parse_args()
    samples = controls(args.controls)
    if args.export:
        if not args.controls:
            parser.error("--export requires --controls")
        args.export.write_text(json.dumps(samples, ensure_ascii=False, indent=1) + "\n")
    master = json.loads((DATA / "master/produce_hajime_legend.json").read_text())
    tiers = master["lessons"]["tiers"]
    assert master["commit"].startswith("1d29cc81")
    ledger = live()
    print("Each checkpoint is after the indicated week. W7–9, W10–11, W13–14, W16–17 are joint windows.")
    for wk, values in ledger.items():
        print(wk, "live", values, sum(values), "control totals", [
            sum(x["opening"]) if wk == 0 else sum(x["trace"][wk-1][2]) if len(x["trace"]) >= wk else None
            for x in samples])
    live_choices = [(True, "vi", 179), (False, "da", 250), (False, "vo", 330),
                    (True, "vi", 550), (True, "vi", 800)]
    inferred = [direct(tiers[str(i)], *choice, True) for i, choice in enumerate(live_choices, 1)]
    assert inferred == [[36, 39, 138], [62, 185, 62], [252, 74, 68], [106, 116, 436], [135, 148, 672]]
    setup = [direct(tiers[str(i)], *choice, True, (180, 275, 180)) for i, choice in enumerate(live_choices, 1)]
    print("Growth sensitivity after lessons", sum(map(sum, inferred)), "at displayed setup rates", sum(map(sum, setup)))
    temari = [[193, 76, 59], [248, 83, 65], [96, 360, 75], [511, 124, 97], [159, 789, 124]]
    raw = [250, 300, 400, 550, 800]
    for i, (week, cap, human, mao, sim_gain) in enumerate(zip(
            LESSONS, raw, ("vo", "vo", "da", "vo", "da"), ("vo", "vi", "vo", "vo", "vi"),
            (296, 361, 484, 666, 946), strict=True)):
        tier = tiers[str(i + 1)]
        assert direct(tier, True, human, cap, True, (383, 385, 85)) == temari[i]
        mao_gain = sum(direct(tier, True, mao, cap, True, (380, 130, 265)))
        print(week, "base, growth, direct, conditional fixed",
              "Agitato", live_choices[i][2], sum(inferred[i])-live_choices[i][2], sum(inferred[i]), [30,4,0,30,30][i],
              "Temari", cap, sum(temari[i])-cap, sum(temari[i]), [23,23,30,23,30][i],
              "Mao if Perfect", cap, mao_gain-cap, mao_gain, [36,23,36,36,23][i],
              "five supports", cap, sim_gain-cap, sim_gain, [30,17,17,17,30][i])
    assert 715+sum(map(sum, temari))+550+240+668 == 5232
    for case in [None, *samples]:
        if case is None:
            label, values, gains = "Live hypothesis", ledger, inferred
        else:
            label = case["name"]
            values = {0: case["opening"], **{w: stats for w, _, stats, _ in case["trace"]}}
            gains = []
            for i, week in enumerate(LESSONS, 1):
                if week not in values:
                    break
                _, action, _, row = case["trace"][week-1]
                stat, score, cap = re.match(r"(VO|DA|VI) score=(\d+)/(\d+)", row).groups()
                special = action.startswith("SP")
                assert int(cap) == tiers[str(i)]["sp" if special else "normal"]["perfect_score"] + 90
                gains.append(direct(tiers[str(i)], special, stat.lower(), int(score), False))
        print(label)
        prev = 0
        for wk in ledger:
            if wk == 0 or wk not in values:
                continue
            diff = minus(values[wk], values[prev])
            lesson = next((gains[i] for i, w in enumerate(LESSONS) if prev < w <= wk), [0, 0, 0])
            print(wk, "delta", diff, sum(diff), "lesson", lesson, sum(lesson), "other", minus(diff, lesson))
            prev = wk
        if 17 in values:
            total = sum(values[17])
            direct_total = sum(map(sum, gains))
            residual = total - sum(values[0]) - 550 - 240 - direct_total
            print("opening + classes + midterm + lessons + other =", sum(values[0]), 550, 240, direct_total,
                  residual, "=", total, "after final", sum(values[18]))


if __name__ == "__main__":
    main()
