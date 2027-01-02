"""Text → rules: the only place card, P item and stage text is parsed (with the parser in effects.py).

    compile_card(zukan_entry)      → card rule entry {plan, type, …, rules, rule_text, source_text, status}
    compile_item(zukan_entry)      → P item rule entry
    compile_catalogue(zukan)       → ({name: card entry}, {name: item entry}) for rules/cards.json, items.json
    compile_stage(config)          → the config plus a `rules` section (events, items, custom cards)

`tools/exam/compile_rules.py` writes the DB; the road agent calls `compile_stage` when it saves a stage;
the gateway compiles a posted config that has no up-to-date `rules`. Nothing on the play path imports this.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .customs import card_lines, describe
from .effects import Unknown, _walk, load_entries, parse_card, parse_stage_text, zukan_path
from .rulelang import (
    apply_override, card_db, card_to_rule, effects_of, item_db, render, rules_of, stage_source,
)


def _status(effects) -> str:
    return "partial" if any(isinstance(e, Unknown) for e in _walk(effects)) else "ok"


def compile_card(entry: dict) -> dict:
    c = parse_card(entry)
    d = card_to_rule(c)
    d["status"] = "partial" if c.unknown else "ok"
    if entry.get("icon"):
        d["icon"] = entry["icon"]
    return d


def compile_text(text) -> tuple[list[dict], str, str]:
    """The exam language only. Use compile_item for complete P-item descriptions."""
    eff = parse_stage_text(text)
    return rules_of(eff), render(eff), _status(eff)


@lru_cache(maxsize=2)
def _item_lines(path: Path, mtime_ns: int) -> dict[str, tuple]:
    """Recover original line boundaries only for an unambiguous full-text match."""
    from .resolve import battle_text

    index = {}
    for row in json.loads(path.read_text()):
        lines = tuple(row.get("lines") or ())
        text = "".join(lines)
        for key in (text, battle_text(text)):
            name = row.get("name", "")
            prev, prev_name = index.setdefault(key, (lines, name))
            if prev != lines or name != prev_name:
                index[key] = (prev if prev == lines else None, "")
    return index


def _canonical_lines(lines):
    from .master import master_dir

    path = master_dir() / "items.json"
    if path.is_file():
        key = "".join(lines).lstrip("？?")
        try:
            original, name = _item_lines(path, path.stat().st_mtime_ns).get(key, (None, ""))
            return original or lines, name
        except (OSError, ValueError):
            pass  # an absent or incomplete extract does not block raw OCR
    return lines, ""


def require_item_parser():
    """Load the Rust P-item parser and challenge-path classifier, failing closed if absent.

    Compiling persistent rule DBs (`rules/items.json`) without `gk_py`'s P-item exports
    would silently strip every `item_spec` and downgrade supported map/Challenge items to
    `partial`. DB compilers must fail closed rather than emit degraded JSON.
    """
    from . import _rust

    mod = _rust.load()
    parse = getattr(mod, "parse_p_item", None)
    challenge = getattr(mod, "p_item_challenge_path", None)
    if parse is None or challenge is None:
        missing = [name for name, fn in (("parse_p_item", parse), ("p_item_challenge_path", challenge)) if fn is None]
        raise RuntimeError(
            f"gk_py extension is missing {', '.join(missing)}; "
            "rebuild gk-py (cargo build --release -p gk-py or tools/exam/build_rust.py --fast)"
        )
    return parse, challenge


def item_parser():
    from . import _rust

    try:
        return getattr(_rust.load(), "parse_p_item", None)
    except RuntimeError:
        return None


def item_description(text, name: str = "", *, require_parser: bool = False) -> dict | None:
    """Rust P-item grammar. Only complete descriptions return a specification."""
    if require_parser:
        parser, challenge_check = require_item_parser()
    else:
        parser = item_parser()
        if parser is None:  # rolling update with an older host extension
            return None
        from . import _rust

        challenge_check = getattr(_rust.load(), "p_item_challenge_path", None)
    raw = parser("".join(text))
    if raw is None:
        return None
    result = json.loads(raw)
    spec = {**result["description"], "map_trigger": result["map"] is not None}
    if name and (spec["hard"] or spec["event"] == "常時"):
        if challenge_check and (path := challenge_check(name, "".join(text))):
            spec["challenge_path"] = path
    return spec


def compile_item(entry: dict, *, require_parser: bool = False) -> dict:
    lines = entry.get("effects") or []
    if isinstance(lines, str):
        lines = [lines]
    # Joining +6 and 5ターン後 loses their boundary, and the battle UI
    # rewrites レッスン even inside effect bodies. Keep source_text as received.
    canonical, name = _canonical_lines(lines)
    rules, text, status = compile_text(canonical)
    spec = None
    if not rules or status == "partial":
        spec = item_description(canonical, entry.get("name") or name, require_parser=require_parser)
        if spec:
            # Keep existing partial battle implementations. Produce and mixed
            # effects must never leak into the battle as unconditional bonuses.
            if spec["domain"] != "battle":
                rules, text = [], ""
            status = "ok" if spec["map_trigger"] or spec.get("challenge_path") else "partial"
        else:
            status = "partial"
    d = {"plan": entry.get("type") or "", "rarity": entry.get("rarity") or "", "upgraded": bool(entry.get("upgraded")),
         "rules": rules, "rule_text": text, "source_text": list(lines), "status": status}
    if spec:
        d["item_spec"] = spec
    if entry.get("icon"):
        d["icon"] = entry["icon"]
    return d


def compile_drink(entry: dict) -> dict:
    rules, text, status = compile_text(entry.get("effects") or [])
    d = {"plan": entry.get("type") or "", "rarity": entry.get("rarity") or "",
         "rules": rules, "rule_text": text, "source_text": list(entry.get("effects") or []),
         "status": status if rules else "partial"}
    if entry.get("icon"):
        d["icon"] = entry["icon"]
    return d


_MASTER_RARITY = {"Ssr": "SSR", "Sr": "SR", "R": "R", "N": "N", "Legend": "legend"}
_MASTER_COST_RES = {
    "ExamCardPlayAggressive": "やる気", "ExamFullPowerPoint": "全力値", "ExamParameterBuff": "好調",
    "ExamLessonBuff": "集中", "ExamReview": "好印象", "ExamParameterBuffMultiplePerTurn": "絶好調",
}


def master_card_entry(mc: dict, icon: str | None = None) -> dict:
    """One master/cards.json record → zukan-shaped entry for `compile_card`."""
    flags = set(mc.get("flags") or ())
    lines = list(mc.get("lines") or [])
    if "start_in_hand" in flags and not any("開始時手札に入る" in l for l in lines):
        lines.append("レッスン開始時手札に入る")
    if mc.get("force_stamina"):
        cost = {"kind": "stamina_direct", "value": int(mc["force_stamina"])}
    elif mc.get("cost"):
        cost = {"kind": "resource", "value": int(mc["cost"][1]),
                "resource": _MASTER_COST_RES.get(mc["cost"][0], "")}
    else:
        cost = {"kind": "stamina", "value": int(mc.get("stamina") or 0)}
    rarity = _MASTER_RARITY.get(mc.get("rarity") or "", mc.get("rarity") or "")
    d = {
        "name": mc["name"], "effects": lines, "type": mc.get("plan") or "",
        "upgraded": bool(mc.get("upgrade")),
        "tags": (["レッスン中1回"] if "once" in flags else []) + (["重複不可"] if "unique" in flags else []),
        "card": {"card_type": mc.get("type") or "active", "rarity": rarity, "cost": cost},
    }
    if icon:
        d["icon"] = icon
    return d


def master_item_entry(mi: dict, icon: str | None = None) -> dict:
    """One master/items.json record → zukan-shaped entry for `compile_item`."""
    rarity = _MASTER_RARITY.get(mi.get("rarity") or "", mi.get("rarity") or "")
    d = {"name": mi["name"], "effects": list(mi.get("lines") or []), "type": mi.get("plan") or "",
         "rarity": rarity, "upgraded": mi["name"].endswith("+")}
    if icon:
        d["icon"] = icon
    return d


def master_drink_entry(md: dict, icon: str | None = None) -> dict:
    """One master/drinks.json record → zukan-shaped entry for `compile_drink`."""
    rarity = _MASTER_RARITY.get(md.get("rarity") or "", md.get("rarity") or "")
    d = {"name": md["name"], "effects": list(md.get("lines") or []), "type": md.get("plan") or "",
         "rarity": rarity}
    if icon:
        d["icon"] = icon
    return d


_ALIAS_SIG = ("rules", "item_spec", "cost", "use_if", "upgraded", "type", "plan")


def _link_aliases(db: dict[str, dict], master_names: set[str]) -> None:
    """Mark every OCR-alias entry of a compiled rule DB (a key that is not a master name) with `alias_of`, the
    master name it stands for, so one card / item / drink has one canonical spelling everywhere (the master
    name; the agent, the resolver and `ScreenCatalog` map an alias to it). A zukan name paired with a master
    name already carries it; a zukan leftover (`步`, `気分転换`, `心·技·体`) is linked to the master entry with
    the same compiled rules when exactly one has them (the closest name among several), else left unlinked."""
    from difflib import SequenceMatcher

    from .gbench import _norm

    def sig(e: dict) -> str:
        return json.dumps([e.get(k) for k in _ALIAS_SIG], sort_keys=True, ensure_ascii=False)

    by_sig: dict[str, list[str]] = {}
    for n in master_names:
        if n in db:
            by_sig.setdefault(sig(db[n]), []).append(n)
    for name, entry in db.items():
        if name in master_names or entry.get("alias_of"):
            continue
        cands = sorted(by_sig.get(sig(entry), ()))
        if len(cands) > 1:
            ratio = {c: SequenceMatcher(None, _norm(name), _norm(c)).ratio() for c in cands}
            best = max(cands, key=lambda c: ratio[c])
            cands = [best] if ratio[best] >= 0.5 else []
        if cands:
            entry["alias_of"] = cands[0]


def compile_master_drinks(master_drinks: list[dict], zukan: dict | None = None) -> dict[str, dict]:
    """Pinned master drinks.json → drinks rule DB, attaching icon paths and OCR-name aliases from `zukan`."""
    from .gbench import Pairing

    zdrinks = {e["name"]: e for e in (zukan or {}).get("kinds", {}).get("drink", [])}
    dpair = Pairing(sorted({d["name"] for d in master_drinks}), list(zdrinks)) if zdrinks else None
    drinks: dict[str, dict] = {}
    zukan_matched: set[str] = set()
    for md in master_drinks:
        if md["name"] in drinks:
            continue
        zname = dpair.get(md["name"]) if dpair else None
        icon = zdrinks[zname].get("icon") if zname and zname in zdrinks else None
        compiled = compile_drink(master_drink_entry(md, icon))
        drinks[md["name"]] = compiled
        if zname:
            zukan_matched.add(zname)
            if zname != md["name"]:
                drinks[zname] = {**compiled, "alias_of": md["name"]}
    for zn, ze in zdrinks.items():
        if zn not in zukan_matched and zn not in drinks:
            drinks[zn] = compile_drink(ze)
    _link_aliases(drinks, {md["name"] for md in master_drinks})
    return drinks


def compile_catalogue_drinks(zukan: dict) -> dict[str, dict]:
    """The P図鑑 scrape → drinks rule DB."""
    drinks: dict[str, dict] = {}
    for e in zukan.get("kinds", {}).get("drink", []):
        if e["name"] not in drinks:
            drinks[e["name"]] = compile_drink(e)
    return drinks


def compile_master(master_cards: list[dict], master_items: list[dict], zukan: dict | None = None,
                   overrides: dict | None = None, *, require_parser: bool = True) -> tuple[dict[str, dict], dict[str, dict]]:
    """Pinned master extract → (cards, items) rule DBs, attaching icon paths and OCR-name aliases from
    `zukan` (when given) so live perception, P図鑑 and old traces resolve cleanly to the master rules."""
    from .gbench import Pairing

    zcards = {e["name"]: e for e in (zukan or {}).get("kinds", {}).get("card", [])}
    zitems = {e["name"]: e for e in (zukan or {}).get("kinds", {}).get("item", [])}

    cpair = Pairing([c["name"] for c in master_cards], list(zcards)) if zcards else None
    cards: dict[str, dict] = {}
    zukan_matched_cards: set[str] = set()
    aliases_of: dict[str, list[str]] = {}
    for mc in master_cards:
        zname = cpair.get(mc["name"]) if cpair else None
        icon = zcards[zname].get("icon") if zname and zname in zcards else None
        compiled = compile_card(master_card_entry(mc, icon))
        cards[mc["name"]] = compiled
        if zname:
            zukan_matched_cards.add(zname)
            if zname != mc["name"]:
                cards[zname] = {**compiled, "alias_of": mc["name"]}
                aliases_of.setdefault(mc["name"], []).append(zname)
    for zn, ze in zcards.items():
        if zn not in zukan_matched_cards and zn not in cards:
            cards[zn] = compile_card(ze)

    for name, ov in (overrides or {}).items():
        if name.startswith("_"):
            continue
        cards[name] = apply_override(cards.get(name) or {}, ov)
        for alias in aliases_of.get(name, ()):
            cards[alias] = apply_override(cards.get(alias) or {}, ov)

    # Skip tower stage-gimmick items (shared generic names like 初星ライト（紫）); they live in road.json stage_items
    non_tower = [i for i in master_items if not str(i.get("id") or "").startswith("pitem_tower_001-")]
    if require_parser and (non_tower or zitems):
        require_item_parser()
    ipair = Pairing(sorted({i["name"] for i in non_tower}), list(zitems)) if zitems else None
    items: dict[str, dict] = {}
    zukan_matched_items: set[str] = set()
    for mi in non_tower:
        if mi["name"] in items:
            continue
        zname = ipair.get(mi["name"]) if ipair else None
        icon = zitems[zname].get("icon") if zname and zname in zitems else None
        compiled = compile_item(master_item_entry(mi, icon), require_parser=require_parser)
        items[mi["name"]] = compiled
        if zname:
            zukan_matched_items.add(zname)
            if zname != mi["name"]:
                items[zname] = {**compiled, "alias_of": mi["name"]}
    for zn, ze in zitems.items():
        if zn not in zukan_matched_items and zn not in items:
            items[zn] = compile_item(ze, require_parser=require_parser)
    _link_aliases(cards, {mc["name"] for mc in master_cards})
    # OCR aliases inherit the master's actual search constraint. An SSR
    # having a one-copy deck limit is not sufficient to identify a signature.
    signatures = {c["name"] for c in master_cards if c.get("search_tag") == "idol-unique"}
    for name, rule in cards.items():
        if rule.get("alias_of", name) in signatures:
            rule["search_tag"] = "idol-unique"
    _link_aliases(items, {mi["name"] for mi in non_tower})
    return cards, items


def compile_catalogue(zukan: dict, overrides: dict | None = None,
                      *, require_parser: bool = True) -> tuple[dict[str, dict], dict[str, dict]]:
    """The P図鑑 scrape → (cards, items) rule DBs. A later duplicate name keeps the first entry."""
    cards: dict[str, dict] = {}
    for e in zukan["kinds"].get("card", []):
        if e["name"] not in cards:
            cards[e["name"]] = compile_card(e)
    for name, ov in (overrides or {}).items():
        if not name.startswith("_"):
            cards[name] = apply_override(cards.get(name) or {}, ov)
    items: dict[str, dict] = {}
    for e in zukan["kinds"].get("item", []):
        if e["name"] not in items:
            items[e["name"]] = compile_item(e, require_parser=require_parser)
    return cards, items


def parse_catalogue(path: str | Path | None = None):
    """name → Card parsed straight from zukan.json (the pre-rules path; for coverage and checks)."""
    out = {}
    for e in load_entries(path or zukan_path()):
        out.setdefault(e["name"], parse_card(e))
    return out


def _entry_from_rule(name: str, base: dict, lines: list[str], meta: dict | None = None) -> dict:
    """A zukan-shaped entry for `parse_card` from a DB entry and replacement effect lines; `meta` (customs.meta)
    changes the 体力 cost and the once flag."""
    cost = dict(base.get("cost") or {})
    flags = set(base.get("flags") or ())
    meta = meta or {}
    if meta.get("force_stamina") is not None and cost.get("direct"):
        cost["stamina"] = meta["force_stamina"]
    elif meta.get("stamina") is not None and not cost.get("direct"):
        cost["stamina"] = meta["stamina"]
    flags = (flags - set(meta.get("drop") or ())) | {f for f in meta.get("add") or () if f in ("once", "unique")}
    return {
        "name": name, "effects": list(lines), "type": base.get("plan") or "", "upgraded": bool(base.get("upgraded")),
        "tags": (["レッスン中1回"] if "once" in flags else []) + (["重複不可"] if "unique" in flags else []),
        "card": {"card_type": base.get("type") or "active", "rarity": base.get("rarity") or "",
                 "cost": {"kind": "stamina_direct" if cost.get("direct") else "stamina",
                          "value": cost.get("stamina") or 0}},
    }


def compile_custom(name: str, lines, db: dict | None = None) -> dict:
    """A customised memory card: the DB entry's metadata with the customised lines compiled. `lines` is a
    customisation record (gk.exam.customs: effects applied to the DB entry's text), a master variant dict
    (`{"variant": {lines, flags, stamina, force_stamina, cost}, "base": card_name}`), or a list of lines."""
    from .customs import lines_of

    all_db = db if db is not None else card_db()
    if isinstance(lines, dict) and "variant" in lines:
        base_name = lines.get("base") or name
        base = all_db.get(base_name) or {}
        v = lines["variant"]
        mc = {
            "name": name, "plan": base.get("plan") or "", "type": base.get("type") or "active",
            "rarity": base.get("rarity") or "", "upgrade": 1 if base.get("upgraded") else 0,
            "stamina": v.get("stamina", 0), "force_stamina": v.get("force_stamina", 0),
            "cost": v.get("cost"), "flags": v.get("flags") or [], "lines": v.get("lines") or [],
        }
        result = compile_card(master_card_entry(mc, base.get("icon")))
        if base.get("search_tag") == "idol-unique":
            result["search_tag"] = "idol-unique"
        return result

    base = all_db.get(name) or {}
    lines, meta, missing = lines_of(lines, list(base.get("source_text") or []))
    d = compile_card(_entry_from_rule(name, base, lines, meta))
    if base.get("search_tag") == "idol-unique":
        d["search_tag"] = "idol-unique"
    if missing:
        d["status"] = "partial"
        d["custom_missing"] = missing
    if not d.get("cost", {}).get("resources") and (base.get("cost") or {}).get("resources"):
        d["cost"]["resources"] = dict(base["cost"]["resources"])   # a resource cost not written as a line
    if base.get("icon"):
        d["icon"] = base["icon"]
    return d


def _challenge_rules(config: dict) -> dict[str, tuple[str, list[dict]]]:
    """Only exact equipped descriptions can consume the map's trigger counts."""
    context = config.get("challenge") or {}
    counts = context.get("counts")
    lesson = config.get("is_lesson")
    if not lesson and not counts:
        return {}  # no acquisition history on a cold exam attach
    texts = {t if isinstance(t, str) else "".join(t) for t in config.get("items") or ()}
    texts = {t for t in texts if "以降の試験開始時のみ" in t}
    if not texts:
        return {}
    from . import produce_pick

    db = item_db()
    out = {}
    # An archived lesson can establish the exam-only scope from the exact item
    # description even if the old recorder did not save names or counters.
    for name in context.get("items", db if lesson else ()):
        text = "".join(db.get(name, {}).get("source_text") or ())
        if text not in texts:
            continue
        projection = produce_pick.challenge_triggers([name], counts)
        if projection.get("has_exam_buff"):
            out[text] = (name, [] if lesson else projection["exam_effects"])
    return out


def compile_stage(config: dict, db: dict | None = None) -> dict:
    """The config with a `rules` section: per-turn events, P items and customised cards as rules.

    rules = {"source": hash of the text, "events": {turn: [rule]}, "event_text": {turn: readable},
             "items": [[rule]], "item_text": [readable], "custom": {name: card entry}, "partial": [what has
             unknown text]}"""
    events, event_text, items, item_text, partial = {}, {}, [], [], []
    for t, text in sorted((config.get("events") or {}).items(), key=lambda kv: int(kv[0])):
        r, txt, st = compile_text(text)
        events[str(t)], event_text[str(t)] = r, txt
        if st == "partial":
            partial.append(f"イベント T{t}: {text}")
    challenge = _challenge_rules(config)
    passives, item_specs = {}, {}
    for text in config.get("items") or []:
        key = "".join(text) if isinstance(text, list) else text
        if projected := challenge.pop(key, None):
            name, r = projected
            passives[str(len(items))] = name
            txt = render(effects_of(r)) if r else ("試験のみ" if config.get("is_lesson") else "未発動")
            st = "ok"
        else:
            item = compile_item({"effects": text})
            r, txt, st = item["rules"], item["rule_text"], item["status"]
            if spec := item.get("item_spec"):
                path = spec.get("challenge_path")
                if path in ("school", "every3"):
                    # The normal projection above handles known counters, including zero.
                    # A cold exam cannot infer them from item ownership alone.
                    st = "partial"
                elif path == "textbook" and config.get("is_lesson"):
                    st = "partial"  # produce_sim supplies the boost, standalone lessons do not
                item_specs[str(len(items))] = spec
        items.append(r)
        item_text.append(txt)
        if st == "partial":
            scope = item_specs.get(str(len(items) - 1), {}).get("challenge_path")
            label = "発動履歴なし" if scope in ("school", "every3") else "レッスン補正未反映" if scope == "textbook" else ""
            partial.append(f"Pアイテム{f' ({label})' if label else ''}: {''.join(text)}")
    custom = {}
    records = config.get("custom_effects") or {}   # the records behind lines the console sends back (as_lines)
    for name, value in (config.get("custom") or {}).items():
        rec = records.get(name)
        if isinstance(value, list) and isinstance(rec, dict) and card_lines(name, rec, db) == value:
            value = rec   # keeps the 体力 cost and flag edits the lines cannot carry
        custom[name] = compile_custom(name, value, db)
        if custom[name]["status"] == "partial":
            partial.append(f"{name} (custom): {describe(value)}")
    rules = {"source": stage_source(config), "events": events, "event_text": event_text, "items": items,
             "item_text": item_text, "custom": custom, "partial": partial}
    if config.get("custom_instances"):
        edits = {}
        for key, row in config["custom_instances"].items():
            index, name = int(key), row["name"]
            if (not 0 <= index < len(config["deck"]) or config["deck"][index] != name
                    or name in custom or str(index) in edits):
                raise ValueError(f"conflicting or stale customization at index {key}")
            rule = compile_custom(name, row["record"], db)
            if rule["status"] != "ok":
                raise ValueError(f"incomplete customization for {name}")
            edits[str(index)] = {"name": name, "rule": rule}
        rules["custom_instances"] = edits
    if config.get("custom_unresolved"):
        partial.extend(f"{name} (unverified training copy)" for name in config["custom_unresolved"])
    if item_specs:
        rules["item_specs"] = item_specs
    if passives:
        rules["challenge"] = passives
    return {**config, "rules": rules}


def ensure_compiled(config: dict, db: dict | None = None) -> dict:
    """compile_stage unless the config's `rules` already match its text."""
    from .rulelang import is_compiled
    return config if is_compiled(config) else compile_stage(config, db)


def dumps(data, level: int = 0) -> str:
    """JSON with one rule (an object with `do` or `test`) per line, for readable diffs."""
    pad, inner = " " * level, " " * (level + 1)
    if isinstance(data, dict) and data and not ("do" in data or "test" in data or "map_trigger" in data):
        body = ",\n".join(f"{inner}{json.dumps(k, ensure_ascii=False)}: {dumps(v, level + 1)}" for k, v in data.items())
        return "{\n" + body + "\n" + pad + "}"
    if isinstance(data, list) and any(isinstance(x, (dict, list)) for x in data):
        return "[\n" + ",\n".join(inner + dumps(x, level + 1) for x in data) + "\n" + pad + "]"
    return json.dumps(data, ensure_ascii=False, separators=(", ", ": "))


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(data) + "\n")
