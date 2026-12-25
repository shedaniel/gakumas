"""Run two archived Dance starts and two fresh starts with only deck planning changed."""
import hashlib
import json
from pathlib import Path
import sys

from agitato_dance_validation import baseline, freeze, settings
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from agitato_formation_confirmation import check_inventory, compare_trials
from agitato_validation import compact, invoke, require


def smoke(binary):
    check_inventory()
    arms = ("Control", "Deck")
    for arm in arms:
        require(invoke(binary, arm, "config") == settings(arm), f"unexpected {arm} setup")
    archive = baseline()["seeds"]
    fresh = [int.from_bytes(hashlib.sha256(f"agitato-deck-smoke-v1/{i}".encode()).digest()[:8], "big")
             for i in range(2)]
    require(set(fresh).isdisjoint(archive + sum(freeze().values(), [])), "overlapping smoke draws")
    for seed in archive[:2] + fresh:
        reports = [invoke(binary, arm, seed, timeout=300) for arm in arms]
        compare_trials(*reports)
        a, b = (r["run"] for r in reports)
        require(a["trace"][:6] == b["trace"][:6], "changed campaign before first eligible page")
        row = {arm: compact(r, "Current", seed) for arm, r in zip(arms, reports, strict=True)}
        keys = ("deck_decisions", "deck_overrides", "deck_failures")
        require(not any(k in a for k in keys), "unexpected planner activity in control")
        counts = {k: b.get(k, 0) for k in keys}
        require(counts["deck_decisions"] > 0 and counts["deck_failures"] == 0, "missing or failed pass")
        require(counts["deck_overrides"] <= counts["deck_decisions"], "invalid override count")
        row.update(counts)
        row["archived"] = seed in archive
        row["changed_picks"] = ([c for c in a["acquisitions"] if c["source"] == "pick"] !=
                                [c for c in b["acquisitions"] if c["source"] == "pick"])
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve())
