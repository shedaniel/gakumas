"""Keep only the actual three-answer Legend school and outing combinations."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from masterdata import data_dir, load_yaml, read_pin

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "crates/gk-produce/fixtures/event_menus.json"


def extract(raw, master):
    if master.get("commit") != read_pin()["commit"]:
        raise ValueError("regenerate the pinned extract first")
    records = {r["id"]: r for r in master["events"]["suggestions"] if r["kind"] in ("school", "activity")}
    menus = defaultdict(set)
    grants = {}
    for row in load_yaml(raw / "ProduceStepEventSuggestion.yaml"):
        key = row["id"]
        if key not in records:
            continue
        effect = records[key]
        expected = "p_card-00-acc-0_002" if effect["action"].startswith("change_") else ""
        if (row.get("produceCardId") or "") != expected or effect.get("granted_card_id", expected) != expected:
            raise ValueError(f"new grant in {key}, review receipt handling")
        grants[key] = expected
    reached = set()
    for row in load_yaml(raw / "ProduceStepEventDetail.yaml"):
        ids = tuple(row.get("produceStepEventSuggestionIds") or ())
        if not set(ids).intersection(records):
            continue
        if len(ids) != 3 or len(set(ids)) != 3 or not set(ids) <= grants.keys() or row.get("produceEffectIds"):
            raise ValueError(f"unexpected event layout {row['id']}")
        key, = {(records[i]["kind"], records[i]["phase"], records[i]["plan"]) for i in ids}
        menus[key].add(ids)
        reached.update(ids)
    if not reached or reached != records.keys():
        raise ValueError("missing event effects")
    # Explicit identifiers survive reordering of the live master extract.
    return {"|".join(k): sorted(v) for k,v in sorted(menus.items())}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--yaml", type=Path)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    master = data_dir() / "master"
    data = extract(args.yaml or master / read_pin()["commit"] / "yaml",
                   json.loads((master / "produce_hajime_legend.json").read_text()))
    encoded = json.dumps(data, ensure_ascii=False, indent=1)+"\n"
    if args.check:
        if OUT.read_text() != encoded:
            raise SystemExit("stale menu catalog")
    else:
        OUT.write_text(encoded)
    print(f"{len(data)} context groups, {sum(map(len,data.values()))} distinct menus")
