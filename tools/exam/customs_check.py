#!/usr/bin/env python3
"""Cross-check the master customisation extract against gakumas-tools' customisation table.

    GK_DATA=… server/.venv/bin/python -I tools/exam/customs_check.py CUSTOMIZATIONS_CSV

CUSTOMIZATIONS_CSV is gakumas-tools' packages/gakumas-data/csv/customizations.csv (github.com/surisuririsu/
gakumas-tools), downloaded by hand outside the repo; it is read as data, never run. Each option of
<data dir>/master/customs.json (tools/exam/masterdata.py) is looked up by its label (the game's own
「好印象+」, 「持続効果+」 …, which both use), its point cost per level and, for a number option, the value each
level adds (gakumas-tools writes % options as fractions: 好印象分パラメータ+ 1150 ‰ = 1.15). Prints how many
options agree, then each master option no row matches. A number option's levels are cumulative in neither: level 2
of 好印象+ (1, 4) means +4, not +5.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from pathlib import Path


def rows(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            vals = [float(x) for x in re.findall(r"\+=\s*(-?[\d.]+)", (r.get("effects") or "") + (r.get("actions") or ""))]
            out.append({"name": r["name"].replace("\\n", ""), "price": [int(x) for x in r["price"].split(",") if x],
                        "values": vals, "alias": r["alias"]})
    return out


def check(customs: dict, table: list[dict]) -> tuple[int, int, list[str]]:
    ok = total = 0
    misses = []
    seen = set()
    for card, e in customs.items():
        for o in e.get("options") or []:
            sig = json.dumps([o["label"], o["points"], o["grow"]], ensure_ascii=False)
            if sig in seen:
                continue
            seen.add(sig)
            total += 1
            single = all(len(g) == 1 for g in o["grow"])
            vals = [g[0][1] for g in o["grow"]] if single else []
            scale = 1000 if "分パラメータ" in o["label"] else 1
            cands = [r for r in table if r["name"] == o["label"] and r["price"] == o["points"]]
            hit = any(not r["values"] or not vals or not any(vals) or
                      [round(v / scale, 3) for v in vals] == [round(v, 3) for v in r["values"]][:len(vals)]
                      for r in cands)
            if hit:
                ok += 1
            else:
                misses.append(f"{card}: {o['label']} points {o['points']} values {vals}"
                              + (f" (gakumas-tools: {[(r['alias'], r['values']) for r in cands]})" if cands else ""))
    return ok, total, misses


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    data = Path(os.environ.get("GK_DATA") or Path(__file__).resolve().parents[2] / "data")
    customs = json.loads((data / "master" / "customs.json").read_text())
    ok, total, misses = check(customs, rows(Path(sys.argv[1])))
    print(f"{ok}/{total} distinct master options match a gakumas-tools row (label, points, values)")
    for m in misses:
        print("  ", m)


if __name__ == "__main__":
    main()
