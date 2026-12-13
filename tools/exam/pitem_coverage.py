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


def agitato(rows):
    """Annotate exact item IDs. An archive hit alone cannot prove acquisition or availability."""
    data = master.master_dir().parent

    def read(file):
        return json.loads((data / file).read_text())

    def pinned(file):
        obj = read("master/" + file + ".json")
        if obj["commit"] != master.pin()["commit"]:
            raise SystemExit(f"Stale {file} extract")
        return obj

    idols = pinned("produce_hajime_legend")["idols"]
    idol = idols["i_card-kllj-3-022"]
    plans = {idol["plan"], "フリー"}
    by_id = {x["id"]: x for x in rows}
    by_name = {}
    for item in read("master/items.json"):
        row = by_id[item["id"]]
        row["agitato"] = {"plan_match": item["plan"] in plans}
        by_name.setdefault(item["name"], []).append(row)
    for key in ("signature_item_id", "signature_item_upgraded_id"):
        by_id[idol[key]]["agitato"]["signature"] = True

    def mark(name, source, stamp):
        # Do not resolve a repeated display name to an arbitrary master variant.
        matches = by_name.get(name, [])
        if len(matches) == 1:
            matches[0]["agitato"].setdefault(source, []).append(stamp)

    for name in read("inventory/challenge_items.json")["items"]:
        mark(name, "challenge_inventory", "slot1")
    segments = sorted((data / "produce/runs").glob("*-初-legend-*Agitato*.json"))
    if not segments:
        raise SystemExit("No archived Agitato segments")
    for path in segments:
        stamp = path.name[:15]
        run = json.loads(path.read_text())
        for name in set(run.get("items") or []):
            mark(name, "held", stamp)
        for receipt in run.get("guard_audit", []):
            for token in receipt.get("screen_summary", "").split(" | "):
                mark(token.strip(), "screen", stamp)
        for line in path.with_suffix(".jsonl").read_text().splitlines():
            rec = json.loads(line).get("recommendation") or {}
            if "pitem_popup" in rec.get("cues", []) and rec.get("item"):
                mark(rec["item"], "popup", stamp)
    print("Agitato archive", len(segments), "segments", segments[0].name[:15], segments[-1].name[:15])

    supports = {s["id"]: s for s in pinned("supports")["supports"]}
    owned = read("inventory/supports.json")["supports"]
    levels = {s["id"]: s["level"] for s in owned if supports[s["id"]]["plan"] in plans}
    dance = json.loads(Path(__file__).with_name("agitato_dance_early.json").read_text())
    dance_levels = {s["id"]: s["level"] for s in dance["supports"]}
    # Dated setup receipts documented in about/agitato-supports.md.
    rentals = {"s_card-3-0099": "20261212-082053", "s_card-3-0122": "20261212-101342"}
    print("owned eligible", len(levels), "of", len(owned))
    for sid, s in supports.items():
        if s["plan"] not in plans:
            continue
        for event in s["events"]:
            for effect in event["effects"]:
                for reward in effect.get("rewards", []):
                    if reward["kind"] != "produceitem":
                        continue
                    evidence = by_id[reward["id"]]["agitato"]
                    for source, pool in (("owned", levels), ("dance", dance_levels)):
                        if pool.get(sid, 0) >= event["card_level"]:
                            evidence.setdefault(source, []).append(f"{sid}@{pool[sid]}")
                    if s["rarity"] == "SSR" and event["card_level"] <= s["max_level"]:
                        evidence.setdefault("ssr_catalog", []).append(sid)
                        if sid in rentals and rentals[sid] in evidence.get("screen", []):
                            evidence.setdefault("rental", []).append(sid)

    # Stage items in the memory inventory do not transfer into Produce.
    cards = {c["name"]: c for c in read("master/cards.json")}
    abilities = {a["id"]: a for a in pinned("memories")["abilities"]}
    memories = read("inventory/memories.json")
    if not memories["complete"] or len(memories["memories"]) != memories["total_shown"]:
        raise SystemExit("Incomplete memory inventory")
    phases = Counter()
    effects = Counter()
    for m in memories["memories"]:
        if idols.get(m["idol_card_id"], {}).get("plan", m["plan"]) not in plans:
            continue
        card, = [c for c in m["cards"] if c.get("produce")]
        if cards[card["name"]]["plan"] not in plans:
            continue
        phases[m["phase"]] += 1
        for a in m["abilities"]:
            effect = abilities[a["id"]]["effect"]
            if "Item" in effect["type"] or effect.get("rewards"):
                raise SystemExit(f"Inspect possible item grant from memory {m['idx']}")
            effects[effect["type"]] += 1
    print("eligible transfers", sum(phases.values()), "of", memories["total_shown"], dict(phases),
          "ability rows", sum(effects.values()), "item grants 0")
    for source in ("plan_match", "signature", "owned", "dance", "rental", "ssr_catalog",
                   "challenge_inventory", "held", "popup", "screen"):
        found = [x for x in rows if x["agitato"].get(source)]
        gaps = [x for x in found if x["simulation"] == "partial"]
        print(source, len(found), "IDs,", len(gaps), "partial",
              "" if source == "plan_match" else " ".join(x["name"] for x in gaps))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--agitato", action="store_true", help="join local inventory, rentals and archived Agitato receipts")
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
    if args.agitato:
        agitato(rows)
    if args.out:
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    return int(bool(failed or stale))


if __name__ == "__main__":
    sys.exit(main())
