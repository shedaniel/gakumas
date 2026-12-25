"""Build the archived formation input or check and summarize Rust early-shop triplets."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import mean, stdev

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_pair import ROOT, observed_setup
from agitato_rerolls import interval


def setup():
    data = Path(os.environ.get("GK_DATA", ROOT / "data"))
    run, = (data / "produce/runs").glob("20261212-085909-*Agitato*.json")
    grants = []
    for row in json.loads(run.read_text())["guard_audit"][7:10]:
        label, name, repeat, *_ = row["screen_summary"].split(" | ")
        assert label == "メモリー効果" and name == repeat
        grants.append(name)
    assert len(grants) == 3
    return dict(observed_setup(), grants=grants)


def check(row):
    control, cheap, priced = row
    assert [r["trial"]["policy"] for r in row] == ["Current", "Cheapest", "Forecast"]
    base = control["run"]
    week = control["trial"]["week"]
    for report in row:
        run, trial = report["run"], report["trial"]
        assert run["seed"] == base["seed"]
        assert all(trial[k] == control["trial"][k] for k in ("week", "cards", "rare", "points"))
        assert run["trace"][:week-1 if week else None] == base["trace"][:week-1 if week else None]
        assert run["failed_week"] in (None, 10, 18)
        if report["final_rare"] is not None:
            assert run["trace"][16]["action"] in ("相談", "特別指導")
            assert run["exams"][-1]["kind"] == "final"
        for a, b in zip(base["exams"], run["exams"]):
            assert a["kind"] == b["kind"]
            for x, y in zip(a["rivals"], b["rivals"], strict=True):
                assert abs(x / a["rival_mult"] - y / b["rival_mult"]) <= 1
        if isinstance(trial["chosen"], dict):
            buy = trial["chosen"]["Buy"]
            assert buy["card"] in trial["cards"] and 0 < buy["price"] <= trial["points"]
            assert run["trace"][week-1]["detail"] == f'buy_card:{buy["card"]}(-{buy["price"]}P)'
    assert len({r["reward"] for r in row if r["final_rare"] is not None}) <= 1
    quotes = priced["trial"]["quotes"]
    if not week:
        assert not quotes
        return
    assert priced["trial"]["chosen"] in [q["plan"] for q in quotes]
    assert cheap["trial"]["chosen"] == (quotes[2]["plan"] if len(quotes) > 2 else "Current")
    for quote in quotes:
        scenarios = quote["outcomes"]
        assert [o["threshold"] for o in scenarios] == [None, 21, 21, 21]
        assert len({o["item"] for o in scenarios}) == 4
        assert [o["item"] for o in scenarios] == [o["item"] for o in quotes[0]["outcomes"]]
    for other in (control, cheap):
        if other["trial"]["chosen"] == priced["trial"]["chosen"]:
            assert other["run"] == priced["run"]


def compact(report):
    run, trial = report["run"], report["trial"]
    w17 = next((w for w in run["trace"] if w["week"] == 17), None)
    return dict(seed=run["seed"], policy=trial["policy"], week=trial["week"],
                choice=trial["chosen"], reward=report["reward"], rare=report["final_rare"],
                activated=report["threshold"] is not None and report["final_rare"] >= report["threshold"],
                w17=w17["action"] if w17 else None, remaining=run["final_p_points"],
                evaluation=run["eval_score"], passed=run["failed_week"] is None,
                score=run["final_score"], seconds=round(report["seconds"], 2))


def summarize(rows):
    result = {}
    for group in zip(*rows, strict=True):
        n = len(group)
        arm = group[0]["policy"]
        summary = dict(starts=n, choices=dict(Counter(
            "Buy" if isinstance(r["choice"], dict) else r["choice"] for r in group)),
            passed=sum(r["passed"] for r in group), activated=sum(r["activated"] for r in group),
            one_short=sum(r["rare"] == 20 and bool(r["reward"]) for r in group),
            w17=dict(Counter(r["w17"] for r in group)), worst=min(r["evaluation"] for r in group))
        for name in ("evaluation", "score", "remaining", "seconds"):
            summary[name] = round(mean(r[name] for r in group), 2)
        for label, target in (("SS+", 18000), ("SSS+", 23000)):
            k = sum(r["passed"] and r["evaluation"] >= target for r in group)
            summary[label] = [k, interval(k, n)]
        result[arm] = summary
    for i in (0, 1):
        pairs = [(row[2], row[i]) for row in rows]
        diffs = {}
        for name, value in (
            ("SS+ pp", lambda r: 100 * (r["passed"] and r["evaluation"] >= 18000)),
            ("SSS+ pp", lambda r: 100 * (r["passed"] and r["evaluation"] >= 23000)),
            ("evaluation", lambda r: r["evaluation"]), ("score", lambda r: r["score"]),
            ("seconds", lambda r: r["seconds"]),
        ):
            ds = [value(a) - value(b) for a, b in pairs]
            diffs[name] = dict(delta=round(mean(ds), 2), wins=sum(d > 0 for d in ds),
                               losses=sum(d < 0 for d in ds),
                               se=round(stdev(ds) / len(ds)**0.5, 2) if len(ds) > 1 else None)
        result["Forecast vs " + pairs[0][1]["policy"]] = diffs
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true")
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args()
    if args.setup:
        print(json.dumps(setup(), ensure_ascii=False))
        return
    rows = []
    for file in args.files:
        for line in file.read_text().splitlines():
            records = json.loads(line)
            if "run" in records[0]:
                check(records)
                records = list(map(compact, records))
            assert [r["policy"] for r in records] == ["Current", "Cheapest", "Forecast"]
            assert len({r["seed"] for r in records}) == 1
            rows.append(records)
    assert rows and len({r[0]["seed"] for r in rows}) == len(rows)
    if args.compact:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
    else:
        print(json.dumps(summarize(rows), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
