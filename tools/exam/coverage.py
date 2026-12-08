#!/usr/bin/env python3
"""How much of the P図鑑 skill-card text the exam effect parser understands.

    server/.venv/bin/python tools/exam/coverage.py [--zukan data/zukan/zukan.json] [--top 40] [--plan センス]

Measures the parser itself (straight from zukan.json, before overrides; tools/exam/compile_rules.py reports
the rule DB's ok / partial / override counts). Prints % of lines and cards fully parsed (overall and per plan) and the most common unparsed fragments
(digits shown as N). GK_ZUKAN or GK_DATA pick the catalogue when --zukan is not given.
"""
import argparse
import collections
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam.compiler import parse_catalogue  # noqa: E402
from gk.exam.effects import load_entries, parse_line, Unknown, _walk  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zukan")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--plan")
    ap.add_argument("--cards", action="store_true", help="list unparsed cards")
    a = ap.parse_args()
    entries = load_entries(a.zukan)
    cards = parse_catalogue(a.zukan)
    lines = ok_lines = 0
    for e in entries:
        for ln in e["effects"]:
            lines += 1
            ok_lines += not any(isinstance(x, Unknown) for x in _walk(parse_line(ln)))
    print(f"lines (each on its own): {ok_lines}/{lines} = {100 * ok_lines / lines:.1f}%")
    by_plan = collections.defaultdict(lambda: [0, 0])
    for c in cards.values():
        b = by_plan[c.plan or "(none)"]
        b[0] += c.parsed
        b[1] += 1
    tot = sum(b[0] for b in by_plan.values()), sum(b[1] for b in by_plan.values())
    print(f"cards fully parsed: {tot[0]}/{tot[1]} = {100 * tot[0] / tot[1]:.1f}%")
    for k, (ok, n) in sorted(by_plan.items()):
        print(f"  {k:8s} {ok}/{n} = {100 * ok / n:.1f}%")
    cnt = collections.Counter()
    for c in cards.values():
        if a.plan and c.plan != a.plan:
            continue
        for u in c.unknown:
            cnt[re.sub(r"\d+", "N", u)] += 1
        if a.cards and c.unknown:
            print("  ", c.name, c.plan, list(c.lines), "→", list(c.unknown))
    print(f"top unparsed fragments ({sum(cnt.values())} total):")
    for k, v in cnt.most_common(a.top):
        print(f"  {v:4d} {k}")


if __name__ == "__main__":
    main()
