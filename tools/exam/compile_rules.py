#!/usr/bin/env python3
"""Compile the P図鑑 scrape into the rule DB the exam engine runs from.

    server/.venv/bin/python tools/exam/compile_rules.py [--zukan data/zukan/zukan.json] [--out server/gk/exam/rules]
        [--stages data/road/stages] [--partial]

Writes <out>/cards.json (skill cards) and <out>/items.json (P items) from zukan.json with the parser in
gk.exam.effects, applies <out>/overrides.json on top, and prints ok / partial / override counts (--partial
lists the cards still partial with their unknown text). --stages also (re)compiles every stage config in that
directory in place (its `rules` section). GK_ZUKAN / GK_DATA pick the catalogue when --zukan is not given.
"""
import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam.compiler import compile_catalogue, compile_stage, write_json  # noqa: E402
from gk.exam.effects import zukan_path  # noqa: E402
from gk.exam.rulelang import RULES_DIR, card_db  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zukan")
    ap.add_argument("--out", default=str(RULES_DIR))
    ap.add_argument("--stages")
    ap.add_argument("--partial", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    zukan = json.loads(Path(a.zukan or zukan_path()).read_text())
    ov_path = out / "overrides.json"
    overrides = json.loads(ov_path.read_text()) if ov_path.is_file() else {}
    cards, items = compile_catalogue(zukan, overrides)
    write_json(out / "cards.json", cards)
    write_json(out / "items.json", items)
    if not ov_path.is_file():
        write_json(ov_path, {})
    for what, db in (("cards", cards), ("items", items)):
        n = collections.Counter(e["status"] for e in db.values())
        print(f"{what}: {len(db)} — ok {n['ok']}, partial {n['partial']}, override {n['override']}")
    missing = [n for n in overrides if not n.startswith("_") and n not in {e["name"] for e in zukan["kinds"]["card"]}]
    if missing:
        print("overrides for names not in the scrape:", ", ".join(missing))
    partial = [(n, e) for n, e in cards.items() if e["status"] == "partial"]
    if partial:
        print(f"cards still partial ({len(partial)}): add rules to {ov_path} or fix the parser")
        for n, e in partial:
            print(f"  {n}: {e['source_text']}" if a.partial else f"  {n}")
    if a.stages:
        db = card_db(out)
        for f in sorted(Path(a.stages).glob("*.json")):
            cfg = compile_stage(json.loads(f.read_text()), db)
            write_json(f, cfg)
            p = cfg["rules"]["partial"]
            print(f"stage {f.name}: compiled" + (f", partial: {p}" if p else ""))


if __name__ == "__main__":
    main()
