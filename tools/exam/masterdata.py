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
                 flags, lines}]  (upgrade 0 and 1 only; the ++ / +++ customisations are left out)
    items.json  [{id, name, plan, rarity, lines}]
    drinks.json [{id, name, plan, rarity, lines}]
    customs.json {card name: {id, upgrade, max, lines, flags, stamina, force_stamina, cost, options, variants, gaps}}
                 every カスタマイズ option of a card and every pick of them rendered as card text (card_customs);
                 a card without options is {id, upgrade, options: []}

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
          "ProduceCardStatusEnchant", "ProduceDescriptionProduceCardGrowEffect")
PLANS = {"ProducePlanType_Common": "フリー", "ProducePlanType_Plan1": "センス", "ProducePlanType_Plan2": "ロジック",
         "ProducePlanType_Plan3": "アノマリー"}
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
                      "flags": sorted(set(flags)), "lines": lines})
    drinks = []
    for d in tables.get("ProduceDrink") or []:
        lines, _ = text_lines(d.get("produceDescriptions") or [], split_blank=True)
        drinks.append({"id": d["id"], "name": d["name"], "plan": PLANS.get(d.get("planType"), ""),
                       "rarity": (d.get("rarity") or "").replace("ProduceDrinkRarity_", ""), "lines": lines})
    constants = {k: v for k, v in tables["ExamSetting"][0].items() if k != "id"}
    road = {"towers": towers, "schedules": schedules, "stage_items": stage_items, "rivals": rivals,
            "constants": constants, "exam_configs": exam_configs(tables)}
    return {"road": road, "cards": cards, "items": items, "drinks": drinks, "customs": card_customs(tables)}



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


EXTRACTS = ("road", "cards", "items", "drinks", "customs")


def build(commit: str, out: Path, refetch: bool = False, keep_yaml: bool = False) -> dict:
    """Fetch commit's tables, extract them and write <out>/{road,cards,items,drinks,customs}.json."""
    out.mkdir(parents=True, exist_ok=True)
    raw = data_dir() / "master" / commit / "yaml"
    fetch(commit, raw, refetch)
    with ProcessPoolExecutor(max_workers=min(len(TABLES), os.cpu_count() or 1)) as ex:
        loaded = dict(zip(TABLES, ex.map(load_yaml, [str(raw / f"{t}.yaml") for t in TABLES])))
    ext = extract(loaded)
    ext["road"] = {"commit": commit, **ext["road"]}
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
    print(f"master {commit[:8]} → {out}: {len(road['schedules'])} road schedules, "
          f"{sum(len(s) for s in road['schedules'].values())} stages, {len(road['rivals'])} idols' rivals, "
          f"{len(road['exam_configs'])} exam configs, {len(ext['cards'])} cards, {len(ext['items'])} items, "
          f"{len(ext['drinks'])} drinks, "
          f"{sum(bool(c['options']) for c in ext['customs'].values())} customisable cards "
          f"({sum(len(c.get('variants') or []) for c in ext['customs'].values())} picks rendered, "
          f"{sum(len(c.get('gaps') or []) for c in ext['customs'].values())} left out)")
    if commit != COMMIT:
        print(f"note: {commit[:8]} is not the pin {COMMIT[:8]} ({PIN_FILE.relative_to(ROOT)}); --update moves the pin")
    return 0


if __name__ == "__main__":
    sys.exit(main())
