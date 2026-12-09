#!/usr/bin/env python3
"""Fetch the game's master data (gakumasu-diff) at a pinned commit and extract what the exam engine checks against.

    server/.venv/bin/python -I tools/exam/masterdata.py [--commit SHA] [--refetch] [--keep-yaml]

Downloads the tables in TABLES from github.com/vertesan/gakumasu-diff at COMMIT into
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

`gk.exam.master` reads road.json at runtime (the road agent's schedule check); tools/exam/mastercheck.py compares
cards.json / items.json with the rule DB. The YAML is about 170 MB and takes ~2 minutes to parse; it is deleted
after the extract unless --keep-yaml.
"""
import argparse
import json
import os
import re
import shutil
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

COMMIT = "1d29cc81e23515c1c78a525de4c7b5ef0909e92a"  # gakumasu-diff main on 2026-12-08 (氷渡香名江's road)
REPO = "https://raw.githubusercontent.com/vertesan/gakumasu-diff"
TABLES = ("ExamSetting", "Tower", "ProduceExamGimmickEffectGroup", "ProduceExamBattleNpcGroup", "ProduceCard",
          "ProduceItem", "ProduceExamBattleConfig", "ProduceExamBattleScoreConfig")
PLANS = {"ProducePlanType_Common": "フリー", "ProducePlanType_Plan1": "センス", "ProducePlanType_Plan2": "ロジック",
         "ProducePlanType_Plan3": "アノマリー"}
TYPES = {"ProduceCardCategory_ActiveSkill": "active", "ProduceCardCategory_MentalSkill": "mental",
         "ProduceCardCategory_Trouble": "trouble"}
FLAGS = {"Label_ProduceCardMovePositionType_Lost": "once", "Label_NoDeckDuplication": "unique"}
GIMMICK = re.compile(r"p_exam_gimmick-tower_001-(?P<fam>[a-z_]+)-(?P<var>\d{4})-stage_(?P<n>\d+)$")
NPC = re.compile(r"p_npc_group-tower_001-(?P<idol>[a-z]+)-(?P<fam>[a-z_]+)-stage_(?P<n>\d+)$")
PITEM = re.compile(r"pitem_tower_001-(?P<fam>[a-z_]+)-(?P<slot>\d+)-stage_(?P<n>\d+)(?:-\d+)?$")  # -1, -2: a stage's 2nd, 3rd item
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


def text_lines(descs: list[dict]) -> tuple[list[str], list[str]]:
    """A produceDescriptions list → (lines, flags). Lines break at the ・ marker; tags and <nobr> go."""
    lines, flags, cur = [], [], ""
    for d in descs:
        kind, target = d.get("produceDescriptionType"), d.get("targetId")
        if kind == "ProduceDescriptionType_ProduceDescriptionName" and target == "Label_StyleDot":
            lines.append(cur)
            cur = ""
        elif kind == "ProduceDescriptionType_ProduceDescription" and target in FLAGS:
            flags.append(FLAGS[target])
        else:
            cur += str(d.get("text") or "")
    lines.append(cur)
    return [s for s in (re.sub(r"<[^>]+>", "", s).strip() for s in lines) if s], flags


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
    constants = {k: v for k, v in tables["ExamSetting"][0].items() if k != "id"}
    road = {"towers": towers, "schedules": schedules, "stage_items": stage_items, "rivals": rivals,
            "constants": constants, "exam_configs": exam_configs(tables)}
    return {"road": road, "cards": cards, "items": items}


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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=COMMIT)
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("--keep-yaml", action="store_true")
    a = ap.parse_args()
    out = data_dir() / "master"
    raw = out / a.commit / "yaml"
    fetch(a.commit, raw, a.refetch)
    with ProcessPoolExecutor(max_workers=min(len(TABLES), os.cpu_count() or 1)) as ex:
        loaded = dict(zip(TABLES, ex.map(load_yaml, [str(raw / f"{t}.yaml") for t in TABLES])))
    ext = extract(loaded)
    ext["road"] = {"commit": a.commit, **ext["road"]}
    for name, data in ext.items():
        (out / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=None) + "\n")
    if not a.keep_yaml:
        shutil.rmtree(out / a.commit)
    road = ext["road"]
    print(f"master {a.commit[:8]} → {out}: {len(road['schedules'])} road schedules, "
          f"{sum(len(s) for s in road['schedules'].values())} stages, {len(road['rivals'])} idols' rivals, "
          f"{len(road['exam_configs'])} exam configs, {len(ext['cards'])} cards, {len(ext['items'])} items")


if __name__ == "__main__":
    sys.exit(main())
