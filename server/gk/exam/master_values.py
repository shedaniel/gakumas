"""The registry of values hand-copied from master data into code, and their check against an extract.

The engine (gk.exam.sim) and a few other modules keep their own copy of these numbers instead of loading them:
they must run without `<data dir>/master` (tests, a fresh box, the live agent's no-master mode), and a change
to one of them is a rule change that wants a trace check, not a silent switch. Every such copy is listed here
with the master field it mirrors, so a master update says which ones moved:

    check(road)      → [{name, code, master, field, ok, known, note}] for every entry, against road.json
    problems(road)   → the entries that differ from the extract, other than a known difference at the master value
                       it was accepted at

`tools/exam/master_values_check.py` prints it; `tools/exam/masterdata.py --update` runs it on every new extract.
Add an entry here whenever a number is copied from a master table (docs/architecture.md, Master data).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from . import memsets, sim


@dataclass(frozen=True)
class Value:
    name: str                          # where it lives in code
    code: Callable[[], Any]            # the value the code uses, read live
    fields: tuple[str, ...]            # ExamSetting fields (road.json `constants`) it comes from
    master: Callable[..., Any]         # those fields → the value in the code's units
    note: str = ""
    known: str = ""                    # an accepted difference: why the code keeps its own value ...
    accepted: Any = None               # ... at this master value; a new master value is a problem again


def _p(x: int) -> float:
    return x / 1000


_S = sim
REGISTRY: tuple[Value, ...] = (
    Value("sim.HAND_MAX", lambda: _S.HAND_MAX, ("handLimit",), int),
    Value("sim.DRAW_PER_TURN", lambda: _S.DRAW_PER_TURN, ("turnStartDistribute",), int),
    Value("sim.REST_HEAL", lambda: _S.REST_HEAL, ("examTurnEndRecoveryStamina",), int, "休憩's 体力 heal"),
    Value("sim.GOOD_MULT", lambda: _S.GOOD_MULT, ("examParameterBuffPermil",), _p, "好調"),
    Value("sim.PERFECT_PER_TURN", lambda: _S.PERFECT_PER_TURN, ("examParameterBuffMultiplePerTurnPermil",), _p, "絶好調"),
    Value("sim.STANCE_SCORE[strength 1]", lambda: _S.STANCE_SCORE[("strength", 1)],
          ("examConcentrationLessonValueMultiplePermil1",), _p),
    Value("sim.STANCE_SCORE[strength 2]", lambda: _S.STANCE_SCORE[("strength", 2)],
          ("examConcentrationLessonValueMultiplePermil2",), _p),
    Value("sim.STANCE_SCORE[preserve 1]", lambda: _S.STANCE_SCORE[("preserve", 1)],
          ("examPreservationLessonValueMultiplePermil1",), _p),
    Value("sim.STANCE_SCORE[preserve 2]", lambda: _S.STANCE_SCORE[("preserve", 2)],
          ("examPreservationLessonValueMultiplePermil2",), _p),
    Value("sim.STANCE_SCORE[fullpower]", lambda: _S.STANCE_SCORE[("fullpower", 1)],
          ("examFullPowerLessonValueMultiplePermil",), _p),
    Value("sim.STANCE_SCORE[leisure]", lambda: _S.STANCE_SCORE[("leisure", 1)],
          ("examOverPreservationLessonValueMultiplePermil",), _p),
    Value("sim.STANCE_COST[strength 1]", lambda: _S.STANCE_COST[("strength", 1)],
          ("examConcentrationStaminaMultiplePermil1",), _p),
    Value("sim.STANCE_COST[strength 2]", lambda: _S.STANCE_COST[("strength", 2)],
          ("examConcentrationStaminaMultiplePermil2",), _p),
    Value("sim.STANCE_COST[preserve 1]", lambda: _S.STANCE_COST[("preserve", 1)],
          ("examPreservationStaminaMultiplePermil1",), _p),
    Value("sim.STANCE_COST[preserve 2]", lambda: _S.STANCE_COST[("preserve", 2)],
          ("examPreservationStaminaMultiplePermil2",), _p),
    Value("sim.STANCE_COST[leisure]", lambda: _S.STANCE_COST[("leisure", 1)],
          ("examOverPreservationStaminaMultiplePermil",), _p),
    Value("sim.PRESERVE_RELEASE[1]", lambda: _S.PRESERVE_RELEASE[1],
          ("preservationReleaseEnthusiastic1", "preservationReleaseBlockAdd1", "preservationReleasePlayableValueAdd1"),
          lambda e, b, p: (e, b, p), "(熱意, 固定元気, plays)"),
    Value("sim.PRESERVE_RELEASE[2]", lambda: _S.PRESERVE_RELEASE[2],
          ("preservationReleaseEnthusiastic2", "preservationReleaseBlockAdd2", "preservationReleasePlayableValueAdd2"),
          lambda e, b, p: (e, b, p), "(熱意, 固定元気, plays)"),
    Value("sim.LEISURE_RELEASE", lambda: _S.LEISURE_RELEASE,
          ("overPreservationReleaseEnthusiastic", "overPreservationReleaseBlockAdd",
           "overPreservationReleasePlayableValueAdd"), lambda e, b, p: (e, b, p), "(熱意, 固定元気, plays)"),
    Value("sim.HALF_COST_MULT", lambda: _S.HALF_COST_MULT, ("examStaminaConsumptionDownPermil",), _p, "消費体力減少"),
    Value("sim.DOUBLE_COST_MULT", lambda: _S.DOUBLE_COST_MULT, ("examStaminaConsumptionAddPermil",),
          lambda x: 1 + x / 1000, "消費体力増加"),
    Value("sim.BAD_MULT", lambda: _S.BAD_MULT, ("examGimmickParameterDebuffPermil",), _p, "不調"),
    Value("sim.ANXIETY_MULT", lambda: _S.ANXIETY_MULT, ("examBlockAddDownPermil",), _p, "不安 (元気増加量減少)",
          known="the engine keeps the wiki's 0.67 until a road trace tells 0.67 from 0.667", accepted=0.667),
    Value("sim.META_SCORE[支度]", lambda: _S.META_SCORE[_S.META_PREP], ("examMetamorphoseBeforeParameterDownPermil",),
          lambda x: 1 - x / 1000),
    Value("sim.META_SCORE[披露]", lambda: _S.META_SCORE[_S.META_SHOW], ("examMetamorphoseAfterParameterUpPermil",),
          lambda x: 1 + x / 1000),
    Value("sim.META_GAIN[支度]", lambda: _S.META_GAIN[_S.META_PREP], ("examMetamorphoseBeforeBuffValueAdd",), int),
    Value("sim.META_GAIN[披露]", lambda: _S.META_GAIN[_S.META_SHOW], ("examMetamorphoseAfterBuffValueReduce",),
          lambda x: -x),
    Value("sim meta_half = turns // 2", lambda: 0.5, ("examMetamorphoseBeforeTurnPermil",), _p,
          "a literal in sim._effect (メタモルフォーゼ): 支度 lasts this share of the turns"),
    Value("sim.WHIM_COSTS", lambda: _S.WHIM_COSTS, ("produceExamPanicStaminaCandidates",), tuple, "気まぐれ costs"),
)


def _families(road: dict) -> set[str]:
    return {k.rsplit("-", 1)[0] for k in road.get("schedules") or {}}


def check(road: dict) -> list[dict]:
    consts = road.get("constants") or {}
    out = []
    for v in REGISTRY:
        code = v.code()
        if any(f not in consts for f in v.fields):
            want, ok = None, False
        else:
            want = v.master(*(consts[f] for f in v.fields))
            ok = (abs(code - want) < 1e-9 if isinstance(code, float) or isinstance(want, float) else code == want)
        known = v.known if not ok and want is not None and want == v.accepted else ""
        out.append({"name": v.name, "code": code, "master": want, "field": ", ".join(v.fields), "ok": ok,
                    "known": known, "note": v.note})
    fams = _families(road)
    for plan, fam in memsets.PLAN_FAMILY.items():   # the schedule family ids, copied from master row ids
        out.append({"name": f"memsets.PLAN_FAMILY[{plan}]", "code": fam, "master": fam if fam in fams else None,
                    "field": "ProduceExamGimmickEffectGroup ids (road.json schedules)", "ok": fam in fams,
                    "known": "", "note": ""})
    return out


def problems(road: dict) -> list[dict]:
    return [r for r in check(road) if not r["ok"] and not r["known"]]
