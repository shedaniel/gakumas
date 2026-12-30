"""Snap OCR'd names to masterdata entries: a thin facade over Rust `gk-produce::resolve`.

Every name the agent reads (skill cards, P-items, P-drinks, idols, support cards, memories and memory abilities; event
titles once a catalog is registered) is a *query*: it resolves to the closest masterdata entry of
`$GK_DATA/master` (`cards.json`, `items.json`, `drinks.json`, the idols of `produce_hajime_legend.json`,
`supports.json`, `memories.json`)
and the agent carries the canonical name and id forward, never the raw string. A resolution carries a
`confidence` in 0..1; below `LOW_CONFIDENCE` a caller may re-read once from a fresh frame, and a still-bad
read is logged and snapped anyway.

The safety `ProduceGuard` never sees resolved names: it keeps inspecting the raw OCR text.

One spelling per card / item / drink: the master name, which is also the rule DB's key. The rule DB keeps
OCR-alias keys too (`POW!`, `ハッピー♪ +`, `步`), each marked `alias_of` its master name; a read that is
already such a key maps straight to that name (`rules_canonical`), and the resolver knows the aliases
(`add_rule_aliases`) so it never snaps one elsewhere. `ScreenCatalog` returns the same spelling.

Without the master extract or the Rust module the helpers only map rule-DB aliases (and log once).
Tests inject a fixture resolver with `use_resolver()`.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import _rust, master, rulelang

log = logging.getLogger("gk.exam.resolve")

LOW_CONFIDENCE = 0.6
_FILES = ("cards.json", "items.json", "drinks.json", "produce_hajime_legend.json", "supports.json", "memories.json")
_RULE_FILES = ("cards.json", "overrides.json", "items.json", "drinks.json")

_LOCK = threading.Lock()
_CACHE: tuple[tuple, Any] | None = None
_OVERRIDE: Any | None = None
_WARNED = False


_DISABLED = object()


def use_resolver(resolver: Any | None | bool) -> None:
    """Force `resolver()` to return this object (a `gk_py.PyMasterResolver`); `False` disables snapping (tests
    whose fixtures use made-up names); `None` restores loading from `$GK_DATA/master`."""
    global _OVERRIDE
    _OVERRIDE = _DISABLED if resolver is False else resolver


def build_resolver(catalogs: Mapping[str, Sequence[Mapping[str, Any]]]) -> Any:
    """A `PyMasterResolver` from `{kind: [{id, name, plan?, rarity?, desc?, aliases?}]}` (tests, extra catalogs)."""
    r = _rust.load().PyMasterResolver()
    for kind, entries in catalogs.items():
        r.set_catalog(kind, json.dumps(list(entries), ensure_ascii=False))
    return r


def resolver(master_dir: str | Path | None = None) -> Any | None:
    """The cached `PyMasterResolver` over `$GK_DATA/master` (reloaded when a file changes), else None."""
    global _CACHE, _WARNED
    if _OVERRIDE is not None:
        return None if _OVERRIDE is _DISABLED else _OVERRIDE
    d = Path(master_dir) if master_dir is not None else master.master_dir()
    rd = rulelang.rules_dir()
    stamp = tuple((f, (d / f).stat().st_mtime if (d / f).is_file() else None) for f in _FILES)
    rstamp = tuple((rd / f).stat().st_mtime if (rd / f).is_file() else None for f in _RULE_FILES)
    key = (str(d), stamp, str(rd), rstamp)
    with _LOCK:
        if _CACHE is not None and _CACHE[0] == key:
            return _CACHE[1]
        r = None
        if any(m is not None for _, m in stamp):
            try:
                r = _rust.load().PyMasterResolver.from_dir(str(d))
                if (rd / "cards.json").is_file():
                    r.add_rule_aliases(str(rd))
            except Exception as exc:  # noqa: BLE001 - no Rust module / unreadable extract: names stay as read
                if not _WARNED:
                    log.warning("masterdata resolver unavailable (%s): OCR names are kept as read", exc)
                    _WARNED = True
        elif not _WARNED:
            log.warning("no master extract in %s: OCR names are kept as read (run tools/exam/masterdata.py)", d)
            _WARNED = True
        _CACHE = (key, r)
        return r


def _plans(plan: str | Iterable[str] | None) -> list[str] | None:
    if not plan:
        return None
    return [plan] if isinstance(plan, str) else [p for p in plan if p]


def resolve(kind: str, text: str, desc: str | None = None, *, plan: str | Iterable[str] | None = None,
            **constraints: Any) -> dict | None:
    """Resolve one read: `{id, name, confidence, low_confidence, matched_by, desc, …}` or None (no master)."""
    r = resolver()
    if r is None or not (text or desc):
        return None
    res = r.resolve(kind, text or "", desc or None, plans=_plans(plan), **constraints)
    if res is not None and res.get("low_confidence"):
        log.info("low-confidence %s read %r → %s (%.2f; runner-up %s)", kind, text, res["name"],
                 res["confidence"], res.get("runner_up"))
    return res


_RULE_DBS = {"card": rulelang.card_db, "item": rulelang.item_db, "drink": rulelang.drink_db}
_ALIAS_CACHE: dict[str, tuple[int, dict[str, str], dict[str, str]]] = {}


def _fold(name: str) -> str:
    """Width / spacing fold for spelling comparisons (`POW!` = `POW！`, `ハッピー♪ +` = `ハッピー♪+`)."""
    return unicodedata.normalize("NFKC", name).replace(" ", "").replace("\u3000", "")


def _rule_names(kind: str) -> tuple[dict[str, str], dict[str, str]]:
    """(rule-DB key → canonical name, folded key → canonical name) for `kind`, cached per DB object."""
    load = _RULE_DBS.get(kind)
    if load is None:
        return {}, {}
    try:
        db = load()
    except FileNotFoundError:
        return {}, {}
    got = _ALIAS_CACHE.get(kind)
    if got is not None and got[0] == id(db):
        return got[1], got[2]
    exact = {k: str(e.get("alias_of") or k) for k, e in db.items()}
    folded: dict[str, str] = {}
    for k, c in exact.items():
        # Prefer a master name's own fold over an alias that folds the same.
        if k == c or _fold(k) not in folded:
            folded[_fold(k)] = c
    _ALIAS_CACHE[kind] = (id(db), exact, folded)
    return exact, folded


def rules_canonical(kind: str, name: str) -> str | None:
    """The canonical spelling of a name that is already a rule-DB key (or one up to width / spacing):
    the master name for an OCR alias (`步` → `一歩`, `POW!` → `POW！`), the key itself otherwise; None when
    the name is not in the rule DB."""
    n = (name or "").strip()
    if not n:
        return None
    exact, folded = _rule_names(kind)
    return exact.get(n) or folded.get(_fold(n))


def card_key(name: str) -> str:
    """The one spelling to compare card names by (deck vs picker vs battle read)."""
    n = (name or "").strip()
    return rules_canonical("card", n) or _fold(n)


def canonical(kind: str, text: str, desc: str | None = None, *, plan: str | Iterable[str] | None = None,
              **constraints: Any) -> str:
    """The canonical masterdata name for one read. A read that is already a rule-DB key (or alias) is its
    canonical name directly; anything else is resolved. Without a resolver the read comes back as is."""
    if not desc and (hit := rules_canonical(kind, text)):
        return hit
    res = resolve(kind, text, desc, plan=plan, **constraints)
    return res["name"] if res else (text or "").strip()


def canonical_list(kind: str, names: Sequence[str], *, plan: str | Iterable[str] | None = None,
                   unique: bool | None = None) -> list[str]:
    """A read list snapped to canonical names (description fragments and, for unique kinds, duplicates
    dropped). A row that is already a rule-DB key keeps its canonical name. Without a resolver only rule-DB
    aliases are mapped."""
    cleaned = [str(n).strip() for n in names if str(n or "").strip()]
    r = resolver()
    if r is None or not cleaned:
        return [rules_canonical(kind, n) or n for n in cleaned]
    names_out = []
    for le in r.resolve_list(kind, cleaned, plans=_plans(plan), unique=unique):
        if le["role"] != "entry":
            continue
        res = le["resolution"]
        hit = rules_canonical(kind, cleaned[le["index"]])
        # A rule-DB key is its own canonical card, unless the list kept this row as the `+` copy of a pair.
        names_out.append(hit if hit and hit.endswith("+") == bool(res.get("upgraded")) else res["name"])
    return names_out


def battle_text(desc: str) -> str:
    """Master description as the battle shows it (「レッスン内N回」 → 「試験・ステージ内N回」, as `complete_items`)."""
    return desc.replace("レッスン", "試験・ステージ")


@dataclass
class SnappedItems:
    """`snap_items` result: canonical name → battle text, plus what happened to each read row."""
    items: dict[str, str] = field(default_factory=dict)
    resolutions: dict[str, dict] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    low: list[str] = field(default_factory=list)  # "read → canonical (confidence)" of low-confidence rows


def snap_items(read: Mapping[str, str], *, plan: str | Iterable[str] | None = None,
               prefer_ids: Sequence[str] | None = None) -> SnappedItems:
    """Resolve a read P-item list (`{OCR name: OCR text}`) to masterdata.

    Each kept item is keyed by its canonical name and carries the **master** description (never the OCR
    text, which drops characters: `スルド使用後…スア上昇`). A row that is a description line / wrapped tail of
    a listed item (`名前に「基本」を含むスドを除`, `外に移動`) is dropped, and so is a second copy of a listed item
    (`王子様隠しかほちや`); the `+` copy wins. Without a resolver the read comes back unchanged.
    """
    rows = [(str(k), str(v or "")) for k, v in read.items() if str(k or "").strip()]
    r = resolver()
    out = SnappedItems()
    if r is None or not rows:
        out.items = dict(rows)
        return out
    listed = r.resolve_list("item", [(k, v or None) for k, v in rows], plans=_plans(plan),
                            prefer_ids=list(prefer_ids) if prefer_ids else None, unique=True)
    by_index = {le["index"]: le for le in listed}
    for i, (name, text) in enumerate(rows):
        le = by_index.get(i)
        if le is None:
            out.notes.append(f"{name!r}: unreadable, dropped")
            continue
        res = le["resolution"]
        role = le["role"]
        if role == "description":
            parent = rows[le["of_index"]][0] if le.get("of_index") is not None else "?"
            out.notes.append(f"{name!r}: a description line of {parent!r}, dropped")
            continue
        if role == "duplicate":
            out.notes.append(f"{name!r}: a second copy of {res['name']}, dropped")
            continue
        canon = res["name"]
        out.items[canon] = battle_text(res.get("desc") or "") or text
        out.resolutions[canon] = res
        if canon != name:
            out.notes.append(f"{name!r} → {canon} ({res['confidence']:.2f}, {res['matched_by']})")
        if res.get("low_confidence"):
            out.low.append(f"{name} → {canon} ({res['confidence']:.2f})")
    return out


_MAP_TRIGGER = re.compile(
    r"プロデュース中\d+回|強化時|削除時|チェンジ時|選択時|獲得時|購入時|活動支給|差し入れ|相談|営業|授業|おでかけ|特別指導"
    r"|レッスン終了時|試験・ステージ終了時"
)


# A trigger that fires inside a battle: the battle's start (`次の試験・ステージ開始時`, `オーディション開始時`,
# `以降の試験開始時のみ`; 「レッスン」 is how master text says 試験・ステージ), a turn, or a card use.
_BATTLE_TRIGGER = re.compile(
    r"(?:試験・ステージ|試験|ステージ|オーディション|レッスン)開始時|ターン開始時|ターン終了時|使用時|使用後"
)


def is_map_only(text: str) -> bool:
    """A P-item whose effect fires on the produce map (強化時, 選択時, 授業・営業終了時, プロデュース中N回, …)
    and never in a battle. Such items stay in the produce state but are left out of a battle's item list
    so the console does not count them as 未対応. An item counts only when none of its compiled rules
    is a battle rule and its text names no battle trigger: `N.I.Aパンフ（白）` 「オーディション開始時、…
    （プロデュース中3回）」 and `強化バンド` 「授業・営業終了時、…次の試験・ステージ開始時、やる気+2」 are battle
    items (未対応 while uncompiled)."""
    from .compiler import compile_text, item_description, item_parser

    if item_parser() is not None:
        spec = item_description(text) if text else None
        return bool(spec and spec["domain"] == "map")
    # Compatibility only while a running host still has the previous extension.
    if not text or not _MAP_TRIGGER.search(text) or _BATTLE_TRIGGER.search(text):
        return False
    rules, _, _ = compile_text(text)
    return not any(rule.get("do") != "unknown" for rule in rules)


# Idol Road tower (`pitem_tower_*`) and Contest / Idol Road stage-gimmick (`pitem_XX-0-YYY-0-NNN`)
# P-item IDs in `$GK_DATA/master/items.json`. These stage-only items can never appear in Produce.
_NON_PRODUCE_ITEM_ID_RE = re.compile(r"^(?:pitem_tower_|pitem_\d+-0-\d+-\d+-\d+$)")
_NON_PRODUCE_ITEMS_CACHE: tuple[tuple[str, float | None], frozenset[str] | None] | None = None


def _non_produce_item_names(master_dir: str | Path | None = None) -> frozenset[str] | None:
    """Return folded names of items whose every `items.json` entry is a non-produce stage/tower ID."""
    global _NON_PRODUCE_ITEMS_CACHE
    p = (Path(master_dir) if master_dir is not None else master.master_dir()) / "items.json"
    mtime = p.stat().st_mtime if p.is_file() else None
    key = (str(p), mtime)
    with _LOCK:
        if _NON_PRODUCE_ITEMS_CACHE is not None and _NON_PRODUCE_ITEMS_CACHE[0] == key:
            return _NON_PRODUCE_ITEMS_CACHE[1]
    if mtime is None:
        out = None
    else:
        raw = json.loads(p.read_text())
        stage_only: set[str] = set()
        produce_legal: set[str] = set()
        for entry in raw if isinstance(raw, list) else ():
            if not isinstance(entry, Mapping):
                continue
            nm = _fold(str(entry.get("name") or ""))
            iid = str(entry.get("id") or "")
            if not nm:
                continue
            if _NON_PRODUCE_ITEM_ID_RE.match(iid):
                stage_only.add(nm)
            else:
                produce_legal.add(nm)
        out = frozenset(stage_only - produce_legal)
    with _LOCK:
        _NON_PRODUCE_ITEMS_CACHE = (key, out)
    return out


def is_produce_legal_item(name: str, *, plan: str | Iterable[str] | None = None) -> bool:
    """Return False when masterdata classifies `name` as an Idol Road tower or Contest stage-only P-item."""
    cleaned = (name or "").strip()
    if not cleaned:
        return False
    hit = resolve("item", cleaned, plan=plan)
    if hit is not None and hit.get("id"):
        return not bool(_NON_PRODUCE_ITEM_ID_RE.match(str(hit["id"])))
    non_produce = _non_produce_item_names()
    if non_produce is not None:
        folded = _fold(cleaned)
        if folded in non_produce:
            return False
        canon = rules_canonical("item", cleaned)
        if canon and _fold(canon) in non_produce:
            return False
        return True
    # Offline fallback when neither PyMasterResolver nor `$GK_DATA/master/items.json` is present:
    # in `rules/items.json`, N-rarity battle items (`domain != "map"`) are exclusively stage/tower P-items.
    db = rulelang.item_db()
    canon = rules_canonical("item", cleaned) or cleaned
    entry = db.get(canon) or db.get(cleaned)
    if isinstance(entry, Mapping) and str(entry.get("rarity") or "").upper() == "N":
        spec = entry.get("item_spec")
        if not (isinstance(spec, Mapping) and spec.get("domain") == "map"):
            return False
    return True
