#!/usr/bin/env python3
"""Fetch the game's master data (gakumasu-diff) at a pinned commit and extract what the exam engine checks against.

    server/.venv/bin/python -I tools/exam/masterdata.py [--commit SHA] [--refetch] [--keep-yaml]
    server/.venv/bin/python -I tools/exam/masterdata.py --update [--commit SHA] [--dry-run] [--force]
                                                        [--customs-csv FILE]

The pin is server/gk/exam/master_pin.json (the only place a gakumasu-diff SHA is set); a plain run extracts it.
--update moves to gakumasu-diff's newest commit (or --commit): it extracts into <data dir>/master/.next, prints
what changed against the current extract (tables, stages, rivals, constants, exam configs, cards, items,
customisations), runs the consistency checks on the new extract (master_values_check.py, mastercheck.py
--overrides, stagepct_check.py, master_stages.py, and customs_check.py with --customs-csv), and only when they
pass (or with --force) installs it into <data dir>/master and bumps the pin. --dry-run never installs. It ends
with what to restart and which hand-copied values (gk.exam.master_values) need a manual update. Exit 0 installed
or already current, 1 a check failed (nothing installed).

Downloads the tables in TABLES from github.com/<pin repo> at the pinned commit into
$GK_DATA/master/<commit>/yaml/ (never into git: the repo has no licence and the data is the publisher's), parses
them as YAML only (safe loader; nothing from the download is executed or imported) and writes the extract to
$GK_DATA/master/:

    road.json   {commit, towers {idol id: name}, schedules {"<family>-<variant>": {stage: [event]}},
                 stage_items {"<family>-<variant>": {stage: [[line]]}}, rivals {idol id: {family: {stage: [rival]}}},
                 constants (ExamSetting), exam_configs {"<criteria>-<excellent>": {criteria, curve}}}
                event = {turn, priority, positive, cond: [field type, value], text}; rival = {place, min, max}
    cards.json  [{id, name (with + for upgrade 1), upgrade, plan, type, rarity, stamina, force_stamina, cost,
                 flags, lines, unlock_plv}]  (upgrade 0 and 1 only; the ++ / +++ customisations are left out;
                 unlock_plv = unlockProducerLevel, the producer level a card needs before a produce offers it)
    items.json  [{id, name, plan, rarity, lines}]
    drinks.json [{id, name, plan, rarity, lines}]
    customs.json {card name: {id, upgrade, max, lines, flags, stamina, force_stamina, cost, options, variants, gaps}}
                 every カスタマイズ option of a card and every pick of them rendered as card text (card_customs);
                 a card without options is {id, upgrade, options: []}
    supports.json  {commit, supports [support card], level_bonus_permyriad, level_exp, ...}   (support_catalog)
    memories.json  {commit, abilities [memory ability], gifts [fixed memory], tags, ...}      (memory_catalog)
                 both documented in docs/architecture.md "Support card and memory catalogs"
    produce_hajime_legend.json {commit, scenario, schedule, lessons, exams, consult, events, idols}
                 static masterdata for 定期公演『初』 レジェンド (produce-006): metadata, 18-week schedule,
                 lesson tiers & gimmicks, midterm/final exam configs/curves/rivals/gimmicks, consult costs,
                 event choice outcomes, and idol card plans/biases/signatures

`gk.exam.master` reads road.json at runtime (the road agent's schedule check); tools/exam/mastercheck.py compares
cards.json / items.json with the rule DB. The YAML is about 170 MB and takes ~2 minutes to parse; it is deleted
after the extract unless --keep-yaml.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIN_FILE = ROOT / "server" / "gk" / "exam" / "master_pin.json"   # the one pin (gk.exam.master.pin reads it too)


def read_pin() -> dict:
    return json.loads(PIN_FILE.read_text())


def write_pin(commit: str, date: str, note: str) -> None:
    pin = {**read_pin(), "commit": commit, "date": date, "note": note}
    PIN_FILE.write_text(json.dumps(pin, ensure_ascii=False, indent=1) + "\n")


COMMIT = read_pin()["commit"]
REPO = f"https://raw.githubusercontent.com/{read_pin()['repo']}"
API = f"https://api.github.com/repos/{read_pin()['repo']}"
TABLES = ("ExamSetting", "Tower", "ProduceExamGimmickEffectGroup", "ProduceExamBattleNpcGroup", "ProduceCard",
          "ProduceItem", "ProduceDrink", "ProduceExamBattleConfig", "ProduceExamBattleScoreConfig",
          "ProduceCardCustomize", "ProduceCardGrowEffect", "ProduceExamEffect", "ProduceExamTrigger",
          "ProduceCardStatusEnchant", "ProduceDescriptionProduceCardGrowEffect",
          "Produce", "ProduceGroup", "ProduceSetting", "ProduceGrade", "ProduceStepLesson",
          "ProduceStepLessonLevel", "ProduceStepAuditionDifficulty", "ProduceStepEventDetail",
          "ProduceStepEventSuggestion", "ProduceEffect", "ProduceLegendProduceCard",
          "IdolCard", "Character",
          "SupportCard", "SupportCardBonus", "SupportCardLevel", "SupportCardLevelLimit",
          "SupportCardProduceSkillFilter", "SupportCardProduceSkillLevelVocal", "SupportCardProduceSkillLevelDance",
          "SupportCardProduceSkillLevelVisual", "SupportCardProduceSkillLevelAssist", "ProduceEventSupportCard",
          "ProduceSkill", "MemoryAbility", "MemoryGift", "MemoryTag",
          "ProduceChallengeSlot", "ProduceItemChallengeGroup")
PLANS = {"ProducePlanType_Common": "フリー", "ProducePlanType_Plan1": "センス", "ProducePlanType_Plan2": "ロジック",
         "ProducePlanType_Plan3": "アノマリー"}
EXAM_EFFECT_FAMILIES = {
    "ProduceExamEffectType_ExamLessonBuff": ("lesson_buff", "集中"),
    "ProduceExamEffectType_ExamParameterBuff": ("parameter_buff", "好調"),
    "ProduceExamEffectType_ExamReview": ("review", "好印象"),
    "ProduceExamEffectType_ExamCardPlayAggressive": ("card_play_aggressive", "やる気"),
    "ProduceExamEffectType_ExamConcentration": ("concentration", "強気"),
    "ProduceExamEffectType_ExamFullPower": ("full_power", "全力"),
}
HAJIME_LEGEND_ID = "produce-006"
HAJIME_GROUP_ID = "produce_group-001"
HAJIME_LESSON_RE = re.compile(r"^p_step_lesson-produce_006-(?P<fam>[a-z_]+)-(?P<kind>normal|sp)-(?P<tier>\d+)$")
HAJIME_GIMMICK_LESSON_RE = re.compile(r"^p_exam_gimmick-produce_006-(?P<fam>[a-z_]+)-normal$")
HAJIME_SUGGESTION_RE = re.compile(
    r"^p_s_e_s-event-detail-produce_006-(?P<kind>activity|school)-(?P<phase>early|middle|final)-(?P<plan>plan[123])"
    r"(?:-(?P<stat>vocal|dance|visual))?-(?P<action>[a-z0-9_]+)$"
)
PLAN_CODE_TO_JP = {"plan1": "センス", "plan2": "ロジック", "plan3": "アノマリー"}
STAT_KEY_MAP = {"vocal": "vo", "dance": "da", "visual": "vi"}
# Static 18-week schedule for 定期公演『初』 レジェンド (server-driven; not stored in client master YAML).
HAJIME_LEGEND_SCHEDULE = (
    (1, "early", ["school"], ["授業"], None, None, "early"),
    (2, "early", ["school"], ["授業"], None, None, "early"),
    (3, "early", ["activity", "allowance"], ["おでかけ", "活動支給"], None, None, "early"),
    (4, "early", ["legend_lesson"], ["レジェンドレッスン"], 1, None, None),
    (5, "early", ["activity", "consult", "allowance"], ["おでかけ", "相談", "活動支給"], None, None, "early"),
    (6, "early", ["school"], ["授業"], None, None, "middle"),
    (7, "early", ["legend_lesson"], ["レジェンドレッスン"], 2, None, None),
    (8, "early", ["consult"], ["相談"], None, None, None),
    (9, "early", ["special_guidance"], ["特別指導"], None, None, None),
    (10, "midterm", ["midterm_exam"], ["中間試験"], None, "midterm", None),
    (11, "late", ["activity", "allowance"], ["おでかけ", "活動支給"], None, None, "final"),
    (12, "late", ["legend_lesson"], ["レジェンドレッスン"], 3, None, None),
    (13, "late", ["activity", "consult", "allowance"], ["おでかけ", "相談", "活動支給"], None, None, "final"),
    (14, "late", ["legend_lesson"], ["レジェンドレッスン"], 4, None, None),
    (15, "late", ["school"], ["授業"], None, None, "final"),
    (16, "late", ["legend_lesson"], ["レジェンドレッスン"], 5, None, None),
    (17, "late", ["consult", "special_guidance"], ["相談", "特別指導"], None, None, None),
    (18, "final", ["final_exam"], ["最終試験"], None, "final", None),
)
HAJIME_LESSON_WEEKS = {tier: week for week, _, _, _, tier, _, _ in HAJIME_LEGEND_SCHEDULE if tier is not None}
GRADE_LABELS = {
    "ResultGrade_F": "F", "ResultGrade_E": "E", "ResultGrade_D": "D", "ResultGrade_C": "C",
    "ResultGrade_CPlus": "C+", "ResultGrade_B": "B", "ResultGrade_BPlus": "B+", "ResultGrade_A": "A",
    "ResultGrade_APlus": "A+", "ResultGrade_S": "S", "ResultGrade_SPlus": "S+", "ResultGrade_Ss": "SS",
    "ResultGrade_SsPlus": "SS+", "ResultGrade_Sss": "SSS", "ResultGrade_SssPlus": "SSS+",
    "ResultGrade_Ssss": "SSSS", "ResultGrade_SsssPlus": "SSSS+", "ResultGrade_Sssss": "SSSSS",
}
TYPES = {"ProduceCardCategory_ActiveSkill": "active", "ProduceCardCategory_MentalSkill": "mental",
         "ProduceCardCategory_Trouble": "trouble"}
FLAGS = {"Label_ProduceCardMovePositionType_Lost": "once", "Label_NoDeckDuplication": "unique"}
GIMMICK = re.compile(r"p_exam_gimmick-tower_001-(?P<fam>[a-z_]+)-(?P<var>\d{4})-stage_(?P<n>\d+)$")
NPC = re.compile(r"p_npc_group-tower_001-(?P<idol>[a-z]+)-(?P<fam>[a-z_]+)-stage_(?P<n>\d+)$")
PITEM = re.compile(r"pitem_tower_001-(?P<fam>[a-z_]+)-(?P<slot>\d+)-stage_(?P<n>\d+)(?:-\d+)?$")
BATTLE = re.compile(r"p_exam_battle_config-tower_001-(?P<key>\d+_\d+_\d+-\d+_\d+_\d+)-turn_\d+$")
STATS = ("vocal", "dance", "visual")


def data_dir() -> Path:
    return Path(os.environ.get("GK_DATA") or Path(__file__).resolve().parents[2] / "data")


def fetch(commit: str, dest: Path, refetch: bool) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for t in TABLES:
        f = dest / f"{t}.yaml"
        if f.is_file() and f.stat().st_size and not refetch:
            continue
        url = f"{REPO}/{commit}/{t}.yaml"
        print("fetch", url, flush=True)
        tmp = f.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as out:
            shutil.copyfileobj(r, out)
        tmp.rename(f)


def load_yaml(path: str) -> list:
    import yaml
    with open(path, encoding="utf-8") as f:
        return yaml.load(f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


def text_lines(descs: list[dict], *, split_blank: bool = False) -> tuple[list[str], list[str]]:
    """A produceDescriptions list → (lines, flags). Lines break at the ・ marker (and at empty PlainText
    newline separators when `split_blank=True`, as in ProduceDrink); tags and <nobr> go."""
    lines, flags, cur = [], [], ""
    for d in descs:
        kind, target = d.get("produceDescriptionType"), d.get("targetId")
        if (kind == "ProduceDescriptionType_ProduceDescriptionName" and target == "Label_StyleDot") or (
            split_blank and kind == "ProduceDescriptionType_PlainText" and not d.get("text")
        ):
            lines.append(cur)
            cur = ""
        elif kind == "ProduceDescriptionType_ProduceDescription" and target in FLAGS:
            flags.append(FLAGS[target])
        else:
            cur += str(d.get("text") or "")
    lines.append(cur)
    out = []
    for s in lines:
        for part in re.split(r"<br\s*/?>|\r?\n", s):
            cleaned = re.sub(r"<[^>]+>", "", part).strip()
            if cleaned:
                out.append(cleaned)
    return out, flags


def extract(tables: dict[str, list]) -> dict[str, object]:
    towers = {t["characterId"]: re.sub(r"のアイドルへの道$", "", t["title"]) for t in tables["Tower"]}
    schedules: dict = {}
    for g in tables["ProduceExamGimmickEffectGroup"]:
        m = GIMMICK.match(g["id"])
        if not m:
            continue
        lines, _ = text_lines(g.get("produceDescriptions") or [])
        cond = g.get("fieldStatusType", "").replace("ProduceExamFieldStatusType_", "")
        schedules.setdefault(f"{m['fam']}-{m['var']}", {}).setdefault(str(int(m["n"])), []).append({
            "turn": g["startTurn"], "priority": g["priority"], "positive": bool(g.get("isPositive")),
            "cond": [cond, g.get("fieldStatusValue", 0)] if cond != "Unknown" else None, "text": "".join(lines)})
    for fam in schedules.values():
        for evs in fam.values():
            evs.sort(key=lambda e: (e["turn"], e["priority"]))
    rivals: dict = {}
    for n in tables["ProduceExamBattleNpcGroup"]:
        m = NPC.match(n["id"])
        if m:
            rivals.setdefault(m["idol"], {}).setdefault(m["fam"], {}).setdefault(str(int(m["n"])), []).append(
                {"place": n["number"], "min": n["scoreMin"], "max": n["scoreMax"]})
    for fams in rivals.values():
        for st in fams.values():
            for rs in st.values():
                rs.sort(key=lambda r: r["place"])
    stage_items: dict = {}
    items = []
    for i in tables["ProduceItem"]:
        lines, _ = text_lines(i.get("produceDescriptions") or [])
        items.append({"id": i["id"], "name": i["name"], "plan": PLANS.get(i.get("planType"), ""),
                      "rarity": (i.get("rarity") or "").replace("ProduceItemRarity_", ""), "lines": lines})
        if m := PITEM.match(i["id"]):
            stage_items.setdefault(f"{m['fam']}-{int(m['slot']):04d}", {}).setdefault(
                str(int(m["n"])), []).append(lines)
    cards = []
    for c in tables["ProduceCard"]:
        if c.get("upgradeCount", 0) > 1:
            continue
        lines, flags = text_lines(c.get("produceDescriptions") or [])
        if c.get("isInitial"):
            flags.append("start_in_hand")
        cost = None
        if c.get("costType") and not c["costType"].endswith("Unknown"):
            cost = [c["costType"].replace("ExamCostType_", ""), c.get("costValue", 0)]
        cards.append({"id": c["id"], "name": c["name"], "upgrade": c.get("upgradeCount", 0),
                      "plan": PLANS.get(c.get("planType"), ""), "type": TYPES.get(c.get("category"), ""),
                      "rarity": (c.get("rarity") or "").replace("ProduceCardRarity_", ""),
                      "stamina": c.get("stamina", 0), "force_stamina": c.get("forceStamina", 0), "cost": cost,
                      "flags": sorted(set(flags)), "lines": lines,
                      "unlock_plv": c.get("unlockProducerLevel", 0) or 0})
    drinks = []
    for d in tables.get("ProduceDrink") or []:
        lines, _ = text_lines(d.get("produceDescriptions") or [], split_blank=True)
        drinks.append({"id": d["id"], "name": d["name"], "plan": PLANS.get(d.get("planType"), ""),
                       "rarity": (d.get("rarity") or "").replace("ProduceDrinkRarity_", ""), "lines": lines})
    constants = {k: v for k, v in tables["ExamSetting"][0].items() if k != "id"}
    road = {"towers": towers, "schedules": schedules, "stage_items": stage_items, "rivals": rivals,
            "constants": constants, "exam_configs": exam_configs(tables)}
    return {"road": road, "cards": cards, "items": items, "drinks": drinks, "customs": card_customs(tables),
            "produce_hajime_legend": produce_hajime_legend(tables),
            "supports": support_catalog(tables), "memories": memory_catalog(tables)}



E_ = "ProduceExamEffectType_"
VALUE_GROW = {  # grow type → (placeholder, label effect type, sign): the number after that label
    "LessonAdd": ("CustomizeEffectValue1", "ExamLesson", 1), "LessonReduce": ("CustomizeEffectValue1", "ExamLesson", -1),
    "BlockAdd": ("CustomizeEffectValue1", "ExamBlock", 1), "BlockReduce": ("CustomizeEffectValue1", "ExamBlock", -1),
    "ReviewAdd": ("CustomizeEffectValue1", "ExamReview", 1),
    "AggressiveAdd": ("CustomizeEffectValue1", "ExamCardPlayAggressive", 1),
    "LessonBuffAdd": ("CustomizeEffectValue1", "ExamLessonBuff", 1),
    "FullPowerPointAdd": ("CustomizeEffectValue1", "ExamFullPowerPoint", 1),
    "FullPowerPointReduce": ("CustomizeEffectValue1", "ExamFullPowerPoint", -1),
    "ParameterBuffTurnAdd": ("CustomizeTurn", "ExamParameterBuff", 1),
    "ParameterBuffMultiplePerTurnAdd": ("CustomizeTurn", "ExamParameterBuffMultiplePerTurn", 1),
    "StaminaConsumptionDownTurnAdd": ("CustomizeTurn", "ExamStaminaConsumptionDown", 1),
}
PCT_GROW = {  # grow type → the effect type whose 「XのN%分」 percentage (‰ in the data) it raises
    "LessonDependExamReviewAdd": "ExamLessonDependExamReview", "LessonDependBlockAdd": "ExamLessonDependBlock",
    "LessonDependExamCardPlayAggressiveAdd": "ExamLessonDependExamCardPlayAggressive",
}
COST_GROW = {  # grow type → the card's costType it lowers / raises (the XX消費N number)
    "CostAggressiveReduce": ("ExamCostType_ExamCardPlayAggressive", -1),
    "CostAggressiveAdd": ("ExamCostType_ExamCardPlayAggressive", 1),
    "CostReviewReduce": ("ExamCostType_ExamReview", -1), "CostReviewAdd": ("ExamCostType_ExamReview", 1),
    "CostLessonBuffReduce": ("ExamCostType_ExamLessonBuff", -1), "CostLessonBuffAdd": ("ExamCostType_ExamLessonBuff", 1),
    "CostParameterBuffReduce": ("ExamCostType_ExamParameterBuff", -1),
    "CostParameterBuffAdd": ("ExamCostType_ExamParameterBuff", 1),
    "CostFullPowerPointReduce": ("ExamCostType_ExamFullPowerPoint", -1),
    "CostFullPowerPointAdd": ("ExamCostType_ExamFullPowerPoint", 1),
    "CostParameterBuffMultiplePerTurnReduce": ("ExamCostType_ExamParameterBuffMultiplePerTurn", -1),
}
INITIAL_TEXT = "レッスン開始時手札に入る"  # P図鑑's wording; the parser reads it as start_in_hand


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _desc(text: str, origin: str = "") -> dict:
    return {"produceDescriptionType": "ProduceDescriptionType_PlainText", "text": text,
            "originProduceExamEffectId": origin}


DOT = {"produceDescriptionType": "ProduceDescriptionType_ProduceDescriptionName", "targetId": "Label_StyleDot"}


def _with_dot(descs: list[dict]) -> list[dict]:
    """An added effect's pieces, starting a line of their own."""
    descs = list(descs or [])
    if not descs or descs[0].get("targetId") != "Label_StyleDot":
        descs.insert(0, DOT)
    return descs


def render_custom(card: dict, grows: list[dict], effects: dict, triggers: dict, enchants: dict) -> dict:
    """The card with these grow effects applied: {lines, flags, stamina, force_stamina, cost, gaps}. `gaps` lists
    each grow effect the text has no place for (the variant is then left out by card_customs)."""
    descs = list(card.get("produceDescriptions") or [])
    stamina, force = card.get("stamina", 0), card.get("forceStamina", 0)
    cost_type, cost = card.get("costType") or "", card.get("costValue", 0)
    value: dict[tuple[str, str], int] = {}     # (placeholder, label type) → delta
    pct: dict[str, int] = {}                   # origin effect type → ‰ delta
    count, cost_delta, gaps, used = 0, 0, [], set()
    initial = drop_once = False
    replace_e: dict[str, list] = {}            # origin effect id → new pieces
    replace_t: dict[str, list] = {}            # origin trigger id → new pieces
    added: list[list] = []
    for g in grows:
        t = g["effectType"].replace("ProduceCardGrowEffectType_", "")
        v = g.get("value", 0)
        if t in VALUE_GROW:
            ph, lab, sign = VALUE_GROW[t]
            value[(ph, lab)] = value.get((ph, lab), 0) + sign * v
        elif t in PCT_GROW:
            pct[PCT_GROW[t]] = pct.get(PCT_GROW[t], 0) + v
        elif t in ("LessonCountAdd", "LessonCountReduce"):
            count += v if t.endswith("Add") else -v
        elif t in COST_GROW:
            ct, sign = COST_GROW[t]
            if ct != cost_type:
                gaps.append(f"{t}: the card's cost is {cost_type or 'none'}")
            cost_delta += sign * v
        elif t == "CostReduce":
            stamina = max(0, stamina - v)
        elif t == "CostAdd":
            stamina += v
        elif t == "CostPenetrateReduce":
            force = max(0, force - v)
        elif t == "CostPenetrateAdd":
            force += v
        elif t == "InitialAdd":
            initial = True
        elif t == "PlayMovePositionTypeChange":
            drop_once = g.get("playMovePositionType", "").endswith("Grave") or "grave" in g["id"]
            if not drop_once:
                gaps.append(f"{t}: {g.get('playMovePositionType')}")
        elif t == "EffectAdd":
            e = effects.get(g.get("playProduceExamEffectId"))
            if e is None:
                gaps.append(f"{t}: no effect {g.get('playProduceExamEffectId')}")
            else:
                added.append(_with_dot(e.get("customizeProduceDescriptions") or e.get("produceDescriptions")))
        elif t == "EffectChange":
            e = effects.get(g.get("playProduceExamEffectId"))
            if e is None or not g.get("targetPlayProduceExamEffectIds"):
                gaps.append(f"{t}: {g['id']}")
            else:
                for old in g["targetPlayProduceExamEffectIds"]:
                    replace_e[old] = _with_dot(e.get("customizeProduceDescriptions") or e.get("produceDescriptions"))
        elif t in ("PlayTriggerChange", "PlayEffectTriggerChange"):
            new = triggers.get(g.get("playProduceExamTriggerId") or g.get("playEffectProduceExamTriggerId"))
            olds = g.get("targetPlayEffectProduceExamTriggerIds") or []
            if t == "PlayTriggerChange" and not olds and card.get("playProduceExamTriggerId"):
                olds = [card["playProduceExamTriggerId"]]
            key = "playProduceDescriptions" if t == "PlayTriggerChange" else "playEffectProduceDescriptions"
            if new is None or not olds:
                gaps.append(f"{t}: {g['id']}")
            else:
                for old in olds:
                    replace_t[old] = list(new.get(key) or new.get("produceDescriptions") or [])
        elif t == "CardStatusEnchantChange":
            en = enchants.get(g.get("produceCardStatusEnchantId"))
            if en is None:
                gaps.append(f"{t}: {g['id']}")
            else:
                added.append(_with_dot(en.get("produceDescriptions")))
        else:
            gaps.append(f"{t}: not modelled")
    out: list[dict] = []
    label, label_origin, done_e, done_t = "", None, set(), set()
    for d in descs:
        o_e, o_t = d.get("originProduceExamEffectId") or "", d.get("originProduceExamTriggerId") or ""
        if o_e in replace_e:
            if o_e not in done_e:
                out += replace_e[o_e]
                done_e.add(o_e)
                used.add(("E", o_e))
            continue
        if o_t in replace_t:
            if o_t not in done_t:
                out += replace_t[o_t]
                done_t.add(o_t)
                used.add(("T", o_t))
            continue
        if o_e != label_origin:
            label, label_origin = "", o_e
        kind = d.get("produceDescriptionType", "")
        if kind == "ProduceDescriptionType_ProduceExamEffectType":
            label = (d.get("examEffectType") or "").replace(E_, "")
        et = (d.get("examDescriptionType") or "").replace("ExamDescriptionType_", "")
        if et in ("CustomizeEffectValue1", "CustomizeTurn") and (et, label) in value and d.get("text"):
            used.add((et, label))
            d = {**d, "text": _num(int(d["text"]) + value[(et, label)])}
        elif et == "CustomizeEffectValuePercent1" and o_e:
            etype = ((effects.get(o_e) or {}).get("effectType") or "").replace(E_, "")
            if etype in pct:
                used.add(("pct", etype))
                d = {**d, "text": _num((d.get("effectValue1", 0) + pct[etype]) / 10)}
        elif et == "CustomizeLessonCountAdd" and count and (
            label == "ExamLesson" or ((effects.get(o_e) or {}).get("effectType") or "").startswith(f"{E_}ExamLesson")
        ):
            used.add(("count",))
            n = max(1, (effects.get(o_e) or {}).get("effectCount") or 1) + count
            d = {**d, "text": f"({n}回)" if n > 1 else ""}
        elif et == "CustomizeCostValue" and cost_delta:
            used.add(("cost",))
            d = {**d, "text": _num(max(0, int(d.get("text") or cost) + cost_delta))}
        elif et == "CustomizeInitialAdd" and initial:
            d = _desc(INITIAL_TEXT)
        elif et == "CustomizeEffectAdd" and added:
            for a in added:
                out += a
            added = []
        elif kind == "ProduceDescriptionType_ProduceDescription" and d.get("targetId") == \
                "Label_ProduceCardMovePositionType_Lost" and drop_once:
            continue
        out.append(d)
    for a in added:   # a card with no CustomizeEffectAdd piece: at the end
        out += a
    for k in value:
        if k not in used:
            gaps.append(f"{k[0]} after {k[1]}: no such number")
    for k in pct:
        if ("pct", k) not in used:
            gaps.append(f"{k} %: no such number")
    if count and ("count",) not in used:
        gaps.append("LessonCount: no パラメータ effect")
    if cost_delta and ("cost",) not in used:
        gaps.append("cost: no cost number")
    lines, flags = text_lines(out)
    flags = set(flags) | ({"start_in_hand"} if card.get("isInitial") or initial else set())
    return {"lines": lines, "flags": sorted(flags), "stamina": stamina, "force_stamina": force,
            "cost": [cost_type.replace("ExamCostType_", ""), max(0, cost + cost_delta)]
            if cost_type and not cost_type.endswith("Unknown") else None, "gaps": gaps}


def _picks(levels: list[int], most: int):
    """Every pick of levels (0 = option not taken), at least one taken, at most `most` levels in all."""
    def rec(i, left):
        if i == len(levels):
            yield []
            return
        for k in range(0, min(levels[i], left) + 1):
            for rest in rec(i + 1, left - k):
                yield [k] + rest
    for p in rec(0, most):
        if any(p):
            yield p


def card_customs(tables: dict[str, list]) -> dict[str, dict]:
    """name → the card's customisation options and every pick rendered (upgrade 0 and 1; a card without options
    is {id, upgrade, options: []}, which says it cannot be customised):
    {id, upgrade, max, lines (the plain card), flags, stamina, force_stamina, cost,
     options: [{id, label, points: [per level], grow: [[grow type, value] per level]}],
     variants: [{picks: [level per option], lines, flags, stamina, force_stamina, cost}],
     gaps: ["<picks>: <what the renderer could not place>"]}"""
    need = ("ProduceCardCustomize", "ProduceCardGrowEffect", "ProduceExamEffect", "ProduceExamTrigger",
            "ProduceCardStatusEnchant", "ProduceDescriptionProduceCardGrowEffect")
    if any(t not in tables for t in need):
        return {}
    rows: dict[str, list] = {}
    for r in tables["ProduceCardCustomize"]:
        rows.setdefault(r["id"], []).append(r)
    grow = {g["id"]: g for g in tables["ProduceCardGrowEffect"]}
    effects = {e["id"]: e for e in tables["ProduceExamEffect"]}
    triggers = {t["id"]: t for t in tables["ProduceExamTrigger"]}
    enchants = {c["id"]: c for c in tables["ProduceCardStatusEnchant"]}
    names = {d["type"].replace("ProduceCardGrowEffectType_", ""): (d.get("produceCardCustomizeDescription") or
             d.get("name") or "").replace("\\n", "") for d in tables["ProduceDescriptionProduceCardGrowEffect"]}
    out: dict[str, dict] = {}
    for c in tables["ProduceCard"]:
        if c.get("upgradeCount", 0) > 1 or c["name"] in out:
            continue
        if not c.get("produceCardCustomizeIds"):
            out[c["name"]] = {"id": c["id"], "upgrade": c.get("upgradeCount", 0), "options": []}
            continue
        options = []
        for cid in c["produceCardCustomizeIds"]:
            lv = sorted(rows.get(cid, []), key=lambda r: r["customizeCount"])
            if not lv:
                continue
            gl = [[grow[g] for g in r.get("produceCardGrowEffectIds") or [] if g in grow] for r in lv]
            label = lv[0].get("description") or "・".join(
                names.get(g["effectType"].replace("ProduceCardGrowEffectType_", ""), "") for g in gl[0])
            options.append({"id": cid, "label": label.replace("\\n", ""), "points": [r.get("producePoint", 0) for r in lv],
                            "grow": [[[g["effectType"].replace("ProduceCardGrowEffectType_", ""), g.get("value", 0)]
                                      for g in x] for x in gl], "_grow": gl})
        if not options:
            continue
        plain = render_custom(c, [], effects, triggers, enchants)
        variants, gaps = [], []
        for p in _picks([len(o["points"]) for o in options], max(1, c.get("maxCustomizeCount") or 1)):
            gs = [g for o, k in zip(options, p) if k for g in o["_grow"][k - 1]]
            v = render_custom(c, gs, effects, triggers, enchants)
            if v.pop("gaps"):
                gaps.append(f"{p}: {'; '.join(render_custom(c, gs, effects, triggers, enchants)['gaps'])}")
                continue
            variants.append({"picks": p, **v})
        for o in options:
            o.pop("_grow")
        plain.pop("gaps")
        out[c["name"]] = {"id": c["id"], "upgrade": c.get("upgradeCount", 0), "max": c.get("maxCustomizeCount") or 1,
                          **plain, "options": options, "variants": variants, "gaps": gaps}
    return out


def exam_configs(tables: dict[str, list]) -> dict[str, dict]:
    """The road's exam configs (gk.exam.stagepct), keyed "<Vo>_<Da>_<Vi>-<VoEx>_<DaEx>_<ViEx>": the battle config
    id without its tower prefix and turn count, since the turn variants share criteria and curve. Each is
    {criteria [Vo, Da, Vi], curve [[parameter, Vo‰, Da‰, Vi‰], …] by parameter}."""
    curves: dict[str, list] = {}
    for r in tables["ProduceExamBattleScoreConfig"]:
        curves.setdefault(r["id"], []).append([r.get("parameter", 0)] + [r.get(f"{s}Permil", 0) for s in STATS])
    out: dict[str, dict] = {}
    for c in tables["ProduceExamBattleConfig"]:
        m = BATTLE.match(c["id"])
        if not m:
            continue
        cfg = {"criteria": [c.get(s, 0) for s in STATS],
               "curve": sorted(curves.get(c["produceExamBattleScoreConfigId"], []))}
        if out.setdefault(m["key"], cfg) != cfg:
            raise ValueError(f"{c['id']}: criteria or curve differ from another turn count's")
    return out


def _summarize_produce_effect(eff: dict) -> dict:
    """Convert a ProduceEffect row into a compact structured summary for event choice ranking."""
    raw = (eff.get("produceEffectType") or "").replace("ProduceEffectType_", "")
    eid = eff.get("id") or ""
    lo, hi = eff.get("effectValueMin", 0), eff.get("effectValueMax", 0)
    if raw == "VocalAddition":
        return {"type": "stat_gain", "stat": "vo", "min": lo, "max": hi, "raw_type": raw}
    if raw == "DanceAddition":
        return {"type": "stat_gain", "stat": "da", "min": lo, "max": hi, "raw_type": raw}
    if raw == "VisualAddition":
        return {"type": "stat_gain", "stat": "vi", "min": lo, "max": hi, "raw_type": raw}
    if raw == "StaminaRecoverMultiple":
        return {"type": "stamina_recover_pct", "pct": round(lo / 10, 1), "min": lo, "max": hi, "raw_type": raw}
    if raw == "StaminaRecoverFix":
        return {"type": "stamina_recover_flat", "min": lo, "max": hi, "raw_type": raw}
    if raw == "StaminaReduceFix":
        return {"type": "stamina_cost_flat", "min": lo, "max": hi, "raw_type": raw}
    if raw == "ProducePointAddition":
        return {"type": "p_point_gain", "min": lo, "max": hi, "raw_type": raw}
    if raw == "ProducePointReduceFix":
        return {"type": "p_point_cost", "min": lo, "max": hi, "raw_type": raw}
    if raw in ("ProduceCardChange", "ProduceCardChangeUpgrade", "ProduceCardChangeSelect"):
        fam = next((f for f in ("lesson_buff", "parameter_buff", "review", "card_play_aggressive",
                                "concentration", "full_power") if f in eid), None)
        return {"type": "card_change", "count": lo or 1, "family": fam, "upgraded": "Upgrade" in raw,
                "raw_type": raw}
    if raw in ("ProduceReward", "ProduceRewardSet"):
        if "drink" in eid:
            return {"type": "drink_select", "min_rarity": "SR" if "produce-006" in eid else None,
                    "raw_type": raw, "id": eid}
        fam = next((f for f in ("lesson_buff", "parameter_buff", "review", "card_play_aggressive",
                                "concentration", "full_power") if f in eid), None)
        if fam or "card" in eid:
            return {"type": "card_select", "family": fam, "raw_type": raw, "id": eid}
        return {"type": "reward", "raw_type": raw, "id": eid}
    return {"type": raw.lower() or "unknown", "min": lo, "max": hi, "raw_type": raw, "id": eid}


def produce_hajime_legend(tables: dict[str, list]) -> dict:
    """Compile static masterdata for 定期公演『初』 レジェンド (produce-006)."""
    need = ("Produce", "ProduceGroup", "ProduceSetting", "ProduceGrade", "ProduceStepLesson",
            "ProduceStepLessonLevel", "ProduceStepAuditionDifficulty", "ProduceStepEventDetail",
            "ProduceStepEventSuggestion", "ProduceEffect", "ProduceLegendProduceCard", "IdolCard", "Character")
    if any(t not in tables for t in need):
        return {}
    produces = {r["id"]: r for r in tables["Produce"]}
    groups = {r["id"]: r for r in tables["ProduceGroup"]}
    settings_map = {r["id"]: r for r in tables["ProduceSetting"]}
    p6 = produces.get(HAJIME_LEGEND_ID)
    if not p6:
        return {}
    grp = groups.get(HAJIME_GROUP_ID) or {}
    pset = settings_map.get(p6.get("produceSettingId", "")) or {}

    # Card / item name lookup (upgrade 0 preferred).
    card_names: dict[str, str] = {}
    for c in tables.get("ProduceCard") or []:
        if c["id"] not in card_names or c.get("upgradeCount", 0) == 0:
            card_names[c["id"]] = c["name"]
    item_names = {i["id"]: i["name"] for i in (tables.get("ProduceItem") or [])}

    # Rank thresholds from ProduceGrade (produce_group-001).
    rank_thresholds = [
        {"grade": GRADE_LABELS.get(r["grade"], r["grade"].replace("ResultGrade_", "")), "threshold": r["threshold"]}
        for r in sorted(
            (r for r in tables["ProduceGrade"] if r.get("produceGroupId") == HAJIME_GROUP_ID),
            key=lambda x: x["threshold"],
        )
    ]

    # Legend skill card pools per plan family.
    legend_cards: dict[str, list[dict]] = {}
    for r in tables["ProduceLegendProduceCard"]:
        if r.get("produceId") != HAJIME_LEGEND_ID:
            continue
        fam, _ = EXAM_EFFECT_FAMILIES.get(r.get("examEffectType", ""), (r.get("examEffectType", ""), ""))
        legend_cards[fam] = [{"id": cid, "name": card_names.get(cid, cid)} for cid in (r.get("produceCardIds") or [])]

    # Challenge P-item slots: per exam family, the three slots each take only their own group's items
    # (ProduceChallengeSlot.number → ProduceItemChallengeGroup), with the item's 通常・SPレッスン上限 +N.
    challenge_groups: dict[str, list[dict]] = {}
    for r in tables.get("ProduceItemChallengeGroup") or []:
        if r.get("produceItemId"):
            challenge_groups.setdefault(r["id"], []).append(
                {"id": r["produceItemId"], "name": item_names.get(r["produceItemId"], r["produceItemId"]),
                 "lesson_limit_up": r.get("lessonLimitUpScore", 0)})
    challenge_slots: dict[str, list[dict]] = {}
    for r in sorted(tables.get("ProduceChallengeSlot") or [], key=lambda x: (x["id"], x.get("number", 0))):
        if r.get("produceId") != HAJIME_LEGEND_ID:
            continue
        fam = r["id"].removeprefix("challenge_slot-exam_")
        challenge_slots.setdefault(fam, []).append(
            {"number": r.get("number", 0), "items": challenge_groups.get(r.get("produceItemChallengeGroupId", ""), [])})

    scenario = {
        "id": p6["id"],
        "group_id": HAJIME_GROUP_ID,
        "group_name": grp.get("name", "定期公演『初』"),
        "name": p6.get("name", "レジェンド"),
        "total_weeks": p6.get("steps", 18),
        "midterm_week": 10,
        "final_week": p6.get("steps", 18),
        "stat_cap": p6.get("idolCardParameterGrowthLimit", 3000),
        "ap_cost": p6.get("actionPointQuantity", 20),
        "max_refresh_count": p6.get("maxRefreshCount", 4),
        "base_step_level": p6.get("baseStepLevel", 5),
        "settings": {
            "initial_produce_point": pset.get("initialProducePoint", 0),
            "drink_limit": pset.get("produceDrinkPossessLimit", 3),
            "drink_max_limit": pset.get("produceDrinkPossessMaxLimit", 4),
            "refresh_stamina_recovery_permil": pset.get("refreshStaminaRecoveryPermil", 700),
            "step_skip_stamina_recovery_permil": pset.get("stepSkipStaminaRecoveryPermil", 250),
            "before_audition_refresh_stamina_recovery_permil": pset.get("beforeAuditionRefreshStaminaRecoveryPermil", 700),
            "customize_card_count": pset.get("customizeProduceCardCount", 2),
            "step_customize_alert_p_point": pset.get("stepCustomizeStartAlertProducePointThreshold", 49),
            "exam_start_alert_stamina": pset.get("examStartAlertStaminaThreshold", 10),
            "continue_count": pset.get("continueCount", 3),
            "max_legend_card_count": pset.get("maxLegendProduceCardCount", 1),
            "interval_upgrade_card_count": pset.get("stepIntervalUpgradeProduceCardCount", 1),
            "interval_customize_card_count": pset.get("stepIntervalCustomizeProduceCardCount", 2),
        },
        "rank_thresholds": rank_thresholds,
        "legend_cards": legend_cards,
        "challenge_slots": challenge_slots,
    }

    schedule = [
        {"week": w, "phase": ph, "steps": list(steps), "labels": list(labels),
         "lesson_tier": tier, "exam_kind": exam, "event_phase": eph}
        for w, ph, steps, labels, tier, exam, eph in HAJIME_LEGEND_SCHEDULE
    ]

    # Lessons: ProduceStepLesson + ProduceStepLessonLevel + lesson gimmicks.
    level_by_id = {r["id"]: r for r in tables["ProduceStepLessonLevel"]}
    lesson_gimmicks: dict[str, list[dict]] = {}
    exam_gimmicks: dict[str, list[dict]] = {}
    for g in tables.get("ProduceExamGimmickEffectGroup") or []:
        gid = g["id"]
        if "produce_006" not in gid:
            continue
        lines, _ = text_lines(g.get("produceDescriptions") or [])
        cond = g.get("fieldStatusType", "").replace("ProduceExamFieldStatusType_", "")
        ev = {"turn": g["startTurn"], "priority": g["priority"], "positive": bool(g.get("isPositive")),
              "cond": [cond, g.get("fieldStatusValue", 0)] if cond != "Unknown" else None,
              "text": "".join(lines)}
        if m := HAJIME_GIMMICK_LESSON_RE.match(gid):
            lesson_gimmicks.setdefault(m["fam"], []).append(ev)
        else:
            exam_gimmicks.setdefault(gid, []).append(ev)
    for evs in (*lesson_gimmicks.values(), *exam_gimmicks.values()):
        evs.sort(key=lambda e: (e["turn"], e["priority"]))

    by_family: dict[str, dict] = {}
    tiers: dict[str, dict] = {}
    for r in sorted(tables["ProduceStepLesson"], key=lambda x: x["id"]):
        m = HAJIME_LESSON_RE.match(r["id"])
        if not m:
            continue
        lv = level_by_id.get(r["produceStepLessonLevelId"]) or {}
        fam, kind, tier = m["fam"], m["kind"], int(m["tier"])
        tier_key = str(tier)
        entry = {
            "id": r["id"],
            "name": r["name"],
            "turns": lv.get("limitTurn", 8),
            "clear_score": lv.get("successThreshold", 0),
            "perfect_score": lv.get("resultTargetValueLimit", 0),
        }
        frec = by_family.setdefault(fam, {"normal": {}, "sp": {}, "gimmicks": lesson_gimmicks.get(fam, [])})
        frec[kind][tier_key] = entry
        trec = tiers.setdefault(tier_key, {
            "tier": tier, "week": HAJIME_LESSON_WEEKS.get(tier), "name": r["name"], "turns": entry["turns"],
        })
        trec[kind] = {
            "clear_score": entry["clear_score"],
            "perfect_score": entry["perfect_score"],
            "stamina_cost": 0,
            "stat_gain_clear": entry["clear_score"],
            "stat_gain_perfect": entry["perfect_score"],
            "overflow_split": "equal_all_three",
            "p_point_gain": 0,
        }
    lessons = {"tiers": tiers, "by_family": by_family}

    # Exams: ProduceExamBattleConfig, ProduceExamBattleScoreConfig, ProduceExamBattleNpcGroup,
    # ProduceStepAuditionDifficulty for produce-006.
    curves: dict[str, list] = {}
    for r in tables.get("ProduceExamBattleScoreConfig") or []:
        if "produce_006" in r["id"]:
            curves.setdefault(r["id"], []).append([r.get("parameter", 0)] + [r.get(f"{s}Permil", 0) for s in STATS])
    for pts in curves.values():
        pts.sort()

    battle_configs: dict[str, dict] = {}
    for c in tables.get("ProduceExamBattleConfig") or []:
        cid = c["id"]
        if "produce_006" not in cid:
            continue
        vo, da, vi = c.get("vocal", 0), c.get("dance", 0), c.get("visual", 0)
        tot = vo + da + vi or 1
        scid = c.get("produceExamBattleScoreConfigId", "")
        battle_configs[cid] = {
            "kind": "midterm" if cid.endswith("_mid") else "final",
            "turns": c.get("turn", 0),
            "criteria": {"vo": vo, "da": da, "vi": vi},
            "weights": {"vo": round(vo / tot, 4), "da": round(da / tot, 4), "vi": round(vi / tot, 4)},
            "score_config_id": scid,
            "curve": curves.get(scid, []),
        }

    rivals: dict[str, list[dict]] = {}
    for n in tables.get("ProduceExamBattleNpcGroup") or []:
        if "produce_006" in n["id"]:
            rivals.setdefault(n["id"], []).append(
                {"place": n["number"], "min": n["scoreMin"], "max": n["scoreMax"]}
            )
    for rs in rivals.values():
        rs.sort(key=lambda x: x["place"])

    auditions: dict[str, dict] = {}
    for a in tables["ProduceStepAuditionDifficulty"]:
        if a.get("produceId") != HAJIME_LEGEND_ID:
            continue
        st = a.get("stepType", "")
        kind = "midterm" if st == "ProduceStepType_AuditionMid1" else "final" if st == "ProduceStepType_AuditionFinal" else st
        auditions.setdefault(a["id"], {})[kind] = {
            "rank_threshold": a.get("rankThreshold", 3),
            "parameter_baseline": a.get("parameterBaseLine", 0),
            "base_score": a.get("baseScore", 0),
            "battle_config_id": a.get("produceExamBattleConfigId", ""),
            "npc_group_id": a.get("produceExamBattleNpcGroupId", ""),
            "gimmick_group_id": a.get("produceExamGimmickEffectGroupId", ""),
        }
    exams = {
        "battle_configs": battle_configs,
        "gimmicks": exam_gimmicks,
        "rivals": rivals,
        "auditions": auditions,
    }

    # Consult (相談) & 特別指導 costs.
    consult = {
        "upgrade": {"base_cost": 100, "step_cost": 25, "max_per_visit": 1},
        "delete": {"base_cost": 100, "step_cost": 25, "max_per_visit": 1},
        "customize": {
            "max_per_visit": pset.get("customizeProduceCardCount", 2),
            "alert_p_point_threshold": pset.get("stepCustomizeStartAlertProducePointThreshold", 49),
            "interval_upgrade_count": pset.get("stepIntervalUpgradeProduceCardCount", 1),
            "interval_customize_count": pset.get("stepIntervalCustomizeProduceCardCount", 2),
        },
        "card_prices": {"R": 50, "SR": 85, "SSR": 140},
        "drink_prices": {"R": 30, "SR": 50, "SSR": 80},
        "refresh_stamina_recovery_permil": pset.get("refreshStaminaRecoveryPermil", 700),
    }

    # Event choice outcomes (ProduceStepEventDetail + ProduceStepEventSuggestion + ProduceEffect for produce_006).
    eff_by_id = {e["id"]: e for e in tables["ProduceEffect"]}
    p6_sug_ids = {
        sid
        for det in tables["ProduceStepEventDetail"]
        if "produce_006" in det["id"]
        for sid in (det.get("produceStepEventSuggestionIds") or [])
    }
    suggestions: list[dict] = []
    for s in sorted(tables["ProduceStepEventSuggestion"], key=lambda x: x["id"]):
        sid = s["id"]
        if sid not in p6_sug_ids and "produce_006" not in sid:
            continue
        lines, _ = text_lines(s.get("produceDescriptions") or [])
        m = HAJIME_SUGGESTION_RE.match(sid)
        prob = s.get("successProbabilityPermyriad", 0)
        always_ok = bool(s.get("alwaysSuccessful", True))
        effects = [_summarize_produce_effect(eff_by_id[eid]) for eid in (s.get("produceEffectIds") or []) if eid in eff_by_id]
        suggestions.append({
            "id": sid,
            "kind": m["kind"] if m else "other",
            "phase": m["phase"] if m else None,
            "plan": PLAN_CODE_TO_JP.get(m["plan"], "") if m else "",
            "stat": STAT_KEY_MAP.get(m["stat"]) if (m and m["stat"]) else None,
            "action": m["action"] if m else None,
            "p_point_cost": s.get("producePoint", 0),
            "stamina_cost": s.get("stamina", 0),
            "always_successful": always_ok,
            "success_rate": 1.0 if always_ok or not prob else round(prob / 10000, 4),
            "text": " / ".join(lines),
            "lines": lines,
            "effects": effects,
        })
    events = {"suggestions": suggestions}

    # IdolCard lookup: plan, specialty, Vo/Da/Vi bias, signature card & P-item, audition difficulty link.
    char_names = {c["id"]: f"{c.get('lastName', '')}{c.get('firstName', '')}" for c in tables["Character"]}
    idols: dict[str, dict] = {}
    for ic in sorted(tables["IdolCard"], key=lambda x: x["id"]):
        cid = ic["characterId"]
        cname = char_names.get(cid, cid)
        fam, spec = EXAM_EFFECT_FAMILIES.get(ic.get("examEffectType", ""), ("", ""))
        base = {"vo": ic.get("produceVocal", 0), "da": ic.get("produceDance", 0), "vi": ic.get("produceVisual", 0)}
        growth = {
            "vo": ic.get("produceVocalGrowthRatePermil", 0),
            "da": ic.get("produceDanceGrowthRatePermil", 0),
            "vi": ic.get("produceVisualGrowthRatePermil", 0),
        }
        bias = sorted(("vo", "da", "vi"), key=lambda k: (-growth[k], -base[k]))
        sig_card_id = ic.get("produceCardId") or ""
        sig_item_id = ic.get("beforeProduceItemId") or ""
        sig_item_up_id = ic.get("afterProduceItemId") or ""
        idols[ic["id"]] = {
            "id": ic["id"],
            "character_id": cid,
            "character_name": cname,
            "card_name": ic.get("name", ""),
            "full_name": f"{cname}【{ic.get('name', '')}】",
            "rarity": (ic.get("rarity") or "").replace("IdolCardRarity_", "").upper(),
            "plan": PLANS.get(ic.get("planType"), ""),
            "specialty": spec,
            "family": fam,
            "base_stats": base,
            "growth_rate_permil": growth,
            "stat_bias": bias,
            "stamina": ic.get("produceStamina", 0),
            "signature_card_id": sig_card_id,
            "signature_card_name": card_names.get(sig_card_id, ""),
            "signature_item_id": sig_item_id,
            "signature_item_name": item_names.get(sig_item_id, ""),
            "signature_item_upgraded_id": sig_item_up_id,
            "signature_item_upgraded_name": item_names.get(sig_item_up_id, ""),
            "audition_difficulty_id": ic.get("produceStepAuditionDifficultyId") or "",
        }

    return {
        "scenario": scenario,
        "schedule": schedule,
        "lessons": lessons,
        "exams": exams,
        "consult": consult,
        "events": events,
        "idols": idols,
    }


SUPPORT_TYPES = {"Vocal": "vo", "Dance": "da", "Visual": "vi", "Assist": "assist"}
SUPPORT_SKILL_TABLES = ("SupportCardProduceSkillLevelVocal", "SupportCardProduceSkillLevelDance",
                        "SupportCardProduceSkillLevelVisual", "SupportCardProduceSkillLevelAssist")


def _rarity(raw: str, prefix: str) -> str:
    return (raw or "").replace(prefix, "").upper()


def _skill_text(skill: dict) -> str:
    lines, _ = text_lines(skill.get("produceDescriptions") or [])
    return " / ".join(lines)


def _effect_summary(eff: dict | None, names: dict[str, tuple[str, str]]) -> dict:
    """A ProduceEffect row → {type, min, max, rewards [{kind, id, name}], search, pick} (what a skill or event does)."""
    if not eff:
        return {"type": "unknown"}
    out = {"type": (eff.get("produceEffectType") or "").replace("ProduceEffectType_", ""),
           "min": eff.get("effectValueMin", 0), "max": eff.get("effectValueMax", 0)}
    rewards = []
    for r in eff.get("produceRewards") or []:
        kind = (r.get("resourceType") or "").replace("ProduceResourceType_", "").replace("ResourceType_", "").lower()
        rid = r.get("resourceId") or ""
        rewards.append({"kind": kind, "id": rid, "name": names.get(rid, ("", ""))[0]})
    if rewards:
        out["rewards"] = rewards
    if eff.get("produceCardSearchId"):
        out["search"] = eff["produceCardSearchId"]
    if eff.get("pickCountMax"):
        out["pick"] = [eff.get("pickCountMin", 0), eff["pickCountMax"]]
    return out


def _id_names(tables: dict[str, list]) -> dict[str, tuple[str, str]]:
    names: dict[str, tuple[str, str]] = {}
    for t, kind in (("ProduceCard", "card"), ("ProduceItem", "item"), ("ProduceDrink", "drink")):
        for r in tables.get(t) or []:
            names.setdefault(r["id"], (r.get("name") or "", kind))
    return names


def support_catalog(tables: dict[str, list]) -> dict:
    """Support card catalog (supports.json): every card with its type / plan / rarity, level caps per limit
    break, the per-level passive skills (stat %, SP-lesson rate, initial bonuses, ...) and its events (stat
    gains, skill-card / P-item rewards, upgrades). Per-instance data (level, limit breaks, owned) is not here:
    it comes from the inventory scrape."""
    names = _id_names(tables)
    effects = {e["id"]: e for e in tables["ProduceEffect"]}
    skills = {(s["id"], s["level"]): s for s in tables["ProduceSkill"] if s["id"].startswith("p_support_skill")}
    filters: dict = {}
    for f in tables["SupportCardProduceSkillFilter"]:
        for et in f.get("produceEffectTypes") or []:
            for tr in f.get("produceTriggerIds") or []:
                filters.setdefault((et, tr), f["title"])
    by_card: dict[str, dict[str, list]] = {}
    for t in SUPPORT_SKILL_TABLES:
        for r in tables[t]:
            by_card.setdefault(r["supportCardId"], {}).setdefault(r["produceSkillId"], []).append(r)
    limits: dict[str, list[int]] = {}
    for r in sorted(tables["SupportCardLevelLimit"], key=lambda x: x["levelLimit"]):
        limits.setdefault(r["id"], []).append(r["levelLimit"])
    details = {d["id"]: d for d in tables["ProduceStepEventDetail"] if d.get("supportCardId")}
    events: dict[str, list] = {}
    for ev in sorted(tables["ProduceEventSupportCard"], key=lambda x: (x["supportCardId"], x["number"])):
        d = details.get(ev["produceStepEventDetailId"]) or {}
        lines, _ = text_lines(d.get("produceDescriptions") or [])
        events.setdefault(ev["supportCardId"], []).append({
            "number": ev["number"], "card_level": ev["supportCardLevel"], "detail_id": ev["produceStepEventDetailId"],
            "primary": d.get("suggestionType") == "ProduceEventSuggestionType_Primary",
            "text": " ".join(lines),
            "effects": [_effect_summary(effects.get(e), names) for e in d.get("produceEffectIds") or []]})
    supports = []
    for c in tables["SupportCard"]:
        sk = []
        for sid, rows in by_card.get(c["id"], {}).items():
            rows.sort(key=lambda r: r["produceSkillLevel"])
            levels = []
            for r in rows:
                s = skills.get((sid, r["produceSkillLevel"])) or {}
                levels.append({"skill_level": r["produceSkillLevel"], "card_level": r["supportCardLevel"],
                               "text": _skill_text(s),
                               "effect": _effect_summary(effects.get(s.get("produceEffectId1") or ""), names),
                               "rate_permil": s.get("activationRatePermil1", 0), "count": s.get("activationCount", 0)})
            first = skills.get((sid, rows[0]["produceSkillLevel"])) or {}
            et = (effects.get(first.get("produceEffectId1") or "") or {}).get("produceEffectType")
            sk.append({"skill_id": sid, "order": rows[0]["order"], "kind": filters.get((et, first.get("produceTriggerId1")), ""),
                       "trigger": (first.get("produceTriggerId1") or "").replace("p_trigger-", ""), "levels": levels})
        sk.sort(key=lambda x: x["order"])
        lim = limits.get(c["supportCardLevelLimitId"], [])
        rarity = _rarity(c["rarity"], "SupportCardRarity_")
        typ = SUPPORT_TYPES.get(c["type"].replace("SupportCardType_", ""), c["type"])
        supports.append({
            "id": c["id"], "name": c["name"], "rarity": rarity, "type": typ,
            "plan": PLANS.get(c["planType"], c["planType"]), "character_ids": c.get("characterIds") or [],
            "level_exp_id": c["supportCardLevelId"], "level_caps": lim, "max_level": lim[-1] if lim else 0,
            "limited": bool(c.get("isLimited")), "free": bool(c.get("isFree")), "order": c.get("order", 0),
            "upgrade_permil": c.get("produceCardUpgradePermil", 0),
            "lines": [f"{typ} {rarity}"] + [x["levels"][-1]["text"] for x in sk if x["levels"]],
            "skills": sk, "events": events.get(c["id"], [])})
    exp: dict[str, list] = {}
    for r in tables["SupportCardLevel"]:
        exp.setdefault(r["id"], []).append([r["level"], r["totalExp"]])
    bonus: dict[str, dict] = {}
    for r in tables["SupportCardBonus"]:
        bonus.setdefault(_rarity(r["rarity"], "SupportCardRarity_"), {})[str(r["level"])] = r["bonusPermyriad"]
    return {"supports": supports, "level_bonus_permyriad": bonus, "level_exp": exp, "level_caps": limits}


def memory_catalog(tables: dict[str, list]) -> dict:
    """Memory catalog (memories.json): the fixed part of memory (思い出) masterdata. A player's memory is generated
    by a produce; its instance data (idol card, stats, the carried skill cards / P-items, which abilities it
    rolled and at what level) is NOT here and comes from the inventory scrape. Fixed here:
      abilities  every MemoryAbility the game can roll (text, effect, rating points, plan / produce-group limits);
      gifts      the pre-made memories (MemoryGift: tutorial / event / H.I.F) with their full contents;
      tags       the memory tag names; groups: produce_group id → name."""
    names = _id_names(tables)
    skills = {(s["id"], s["level"]): s for s in tables["ProduceSkill"] if s["id"].startswith("p_memory_skill")}
    effects = {e["id"]: e for e in tables["ProduceEffect"]}
    groups = {g["id"]: g["name"] for g in tables["ProduceGroup"]}
    idols = {i["id"]: i for i in tables.get("IdolCard") or []}
    abilities = []
    for a in tables["MemoryAbility"]:
        s = skills.get((a["skillId"], a["level"])) or skills.get((a["skillId"], 1)) or {}
        text = _skill_text(s)
        abilities.append({
            "id": a["id"], "name": text, "level": a["level"], "plan": PLANS.get(s.get("planType"), "フリー"),
            "rarity": _rarity(s.get("rarity", ""), "SkillRarity_"), "evaluation": a.get("evaluation", 0),
            "skill_id": a["skillId"], "trigger": (s.get("produceTriggerId1") or "").replace("p_trigger-", ""),
            "rate_permil": s.get("activationRatePermil1", 0),
            "effect": _effect_summary(effects.get(s.get("produceEffectId1") or ""), names),
            "unique_activation": bool(a.get("isUniqueActivation")),
            "produce_type": (s.get("produceType") or "").replace("ProduceType_", ""),
            "produce_group_ids": a.get("produceGroupIds") or [], "lines": [text]})

    def card_ref(c):
        return {"id": c["id"], "name": names.get(c["id"], ("", ""))[0], "upgrade_count": c.get("upgradeCount", 0),
                "customizes": c.get("customizes") or [], "free_customizes": c.get("freeCustomizes") or []}

    gifts = []
    for g in tables["MemoryGift"]:
        ic = idols.get(g.get("idolCardId") or "", {})
        gifts.append({
            "id": g["id"], "name": g["name"], "grade": (g.get("grade") or "").replace("ResultGrade_", ""),
            "idol_card_id": g.get("idolCardId") or "", "plan": PLANS.get(ic.get("planType"), "フリー"),
            "phase": (g.get("produceCardPhaseType") or "").replace("ProduceMemoryProduceCardPhaseType_", ""),
            "stats": {"vo": g.get("vocal", 0), "da": g.get("dance", 0), "vi": g.get("visual", 0),
                      "stamina": g.get("stamina", 0)},
            "produce_card": card_ref(g["produceCard"]) if g.get("produceCard") else None,
            "exam_cards": [card_ref(c) for c in g.get("examBattleProduceCards") or []],
            "exam_items": [{"id": i, "name": names.get(i, ("", ""))[0]} for i in g.get("examBattleProduceItemIds") or []],
            "abilities": [{"id": a["id"], "level": a["level"]} for a in g.get("memoryAbilities") or []],
            "lines": [g["description"]] if g.get("description") else []})
    return {"abilities": abilities, "gifts": gifts,
            "tags": {t["id"]: t["defaultName"] for t in tables["MemoryTag"]}, "groups": groups}


EXTRACTS = ("road", "cards", "items", "drinks", "customs", "produce_hajime_legend", "supports", "memories")


def build(commit: str, out: Path, refetch: bool = False, keep_yaml: bool = False) -> dict:
    """Fetch commit's tables, extract them and write <out>/{road,cards,items,drinks,customs,produce_hajime_legend}.json."""
    out.mkdir(parents=True, exist_ok=True)
    raw = data_dir() / "master" / commit / "yaml"
    fetch(commit, raw, refetch)
    with ProcessPoolExecutor(max_workers=min(len(TABLES), os.cpu_count() or 1)) as ex:
        loaded = dict(zip(TABLES, ex.map(load_yaml, [str(raw / f"{t}.yaml") for t in TABLES])))
    ext = extract(loaded)
    ext["road"] = {"commit": commit, **ext["road"]}
    if ext.get("produce_hajime_legend"):
        ext["produce_hajime_legend"] = {"commit": commit, **ext["produce_hajime_legend"]}
    for k in ("supports", "memories"):
        ext[k] = {"commit": commit, **ext[k]}
    for name, data in ext.items():
        (out / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=None) + "\n")
    if not keep_yaml:
        shutil.rmtree(raw.parent)
    return ext


def load_extract(d: Path) -> dict:
    """{name: data} of an extract directory; a missing file is {} (or [] for cards / items / drinks)."""
    out = {}
    for n in EXTRACTS:
        p = d / f"{n}.json"
        out[n] = json.loads(p.read_text()) if p.is_file() else ([] if n in ("cards", "items", "drinks") else {})
    return out


# ───────────────────────────── --update ─────────────────────────────

def _diff(old: dict, new: dict) -> tuple[list, list, list]:
    """(added, removed, changed) keys of two dicts."""
    return ([k for k in new if k not in old], [k for k in old if k not in new],
            [k for k in new if k in old and new[k] != old[k]])


def _flat(d: dict, depth: int) -> dict:
    """A nested dict flattened `depth` levels into "a/b/c" keys."""
    if depth == 0:
        return {"": d}
    out = {}
    for k, v in d.items():
        for sub, x in (_flat(v, depth - 1) if isinstance(v, dict) else {"": v}).items():
            out[f"{k}/{sub}" if sub else str(k)] = x
    return out


def _names(keys: list, limit: int = 12) -> str:
    keys = [str(k) for k in keys]
    return ", ".join(keys[:limit]) + (f" … (+{len(keys) - limit})" if len(keys) > limit else "")


def summarise(old: dict, new: dict) -> list[str]:
    """What changed between two extracts ({road, cards, items, customs}), one line per table that changed."""
    lines = []
    ro, rn = old.get("road") or {}, new.get("road") or {}
    sections = (("towers (idols)", "towers", 1), ("road schedules: stage", "schedules", 2),
                ("stage P items: stage", "stage_items", 2), ("rivals: idol/family/stage", "rivals", 3),
                ("exam configs", "exam_configs", 1))
    for label, key, depth in sections:
        a, r, c = _diff(_flat(ro.get(key) or {}, depth), _flat(rn.get(key) or {}, depth))
        if a or r or c:
            lines.append(f"{label}: +{len(a)} −{len(r)} ~{len(c)}"
                         + "".join(f"\n    {w} {_names(x)}" for w, x in (("added", a), ("removed", r), ("changed", c)) if x))
    co, cn = ro.get("constants") or {}, rn.get("constants") or {}
    if moved := sorted(set(co) | set(cn), key=str):
        moved = [k for k in moved if co.get(k) != cn.get(k)]
        if moved:
            lines.append("ExamSetting constants: " + "; ".join(f"{k} {co.get(k)!r} → {cn.get(k)!r}" for k in moved))
    keyed = (("cards", lambda c: f"{c['id']}/{c.get('upgrade', 0)}", "name"),
             ("items", lambda i: i["id"], "name"),
             ("drinks", lambda d: d["id"], "name"))
    for name, key, label in keyed:
        o = {key(x): x for x in old.get(name) or []}
        n = {key(x): x for x in new.get(name) or []}
        a, r, c = _diff(o, n)
        if a or r or c:
            lines.append(f"{name}: +{len(a)} −{len(r)} ~{len(c)}" + "".join(
                f"\n    {w} {_names([(n.get(k) or o.get(k))[label] for k in x])}"
                for w, x in (("added", a), ("removed", r), ("changed", c)) if x))
    a, r, c = _diff(old.get("customs") or {}, new.get("customs") or {})
    if a or r or c:
        lines.append(f"card customisations: +{len(a)} −{len(r)} ~{len(c)}" + "".join(
            f"\n    {w} {_names(x)}" for w, x in (("added", a), ("removed", r), ("changed", c)) if x))
    ho, hn = old.get("produce_hajime_legend") or {}, new.get("produce_hajime_legend") or {}
    if ho or hn:
        for label, o, n in (
            ("hajime legend idols", ho.get("idols") or {}, hn.get("idols") or {}),
            ("hajime legend auditions", (ho.get("exams") or {}).get("auditions") or {},
             (hn.get("exams") or {}).get("auditions") or {}),
            ("hajime legend events", {s["id"]: s for s in (ho.get("events") or {}).get("suggestions") or []},
             {s["id"]: s for s in (hn.get("events") or {}).get("suggestions") or []}),
        ):
            a, r, c = _diff(o, n)
            if a or r or c:
                lines.append(f"{label}: +{len(a)} −{len(r)} ~{len(c)}" + "".join(
                    f"\n    {w} {_names(x)}" for w, x in (("added", a), ("removed", r), ("changed", c)) if x))
    return lines or ["no change in the extract"]


def latest() -> tuple[str, str]:
    """(sha, ISO date) of gakumasu-diff's newest commit on its default branch."""
    req = urllib.request.Request(f"{API}/commits?per_page=1", headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        c = json.load(r)[0]
    return c["sha"], c["commit"]["committer"]["date"]


def commit_date(sha: str) -> str:
    req = urllib.request.Request(f"{API}/commits/{sha}", headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["commit"]["committer"]["date"]


def check_view(data: Path, staged: Path) -> Path:
    """A temporary data dir that is <data> with master/ swapped for the staged extract (symlinks), so the checks
    read the new extract and everything else as it is, while the live services keep the old one."""
    view = Path(tempfile.mkdtemp(prefix=".master-check-", dir=data))
    for e in data.iterdir():
        if e.name not in ("master", view.name) and not e.name.startswith(".master-check-"):
            (view / e.name).symlink_to(e.resolve())
    (view / "master").symlink_to(staged.resolve())
    return view


def checks(customs_csv: str | None) -> list[tuple[str, list[str]]]:
    tools = ROOT / "tools" / "exam"
    out = [("hand-copied values", [str(tools / "master_values_check.py")]),
           ("overrides copied from master", [str(tools / "mastercheck.py"), "--overrides"]),
           ("stage %", [str(tools / "stagepct_check.py")]),
           ("saved stages' schedules", [str(tools / "master_stages.py")])]
    if customs_csv:
        out.append(("customisations vs gakumas-tools", [str(tools / "customs_check.py"), customs_csv]))
    return out


def _run(argv: list[str], data: Path) -> tuple[int, str]:
    try:
        p = subprocess.run([sys.executable, "-I", *argv], env={**os.environ, "GK_DATA": str(data)},
                           capture_output=True, text=True, timeout=1800)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def unmatched(text: str) -> set[str]:
    """The saved stage files master_stages.py found no schedule for."""
    return {ln.split(":", 1)[0] for ln in text.splitlines() if ln.endswith(": no master match")}


def run_checks(view: Path, customs_csv: str | None) -> list[tuple[str, int, str]]:
    out = []
    for name, argv in checks(customs_csv):
        rc, text = _run(argv, view)
        if name == "saved stages' schedules":   # prints every stage; a stage the current extract matched and the
            if not (data_dir() / "master" / "road.json").is_file():   # new one does not is the failure
                before = set()
            else:
                before = unmatched(_run(argv, data_dir())[1])
            lost = sorted(unmatched(text) - before)
            rc = 1 if lost else rc
            text = (f"no longer matched: {', '.join(lost)}" if lost else "no saved stage lost its match") + (
                f" (unmatched before too: {', '.join(sorted(before))})" if before else "")
        out.append((name, rc, text))
    return out


def update(a: argparse.Namespace) -> int:
    pin = read_pin()
    if a.commit:
        sha, date = a.commit, commit_date(a.commit)
    else:
        sha, date = latest()
    master = data_dir() / "master"
    old = load_extract(master)
    current = (old["road"] or {}).get("commit")
    print(f"pin {pin['commit'][:8]} ({pin.get('date')}), extract {str(current)[:8]}, target {sha[:8]} ({date})")
    if sha == pin["commit"] == current and not a.force:
        print("already current: nothing to do")
        return 0
    staged = master / ".next"
    shutil.rmtree(staged, ignore_errors=True)
    build(sha, staged, a.refetch, a.keep_yaml)
    new = load_extract(staged)
    print(f"\nchanges {str(current)[:8]} → {sha[:8]}:")
    for ln in summarise(old, new):
        print("  " + ln)
    view = check_view(data_dir(), staged)
    try:
        results = run_checks(view, a.customs_csv)
    finally:
        shutil.rmtree(view)
    print("\nchecks on the new extract:")
    for name, rc, text in results:
        print(f"  [{'ok' if rc == 0 else 'FAIL'}] {name}")
        if rc or a.verbose:
            print("\n".join("      " + ln for ln in text.splitlines()[-25:]))
    failed = [n for n, rc, _ in results if rc]
    sys.path.insert(0, str(ROOT / "server"))
    from gk.exam import master_values  # noqa: E402
    manual = master_values.problems(new["road"])
    if a.dry_run or (failed and not a.force):
        shutil.rmtree(staged)
        print(f"\nnot installed ({'--dry-run' if a.dry_run else 'checks failed: ' + ', '.join(failed)}); "
              f"the pin stays {pin['commit'][:8]}")
        return 1 if failed else 0
    master.mkdir(parents=True, exist_ok=True)
    for n in EXTRACTS:
        os.replace(staged / f"{n}.json", master / f"{n}.json")
    shutil.rmtree(staged)
    write_pin(sha, date[:10], f"gakumasu-diff newest on {date[:10]}" if not a.commit else f"set by --commit on {date[:10]}")
    print(f"\ninstalled {sha[:8]} into {master} and bumped the pin in {PIN_FILE.relative_to(ROOT)}.")
    print("next:")
    print(f"  - commit the pin: git add {PIN_FILE.relative_to(ROOT)} && git commit -m 'Update gakumasu-diff pin to {sha[:8]}'")
    print("  - restart the services that read the extract: systemctl --user restart gk-actions gk-gateway")
    print("  - refresh saved stages' reference blocks: tools/exam/master_stages.py --write")
    print("  - check the rule DB against the new text: tools/exam/mastercheck.py (docs/research/master-vs-ocr.md)")
    print("  - gakumas-bench results predate the update: tools/exam/gbench.py convert, run and report")
    if manual:
        print("  - hand-copied values that need a manual update (gk.exam.master_values):")
        for r in manual:
            print(f"      {r['name']} = {r['code']!r}, master now {r['master']!r} ({r['field']})")
    else:
        print("  - no hand-copied value needs a manual update")
    if failed:
        print(f"  - installed with --force despite failed checks: {', '.join(failed)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=None, help="gakumasu-diff commit (default: the pin; with --update, the newest)")
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("--keep-yaml", action="store_true")
    ap.add_argument("--update", action="store_true", help="move the pin to the newest commit (see the docstring)")
    ap.add_argument("--dry-run", action="store_true", help="--update: extract, diff and check, never install")
    ap.add_argument("--force", action="store_true", help="--update: install even when a check fails")
    ap.add_argument("--customs-csv", default=None, help="--update: gakumas-tools customizations.csv for customs_check")
    ap.add_argument("--verbose", action="store_true", help="--update: print each check's output tail")
    a = ap.parse_args()
    if a.update:
        return update(a)
    commit = a.commit or COMMIT
    out = data_dir() / "master"
    ext = build(commit, out, a.refetch, a.keep_yaml)
    road = ext["road"]
    hl = ext.get("produce_hajime_legend") or {}
    print(f"master {commit[:8]} → {out}: {len(road['schedules'])} road schedules, "
          f"{sum(len(s) for s in road['schedules'].values())} stages, {len(road['rivals'])} idols' rivals, "
          f"{len(road['exam_configs'])} exam configs, {len(ext['cards'])} cards, {len(ext['items'])} items, "
          f"{len(ext['drinks'])} drinks, "
          f"{sum(bool(c['options']) for c in ext['customs'].values())} customisable cards "
          f"({sum(len(c.get('variants') or []) for c in ext['customs'].values())} picks rendered, "
          f"{sum(len(c.get('gaps') or []) for c in ext['customs'].values())} left out), "
          f"hajime legend ({len((hl.get('lessons') or {}).get('tiers') or {})} lesson tiers, "
          f"{len(((hl.get('exams') or {}).get('auditions') or {}))} auditions, "
          f"{len(((hl.get('events') or {}).get('suggestions') or []))} event choices, "
          f"{len(hl.get('idols') or {})} idol cards)")
    sup, mem = ext["supports"], ext["memories"]
    print(f"support cards {len(sup['supports'])} ({sum(len(x['skills']) for x in sup['supports'])} skills, "
          f"{sum(len(x['events']) for x in sup['supports'])} events); memories {len(mem['abilities'])} abilities, "
          f"{len(mem['gifts'])} gifts, {len(mem['tags'])} tags")
    if commit != COMMIT:
        print(f"note: {commit[:8]} is not the pin {COMMIT[:8]} ({PIN_FILE.relative_to(ROOT)}); --update moves the pin")
    return 0


if __name__ == "__main__":
    sys.exit(main())
