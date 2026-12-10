"""Dynamic loader and `sim.State` bridge for the Rust exam engine & search extension (`gk_py`).

Controlled by environment variables:
- `GK_RUST_SEARCH=0` forces pure-Python fallback everywhere (`search.py`, `memsets.py`).
- `GK_PY_SO=/path/to/libgk_py.so` overrides the default `<repo>/target/release/libgk_py.so`.
- `GK_RUST_WORKERS=N` sets the default worker thread count for Rust search (default: 2).
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from . import sim
from .rulelang import card_to_rule, load_cards, rules_dir, rules_of

log = logging.getLogger("gk.exam._rust")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SO_CANDIDATES = ("libgk_py.so", "gk_py.so", "libgk_py.dylib")
_FALSEY = frozenset(("0", "false", "no", "off"))

_LOCK = threading.Lock()
_MOD_CACHE: tuple[str, Any] | None = None
_LOGGED_MISS: set[str] = set()
_LIB_CACHE: tuple[tuple[str, tuple[float, float, float]], Any] | None = None
_MODEL_CACHE: dict[tuple[str, float], Any] = {}


def enabled() -> bool:
    """Return True unless `GK_RUST_SEARCH` explicitly disables Rust acceleration."""
    raw = os.environ.get("GK_RUST_SEARCH", "")
    return raw.strip().lower() not in _FALSEY


def rust_workers(workers: int | None = None) -> int:
    """Thread count for Rust search: explicit `workers`, else `GK_RUST_WORKERS`, else 2.

    The Rust core releases the GIL via `py.allow_threads` and `road.py` may run `ahead` and
    choice-point searches concurrently on `asyncio.to_thread`, so a default of 2 keeps CPU
    headroom for the running game while giving ~40-60x speedup over single-threaded Python.
    """
    if workers is not None:
        return max(1, int(workers))
    env = os.environ.get("GK_RUST_WORKERS", "").strip()
    if env:
        try:
            return max(1, int(env))
        except ValueError:
            pass
    return max(1, min(2, os.cpu_count() or 1))


def _load_so(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("gk_py", str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create import spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_so() -> Path | None:
    rel_dir = _REPO_ROOT / "target" / "release"
    for name in _SO_CANDIDATES:
        cand = rel_dir / name
        if cand.is_file():
            return cand
    return None


def load() -> Any | None:
    """Return the loaded `gk_py` module, or `None` if disabled or not built."""
    if not enabled():
        return None
    override = os.environ.get("GK_PY_SO", "").strip()
    with _LOCK:
        global _MOD_CACHE
        if _MOD_CACHE is not None and _MOD_CACHE[0] == override:
            return _MOD_CACHE[1]

        mod = None
        err = None
        if override:
            p = Path(override)
            if p.is_file():
                try:
                    mod = _load_so(p)
                    log.debug("loaded gk_py v%s from GK_PY_SO=%s", mod.version(), p)
                except Exception as exc:  # noqa: BLE001
                    err = f"failed loading GK_PY_SO={p}: {exc}"
            else:
                err = f"GK_PY_SO={p} does not exist"
        else:
            p = _find_so()
            if p is not None:
                try:
                    mod = _load_so(p)
                    log.debug("loaded gk_py v%s from %s", mod.version(), p)
                except Exception as exc:  # noqa: BLE001
                    err = f"failed loading {p}: {exc}"
            else:
                try:
                    mod = importlib.import_module("gk_py")
                    log.debug("loaded installed gk_py v%s", mod.version())
                except Exception as exc:  # noqa: BLE001
                    err = f"libgk_py.so not built at {_REPO_ROOT / 'target/release/libgk_py.so'} ({exc})"

        if mod is None and override not in _LOGGED_MISS:
            _LOGGED_MISS.add(override)
            log.info("Rust exam engine unavailable (%s); falling back to Python", err)
        _MOD_CACHE = (override, mod)
        return mod


def reset_cache() -> None:
    """Clear cached module/library/model handles (for tests)."""
    with _LOCK:
        global _MOD_CACHE, _LIB_CACHE
        _MOD_CACHE = None
        _LIB_CACHE = None
        _LOGGED_MISS.clear()
        _MODEL_CACHE.clear()


def _rules_mtimes(root: Path) -> tuple[float, float, float]:
    return (
        (root / "cards.json").stat().st_mtime if (root / "cards.json").is_file() else 0.0,
        (root / "overrides.json").stat().st_mtime if (root / "overrides.json").is_file() else 0.0,
        (root / "drinks.json").stat().st_mtime if (root / "drinks.json").is_file() else 0.0,
    )


def library() -> Any | None:
    """Return a cached `gk_py.PyLibrary` synchronized with `rules_dir()`."""
    mod = load()
    if mod is None:
        return None
    root = rules_dir()
    key = (str(root), _rules_mtimes(root))
    with _LOCK:
        global _LIB_CACHE
        if _LIB_CACHE is not None and _LIB_CACHE[0] == key:
            return _LIB_CACHE[1]
        lib = mod.PyLibrary.from_dir(str(root))
        _LIB_CACHE = (key, lib)
        return lib


def distill_model(path: str | Path) -> Any | None:
    """Load and cache a `gk_py.PyDistillModel` from `.npz` or `.json`."""
    mod = load()
    if mod is None:
        return None
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        return None
    key = (str(p), p.stat().st_mtime)
    with _LOCK:
        cached = _MODEL_CACHE.get(key)
        if cached is not None:
            return cached
        m = mod.PyDistillModel.load(str(p))
        _MODEL_CACHE[key] = m
        return m


def state_to_snapshot(s: sim.State) -> tuple[str, str | None]:
    """Serialize a live Python `sim.State` into `(snapshot_json, custom_cards_json)` for `PyExam.from_snapshot`.

    Preserves every field of `sim.State`, including custom/synthetic cards, per-instance card
    overrides, `fresh`, `unfresh`, `whim`, `meta`, `debuff_order`, `known`, partial `turn_types`,
    `delayed`, `triggers`, `repeat`, and `next_cost`.
    """
    base_cards = load_cards()
    card_overrides: dict[str, dict] = {}
    custom: dict[str, dict] = {}
    seen_custom_cards: dict[str, Any] = {}

    for idx, c in enumerate(s.cards):
        if c.name == "眠気" and c == sim.SLEEPY:
            continue
        base = base_cards.get(c.name)
        if base is c or base == c:
            continue
        rule = card_to_rule(c)
        card_overrides[str(idx)] = rule
        if c.name not in seen_custom_cards:
            seen_custom_cards[c.name] = c
            custom[c.name] = rule

    if s.lib and s.lib is not base_cards:
        for name, c in s.lib.items():
            if name in custom:
                continue
            base = base_cards.get(name)
            if base is not c and base != c:
                custom[name] = card_to_rule(c)

    delayed = [[int(t), bool(at_end), rules_of(effs)] for t, at_end, effs in s.delayed]
    triggers = []
    for trig, left, expiry, count, owner in s.triggers:
        raw = rules_of([trig])[0]
        raw.pop("do", None)
        triggers.append({
            "trigger": raw,
            "left": left,
            "expiry": expiry,
            "count": int(count),
            "owner": owner,
        })

    snap = {
        "card_names": [c.name for c in s.cards],
        "card_overrides": card_overrides,
        "mods": [list(m) for m in s.mods],
        "deck": list(s.deck),
        "hand": list(s.hand),
        "discard": list(s.discard),
        "removed": list(s.removed),
        "held": list(s.held),
        "turn": int(s.turn),
        "max_turns": int(s.max_turns),
        "mults": [float(x) for x in s.mults],
        "turn_types": list(s.turn_types),
        "score": int(s.score),
        "stamina": int(s.stamina),
        "max_stamina": int(s.max_stamina),
        "genki": int(s.genki),
        "impression": int(s.impression),
        "focus": int(s.focus),
        "motivation": int(s.motivation),
        "good": int(s.good),
        "perfect": int(s.perfect),
        "fullpower": int(s.fullpower),
        "fullpower_total": int(s.fullpower_total),
        "enthusiasm": int(s.enthusiasm),
        "consumed_genki": int(s.consumed_genki),
        "consumed_impression": int(s.consumed_impression),
        "consumed_stamina": int(s.consumed_stamina),
        "stance": s.stance or "",
        "stance_level": int(s.stance_level),
        "stance_counts": {k: int(v) for k, v in s.stance_counts.items()},
        "stance_changes": int(s.stance_changes),
        "tbuff": {k: int(v) for k, v in s.tbuff.items()},
        "cost_cut": int(s.cost_cut),
        "debuff_immune": int(s.debuff_immune),
        "debuff_order": list(s.debuff_order),
        "pct": {k: [[float(v), t] for v, t in xs] for k, xs in s.pct.items()},
        "fresh": sorted(s.fresh),
        "unfresh": bool(s.unfresh),
        "whim": [[int(k), int(v)] for k, v in s.whim.items()],
        "plays_left": int(s.plays_left),
        "cards_used": int(s.cards_used),
        "turn_uses": int(s.turn_uses),
        "turn_active_uses": int(s.turn_active_uses),
        "turn_mental_uses": int(s.turn_mental_uses),
        "delayed": delayed,
        "triggers": triggers,
        "repeat": [[int(r.n), bool(r.active_only), int(r.uses), r.turns] for r in s.repeat],
        "next_cost": [int(s.next_cost[0]), int(s.next_cost[1])] if s.next_cost else None,
        "turn_over": bool(s.turn_over),
        "done": bool(s.done),
        "trouble": int(s.trouble),
        "last_type": s.last_type or "",
        "extra_draw": int(s.extra_draw),
        "meta": int(s.meta) if isinstance(s.meta, int) else (s.meta or ""),
        "meta_half": int(s.meta_half),
        "known": int(s.known),
        "reshuffle_u": [[float(lo), float(hi)] for lo, hi in (s.reshuffle_u or ())],
        "reshuffle_pos": int(s.reshuffle_pos),
        "drinks": [None if d is None else d.name for d in s.drinks],
        "is_lesson": bool(s.is_lesson),
        "clear_score": None if s.clear_score is None else int(s.clear_score),
        "perfect_score": None if s.perfect_score is None else int(s.perfect_score),
    }
    snap_json = json.dumps(snap, ensure_ascii=False)
    custom_json = json.dumps(custom, ensure_ascii=False) if custom else None
    return snap_json, custom_json


def state_to_exam(s: sim.State, seed: int = 0) -> Any | None:
    """Convert a live Python `sim.State` into a `gk_py.PyExam`, or `None` if Rust is unavailable."""
    mod = load()
    if mod is None:
        return None
    lib = library()
    if lib is None:
        return None
    snap_json, custom_json = state_to_snapshot(s)
    exam = mod.PyExam.from_snapshot(lib, snap_json, custom_json, int(seed) & ((1 << 64) - 1))
    if s.forced:
        exam.set_forced(list(s.forced))
    return exam
