"""Thin Python facade over Rust `gk-produce` (`gk_py.produce_*`) for 定期公演『初』 decisions.

Pure exam-layer module (no imports from `agent/`, `gamehost/` or `gateway/`). Delegates all
coupled-deal deck/card/upgrade/delete/drink rollouts, weekly schedule recommendations, and
event-choice scoring to the shared Rust `gk-produce` crate with zero per-candidate Python
round-trips:

    rank_card_picks(state_cfg, candidates, allow_skip=True, deals=32)
    decide_card_offer(state_cfg, offers, rerolls_left=1, deals=32)   # take / skip / reroll
    rank_upgrades(state_cfg, upgradable, deals=32)
    rank_customs(state_cfg, card_name, variants, deals=32)
    rank_deletions(state_cfg, removable, deals=32)
    rank_drink_picks(state_cfg, candidates, max_slots=3, deals=32)
    recommend_week_action(status, options)
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Sequence

from . import _rust, compiler, produce_master, rulelang

TYPES = ("vo", "da", "vi")
DEFAULT_DEALS = 32
DEFAULT_SEED0 = 5000
DEFAULT_MAX_DRINK_SLOTS = 3

# Default 定期公演『初』 schedule constants (Legend overrides loaded from `produce_master` when present).
DEFAULT_TOTAL_WEEKS = 12
DEFAULT_MIDTERM_WEEK = 6
DEFAULT_STAT_CAPS = {"vo": 1500, "da": 1500, "vi": 1500}
LEGEND_TOTAL_WEEKS = 18
LEGEND_MIDTERM_WEEK = 10
LEGEND_STAT_CAP = 3000
# POLICY[OFFER-06] Generic desktop defaults for spending and stamina.
DEFAULT_CONSULT_THRESHOLD = 150
DEFAULT_STAMINA_FLOOR_RATIO = 0.30
DEFAULT_OIKOMI_FLOOR_RATIO = 0.55

_COMPILED_CACHE: dict[str, dict] = {}


# ───────────────────────────── result types ─────────────────────────────

class PickEval(NamedTuple):
    """Ranked outcome for one card pick, upgrade, or deletion option.

    Unpacks directly as `(candidate, mean_score, delta_vs_base, win_rate_vs_base, se)`.
    `candidate is None` denotes skipping / keeping the deck unchanged.
    """
    candidate: str | None
    mean_score: float
    delta_vs_base: float
    win_rate_vs_base: float
    se: float


class DrinkPickEval(NamedTuple):
    """Ranked outcome for one P-drink pick / replacement / skip option.

    First five fields mirror `PickEval`:
    `(candidate, mean_score, delta_vs_base, win_rate_vs_base, se)`.
    `replace_slot` is `None` when skipping or taking into an empty slot, and `0..max_slots-1`
    when replacing an existing drink slot.
    """
    candidate: str | None
    mean_score: float
    delta_vs_base: float
    win_rate_vs_base: float
    se: float
    replace_slot: int | None = None
    replaced: str | None = None
    resulting_drinks: tuple[str, ...] = ()


# Retain the public tuple lengths, unpacking, hashing and comparison semantics.
# Only opt-in display rows have this extra attribute.
class _ForecastPick(PickEval):
    produce_forecast: dict[str, Any] | None


class _ForecastDrink(DrinkPickEval):
    produce_forecast: dict[str, Any] | None


def pick_row(row: Any) -> PickEval:
    if not isinstance(row, Mapping):
        return PickEval(*row)
    out = _ForecastPick(*(row[k] for k in PickEval._fields))
    out.produce_forecast = row.get("produce_forecast")
    return out


def _drink_row(row: Any) -> DrinkPickEval:
    if not isinstance(row, Mapping):
        return DrinkPickEval(*row[:-1], tuple(row[-1]))
    out = _ForecastDrink(*(row[k] for k in DrinkPickEval._fields[:-1]), tuple(row["resulting_drinks"]))
    out.produce_forecast = row.get("produce_forecast")
    return out


def forecast_fields(row: PickEval | DrinkPickEval) -> dict[str, Any]:
    forecast = getattr(row, "produce_forecast", None)
    return {"produce_forecast": forecast} if forecast else {}


@dataclass(frozen=True)
class WeekActionScore:
    """One scored weekly schedule option."""
    option: Any
    kind: str
    stat: str | None
    sp: bool
    score: float
    reason: str


@dataclass(frozen=True)
class WeekRecommendation:
    """Recommended weekly schedule action with full ranked breakdown."""
    action: Any
    kind: str
    stat: str | None
    score: float
    reason: str
    ranked: tuple[WeekActionScore, ...]


# ───────────────────────────── config normalisation ─────────────────────────────

def idol_stat_weights(
    idol: str | produce_master.IdolPlanInfo,
    *,
    data: dict[str, Any] | None = None,
) -> dict[str, float] | None:
    """Derive normalised Vo/Da/Vi target weights (mean 1.0) for an idol from `produce_master`."""
    rm = produce_master._rust_master(data)
    if rm is None:
        return None
    query = idol.id if isinstance(idol, produce_master.IdolPlanInfo) else str(idol)
    return rm.idol_stat_weights(query)


def _normalise_items(raw_items: Sequence[Any] | None) -> list[list[str]]:
    """Accept P items as either effect-line lists (`[["元気+2"]]`) or item DB names (`["初星バッチ"]`)."""
    if not raw_items:
        return []
    items_db: dict[str, dict] | None = None
    out: list[list[str]] = []
    for entry in raw_items:
        if isinstance(entry, str):
            if items_db is None:
                items_db = rulelang.item_db()
            rec = items_db.get(entry)
            out.append(list(rec["source_text"]) if (rec and rec.get("source_text")) else [entry])
        elif isinstance(entry, Mapping):
            name = str(entry.get("name") or "")
            if entry.get("effects"):
                out.append([str(x) for x in entry["effects"]])
            elif name:
                if items_db is None:
                    items_db = rulelang.item_db()
                rec = items_db.get(name)
                if rec and rec.get("source_text"):
                    out.append(list(rec["source_text"]))
        elif isinstance(entry, (list, tuple)):
            lines = [str(x) for x in entry if x]
            if lines:
                out.append(lines)
    return out


def normalize_state_cfg(state_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a produce/exam state config into a compiled stage config dict."""
    mod = _rust.load()
    cfg = copy.deepcopy(dict(state_cfg))
    deck = [str(c) for c in (cfg.get("deck") or ())]
    if not deck:
        raise ValueError("state_cfg must contain a non-empty `deck`")
    cfg["deck"] = deck

    stamina = int(cfg.get("stamina") or 30)
    max_stamina = int(cfg.get("max_stamina") or stamina)
    cfg["stamina"] = max(1, stamina)
    cfg["max_stamina"] = max(cfg["stamina"], max_stamina)
    cfg["extra_draw"] = int(cfg.get("extra_draw") or 0)

    idol_name = str(cfg.get("idol") or "").strip()
    if idol_name and not cfg.get("plan"):
        info = produce_master.idol_plan(idol_name)
        if info is not None:
            cfg["plan"] = info.plan

    exam_spec_obj: produce_master.ExamSpec | None = None
    exam_kind = cfg.get("exam_kind")
    if exam_kind is None and idol_name and cfg.get("week") is not None:
        wk = int(cfg["week"])
        mid_wk = int(cfg.get("midterm_week") or LEGEND_MIDTERM_WEEK)
        exam_kind = "midterm" if wk <= mid_wk else "final"
    if exam_kind is not None:
        exam_spec_obj = produce_master.exam_spec(exam_kind, idol=idol_name or None)

    raw_mults = cfg.get("mults")
    if isinstance(raw_mults, Mapping) and raw_mults:
        mults = {k: float(raw_mults.get(k, 1.0)) for k in TYPES}
    elif isinstance(cfg.get("stats"), Mapping):
        st_map = cfg["stats"]
        vo = float(st_map.get("vo", st_map.get("VO", 0)) or 0)
        da = float(st_map.get("da", st_map.get("DA", 0)) or 0)
        vi = float(st_map.get("vi", st_map.get("VI", 0)) or 0)
        mults = (
            exam_spec_obj.score_mults(vo, da, vi)
            if (exam_spec_obj is not None and exam_spec_obj.curve)
            else mod.produce_fallback_stat_mults(vo, da, vi)
        )
    elif any(k in cfg for k in TYPES):
        vo = float(cfg.get("vo", 0) or 0)
        da = float(cfg.get("da", 0) or 0)
        vi = float(cfg.get("vi", 0) or 0)
        mults = (
            exam_spec_obj.score_mults(vo, da, vi)
            if (exam_spec_obj is not None and exam_spec_obj.curve)
            else mod.produce_fallback_stat_mults(vo, da, vi)
        )
    else:
        mults = {"vo": 1.0, "da": 1.0, "vi": 1.0}
    cfg["mults"] = mults

    turns = cfg.get("turns")
    type_counts = cfg.get("type_counts")
    if (not turns and not type_counts) or isinstance(turns, int):
        turn_count = int(turns or cfg.get("turn_count") or (exam_spec_obj.turns if exam_spec_obj else 12))
        if exam_spec_obj is not None and not cfg.get("is_lesson"):
            # Rust normalize_stage_spec has the master and uses exam_turns(weights).
            # Supplying a default list here overrides that distribution with the strongest stat.
            cfg.pop("turns", None)
            cfg["turn_count"] = turn_count
            cfg["exam_kind"] = exam_kind
        else:
            cfg["turns"] = list(mod.produce_default_turns(mults["vo"], mults["da"], mults["vi"], turn_count))

    cfg["events"] = dict(cfg.get("events") or {})
    cfg["items"] = _normalise_items(cfg.get("items"))
    cfg["custom"] = dict(cfg.get("custom") or {})
    cfg["drinks"] = [str(d) for d in (cfg.get("drinks") or ()) if d]

    if not rulelang.is_compiled(cfg):
        src = rulelang.stage_source(cfg)
        cached = _COMPILED_CACHE.get(src)
        if cached is None:
            cached = compiler.compile_stage(cfg)["rules"]
            if len(_COMPILED_CACHE) > 256:
                _COMPILED_CACHE.clear()
            _COMPILED_CACHE[src] = cached
        cfg["rules"] = cached
    return cfg


def _add_card_to_deck(
    deck: Sequence[str],
    card_name: str,
    db: Mapping[str, dict] | None = None,
) -> list[str]:
    """Return deck after adding `card_name`, respecting `重複不可` (`unique`) rules."""
    _ = db  # Retained for backwards-compatible signature with produce.py callers.
    return list(_rust.load().produce_add_card_to_deck(_rust.library(), [str(c) for c in deck], str(card_name)))


# ───────────────────────────── deck-level pick rankers ─────────────────────────────

def _stage_payload(state_cfg: Mapping[str, Any]) -> tuple[Any, Any, str, Any | None]:
    cfg = normalize_state_cfg(state_cfg)
    mod = _rust.load()
    if cfg.get("custom_instances") and not getattr(mod, "CUSTOM_INSTANCES", False):
        raise ValueError("rebuild gk-py before evaluating a per-copy training receipt")
    lib = _rust.library()
    rm = produce_master._rust_master()
    return mod, lib, json.dumps(cfg, ensure_ascii=False), rm


def eval_deck(
    state_cfg: Mapping[str, Any],
    *,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate a single deck over coupled deals in Rust, returning `{mean, p10, p50, p90, sd, scores}`."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    return mod.produce_eval_deck(
        lib,
        spec_json,
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )


def rank_card_picks(
    state_cfg: Mapping[str, Any],
    candidates: Sequence[str],
    *,
    allow_skip: bool = True,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[PickEval]:
    """Rank adding each candidate skill card vs skipping (`None`) via coupled-deal Rust rollouts."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    rows = mod.produce_rank_cards(
        lib,
        spec_json,
        [str(c) for c in candidates if c],
        allow_skip=bool(allow_skip),
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )
    return [pick_row(row) for row in rows]


def decide_card_offer(
    state_cfg: Mapping[str, Any],
    offers: Sequence[str],
    *,
    allow_skip: bool = True,
    rerolls_left: int = 0,
    rerolled_this_page: int = 0,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Decide take / skip / reroll for a skill-card offer page in Rust (`gk-produce::reroll`).

    Returns `{action: take|skip|reroll, pick, best_delta, ev_reroll, reserve_cost, threshold,
    rerolls_left, pool_size, reason, ranked: [PickEval-like dicts for the current offers]}`.
    With no rerolls left (or the per-page cap hit) it only ranks the offers (no pool rollouts).
    """
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    return mod.produce_decide_offer_reroll(
        lib,
        spec_json,
        [str(c) for c in offers if c],
        allow_skip=bool(allow_skip),
        rerolls_left=max(0, int(rerolls_left)),
        rerolled_this_page=max(0, int(rerolled_this_page)),
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
        params_json=json.dumps(dict(params)) if params else None,
    )


def rank_upgrades(
    state_cfg: Mapping[str, Any],
    upgradable: Sequence[str] | None = None,
    *,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[PickEval]:
    """Rank upgrading each un-upgraded card (`name -> name+`) in the deck via coupled-deal Rust rollouts."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    up_arg = None if upgradable is None else [str(c) for c in upgradable if c]
    rows = mod.produce_rank_upgrades(
        lib,
        spec_json,
        upgradable=up_arg,
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )
    return [pick_row(row) for row in rows]


def _compile_custom_variant(card_name: str, spec: Any, db: Mapping[str, dict]) -> dict[str, Any]:
    """Ensure a customization variant spec is compiled into a Rust-ready `CardRule` dict."""
    if isinstance(spec, Mapping):
        if "rules" in spec:
            return dict(spec)
        if "variant" in spec:
            return compiler.compile_custom(card_name, dict(spec), db)
        if "lines" in spec:
            if any(k in spec for k in ("picks", "stamina", "force_stamina", "flags", "cost")):
                return compiler.compile_custom(card_name, {"variant": dict(spec), "base": card_name}, db)
            return compiler.compile_custom(card_name, list(spec["lines"]), db)
        if "effects" in spec:
            return compiler.compile_custom(card_name, dict(spec), db)
    elif isinstance(spec, (list, tuple)):
        return compiler.compile_custom(card_name, list(spec), db)
    raise TypeError(f"unsupported customization variant spec for {card_name!r}: {spec!r}")


def rank_customs(
    state_cfg: Mapping[str, Any],
    card_name: str,
    variants: Mapping[str, Any] | Sequence[tuple[str, Any]] | Sequence[Mapping[str, Any]],
    *,
    allow_skip: bool = True,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[PickEval]:
    """Rank applying each customization variant to `card_name` vs keeping base (`None`) via coupled-deal Rust rollouts.

    `variants` may be a mapping `{label: spec}`, a sequence of `(label, spec)` pairs, or a sequence of
    dicts containing `"label"` (with either `"rule"` or master/custom variant fields). Each `spec` may
    already be a compiled `CardRule` dict (containing `"rules"`), or any variant/record/lines input
    accepted by `compiler.compile_custom`.
    """
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    db = rulelang.card_db()
    pairs: list[tuple[str, Any]] = []
    if isinstance(variants, Mapping):
        for label, vspec in variants.items():
            if label:
                pairs.append((str(label), vspec))
    else:
        for item in variants:
            if isinstance(item, Mapping) and "label" in item:
                label = str(item["label"])
                vspec = item["rule"] if "rule" in item else item
            else:
                label_raw, vspec = item
                label = str(label_raw)
            if label:
                pairs.append((label, vspec))

    compiled = [
        [label, _compile_custom_variant(str(card_name), vspec, db)]
        for label, vspec in pairs
    ]
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    rows = mod.produce_rank_customs(
        lib,
        spec_json,
        str(card_name),
        json.dumps(compiled, ensure_ascii=False),
        allow_skip=bool(allow_skip),
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )
    return [pick_row(row) for row in rows]


def rank_deletions(
    state_cfg: Mapping[str, Any],
    removable: Sequence[str] | None = None,
    *,
    allow_skip: bool = True,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[PickEval]:
    """Rank removing one copy of each card (`removable`) vs keeping the deck unchanged (`None`)."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    rem_arg = None if removable is None else [str(c) for c in removable if c]
    rows = mod.produce_rank_deletes(
        lib,
        spec_json,
        removable=rem_arg,
        allow_skip=bool(allow_skip),
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )
    return [pick_row(row) for row in rows]


def drink_reserve(state_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Per-slot expected exam value after the intervening lesson rewards, in true 評価値 (E[Eval])."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(None, all_plans=True)
    return dict(mod.produce_drink_reserve(lib, spec_json, model=model, master=rm))


def rank_drink_picks(
    state_cfg: Mapping[str, Any],
    candidates: Sequence[str],
    *,
    max_slots: int = DEFAULT_MAX_DRINK_SLOTS,
    allow_skip: bool = True,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[DrinkPickEval]:
    """Rank taking each P-drink candidate (into an empty slot, or replacing each slot if full) vs skipping."""
    mod, lib, spec_json, rm = _stage_payload(state_cfg)
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    rows = mod.produce_rank_drinks(
        lib,
        spec_json,
        [str(d) for d in candidates if d],
        max_slots=max(1, int(max_slots)),
        allow_skip=bool(allow_skip),
        deals=max(1, int(deals)),
        seed0=int(seed0),
        workers=_rust.rust_workers(workers),
        model=model,
        master=rm,
    )
    return [_drink_row(row) for row in rows]


# ───────────────────────────── weekly schedule & event heuristics ─────────────────────────────

def _stat_triplet(src: Mapping[str, Any], default: float = 0.0) -> dict[str, float]:
    return {
        k: float(src.get(k, src.get(k.upper(), default)) if src.get(k, src.get(k.upper())) is not None else default)
        for k in TYPES
    }


def _week_status_payload(status: Mapping[str, Any], rm: Any | None) -> dict[str, Any]:
    raw_stats = status.get("stats") if isinstance(status.get("stats"), Mapping) else status
    raw_caps = status.get("stat_caps") if isinstance(status.get("stat_caps"), Mapping) else None
    raw_weights = status.get("stat_weights") if isinstance(status.get("stat_weights"), Mapping) else None

    diff = str(status.get("difficulty") or "").strip().lower()
    explicit_total = status.get("total_weeks")
    is_legend = (
        diff == "legend"
        or (explicit_total is not None and int(explicit_total) >= LEGEND_TOTAL_WEEKS)
        or (explicit_total is None and raw_caps is None and rm is not None)
    )
    default_cap = float(rm.stat_cap if (is_legend and rm is not None) else (LEGEND_STAT_CAP if is_legend else DEFAULT_STAT_CAPS["vo"]))

    return {
        "week": max(0, int(status.get("week") or 1)),
        "total_weeks": int(explicit_total) if explicit_total is not None else None,
        "midterm_week": int(status["midterm_week"]) if status.get("midterm_week") is not None else None,
        "difficulty": str(status["difficulty"]) if status.get("difficulty") is not None else None,
        "idol": str(status["idol"]) if status.get("idol") is not None else None,
        "stamina": int(status["stamina"]) if status.get("stamina") is not None else None,
        "max_stamina": int(status["max_stamina"]) if status.get("max_stamina") is not None else None,
        "stamina_floor": int(status["stamina_floor"]) if status.get("stamina_floor") is not None else None,
        "stats": _stat_triplet(raw_stats, 0.0),
        "stat_caps": _stat_triplet(raw_caps, default_cap) if raw_caps else None,
        "stat_weights": _stat_triplet(raw_weights, 1.0) if raw_weights else None,
        "p_points": int(status.get("p_points") or 0),
        "drinks_count": int(status.get("drinks_count") or len(status.get("drinks") or ())),
        "max_drinks": int(status["max_drinks"]) if status.get("max_drinks") is not None else None,
        "deck_size": int(status.get("deck_size") or len(status.get("deck") or ()) or 14),
        "weeks_to_exam": max(0, int(status["weeks_to_exam"])) if status.get("weeks_to_exam") is not None else None,
        "next_is_oikomi": bool(status.get("next_is_oikomi")),
        "next_is_exam": bool(status.get("next_is_exam")),
        "rests_left": max(0, int(status["rests_left"])) if status.get("rests_left") is not None else None,
        # StatPlanner inputs (all optional; Rust defaults when absent).
        "growth_pct": _stat_triplet(status["growth_pct"], 0.0) if isinstance(status.get("growth_pct"), Mapping) else None,
        "sp_rate": _stat_triplet(status["sp_rate"], 0.0) if isinstance(status.get("sp_rate"), Mapping) else None,
        "lesson_limit_up": float(status["lesson_limit_up"]) if status.get("lesson_limit_up") is not None else None,
        "rival_mult_midterm": (
            float(status["rival_mult_midterm"]) if status.get("rival_mult_midterm") is not None else None
        ),
        "rival_mult_final": float(status["rival_mult_final"]) if status.get("rival_mult_final") is not None else None,
    }


def _week_option_payload(opt: Any) -> dict[str, Any]:
    if isinstance(opt, str):
        return {"raw_label": opt}
    if isinstance(opt, Mapping):
        raw_kind = str(opt.get("kind") or opt.get("type") or opt.get("label") or opt.get("name") or "")
        cost = opt.get("stamina_cost")
        gain = opt.get("gain", opt.get("expected_gain"))
        return {
            "kind": raw_kind,
            "stat": str(opt["stat"]) if opt.get("stat") is not None else None,
            "sp": bool(opt.get("sp")),
            "stamina_cost": int(cost) if cost is not None else None,
            "expected_gain": float(gain) if gain is not None else None,
        }
    raise TypeError(f"unsupported weekly option: {opt!r}")


def recommend_week_action(
    status: Mapping[str, Any],
    options: Sequence[Any],
    *,
    consult_threshold: int = DEFAULT_CONSULT_THRESHOLD,
    stamina_floor_ratio: float = DEFAULT_STAMINA_FLOOR_RATIO,
    oikomi_floor_ratio: float = DEFAULT_OIKOMI_FLOOR_RATIO,
) -> WeekRecommendation:
    """Principled weekly schedule heuristic for 定期公演『初』 backed by Rust `gk-produce`."""
    if not options:
        raise ValueError("options must be non-empty")
    rm = produce_master._rust_master()
    opts_list = list(options)
    res = _rust.load().produce_recommend_week(
        json.dumps(_week_status_payload(status, rm), ensure_ascii=False),
        json.dumps([_week_option_payload(o) for o in opts_list], ensure_ascii=False),
        master=rm,
        consult_threshold=int(consult_threshold),
        stamina_floor_ratio=float(stamina_floor_ratio),
        oikomi_floor_ratio=float(oikomi_floor_ratio),
    )
    ranked = tuple(
        WeekActionScore(
            option=opts_list[item["option_index"]],
            kind=item["kind"],
            stat=item["stat"],
            sp=bool(item["sp"]),
            score=float(item["score"]),
            reason=item["reason"],
        )
        for item in res["ranked"]
    )
    best = ranked[0]
    return WeekRecommendation(
        action=best.option,
        kind=best.kind,
        stat=best.stat,
        score=best.score,
        reason=best.reason,
        ranked=ranked,
    )


def challenge_triggers(
    items: Sequence[str],
    counts: Mapping[str, int] | None = None,
    *,
    event: str = "none",
    deck_len: int = 0,
) -> dict[str, Any]:
    """Challenge P-item trigger counts after one event, with the rival multiplier (Rust `ChallengeTriggers`).

    `event` is `card` (a card was acquired, `deck_len` the deck size after it), `school` (a 授業 week was
    taken) or `none`. The same code runs in the emulator, so the live pass line follows its rival boost.
    Returns the four counts, `rival_mult`, and (with a current binding) `has_exam_buff` and
    `exam_effects`, the cumulative exam-start rules for this loadout.
    """
    return dict(
        _rust.load().produce_challenge_triggers(
            [str(x) for x in items],
            {str(k): int(v) for k, v in (counts or {}).items()},
            event,
            int(deck_len),
        )
    )


def battle_utility_for_week(
    week: int,
    *,
    is_lesson: bool,
    stamina: int,
    max_stamina: int,
    rests_left: int = 2,
    fail_score: int = 0,
    total_weeks: int = LEGEND_TOTAL_WEEKS,
    midterm_week: int = LEGEND_MIDTERM_WEEK,
    clear_score: int | None = None,
    perfect_score: int | None = None,
    stats: Mapping[str, float] | Sequence[float] | None = None,
    growth_mult: Mapping[str, float] | Sequence[float] | None = None,
    stat_cap: int | None = None,
    lesson_stat: str | int | None = None,
    overflow_split: bool = True,
    rivals: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Week-aware battle terminal utility from Rust `gk_produce::battle_utility_for_week`.

    Returns the dict `gk_py.PyExam.set_battle_utility` accepts: `kind` (`lesson` / `midterm` /
    `final`), `fail_score`, `hp_weight`, `drink_weight`, `clear_bonus`, plus unified `lesson_eval`
    (for lessons) or multi-tier `segments` (for rival-parameterized exams).
    """
    def _triplet(v: Mapping[str, float] | Sequence[float] | None) -> list[float] | None:
        if v is None:
            return None
        if isinstance(v, Mapping):
            return [float(v.get(k, v.get(k.upper(), 0.0)) or 0.0) for k in TYPES]
        seq = [float(x) for x in v]
        return seq[:3] if len(seq) >= 3 else None

    stat_idx: int | None = None
    if isinstance(lesson_stat, int):
        stat_idx = max(0, min(2, lesson_stat))
    elif isinstance(lesson_stat, str):
        low = lesson_stat.strip().lower()
        if low in TYPES:
            stat_idx = TYPES.index(low)

    kwargs: dict[str, Any] = {
        "total_weeks": int(total_weeks),
        "midterm_week": int(midterm_week),
        "is_lesson": bool(is_lesson),
        "stamina": int(stamina),
        "max_stamina": int(max_stamina),
        "rests_left": int(rests_left),
        "fail_score": int(fail_score or 0),
    }
    if clear_score is not None:
        kwargs["clear_score"] = int(clear_score)
    if perfect_score is not None:
        kwargs["perfect_score"] = int(perfect_score)
    st_vec = _triplet(stats)
    if st_vec is not None:
        kwargs["stats"] = st_vec
    gr_vec = _triplet(growth_mult)
    if gr_vec is not None:
        kwargs["growth_mult"] = gr_vec
    if stat_cap is not None:
        kwargs["stat_cap"] = int(stat_cap)
    if stat_idx is not None:
        kwargs["lesson_stat"] = stat_idx
    if not overflow_split:
        kwargs["overflow_split"] = False
    if rivals:
        kwargs["rivals"] = list(rivals)

    return dict(_rust.load().produce_battle_utility_for_week(int(week), **kwargs))


def score_event_choice(
    text: str,
    state: Mapping[str, Any],
    *,
    tooltip: str | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score one produce event choice using Rust `gk-produce` (`ProduceMaster` + tooltip heuristics)."""
    rm = produce_master._rust_master(data)
    return _rust.load().produce_score_event_choice(
        str(text),
        tooltip=tooltip,
        state_json=json.dumps(dict(state), ensure_ascii=False),
        master=rm,
    )


def rank_event_choices(
    choices: Sequence[Mapping[str, Any] | str],
    state: Mapping[str, Any],
    *,
    data: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Rank produce event choices descending by Rust `gk-produce` score."""
    rm = produce_master._rust_master(data)
    payload = [
        {"text": c} if isinstance(c, str) else {"text": str(c.get("text") or ""), "tooltip": c.get("tooltip")}
        for c in choices
    ]
    return _rust.load().produce_rank_event_choices(
        json.dumps(payload, ensure_ascii=False),
        state_json=json.dumps(dict(state), ensure_ascii=False),
        master=rm,
    )


def shop_forecast(state_cfg: Mapping[str, Any], budget: int, actions: Sequence[Mapping[str, Any]], *,
                  deals: int = DEFAULT_DEALS, seed0: int = DEFAULT_SEED0, workers: int | None = None):
    """Conditional final values for the observed shelf. None means ordinary pricing still applies."""
    if budget <= 0 or not actions:
        return None
    mod, lib, spec_json, master = _stage_payload(state_cfg)
    if master is None or not hasattr(mod, "produce_shop_forecast"):
        return None
    model = _rust.resolve_policy_model(None, all_plans=True)
    raw = [{key: row[key] for key in ("kind", "target", "price")} for row in actions]
    return mod.produce_shop_forecast(lib, spec_json, int(budget), json.dumps(raw, ensure_ascii=False),
                                     master, deals=max(1, int(deals)), seed0=int(seed0),
                                     workers=_rust.rust_workers(workers), model=model)
