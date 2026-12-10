"""Fast Rust-backed produce decision evaluator for 定期公演『初』.

Pure exam-layer module (no imports from `agent/`, `gamehost/` or `gateway/`). Evaluates mid-produce
deck and P-drink choices against a target exam (中間試験 or 最終試験) via coupled-deal Rust rollouts
(`gk_py.rollout_deck` / `PyExam.playout`), plus a principled weekly schedule recommender:

    rank_card_picks(state_cfg, candidates, allow_skip=True, deals=32)
    rank_upgrades(state_cfg, upgradable, deals=32)
    rank_deletions(state_cfg, removable, deals=32)
    rank_drink_picks(state_cfg, candidates, max_slots=3, deals=32)
    recommend_week_action(status, options)

Coupled deals give every candidate the exact same card draw order (and same turn-type sequence) on
each seed, collapsing evaluation variance so 32 deals runs in ~20–40 ms in Rust and cleanly resolves
small marginal differences.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Sequence

from . import _rust, compiler, memsets, produce_master, rulelang, sim, stage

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
    """Derive normalised Vo/Da/Vi target weights (mean 1.0) for an idol from `produce_master`.

    Prefers the idol's final-exam criterion weights (`exam_spec("final", idol=...)`),
    falling back to `growth_rate_permil` and `stat_bias`. Returns `None` if masterdata
    is absent or the idol is unknown.
    """
    info = idol if isinstance(idol, produce_master.IdolPlanInfo) else produce_master.idol_plan(str(idol), data=data)
    if info is None:
        return None
    ex = produce_master.exam_spec(
        "final",
        audition_id=info.audition_difficulty_id or None,
        idol=info.id if not info.audition_difficulty_id else None,
        data=data,
    )
    if ex is not None and ex.weights:
        tot = sum(max(0.0, float(ex.weights.get(k, 0.0))) for k in TYPES)
        if tot > 0:
            return {k: round(3.0 * max(0.0, float(ex.weights.get(k, 0.0))) / tot, 4) for k in TYPES}
    gr = info.growth_rate_permil or {}
    if any(float(gr.get(k, 0)) > 0 for k in TYPES):
        raw = {k: 1.0 + max(0.0, float(gr.get(k, 0))) / 1000.0 for k in TYPES}
        mean = sum(raw.values()) / 3.0
        return {k: round(raw[k] / mean, 4) for k in TYPES}
    if len(info.stat_bias) == 3:
        scale = (1.25, 1.0, 0.75)
        return {info.stat_bias[i]: scale[i] for i in range(3)}
    return None


def _stat_mults_from_stats(stats: Mapping[str, Any]) -> dict[str, float]:
    """Fallback Vo/Da/Vi exam multipliers derived from raw produce stats when `mults` is omitted."""
    out: dict[str, float] = {}
    for k in TYPES:
        raw = stats.get(k, stats.get(k.upper(), 0))
        val = max(0.0, float(raw or 0.0))
        # Typical 初 exam scaling: ~1.0x at 0 stat, ~3.5–4.5x around 800–1100 stat.
        out[k] = round(max(1.0, 1.0 + val / 300.0), 4)
    return out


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
            if rec and rec.get("source_text"):
                out.append(list(rec["source_text"]))
            else:
                out.append([entry])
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


def _default_turns(mults: Mapping[str, float], turn_count: int) -> list[str]:
    """Build a deterministic balanced turn-type list ending with `[lo, mid, hi]` (as the game does)."""
    n = max(1, int(turn_count))
    order = sorted(TYPES, key=lambda k: (-float(mults.get(k, 1.0)), TYPES.index(k)))
    if n <= 3:
        return [order[2], order[1], order[0]][-n:]
    # Roughly 45% hi / 32% mid / 23% lo matching 定期公演『初』 exams.
    hi = max(1, round(n * 0.42))
    mid = max(1, round(n * 0.33))
    lo = max(1, n - hi - mid)
    while hi + mid + lo > n:
        hi = max(1, hi - 1)
    while hi + mid + lo < n:
        hi += 1
    body: list[str] = []
    rem = [hi - 1, mid - 1, lo - 1]
    while sum(rem) > 0:
        for idx, t in enumerate(order):
            if rem[idx] > 0:
                body.append(t)
                rem[idx] -= 1
    return body + [order[2], order[1], order[0]]


def normalize_state_cfg(state_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a produce/exam state config into a compiled stage config dict.

    Accepts either a full compiled stage config (`stage.py` / `memsets.py`) or a lightweight
    produce dict (`deck`, `mults` or `stats`, `stamina`, `turns` or `turn_count` / `type_counts`,
    optional `items`, `drinks`, `events`, `custom`, `extra_draw`, `plan`, `is_lesson`,
    `clear_score`, `perfect_score`).
    """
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
        if exam_spec_obj is not None and exam_spec_obj.curve:
            st_map = cfg["stats"]
            mults = exam_spec_obj.score_mults(
                float(st_map.get("vo", st_map.get("VO", 0)) or 0),
                float(st_map.get("da", st_map.get("DA", 0)) or 0),
                float(st_map.get("vi", st_map.get("VI", 0)) or 0),
            )
        else:
            mults = _stat_mults_from_stats(cfg["stats"])
    elif any(k in cfg for k in TYPES):
        if exam_spec_obj is not None and exam_spec_obj.curve:
            mults = exam_spec_obj.score_mults(
                float(cfg.get("vo", 0) or 0),
                float(cfg.get("da", 0) or 0),
                float(cfg.get("vi", 0) or 0),
            )
        else:
            mults = _stat_mults_from_stats(cfg)
    else:
        mults = {"vo": 1.0, "da": 1.0, "vi": 1.0}
    cfg["mults"] = mults

    turns = cfg.get("turns")
    type_counts = cfg.get("type_counts")
    if not turns and not type_counts:
        turn_count = int(cfg.get("turn_count") or (exam_spec_obj.turns if exam_spec_obj is not None else 12))
        cfg["turns"] = _default_turns(mults, turn_count)
    elif isinstance(turns, int):
        cfg["turns"] = _default_turns(mults, turns)

    cfg["events"] = dict(cfg.get("events") or {})
    cfg["items"] = _normalise_items(cfg.get("items"))
    cfg["custom"] = dict(cfg.get("custom") or {})

    raw_drinks = cfg.get("drinks") or []
    cfg["drinks"] = [str(d) for d in raw_drinks if d]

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


def _validate_cards(names: Sequence[str], custom: Mapping[str, Any] | None = None) -> None:
    db = rulelang.card_db()
    cust = custom or {}
    missing = [n for n in names if n not in db and n not in cust]
    if missing:
        raise ValueError("unknown card(s): " + ", ".join(dict.fromkeys(missing)))


def _validate_drinks(names: Sequence[str]) -> None:
    db = rulelang.drink_db()
    missing = [n for n in names if n not in db]
    if missing:
        raise ValueError("unknown P-drink(s): " + ", ".join(dict.fromkeys(missing)))


# ───────────────────────────── paired statistics ─────────────────────────────

def _paired_stats(scores: Sequence[float], base_scores: Sequence[float]) -> tuple[float, float, float, float]:
    """Return `(mean_score, delta_vs_base, win_rate_vs_base, se)` over paired deals."""
    n = min(len(scores), len(base_scores))
    if n == 0:
        return 0.0, 0.0, 0.5, 0.0
    mean_score = sum(scores[:n]) / n
    diffs = [scores[i] - base_scores[i] for i in range(n)]
    delta = sum(diffs) / n
    wins = sum(1 for d in diffs if d > 0)
    ties = sum(1 for d in diffs if d == 0)
    win_rate = (wins + 0.5 * ties) / n
    se = (statistics.stdev(diffs) / math.sqrt(n)) if n >= 2 else 0.0
    return mean_score, delta, win_rate, se


# ───────────────────────────── coupled rollout engines ─────────────────────────────

def _keyed_order(deck_names: Sequence[str], cards: Sequence[Any], seed: int) -> list[int]:
    """Deterministic card-identity deal ordering matching `gk_exam::KeyedRng`."""
    counts: dict[str, int] = {}
    keys: list[int] = []
    for name in deck_names:
        base = name[:-1] if name.endswith("+") else name
        c = counts.get(base, 0) + 1
        counts[base] = c
        h = hashlib.blake2b(f"{seed}:0:{base}:{c}".encode("utf-8"), digest_size=8).digest()
        keys.append(int.from_bytes(h, "little"))
    innate = [i for i, card in enumerate(cards) if card.start_in_hand]
    rest = [i for i, card in enumerate(cards) if not card.start_in_hand]
    rest.sort(key=lambda i: keys[i])
    innate.sort(key=lambda i: keys[i])
    return rest + innate


def _pre_begin_state(cfg: dict[str, Any], seed: int = 0) -> tuple[sim.State, int]:
    """Build a turn-0 `sim.State` (stage rules installed, before `begin()`), returning `(state, n_innate)`."""
    eff_cfg = memsets.seeded(cfg, seed) if cfg.get("type_counts") and not cfg.get("turns") else cfg
    cards, card_lib = stage._cards(eff_cfg)
    drinks = stage._drinks(eff_cfg)
    mults, types = stage._turns(eff_cfg)
    clear_score = int(eff_cfg["clear_score"]) if eff_cfg.get("clear_score") is not None else None
    perfect_score = int(eff_cfg["perfect_score"]) if eff_cfg.get("perfect_score") is not None else None
    is_lesson = eff_cfg.get("is_lesson")
    s0 = sim.new_state(
        cards, mults, int(eff_cfg["stamina"]), random.Random(0),
        lib=card_lib, start=False, max_stamina=int(eff_cfg["max_stamina"]),
        drinks=drinks, is_lesson=is_lesson, clear_score=clear_score, perfect_score=perfect_score,
    )
    events, items, _ = rulelang.stage_rules(eff_cfg)
    sim.add_stage(s0, events=events, items=items, turn_types=types,
                  extra_draw=int(eff_cfg.get("extra_draw") or 0), now=0)
    n_innate = sum(1 for c in cards if c.start_in_hand)
    return s0, n_innate


def _rollout_decks_fast(
    cfg: dict[str, Any],
    decks: list[list[str]],
    *,
    deals: int,
    seed0: int,
    workers: int,
    policy_path: str | Path | None = None,
) -> list[list[float]]:
    """Evaluate `decks` over `deals` coupled deals, returning per-deck score lists.

    Uses `gk_py.rollout_deck` (single Rust call, ~20 ms for 4 × 32 deals) when no drinks/lesson
    flags require snapshot state, otherwise evaluates coupled deals through Rust `PyExam.from_snapshot`
    + `playout`. Uses the auto-discovered distilled policy (`q_v2.npz`) across all 3 plans by default.
    """
    has_drinks = bool(cfg.get("drinks"))
    is_lesson = bool(cfg.get("is_lesson") or cfg.get("clear_score") is not None or cfg.get("perfect_score") is not None)
    if not has_drinks and not is_lesson:
        rows = memsets.rollout_decks(
            cfg, decks, n_deals=deals, seed0=seed0, coupled=True, workers=workers, policy_path=policy_path,
        )
        return [list(r["scores"]) for r in rows]

    model = _rust.resolve_policy_model(policy_path, all_plans=True)

    # Drinks or lesson flags present: clone pre-begin Rust PyExam templates directly (zero JSON round-trip).
    same_shape = all(len(d) == len(decks[0]) for d in decks) and not (cfg.get("type_counts") and not cfg.get("turns"))

    if same_shape:
        # Same deck length & fixed turns (e.g. upgrades with drinks): build 1 template per deck,
        # clone + shuffle_pile(seed) + begin + playout in Rust (~25 ms!).
        templates = []
        for deck in decks:
            c = {**cfg, "deck": deck}
            s0, n_innate = _pre_begin_state(c, seed0)
            s0.known = n_innate
            templates.append(_rust.state_to_exam(s0, 0))
        out: list[list[float]] = [[] for _ in decks]
        for k in range(deals):
            seed = seed0 + k
            for j, tmpl in enumerate(templates):
                ex = tmpl.clone_exam(seed)
                ex.shuffle_pile(seed)
                ex.set_known(0)
                ex.begin()
                sc, _ = ex.playout(seed=seed, model=model)
                out[j].append(float(sc))
        return out

    # General path (different deck sizes + drinks or lesson flags): keyed deck order per deal.
    out = [[] for _ in decks]
    prepared = []
    for deck in decks:
        c = {**cfg, "deck": deck}
        s0, _ = _pre_begin_state(c, seed0)
        prepared.append((c, s0, _rust.state_to_exam(s0, 0)))

    for k in range(deals):
        seed = seed0 + k
        for j, (c, s0, tmpl) in enumerate(prepared):
            if c.get("type_counts") and not c.get("turns"):
                s_turn, _ = _pre_begin_state(c, seed)
                s_turn.deck = _keyed_order(c["deck"], s_turn.cards, seed)
                ex = _rust.state_to_exam(s_turn, seed)
                ex.begin()
                sc, _ = ex.playout(seed=seed, model=model)
                out[j].append(float(sc))
            else:
                ex = tmpl.clone_exam(seed)
                ex.deck = _keyed_order(c["deck"], s0.cards, seed)
                ex.begin()
                sc, _ = ex.playout(seed=seed, model=model)
                out[j].append(float(sc))
    return out


def _rollout_drinks_fast(
    cfg: dict[str, Any],
    drink_lists: list[tuple[str, ...]],
    *,
    deals: int,
    seed0: int,
    policy_path: str | Path | None = None,
) -> list[list[float]]:
    """Evaluate `drink_lists` on a shared deck over `deals` coupled deals.

    Fast path: builds one pre-begin `PyExam` template per distinct drink configuration and runs
    `clone_exam(seed) -> shuffle_pile(seed) -> set_known(0) -> begin() -> playout(seed)` in Rust.
    All drink options share the exact same deck, so every deal `seed` produces an identical opening
    hand and deck order across all drink options (~25 ms for 5 options × 32 deals).
    """
    lib = _rust.library()
    model = _rust.resolve_policy_model(policy_path, all_plans=True)
    fixed_turns = not (cfg.get("type_counts") and not cfg.get("turns"))

    if fixed_turns:
        s0, n_innate = _pre_begin_state({**cfg, "drinks": []}, seed0)
        s0.known = n_innate
        base_exam = _rust.state_to_exam(s0, 0)
        templates = []
        for drinks in drink_lists:
            t = base_exam.clone_exam(0)
            t.set_drinks_by_name(lib, list(drinks))
            templates.append(t)
        out: list[list[float]] = [[] for _ in drink_lists]
        for k in range(deals):
            seed = seed0 + k
            for j, tmpl in enumerate(templates):
                ex = tmpl.clone_exam(seed)
                ex.shuffle_pile(seed)
                ex.set_known(0)
                ex.begin()
                sc, _ = ex.playout(seed=seed, model=model)
                out[j].append(float(sc))
        return out

    # Dynamic `type_counts` per seed: keyed deck order per deal in Rust.
    out = [[] for _ in drink_lists]
    for k in range(deals):
        seed = seed0 + k
        s0, _ = _pre_begin_state({**cfg, "drinks": []}, seed)
        s0.deck = _keyed_order(cfg["deck"], s0.cards, seed)
        base_exam = _rust.state_to_exam(s0, seed)
        for j, drinks in enumerate(drink_lists):
            ex = base_exam.clone_exam(seed)
            ex.set_drinks_by_name(lib, list(drinks))
            ex.begin()
            sc, _ = ex.playout(seed=seed, model=model)
            out[j].append(float(sc))
    return out


# ───────────────────────────── deck-level pick rankers ─────────────────────────────

def _add_card_to_deck(deck: Sequence[str], card_name: str, db: Mapping[str, dict]) -> list[str]:
    """Return deck after adding `card_name`, respecting `重複不可` (`unique`) rules."""
    out = list(deck)
    entry = db.get(card_name, {})
    if "unique" in (entry.get("flags") or []):
        base = card_name[:-1] if card_name.endswith("+") else card_name
        upgraded = bool(entry.get("upgraded") or card_name.endswith("+"))
        for i, existing in enumerate(out):
            ebase = existing[:-1] if existing.endswith("+") else existing
            if ebase == base:
                e_up = bool(db.get(existing, {}).get("upgraded") or existing.endswith("+"))
                if upgraded and not e_up:
                    out[i] = card_name
                return out
    out.append(card_name)
    return out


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
    """Rank adding each candidate skill card vs skipping (`None`) via coupled-deal rollouts.

    Returns a list of `PickEval(candidate, mean_score, delta_vs_base, win_rate_vs_base, se)`
    sorted descending by `delta_vs_base` (then `mean_score`, `win_rate_vs_base`).
    """
    cfg = normalize_state_cfg(state_cfg)
    base_deck = list(cfg["deck"])
    cands = list(dict.fromkeys(str(c) for c in candidates if c))
    _validate_cards(base_deck + cands, cfg.get("custom"))
    if not cands and not allow_skip:
        return []

    db = rulelang.card_db()
    decks = [base_deck] + [_add_card_to_deck(base_deck, c, db) for c in cands]
    eff_workers = _rust.rust_workers(workers)
    all_scores = _rollout_decks_fast(
        cfg, decks, deals=max(1, int(deals)), seed0=int(seed0), workers=eff_workers, policy_path=policy_path,
    )
    base_scores = all_scores[0]
    base_mean = sum(base_scores) / len(base_scores) if base_scores else 0.0

    ranked: list[PickEval] = []
    if allow_skip:
        ranked.append(PickEval(None, base_mean, 0.0, 0.5, 0.0))
    for c, sc in zip(cands, all_scores[1:]):
        mean_sc, delta, wr, se = _paired_stats(sc, base_scores)
        ranked.append(PickEval(c, mean_sc, delta, wr, se))

    ranked.sort(key=lambda r: (r.delta_vs_base, r.mean_score, r.win_rate_vs_base), reverse=True)
    return ranked


def rank_upgrades(
    state_cfg: Mapping[str, Any],
    upgradable: Sequence[str] | None = None,
    *,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    workers: int | None = None,
    policy_path: str | Path | None = None,
) -> list[PickEval]:
    """Rank upgrading each un-upgraded card (`name -> name+`) in the deck via coupled-deal rollouts.

    If `upgradable` is omitted, automatically discovers every distinct un-upgraded card in
    `state_cfg["deck"]` whose `f"{name}+"` form exists in the card rule DB. Each returned
    `PickEval.candidate` is the un-upgraded card name to select for upgrade.
    """
    cfg = normalize_state_cfg(state_cfg)
    base_deck = list(cfg["deck"])
    db = rulelang.card_db()
    _validate_cards(base_deck, cfg.get("custom"))

    if upgradable is None:
        targets = list(dict.fromkeys(
            c for c in base_deck if not c.endswith("+") and f"{c}+" in db
        ))
    else:
        targets = list(dict.fromkeys(str(c) for c in upgradable if c))

    valid_targets: list[str] = []
    upgraded_decks: list[list[str]] = []
    for name in targets:
        base_name = name[:-1] if name.endswith("+") else name
        up_name = f"{base_name}+"
        if up_name not in db and up_name not in (cfg.get("custom") or {}):
            if upgradable is not None:
                raise ValueError(f"upgraded card not in rule DB: `{up_name}`")
            continue
        try:
            idx = base_deck.index(base_name)
        except ValueError as exc:
            if upgradable is not None:
                raise ValueError(f"card `{base_name}` is not in the current deck") from exc
            continue
        new_deck = list(base_deck)
        new_deck[idx] = up_name
        valid_targets.append(base_name)
        upgraded_decks.append(new_deck)

    if not valid_targets:
        return []

    decks = [base_deck] + upgraded_decks
    eff_workers = _rust.rust_workers(workers)
    all_scores = _rollout_decks_fast(
        cfg, decks, deals=max(1, int(deals)), seed0=int(seed0), workers=eff_workers, policy_path=policy_path,
    )
    base_scores = all_scores[0]

    ranked: list[PickEval] = []
    for name, sc in zip(valid_targets, all_scores[1:]):
        mean_sc, delta, wr, se = _paired_stats(sc, base_scores)
        ranked.append(PickEval(name, mean_sc, delta, wr, se))

    ranked.sort(key=lambda r: (r.delta_vs_base, r.mean_score, r.win_rate_vs_base), reverse=True)
    return ranked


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
    """Rank removing one copy of each card (`removable`) vs keeping the deck unchanged (`None`).

    If `removable` is omitted, considers every distinct card in `state_cfg["deck"]`.
    """
    cfg = normalize_state_cfg(state_cfg)
    base_deck = list(cfg["deck"])
    _validate_cards(base_deck, cfg.get("custom"))
    if len(base_deck) <= 1:
        if not allow_skip:
            return []
        all_scores = _rollout_decks_fast(cfg, [base_deck], deals=max(1, int(deals)),
                                         seed0=int(seed0), workers=_rust.rust_workers(workers),
                                         policy_path=policy_path)
        base_mean = sum(all_scores[0]) / len(all_scores[0]) if all_scores[0] else 0.0
        return [PickEval(None, base_mean, 0.0, 0.5, 0.0)]

    targets = list(dict.fromkeys(base_deck if removable is None else (str(c) for c in removable if c)))
    valid_targets: list[str] = []
    reduced_decks: list[list[str]] = []
    for name in targets:
        try:
            idx = base_deck.index(name)
        except ValueError as exc:
            if removable is not None:
                raise ValueError(f"card `{name}` is not in the current deck") from exc
            continue
        new_deck = base_deck[:idx] + base_deck[idx + 1:]
        valid_targets.append(name)
        reduced_decks.append(new_deck)

    decks = [base_deck] + reduced_decks
    eff_workers = _rust.rust_workers(workers)
    all_scores = _rollout_decks_fast(
        cfg, decks, deals=max(1, int(deals)), seed0=int(seed0), workers=eff_workers, policy_path=policy_path,
    )
    base_scores = all_scores[0]
    base_mean = sum(base_scores) / len(base_scores) if base_scores else 0.0

    ranked: list[PickEval] = []
    if allow_skip:
        ranked.append(PickEval(None, base_mean, 0.0, 0.5, 0.0))
    for name, sc in zip(valid_targets, all_scores[1:]):
        mean_sc, delta, wr, se = _paired_stats(sc, base_scores)
        ranked.append(PickEval(name, mean_sc, delta, wr, se))

    ranked.sort(key=lambda r: (r.delta_vs_base, r.mean_score, r.win_rate_vs_base), reverse=True)
    return ranked


def rank_drink_picks(
    state_cfg: Mapping[str, Any],
    candidates: Sequence[str],
    *,
    max_slots: int = DEFAULT_MAX_DRINK_SLOTS,
    allow_skip: bool = True,
    deals: int = DEFAULT_DEALS,
    seed0: int = DEFAULT_SEED0,
    policy_path: str | Path | None = None,
) -> list[DrinkPickEval]:
    """Rank taking each P-drink candidate (into an empty slot, or replacing each slot if full) vs skipping.

    Evaluates every candidate loadout with coupled-deal Rust exam playouts (`PyExam.from_snapshot`
    + `playout`), using identical card draws across all drink options on each deal.
    """
    cfg = normalize_state_cfg(state_cfg)
    _validate_cards(cfg["deck"], cfg.get("custom"))
    current = tuple(cfg.get("drinks") or ())
    cands = list(dict.fromkeys(str(d) for d in candidates if d))
    _validate_drinks(list(current) + cands)

    cap = max(1, int(max_slots))
    # Build (candidate, replace_slot, replaced, resulting_drinks) options, deduplicating identical loadouts.
    options: list[tuple[str | None, int | None, str | None, tuple[str, ...]]] = [
        (None, None, None, current),
    ]
    seen_multisets: set[tuple[str, ...]] = {tuple(sorted(current))}

    for cand in cands:
        if len(current) < cap:
            nxt = current + (cand,)
            options.append((cand, None, None, nxt))
        else:
            # Slots full: evaluate replacing each distinct existing slot.
            seen_replaced: set[str] = set()
            for slot_idx, old in enumerate(current):
                if old == cand or old in seen_replaced:
                    continue
                seen_replaced.add(old)
                nxt = tuple(cand if i == slot_idx else d for i, d in enumerate(current))
                key = tuple(sorted(nxt))
                if key in seen_multisets:
                    continue
                seen_multisets.add(key)
                options.append((cand, slot_idx, old, nxt))

    drink_lists = [opt[3] for opt in options]
    all_scores = _rollout_drinks_fast(
        cfg, drink_lists, deals=max(1, int(deals)), seed0=int(seed0), policy_path=policy_path,
    )
    base_scores = all_scores[0]
    base_mean = sum(base_scores) / len(base_scores) if base_scores else 0.0

    ranked: list[DrinkPickEval] = []
    if allow_skip:
        ranked.append(DrinkPickEval(None, base_mean, 0.0, 0.5, 0.0, None, None, current))

    for (cand, slot_idx, old, nxt), sc in zip(options[1:], all_scores[1:]):
        mean_sc, delta, wr, se = _paired_stats(sc, base_scores)
        ranked.append(DrinkPickEval(cand, mean_sc, delta, wr, se, slot_idx, old, nxt))

    ranked.sort(key=lambda r: (r.delta_vs_base, r.mean_score, r.win_rate_vs_base), reverse=True)
    return ranked


# ───────────────────────────── weekly schedule heuristic ─────────────────────────────

_STAT_ALIASES = {
    "vo": "vo", "vocal": "vo", "ボーカル": "vo", "ボーカルレッスン": "vo", "voレッスン": "vo",
    "da": "da", "dance": "da", "ダンス": "da", "ダンスレッスン": "da", "daレッスン": "da",
    "vi": "vi", "visual": "vi", "ビジュアル": "vi", "ビジュアルレッスン": "vi", "viレッスン": "vi",
}


def _parse_week_option(opt: Any) -> tuple[str, str | None, bool, int | None, float | None]:
    """Normalise a weekly schedule option into `(kind, stat, sp, stamina_cost, expected_gain)`."""
    if isinstance(opt, str):
        raw = opt.strip()
        low = raw.lower()
        sp = "sp" in low or "ＳＰ" in raw
        stat = None
        for alias, canonical in _STAT_ALIASES.items():
            if alias in low or alias in raw:
                stat = canonical
                break
        if "休む" in raw or low == "rest":
            return "rest", None, False, 0, None
        if "相談" in raw or low in ("consult", "shop"):
            return "consult", None, False, 0, None
        if "活動支給" in raw or low == "allowance":
            return "allowance", None, False, 0, None
        if "おでかけ" in raw or low == "outing":
            return "outing", None, False, 0, None
        if "追い込み" in raw or "おいこみ" in raw or low.startswith("oikomi"):
            return "oikomi", stat, False, 0, None
        if "授業" in raw or low == "class":
            return "class", stat, False, 4, None
        if stat is not None or "レッスン" in raw or "lesson" in low:
            return "lesson", stat, sp, (8 if sp else 7), None
        return low, stat, sp, None, None

    if isinstance(opt, Mapping):
        raw_kind = str(opt.get("kind") or opt.get("type") or opt.get("label") or opt.get("name") or "").strip()
        low = raw_kind.lower()
        sp = bool(opt.get("sp")) or ("sp" in low) or ("ＳＰ" in raw_kind)
        raw_stat = opt.get("stat")
        stat = None
        if raw_stat is not None:
            stat = _STAT_ALIASES.get(str(raw_stat).strip().lower(), _STAT_ALIASES.get(str(raw_stat).strip()))
        if stat is None:
            for alias, canonical in _STAT_ALIASES.items():
                if alias in low or alias in raw_kind:
                    stat = canonical
                    break

        if low in ("rest", "休む") or "休む" in raw_kind:
            kind = "rest"
        elif low in ("consult", "shop", "相談") or "相談" in raw_kind:
            kind = "consult"
        elif low in ("allowance", "活動支給") or "活動支給" in raw_kind:
            kind = "allowance"
        elif low in ("outing", "おでかけ") or "おでかけ" in raw_kind:
            kind = "outing"
        elif low in ("oikomi", "追い込み", "追い込みレッスン", "おいこみ") or "追い込み" in raw_kind or "おいこみ" in raw_kind:
            kind = "oikomi"
        elif low in ("class", "授業") or "授業" in raw_kind:
            kind = "class"
        elif low in ("lesson", "sp_lesson", "レッスン", "spレッスン") or "レッスン" in raw_kind or stat is not None:
            kind = "lesson"
        else:
            kind = low or "unknown"

        cost = opt.get("stamina_cost")
        stamina_cost = int(cost) if cost is not None else (
            0 if kind in ("rest", "consult", "allowance", "outing")
            else 4 if kind == "class"
            else 8 if (kind == "lesson" and sp)
            else 7 if kind == "lesson"
            else None
        )
        gain = opt.get("gain", opt.get("expected_gain"))
        expected_gain = float(gain) if gain is not None else None
        return kind, stat, sp, stamina_cost, expected_gain

    raise TypeError(f"unsupported weekly option: {opt!r}")


def _stat_marginal_value(
    stat: str,
    stats: Mapping[str, float],
    caps: Mapping[str, float],
    weights: Mapping[str, float],
    expected_gain: float,
) -> tuple[float, float, float]:
    """Return `(value, effective_gain, headroom)` accounting for cap waste, weights, and stat balance."""
    cur = max(0.0, float(stats.get(stat, 0.0)))
    cap = max(1.0, float(caps.get(stat, 1500.0)))
    headroom = max(0.0, cap - cur)
    if headroom <= 0:
        return 0.0, 0.0, 0.0

    # Reserve a small buffer near the cap because final/midterm exam rewards also grant stats.
    eff_gain = min(expected_gain, headroom)
    fill_ratio = cur / cap
    cap_factor = 1.0 if fill_ratio < 0.80 else max(0.20, 1.0 - (fill_ratio - 0.80) * 3.2)

    w = max(0.1, float(weights.get(stat, 1.0)))
    # Mild balance bonus for under-developed stats that still carry decent weight.
    avg_stat = sum(float(stats.get(k, 0.0)) for k in TYPES) / 3.0
    deficit = max(-0.20, min(0.25, (avg_stat - cur) / max(300.0, avg_stat + 100.0)))
    balance_factor = 1.0 + 0.45 * deficit

    return eff_gain * w * cap_factor * balance_factor, eff_gain, headroom


def recommend_week_action(
    status: Mapping[str, Any],
    options: Sequence[Any],
    *,
    consult_threshold: int = DEFAULT_CONSULT_THRESHOLD,
    stamina_floor_ratio: float = DEFAULT_STAMINA_FLOOR_RATIO,
    oikomi_floor_ratio: float = DEFAULT_OIKOMI_FLOOR_RATIO,
) -> WeekRecommendation:
    """Principled weekly schedule heuristic for 定期公演『初』.

    Balances:
    - Stamina safety floor (`休む` when stamina < floor or before 追い込みレッスン).
    - SP lesson priority (when stamina is safe and stat is not capped).
    - Vo/Da/Vi stat-cap headroom, growth weights, and cross-stat balance.
    - 追い込みレッスン prep (entering 追い込み with healthy stamina; picking best stat during 追い込み).
    - 相談 priority when `p_points >= consult_threshold` (stronger near exams / low drinks / bloated deck).
    """
    if not options:
        raise ValueError("options must be non-empty")

    week = int(status.get("week") or 1)
    master_data = produce_master.load_hajime_legend()
    diff = str(status.get("difficulty") or "").strip().lower()
    explicit_total = status.get("total_weeks")
    is_legend = (
        diff == "legend"
        or (explicit_total is not None and int(explicit_total) >= LEGEND_TOTAL_WEEKS)
        or (explicit_total is None and status.get("stat_caps") is None and master_data is not None)
    )
    scenario = (master_data or {}).get("scenario") or {}
    if is_legend:
        total_weeks = int(explicit_total or scenario.get("total_weeks", LEGEND_TOTAL_WEEKS))
        midterm_week = int(status.get("midterm_week") or scenario.get("midterm_week", LEGEND_MIDTERM_WEEK))
        default_cap = float(scenario.get("stat_cap", LEGEND_STAT_CAP))
    else:
        total_weeks = int(explicit_total or DEFAULT_TOTAL_WEEKS)
        midterm_week = int(status.get("midterm_week") or DEFAULT_MIDTERM_WEEK)
        default_cap = None

    stamina = int(status.get("stamina") if status.get("stamina") is not None else 30)
    max_stamina = max(1, int(status.get("max_stamina") or max(stamina, 40)))
    stamina_ratio = stamina / max_stamina

    raw_stats = status.get("stats") if isinstance(status.get("stats"), Mapping) else status
    stats = {k: float(raw_stats.get(k, raw_stats.get(k.upper(), 0)) or 0.0) for k in TYPES}

    raw_caps = status.get("stat_caps") if isinstance(status.get("stat_caps"), Mapping) else {}
    caps = {
        k: float(raw_caps.get(k, default_cap if default_cap is not None else DEFAULT_STAT_CAPS[k]))
        for k in TYPES
    }

    raw_weights = status.get("stat_weights") if isinstance(status.get("stat_weights"), Mapping) else {}
    if not raw_weights and status.get("idol"):
        raw_weights = idol_stat_weights(str(status["idol"]), data=master_data) or {}
    weights = {k: float(raw_weights.get(k, 1.0)) for k in TYPES}

    p_points = int(status.get("p_points") or 0)
    drinks_count = int(status.get("drinks_count") or len(status.get("drinks") or ()))
    max_drinks = max(1, int(status.get("max_drinks") or DEFAULT_MAX_DRINK_SLOTS))
    deck_size = int(status.get("deck_size") or len(status.get("deck") or ()) or 14)

    weeks_to_exam = status.get("weeks_to_exam")
    if weeks_to_exam is None:
        if week < midterm_week:
            weeks_to_exam = midterm_week - week
        else:
            weeks_to_exam = max(0, total_weeks - week)
    else:
        weeks_to_exam = max(0, int(weeks_to_exam))

    next_sched = produce_master.week_schedule(week + 1, data=master_data) if (is_legend and master_data) else None
    next_is_oikomi = bool(status.get("next_is_oikomi"))
    next_is_exam = (
        bool(status.get("next_is_exam"))
        or (next_sched is not None and next_sched.get("exam_kind") is not None)
        or (weeks_to_exam == 1 and not next_is_oikomi)
    )

    stamina_floor = max(
        int(status.get("stamina_floor") or 0),
        max(10, int(round(max_stamina * stamina_floor_ratio))),
    )
    oikomi_floor = max(
        stamina_floor + 6,
        int(round(max_stamina * oikomi_floor_ratio)),
    )
    need_oikomi_prep = next_is_oikomi and stamina < oikomi_floor
    low_stamina = stamina < stamina_floor

    scored: list[WeekActionScore] = []
    for opt in options:
        kind, stat, sp, cost, gain = _parse_week_option(opt)
        eff_cost = 0 if cost is None else cost
        reasons: list[str] = []

        if kind == "oikomi":
            s_key = stat or max(TYPES, key=lambda k: weights[k])
            exp_gain = gain if gain is not None else 180.0
            val, eff_g, head = _stat_marginal_value(s_key, stats, caps, weights, exp_gain)
            score = 220.0 + val
            reasons.append(f"追い込み {s_key.upper()} (+{eff_g:.0f}, cap left {head:.0f})")

        elif kind == "rest":
            if low_stamina and not next_is_exam:
                deficit = stamina_floor - stamina
                score = 260.0 + 5.0 * deficit
                reasons.append(f"stamina {stamina}/{max_stamina} below floor {stamina_floor}")
            elif need_oikomi_prep:
                deficit = oikomi_floor - stamina
                score = 235.0 + 3.5 * deficit
                reasons.append(f"prep stamina {stamina}/{max_stamina} for next-week 追い込み (target {oikomi_floor})")
            elif next_is_exam:
                # Exam starts with refreshed stamina; resting right before exam wastes a week.
                score = 15.0
                reasons.append("exam next week; rest wastes stats/prep")
            elif stamina_ratio >= 0.75:
                score = 10.0
                reasons.append(f"stamina already high ({stamina}/{max_stamina})")
            else:
                score = 65.0 + (0.75 - stamina_ratio) * 90.0
                reasons.append(f"moderate recovery ({stamina}/{max_stamina})")

        elif kind == "lesson":
            s_key = stat or max(TYPES, key=lambda k: weights[k])
            lspec = (
                produce_master.lesson_spec(week, sp=sp, data=master_data)
                if (is_legend and master_data)
                else None
            )
            if lspec is not None and cost is None and lspec.stamina_cost > 0:
                eff_cost = lspec.stamina_cost
            exp_gain = (
                gain
                if gain is not None
                else (float(lspec.stat_gain_perfect) if lspec is not None else (110.0 if sp else 60.0))
            )
            val, eff_g, head = _stat_marginal_value(s_key, stats, caps, weights, exp_gain)
            score = (135.0 if sp else 75.0) + val
            if sp:
                reasons.append(f"SP {s_key.upper()} (+{eff_g:.0f})")
            else:
                reasons.append(f"lesson {s_key.upper()} (+{eff_g:.0f})")

            if head <= 0:
                score -= 120.0
                reasons.append(f"at stat cap ({int(caps[s_key])})")
            elif eff_g < exp_gain * 0.5:
                score -= 75.0
                reasons.append(f"near cap ({head:.0f} left)")

            after_hp = stamina - eff_cost
            if eff_cost > stamina:
                score -= 220.0
                reasons.append(f"insufficient stamina ({stamina} < {eff_cost})")
            elif low_stamina and not next_is_exam:
                score -= 140.0
                reasons.append(f"below stamina floor ({stamina} < {stamina_floor})")
            elif next_is_oikomi and after_hp < oikomi_floor:
                score -= 125.0
                reasons.append(f"would drop stamina to {after_hp} before 追い込み")
            elif not next_is_exam and after_hp < max(4, stamina_floor - 4):
                score -= 45.0
                reasons.append(f"low post-lesson stamina ({after_hp})")

        elif kind == "consult":
            if p_points >= consult_threshold:
                bonus = min(80.0, (p_points - consult_threshold) * 0.45)
                if weeks_to_exam <= 2:
                    bonus += 35.0
                    reasons.append("pre-exam shop value")
                if drinks_count < max_drinks:
                    bonus += 20.0
                    reasons.append(f"drink slot open ({drinks_count}/{max_drinks})")
                if deck_size >= 18:
                    bonus += 15.0
                    reasons.append("deck deletion/upgrade value")
                score = 155.0 + bonus
                reasons.insert(0, f"Pポイント {p_points} >= {consult_threshold}")
            elif p_points >= consult_threshold * 0.65:
                score = 75.0
                reasons.append(f"modest Pポイント ({p_points})")
            else:
                score = 20.0
                reasons.append(f"low Pポイント ({p_points} < {consult_threshold})")

            if low_stamina and not next_is_exam:
                # Free stamina-wise, so beats lessons if rest isn't offered, but still below rest.
                score += 10.0

        elif kind == "allowance":
            score = 85.0
            if p_points < consult_threshold:
                score += 35.0
                reasons.append(f"stock Pポイント ({p_points})")
            if drinks_count < max_drinks:
                score += 20.0
                reasons.append("free P-drink chance")
            if need_oikomi_prep or low_stamina:
                score += 25.0
                reasons.append("0 stamina cost")
            if not reasons:
                reasons.append("steady Pポイント/item gain")

        elif kind == "class":
            s_key = stat or max(TYPES, key=lambda k: weights[k])
            exp_gain = gain if gain is not None else 55.0
            val, eff_g, _ = _stat_marginal_value(s_key, stats, caps, weights, exp_gain)
            score = 80.0 + val
            reasons.append(f"授業 {s_key.upper()} (+{eff_g:.0f})")
            if eff_cost > stamina:
                score -= 180.0
                reasons.append("insufficient stamina")
            elif low_stamina and not next_is_exam:
                score -= 90.0
                reasons.append("below stamina floor")
            elif next_is_oikomi and (stamina - eff_cost) < oikomi_floor:
                score -= 80.0
                reasons.append("hurts 追い込み stamina")

        elif kind == "outing":
            score = 70.0
            if low_stamina or need_oikomi_prep:
                score += 45.0
                reasons.append("low-risk recovery / event")
            if deck_size >= 18:
                score += 15.0
                reasons.append("possible card removal/upgrade")
            if not reasons:
                reasons.append("event utility")

        else:
            score = 40.0
            reasons.append(f"fallback option ({kind})")

        scored.append(WeekActionScore(
            option=opt,
            kind=kind,
            stat=stat,
            sp=sp,
            score=round(score, 2),
            reason="; ".join(reasons),
        ))

    scored.sort(key=lambda x: x.score, reverse=True)
    best = scored[0]
    return WeekRecommendation(
        action=best.option,
        kind=best.kind,
        stat=best.stat,
        score=best.score,
        reason=best.reason,
        ranked=tuple(scored),
    )
