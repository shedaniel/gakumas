"""Typed loader and query helpers for 定期公演『初』 レジェンド static masterdata.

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
    rank_for_score(score, data=None)               → evaluation rank ("F" .. "SSSS")
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import master

SPECIALTY_TO_FAMILY: dict[str, str] = {
    "集中": "lesson_buff",
    "好調": "parameter_buff",
    "好印象": "review",
    "やる気": "card_play_aggressive",
    "強気": "concentration",
    "全力": "full_power",
}

_WHITESPACE_RE = re.compile(r"[\s/／・\u3000]+")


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
        """Interpolate exact Vo/Da/Vi exam multipliers from the master score curve (‰ → multiplier)."""
        if not self.curve:
            return {"vo": 1.0, "da": 1.0, "vi": 1.0}
        return {
            "vo": _interp_curve(self.curve, vo, 1),
            "da": _interp_curve(self.curve, da, 2),
            "vi": _interp_curve(self.curve, vi, 3),
        }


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


def load_hajime_legend(path: str | Path | None = None) -> dict[str, Any] | None:
    """Load `$GK_DATA/master/produce_hajime_legend.json` (cached by mtime), or None if absent."""
    p = Path(path) if path is not None else master.master_dir() / "produce_hajime_legend.json"
    if not p.is_file():
        return None
    return _load_cached(str(p), p.stat().st_mtime)


def stale(data: dict[str, Any] | None) -> str | None:
    """Return a warning message when `data` does not match `master_pin.json`, else None."""
    return master.stale(data)


def _ensure(data: dict[str, Any] | None) -> dict[str, Any] | None:
    return data if data is not None else load_hajime_legend()


def _interp_curve(curve: tuple[tuple[int, int, int, int], ...], stat: float, col: int) -> float:
    x = max(0.0, float(stat))
    if x <= curve[0][0]:
        return round(curve[0][col] / 1000.0, 4)
    if x >= curve[-1][0]:
        return round(curve[-1][col] / 1000.0, 4)
    for lo, hi in zip(curve, curve[1:]):
        if lo[0] <= x <= hi[0]:
            span = hi[0] - lo[0]
            t = (x - lo[0]) / span if span else 0.0
            permil = lo[col] + t * (hi[col] - lo[col])
            return round(permil / 1000.0, 4)
    return round(curve[-1][col] / 1000.0, 4)


def week_schedule(week: int, *, data: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the schedule entry for `week` (1..18), or None if out of range / data absent."""
    d = _ensure(data)
    if not d:
        return None
    for row in d.get("schedule") or ():
        if row.get("week") == week:
            return dict(row)
    return None


def lesson_spec(
    week: int | None = None,
    *,
    sp: bool = False,
    family: str | None = None,
    tier: int | None = None,
    data: dict[str, Any] | None = None,
) -> LessonSpec | None:
    """Return the `LessonSpec` for a 定期公演『初』 レジェンド lesson week (4/7/12/14/16) or tier (1..5)."""
    d = _ensure(data)
    if not d:
        return None
    resolved_tier = tier
    if resolved_tier is None:
        if week is None:
            return None
        row = week_schedule(week, data=d)
        if not row or row.get("lesson_tier") is None:
            return None
        resolved_tier = int(row["lesson_tier"])
    tiers = (d.get("lessons") or {}).get("tiers") or {}
    trec = tiers.get(str(resolved_tier))
    if not trec:
        return None
    kind = "sp" if sp else "normal"
    krec = trec.get(kind)
    if not krec:
        return None
    gimmicks: tuple[dict[str, Any], ...] = ()
    if family:
        fam_key = SPECIALTY_TO_FAMILY.get(family, family)
        frec = ((d.get("lessons") or {}).get("by_family") or {}).get(fam_key) or {}
        gimmicks = tuple(frec.get("gimmicks") or ())
    return LessonSpec(
        week=trec.get("week"),
        tier=int(trec.get("tier", resolved_tier)),
        name=str(trec.get("name") or "レジェンドレッスン"),
        kind=kind,
        turns=int(trec.get("turns", 8)),
        clear_score=int(krec["clear_score"]),
        perfect_score=int(krec["perfect_score"]),
        stamina_cost=int(krec.get("stamina_cost", 0)),
        stat_gain_clear=int(krec.get("stat_gain_clear", krec["clear_score"])),
        stat_gain_perfect=int(krec.get("stat_gain_perfect", krec["perfect_score"])),
        overflow_split=str(krec.get("overflow_split") or "equal_all_three"),
        p_point_gain=int(krec.get("p_point_gain", 0)),
        gimmicks=gimmicks,
    )


def _normalise_exam_kind(kind: str | int) -> str | None:
    if isinstance(kind, int):
        if kind == 10:
            return "midterm"
        if kind == 18:
            return "final"
        return None
    low = str(kind).strip().lower()
    if low in ("midterm", "mid", "mid1", "中間", "中間試験"):
        return "midterm"
    if low in ("final", "fin", "最終", "最終試験"):
        return "final"
    return None


def exam_spec(
    kind: str | int = "final",
    *,
    idol: str | None = None,
    audition_id: str | None = None,
    battle_config_id: str | None = None,
    data: dict[str, Any] | None = None,
) -> ExamSpec | None:
    """Return the `ExamSpec` for 中間試験 (`kind='midterm'`) or 最終試験 (`kind='final'`).

    Pass `idol` (idol card id/name or character name), `audition_id`, or `battle_config_id`
    to get idol-specific rivals, criteria weights, score curves, and turn gimmicks.
    """
    d = _ensure(data)
    if not d:
        return None
    ekind = _normalise_exam_kind(kind)
    if ekind is None:
        return None
    exams = d.get("exams") or {}
    auditions = exams.get("auditions") or {}
    battle_configs = exams.get("battle_configs") or {}
    rivals_map = exams.get("rivals") or {}
    gimmicks_map = exams.get("gimmicks") or {}
    scenario = d.get("scenario") or {}
    week = int(scenario.get("midterm_week", 10) if ekind == "midterm" else scenario.get("final_week", 18))

    if battle_config_id:
        bc = battle_configs.get(battle_config_id)
        if not bc:
            return None
        return ExamSpec(
            kind=ekind,
            week=week,
            turns=int(bc["turns"]),
            rank_threshold=3,
            parameter_baseline=300 if ekind == "midterm" else 950,
            base_score=0,
            criteria=dict(bc["criteria"]),
            weights=dict(bc["weights"]),
            curve=tuple(tuple(int(v) for v in pt) for pt in (bc.get("curve") or ())),
            rivals=(),
            gimmicks=(),
            battle_config_id=battle_config_id,
            audition_difficulty_id=None,
        )

    aid = audition_id
    if aid and aid not in auditions and f"p_step_audition_difficulty-{aid}" in auditions:
        aid = f"p_step_audition_difficulty-{aid}"
    if not aid and idol:
        info = idol_plan(idol, data=d)
        if info:
            aid = info.audition_difficulty_id
    if not aid:
        # Default to first available audition with this exam kind.
        aid = next((k for k, v in sorted(auditions.items()) if ekind in v), None)
    if not aid or aid not in auditions or ekind not in auditions[aid]:
        return None

    aud = auditions[aid][ekind]
    bcid = aud.get("battle_config_id") or ""
    bc = battle_configs.get(bcid) or {}
    return ExamSpec(
        kind=ekind,
        week=week,
        turns=int(bc.get("turns", 10 if ekind == "midterm" else 12)),
        rank_threshold=int(aud.get("rank_threshold", 3)),
        parameter_baseline=int(aud.get("parameter_baseline", 0)),
        base_score=int(aud.get("base_score", 0)),
        criteria=dict(bc.get("criteria") or {"vo": 0, "da": 0, "vi": 0}),
        weights=dict(bc.get("weights") or {"vo": 0.3333, "da": 0.3333, "vi": 0.3333}),
        curve=tuple(tuple(int(v) for v in pt) for pt in (bc.get("curve") or ())),
        rivals=tuple(rivals_map.get(aud.get("npc_group_id") or "", ())),
        gimmicks=tuple(gimmicks_map.get(aud.get("gimmick_group_id") or "", ())),
        battle_config_id=bcid,
        audition_difficulty_id=aid,
    )


def consult_cost(
    action: str,
    count: int = 0,
    *,
    rarity: str | None = None,
    data: dict[str, Any] | None = None,
) -> int | None:
    """Return the P-point cost for a 相談 action ('upgrade', 'delete', 'card', 'drink')."""
    d = _ensure(data)
    if not d:
        return None
    consult = d.get("consult") or {}
    act = action.strip().lower()
    if act in ("upgrade", "強化", "delete", "削除"):
        key = "upgrade" if act in ("upgrade", "強化") else "delete"
        cfg = consult.get(key)
        if not cfg:
            return None
        return int(cfg["base_cost"]) + int(cfg["step_cost"]) * max(0, int(count))
    if act in ("card", "スキルカード"):
        prices = consult.get("card_prices") or {}
        r = (rarity or "SR").upper()
        return int(prices[r]) if r in prices else None
    if act in ("drink", "pドリンク", "ドリンク"):
        prices = consult.get("drink_prices") or {}
        r = (rarity or "SR").upper()
        return int(prices[r]) if r in prices else None
    return None


def _norm_text(s: str) -> str:
    return _WHITESPACE_RE.sub("", s).strip()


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
    d = _ensure(data)
    if not d or not text or not text.strip():
        return []
    q = _norm_text(text)
    if not q:
        return []
    kind_f = kind.strip().lower() if kind else None
    phase_f = phase.strip().lower() if phase else None
    plan_f = plan.strip() if plan else None

    scored: list[tuple[float, dict[str, Any]]] = []
    for s in (d.get("events") or {}).get("suggestions") or ():
        if kind_f and s.get("kind") != kind_f:
            continue
        if phase_f and s.get("phase") != phase_f:
            continue
        if plan_f and s.get("plan") and s.get("plan") != plan_f:
            continue
        cand = _norm_text(s.get("text") or "")
        if not cand:
            continue
        if q == cand:
            sim = 1.0
        elif q in cand:
            sim = max(0.85, len(q) / len(cand))
        elif cand in q:
            sim = max(0.85, len(cand) / len(q))
        else:
            sim = SequenceMatcher(None, q, cand).ratio()
        if sim >= min_score:
            scored.append((sim, s))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    out: list[EventChoiceEffect] = []
    for sim, s in scored[: max(1, limit)]:
        out.append(EventChoiceEffect(
            id=str(s["id"]),
            kind=str(s.get("kind") or "other"),
            phase=s.get("phase"),
            plan=str(s.get("plan") or ""),
            stat=s.get("stat"),
            action=s.get("action"),
            p_point_cost=int(s.get("p_point_cost", 0)),
            stamina_cost=int(s.get("stamina_cost", 0)),
            always_successful=bool(s.get("always_successful", True)),
            success_rate=float(s.get("success_rate", 1.0)),
            text=str(s.get("text") or ""),
            lines=tuple(s.get("lines") or ()),
            effects=tuple(s.get("effects") or ()),
            score=round(sim, 4),
        ))
    return out


def _to_idol_info(row: dict[str, Any]) -> IdolPlanInfo:
    return IdolPlanInfo(
        id=str(row["id"]),
        character_id=str(row["character_id"]),
        character_name=str(row["character_name"]),
        card_name=str(row["card_name"]),
        full_name=str(row["full_name"]),
        rarity=str(row["rarity"]),
        plan=str(row["plan"]),
        specialty=str(row["specialty"]),
        family=str(row["family"]),
        base_stats=dict(row["base_stats"]),
        growth_rate_permil=dict(row["growth_rate_permil"]),
        stat_bias=tuple(row["stat_bias"]),
        stamina=int(row["stamina"]),
        signature_card_id=str(row.get("signature_card_id") or ""),
        signature_card_name=str(row.get("signature_card_name") or ""),
        signature_item_id=str(row.get("signature_item_id") or ""),
        signature_item_name=str(row.get("signature_item_name") or ""),
        signature_item_upgraded_id=str(row.get("signature_item_upgraded_id") or ""),
        signature_item_upgraded_name=str(row.get("signature_item_upgraded_name") or ""),
        audition_difficulty_id=str(row.get("audition_difficulty_id") or ""),
    )


_RARITY_ORDER = {"SSR": 0, "SR": 1, "R": 2}


def idol_plan(name: str, *, data: dict[str, Any] | None = None) -> IdolPlanInfo | None:
    """Resolve an idol card by ID, full name, card name, or character name/ID."""
    d = _ensure(data)
    if not d or not name or not name.strip():
        return None
    idols = d.get("idols") or {}
    if not idols:
        return None
    q = name.strip()
    # 1. Exact ID match.
    if q in idols:
        return _to_idol_info(idols[q])

    qn = _norm_text(q)
    # 2. Exact full_name or card_name match.
    for row in idols.values():
        if _norm_text(row.get("full_name", "")) == qn:
            return _to_idol_info(row)
    card_exact = [row for row in idols.values() if _norm_text(row.get("card_name", "")) == qn]
    if card_exact:
        card_exact.sort(key=lambda r: (_RARITY_ORDER.get(r.get("rarity", ""), 9), r["id"]))
        return _to_idol_info(card_exact[0])

    # 3. Exact character_id or character_name match (prefer SSR, then deterministic ID).
    char_exact = [
        row for row in idols.values()
        if row.get("character_id") == q or _norm_text(row.get("character_name", "")) == qn
    ]
    if char_exact:
        char_exact.sort(key=lambda r: (_RARITY_ORDER.get(r.get("rarity", ""), 9), r["id"]))
        return _to_idol_info(char_exact[0])

    # 4. Fuzzy match against full_name, card_name, and character_name.
    best_score = 0.0
    best_row: dict[str, Any] | None = None
    for row in idols.values():
        candidates = (
            _norm_text(row.get("full_name", "")),
            _norm_text(row.get("card_name", "")),
            _norm_text(row.get("character_name", "")),
        )
        score = max(
            (1.0 if qn == c else (0.9 if qn in c and len(qn) >= 2 else SequenceMatcher(None, qn, c).ratio()))
            for c in candidates if c
        )
        if score > best_score:
            best_score = score
            best_row = row
    if best_row is not None and best_score >= 0.65:
        return _to_idol_info(best_row)
    return None


def rank_for_score(score: int, *, data: dict[str, Any] | None = None) -> str | None:
    """Return the produce evaluation rank ('F' .. 'SSSS') for a final score."""
    d = _ensure(data)
    if not d:
        return None
    thresholds = (d.get("scenario") or {}).get("rank_thresholds") or ()
    if not thresholds:
        return None
    grade = str(thresholds[0]["grade"])
    for row in thresholds:
        if score >= int(row["threshold"]):
            grade = str(row["grade"])
        else:
            break
    return grade
