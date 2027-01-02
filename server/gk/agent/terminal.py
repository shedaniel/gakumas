"""Serialize campaign evidence for the Rust continuation evaluator."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from copy import copy, deepcopy
import json
import os
import re
import time
from pathlib import Path

from gk.agent import farm, ocr_norm, slot20
from gk.agent.actions import Failed
from gk.config import runs_dir
from gk.exam import _rust, instances, master, produce_master, produce_pick, resolve, rulelang


class _InputsChanged(Failed):
    """Fresh verification requires a new evaluation."""


_session = ContextVar("campaign_evaluation", default=None)
_adaptive_spec = ContextVar("campaign_adaptive_spec", default=None)
_farm_deals = ContextVar("farm_deals", default=None)
_effort_floor = ContextVar("campaign_effort_floor", default=None)
VALID_EFFORTS = frozenset(("lossless", "high", "balanced", "semifast", "fast", "turbofast"))
_EFFORT_RANK = {
    "turbofast": 0,
    "fast": 1,
    "semifast": 2,
    "balanced": 3,
    "high": 4,
    "lossless": 5,
}
_ADAPTIVE_MAX_DEALS = 32
_ADAPTIVE_Z = 1.28
_ADAPTIVE_EVPI_EVAL = 50.0
_W17_TRAINING_MIN_DEALS = 32
_W17_TRAINING_ADAPTIVE_MAX_DEALS = 48
_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 48
_WEEK_SCHEDULE_ADAPTIVE_Z = _ADAPTIVE_Z
_EARLY_CAMPAIGN_MAX_WEEK = 6
_EARLY_CAMPAIGN_ADAPTIVE_MAX_DEALS = 16
_EARLY_CAMPAIGN_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 24
_EARLY_CAMPAIGN_ADAPTIVE_EVPI_EVAL = 150.0
_MID_CAMPAIGN_MAX_WEEK = 12
_MID_CAMPAIGN_ADAPTIVE_MAX_DEALS = 24
_MID_CAMPAIGN_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS = 32
_MID_CAMPAIGN_ADAPTIVE_EVPI_EVAL = 120.0


def _is_final_visit_week(state) -> bool:
    week = getattr(state, "week", None)
    total_weeks = getattr(state, "total_weeks", None)
    return week is not None and total_weeks is not None and int(week) + 1 == int(total_weeks)


def _is_early_campaign_week(state) -> bool:
    week = getattr(state, "week", None)
    return week is not None and int(week) <= _EARLY_CAMPAIGN_MAX_WEEK


def _is_mid_campaign_week(state) -> bool:
    week = getattr(state, "week", None)
    return week is not None and int(week) <= _MID_CAMPAIGN_MAX_WEEK


@contextmanager
def farm_budget(deals: int):
    """POLICY[FARM-05] Limit even nested effort floors and venue-specific overrides."""
    token = _farm_deals.set(deals)
    try:
        yield
    finally:
        _farm_deals.reset(token)


def _adaptive_budget(state, *, schedule: bool = False) -> tuple[int, float]:
    """Return `(max_deals, evpi_eval)` scoped by campaign week (W1–W6, W7–W12, W13–W17)."""
    if (cap := _farm_deals.get()) is not None:
        return cap, _ADAPTIVE_EVPI_EVAL
    # POLICY[TERM-02] Early (W1–W6) and mid-campaign (W7–W12) use tighter adaptive caps and wider EVPI indifference.
    if _effort_floor.get() is None:
        if _is_early_campaign_week(state):
            return (
                _EARLY_CAMPAIGN_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS if schedule else _EARLY_CAMPAIGN_ADAPTIVE_MAX_DEALS,
                _EARLY_CAMPAIGN_ADAPTIVE_EVPI_EVAL,
            )
        if _is_mid_campaign_week(state):
            return (
                _MID_CAMPAIGN_WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS if schedule else _MID_CAMPAIGN_ADAPTIVE_MAX_DEALS,
                _MID_CAMPAIGN_ADAPTIVE_EVPI_EVAL,
            )
    return (
        _WEEK_SCHEDULE_ADAPTIVE_MAX_DEALS if schedule else _ADAPTIVE_MAX_DEALS,
        _ADAPTIVE_EVPI_EVAL,
    )


def terminal_effort(state=None) -> str:
    """Return the effective terminal effort tier (`GK_TERMINAL_EFFORT`, default `lossless`)."""
    if _farm_deals.get() is not None:
        return "turbofast"
    raw = (os.environ.get("GK_TERMINAL_EFFORT") or "").strip().lower()
    if not raw:
        base = "lossless"
    elif raw not in VALID_EFFORTS:
        raise ValueError(
            f"unsupported GK_TERMINAL_EFFORT: {raw!r} (expected one of {', '.join(sorted(VALID_EFFORTS))})"
        )
    else:
        base = raw
    floor = _effort_floor.get()
    if floor is not None:
        return floor if _EFFORT_RANK[floor] > _EFFORT_RANK[base] else base
    # POLICY[TERM-01] Early campaign (W1–W6) steps `semifast` down to `fast` when no effort floor is active.
    if base == "semifast" and state is not None and _is_early_campaign_week(state):
        return "fast"
    return base


@contextmanager
def effort_floor(tier: str):
    """Temporarily raise the minimum terminal effort tier without downgrading higher tiers."""
    norm_tier = (tier or "").strip().lower()
    if norm_tier not in VALID_EFFORTS:
        raise ValueError(
            f"unsupported effort floor: {tier!r} (expected one of {', '.join(sorted(VALID_EFFORTS))})"
        )
    current = _effort_floor.get()
    effective = (
        current
        if current is not None and _EFFORT_RANK[current] >= _EFFORT_RANK[norm_tier]
        else norm_tier
    )
    token = _effort_floor.set(effective)
    try:
        yield
    finally:
        _effort_floor.reset(token)


@contextmanager
def _adaptive_refinement(
    choices,
    deals: int,
    *,
    max_deals: int = _ADAPTIVE_MAX_DEALS,
    z: float = _ADAPTIVE_Z,
    evpi_eval: float = _ADAPTIVE_EVPI_EVAL,
):
    # POLICY[TERM-02] Adaptively extend paired deals on close multi-choice comparisons.
    token = (
        _adaptive_spec.set((int(max_deals), float(z), float(evpi_eval)))
        if len(choices) >= 2 and int(deals) < int(max_deals)
        else None
    )
    try:
        yield
    finally:
        if token is not None:
            _adaptive_spec.reset(token)


def _normalize_setup(setup: dict) -> dict:
    """Strip null entries from loadout lists and omit null/empty optional fields for Rust serde."""
    out = dict(setup)
    for key in ("supports", "memories", "challenge"):
        if isinstance(out.get(key), list):
            out[key] = [x for x in out[key] if x is not None]
    if out.get("rental_support") is None:
        out.pop("rental_support", None)
    if not out.get("challenge"):
        out.pop("challenge", None)
    if out.get("producer_level") is None:
        out.pop("producer_level", None)
    if out.get("plan_weights") is None:
        out.pop("plan_weights", None)
    if out.get("battle_policy") is None:
        out.pop("battle_policy", None)
    return out


def setup_for(state):
    origin = state.campaign_origin
    if not origin or Path(origin).name != origin:
        raise ValueError("missing campaign origin")
    data = state.run_data_dir or master.master_dir().parent
    path = runs_dir(data) / f"{origin}.json"
    start = json.loads(path.read_text())
    setup = start.get("terminal_setup")
    start_idol = (start.get("idol") or "").strip()
    if not setup and isinstance(getattr(state, "terminal_setup", None), dict):
        candidate = state.terminal_setup
        candidate_idol = (candidate.get("idol") or "").strip()
        candidate_plan = (candidate.get("plan") or "").strip()
        if (
            bool(state.idol)
            and candidate_idol == state.idol
            and (not start_idol or start_idol == state.idol)
            and (not candidate_plan or not state.plan or candidate_plan == state.plan)
        ):
            setup = candidate
    idol_ok = (
        start_idol == state.idol
        or (
            not start_idol
            and bool(state.idol)
            and isinstance(setup, dict)
            and (setup.get("idol") or "").strip() == state.idol
            and (not start.get("plan") or start.get("plan") == state.plan)
        )
    )
    if (not idol_ok or start["run_id"] != origin or start["dry_run"]
            or not any((h.get("recommendation") or {}).get("action") == "start_produce"
                       and h.get("planned_tap") for h in start["history"])):
        raise ValueError("missing campaign setup evidence")
    if not setup:
        root = Path(__file__).resolve().parents[3] / "tools" / "exam"
        archive = json.loads((root / "campaign_setups.json").read_text())
        if origin not in archive:
            raise ValueError("unrecorded campaign formation")
        setup = json.loads((root / archive[origin]).read_text())
    expected_challenge = set(setup.get("challenge") or ())
    if expected_challenge:
        items_challenge = {n for n in state.items if n in slot20.CHALLENGE_ITEMS}
        equipped_challenge = {n for n in state.setup_challenge_equipped if n in slot20.CHALLENGE_ITEMS}
        if not items_challenge.issubset(expected_challenge):
            raise ValueError("campaign challenge items disagree")
        if equipped_challenge:
            if not expected_challenge.issubset(equipped_challenge):
                raise ValueError("campaign challenge items disagree")
        elif items_challenge:
            if not expected_challenge.issubset(items_challenge):
                raise ValueError("campaign challenge items disagree")
        elif not any(
            (h.get("recommendation") or {}).get("action") == "start_produce"
            and (h.get("recommendation") or {}).get("challenge_empty_slots") == 0
            for h in start["history"]
        ):
            raise ValueError("campaign challenge items disagree")
    setup = _normalize_setup(setup)
    if setup.get("memories"):
        # Rust restore_setup reads inventory beside master, even when the run log is elsewhere.
        mdir = master.master_dir()
        winner = slot20.memory_winner(setup, mdir.parent / "inventory", master_dir=mdir)
        problems = slot20.plan_problems(winner, state.plan, master_dir=mdir)
        if problems:
            raise ValueError("campaign memory mismatch: " + "; ".join(problems))
        return winner.bound_setup()
    return setup


def custom_slots(state):
    copies = instances.config(state.deck, state.custom_cards, state.custom_receipts,
                              slots=state.custom_card_slots)
    if copies.get("custom_unresolved"):
        raise ValueError("unresolved trained card")
    slots = {i: row["record"]["pick_counts"] for i, row in copies.get("custom_instances", {}).items()}
    for name, record in copies["custom"].items():
        if not record.get("pick_counts"):
            raise ValueError("missing customization levels")
        slots[str(state.deck.index(name))] = record["pick_counts"]
    return slots


def _semantic_choice(choice: dict) -> dict:
    if choice.get("kind") == "event":
        return {key: value for key, value in choice.items() if key != "label"}
    return choice


def _training_used_indices(state, choices: list[dict], slots: dict) -> list[int]:
    """Deck indices of OTHER cards already customized during the current week's visit."""
    from gk.agent import training

    targets = training.visit_targets(state)
    if not targets:
        return []
    active_indices = {
        int(c["index"])
        for c in choices
        if c.get("kind") == "training" and c.get("index") is not None
    }
    deck = list(getattr(state, "deck", ()) or ())
    used: set[int] = set()
    for name in targets:
        matches = [
            int(idx_str)
            for idx_str in slots
            if str(idx_str).isdigit() and int(idx_str) < len(deck) and deck[int(idx_str)] == name
        ]
        if len(matches) == 1:
            idx = matches[0]
        elif deck.count(name) == 1:
            idx = deck.index(name)
        else:
            continue
        if idx not in active_indices:
            used.add(idx)
    return sorted(used)[:1]


def comparison_inputs(
    state,
    choices,
    deals,
    *,
    adaptive_max_seeds=None,
    adaptive_z=None,
    adaptive_evpi_eval=None,
):
    if (cap := _farm_deals.get()) is not None:
        deals = min(deals, cap)
        adaptive_max_seeds = deals
    setup = setup_for(state)
    slots = custom_slots(state)
    request = dict(
        config=dict(idol=state.idol, deals=deals, exam_rollouts=128, rank_by_evaluation=True),
        week=state.week, stats=[state.stats[k] for k in produce_pick.TYPES],
        stamina=state.stamina, max_stamina=state.max_stamina, p_points=state.p_points,
        deck=state.deck, drinks=state.drinks, items=state.items, custom_slots=slots,
        rests_used=len(state.rest_weeks), upgrade_count=state.consult_upgrade_count,
        delete_count=state.consult_delete_count, custom_count=state.tokubetsu_customize_count,
        triggers=state.challenge_triggers, rerolls_left=max(0, 5 - state.offer_rerolls_used),
        seeds=list(range(produce_pick.DEFAULT_SEED0, produce_pick.DEFAULT_SEED0 + deals)),
        choices=choices,
    )
    if state.growth_reading:
        growth = state.growth_reading["growth_pct"]
        request["growth_pct"] = [growth[k] for k in produce_pick.TYPES]
    if state.midterm_result:
        for key in ("midterm_rank", "midterm_score"):
            request[key] = state.midterm_result[key]
    if any(c.get("kind") == "training" for c in choices):
        used_indices = _training_used_indices(state, choices, slots)
        if used_indices:
            request["training_used"] = used_indices
    effort = terminal_effort(state)
    if effort != "lossless":
        request["effort"] = effort
    if adaptive_max_seeds is None:
        spec = _adaptive_spec.get()
        if spec is not None:
            if len(spec) == 3:
                adaptive_max_seeds, spec_z, spec_evpi = spec
            else:
                adaptive_max_seeds, spec_z = spec
                spec_evpi = None
            if adaptive_z is None:
                adaptive_z = spec_z
            if adaptive_evpi_eval is None:
                adaptive_evpi_eval = spec_evpi
    if adaptive_max_seeds is not None and int(adaptive_max_seeds) > int(deals):
        request["adaptive_max_seeds"] = int(adaptive_max_seeds)
        if adaptive_z is not None:
            request["adaptive_z"] = float(adaptive_z)
        if adaptive_evpi_eval is not None:
            request["adaptive_evpi_eval"] = float(adaptive_evpi_eval)
    # Only effects enter the simulator. Tap labels still need independent verification.
    keyed = dict(request, choices=[_semantic_choice(choice) for choice in choices])
    key = json.dumps([state.campaign_origin, keyed, setup], sort_keys=True, allow_nan=False)
    return setup, request, key


def _base_request_key(origin, request: dict, setup) -> str:
    """Fingerprint campaign evaluation inputs independent of the `choices` list."""
    req_without_choices = {k: v for k, v in request.items() if k != "choices"}
    return json.dumps([origin, req_without_choices, setup], sort_keys=True, allow_nan=False)


def _find_projected_report(cache, base_key: str, choices: list[dict]):
    """Project a compatible cached terminal Report onto `choices`, or return None."""
    for cached_key, cached_report in reversed(list(cache.items())):
        if not isinstance(cached_key, str) or not isinstance(cached_report, dict):
            continue
        try:
            parsed = json.loads(cached_key)
        except (ValueError, TypeError):
            continue
        if not (isinstance(parsed, list) and len(parsed) == 3 and isinstance(parsed[1], dict)):
            continue
        c_origin, c_req, c_setup = parsed
        if _base_request_key(c_origin, c_req, c_setup) != base_key:
            continue
        c_choices = c_req.get("choices")
        if not isinstance(c_choices, list):
            continue
        projected = _project_cached_report(c_choices, cached_report, choices)
        if projected is not None:
            return projected
    return None


def _strip_leading_choice_icons(text: str) -> str:
    """Strip up to 2 leading known icon-artifact chars when at least 2 semantic chars remain."""
    from gk.agent import produce

    s = text
    stripped = 0
    while stripped < 2 and len(s) > 2 and s[0] in produce._CHOICE_ICON_CHARS:
        s = s[1:]
        stripped += 1
    return s


def _event_choice_labels_equivalent(a: str, b: str) -> bool:
    """Return True when two event_choice labels match up to icon-glyph, confirm-chevron, trailing ellipsis, diacritic, or 1-char trailing truncation OCR jitter."""
    ca = ocr_norm.strip_trailing_choice_artifacts(a)
    cb = ocr_norm.strip_trailing_choice_artifacts(b)
    na, nb = _norm_tap_label(ca), _norm_tap_label(cb)
    if na == nb:
        return True
    if not na or not nb:
        return False
    from gk.agent import produce

    if (
        produce._converge_choice_icon_prefix(ca, cb) is not None
        or produce._converge_choice_icon_prefix(na, nb) is not None
    ):
        return True
    # Strip leading known icon chars BEFORE `.upper()` so `'ß'` doesn't expand to `'SS'`.
    # General 1-char leading icon-artifact tolerance (e.g. an unseen single PP-OCR
    # icon glyph prepended to a >=3-char choice label) and 1-char trailing truncation
    # tolerance (e.g. orange-highlighted button clipping the last char on a >=4-char
    # choice label) after stripping known icon chars.
    # Genuine 1-char semantic swaps (`赤にする` vs `青にする`), numeric changes
    # (`1位を目指す` vs `2位を目指す`, `3回挑戦する` vs `挑戦する`, `選択肢1` vs `選択肢10`),
    # and upgrade/tier suffixes (`カード強化` vs `カード強化+` / `プラン選択` vs `プラン選択A`)
    # still fail closed.
    raw_a = ocr_norm.fold_latin_diacritics(ocr_norm.strip_icon_glyphs(ca))
    raw_b = ocr_norm.fold_latin_diacritics(ocr_norm.strip_icon_glyphs(cb))
    sa = _norm_tap_label(_strip_leading_choice_icons(raw_a))
    sb = _norm_tap_label(_strip_leading_choice_icons(raw_b))
    if sa == sb and len(sa) >= 2:
        return True
    if produce._converge_choice_icon_prefix(sa, sb) is not None:
        return True
    if produce._converge_truncated_choice_label(sa, sb) is not None:
        return True
    return False


_DRINK_GET_CATALOG_CACHE: dict[str, tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str]] | None] = {}


def _drink_get_trigger_catalog():
    """Return `(all_sup_ids, all_sup_names, dg_sup_ids, dg_sup_names, dg_item_names)` from masterdata, or None."""
    try:
        mdir = master.master_dir()
    except Exception:
        return None
    cache_key = str(mdir)
    if cache_key in _DRINK_GET_CATALOG_CACHE:
        return _DRINK_GET_CATALOG_CACHE[cache_key]
    sup_path = mdir / "supports.json"
    if not sup_path.is_file():
        _DRINK_GET_CATALOG_CACHE[cache_key] = None
        return None
    try:
        sup_data = json.loads(sup_path.read_text())
        rows = sup_data.get("supports") if isinstance(sup_data, dict) else sup_data
        if not isinstance(rows, list):
            _DRINK_GET_CATALOG_CACHE[cache_key] = None
            return None
        all_ids: set[str] = set()
        all_names: set[str] = set()
        dg_ids: set[str] = set()
        dg_names: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            sid = row.get("id")
            sname = row.get("name")
            if isinstance(sid, str) and sid:
                all_ids.add(sid)
            if isinstance(sname, str) and sname:
                all_names.add(sname)
            blob = json.dumps(row, ensure_ascii=False)
            if "get_produce_drink" in blob or "Pドリンク獲得" in blob:
                if isinstance(sid, str) and sid:
                    dg_ids.add(sid)
                if isinstance(sname, str) and sname:
                    dg_names.add(sname)
        dg_items: set[str] = set()
        for fname in ("p_items.json", "items.json"):
            ipath = mdir / fname
            if not ipath.is_file():
                continue
            idata = json.loads(ipath.read_text())
            irows = idata.get("items") or idata.get("p_items") if isinstance(idata, dict) else idata
            if isinstance(irows, list):
                for row in irows:
                    if not isinstance(row, dict):
                        continue
                    blob = json.dumps(row, ensure_ascii=False)
                    if "get_produce_drink" in blob or "Pドリンク獲得" in blob:
                        iname = row.get("name")
                        if isinstance(iname, str) and iname:
                            dg_items.add(iname)
        result = (
            frozenset(all_ids),
            frozenset(all_names),
            frozenset(dg_ids),
            frozenset(dg_names),
            frozenset(dg_items),
        )
    except Exception:
        result = None
    _DRINK_GET_CATALOG_CACHE[cache_key] = result
    return result


def _may_have_drink_get_trigger(state, setup: dict | None) -> bool:
    """Fail-closed check for whether `MapEvent::DrinkGet` can fire under `(state, setup)`.

    Returns `False` only when every equipped support/rental/item is provably free of
    `DrinkGet` triggers; returns `True` if any `DrinkGet` trigger is present or if
    masterdata/support identity cannot be verified.
    """
    supports: list = []
    if isinstance(setup, dict):
        raw_sups = setup.get("supports")
        if isinstance(raw_sups, list):
            supports.extend(x for x in raw_sups if x is not None)
        rental = setup.get("rental_support")
        if rental is not None:
            supports.append(rental)
    items = list(getattr(state, "items", None) or ())
    if not supports and not items:
        return False
    catalog = _drink_get_trigger_catalog()
    if catalog is None:
        return True
    all_ids, all_names, dg_ids, dg_names, dg_items = catalog
    for entry in supports:
        if isinstance(entry, dict):
            sid = entry.get("id")
            sname = entry.get("name")
        elif isinstance(entry, str):
            sid = entry
            sname = None
        else:
            return True
        if (isinstance(sid, str) and (sid in dg_ids or sid in dg_names)) or (
            isinstance(sname, str) and sname in dg_names
        ):
            return True
        known = (isinstance(sid, str) and (sid in all_ids or sid in all_names)) or (
            isinstance(sname, str) and sname in all_names
        )
        if not known:
            return True
    for item in items:
        if item in dg_items:
            return True
    return False


_EVENT_KNOWN_KEYS = frozenset((
    "kind",
    "label",
    "stats",
    "stat_deltas",
    "hp",
    "stamina_delta",
    "stamina_pct",
    "points",
    "p_points_delta",
    "add_trouble",
    "add_random_drink",
    "drink_sr_plus",
    "add_random_card",
    "card_family",
    "card_change",
    "card_change_family",
    "event_kind",
))


def _choice_dedup_key(state, choice: dict, *, drink_get_possible: bool):
    """Return a provably simulator-identical canonical post-action state key for `choice`,
    or `None` if `choice` is invalid/unknown and must be evaluated individually."""
    if not isinstance(choice, dict):
        return None
    kind = choice.get("kind")
    p_points = int(getattr(state, "p_points", 0) or 0)
    if kind == "save":
        return ("save",)
    if kind == "drink":
        name = choice.get("name")
        price = int(choice.get("price") or 0)
        idx = choice.get("index")
        if not isinstance(name, str) or not name or price < 0 or price > p_points:
            return None
        held = list(getattr(state, "drinks", None) or ())
        if idx is not None:
            if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < len(held)):
                return None
            resulting = list(held)
            resulting[idx] = name
        else:
            if len(held) >= produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                return None
            resulting = list(held) + [name]
        bag = tuple(sorted(resulting))
        if price == 0:
            if not drink_get_possible and bag == tuple(sorted(held)):
                return ("save",)
            return ("drink_free", bag)
        # Paid shop drink also removes `name` from the remaining observed shop shelf.
        return ("drink_paid", name, price, bag)
    if kind == "card":
        name = choice.get("name")
        price = int(choice.get("price") or 0)
        if not isinstance(name, str) or not name or price < 0 or price > p_points:
            return None
        return ("card", name, price)
    if kind == "reroll":
        return ("reroll", bool(choice.get("allow_skip")), choice.get("family"))
    if kind == "item":
        name = choice.get("name")
        price = int(choice.get("price") or 0)
        if not isinstance(name, str) or not name or price < 0 or price > p_points:
            return None
        return ("item", name, price)
    if kind == "activity":
        name = choice.get("name")
        if not isinstance(name, str) or not name:
            return None
        return ("activity", name)
    if kind == "lesson":
        stat = choice.get("stat")
        if not isinstance(stat, str) or not stat:
            return None
        return ("lesson", stat, bool(choice.get("sp")))
    if kind == "upgrade":
        idx = choice.get("index")
        price = int(choice.get("price") or 0)
        deck_len = len(getattr(state, "deck", None) or ())
        if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < deck_len):
            return None
        if price < 0 or price > p_points:
            return None
        return ("upgrade", idx, price)
    if kind == "delete":
        idx = choice.get("index")
        price = int(choice.get("price") or 0)
        deck_len = len(getattr(state, "deck", None) or ())
        if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < deck_len):
            return None
        if price < 0 or price > p_points:
            return None
        return ("delete", idx, price)
    if kind == "training":
        idx = choice.get("index")
        picks = choice.get("picks")
        price = int(choice.get("price") or 0)
        deck_len = len(getattr(state, "deck", None) or ())
        if (
            not isinstance(idx, int)
            or isinstance(idx, bool)
            or not (0 <= idx < deck_len)
            or not isinstance(picks, (list, tuple))
            or price < 0
            or price > p_points
        ):
            return None
        return ("training", idx, tuple(int(p) for p in picks), price)
    if kind == "change":
        return (
            "change",
            choice.get("index"),
            choice.get("name"),
            choice.get("card"),
            choice.get("family"),
        )
    if kind == "event":
        if not set(choice.keys()).issubset(_EVENT_KNOWN_KEYS):
            return None
        raw_stats = choice.get("stats") if "stats" in choice else choice.get("stat_deltas")
        if raw_stats is None:
            stats = (0, 0, 0)
        elif isinstance(raw_stats, (list, tuple)) and len(raw_stats) == 3:
            stats = (int(raw_stats[0]), int(raw_stats[1]), int(raw_stats[2]))
        else:
            return None
        hp = int(choice.get("hp") if "hp" in choice else (choice.get("stamina_delta") or 0))
        stamina_pct = float(choice.get("stamina_pct") or 0.0)
        points = int(choice.get("points") if "points" in choice else (choice.get("p_points_delta") or 0))
        stamina = int(getattr(state, "stamina", 0) or 0)
        max_stamina = int(getattr(state, "max_stamina", 0) or 0)
        if points < -p_points or hp < -stamina or stamina_pct < 0.0:
            return None
        raw_trouble = choice.get("add_trouble")
        if raw_trouble is True:
            trouble = "眠気"
        elif isinstance(raw_trouble, str) and raw_trouble:
            trouble = raw_trouble
        else:
            trouble = None
        add_random_drink = bool(choice.get("add_random_drink"))
        drink_sr_plus = bool(choice.get("drink_sr_plus"))
        add_random_card = bool(choice.get("add_random_card"))
        card_family = choice.get("card_family")
        card_change = bool(choice.get("card_change"))
        card_change_family = choice.get("card_change_family")
        event_kind = choice.get("event_kind")
        is_simple = (
            stamina_pct == 0.0
            and trouble is None
            and not add_random_drink
            and not drink_sr_plus
            and not add_random_card
            and card_family is None
            and not card_change
            and card_change_family is None
            and event_kind is None
        )
        if is_simple:
            if max_stamina <= 0:
                return None
            eff_hp = max(0, min(max_stamina, stamina + hp)) - stamina
            if stats == (0, 0, 0) and eff_hp == 0 and points == 0:
                return ("save",)
            return ("event_simple", stats, eff_hp, points)
        return (
            "event_rich",
            stats,
            hp,
            round(stamina_pct * 100.0),
            points,
            trouble,
            add_random_drink,
            drink_sr_plus,
            add_random_card,
            card_family,
            card_change,
            card_change_family,
            event_kind,
        )
    return None


def _deduplicate_choices(state, choices: list[dict], setup: dict | None) -> tuple[list[int], list[int]]:
    """Partition `choices` into provably identical post-action equivalence classes.

    Returns `(unique_indices, rep_of)` where:
    - `unique_indices` lists the original indices to evaluate (always starting with `0` when non-empty),
    - `rep_of[i]` is the index into `unique_indices` whose result applies to `choices[i]`.
    """
    drink_get_possible = (
        any(isinstance(c, dict) and c.get("kind") == "drink" for c in choices)
        and _may_have_drink_get_trigger(state, setup)
    )
    seen: dict[tuple, int] = {}
    unique_indices: list[int] = []
    rep_of: list[int] = []
    for i, choice in enumerate(choices):
        dedup_key = _choice_dedup_key(state, choice, drink_get_possible=drink_get_possible)
        if dedup_key is not None and dedup_key in seen:
            rep_of.append(seen[dedup_key])
            continue
        u_idx = len(unique_indices)
        if dedup_key is not None:
            seen[dedup_key] = u_idx
        unique_indices.append(i)
        rep_of.append(u_idx)
    return unique_indices, rep_of


def _expand_deduplicated_report(
    report: dict,
    choices: list[dict],
    unique_indices: list[int],
    rep_of: list[int],
) -> dict:
    """Fan evaluated representative rows back out to all original `choices` with deterministic tie-breaking."""
    if len(unique_indices) == len(choices) or not isinstance(report, dict) or "ranked" not in report:
        return report
    ranked = report.get("ranked")
    if not isinstance(ranked, list) or not ranked:
        return report
    row_by_rep = {int(r["index"]): r for r in ranked if isinstance(r, dict) and "index" in r}
    expanded_rows: list[dict] = []
    for orig_idx, u_idx in enumerate(rep_of):
        src = row_by_rep.get(u_idx)
        if src is None:
            continue
        row = deepcopy(src)
        row["index"] = orig_idx
        expanded_rows.append(row)
    if not expanded_rows:
        return report
    expanded_rows.sort(
        key=lambda r: (
            bool(r.get("eliminated", False)),
            -int(r.get("seeds_evaluated", 0)),
            -float(r.get("mean_grade", 0.0)),
            0 if choices[int(r["index"])].get("kind") == "save" else 1,
            int(r["index"]),
        )
    )
    out = dict(report)
    out["ranked"] = expanded_rows
    out["best_index"] = expanded_rows[0]["index"]
    return out


def evaluate(state, choices, deals):
    setup, request, key = comparison_inputs(state, choices, deals)
    session = _session.get()
    prev_miss = session["miss"] if session is not None else False
    if session is not None:
        session["keys"].append(key)
        if key in session["cache"]:
            cached = deepcopy(session["cache"][key])
            cached["choices"] = deepcopy(choices)
            return cached
        if session["fresh"]:
            raise _InputsChanged("campaign inputs changed during calculation")
        base_key = _base_request_key(state.campaign_origin, request, setup)
        projected = _find_projected_report(session["cache"], base_key, choices)
        if projected is not None:
            session["cache"][key] = deepcopy(projected)
            return deepcopy(projected)
        session["miss"] = True
    unique_indices, rep_of = _deduplicate_choices(state, choices, setup)
    if len(unique_indices) < len(choices):
        eval_request = dict(request, choices=[choices[i] for i in unique_indices])
        if len(unique_indices) < 2:
            eval_request.pop("adaptive_max_seeds", None)
            eval_request.pop("adaptive_z", None)
            eval_request.pop("adaptive_evpi_eval", None)
    else:
        eval_request = request
    try:
        model = _rust.resolve_policy_model(None, all_plans=True)
        report = _rust.load().produce_terminal(str(master.master_dir()), str(rulelang.rules_dir()),
                                               json.dumps(eval_request), json.dumps(setup), model)
    except Exception:
        if session is not None:
            if session["keys"] and session["keys"][-1] == key:
                session["keys"].pop()
            session["miss"] = prev_miss
        raise
    if len(unique_indices) < len(choices):
        report = _expand_deduplicated_report(report, choices, unique_indices, rep_of)
    extra_seeds = list(report.get("extra_seeds") or ())
    from gk.gateway.produceweb import grade_quantiles

    for row in report.get("ranked") or ():
        if isinstance(row, dict) and (row.get("p10") is None or row.get("p90") is None):
            qs = grade_quantiles(row.get("grades"))
            if qs is not None:
                row["p10"], row["p90"] = qs
    report.update(choices=choices, seeds=list(request["seeds"]) + extra_seeds, horizon=state.total_weeks,
                  policy="heuristic" if model is None else "distill",
                  assumptions=["prior support events and passive counts unavailable",
                               "five initial redraws less recorded uses", "inventory memory inference"])
    if session is not None:
        session["cache"][key] = deepcopy(report)
    return report


def _choice_key(choice: dict) -> str:
    return json.dumps(_semantic_choice(choice), sort_keys=True, allow_nan=False)


def _shop_visit_key(state, cs, cards, drinks, deals: int) -> str:
    """Fingerprint campaign state + visible shop shelf independent of consult skip sets."""
    state_fp = dict(
        campaign_origin=getattr(state, "campaign_origin", None),
        idol=getattr(state, "idol", ""),
        week=getattr(state, "week", None),
        total_weeks=getattr(state, "total_weeks", None),
        deals=deals,
        effort=terminal_effort(state),
        stats=[state.stats.get(k) for k in produce_pick.TYPES] if getattr(state, "stats", None) else None,
        stamina=getattr(state, "stamina", None),
        max_stamina=getattr(state, "max_stamina", None),
        p_points=getattr(state, "p_points", None),
        deck=list(getattr(state, "deck", ())),
        drinks=list(getattr(state, "drinks", ())),
        items=list(getattr(state, "items", ())),
        custom_cards=getattr(state, "custom_cards", None),
        custom_card_slots=getattr(state, "custom_card_slots", None),
        custom_receipts=getattr(state, "custom_receipts", None),
        rests_used=len(getattr(state, "rest_weeks", ())),
        upgrade_count=getattr(state, "consult_upgrade_count", 0),
        delete_count=getattr(state, "consult_delete_count", 0),
        custom_count=getattr(state, "tokubetsu_customize_count", 0),
        triggers=getattr(state, "challenge_triggers", None),
        rerolls_left=max(0, 5 - getattr(state, "offer_rerolls_used", 0)),
        growth_reading=getattr(state, "growth_reading", None),
        midterm_result=getattr(state, "midterm_result", None),
        terminal_setup=getattr(state, "terminal_setup", None),
    )
    visible_cards = [
        [offer.name, offer.price]
        for offer in cards
        if offer.el.state not in ("disabled", "dim") and offer.el.kind == "tile"
    ]
    visible_drinks = [
        [offer.name, offer.price]
        for offer in drinks
        if offer.el.state not in ("disabled", "dim") and offer.el.kind == "tile"
    ]
    services = []
    for kind, control, price in (("upgrade", cs.upgrade_el, cs.upgrade_cost),
                                 ("delete", cs.delete_el, cs.delete_cost)):
        active = bool(control and control.state not in ("disabled", "dim"))
        services.append([kind, active, price if active else None])
    shelf_fp = dict(cards=visible_cards, drinks=visible_drinks, services=services)
    return json.dumps([state_fp["week"], state_fp, shelf_fp], sort_keys=True, allow_nan=False)


def _project_cached_report(cached_choices, cached_report, active_choices):
    """Filter a cached terminal Report to a subset of choices with the same baseline, or None if uncovered."""
    if (not active_choices or not cached_choices
            or _choice_key(active_choices[0]) != _choice_key(cached_choices[0])):
        return None
    old_by_choice: dict[str, int] = {}
    for idx, choice in enumerate(cached_choices):
        old_by_choice.setdefault(_choice_key(choice), idx)
    mapped: list[int] = []
    for choice in active_choices:
        old_idx = old_by_choice.get(_choice_key(choice))
        if old_idx is None:
            return None
        mapped.append(old_idx)
    old_rows = {row["index"]: row for row in (cached_report.get("ranked") or ())}
    if any(old_idx not in old_rows for old_idx in mapped):
        return None
    projected_rows = []
    for new_idx, old_idx in enumerate(mapped):
        row = deepcopy(old_rows[old_idx])
        if "mean_grade" not in row:
            return None
        row["index"] = new_idx
        projected_rows.append(row)
    non_elim = [r for r in projected_rows if not r.get("eliminated")]
    if not non_elim:
        return None
    best_non_elim = max(float(r["mean_grade"]) for r in non_elim)
    base_mean = float(old_rows[mapped[0]]["mean_grade"])
    best_non_elim_delta = max(
        float(r["delta_vs_base"]) if "delta_vs_base" in r else float(r["mean_grade"]) - base_mean
        for r in non_elim
    )
    if any(
        r.get("eliminated") and (
            float(r["mean_grade"]) > best_non_elim
            or (
                "delta_vs_base" in r
                and float(r["delta_vs_base"]) + 2.0 * max(0.0, float(r.get("paired_se_vs_base") or 0.0)) > best_non_elim_delta
            )
        )
        for r in projected_rows
    ):
        return None
    projected_rows.sort(
        key=lambda r: (
            bool(r.get("eliminated", False)),
            -int(r.get("seeds_evaluated", 0)),
            -float(r["mean_grade"]),
            int(r["index"]),
        )
    )
    projected = deepcopy(cached_report)
    projected["ranked"] = projected_rows
    projected["best_index"] = projected_rows[0]["index"]
    if "choices" in projected:
        projected["choices"] = deepcopy(active_choices)
    return projected


def _project_shop_report(cached_choices, cached_report, active_choices):
    """Filter a cached visit Report to remaining non-skipped choices, or None if uncovered."""
    if not active_choices or active_choices[0] != {"kind": "save"}:
        return None
    return _project_cached_report(cached_choices, cached_report, active_choices)


_R_PLUS_RARITIES = frozenset(("R", "SR", "SSR", "LEGEND"))


def _remove_basic_threshold(item_rule: dict) -> int | None:
    """Return the minimum R+ card count required for `item_rule` to fire `zone: remove_basic`
    at `stage_start` (`0` if unconditional), or `None` if the item does not remove basics."""
    for effect in item_rule.get("rules") or ():
        if not isinstance(effect, dict) or effect.get("do") != "stage_start":
            continue
        for nested in effect.get("then") or ():
            if not isinstance(nested, dict):
                continue
            if nested.get("do") == "zone" and nested.get("op") == "remove_basic":
                return 0
            if nested.get("do") == "if":
                cond = nested.get("cond") or {}
                if (
                    cond.get("test") == "deck_rarity_ge"
                    and not cond.get("negate")
                    and str(cond.get("name") or "").upper() == "R"
                    and cond.get("op", "ge") in ("ge", ">=")
                    and any(
                        isinstance(e, dict) and e.get("do") == "zone" and e.get("op") == "remove_basic"
                        for e in (nested.get("then") or ())
                    )
                ):
                    try:
                        val = int(cond.get("value"))
                    except (TypeError, ValueError):
                        continue
                    if val > 0:
                        return val
    return None


def _r_plus_card_count(deck, card_db) -> int:
    count = 0
    for name in deck or ():
        info = card_db.get(name) or card_db.get(name.removesuffix("+")) or {}
        if str(info.get("rarity") or "").upper() in _R_PLUS_RARITIES:
            count += 1
    return count


def prune_exam_excluded_basics(state, card_db=None, item_db=None) -> bool:
    """True at final pre-exam `相談` (W17 of 18) when an active `remove_basic` P-item
    auto-exiles every `基本` card before Final Exam Turn 1 (e.g. `R+ >= 21`)."""
    week = getattr(state, "week", None)
    total_weeks = getattr(state, "total_weeks", None)
    if week is None or total_weeks is None or int(week) + 1 != int(total_weeks):
        return False
    items = getattr(state, "items", None) or ()
    if not items:
        return False
    card_db = card_db if card_db is not None else rulelang.card_db()
    item_db = item_db if item_db is not None else rulelang.item_db()
    thresholds: list[int] = []
    for raw_name in items:
        rule = item_db.get(raw_name)
        if rule is None:
            canon = resolve.rules_canonical("item", raw_name)
            if canon:
                rule = item_db.get(canon)
        if isinstance(rule, dict):
            t = _remove_basic_threshold(rule)
            if t is not None:
                thresholds.append(t)
    if not thresholds:
        return False
    return _r_plus_card_count(getattr(state, "deck", ()), card_db) >= min(thresholds)


def _card_info(name: str, card_db: dict | None = None) -> dict:
    db = rulelang.card_db() if card_db is None else card_db
    base = name.removesuffix("+")
    return db.get(name) or db.get(base) or {}


def _is_unique_card(name: str, card_db: dict | None = None) -> bool:
    return "unique" in (_card_info(name, card_db).get("flags") or ())


def reconcile_offered_unique_cards(
    state,
    offered_names: list[str],
    *,
    card_db: dict | None = None,
) -> list[str]:
    """Drop stale/phantom non-customized `重複不可` (`unique`) copies from `state.deck`
    when a multi-tile live `card_pick` visibly offers that unique card.

    In Gakuen Idolmaster, `重複不可` cards already held in the real deck are excluded
    from `card_pick` offers. Seeing a non-Legend `unique` card on a multi-offer picker
    (`>= 2` distinct base cards) proves any matching uncustomized copy in `state.deck`
    is a phantom tracked copy (e.g. from an earlier `confirm_card` OCR mismatch).
    """
    distinct_bases = {name.removesuffix("+") for name in offered_names if name}
    if len(distinct_bases) < 2 or not getattr(state, "deck", None):
        return []
    db = rulelang.card_db() if card_db is None else card_db
    offered_unique_bases: set[str] = set()
    for name in offered_names:
        info = _card_info(name, db)
        if (
            "unique" in (info.get("flags") or ())
            and str(info.get("rarity") or "").lower() != "legend"
        ):
            offered_unique_bases.add(name.removesuffix("+"))
    if not offered_unique_bases:
        return []
    protected = (
        set(getattr(state, "custom_cards", None) or ())
        | set(getattr(state, "custom_card_slots", None) or ())
        | set(getattr(state, "custom_receipts", None) or ())
    )
    removed: list[str] = []
    new_deck: list[str] = []
    for card in state.deck:
        base = card.removesuffix("+")
        if (
            base in offered_unique_bases
            and card not in protected
            and base not in protected
            and f"{base}+" not in protected
        ):
            removed.append(card)
        else:
            new_deck.append(card)
    if removed and new_deck:
        state.deck = new_deck
        return removed
    return []


def _card_buy_legal(state, name: str, card_db: dict) -> bool:
    """Mirror `future_deck::Action::legal` for shop card purchases."""
    info = _card_info(name, card_db)
    if not info:
        return False
    plan = state.resolve_plan() if hasattr(state, "resolve_plan") else getattr(state, "plan", None)
    if plan:
        from gk.agent import slot20
        if not slot20.plan_allows(plan, info.get("plan")):
            return False
    if _is_unique_card(name, card_db):
        base = name.removesuffix("+")
        if base in state.deck or base + "+" in state.deck:
            return False
    if str(info.get("rarity") or "").lower() == "legend":
        settings = (produce_master.load_hajime_legend() or {}).get("scenario", {}).get("settings") or {}
        max_legend = max(0, int(settings.get("max_legend_card_count", 1)))
        held_legend = sum(
            1 for c in state.deck
            if str(_card_info(c, card_db).get("rarity") or "").lower() == "legend"
        )
        if held_legend >= max_legend:
            return False
    return True


def shop(state, cs, cards, drinks, deals, slot_key):
    options = [{"kind": "exit"}]
    choices = [{"kind": "save"}]
    card_db = rulelang.card_db()
    for kind, offers in (("card", cards), ("drink", drinks)):
        for offer in offers:
            if offer.el.state in ("disabled", "dim") or offer.el.kind != "tile":
                continue
            if not offer.price or offer.price < 0:
                raise ValueError("unverified shop price")
            if offer.price > state.p_points:
                continue
            if resolve.rules_canonical(kind, offer.el.text) not in (offer.name, offer.name.removesuffix("+")):
                raise ValueError("unverified shop offer")
            if kind == "card" and not _card_buy_legal(state, offer.name, card_db):
                continue
            choice = dict(kind=kind, name=offer.name, price=offer.price)
            option = dict(kind="buy_"+kind, target=offer.name, price=offer.price, label=offer.el.text,
                          point=list(offer.el.centre), slot=slot_key(offer.el.centre))
            if kind == "drink" and len(state.drinks) >= produce_pick.DEFAULT_MAX_DRINK_SLOTS:
                continue
            choices.append(choice)
            options.append(option)
    skip_targets = getattr(state, "consult_skip_targets", None) or {}
    prune_basics = prune_exam_excluded_basics(state, card_db=card_db)
    for kind, control, price in (("upgrade", cs.upgrade_el, cs.upgrade_cost),
                                 ("delete", cs.delete_el, cs.delete_cost)):
        if (kind in state.consult_skip_actions or not control or control.state in ("disabled", "dim")
                or (kind == "delete" and len(state.deck) <= 6)):
            continue
        if not price or price < 0:
            raise ValueError("unverified service price")
        if price > state.p_points:
            continue
        skipped = skip_targets.get(kind) or ()
        for name in dict.fromkeys(state.deck):
            if name in skipped:
                continue
            if prune_basics and "基本" in name:
                continue
            if name in state.custom_cards and state.deck.count(name) > 1:
                continue
            if kind == "upgrade" and (name.endswith("+") or name+"+" not in card_db):
                continue
            if kind == "delete":
                card_info = card_db.get(name) or card_db.get(name.removesuffix("+")) or {}
                if card_info.get("type") == "trouble":
                    continue
            choices.append(dict(kind=kind, index=state.deck.index(name), price=price))
            options.append(dict(kind=kind, target=name, price=price, label=control.text, point=list(control.centre)))
    if decision := farm.decide(state, "shop", choices):
        i = decision["best_index"]
        best = options[i]
        best.update(terminal=True, farm_rule=decision["farm_rule"])
        return ([best] if i else []), decision, options
    effort_ctx = effort_floor("balanced") if _is_final_visit_week(state) else nullcontext()
    with effort_ctx:
        visit_key = _shop_visit_key(state, cs, cards, drinks, deals)
        visit_cache = getattr(state, "_consult_shop_cache", None)
        if visit_cache is None:
            try:
                visit_cache = {}
                state._consult_shop_cache = visit_cache
            except AttributeError:
                visit_cache = None
        session = _session.get()
        report = None
        if visit_cache is not None and not (session is not None and session["fresh"]):
            cached = visit_cache.get(visit_key)
            if cached is not None:
                report = _project_shop_report(cached["choices"], cached["report"], choices)
        if report is None:
            max_deals, evpi_eval = _adaptive_budget(state)
            with _adaptive_refinement(choices, deals, max_deals=max_deals, evpi_eval=evpi_eval):
                report = evaluate(state, choices, deals)
            if visit_cache is not None:
                if len(visit_cache) >= 16:
                    visit_cache.clear()
                visit_cache[visit_key] = {"choices": deepcopy(choices), "report": deepcopy(report)}
    rows = {row["index"]: row for row in report["ranked"]}
    for i, option in enumerate(options):
        delta = rows[i].get("delta_vs_base", rows[i]["mean_grade"] - rows[0]["mean_grade"])
        option.update(delta_vs_base=delta, forecast=True, terminal=True)
    best = options[report["best_index"]]
    return ([best] if best["delta_vs_base"] > 0 else []), report, options


def migrate(state, origin):
    """Only an explicit matching campaign may cross the controller version boundary."""
    if not origin or state.terminal_version:
        return
    if state.campaign_origin != origin or not state.campaign_parent:
        raise ValueError("campaign evaluator migration requires a matching verified resume")
    if not hasattr(_rust.load(), "produce_terminal"):
        raise ValueError("missing campaign evaluator extension")
    setup_for(state)
    state.terminal_version = 1


def rewards(state, names, deals, kind, skip, reroll=False):
    choices = [{"kind": "save"}] if skip else []
    for name in names:
        if kind == "drink" and len(state.drinks) == produce_pick.DEFAULT_MAX_DRINK_SLOTS:
            choices.extend(dict(kind=kind, name=name, index=i) for i in range(len(state.drinks)))
        else:
            choices.append(dict(kind=kind, name=name))
    if reroll:
        choices.append(dict(kind="reroll", allow_skip=skip))
    if kind == "card" and (decision := farm.decide(state, "reward", choices)):
        return [], decision
    max_deals, evpi_eval = _adaptive_budget(state)
    with _adaptive_refinement(choices, deals, max_deals=max_deals, evpi_eval=evpi_eval):
        report = evaluate(state, choices, deals)
    rows = []
    for row in report["ranked"]:
        choice = choices[row["index"]]
        if choice["kind"] == "reroll":
            continue
        args = (choice.get("name"), row["mean_grade"], row["delta_vs_base"],
                row["win_rate_vs_base"], row["paired_se_vs_base"])
        if kind == "drink":
            drinks = list(state.drinks)
            idx = choice.get("index")
            replaced = None
            if idx is not None:
                replaced, drinks[idx] = drinks[idx], choice["name"]
            elif choice.get("name"):
                drinks.append(choice["name"])
            rows.append(produce_pick.DrinkPickEval(*args, idx, replaced, tuple(drinks)))
        else:
            rows.append(produce_pick.PickEval(*args))
    return rows, report


def deck_actions(state, actions, deals, skip):
    choices = [{"kind":"save"}] if skip else []
    labels = [None] if skip else []
    for name, label, action in actions:
        if name not in state.deck:
            raise ValueError(f"missing deck copy for {name}")
        labels.append(label)
        choices.append(dict(action, index=state.deck.index(name)))
    # Only the free, mandatory picker. Paid upgrades use the verified shop menu.
    if not skip and choices and all(c["kind"] == "upgrade" and not c.get("price") for c in choices):
        if decision := farm.decide(state, "reward", choices):
            return [], decision
    is_final_training = _is_final_visit_week(state) and any(
        c.get("kind") == "training" for c in choices
    )
    if is_final_training:
        # POLICY[TERM-02] W17 特別指導 is the sole pre-Final training visit: floor effort
        # to `balanced` (matching W17 consult) and allocate 32..48 paired deals to cut MC SE.
        eff_deals = max(int(deals), _W17_TRAINING_MIN_DEALS)
        with effort_floor("balanced"):
            max_deals, evpi_eval = _adaptive_budget(state)
            w17_max = (
                max_deals
                if _farm_deals.get() is not None
                else max(max_deals, _W17_TRAINING_ADAPTIVE_MAX_DEALS)
            )
            with _adaptive_refinement(choices, eff_deals, max_deals=w17_max, evpi_eval=evpi_eval):
                report = evaluate(state, choices, eff_deals)
    elif any(c.get("kind") == "change" for c in choices):
        max_deals, evpi_eval = _adaptive_budget(state)
        with _adaptive_refinement(choices, deals, max_deals=max_deals, evpi_eval=evpi_eval):
            report = evaluate(state, choices, deals)
    else:
        report = evaluate(state, choices, deals)
    return [produce_pick.PickEval(labels[r["index"]], r["mean_grade"], r["delta_vs_base"],
            r["win_rate_vs_base"], r["paired_se_vs_base"]) for r in report["ranked"]], report


_EVENT_FAMILY_MARKERS = (
    ("好印象", "review"),
    ("やる気", "card_play_aggressive"),
    ("好調", "parameter_buff"),
    ("集中", "lesson_buff"),
    ("全力", "full_power"),
    ("強気", "concentration"),
)
_EVENT_UNSUPPORTED_MARKERS = (
    "最大体力",
    "Pアイテム",
    "強化",
    "削除",
    "コピー",
    "消費体力",
    "成功確率",
    "成功率",
    "上昇量",
    "回復量",
    "獲得量",
    "%",
)
_EVENT_RESIDUAL_EFFECT_KEYWORDS = (
    "スキルカード",
    "Pドリンク",
    "Pポイント",
    "体力",
    "ステータス",
    "パラメータ",
    "ボーカル",
    "ダンス",
    "ビジュアル",
    "獲得",
    "上昇",
    "回復",
    "チェンジ",
    "トラブル",
    "アイテム",
    "効果",
    "カード",
    "ドリンク",
    "レッスン",
    "試験",
)
_FW_DIGITS = str.maketrans("０１２３４５６７８９＋−－％／", "0123456789+--%/")
_EVENT_ALL_STAT_RE = re.compile(r"(?:全ステータス|全パラメータ|Vo[・/]Da[・/]Vi)(?:上昇)?\+(\d+)(?!%)", flags=re.I)
_EVENT_SINGLE_STAT_RES = (
    (0, re.compile(r"(?:ボーカル|Vo)(?:上昇)?\+(\d+)(?!%)", flags=re.I)),
    (1, re.compile(r"(?:ダンス|Da)(?:上昇)?\+(\d+)(?!%)", flags=re.I)),
    (2, re.compile(r"(?:ビジュアル|Vi)(?:上昇)?\+(\d+)(?!%)", flags=re.I)),
)
_EVENT_STAMINA_PCT_RE = re.compile(r"(?:最大体力の|体力)(\d+(?:\.\d+)?)%分?回復")
_EVENT_HP_GAIN_RE = re.compile(r"(?:体力回復\+?(\d+)|体力\+(\d+))(?!%)")
_EVENT_HP_COST_RE = re.compile(r"(?:体力消費(\d+)|体力-(\d+))(?!%)")
_EVENT_POINTS_GAIN_RE = re.compile(r"Pポイント\+(\d+)(?!%)", flags=re.I)
_EVENT_POINTS_COST_RE = re.compile(r"(?:Pポイント消費(\d+)|Pポイント-(\d+))(?!%)", flags=re.I)
_EVENT_CARD_CHANGE_RE = re.compile(
    r"(?:トラブルカード以外の)?(?:(?:好印象|やる気|好調|集中|全力|強気)関係の|「(?:好印象|やる気|好調|集中|全力|強気)」)?"
    r"スキルカード(?:を)?(?:1枚)?(?:選択して)?(?:異なる)?"
    r"(?:(?:好印象|やる気|好調|集中|全力|強気)関係の|「(?:好印象|やる気|好調|集中|全力|強気)」)?"
    r"(?:スキルカードに)?チェンジ"
)
_EVENT_DRINK_RE = re.compile(r"(?:ランダムな)?Pドリンク(\((?:SR|SSR)以上\))?(?:を)?(?:1[つ本個])?(?:選択して)?獲得", flags=re.I)
_EVENT_CARD_GAIN_RE = re.compile(
    r"(?:ランダムな)?(?:(?:好印象|やる気|好調|集中|全力|強気)関係の|「(?:好印象|やる気|好調|集中|全力|強気)」)?"
    r"スキルカード(?:を)?(?:1枚)?(?:選択して)?獲得"
)
_EVENT_TROUBLE_RE = re.compile(
    r"(?:トラブルカード(?:「眠気」)?(?:を)?(?:1枚)?追加|トラブル追加|眠気(?:を)?(?:1枚)?(?:追加|獲得)?)"
)
_EVENT_SEP_RE = re.compile(r"[\s/・、。,.!！:：;；()（）\[\]「」]+")


def _norm_event_spec_text(text: str) -> str:
    t = re.sub(r"\s+", "", str(text or "").translate(_FW_DIGITS))
    return (
        t.replace("体カ", "体力")
        .replace("トラプル", "トラブル")
        .replace("チエンジ", "チェンジ")
        .replace("（", "(")
        .replace("）", ")")
    )


def _detect_event_family(text: str) -> str | None:
    for jp, fam in _EVENT_FAMILY_MARKERS:
        if f"{jp}関係" in text or f"「{jp}」" in text:
            return fam
    return None


def _parse_event_effects_text(raw_text: str, *, strict_residual: bool, skip_hp_cost: bool = False, skip_points_cost: bool = False) -> dict | None:
    """Parse structured event effects from normalized text, masking consumed spans to prevent double-counting."""
    working = raw_text
    stats = [0, 0, 0]
    hp = 0
    hp_cost = 0
    stamina_pct = 0.0
    points = 0
    points_cost = 0
    has_trouble = False
    add_random_drink = False
    drink_sr_plus = False
    add_random_card = False
    card_family: str | None = None
    card_change = False
    card_change_family: str | None = None
    parsed_any = False

    def _consume(pattern: re.Pattern[str], handler) -> None:
        nonlocal working, parsed_any

        def _repl(match: re.Match[str]) -> str:
            nonlocal parsed_any
            handler(match)
            parsed_any = True
            return " "

        working = pattern.sub(_repl, working)

    # 1. Stamina percent recovery first so valid `最大体力の40%分回復` is consumed before checking `最大体力`/`%`.
    def _on_stamina_pct(m: re.Match[str]) -> None:
        nonlocal stamina_pct
        stamina_pct += float(m.group(1))

    _consume(_EVENT_STAMINA_PCT_RE, _on_stamina_pct)

    # 2. All-stat gains before single-stat gains so `Vo/Da/Vi+N` cannot also match `Vi+N`.
    def _on_all_stat(m: re.Match[str]) -> None:
        amt = int(m.group(1))
        stats[0] += amt
        stats[1] += amt
        stats[2] += amt

    _consume(_EVENT_ALL_STAT_RE, _on_all_stat)

    for idx, pat in _EVENT_SINGLE_STAT_RES:
        def _on_single_stat(m: re.Match[str], i: int = idx) -> None:
            stats[i] += int(m.group(1))

        _consume(pat, _on_single_stat)

    def _on_hp_gain(m: re.Match[str]) -> None:
        nonlocal hp
        hp += int(m.group(1) or m.group(2))

    _consume(_EVENT_HP_GAIN_RE, _on_hp_gain)

    def _on_hp_cost(m: re.Match[str]) -> None:
        nonlocal hp, hp_cost
        amt = int(m.group(1) or m.group(2))
        hp_cost += amt
        if not skip_hp_cost:
            hp -= amt

    _consume(_EVENT_HP_COST_RE, _on_hp_cost)

    def _on_points_gain(m: re.Match[str]) -> None:
        nonlocal points
        points += int(m.group(1))

    _consume(_EVENT_POINTS_GAIN_RE, _on_points_gain)

    def _on_points_cost(m: re.Match[str]) -> None:
        nonlocal points, points_cost
        amt = int(m.group(1) or m.group(2))
        points_cost += amt
        if not skip_points_cost:
            points -= amt

    _consume(_EVENT_POINTS_COST_RE, _on_points_cost)

    # 3. Card change before trouble so `トラブルカード以外の...にチェンジ` is not treated as trouble.
    def _on_card_change(m: re.Match[str]) -> None:
        nonlocal card_change, card_change_family
        card_change = True
        card_change_family = _detect_event_family(m.group(0)) or card_change_family

    _consume(_EVENT_CARD_CHANGE_RE, _on_card_change)

    def _on_drink(m: re.Match[str]) -> None:
        nonlocal add_random_drink, drink_sr_plus
        add_random_drink = True
        if m.group(1) and ("SR" in m.group(1).upper() or "SSR" in m.group(1).upper()):
            drink_sr_plus = True

    _consume(_EVENT_DRINK_RE, _on_drink)

    def _on_card_gain(m: re.Match[str]) -> None:
        nonlocal add_random_card, card_family
        add_random_card = True
        card_family = _detect_event_family(m.group(0)) or card_family

    _consume(_EVENT_CARD_GAIN_RE, _on_card_gain)

    def _on_trouble(_m: re.Match[str]) -> None:
        nonlocal has_trouble
        has_trouble = True

    _consume(_EVENT_TROUBLE_RE, _on_trouble)

    residual = _EVENT_SEP_RE.sub("", working)
    if any(m in residual for m in _EVENT_UNSUPPORTED_MARKERS):
        return None
    if strict_residual:
        if residual:
            return None
    elif residual and (
        re.search(r"[+\-\d%]", residual)
        or any(kw in residual for kw in _EVENT_RESIDUAL_EFFECT_KEYWORDS)
    ):
        return None

    return {
        "parsed_any": parsed_any,
        "stats": stats,
        "hp": hp,
        "hp_cost": hp_cost,
        "stamina_pct": stamina_pct,
        "points": points,
        "points_cost": points_cost,
        "has_trouble": has_trouble,
        "add_random_drink": add_random_drink,
        "drink_sr_plus": drink_sr_plus,
        "add_random_card": add_random_card,
        "card_family": card_family,
        "card_change": card_change,
        "card_change_family": card_change_family,
    }


def parse_event_choice_spec(
    row: dict,
    choice_text: str,
    tooltip: str | None = None,
    *,
    event_kind: str | None = None,
    master_data: dict | None = None,
) -> dict | None:
    """Convert a verified event choice (master suggestion or parsed tooltip) into a Rust `Choice::Event`."""
    matched_id = row.get("matched_effect_id")
    if matched_id:
        data = master_data if master_data is not None else produce_master.load_hajime_legend()
        suggestions = ((data or {}).get("events") or {}).get("suggestions") or ()
        rec = next((s for s in suggestions if s.get("id") == matched_id), None)
        if rec is None:
            return None
        stats = [0, 0, 0]
        hp = -int(rec.get("stamina_cost") or 0)
        points = -int(rec.get("p_point_cost") or 0)
        stamina_pct = 0.0
        add_random_drink = False
        drink_sr_plus = False
        add_random_card = False
        card_family = None
        card_change = False
        card_change_family = None
        for eff in rec.get("effects") or ():
            etype = eff.get("type")
            if etype == "stat_gain":
                axis = str(eff.get("stat") or "").lower()
                amt = int(eff.get("max") or eff.get("min") or 0)
                if axis == "vo":
                    stats[0] += amt
                elif axis == "da":
                    stats[1] += amt
                elif axis == "vi":
                    stats[2] += amt
                else:
                    return None
            elif etype == "stamina_recover_pct":
                stamina_pct += float(eff.get("pct") or 0.0)
            elif etype == "drink_select":
                add_random_drink = True
                if str(eff.get("min_rarity") or "").upper() in ("SR", "SSR"):
                    drink_sr_plus = True
            elif etype == "card_select":
                add_random_card = True
                card_family = eff.get("family") or card_family
            elif etype == "card_change":
                card_change = True
                card_change_family = eff.get("family") or card_change_family
            else:
                return None
        granted = rec.get("granted_card_id")
        has_trouble = bool(
            row.get("trouble_penalty")
            or granted == "p_card-00-acc-0_002"
            or (granted is None and str(rec.get("action") or "").startswith("change_"))
        )
        spec: dict = {"kind": "event"}
        if choice_text:
            spec["label"] = choice_text
        if any(stats):
            spec["stats"] = stats
        if hp:
            spec["hp"] = hp
        if stamina_pct > 0.0:
            spec["stamina_pct"] = stamina_pct
        if points:
            spec["points"] = points
        if has_trouble:
            spec["add_trouble"] = "眠気"
        if add_random_drink:
            spec["add_random_drink"] = True
        if drink_sr_plus:
            spec["drink_sr_plus"] = True
        if add_random_card:
            spec["add_random_card"] = True
            if card_family:
                spec["card_family"] = str(card_family)
        if card_change:
            spec["card_change"] = True
            if card_change_family:
                spec["card_change_family"] = str(card_change_family)
        kind = rec.get("kind") or event_kind
        if kind in ("school", "activity"):
            spec["event_kind"] = kind
        return spec

    norm_tip = _norm_event_spec_text(tooltip) if tooltip else ""
    norm_choice = _norm_event_spec_text(choice_text)

    if norm_tip:
        choice_check = _EVENT_STAMINA_PCT_RE.sub(" ", norm_choice)
        if any(m in choice_check for m in _EVENT_UNSUPPORTED_MARKERS):
            return None
        parsed = _parse_event_effects_text(norm_tip, strict_residual=True)
        if parsed is None:
            return None
        tip_only_cost = (
            not any(parsed["stats"])
            and parsed["stamina_pct"] == 0.0
            and parsed["hp"] <= 0
            and parsed["points"] <= 0
            and not parsed["has_trouble"]
            and not parsed["add_random_drink"]
            and not parsed["add_random_card"]
            and not parsed["card_change"]
        )
        if tip_only_cost and norm_choice and norm_choice != norm_tip:
            extra = _parse_event_effects_text(
                norm_choice,
                strict_residual=False,
                skip_hp_cost=parsed["hp_cost"] > 0,
                skip_points_cost=parsed["points_cost"] > 0,
            )
            if extra is None:
                return None
            for i in range(3):
                parsed["stats"][i] += extra["stats"][i]
            parsed["hp"] += extra["hp"]
            parsed["stamina_pct"] += extra["stamina_pct"]
            parsed["points"] += extra["points"]
            parsed["has_trouble"] = parsed["has_trouble"] or extra["has_trouble"]
            parsed["add_random_drink"] = parsed["add_random_drink"] or extra["add_random_drink"]
            parsed["drink_sr_plus"] = parsed["drink_sr_plus"] or extra["drink_sr_plus"]
            parsed["add_random_card"] = parsed["add_random_card"] or extra["add_random_card"]
            parsed["card_family"] = parsed["card_family"] or extra["card_family"]
            parsed["card_change"] = parsed["card_change"] or extra["card_change"]
            parsed["card_change_family"] = parsed["card_change_family"] or extra["card_change_family"]
            parsed["parsed_any"] = parsed["parsed_any"] or extra["parsed_any"]
        elif norm_choice and norm_choice != norm_tip:
            if parsed["hp_cost"] == 0:
                for m in _EVENT_HP_COST_RE.finditer(norm_choice):
                    parsed["hp"] -= int(m.group(1) or m.group(2))
                    parsed["parsed_any"] = True
            if parsed["points_cost"] == 0:
                for m in _EVENT_POINTS_COST_RE.finditer(norm_choice):
                    parsed["points"] -= int(m.group(1) or m.group(2))
                    parsed["parsed_any"] = True
            if not parsed["has_trouble"] and _EVENT_TROUBLE_RE.search(norm_choice):
                parsed["has_trouble"] = True
                parsed["parsed_any"] = True
    else:
        if not norm_choice:
            return None
        parsed = _parse_event_effects_text(norm_choice, strict_residual=False)
        if parsed is None:
            return None

    has_trouble = bool(row.get("trouble_penalty") or parsed["has_trouble"])
    if not parsed["parsed_any"] and not has_trouble:
        return None

    stats = parsed["stats"]
    hp = parsed["hp"]
    stamina_pct = parsed["stamina_pct"]
    points = parsed["points"]
    add_random_drink = parsed["add_random_drink"]
    drink_sr_plus = parsed["drink_sr_plus"]
    add_random_card = parsed["add_random_card"]
    card_family = parsed["card_family"]
    card_change = parsed["card_change"]
    card_change_family = parsed["card_change_family"]

    spec = {"kind": "event"}
    if choice_text:
        spec["label"] = choice_text
    if any(stats):
        spec["stats"] = stats
    if hp:
        spec["hp"] = hp
    if stamina_pct > 0.0:
        spec["stamina_pct"] = stamina_pct
    if points:
        spec["points"] = points
    if has_trouble:
        spec["add_trouble"] = "眠気"
    if add_random_drink:
        spec["add_random_drink"] = True
    if drink_sr_plus:
        spec["drink_sr_plus"] = True
    if add_random_card:
        spec["add_random_card"] = True
        if card_family:
            spec["card_family"] = card_family
    if card_change:
        spec["card_change"] = True
        if card_change_family:
            spec["card_change_family"] = card_change_family
    if event_kind in ("school", "activity"):
        spec["event_kind"] = event_kind
    return spec


def _event_choices_vary_cards(specs: list[dict]) -> bool:
    """True when event choices differ in card/trouble-card effects (e.g. `眠気`, `card_change`, `add_random_card`)."""
    sigs = {
        (
            s.get("add_trouble"),
            bool(s.get("add_random_card")),
            s.get("card_family"),
            bool(s.get("card_change")),
            s.get("card_change_family"),
        )
        for s in specs
    }
    return len(sigs) >= 2


def event_choices(state, choices_els, ranked_rows, previews, deals, *, event_kind=None, master_data=None):
    """Evaluate all enabled event choices through `produce_terminal` (`E[Eval]`).

    Returns `(ordered_choice_indices, eval_by_choice_index, report)` or `None` when
    any enabled choice cannot be parsed into a structured `Choice::Event` (or <2 enabled).
    """
    enabled_rows = sorted(
        (r for r in ranked_rows if r.get("available")),
        key=lambda r: int(r["choice_index"]),
    )
    if len(enabled_rows) < 2:
        return None
    choice_indices: list[int] = []
    specs: list[dict] = []
    for row in enabled_rows:
        idx = int(row["choice_index"])
        text = choices_els[idx].text if idx < len(choices_els) else str(row.get("target") or "")
        tip = previews[idx] if (previews and idx < len(previews)) else None
        spec = parse_event_choice_spec(
            row,
            text,
            tip,
            event_kind=event_kind,
            master_data=master_data,
        )
        if spec is None:
            return None
        choice_indices.append(idx)
        specs.append(spec)
    if _event_choices_vary_cards(specs):
        max_deals, evpi_eval = _adaptive_budget(state)
        with _adaptive_refinement(specs, deals, max_deals=max_deals, evpi_eval=evpi_eval):
            report = evaluate(state, specs, deals)
    else:
        report = evaluate(state, specs, deals)
    eval_by_choice: dict[int, dict] = {}
    ordered_indices: list[int] = []
    for est in report["ranked"]:
        c_idx = choice_indices[int(est["index"])]
        eval_by_choice[c_idx] = est
        ordered_indices.append(c_idx)
    return ordered_indices, eval_by_choice, report


def _activity_choice(option: dict) -> dict:
    kind = option["kind"]
    if kind == "lesson":
        stat = option.get("stat")
        if not stat:
            raise ValueError("lesson choice missing stat")
        return {"kind": "lesson", "stat": stat, "sp": bool(option.get("sp"))}
    if kind == "class":
        return {"kind": "activity", "name": "class"}
    return {"kind": "activity", "name": kind}


def activity(state, options, deals):
    choices = [_activity_choice(o) for o in options]
    # Validate a table pick against this week's actual HUD before relying on it.
    # Only simulate the other options when survival is uncertain.
    if decision := farm.decide(state, "schedule", choices):
        index = decision["best_index"]
        report = evaluate(state, [choices[index]], deals)
        farm.refresh(state, report["ranked"][0])
        if farm.decide(state, "schedule", choices):
            report["farm_rule"] = decision["farm_rule"]
            return _activity_result([options[index]], report)
    max_deals, evpi_eval = _adaptive_budget(state, schedule=True)
    with _adaptive_refinement(
        choices,
        deals,
        max_deals=max_deals,
        z=_WEEK_SCHEDULE_ADAPTIVE_Z,
        evpi_eval=evpi_eval,
    ):
        report = evaluate(state, choices, deals)
    farm.refresh(state, report["ranked"][0])
    return _activity_result(options, report)


def _activity_result(options, report):
    ranked = []
    for row in report["ranked"]:
        option = options[row["index"]]
        ranked.append(produce_pick.WeekActionScore(option, option["kind"], option.get("stat"),
                      option.get("sp", False), row["mean_grade"], report.get("farm_rule", "mean final evaluation")))
    best = ranked[0]
    return produce_pick.WeekRecommendation(best.option, best.kind, best.stat, best.score,
                                           best.reason, tuple(ranked)), report


def _trial_state(state):
    """Isolate planner edits without copying the asynchronous weekly display worker."""
    trial = copy(state)
    trial.__dict__ = deepcopy({key: value for key, value in vars(state).items()
                               if not key.startswith("_weekly_") and key != "weekly_forecasts"})
    trial.weekly_forecasts = deepcopy(state.weekly_forecasts)
    return trial


def commit_trial(state, trial):
    state.__dict__.update({k: v for k, v in vars(trial).items() if k != "weekly_forecasts"})


def _norm_tap_label(label: str) -> str:
    """Fold P-coin icon glyph jitter (`削除 ©100` vs `削除 100`), Latin diacritics (`Š`->`S`), and dash variants."""
    return ocr_norm.fold_latin_diacritics(ocr_norm.fold_jp_ocr(ocr_norm.strip_icon_glyphs(label))).upper()


def _week_schedule_label_canonical(label: str) -> str | None:
    """Map `week_schedule` tile OCR punctuation/kana variants to a strict canonical token, or None."""
    norm = re.sub(r"\s+", "", _norm_tap_label(label))
    if not norm:
        return None
    m = ocr_norm.WEEK_SCHEDULE_LESSON_LABEL_RE.fullmatch(norm)
    if m:
        return f"lesson:{m.group(1)}"
    if norm == "ホーカルレツスン":
        return "lesson:VO"
    if norm == "タンスレツスン":
        return "lesson:DA"
    if norm == "ヒシユアルレツスン":
        return "lesson:VI"
    if norm in ("おてかけ", "お出かけ"):
        return "outing"
    if norm in ("追い込みレツスン", "おいこみレツスン"):
        return "oikomi"
    return None


def _same_planned_tap(report: Mapping[str, Any] | None, checked: Mapping[str, Any] | None) -> bool:
    if not (
        checked
        and checked.get("planned_tap")
        and report
        and report.get("planned_tap")
        and _tap_labels_match(
            report["planned_tap"]["label"],
            checked["planned_tap"]["label"],
            screen=report["screen"],
        )
    ):
        return False
    before_pt = report["planned_tap"]["point"]
    after_pt = checked["planned_tap"]["point"]
    if len(before_pt) != 2 or len(after_pt) != 2:
        return False
    dx = abs(after_pt[0] - before_pt[0])
    dy = abs(after_pt[1] - before_pt[1])
    # On `week_schedule`, perception can alternate between the full tile `icon` box
    # and its bottom `text` label strip for the same tile: X stays aligned (<=0.03)
    # while Y shifts within the tile (~0.04-0.06).
    max_dy = 0.07 if report["screen"] == "week_schedule" else 0.03
    return dx <= 0.03 and dy <= max_dy


def _tap_labels_match(before_label: str, after_label: str, *, screen: str | None = None) -> bool:
    if screen == "event_choice":
        # Remove a detached chevron before folding whitespace. An attached
        # upgrade suffix must remain distinguishable from a detached mark.
        return _event_choice_labels_equivalent(before_label, after_label)
    if _norm_tap_label(before_label) == _norm_tap_label(after_label):
        return True
    if screen == "week_schedule":
        cb = _week_schedule_label_canonical(before_label)
        return cb is not None and cb == _week_schedule_label_canonical(after_label)
    return False


_STATIC_SCREEN_BOX_DIFF = 1.2
_STATIC_SCREEN_LUMA_SHIFT = 6.0
_STATIC_HUD_MAX_CY = 0.16
_STATIC_UI_MIN_ANCHORS = 2
_STATIC_UI_KINDS = frozenset(("button", "tile", "icon", "badge"))
_INPUT_CHANGE_REPLAN_LIMIT = 2  # at most 2 retries (3 total planning attempts) on settled input change


def _valid_norm_box(raw) -> tuple[float, float, float, float] | None:
    if not isinstance(raw, (tuple, list)) or len(raw) != 4:
        return None
    try:
        x, y, bw, bh = (float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    if bw <= 0.0 or bh <= 0.0:
        return None
    return (x, y, bw, bh)


def _norm_box_to_pixels(
    box: tuple[float, float, float, float],
    width: int,
    height: int,
) -> tuple[int, int, int, int] | None:
    x, y, bw, bh = box
    x0 = max(0, min(width, int(round(x * width))))
    y0 = max(0, min(height, int(round(y * height))))
    x1 = max(0, min(width, int(round((x + bw) * width))))
    y1 = max(0, min(height, int(round((y + bh) * height))))
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _ui_regions_static(pre_frame, post_frame, view, report, *, guard=None) -> bool:
    """Fail-closed check that anchor-derived UI/HUD/offer regions stayed static across simulation.

    Ignores unanchored background motion (e.g. animated 3D idol center torso) while failing closed
    whenever `view.dialog` is present, `guard.classify(view).dangerous` is True, fewer than 2 UI
    anchor boxes exist, `planned_tap` has no backing anchor box, global mean luminance shifts by
    `>= 6.0` (dark modal scrim / fade), or any checked UI/HUD/offer box has mean abs diff `>= 1.2`.
    """
    if (
        pre_frame is None
        or post_frame is None
        or getattr(pre_frame, "ndim", 0) not in (2, 3)
        or getattr(post_frame, "ndim", 0) not in (2, 3)
        or pre_frame.shape != post_frame.shape
        or pre_frame.shape[0] <= 0
        or pre_frame.shape[1] <= 0
    ):
        return False
    if view is None or getattr(view, "dialog", None) is not None:
        return False
    elements = getattr(view, "elements", None)
    if not elements:
        return False
    if any(getattr(el, "kind", "") == "dialog" for el in elements):
        return False
    if guard is not None:
        if guard.classify(view).dangerous:
            return False
    else:
        from gk.agent.produce_guard import classify_danger
        from gk.agent.scene import View

        if isinstance(view, View) and classify_danger(view).dangerous:
            return False

    h, w = pre_frame.shape[:2]
    pixel_boxes: set[tuple[int, int, int, int]] = set()
    all_elem_boxes: list[tuple[tuple[float, float, float, float], tuple[int, int, int, int]]] = []
    for el in elements:
        box = _valid_norm_box(getattr(el, "box", None))
        if box is None:
            continue
        px_box = _norm_box_to_pixels(box, w, h)
        if px_box is None:
            continue
        all_elem_boxes.append((box, px_box))
        kind = getattr(el, "kind", "")
        cy = box[1] + box[3] * 0.5
        if cy < _STATIC_HUD_MAX_CY or kind in _STATIC_UI_KINDS:
            pixel_boxes.add(px_box)

    planned_tap = report.get("planned_tap") if isinstance(report, Mapping) else None
    if isinstance(planned_tap, Mapping):
        tap_matched = False
        tap_box = _valid_norm_box(planned_tap.get("box"))
        if tap_box is not None:
            px_box = _norm_box_to_pixels(tap_box, w, h)
            if px_box is not None:
                pixel_boxes.add(px_box)
                tap_matched = True
        else:
            pt = planned_tap.get("point")
            if isinstance(pt, (list, tuple)) and len(pt) == 2:
                try:
                    px, py = float(pt[0]), float(pt[1])
                except (TypeError, ValueError):
                    return False
                for (bx, by, bw, bh), px_box in all_elem_boxes:
                    if bx <= px <= bx + bw and by <= py <= by + bh:
                        pixel_boxes.add(px_box)
                        tap_matched = True
        if not tap_matched:
            return False

    if len(pixel_boxes) < _STATIC_UI_MIN_ANCHORS:
        return False

    import cv2
    import numpy as np

    pre_gray = cv2.cvtColor(pre_frame, cv2.COLOR_BGR2GRAY) if pre_frame.ndim == 3 else pre_frame
    post_gray = cv2.cvtColor(post_frame, cv2.COLOR_BGR2GRAY) if post_frame.ndim == 3 else post_frame
    if abs(float(pre_gray.mean()) - float(post_gray.mean())) >= _STATIC_SCREEN_LUMA_SHIFT:
        return False

    for x0, y0, x1, y1 in pixel_boxes:
        pre_roi = pre_frame[y0:y1, x0:x1].astype(np.int16)
        post_roi = post_frame[y0:y1, x0:x1].astype(np.int16)
        if float(np.abs(pre_roi - post_roi).mean()) >= _STATIC_SCREEN_BOX_DIFF:
            return False
    return True


def _has_local_grabber(run) -> bool:
    service = getattr(run, "service", None)
    if service is None:
        return False
    return "grabber" in getattr(service, "__dict__", {}) or hasattr(type(service), "grabber")


def _grab_local_frame(service):
    grabber = getattr(service, "grabber", None)
    grab = getattr(grabber, "grab", None)
    if not callable(grab):
        return None
    return grab()


async def _grab_frame(run):
    """Capture a raw local BGR frame if `run.service.grabber` is available."""
    if not _has_local_grabber(run):
        return None
    try:
        frame = await asyncio.wait_for(asyncio.to_thread(_grab_local_frame, run.service), 2.0)
        if frame is None or getattr(frame, "ndim", 0) not in (2, 3) or min(frame.shape[:2]) <= 0:
            return None
        return frame
    except Exception:
        return None


async def scout(run, view, state, deals, guard):
    """No coordinates or debit authorizations enter the cache. Reparse after slow work."""
    with farm_budget(deals) if getattr(state, "run_mode", "normal") == "farm" else nullcontext():
        return await _scout(run, view, state, deals, guard)


async def _scout(run, view, state, deals, guard):
    from gk.agent import produce

    cache = getattr(run, "campaign_estimates", {})
    run.campaign_estimates = cache
    if len(cache) > 128:
        cache.clear()
    session = dict(cache=cache, keys=[], fresh=False, miss=False)
    token = _session.set(session)
    try:
        for replan in range(_INPUT_CHANGE_REPLAN_LIMIT + 1):
            session.update(keys=[], fresh=False, miss=False)
            pre_frame = None
            post_frame = None
            try:
                pre_frame = await _grab_frame(run)
                trial = _trial_state(state)
                task = asyncio.create_task(produce._scout_live_scene(run, view, trial, deals, guard))
                started = time.monotonic()
                try:
                    while not (await asyncio.wait([task], timeout=10))[0]:
                        await run.step(f"campaign simulation W{trial.week} to W{trial.total_weeks} "
                                       f"({len(session['keys'])} comparisons started, {time.monotonic()-started:.0f}s)")
                    report = task.result()
                finally:
                    if not task.done():
                        task.cancel()
                static_safe = False
                if session["miss"] and report.get("planned_tap"):
                    post_frame = await _grab_frame(run) if pre_frame is not None else None
                    static_safe = _ui_regions_static(
                        pre_frame, post_frame, view, report, guard=guard
                    )
            finally:
                pre_frame = None
                post_frame = None
            if session["miss"] and report.get("planned_tap") and not static_safe:
                before = list(session["keys"])
                after = max(view.ts, time.time())
                await run.step("campaign simulation complete, checking fresh offers and balance")
                fresh = checked = None
                input_changed = False
                input_changed_streak = 0
                offer_mismatch_streak = 0
                for attempt in range(6):
                    fresh = await run.scene(lambda v: v.ts > after, "fresh post-simulation screen")
                    if fresh.ts <= after or guard.classify(fresh).dangerous:
                        raise Failed("unsafe or stale post-simulation screen")
                    after = fresh.ts
                    session.update(fresh=True, keys=[])
                    trial = _trial_state(state)
                    try:
                        checked = await produce._scout_live_scene(run, fresh, trial, deals, guard)
                    except _InputsChanged:
                        input_changed_streak += 1
                        offer_mismatch_streak = 0
                        if input_changed_streak < 2 and attempt < 5:
                            continue
                        input_changed = True
                        break
                    if not checked or checked.get("screen") == "danger":
                        raise Failed("campaign offer changed during calculation")
                    input_changed_streak = 0
                    rec_kind = (checked.get("recommendation") or {}).get("kind") or ""
                    if (checked["screen"] == report["screen"] and not checked.get("planned_tap")
                            and rec_kind.startswith("wait")):
                        offer_mismatch_streak = 0
                        continue
                    same_tap = _same_planned_tap(report, checked)
                    if (
                        checked
                        and checked["screen"] == report["screen"]
                        and checked.get("planned_tap")
                        and (before != session["keys"] or not same_tap)
                    ):
                        offer_mismatch_streak += 1
                        if offer_mismatch_streak < 2 and attempt < 5:
                            continue
                    break
                if input_changed:
                    if replan < _INPUT_CHANGE_REPLAN_LIMIT:
                        await run.step(
                            f"campaign inputs changed during calculation, re-planning on fresh screen "
                            f"({replan + 1}/{_INPUT_CHANGE_REPLAN_LIMIT})"
                        )
                        view = fresh
                        continue
                    checked = {"screen": produce.inspect_produce_screen(fresh, guard=guard).kind
                               if hasattr(fresh, "elements") else report["screen"]}
                if (input_changed or before != session["keys"] or checked["screen"] != report["screen"]
                        or not _same_planned_tap(report, checked)):
                    if guard.classify(fresh).dangerous or checked["screen"] == "danger":
                        raise Failed("campaign offer changed during calculation")
                    screen_info = dict(checked.get("screen_info") or {})
                    screen_info.setdefault("kind", checked["screen"])
                    screen_info.setdefault("summary", "")
                    return fresh, {
                        "screen": checked["screen"],
                        "screen_info": screen_info,
                        "parsed": checked.get("parsed", {}),
                        "recommendation": {
                            "action": "wait_offer_changed",
                            "reason": "campaign offer changed during calculation",
                        },
                        "planned_tap": None,
                    }
                view, report = fresh, checked
            commit_trial(state, trial)
            return view, report
    finally:
        _session.reset(token)
