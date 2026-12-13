"""Validate and summarize the archived matched Agitato formation study."""
import argparse
import json
import math
from pathlib import Path
from statistics import mean, stdev

ARCHIVE = Path(__file__).with_name("agitato_formations.jsonl")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_pairs(row, base):
    stage = row["stage"]
    label = row["arm"]
    n = len(row["evaluation"])
    require((row["seed_start"], n) == {"screen": (13711000, 8), "holdout": (13720000, 48)}[stage],
            f"wrong seed block for {label}")
    require(row["rental"] == "s_card-3-0122" and row["rental"] not in row["supports"],
            f"rental mismatch for {label}")
    require(len(set(row["supports"])) == len(row["supports"]) == 5 and
            len(set(row["memories"])) == len(row["memories"]) == 4, f"invalid slots for {label}")
    stats = row["stats"]
    scores = row["evaluation"]
    require(stats["runs"] == n and math.isclose(stats["mean"], mean(scores)), f"mean mismatch for {label}")
    for key in ("paired_eval", "paired_ss_plus"):
        # All archived threshold crossings also passed. The Rust replay checks that separately.
        def metric(value):
            return value if key == "paired_eval" else int(value >= 18000)

        paired = row[key]
        ds = [metric(a) - metric(b) for a, b in zip(scores, base["evaluation"], strict=True)]
        require(paired["runs"] == n and math.isclose(paired["mean"], mean(ds), abs_tol=1e-10)
                and math.isclose(paired["se"], stdev(ds) / math.sqrt(n), abs_tol=1e-10)
                and paired["wins"] == sum(d > 0 for d in ds)
                and paired["ties"] == ds.count(0) and paired["losses"] == sum(d < 0 for d in ds),
                f"{key} mismatch for {label}")


def report(rows):
    require(len(rows) == 11, "expected nine screening and two holdout arms")
    screen, holdout = rows[:9], rows[9:]
    require({r["stage"] for r in screen} == {"screen"} and
            {r["stage"] for r in holdout} == {"holdout"}, "mixed stages")
    require(len({r["arm"] for r in screen}) == 9 and screen[0]["arm"] == "current",
            "missing control or duplicate arm")
    winner = max(screen[1:], key=lambda r: sum(r["evaluation"]))
    for before, after in zip((screen[0], winner), holdout, strict=True):
        require(all(before[k] == after[k] for k in ("arm", "memories", "supports", "rental")),
                "unexpected holdout formation")
    for group in (screen, holdout):
        for row in group:
            check_pairs(row, group[0])
            values = row["evaluation"]
            n = len(values)
            ss = sum(x >= 18000 for x in values)
            stats = row["stats"]
            print(f'{row["stage"]:8} {row["arm"]:18} mean {mean(values):7.1f}'
                  f'  p10 {stats["p10"]:7.1f}  passed {round(stats["final_pass"]*n)}/{n}'
                  f'  SS+ {ss}/{n} ({ss/n:.1%})')
    for key, factor in (("paired_eval", 1), ("paired_ss_plus", 100)):
        d = holdout[1][key]
        delta, width = factor * d["mean"], factor * 1.96 * d["se"]
        print(f'{key} {delta:+.2f} [{delta-width:+.2f}, {delta+width:+.2f}]'
              f'  wins/ties/losses {d["wins"]}/{d["ties"]}/{d["losses"]}')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, default=ARCHIVE)
    report([json.loads(line) for line in parser.parse_args().archive.read_text().splitlines()])
