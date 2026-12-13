"""Compare one fixed challenger against the archived slot 20 starts. No policy search."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

from agitato_validation import (
    DATA, check_design, compact, digest, inputs, invoke, paired, publish, read_trials, require, summary,
)

ARM = "dance_early"
BASELINE = Path(__file__).with_name("agitato_validation_baseline.jsonl")
ARCHIVE = Path(__file__).with_name("agitato_formation_confirmation.jsonl")


def check_inventory():
    # The dated memory indices are only stable in this specific snapshot.
    for name, sha in (
        ("supports", "0f45f9b583627b097021a936cd412e0f39cdb74aba69334d20312a218958d69a"),
        ("memories", "4aa5a15e0009f07567a3531fad5f5d407c4f2872893b21d96016c83542acdec4"),
    ):
        require(digest(DATA / "inventory" / f"{name}.json") == sha, f"changed inventory {name}")


def compare_trials(control, trial):
    # A failed midterm has no final. Check every exam reached in both arms.
    for x, y in zip(control["run"]["exams"], trial["run"]["exams"]):
        require(x["kind"] == y["kind"] and all(
            abs(u / x["rival_mult"] - v / y["rival_mult"]) <= 1
            for u, v in zip(x["rivals"], y["rivals"], strict=True)), "unmatched rivals")


def check_config(design, candidate):
    check_design(design)
    require(design["phase"] == "baseline", "expected archived baseline")
    cfg = design["config"]
    require(candidate["seeds"] == design["seeds"], "different schedule")
    hashes = candidate["hashes"]
    require({**design["hashes"], "executable": hashes["executable"]} == hashes, "input drift")
    alt = candidate["config"]
    require({**cfg, "support": alt["support"]} == alt, "unexpected config changes")
    s = alt["support"]
    expected = cfg["support"]["battle_upgrades"].copy()
    expected[4] = {"source": "support:s_card-3-0017", "permil": 67, "stat": 1}
    require(s["battle_upgrades"] == expected, "wrong support swap or rental")
    require(s["memory_cards"] == ["存在感+", "シュプレヒコール+"] and
            s["memory_cards_after_midterm"] == ["国民的アイドル+", "至高のエンタメ+"],
            "wrong grant timing")
    require(s["initial_stats"] == {"vo": 155, "da": 142, "vi": 251} and
            s["initial_p_points"] == 110 and s["bonus_max_stamina"] == 8 and
            s["para_bonus_pct"] == {"vo": 4, "da": 11.5, "vi": 0}, "wrong opening")


def execute(binary, baseline, folder):
    check_inventory()
    start = time.monotonic()
    design, _, reports = read_trials(baseline)
    cfg = invoke(binary, "current", "config")
    require(cfg == design["config"], "baseline config mismatch")
    seeds = design["seeds"]
    manifest = dict(config=invoke(binary, ARM, "config"), hashes=inputs(binary),
                    control=design["hashes"]["executable"], seeds=seeds)
    check_config(design, manifest)
    if folder.exists():
        require(json.loads((folder / "design.json").read_text()) == manifest, "changed design")
    else:
        folder.mkdir(parents=True)
        publish(folder / "design.json", manifest)

    def check(seed):
        original = reports[seed]
        rerun = invoke(binary, "current", seed)
        for key in ("run", "trial", "reward", "final_rare", "threshold"):
            require(original[key] == rerun[key], f"control mismatch at {seed} in {key}")

    def trial(seed):
        path = folder / f"trial-{seed}.json"
        report = json.loads(path.read_text()) if path.exists() else invoke(binary, ARM, seed)
        compact(report, "Current", seed)
        compare_trials(reports[seed], report)
        if not path.exists():
            publish(path, report)

    with ThreadPoolExecutor(4) as workers:
        list(workers.map(check, seeds[::64]))
        print("Control checks passed", flush=True)
        for i, _ in enumerate(workers.map(trial, seeds), 1):
            if i % 32 == 0:
                print(f"{i}/512 in {time.monotonic()-start:.1f}s", flush=True)
    check_inventory()
    require(inputs(binary) == manifest["hashes"], "changed inputs")


def summarize(control, other):
    changes = paired(control, other)
    # Timing uses different CPU loads and the challenger has already been selected.
    del changes["seconds"]
    for entry in changes.values():
        delta, width = entry["delta"], 1.96 * entry["se"]
        entry["approx95"] = [round(delta - width, 2), round(delta + width, 2)] if width else None
    return {"current": summary(control), ARM: summary(other), "paired": changes}


def load_baseline():
    with BASELINE.open() as f:
        header = json.loads(next(f))
        require(header["arms"] == ["Current"], "unexpected control arms")
        design = header["control"]
        rows = [json.loads(line)[0] for line in f]
    require([r["seed"] for r in rows] == design["seeds"], "incomplete control archive")
    return design, rows


def audit(baseline, folder, export=None):
    check_inventory()
    design, rows, reports = read_trials(baseline)
    manifest = json.loads((folder / "design.json").read_text())
    require(manifest["control"] == design["hashes"]["executable"], "control binary changed")
    check_config(design, manifest)
    require(len(list(folder.glob("trial-*.json"))) == len(rows), "incomplete or extra trials")
    other = []
    for seed in design["seeds"]:
        report = json.loads((folder / f"trial-{seed}.json").read_text())
        other.append(compact(report, "Current", seed))
        compare_trials(reports[seed], report)
    output = summarize(rows, other)
    if export:
        archived, old = load_baseline()
        require(design == archived and rows == old, "only export against the original controls")
        with export.open("x") as f:
            for obj in [dict(baseline=digest(BASELINE), candidate=manifest), *other]:
                print(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), file=f)
        require(replay(export) == output, "archive round trip failed")
    return output


def replay(path):
    design, control = load_baseline()
    with path.open() as f:
        header = json.loads(next(f))
        require(header["baseline"] == digest(BASELINE), "wrong baseline archive")
        require(header["candidate"]["control"] == design["hashes"]["executable"], "changed controls")
        check_config(design, header["candidate"])
        other = [json.loads(line) for line in f]
    require(all(row["failed_week"] in (None, 10, 18) for row in other), "invalid termination")
    return summarize(control, other)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    cmds = ap.add_subparsers(required=True, dest="action")
    for name in ("run", "audit"):
        cmd = cmds.add_parser(name)
        if name == "run":
            cmd.add_argument("binary", type=Path)
        else:
            cmd.add_argument("--export", type=Path)
        cmd.add_argument("baseline", type=Path)
        cmd.add_argument("folder", type=Path)
    cmds.add_parser("replay").add_argument("archive", nargs="?", type=Path, default=ARCHIVE)
    args = ap.parse_args()
    if args.action == "run":
        execute(args.binary.resolve(), args.baseline, args.folder)
    elif args.action == "audit":
        print(json.dumps(audit(args.baseline, args.folder, args.export), indent=2))
    else:
        print(json.dumps(replay(args.archive), indent=2))
