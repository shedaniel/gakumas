"""Replay bounded, paired offer screening on the W15 and W16 final-deck swaps."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
PAGES = np.array([[0, 1, 2], [0, 3, 4]])
REPS = 5000
REFERENCE = 8192


def compile_driver(exe, test=False):
    deps = ROOT / "target/release/deps"
    cmd = ["rustc", "--edition=2021", "-C", "codegen-units=1", "-L", f"dependency={deps}"]
    if test:
        cmd.append("--test")
    for lib in ("gk_produce", "gk_exam", "serde_json"):
        path, = deps.glob(f"lib{lib}-*.rlib")
        cmd.extend(["--extern", f"{lib}={path}"])
    subprocess.run([*cmd, Path(__file__).with_suffix(".rs"), "-o", exe], check=True)


def invoke(exe, args, payload):
    return json.loads(subprocess.check_output([exe, *map(str, args)], input=json.dumps(payload),
                                              text=True, cwd=ROOT))


def validate(quick, search):
    count = quick["blocks"] * 256 + REFERENCE
    pairs = search["pairs"]
    if (quick["blocks"] < 2 or pairs < 2 or quick["pages"] != search["pages"]
            or np.shape(quick["pages"]) != (2, 3) or np.shape(quick["scores"]) != (5, count)
            or np.shape([r["race"] for r in search["rows"][2:]]) != (5, pairs)):
        raise ValueError("Expected matching W15/W16 pages, five complete decks and at least two blocks and pairs")
    a, b = quick["seed"], search["seed"]
    if a < b + pairs and b < a + count:
        raise ValueError("Quick and searched seeds overlap")


def bootstrap(rows, rng):
    """First row is the estimate, subsequent rows resample paired seeds or blocks."""
    result = np.empty((REPS + 1, *rows.shape[1:]))
    result[0] = rows.mean(axis=0)
    for start in range(1, len(result), 64):
        batch = result[start:start + 64]
        indices = rng.integers(len(rows), size=(len(batch), len(rows)))
        batch[:] = rows[indices].mean(axis=1)
    return result


def best_share(values):
    ties = values == values.max(axis=-1, keepdims=True)
    return ties / ties.sum(axis=-1, keepdims=True)


def interval(column):
    low, high = np.percentile(column[1:], [2.5, 97.5])
    return f"{column[0]:.3f} [{low:.3f}, {high:.3f}]"


def summarize(exe, quick, search, timing):
    np.set_printoptions(suppress=True, linewidth=120)
    rng = np.random.default_rng(132)
    scores = np.asarray(quick["scores"])
    race = np.array([r["race"] for r in search["rows"][2:]])
    data = invoke(exe, ["replay"], [scores[:, :-REFERENCE].tolist(), race.tolist()])
    if timing:
        from agitato_offer_check import inputs
        uniform = data["long"]["uniform"][0][0][2]
        measured = invoke(exe, [quick["seed"], timing, uniform], inputs())
        for arm, (seconds, rows) in measured.items():
            if rows != [page[:timing] for page in data["long"][arm]]:
                raise ValueError(f"Incremental and cached decisions differ for {arm}")
            print(arm, "measured ms/page", round(1000 * seconds / (2 * timing), 2))
    grades, ranks = np.asarray(data["grades"]).transpose(2, 0, 1)
    metrics = ["SS+ %", "grade", "raw", "pass %"]
    outcomes = np.stack([100 * (grades >= 18000), grades, race, 100 * (ranks <= 3)], axis=-1)
    # Resample all five decks together, preserving both shared seeds and the common baseline.
    searched = bootstrap(outcomes.transpose(1, 0, 2), rng)[:, PAGES]
    reference = bootstrap(scores[:, -REFERENCE:].T, rng)[:, PAGES]
    ref_best = best_share(reference)
    print("Quick seed", quick["seed"], "per deck", scores.shape[1], "reference", REFERENCE,
          "ms/deck-deal", round(1000 * quick["seconds"] / scores.size, 3))
    print("Search seed", search["seed"], "per deck", search["pairs"])
    for i, page in enumerate(quick["pages"]):
        print(f"W{15+i}", page, "quick means", reference[0, i].round(1),
              "SS+ counts", (grades[PAGES[i]] >= 18000).sum(axis=1))
        for name, values in [("quick", reference), ("SS+ %", searched[..., 0]),
                             ("raw", searched[..., 2])]:
            cols = values[:, i]
            print(name, "best shares %", (100 * best_share(cols[1:]).mean(axis=0)).round(2),
                  "means", cols[0].round(2))
            for a, b in ((1, 0), (2, 0), (2, 1)):
                print(" ", page[a], "minus", page[b], interval(cols[:, a] - cols[:, b]))

    for label in ("short", "long"):
        arms = data[label]
        names = ["old", "adaptive", "uniform", "cap"]
        choices, costs, depths, last = np.asarray([arms[name] for name in names]).transpose(3, 2, 0, 1)
        n = len(choices)
        print(label, "blocks per page", n)
        # Cross the decision frequencies with independent deal outcomes. The
        # Cartesian product does not give n * pairs independent observations.
        probs = bootstrap(np.eye(3)[choices], rng)
        repeat = 100 * ((probs**2).sum(axis=-1) * n - 1) / (n - 1)
        match = 100 * (probs * ref_best[:, None]).sum(axis=-1)
        value = (probs[..., None] * searched[:, None]).sum(axis=3)
        results = np.concatenate([repeat[..., None], match[..., None], value], axis=-1)
        pooled = results.mean(axis=2)
        print("metrics", ["repeat %", "reference %", *metrics])
        for j, name in enumerate(names):
            depth, count = np.unique(depths[:, j], return_counts=True)
            print(name, "deals/page", round(costs[:, j].mean(), 2),
                  "max", costs[:, j].max(), "stops", dict(zip(depth.tolist(), count.tolist())))
            for i in range(2):
                print(f"  W{15+i}", "picks", (probs[0, j, i] * n).round().astype(int),
                      "reference leader last", int((last[:, j, i] == reference[0, i].argmax()).sum()),
                      "metrics", results[0, j, i].round(3))
            print("  average", pooled[0, j].round(3))
        for a, b in [("adaptive", "old"), ("adaptive", "uniform"), ("uniform", "old"),
                     ("adaptive", "cap")]:
            diff = pooled[:, names.index(a)] - pooled[:, names.index(b)]
            print(a, "minus", b, *map(interval, diff.T))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true")
    mode.add_argument("--save", type=Path, help="generate quick deals into a new file")
    mode.add_argument("--read", type=Path, help="analyze previously saved quick deals")
    parser.add_argument("--search", type=Path, help="held-out agitato_offer_check.py --save file")
    parser.add_argument("--seed", type=int, default=13200000)
    parser.add_argument("--blocks", type=int, default=512)
    parser.add_argument("--timing", type=int, default=0, help="rerun N long blocks incrementally per page")
    args = parser.parse_args()
    if args.timing < 0 or (args.timing and not args.read):
        parser.error("Use --timing with --read and a nonnegative count")
    if bool(args.read) != bool(args.search):
        parser.error("Use --read and --search together")
    if args.blocks < 2 or not 0 <= args.seed <= 2**64 - args.blocks * 256 - REFERENCE:
        parser.error("Need at least two blocks and a valid seed range")
    if args.save and args.save.exists():
        parser.error("Choose a new path for --save")
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "adaptive"
        compile_driver(exe, args.test)
        if args.test:
            subprocess.run([exe, "--test-threads=1"], check=True)
        elif args.save:
            from agitato_offer_check import inputs
            quick = invoke(exe, [args.seed, args.blocks], inputs())
            with args.save.open("x") as out:
                json.dump(quick, out, ensure_ascii=False)
        else:
            quick, search = (json.loads(path.read_text()) for path in (args.read, args.search))
            validate(quick, search)
            if args.timing > quick["blocks"]:
                parser.error("Timing count exceeds saved blocks")
            summarize(exe, quick, search, args.timing)


if __name__ == "__main__":
    main()
