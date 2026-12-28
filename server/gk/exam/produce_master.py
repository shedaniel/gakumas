"""Thin Python facade over Rust `gk-produce` (`gk_py.PyProduceMaster`) for 定期公演『初』 レジェンド masterdata.

Reads `$GK_DATA/master/produce_hajime_legend.json` compiled by `tools/exam/masterdata.py`
from pinned `gakumasu-diff` YAML tables. When the extract is absent, `load_hajime_legend()`
returns `None` and every helper returns `None` / `[]` gracefully so tests and offline runs
never break.

Public API:
    load_hajime_legend(path=None)                  → raw JSON dict (cached by mtime), or None
    stale(data)                                    → mismatch reason vs master_pin.json, or None
    week_schedule(week, data=None)                 → week 1..18 schedule entry
    lesson_spec(week, sp=False, family=None, ...)  → LessonSpec for レジェンドレッスン
    exam_spec(kind="final", idol=None, ...)        → ExamSpec for 中間試験 / 最終試験
    consult_cost(action, count=0, rarity=None)     → P-point cost for 相談 actions
    event_choice_effects(text, kind=None, ...)     → ranked EventChoiceEffect matches
    idol_plan(name, data=None)                     → IdolPlanInfo (plan, bias, signatures, audition link)
    recommend_challenge_p_items(idol, ...)         → recommended 3 SSR チャレンジPアイテム names
    rank_for_score(score, data=None)               → evaluation rank ("F" .. "SSSS")
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import _rust, master

SPECIALTY_TO_FAMILY: dict[str, str] = {
    "集中": "lesson_buff",
    "好調": "parameter_buff",
    "好印象": "review",
    "やる気": "card_play_aggressive",
    "強気": "concentration",
    "全力": "full_power",
}


@dataclass(frozen=True)
class LessonSpec:
    """Parameters for one 定期公演『初』 レジェンド lesson."""
    week: int | None
    tier: int
    name: str
    kind: str  # "normal" | "sp"
    turns: int
    clear_score: int
    perfect_score: int
    stamina_cost: int
    stat_gain_clear: int
    stat_gain_perfect: int
    overflow_split: str
    p_point_gain: int
    gimmicks: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ExamSpec:
    """Parameters for a 定期公演『初』 レジェンド midterm or final exam."""
    kind: str  # "midterm" | "final"
    week: int
    turns: int
    rank_threshold: int
    parameter_baseline: int
    base_score: int
    criteria: dict[str, int]
    weights: dict[str, float]
    curve: tuple[tuple[int, int, int, int], ...]
    rivals: tuple[dict[str, int], ...]
    gimmicks: tuple[dict[str, Any], ...]
    battle_config_id: str
    audition_difficulty_id: str | None = None

    def target_score(self, place: int = 1) -> int | None:
        """Minimum score guaranteed to beat the rival at `place` (1-indexed), or None."""
        for r in self.rivals:
            if r.get("place") == place:
                return int(r["max"]) + 1
        return None

    def score_mults(self, vo: float, da: float, vi: float) -> dict[str, float]:
        """The Vo/Da/Vi exam multipliers the game shows (gk-produce `exam_score_mults`: curve, criteria shortfall, scale)."""
        if not self.curve:
            return {"vo": 1.0, "da": 1.0, "vi": 1.0}
        crit = [int(self.criteria.get(k, 0)) for k in ("vo", "da", "vi")]
        return _rust.load().PyProduceMaster.interp_score_mults(
            [list(pt) for pt in self.curve], float(vo), float(da), float(vi), crit,
        )


@dataclass(frozen=True)
class EventChoiceEffect:
    """One matched produce event choice (お出かけ / 授業) with structured effects."""
    id: str
    kind: str
    phase: str | None
    plan: str
    stat: str | None
    action: str | None
    p_point_cost: int
    stamina_cost: int
    always_successful: bool
    success_rate: float
    text: str
    lines: tuple[str, ...]
    effects: tuple[dict[str, Any], ...]
    score: float


@dataclass(frozen=True)
class IdolPlanInfo:
    """Static metadata for an idol card (plan, specialty, stat bias, signatures, audition link)."""
    id: str
    character_id: str
    character_name: str
    card_name: str
    full_name: str
    rarity: str
    plan: str
    specialty: str
    family: str
    base_stats: dict[str, int]
    growth_rate_permil: dict[str, int]
    stat_bias: tuple[str, ...]
    stamina: int
    signature_card_id: str
    signature_card_name: str
    signature_item_id: str
    signature_item_name: str
    signature_item_upgraded_id: str
    signature_item_upgraded_name: str
    audition_difficulty_id: str


@lru_cache(maxsize=4)
def _load_cached(path: str, mtime: float) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@lru_cache(maxsize=4)
def _load_rust_cached(path: str, mtime: float) -> Any:
    return _rust.load().PyProduceMaster.from_file(path)


def load_hajime_legend(path: str | Path | None = None) -> dict[str, Any] | None:
    """Load `$GK_DATA/master/produce_hajime_legend.json` (cached by mtime), or None if absent."""
    p = Path(path) if path is not None else master.master_dir() / "produce_hajime_legend.json"
    if not p.is_file():
        return None
    return _load_cached(str(p), p.stat().st_mtime)


def stale(data: dict[str, Any] | None) -> str | None:
    """Return a warning message when `data` does not match `master_pin.json`, else None."""
    return master.stale(data)


def _rust_master(data: dict[str, Any] | None = None) -> Any | None:
    """Return a Rust `PyProduceMaster` handle for `data` or the default disk extract, else None."""
    if data is None:
        p = master.master_dir() / "produce_hajime_legend.json"
        if not p.is_file():
            return None
        return _load_rust_cached(str(p), p.stat().st_mtime)
    if not data:
        return None
    return _rust.load().PyProduceMaster.from_json(json.dumps(data, ensure_ascii=False))


def week_schedule(week: int, *, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the schedule entry for `week` (1..18), or None if out of range / data absent."""
    rm = _rust_master(data)
    if rm is None or int(week) < 0:
        return None
    return rm.week_schedule(int(week))


@lru_cache(maxsize=4)
def _rest_trigger_support_keys(path: str, mtime: float) -> frozenset[str]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = raw.get("supports", raw) if isinstance(raw, dict) else raw
    if isinstance(rows, dict):
        rows = rows.values()
    keys: set[str] = set()
    for sc in rows or ():
        if not isinstance(sc, dict):
            continue
        has_rest = False
        for sk in sc.get("skills") or ():
            if not isinstance(sk, dict):
                continue
            trig = str(sk.get("trigger") or "")
            if trig in ("start_refresh", "p_trigger-start_refresh") or any(
                "休む選択" in str(lv.get("text") or "") for lv in (sk.get("levels") or ()) if isinstance(lv, dict)
            ):
                has_rest = True
                break
        if has_rest:
            for field in ("id", "name"):
                val = str(sc.get(field) or "").strip()
                if val:
                    keys.add(val)
    return frozenset(keys)


@lru_cache(maxsize=4)
def _rest_trigger_item_keys(path: str, mtime: float) -> frozenset[str]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    keys: set[str] = set()
    if isinstance(raw, dict):
        for name, item in raw.items():
            if not isinstance(item, dict):
                continue
            txt = "".join(str(x) for x in (item.get("source_text") or ()))
            if "休む選択" in txt:
                keys.add(str(name).strip())
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            txt = json.dumps(item, ensure_ascii=False)
            if "休む選択" in txt or "start_refresh" in txt:
                for field in ("id", "name"):
                    val = str(item.get(field) or "").strip()
                    if val:
                        keys.add(val)
    return frozenset(keys)


def has_rest_trigger(
    *,
    supports: Any = (),
    items: Any = (),
    master_dir_path: str | Path | None = None,
) -> bool:
    """Return True if any equipped support card or held item has a `MapEvent::Rest` (`休む選択`) trigger."""
    mdir = Path(master_dir_path) if master_dir_path is not None else master.master_dir()
    if supports:
        sup_path = mdir / "supports.json"
        if sup_path.is_file():
            sup_keys = _rest_trigger_support_keys(str(sup_path), sup_path.stat().st_mtime)
            for entry in supports:
                if entry is None:
                    continue
                if isinstance(entry, dict):
                    candidates = (entry.get("id"), entry.get("name"))
                else:
                    candidates = (entry,)
                if any(str(c).strip() in sup_keys for c in candidates if c):
                    return True
    if items:
        from . import rulelang

        for item_path in (rulelang.rules_dir() / "items.json", mdir / "items.json"):
            if item_path.is_file():
                item_keys = _rest_trigger_item_keys(str(item_path), item_path.stat().st_mtime)
                if any(str(name).strip() in item_keys for name in items if name):
                    return True
    return False


def is_noop_pre_exam_rest(
    week: int,
    stamina: int | None,
    max_stamina: int | None,
    *,
    has_rest_trigger: bool = False,
    data: dict[str, Any] | None = None,
) -> bool:
    """Schedule-driven check (single source of truth in Rust `gk-produce`) for no-op pre-exam rest."""
    if stamina is None or max_stamina is None or int(max_stamina) <= 0 or int(week) < 0:
        return False
    rm = _rust_master(data)
    if rm is None:
        return False
    return bool(
        rm.is_noop_pre_exam_rest(
            int(week),
            int(stamina),
            int(max_stamina),
            bool(has_rest_trigger),
        )
    )


def lesson_spec(
    week: int | None = None,
    *,
    sp: bool = False,
    family: str | None = None,
    tier: int | None = None,
    data: dict[str, Any] | None = None,
) -> LessonSpec | None:
    """Return the `LessonSpec` for a 定期公演『初』 レジェンド lesson week (4/7/12/14/16) or tier (1..5)."""
    rm = _rust_master(data)
    if rm is None:
        return None
    if (week is not None and int(week) < 0) or (tier is not None and int(tier) < 0):
        return None
    raw = rm.lesson_spec(
        week=int(week) if week is not None else None,
        sp=bool(sp),
        family=family,
        tier=int(tier) if tier is not None else None,
    )
    if raw is None:
        return None
    raw["gimmicks"] = tuple(raw.get("gimmicks") or ())
    return LessonSpec(**raw)


def exam_spec(
    kind: str | int = "final",
    *,
    idol: str | None = None,
    audition_id: str | None = None,
    battle_config_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> ExamSpec | None:
    """Return the `ExamSpec` for 中間試験 (`kind='midterm'`) or 最終試験 (`kind='final'`)."""
    rm = _rust_master(data)
    if rm is None:
        return None
    if isinstance(kind, int):
        if kind == 10:
            kind_str = "midterm"
        elif kind == 18:
            kind_str = "final"
        else:
            return None
    else:
        kind_str = str(kind)
    raw = rm.exam_spec(
        kind=kind_str,
        idol=idol,
        audition_id=audition_id,
        battle_config_id=battle_config_id,
    )
    if raw is None:
        return None
    raw["curve"] = tuple(tuple(int(v) for v in pt) for pt in (raw.get("curve") or ()))
    raw["rivals"] = tuple(raw.get("rivals") or ())
    raw["gimmicks"] = tuple(raw.get("gimmicks") or ())
    return ExamSpec(**raw)


def consult_cost(
    action: str,
    count: int = 0,
    *,
    rarity: str | None = None,
    data: dict[str, Any] | None = None,
) -> int | None:
    """Return the P-point cost for a 相談 action ('upgrade', 'delete', 'card', 'drink')."""
    rm = _rust_master(data)
    if rm is None:
        return None
    return rm.consult_cost(str(action), int(count), rarity=rarity)


def event_choice_effects(
    text: str,
    *,
    kind: str | None = None,
    phase: str | None = None,
    plan: str | None = None,
    min_score: float = 0.55,
    limit: int = 1,
    data: dict[str, Any] | None = None,
) -> list[EventChoiceEffect]:
    """Match an event choice's text against produce_006 suggestions and return ranked effects."""
    rm = _rust_master(data)
    if rm is None or not text or not text.strip():
        return []
    hits = rm.event_choice_effects(
        text,
        kind=kind,
        phase=phase,
        plan=plan,
        min_score=float(min_score),
        limit=max(1, int(limit)),
    )
    return [
        EventChoiceEffect(
            **{
                **h,
                "lines": tuple(h.get("lines") or ()),
                "effects": tuple(h.get("effects") or ()),
            }
        )
        for h in hits
    ]


def idol_plan(name: str, *, data: dict[str, Any] | None = None) -> IdolPlanInfo | None:
    """Resolve an idol card by ID, full name, card name, or character name/ID."""
    rm = _rust_master(data)
    if rm is None or not name or not name.strip():
        return None
    raw = rm.idol_plan(str(name))
    if raw is None:
        return None
    raw["stat_bias"] = tuple(raw.get("stat_bias") or ())
    return IdolPlanInfo(**raw)


def rank_for_score(score: int, *, data: dict[str, Any] | None = None) -> str | None:
    """Return the produce evaluation rank ('F' .. 'SSSS') for a final score."""
    rm = _rust_master(data)
    if rm is None:
        return None
    return rm.rank_for_score(int(score))


def recommend_challenge_p_items(
    idol: str | IdolPlanInfo | None = None,
    *,
    plan: str | None = None,
    specialty: str | None = None,
    family: str | None = None,
    primary_stat: str | None = None,
    data: dict[str, Any] | None = None,
) -> list[str]:
    """Return the recommended 3 SSR `チャレンジPアイテム` names for `idol` (or plan/family fallback)."""
    if isinstance(idol, IdolPlanInfo):
        bias = idol.stat_bias[0] if idol.stat_bias else (primary_stat or "")
        return list(
            _rust.load().PyProduceMaster.recommend_challenge_p_items_for(
                plan=idol.plan,
                specialty=idol.specialty,
                family=idol.family,
                primary_stat=bias,
            )
        )
    if idol and str(idol).strip():
        rm = _rust_master(data)
        if rm is not None:
            hits = rm.recommend_challenge_p_items(str(idol))
            if hits:
                return list(hits)
    if any(x and str(x).strip() for x in (plan, specialty, family, primary_stat)):
        return list(
            _rust.load().PyProduceMaster.recommend_challenge_p_items_for(
                plan=(plan or "").strip(),
                specialty=(specialty or "").strip(),
                family=(family or "").strip(),
                primary_stat=(primary_stat or "").strip(),
            )
        )
    return []
