"""Cross-check Agitato candidate memory effects and versioned Legend first-place rewards."""
from __future__ import annotations

import argparse
from collections import Counter
from itertools import product
import json
import re
from urllib.request import urlopen

from agitato_supports import DATA, audit, segment

KINDS = ("Vocal", "Dance", "Visual")
PINS = [
    ("January", "bcdae0d63f5e446e077fff91558f6bbf47dba2bb"),
    ("April 29", "1ec4c4dd2f9e9f3d46ddfe12a73c7ad7456ed624"),
    ("May 16", "f0dac51bd2b88a5ba51dee79402024323c59cd4a"),
]


def historical_awards():
    for date, pin in PINS:
        url = f"https://raw.githubusercontent.com/vertesan/gakumasu-diff/{pin}/ProduceStepEventDetail.yaml"
        with urlopen(url, timeout=30) as source:
            rows = source.read().decode().splitlines()
        key = "- id: event-detail-002-p_story-001-after-audition-final-normal-01"
        pos = rows.index(key)
        values = {}
        for row in rows[pos+1:]:
            if row.startswith("- id:"):
                break
            m = re.fullmatch(r"  - p_effect-(vocal|dance|visual)_addition-(\d+)_\2", row)
            if m:
                values[m[1]] = int(m[2])
        if len(values) != 3:
            raise ValueError(f"Missing first-place rewards in {pin}")
        total = 5373 + sum(values.values())
        print(date, pin, pos+1, values, "Mao ending stats", total,
              "evaluation with 95,521 midterm", total*21//10 + 2565 + 7426 + 1700)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--awards", action="store_true", help="read three dated public master files from GitHub")
    args = parser.parse_args()
    if args.awards:
        historical_awards()
    evidence = audit()
    setup = segment("082537")["guard_audit"]
    later = segment("085909")["guard_audit"]
    assert "80 18.0%" in setup[0]["screen_summary"] and "152 27.5%" in setup[0]["screen_summary"]
    assert "271 六18.0%" in setup[0]["screen_summary"]
    effects = [setup[19], *later[7:10]]
    wanted = []
    for row in effects:
        assert "メモリー効果" in row["screen_summary"]
        wanted.append(row["screen_summary"].split("メモリー効果 | ", 1)[1].split(" | ")[0])
    inventory = json.loads((DATA / "inventory/memories.json").read_text())
    abilities = {x["id"]: x for x in json.loads((DATA / "master/memories.json").read_text())["abilities"]}
    print("Owned snapshot", inventory["scraped_at"], "complete flag", inventory["complete"])
    print("Idol + support rates (permil)", evidence["growth_permil"],
          "setup reads", [180, 275, 180], "later hypothesis", [180, 289, 180])
    candidates = []
    for name in wanted:
        matches = [m for m in inventory["memories"] if m["plan"] == "センス"
                   and any(c.get("produce") and c.get("name") == name for c in m["cards"])]
        candidates.append(matches)
        print(name, [m["idx"] for m in matches])
    combined = 0
    for group in product(*candidates):
        if len(set(m["idx"] for m in group)) != 4:
            continue
        additions = Counter()
        for m in group:
            for a in m["abilities"]:
                ability = abilities[a["id"]]
                if not ability["trigger"].startswith("produce_start"):
                    continue
                if ability["produce_group_ids"] and "produce_group-001" not in ability["produce_group_ids"]:
                    continue
                effect = ability["effect"]
                additions[effect["type"]] += effect["min"]
        stats = [additions[k+"Addition"] for k in KINDS]
        rates = [additions[k+"GrowthRateAddition"] for k in KINDS]
        print("Possible indices", [m["idx"] for m in group], "initial", stats, "growth (permil)", rates)
        combined += int(stats == [60, 30, 50] and rates == [0, 14, 0])
    print("Both simple differences matched", combined, "No ownership match proves actual equipment.")


if __name__ == "__main__":
    main()
