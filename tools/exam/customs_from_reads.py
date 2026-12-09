#!/usr/bin/env python3
"""Card customisations from every recorded battle read, matched against master data, as {idol: {card: record}}.

    GK_DATA=… server/.venv/bin/python tools/exam/customs_from_reads.py [--log FILE] [--write-catalogue] > customs.json

Sources, all written by the road agent in battle (none hand-entered):
  road/scout/<idol>.json            `texts` (each deck card's in-battle text) and `custom`
  road/memories/<idol>.json         `checks[].texts` / `checks[].custom` (road-memories-check: one memory as Main)
  road/stages/*.json, road/traces/*.config.json   `custom` (older files: P図鑑 lines with the battle's numbers)
  --log FILE                        the action log's 「customised: …」 steps (`journalctl --user -u gk-actions -o cat`),
                                    each given to an idol as tools/exam/customs_from_log.py does
Each read goes through gk.exam.customs.detect with the P図鑑 card and the card's master entry
(<data dir>/master/customs.json, tools/exam/masterdata.py). A read of a card that has master options counts only
when a master pick renders exactly its text (an OCR slip renders nothing and is reported, not used); a card
without master options keeps the read's own edits. Per idol and card the record most reads agree on wins; the
others are reported on stderr. Each record carries `reads` (how many agreed), `from` (the source files) and,
when some read named its memory, `memories` (the keys holding the customised copy).

`--write-catalogue` also writes each record into the idol's memory catalogue (`cards[].custom`) when the memory
is certain (customs.record_in_catalogue): the one memory of the battle's set holding the card (a
road-memories-check is the memory alone; a trace snapshot names the set road-clear formed), or, for a read that
names no set, the one memory of the whole catalogue holding it. Prints the JSON on stdout.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gk.exam import customs  # noqa: E402
from gk.exam.memsets import parse_set_key  # noqa: E402


def _json(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def reads(data: Path, log: Path | None = None):
    """(idol, card, battle text, source, memory keys or None) for every recorded read."""
    road = data / "road"
    for f in sorted((road / "scout").glob("*.json")):
        d = _json(f)
        if not isinstance(d, dict) or not d.get("idol"):
            continue
        for card, text in (d.get("texts") or {}).items():
            yield d["idol"], card, text, f.name, None
        for card, lines in (d.get("custom") or {}).items():
            if isinstance(lines, list) and card not in (d.get("texts") or {}):
                yield d["idol"], card, "".join(lines), f.name, None
    for f in sorted((road / "memories").glob("*.json")):
        d = _json(f)
        if not isinstance(d, dict):
            continue
        idol = d.get("idol") or f.stem
        for ch in d.get("checks") or []:
            texts = ch.get("texts") or {}
            for card, text in texts.items():
                yield idol, card, text, f"{f.name} check {ch.get('key')}", [ch.get("key")]
            for card, lines in (ch.get("custom") or {}).items():
                if isinstance(lines, list) and card not in texts:
                    yield idol, card, "".join(lines), f"{f.name} check {ch.get('key')}", [ch.get("key")]
    for f in sorted((road / "stages").glob("*.json")) + sorted((road / "traces").glob("*.config.json")):
        d = _json(f)
        if not isinstance(d, dict) or not d.get("idol"):
            continue
        members = None
        if f.name.endswith(".config.json"):
            first = (road / "traces" / f.name.replace(".config.json", ".jsonl"))
            try:
                row = json.loads(first.read_text().splitlines()[0])
                if (row.get("memset") or {}).get("key"):
                    members = list(parse_set_key(row["memset"]["key"]).members())
            except (OSError, ValueError, IndexError):
                pass
        for card, lines in (d.get("custom") or {}).items():
            if isinstance(lines, list):
                yield d["idol"], card, "".join(lines), f.name, members
    if log:
        from customs_from_log import RUN, KEY, owners
        keys = owners(data)
        idol_of_run: dict[str, str] = {}
        for line in log.read_text().splitlines():
            m = RUN.search(line)
            if not m:
                continue
            run, msg = m.groups()
            if (k := KEY.search(msg)) and k.group(1) in keys:
                idol_of_run[run] = keys[k.group(1)]
            if msg.startswith("customised: ") and run in idol_of_run:
                for part in msg[len("customised: "):].split("; "):
                    card, _, text = part.partition(": ")
                    if card and text:
                        yield idol_of_run[run], card, text.replace(" / ", ""), f"log run {run}", None


def harvest(data: Path, log: Path | None = None) -> tuple[dict, list[str], list[tuple]]:
    """({idol: {card: record}}, report lines, [(idol, members, card, record)] for the catalogue)."""
    zukan = _json(data / "zukan" / "zukan.json") or {"kinds": {"card": []}}
    cards = zukan["kinds"]["card"]
    by_fold = {}
    for e in cards:
        by_fold.setdefault(customs.fold(e["name"]), e)
    master = customs.master_customs(data)
    tally: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    origin: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    holders: dict[tuple[str, str, str], set] = collections.defaultdict(set)
    cats = {}
    report, owned = [], []
    for idol, card, text, src, members in reads(data, log):
        entry = by_fold.get(customs.fold(card))
        if entry is None:
            report.append(f"{idol} {card}: not in P図鑑 ({src})")
            continue
        plain = [list(c.get("effects") or []) for c in cards
                 if c is not entry and customs.fold(c["name"]).rstrip("+") == customs.fold(entry["name"]).rstrip("+")]
        m = master.get(customs.fold(entry["name"]))
        rec = customs.detect(entry["name"], list(entry.get("effects") or []), text, m, plain)
        if rec is None:
            continue
        if m and rec["source"] != "master":
            report.append(f"{idol} {card}: no master pick renders 「{text}」 ({src}), not used")
            continue
        k = json.dumps(rec, ensure_ascii=False, sort_keys=True)
        tally[(idol, entry["name"])][k] += 1
        origin[(idol, entry["name"], k)].append(src)
        cat = cats.setdefault(idol, _json(data / "road" / "memories" / f"{idol}.json") or {})
        members = members or [m["key"] for m in cat.get("memories") or []]
        if members:
            owned.append((idol, members, entry["name"], rec))
            held = [m["key"] for m in cat.get("memories") or [] if m["key"] in members
                    and any(customs.fold(c.get("name") or "") == customs.fold(entry["name"]) for c in m.get("cards") or [])]
            if len(held) == 1:
                holders[(idol, entry["name"], k)].add(held[0])
    out: dict[str, dict] = {}
    for (idol, card), c in sorted(tally.items()):
        (k, n), *rest = c.most_common()
        rec = json.loads(k)
        rec.update(reads=n, **{"from": sorted(set(origin[(idol, card, k)]))})
        if holders[(idol, card, k)]:
            rec["memories"] = sorted(holders[(idol, card, k)])
        out.setdefault(idol, {})[card] = rec
        report.append(f"{idol} {card}: {customs.describe(rec)} [{rec['source']}"
                      f"{' ' + ' | '.join(rec['picks']) if rec.get('picks') else ''}], {n} reads")
        for k2, n2 in rest:
            report.append(f"  other reading ({n2} reads): {customs.describe(json.loads(k2))}")
    return out, report, owned


def write_catalogues(data: Path, owned: list[tuple]) -> list[str]:
    notes = []
    by_idol, seen = collections.defaultdict(list), set()
    for idol, members, card, rec in owned:
        k = json.dumps([idol, sorted(members), card, rec], ensure_ascii=False, sort_keys=True)
        if k not in seen:
            seen.add(k)
            by_idol[idol].append((members, card, rec))
    for idol, rows in by_idol.items():
        p = data / "road" / "memories" / f"{idol}.json"
        cat = _json(p)
        if not isinstance(cat, dict):
            continue
        for members, card, rec in rows:
            notes += [f"{idol} {n}" for n in customs.record_in_catalogue(cat, members, {card: rec})]
        p.write_text(json.dumps(cat, ensure_ascii=False, indent=1))
    return notes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--log", type=Path, help="the action log (journalctl --user -u gk-actions -o cat > FILE)")
    ap.add_argument("--write-catalogue", action="store_true")
    a = ap.parse_args()
    data = Path(a.data)
    if not customs.master_customs(data):
        print("no master/customs.json: every read keeps its own edits (run tools/exam/masterdata.py)", file=sys.stderr)
    out, report, owned = harvest(data, a.log)
    for line in report:
        print(line, file=sys.stderr)
    if a.write_catalogue:
        for line in write_catalogues(data, owned):
            print(line, file=sys.stderr)
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
