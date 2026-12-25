"""Offline W15 and W16 card screening check on the December 12 Agitato final."""
import argparse
import json
import math
from pathlib import Path
from statistics import mean, stdev
import subprocess
import tempfile

from agitato_activation import capture
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT


def inputs():
    spec = dict(capture(), exam_kind="final", plan="センス")
    path, = (DATA / "produce/runs").glob("20261212-092213-*Agitato*.json")
    history = json.loads(path.read_text())["history"]
    pages = []
    for step in (69, 95):
        rec = next(r["recommendation"] for r in history if r["step"] == step)
        page = [row["candidate"] for row in rec["ranked"]]
        assert rec["action"] == "select_card" and rec["pick"] == page[0]
        pages.append(page)
    assert pages == [["準備運動", "天真爛漫", "飛躍+"], ["バズワード", "大声援", "静かな意志"]]
    pages[0][0] = "準備運動+"  # final form. No hypothetical upgrade to an alternative.
    return spec, pages


def simulate(spec, pages, seed, pairs):
    deps = ROOT / "target/release/deps"
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "offer-check"
        cmd = ["rustc", "--edition=2021", "-C", "codegen-units=1", "-L", f"dependency={deps}"]
        for lib in ("gk_produce", "gk_exam", "serde_json"):
            paths = list(deps.glob(f"lib{lib}-*.rlib"))
            if len(paths) != 1:
                raise RuntimeError(f"Expected one {lib} release library in {deps}. See docs/setup.md")
            path, = paths
            cmd.extend(["--extern", f"{lib}={path}"])
        subprocess.run([*cmd, Path(__file__).with_suffix(".rs"), "-o", exe], check=True, timeout=60)
        result = subprocess.run([exe, str(seed), str(pairs)], input=json.dumps([spec, pages]),
                                text=True, cwd=ROOT, check=True, stdout=subprocess.PIPE, timeout=600)
    return [json.loads(line) for line in result.stdout.splitlines()]


def difference(x, y):
    return [a - b for a, b in zip(x, y, strict=True)]


def interval(values):
    m = mean(values)
    margin = 1.96 * stdev(values) / math.sqrt(len(values))
    return tuple(round(v) for v in (m, m - margin, m + margin))


def summarize(seed, pairs, pages, rows):
    assert len(rows) == 7 and len(pages) == 2
    assert all(len(r["fast"]) == 2048 + pairs and len(r["race"]) == pairs for r in rows[2:])
    print(f"Matched seeds {seed}–{seed+pairs-1}, independent fast seeds {seed+pairs}–{seed+pairs+2047}")
    for week, page, ranking, i in zip((15, 16), pages, rows[:2], (3, 5), strict=True):
        decks = [rows[2], rows[i], rows[i + 1]]
        fast = [r["fast"][pairs:] for r in decks]
        matched = [r["fast"][:pairs] for r in decks]
        race = [r["race"] for r in decks]
        actual = {r["candidate"]: r["mean_score"] for r in ranking["ranking"]}
        assert actual == {name: mean(scores[:32]) for name, scores in zip(page, fast, strict=True)}
        print(f"W{week}", page, "first 32 picker means", actual)
        print("Default screen", {r["candidate"]: round(r["mean_score"]) for r in ranking["default"]})
        for label, sets in [("fast 2048", fast), ("fast matched", matched), ("race 128", race)]:
            print(label, [round(mean(s)) for s in sets], "SSS counts", [sum(v >= 387597 for v in s) for s in sets])
        for a, b in ((1, 0), (2, 0), (2, 1)):
            proxy = difference(matched[a], matched[b])
            searched = difference(race[a], race[b])
            print(page[a], "minus", page[b], "fast 2048", interval(difference(fast[a], fast[b])),
                  "fast matched", interval(proxy), "race", interval(searched),
                  "change in effect", interval(difference(searched, proxy)))
        for size in (32, 128):
            ranks, excluded = [], [0, 0, 0]
            for start in range(0, 2048, size):
                batch = [s[start:start + size] for s in fast]
                ranks.append(sorted(range(3), key=lambda j: mean(batch[j]), reverse=True))
                # Diagnostic only. Compare paired score gaps with the batch leader.
                for j in range(3):
                    gap = difference(batch[ranks[-1][0]], batch[j])
                    excluded[j] += mean(gap) > 2 * stdev(gap) / math.sqrt(size)
            print(size, "deals, wins", [sum(r[0] == j for r in ranks) for j in range(3)],
                  "outside top two", [sum(r[2] == j for r in ranks) for j in range(3)],
                  "more than two paired SE behind", excluded)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=12470000)
    p.add_argument("--pairs", type=int, default=96)
    files = p.add_mutually_exclusive_group()
    files.add_argument("--save", type=Path)
    files.add_argument("--read", type=Path, help="summarize saved scores without simulating")
    args = p.parse_args()
    if args.read:
        return summarize(**json.loads(args.read.read_text()))
    if args.pairs < 2 or args.seed < 0:
        p.error("Need at least two pairs and a nonnegative seed")
    if args.save and args.save.exists():
        p.error("Choose a new path for --save")
    spec, pages = inputs()
    rows = simulate(spec, pages, args.seed, args.pairs)
    if args.save:
        with args.save.open("x") as f:
            json.dump(dict(seed=args.seed, pairs=args.pairs, pages=pages, rows=rows), f, ensure_ascii=False)
    summarize(args.seed, args.pairs, pages, rows)


if __name__ == "__main__":
    main()
