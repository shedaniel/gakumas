#!/usr/bin/env python3
"""Check the rule DB (P図鑑 OCR, compiled) against the game's master data.

    GK_DATA=<data dir> server/.venv/bin/python tools/exam/mastercheck.py [--cards] [--items] [--out report.json] [--show N]
    GK_DATA=<data dir> server/.venv/bin/python tools/exam/mastercheck.py --overrides

--overrides checks only the hand-copied master values in rules/overrides.json (the entries whose `_why` cites master
data): each one's rules and cost against its master card's text compiled now. Exit 1 when one differs, so a master
update that changes such a card says to edit the override.

Each card / P item in server/gk/exam/rules/{cards,items}.json is paired with its master entry (by name; an OCR'd
name by its closest master name, ratio ≥ 0.8, same + / no +), and the master text is compiled with the same parser.
The two are compared: cost, 体力 kind (red / direct), flags, card type, and the rules. A difference in the rules
is either OCR damage in the DB (the master text compiles to something else) or the parser reading the clean text
another way. Prints counts by kind and the first N of each; --out writes every difference as JSON. Needs
`tools/exam/masterdata.py` run first. Read-only.
"""
import argparse
import collections
import json
import sys
import unicodedata
from difflib import SequenceMatcher, get_close_matches
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))

from gk.exam.compiler import compile_card, compile_item, require_item_parser  # noqa: E402
from gk.exam.master import master_dir  # noqa: E402
from gk.exam.rulelang import RULES_DIR  # noqa: E402

FLAG_TAGS = {"once": "レッスン中1回", "unique": "重複不可"}


def master_entry(m: dict) -> dict:
    """A master card as a P図鑑-shaped entry for compile_card."""
    lines = (["レッスン開始時手札に入る"] if "start_in_hand" in m["flags"] else []) + list(m["lines"])
    direct = bool(m.get("force_stamina"))
    return {"name": m["name"], "effects": lines, "type": m["plan"], "upgraded": m["upgrade"] == 1,
            "tags": [FLAG_TAGS[f] for f in m["flags"] if f in FLAG_TAGS],
            "card": {"card_type": m["type"] or "active", "rarity": m["rarity"],
                     "cost": {"kind": "stamina_direct" if direct else "stamina",
                              "value": m["force_stamina"] if direct else m["stamina"]}}}


def pair(names: list[str], master_names: list[str]) -> dict[str, str]:
    """DB name → master name: exact, else the closest with the same upgrade mark."""
    out, exact = {}, {unicodedata.normalize("NFKC", n): n for n in master_names}
    plain = [n for n in master_names if not n.endswith("+")]
    plus = [n for n in master_names if n.endswith("+")]
    for n in names:
        if (k := unicodedata.normalize("NFKC", n)) in exact:
            out[n] = exact[k]
            continue
        pool = plus if n.endswith("+") else plain
        if hit := get_close_matches(n, pool, n=1, cutoff=0.8):
            out[n] = hit[0]
    return out


def same_rules(a: list, b: list) -> bool:
    key = lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True)  # noqa: E731
    return sorted(map(key, a)) == sorted(map(key, b))


def rule_diff(a: list, b: list) -> str:
    sa = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in a]
    sb = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in b]
    only_a = [x for x in sa if x not in sb]
    only_b = [x for x in sb if x not in sa]
    return f"DB only {only_a} / master only {only_b}"


def check_cards(db: dict, master: list[dict]) -> list[dict]:
    by_name = {m["name"]: m for m in master}
    pairs = pair(sorted(db), sorted(by_name))
    out = []
    for name, entry in sorted(db.items()):
        mname = pairs.get(name)
        if not mname:
            out.append({"name": name, "kind": "no master card"})
            continue
        m = by_name[mname]
        mc = compile_card(master_entry(m))
        base = {"name": name, "master": mname, "db_text": entry.get("source_text"), "master_text": m["lines"],
                "status": entry.get("status")}
        if unicodedata.normalize("NFKC", mname) != unicodedata.normalize("NFKC", name):
            out.append({**base, "kind": "name", "detail": f"{name} → {mname}"})
        for key in ("type", "rarity"):
            if (entry.get(key) or "").upper() != (mc.get(key) or "").upper():
                out.append({**base, "kind": key, "detail": f"DB {entry.get(key)} / master {mc.get(key)}"})
        dc, mcost = entry.get("cost") or {}, mc.get("cost") or {}
        if dc.get("stamina", 0) != mcost.get("stamina", 0) or bool(dc.get("direct")) != bool(mcost.get("direct")):
            out.append({**base, "kind": "cost", "detail": f"DB {dc} / master {mcost}"})
        elif (dc.get("resources") or {}) != (mcost.get("resources") or {}):
            out.append({**base, "kind": "resource cost", "detail": f"DB {dc} / master {mcost}"})
        if sorted(entry.get("flags") or []) != sorted(mc.get("flags") or []):
            out.append({**base, "kind": "flags", "detail": f"DB {entry.get('flags')} / master {mc.get('flags')}"})
        if (entry.get("use_if") or []) != (mc.get("use_if") or []):
            out.append({**base, "kind": "use_if", "detail": f"DB {entry.get('use_if')} / master {mc.get('use_if')}"})
        if same_rules(entry.get("rules") or [], mc.get("rules") or []):
            if entry.get("rules") != mc.get("rules"):
                out.append({**base, "kind": "rule order", "db_rules": entry.get("rule_text"),
                            "master_rules": mc.get("rule_text")})
        else:
            kind = "rules (master text partial)" if mc["status"] == "partial" else "rules"
            out.append({**base, "kind": kind, "detail": rule_diff(entry.get("rules") or [], mc.get("rules") or []),
                        "db_rules": entry.get("rule_text"), "master_rules": mc.get("rule_text")})
    return out


def check_items(db: dict, master: list[dict]) -> list[dict]:
    require_item_parser()
    by_name = collections.defaultdict(list)
    for m in master:
        by_name[m["name"]].append(m)
    pairs = pair(sorted(db), sorted(by_name))
    out = []
    for name, entry in sorted(db.items()):
        mname = pairs.get(name)
        if not mname:
            out.append({"name": name, "kind": "no master item"})
            continue
        # several master rows share a name (stage items, upgrades): the one whose text is closest
        db_text = "".join(entry.get("source_text") or [])
        m = max(by_name[mname], key=lambda m: SequenceMatcher(None, "".join(m["lines"]), db_text).ratio())
        compiled = compile_item({"name": m["name"], "effects": m["lines"]}, require_parser=True)
        rules, text, status = compiled["rules"], compiled["rule_text"], compiled["status"]
        if not same_rules(rules, entry.get("rules") or []) or compiled.get("item_spec") != entry.get("item_spec"):
            out.append({"name": name, "master": mname, "kind": "rules (master text partial)" if status == "partial"
                        else "rules", "db_text": entry.get("source_text"), "master_text": m["lines"],
                        "status": entry.get("status"), "detail": rule_diff(entry.get("rules") or [], rules),
                        "db_rules": entry.get("rule_text"), "master_rules": text})
    return out


def check_overrides(overrides: dict, master: list[dict]) -> list[dict]:
    """The overrides copied from master data (`_why` cites it) that its current text no longer gives."""
    by_name = {m["name"]: m for m in master}
    out = []
    for name, ov in sorted(overrides.items()):
        if name.startswith("_") or not isinstance(ov, dict) or "master data" not in (ov.get("_why") or ""):
            continue
        mname = pair([name], sorted(by_name)).get(name)
        if not mname:
            out.append({"name": name, "kind": "no master card"})
            continue
        mc = compile_card(master_entry(by_name[mname]))
        if "rules" in ov and ov["rules"] != mc.get("rules"):
            out.append({"name": name, "kind": "rules", "detail": rule_diff(ov["rules"], mc.get("rules") or []),
                        "master_text": by_name[mname]["lines"]})
        if "stamina" in (ov.get("cost") or {}) and ov["cost"]["stamina"] != (mc.get("cost") or {}).get("stamina", 0):
            out.append({"name": name, "kind": "cost", "detail": f"override {ov['cost']} / master {mc.get('cost')}"})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cards", action="store_true")
    ap.add_argument("--items", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--show", type=int, default=5)
    ap.add_argument("--overrides", action="store_true")
    a = ap.parse_args()
    both = not a.cards and not a.items
    md = master_dir()
    if not (md / "cards.json").is_file():
        sys.exit("no master data: run tools/exam/masterdata.py first")
    if a.overrides:
        diffs = check_overrides(json.loads((RULES_DIR / "overrides.json").read_text()),
                                json.loads((md / "cards.json").read_text()))
        for d in diffs:
            print(f"  [{d['kind']}] {d['name']}: {d.get('detail', '')} {d.get('master_text', '')}")
        print(f"overrides from master data: {len(diffs)} differ")
        sys.exit(1 if diffs else 0)
    report = {}
    if a.cards or both:
        report["cards"] = check_cards(json.loads((RULES_DIR / "cards.json").read_text()),
                                      json.loads((md / "cards.json").read_text()))
    if a.items or both:
        report["items"] = check_items(json.loads((RULES_DIR / "items.json").read_text()),
                                      json.loads((md / "items.json").read_text()))
    for what, diffs in report.items():
        kinds = collections.Counter(d["kind"] for d in diffs)
        print(f"{what}: {len({d['name'] for d in diffs if d['kind'] != 'name'})} with differences; "
              + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))
        for k in kinds:
            for d in [d for d in diffs if d["kind"] == k][:a.show]:
                print(f"  [{k}] {d['name']}: {d.get('detail', '')}")
                if "db_rules" in d:
                    print(f"      DB     {d['db_text']}\n             {d['db_rules']!r}")
                    print(f"      master {d['master_text']}\n             {d['master_rules']!r}")
    if a.out:
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
