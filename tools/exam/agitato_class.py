"""Reconcile the two archival 「トリ」 menus with the pinned event variants. Offline with --raw-dir."""
import argparse
import json
import urllib.request
from pathlib import Path

import yaml

import masterdata


def rows(table, raw_dir, match):
    filename = table + ".yaml"
    if raw_dir:
        text = (raw_dir / filename).read_text()
    else:
        with urllib.request.urlopen(f"{masterdata.REPO}/{masterdata.read_pin()['commit']}/{filename}",
                                    timeout=120) as response:
            text = response.read().decode()
    # Filter top-level rows before parsing the large tables.
    for row in ("\n" + text).split("\n- id: ")[1:]:
        if match in row:
            yield yaml.load("- id: " + row, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path)
    args = parser.parse_args()
    data = masterdata.data_dir()
    cards = {c["name"]: c for c in json.loads((data / "master/cards.json").read_text())}
    story, = (r for r in rows("ProduceStory", args.raw_dir, "_kllj_school_") if r["title"] == "トリ")
    group, = (r for r in rows("ProduceStoryGroup", args.raw_dir, story["id"]) if r["produceStoryId"] == story["id"])
    variants = [r for r in rows("ProduceStepEventDetail", args.raw_dir, "school-001-produce_006-plan1-final")
                if r["produceStoryGroupId"] == group["id"]]
    suggestions = {r["id"]: r for r in rows("ProduceStepEventSuggestion", args.raw_dir, "produce_006-")}
    for sid, s in suggestions.items():
        assert s["produceCardId"] == (cards["眠気"]["id"] if "-change_" in sid else ""), sid
    print(story["id"], group["id"], [v["id"] for v in variants])
    labels = None
    for segment, step, offer, family, marker in (
        ("164107", 24, 29, "parameter_buff", "好調"),
        ("092213", 66, 69, "lesson_buff", "集中"),
    ):
        path, = (data / "produce/runs").glob(f"20261212-{segment}-*Agitato*.json")
        run = json.loads(path.read_text())
        history = {e["step"]: e for e in run["history"] if "step" in e}
        choice = history[step]
        menu = [r["target"] for r in choice["recommendation"]["ranked"]]
        assert labels is None or menu == labels
        labels = menu
        guard, = (g for g in run["guard_audit"] if abs(g["ts"] - history[step + 1]["ts"]) < .1)
        if segment == "164107":
            assert "-8" in guard["screen_summary"]
        after = next(e for e in history.values() if e["week"] == 16)
        assert after["stats"]["vo"] - choice["stats"]["vo"] == 200
        offered = [r["candidate"] for r in history[offer]["recommendation"]["ranked"]]
        for name in offered:
            assert marker in "".join(cards[name.rstrip("+")]["lines"]), name
        # Conditional on the story and family inference. Only Vocal was actually taken.
        matches = [v for v in variants if any(s.endswith("-vocal-get_" + family)
                                               for s in v["produceStepEventSuggestionIds"])]
        print(segment, menu, guard["screen_summary"], "Vo+200", offered, "consistent with", [v["id"] for v in matches])
        if segment == "092213":
            assert len(matches) == 2
            continue
        variant, = matches
        for sid in variant["produceStepEventSuggestionIds"]:
            s = suggestions[sid]
            print(" ", sid, "HP cost", s["stamina"], "grant", s["produceCardId"], s["produceEffectIds"])


if __name__ == "__main__":
    main()
