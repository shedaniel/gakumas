#!/usr/bin/env python3
"""Audit every installed ProduceItem ID through both catalog and stage paths.

--out keeps the per-ID report locally. No master data is downloaded or modified.
An unknown description, stale generated entry or dropped stage warning fails the audit.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam import _rust, compiler, master, resolve, rulelang  # noqa: E402


def category(item):
    spec = item.get("item_spec")
    if spec:
        return spec["domain"]
    return "battle" if item["rules"] and item["status"] == "ok" else "unknown"


def counts(rows):
    return {"ids": len({x["id"] for x in rows}), "names": len({x["name"] for x in rows}),
            "texts": len({x["text"] for x in rows})}


def audit():
    if not hasattr(_rust.load(), "p_item_challenge_path"):
        raise SystemExit("Rebuild gk-py with the P-item parser first.")
    if reason := master.stale(master.load_road()):
        raise SystemExit(reason)
    items = json.loads((master.master_dir() / "items.json").read_text())
    db = rulelang.item_db()
    seen, rows = set(), []
    for mi in items:
        entry = compiler.compile_item(compiler.master_item_entry(mi))
        text = "".join(mi["lines"])
        domain = category(entry)
        stage = compiler.compile_stage({"items": [resolve.battle_text(text)]})["rules"]
        errors = []
        if domain == "unknown":
            errors.append("unknown catalog description")
        if not stage.get("item_specs") and (stage["partial"] or not stage["items"][0]):
            errors.append("unknown stage description")
        if entry.get("item_spec") and stage.get("item_specs", {}).get("0") != entry["item_spec"]:
            errors.append("stage changes description")
        route = entry.get("item_spec", {}).get("challenge_path")
        if route in ("school", "every3"):
            if not stage["partial"] or "発動履歴なし" not in stage["partial"][0]:
                errors.append("missing history warning")
            stage = compiler.compile_stage({"items": [text], "challenge": {"items": [mi["name"]],
                "counts": {"school_end": 1, "every3": 1}}})["rules"]
            if not stage["items"][0]:
                errors.append("no exam projection after one trigger")
        if bool(stage["partial"]) != (entry["status"] == "partial"):
            errors.append("stage warning mismatch")
        if route not in ("school", "every3") and stage["items"][0] != entry["rules"]:
            errors.append("stage changes battle effects")
        if domain == "map" and stage["items"][0]:
            errors.append("map effect in battle")
        if not mi["id"].startswith("pitem_tower_001-") and mi["name"] not in seen:
            seen.add(mi["name"])
            stored = db.get(mi["name"], {})
            if any(stored.get(k) != entry.get(k) for k in ("rules", "status", "source_text", "item_spec", "upgraded")):
                errors.append("stale name DB")
        rows.append({"id": mi["id"], "name": mi["name"], "text": text, "domain": domain,
                     "upgraded": entry["upgraded"], "simulation": entry["status"], "challenge": route, "errors": errors})
    if not rows or counts(rows)["ids"] != len(rows):
        raise SystemExit("Empty catalog or duplicate IDs")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    rows = audit()
    print(master.pin()["commit"][:8], counts(rows))
    print("challenge routes", Counter(x["challenge"] for x in rows if x["challenge"]))
    print("upgraded", counts([x for x in rows if x["upgraded"]]))
    print("simulation gaps", counts([x for x in rows if x["simulation"] == "partial"]))
    db = rulelang.item_db()
    stale = []
    for name, stored in db.items():
        fresh = compiler.compile_item({"name": stored.get("alias_of", name), "effects": stored["source_text"]})
        if category(fresh) == "unknown" or any(stored.get(k) != fresh.get(k)
                                              for k in ("rules", "status", "item_spec")):
            stale.append(name)
    print("name DB including OCR aliases", len(db), "unknown or stale", stale)
    for key in sorted(Counter((x["domain"], x["simulation"]) for x in rows)):
        print(*key, counts([x for x in rows if (x["domain"], x["simulation"]) == key]))
    failed = [x for x in rows if x["errors"]]
    print("failures", counts(failed))
    for x in failed[:12]:
        print(x["id"], x["name"], ", ".join(x["errors"]), x["text"])
    if args.out:
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    return int(bool(failed or stale))


if __name__ == "__main__":
    sys.exit(main())
