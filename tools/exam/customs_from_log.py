#!/usr/bin/env python3
"""The customised cards the road agent read in battle, from its log, as divergence.py's `--custom` JSON.

    journalctl --user -u gk-actions --since 2026-12-07 | GK_DATA=… server/.venv/bin/python -I \\
        tools/exam/customs_from_log.py [--add 'idol|card|line / line'] > customs.json

road-clear / road-play log one step 「customised: <card>: <line> / <line>; <card>: …」 per battle (road.py
`customised`: the P図鑑 card with the in-battle text's numbers). A stage file keeps only its last battle's, and the
memory catalogue only what road-memories-check read, so this is the record for the older traces. Each step is
given to the idol whose memory key (「メイン決定: <key>」, 「set <key> + …」) the same run named last, looked up in
$GK_DATA/road/memories/*.json. A card read in more than one way keeps its most frequent reading (OCR noise, e.g.
柔らかな光の中で+ with its (2回) / (3回) swapped, comes up once or twice).

`--add` adds a customisation no log shows, one per flag ('idol|card|line / line'): road.py's `customised` took
only number changes before 2026-12-10, so an older log never shows a clause customisation (輝くキミへ+ 「持続効果+」).
tools/exam/customs_from_reads.py supersedes this: it reads every recorded battle text against master data and
needs no hand-entered line. Prints the JSON on stdout.

The log does not say which memory holds a customised card, and divergence.py applies one to every config of the
idol whose deck has the card, so vet the file with divergence.py: a customisation of one memory shows up as a new
one-sided error where other sets hold the card plain (藤田ことね's オトメゴコロ+ 「やる気消費2」, 世界一可愛い私#4's
only: やる気 went from 5 to 51 engine-high), and is dropped.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path

RUN = re.compile(r"run (\d+) road-(?:clear|play): (.*)$")
KEY = re.compile(r"(?:メイン決定: |set )(\S+#\d+)")


def owners(data: Path) -> dict[str, str]:
    """memory key → idol, from every catalogue."""
    out = {}
    for f in sorted((data / "road" / "memories").glob("*.json")):
        try:
            cat = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for m in cat.get("memories") or []:
            out[m["key"]] = cat.get("idol") or f.stem
    return out


def harvest(lines, keys: dict[str, str]) -> dict[str, dict[str, list[str]]]:
    idol_of_run: dict[str, str] = {}
    seen: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    for line in lines:
        m = RUN.search(line)
        if not m:
            continue
        run, msg = m.groups()
        k = KEY.search(msg)
        if k and k.group(1) in keys:
            idol_of_run[run] = keys[k.group(1)]
        if msg.startswith("customised: ") and run in idol_of_run:
            for part in msg[len("customised: "):].split("; "):
                card, _, text = part.partition(": ")
                if card and text:
                    seen[(idol_of_run[run], card)][text] += 1
    out: dict[str, dict[str, list[str]]] = {}
    for (idol, card), texts in sorted(seen.items()):
        out.setdefault(idol, {})[card] = texts.most_common(1)[0][0].split(" / ")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("GK_DATA") or str(Path(__file__).resolve().parents[2] / "data"))
    ap.add_argument("--add", action="append", default=[], help="'idol|card|line / line'")
    a = ap.parse_args()
    out = harvest(sys.stdin, owners(Path(a.data)))
    for x in a.add:
        idol, card, text = x.split("|", 2)
        out.setdefault(idol, {})[card] = [t.strip() for t in text.split(" / ")]
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
