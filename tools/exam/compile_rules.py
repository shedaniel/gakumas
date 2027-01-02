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

from gk.exam.compiler import (  # noqa: E402
    compile_catalogue, compile_catalogue_drinks, compile_master, compile_master_drinks, compile_stage,
    require_item_parser, write_json,
)
from gk.exam.effects import zukan_path  # noqa: E402
from gk.exam.master import master_dir  # noqa: E402
from gk.exam.rulelang import RULES_DIR, card_db  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", help="master extract dir (default $GK_DATA/master when present)")
    ap.add_argument("--zukan-only", action="store_true", help="compile from P図鑑 OCR only, ignoring master data")
    ap.add_argument("--zukan")
    ap.add_argument("--out", default=str(RULES_DIR))
    ap.add_argument("--stages")
    ap.add_argument("--partial", action="store_true")
    a = ap.parse_args()
    try:
        require_item_parser()
    except RuntimeError as exc:
        raise SystemExit(f"cannot compile rules/items.json without Rust P-item parser: {exc}") from exc
    out = Path(a.out)
    zp = Path(a.zukan or zukan_path())
    zukan = json.loads(zp.read_text()) if zp.is_file() else None
    ov_path = out / "overrides.json"
    overrides = json.loads(ov_path.read_text()) if ov_path.is_file() else {}
    mdir = Path(a.master) if a.master else master_dir()
    drinks: dict[str, dict] | None = None
    if not a.zukan_only and (mdir / "cards.json").is_file() and (mdir / "items.json").is_file():
        mcards = json.loads((mdir / "cards.json").read_text())
        mitems = json.loads((mdir / "items.json").read_text())
        cards, items = compile_master(mcards, mitems, zukan, overrides)
        if (mdir / "drinks.json").is_file():
            mdrinks = json.loads((mdir / "drinks.json").read_text())
            drinks = compile_master_drinks(mdrinks, zukan)
        elif zukan is not None:
            drinks = compile_catalogue_drinks(zukan)
        known_names = set(cards)
        print(f"source: master ({mdir}) + icons from {zp if zukan else 'none'}")
    else:
        if zukan is None:
            raise SystemExit(f"neither master data ({mdir}) nor zukan ({zp}) found")
        cards, items = compile_catalogue(zukan, overrides)
        drinks = compile_catalogue_drinks(zukan)
        known_names = {e["name"] for e in zukan["kinds"]["card"]}
        print(f"source: zukan ({zp})")
    write_json(out / "cards.json", cards)
    write_json(out / "items.json", items)
    if drinks is not None:
        write_json(out / "drinks.json", drinks)
    if not ov_path.is_file():
        write_json(ov_path, {})
    dbs = [("cards", cards), ("items", items)] + ([("drinks", drinks)] if drinks is not None else [])
    for what, db in dbs:
        n = collections.Counter(e["status"] for e in db.values())
        extra = f", item_spec {sum('item_spec' in e for e in db.values())}" if what == "items" else ""
        print(f"{what}: {len(db)} — ok {n['ok']}, partial {n['partial']}, override {n['override']}{extra}")
    missing = [n for n in overrides if not n.startswith("_") and n not in known_names]
    if missing:
        print("overrides for names not in the catalogue:", ", ".join(missing))
    partial = [(n, e) for n, e in cards.items() if e["status"] == "partial"]
    if partial:
        print(f"cards still partial ({len(partial)}): add rules to {ov_path} or fix the parser")
        for n, e in partial:
            print(f"  {n}: {e['source_text']}" if a.partial else f"  {n}")
    if drinks is not None:
        dpartial = [(n, e) for n, e in drinks.items() if e["status"] == "partial"]
        if dpartial:
            print(f"drinks still partial ({len(dpartial)}):")
            for n, e in dpartial:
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
