"""Offline joint loadout screen and independent paired validation for Dance early."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
from itertools import product
import json
from pathlib import Path
from statistics import mean, stdev
import time

import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_formation_confirmation import ARCHIVE as REFERENCE, check_inventory, compare_trials
from agitato_validation import DATA, compact, digest, inputs, invoke, publish, rate, require

ARCHIVE = Path(__file__).with_suffix(".jsonl")
DANCE = Path(__file__).resolve().parents[2] / "agitato_dance_early.json"
ARMS = list(product(("s_card-3-0025", "s_card-2-0000", "s_card-3-0005"), (81, 46),
                    ("メイクアップミラー", "ポータブルスピーカー", "ビジュアルの教科書")))
SIZES = {"screen": 6, "holdout": 64}
# Full default Dance histories on every 64th old seed at 27b1a69, excluding timings.
CONTROL = "e634606c4b1bf20f8bf5c92cb51d88947525abe1b74d074f465311b2c7fb7f16"
CONFIGS = "9a8d3512c238112299b9a70d818aafbb5a6b3a25390765ed99a6c094238a3d0e"
PICKER = "785de82ff32557f2d85b087a6dd7214c19858fdbb3c805c78fd115ae3de10a47"


def schedule(phase):
    return [int.from_bytes(hashlib.sha256(f"agitato-joint-v1/{phase}/{i}".encode()).digest()[:8], "big")
            for i in range(SIZES[phase])]


def reference():
    with REFERENCE.open() as f:
        return json.loads(next(f))["candidate"]


def validate_inventory():
    check_inventory()
    picker = DATA / "inventory/challenge_items.json"
    require(digest(picker) == PICKER, "changed first-slot inventory")
    require({a[2] for a in ARMS} <= set(json.loads(picker.read_text())["items"]), "missing item")
    require(digest(DANCE) == "61927cb3c2a10319129870b7e22412edad9ed890bf5ea8d7feaa5c74ffa3ce09",
            "changed baseline report")
    base = json.loads(DANCE.read_text())
    master = json.loads((DATA / "master/supports.json").read_text())["supports"]
    owned = json.loads((DATA / "inventory/supports.json").read_text())["supports"]
    memories = json.loads((DATA / "inventory/memories.json").read_text())["memories"]
    cards = json.loads((DATA / "master/cards.json").read_text())
    for sid in {a[0] for a in ARMS} | {s["id"] for s in base["supports"]} | {"s_card-3-0122"}:
        m, = (s for s in master if s["id"] == sid)
        if sid == "s_card-3-0122":
            s = base["rental_support"]
        else:
            s, = (v for v in owned if v["id"] == sid)
            require(s["plan"] == m["plan"], "plan mismatch")
        require(m["plan"] in ("センス", "フリー") and m["name"] == s["name"]
                and 1 <= s["level"] <= m["level_caps"][s["limit_break"]], "illegal support")
    for idx, name, phase in [(174, "存在感+", "ProduceStart"), (172, "シュプレヒコール+", "ProduceStart"),
                            (4, "国民的アイドル+", "EndAuditionMid"), (81, "至高のエンタメ+", "EndAuditionMid"),
                            (46, "魅惑のパフォーマンス+", "EndAuditionMid")]:
        matches = [v for v in memories if v["plan"] == "センス" and v["phase"] == phase
                   and any(c.get("produce") and c["name"] == name for c in v["cards"])]
        require([v["idx"] for v in matches] == [idx], "ambiguous memory")
        c, = (c for c in matches[0]["cards"] if c.get("produce"))
        m, = (m for m in cards if m["id"] == c["id"] and m["name"] == name)
        require(c["upgraded"] and not c["custom"] and m["plan"] == "センス" and
                m["unlock_plv"] <= 60 and "unique" in m["flags"], "illegal memory grant")


def check_configs(configs):
    base = reference()["config"]
    base["week_params"].update(consult_threshold=180, stamina_floor_ratio=0.32)
    require(configs[0] == base, "unexpected Dance early settings")
    for (support, idx, item), cfg in zip(ARMS, configs, strict=True):
        s, ch = cfg["support"], cfg["challenge"]
        require(cfg == dict(base, support=s, challenge=ch), "policy drift")
        ids = [v["source"] for v in base["support"]["battle_upgrades"]]
        ids[2] = "support:" + support
        require([v["source"] for v in s["battle_upgrades"]] == ids and len(set(ids)) == 6,
                "wrong support substitution")
        require(s["memory_cards"] == ["存在感+", "シュプレヒコール+"] and
                s["memory_cards_after_midterm"] == ["国民的アイドル+", fourth(idx)], "wrong memory grants")
        require(ch["items"] == [item, "はつぼし手鏡（紫）", "初星名刺ケース（橙）"] and
                ch["lesson_limit_up"] == (80 if "教科書" in item else 90), "wrong Challenge")


def fourth(idx):
    return {81: "至高のエンタメ+", 46: "魅惑のパフォーマンス+"}[idx]


def checked_row(report, seed, arm):
    row = compact(report, "Current", seed)
    run = report["run"]
    grants = [(a["week"], a["card"] + ("+" if a["upgraded"] else ""))
              for a in run["acquisitions"] if a["source"] == "memory"]
    start = [(0, "存在感+"), (0, "シュプレヒコール+")]
    late = ["国民的アイドル+", fourth(ARMS[arm][1])]
    # An existing upgraded unique copy consumes the slot without another acquisition.
    mid = run["exams"][0]["deck"]
    expected = [] if row["failed_week"] == 10 else [(10, name) for name in late if name not in mid]
    require(grants == start + expected, f"unexpected memory acquisition {seed} {grants} {expected}")
    unique = [name.rstrip("+") for _, name in start] + [name.rstrip("+") for name in late]
    for exam in run["exams"]:
        names = [n.rstrip("+") for n in exam["deck"]]
        require(all(names.count(name) <= 1 for name in unique),
                "duplicate unique grant")
    return [row["evaluation"], row["failed_week"], len(expected)]


def winner(rows):
    # One primary selection criterion. First in design order wins exact ties.
    return max(range(1, len(ARMS)), key=lambda i: sum(row["outcomes"][i][0] for row in rows))


def execute(binary, folder):
    validate_inventory()
    hashes = inputs(binary)
    prior = reference()
    require(hashes == dict(prior["hashes"], executable=hashes["executable"]), "changed model/master/rules")
    configs = [invoke(binary, json.dumps(arm), "config") for arm in ARMS]
    check_configs(configs)
    design = dict(arms=list(map(list, ARMS)), control=CONTROL, hashes=hashes, picker=PICKER,
                  configs_sha=hashlib.sha256(json.dumps(configs, sort_keys=True).encode()).hexdigest())
    require(design["configs_sha"] == CONFIGS, "loadout or policy changed")
    if folder.exists():
        require(json.loads((folder / "design.json").read_text()) == design, "cannot resume changed inputs")
    else:
        folder.mkdir(parents=True)
        publish(folder / "design.json", design)

    def trial(job):
        seed, i = job
        path = folder / f"{seed}-{i}.json"
        if path.exists():
            return json.loads(path.read_text())
        report = invoke(binary, json.dumps(ARMS[i]), seed)
        checked_row(report, seed, i)
        publish(path, report)
        return report

    rows = []
    grants = Counter()
    start = time.monotonic()
    with ThreadPoolExecutor(2) as workers:
        controls = list(workers.map(trial, [(s, 0) for s in prior["seeds"][::64]]))
        for r in controls:
            del r["seconds"]
        require(hashlib.sha256(json.dumps(controls, sort_keys=True).encode()).hexdigest() == CONTROL,
                "control histories diverged")
        print("Verified eight control histories", flush=True)
        for phase in SIZES:
            arms = list(range(len(ARMS))) if phase == "screen" else [0, winner(rows)]
            print(phase, arms, flush=True)
            for seed in schedule(phase):
                reports = list(workers.map(trial, [(seed, i) for i in arms]))
                outcomes = []
                for i, report in zip(arms, reports, strict=True):
                    compare_trials(reports[0], report)
                    outcome = checked_row(report, seed, i)
                    outcomes.append(outcome)
                    if phase == "holdout" and outcome[1] != 10:
                        mid = report["run"]["exams"][0]["deck"]
                        for name in ("国民的アイドル+", fourth(ARMS[i][1])):
                            status = "held" if name in mid else "upgrade" if name[:-1] in mid else "new"
                            grants[i, name, status] += 1
                rows.append(dict(phase=phase, seed=seed, arms=arms, outcomes=outcomes))
                print(len(rows), round(time.monotonic()-start, 1), flush=True)
    for (arm, name, status), count in sorted(grants.items()):
        print(f"Holdout arm {arm} {name} {status} {count}")
    validate_inventory()
    require(inputs(binary) == hashes, "inputs changed")
    path = folder / ARCHIVE.name
    with path.open("x") as out:
        for row in [design, *rows]:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=out)
    return path


def metrics(outcome):
    score, failure, _ = outcome
    return {"evaluation": score, "pass": 100 * (failure is None),
            "SS+": 100 * (failure is None and score >= 18000)}


def summarize(group, pos):
    values = [metrics(r["outcomes"][pos]) for r in group]
    unchanged = sum(2 - r["outcomes"][pos][2] for r in group if r["outcomes"][pos][1] != 10)
    return dict(arm=group[0]["arms"][pos], unchanged_late_grants=unchanged,
                mean=round(mean(v["evaluation"] for v in values), 2),
                **{key: rate(sum(bool(v[key]) for v in values), len(values)) for key in ("pass", "SS+")})


def report(path):
    with path.open() as f:
        design = json.loads(next(f))
        rows = [json.loads(line) for line in f]
    require(design["arms"] == list(map(list, ARMS)) and design["control"] == CONTROL
            and design["picker"] == PICKER and design["configs_sha"] == CONFIGS, "changed design")
    hashes = design["hashes"]
    require(hashes == dict(reference()["hashes"], executable=hashes["executable"]), "changed model/master/rules")
    require([(r["phase"], r["seed"]) for r in rows] ==
            [(p, s) for p in SIZES for s in schedule(p)], "incomplete or reordered starts")
    screen, holdout = rows[:SIZES["screen"]], rows[SIZES["screen"]:]
    for group in (screen, holdout):
        arms = list(range(len(ARMS))) if group is screen else [0, winner(screen)]
        for row in group:
            require(row["arms"] == arms and len(row["outcomes"]) == len(arms), "wrong arms")
            for score, fail, granted in row["outcomes"]:
                require(type(score) is int and fail in (None, 10, 18)
                        and type(granted) is int and 0 <= granted <= (0 if fail == 10 else 2), "invalid outcome")
    paired = {}
    for key in ("evaluation", "pass", "SS+"):
        ds = [metrics(b)[key] - metrics(a)[key] for a, b in (r["outcomes"] for r in holdout)]
        delta = mean(ds)
        width = 1.96 * stdev(ds) / len(ds)**.5
        paired[key] = dict(delta=round(delta, 2), wins=sum(d > 0 for d in ds), losses=sum(d < 0 for d in ds),
                           approx95=[round(delta-width, 2), round(delta+width, 2)] if width else None)
    return dict(screen=[summarize(screen, i) for i in range(len(ARMS))],
                selected=ARMS[winner(screen)], holdout=[summarize(holdout, i) for i in range(2)], paired=paired)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    run = cmds.add_parser("run")
    run.add_argument("binary", type=Path)
    run.add_argument("folder", type=Path)
    cmds.add_parser("replay").add_argument("path", nargs="?", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    source = execute(args.binary.resolve(), args.folder) if args.action == "run" else args.path
    print(json.dumps(report(source), ensure_ascii=False, indent=2))
