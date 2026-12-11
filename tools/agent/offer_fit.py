#!/usr/bin/env python3
"""Fit the produce emulator's skill-card offer model to the offers the live agent was shown.

    python3 -I tools/agent/offer_fit.py [--runs <data dir>/produce/runs] [--master <data dir>/master]

Reads every run log (`<data dir>/produce/runs/*.jsonl`): each `card_pick` row whose recommendation ranks
candidates is one offer (consecutive rows of one pick are merged, keeping the longest list; a repeated
offer after a resume is counted once). OCR names are snapped to the closest base name in
`master/cards.json`; a trailing `+` marks an upgraded offer. It prints:

- the rarity mix of the non-legend offers against the pool (`act`/`men` cards of the plan and フリー,
  R/SR/SSR) and against `OFFER_RARITY_WEIGHTS` in crates/gk-produce/src/sim.rs,
- the upgraded share (`OFFER_UPGRADED_P`),
- 授業 offers (the card pick right after 授業 was chosen on the schedule): whether all three cards share
  one family (好調 or 集中, by text mention), against the chance of that under the whole plan pool;
  the other offers (lessons, 活動支給, …): their share of the idol's おすすめ effect against the pool's,
- legend offers (the after-midterm pick).

The model and the 2026-12-11 fit are in docs/architecture.md, Skill-card offers. Read-only; stdlib only.
"""
import argparse
import difflib
import glob
import json
import math
import os
from collections import Counter

DATA = os.environ.get("GK_DATA") or os.path.join(os.path.dirname(__file__), "../../data")
FAMILY_WORDS = {"好調": ("好調",), "集中": ("集中",), "好印象": ("好印象",), "やる気": ("やる気",),
                "強気": ("強気", "のんびり"), "全力": ("全力", "温存")}
MODEL = {"R": 0.35, "Sr": 0.55, "Ssr": 0.10}   # OFFER_RARITY_WEIGHTS
OLD_MODEL = {"R": 0.52, "Sr": 0.34, "Ssr": 0.14}


def load_cards(master):
    rows = json.load(open(os.path.join(master, "cards.json"), encoding="utf-8"))
    return {r["name"]: r for r in rows if r["upgrade"] == 0}


def in_pool(row, plan):
    parts = row["id"].split("-")
    tail = parts[-1]
    return (parts[2] in ("act", "men") and not tail.startswith(("0_", "100_"))
            and row["plan"] in (plan, "フリー") and row["rarity"] in ("R", "Sr", "Ssr"))


def snap(name, base):
    up = name.endswith("+")
    b = name.rstrip("+")
    if b not in base:
        m = difflib.get_close_matches(b, list(base), 1, 0.5)
        b = m[0] if m else None
    return b, up


def offers_from_runs(runs_dir):
    out = []
    for f in sorted(glob.glob(os.path.join(runs_dir, "*.jsonl"))):
        meta = {}
        try:
            meta = json.load(open(f[:-1], encoding="utf-8"))
        except (OSError, ValueError):
            pass
        rows = [json.loads(line) for line in open(f, encoding="utf-8") if line.strip()]
        cur = None
        last_action = None   # the last week action picked on the schedule (授業, レッスン, …)
        for r in rows:
            rec = r.get("recommendation") or {}
            step = r.get("step") or 0
            act = rec.get("action") if isinstance(rec.get("action"), dict) else {}
            if r.get("screen") == "week_schedule" and act.get("label"):
                last_action = act["label"]
            if r.get("screen") == "card_pick" and rec.get("ranked") and rec.get("action") == "select_card":
                names = [x["candidate"] for x in rec["ranked"]]
                if cur and cur["week"] == r.get("week") and step - cur["step"] <= 3:
                    cur["step"] = step
                    if len(names) > len(cur["cards"]):
                        cur["cards"] = names
                    continue
                cur = {"run": os.path.basename(f), "week": r.get("week"), "step": step, "cards": names,
                       "plan": meta.get("plan"), "specialty": meta.get("specialty"),
                       "school": last_action == "授業"}
                last_action = None
                out.append(cur)
    return out


def binom_tail(k, n, p, upper):
    """P(X >= k) if upper else P(X <= k), X ~ Bin(n, p)."""
    rng = range(k, n + 1) if upper else range(0, k + 1)
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in rng)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=os.path.join(DATA, "produce/runs"))
    ap.add_argument("--master", default=os.path.join(DATA, "master"))
    a = ap.parse_args()
    base = load_cards(a.master)
    groups = offers_from_runs(a.runs)

    kept, seen_sets = [], []
    for g in groups:
        snapped = [snap(n, base) for n in g["cards"]]
        names = {b for b, _ in snapped if b}
        if any(names <= s or s <= names for s in seen_sets if len(s & names) >= 2 and g["plan"]):
            continue   # the same offer shown again after a resume (OCR may add or drop a tile)
        seen_sets.append(names)
        g["snapped"] = snapped
        kept.append(g)

    for plan in sorted({g["plan"] for g in kept if g["plan"]}):
        pool = {n: r for n, r in base.items() if in_pool(r, plan)}
        pg = [g for g in kept if g["plan"] == plan]
        spec = Counter(g["specialty"] for g in pg).most_common(1)[0][0]
        cards, legend, outside = [], [], []
        for g in pg:
            for b, up in g["snapped"]:
                if b is None:
                    continue
                if base[b]["rarity"] == "Legend":
                    legend.append((g["week"], b))
                elif b in pool:
                    cards.append((b, up, g["school"]))
                else:
                    outside.append(b)
        n = len(cards)
        print(f"{plan} ({spec}): {len(pg)} offers, {n} non-legend cards, {len(legend)} legend, "
              f"outside the pool (OCR misreads): {outside}")
        rc = Counter(base[b]["rarity"] for b, _, _ in cards)
        pc = Counter(r["rarity"] for r in pool.values())
        print("  rarity   observed      pool (uniform per card)   model   old guess")
        for r in ("R", "Sr", "Ssr"):
            print(f"  {r:4} {rc[r]:4} ({rc[r] / n:5.1%})   {pc[r]:3} ({pc[r] / sum(pc.values()):5.1%})"
                  f"            {MODEL[r]:5.0%}   {OLD_MODEL[r]:5.0%}"
                  f"   p(obs | old) {'≥' if rc[r] / n > OLD_MODEL[r] else '≤'} "
                  f"{binom_tail(rc[r], n, OLD_MODEL[r], rc[r] / n > OLD_MODEL[r]):.3f}")
        ups = [b for b, up, _ in cards if up]
        print(f"  upgraded: {len(ups)} / {n} ({len(ups) / n:.1%}) {ups}")
        def mention(name, ws):
            return any(w in line for line in base[name]["lines"] for w in ws)
        fams = ("好調", "集中") if plan == "センス" else (spec,)
        share = {f: sum(mention(x, FAMILY_WORDS[f]) for x in pool) / len(pool) for f in fams}
        both = sum(all(mention(x, FAMILY_WORDS[f]) for f in fams) for x in pool) / len(pool)
        p_one = sum(v ** 3 for v in share.values()) - (both ** 3 if len(fams) > 1 else 0)
        school = [g for g in pg if g["school"]]
        for g in school:
            names = [b for b, _ in g["snapped"] if b in pool]
            common = [f for f in fams if all(mention(x, FAMILY_WORDS[f]) for x in names)]
            print(f"  授業 offer {g['run'][:15]}: {names} → all {'/'.join(common) or 'none'}")
        if school:
            k = sum(any(all(mention(x, FAMILY_WORDS[f]) for x in [b for b, _ in g["snapped"] if b in pool])
                        for f in fams) for g in school)
            print(f"  授業 offers within one family: {k} / {len(school)} (whole plan pool: {p_one:.0%} each,"
                  f" p(all) {p_one ** len(school):.4f})")
        rest = [b for b, _, sc in cards if not sc]
        if rest:
            words = FAMILY_WORDS.get(spec, ())
            k = sum(mention(b, words) for b in rest)
            ps = sum(mention(x, words) for x in pool) / len(pool)
            print(f"  other offers {spec}-related: {k} / {len(rest)} (pool share {ps:.0%}, "
                  f"p(≥k | pool) {binom_tail(k, len(rest), ps, True):.3f})")
        print(f"  legend offers (week, card): {legend}")
        print("  offered:", ", ".join(f"{b}{'+' if up else ''}" for b, up, _ in cards))


if __name__ == "__main__":
    main()
