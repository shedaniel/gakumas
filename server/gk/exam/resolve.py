"""Snap OCR'd names to masterdata entries: a thin facade over Rust `gk-produce::resolve`.

Every name the agent reads (skill cards, P-items, P-drinks, idols, support cards, memories and memory abilities; event
titles once a catalog is registered) is a *query*: it resolves to the closest masterdata entry of
`$GK_DATA/master` (`cards.json`, `items.json`, `drinks.json`, the idols of `produce_hajime_legend.json`,
`supports.json`, `memories.json`)
and the agent carries the canonical name and id forward, never the raw string. A resolution carries a
`confidence` in 0..1; below `LOW_CONFIDENCE` a caller may re-read once from a fresh frame, and a still-bad
read is logged and snapped anyway.

The safety `ProduceGuard` never sees resolved names: it keeps inspecting the raw OCR text.

Without the master extract or the Rust module the helpers return their input unchanged (and log once).
Tests inject a fixture resolver with `use_resolver()`.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import _rust, master

log = logging.getLogger("gk.exam.resolve")

LOW_CONFIDENCE = 0.6
_FILES = ("cards.json", "items.json", "drinks.json", "produce_hajime_legend.json", "supports.json", "memories.json")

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
    stamp = tuple((f, (d / f).stat().st_mtime if (d / f).is_file() else None) for f in _FILES)
    key = (str(d), stamp)
    with _LOCK:
        if _CACHE is not None and _CACHE[0] == key:
            return _CACHE[1]
        r = None
        if any(m is not None for _, m in stamp):
            try:
                r = _rust.load().PyMasterResolver.from_dir(str(d))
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


def canonical(kind: str, text: str, desc: str | None = None, *, plan: str | Iterable[str] | None = None,
              **constraints: Any) -> str:
    """The canonical masterdata name for one read, or the read itself when no resolver is available."""
    res = resolve(kind, text, desc, plan=plan, **constraints)
    return res["name"] if res else (text or "").strip()


def canonical_list(kind: str, names: Sequence[str], *, plan: str | Iterable[str] | None = None,
                   unique: bool | None = None) -> list[str]:
    """A read list snapped to canonical names (description fragments and, for unique kinds, duplicates
    dropped). Unchanged when no resolver is available."""
    cleaned = [str(n).strip() for n in names if str(n or "").strip()]
    r = resolver()
    if r is None or not cleaned:
        return cleaned
    out = r.resolve_list(kind, cleaned, plans=_plans(plan), unique=unique)
    return [le["resolution"]["name"] for le in out if le["role"] == "entry"]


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


def is_map_only(text: str) -> bool:
    """A P-item whose effect fires on the produce map (強化時, 選択時, 授業・営業終了時, プロデュース中N回, …)
    and never in a battle. Such items stay in the produce state but are left out of a battle's item list
    so the console does not count them as 未対応. An item counts only when none of its compiled rules
    is a battle rule."""
    from .compiler import compile_text

    if not text or not _MAP_TRIGGER.search(text):
        return False
    rules, _, _ = compile_text(text)
    return not any(rule.get("do") != "unknown" for rule in rules)
