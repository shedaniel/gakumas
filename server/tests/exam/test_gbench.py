"""gk.exam.gbench: gakumas-bench problems → our stage configs, by name through the rule DB."""
import json

import pytest

from gk.exam import gbench
from gk.exam.compiler import ensure_compiled
from gk.exam.stage import build

CARDS = [
    {"id": "p_card-01-act-0_001", "name": "リアクションの基本", "upgrade": 0, "plan": "センス", "type": "active"},
    {"id": "p_card-01-men-3_001", "name": "願いの力+", "upgrade": 1, "plan": "センス", "type": "mental"},
    {"id": "p_card-01-men-3_002", "name": "どこにもない札", "upgrade": 0, "plan": "センス", "type": "mental"},
]
ITEMS = [
    {"id": "pitem_00-3-010-0", "name": "天川ラーメン巡り", "lines": ["…"]},
    {"id": "pitem_tower_001-exam_lesson_buff-1-stage_016", "name": "初星オブジェ（紫）",
     "lines": ["ビジュアルターンなら、ターン開始時、", "固定元気+2"]},
]
ROAD = {
    "commit": "0123456789abcdef0123456789abcdef01234567", "towers": {"hkne": "氷渡香名江"},
    "schedules": {"exam_lesson_buff-0001": {"16": [
        {"turn": 3, "priority": 3, "positive": True, "cond": None, "text": "集中が4以上の場合、集中+10"}]}},
    "stage_items": {}, "constants": {},
    "rivals": {"hkne": {"exam_lesson_buff": {"16": [{"place": 1, "min": 1000, "max": 1200}]}}},
}


def problem(cards):
    return {"id": "AS-TEST0001", "name": "test", "scene": {"plan": "PLAN1", "mechanic": "lesson_buff"},
            "meta": {"turns": 4, "stage": "tower.16"},
            "loadout": {"produce_cards": cards, "produce_item_ids": [i["id"] for i in ITEMS],
                        "idol_card_id": "i_card-hkne-3-000", "tower_id": "tower_001-hkne",
                        "score_bonus_permils": [12920, 6680, 28520], "starting_stamina": 30, "max_stamina": 36,
                        "drink_ids": [],
                        "exam": {"produce_exam_gimmick_effect_group_id": "p_exam_gimmick-tower_001-exam_lesson_buff-0001-stage_016"}}}


DATA = {"set": "idolroad", "best_known": {"episodes": {"AS-TEST0001": {"0": [5000, [3, 1, 2, 3, 3]], "1": [4000, []]}}}}


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    m = tmp_path / "master"
    m.mkdir()
    (m / "cards.json").write_text(json.dumps(CARDS, ensure_ascii=False))
    (m / "items.json").write_text(json.dumps(ITEMS, ensure_ascii=False))
    (m / "road.json").write_text(json.dumps(ROAD, ensure_ascii=False))
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    gbench._INDEX.clear()
    yield tmp_path
    gbench._INDEX.clear()


def test_convert_maps_names_and_the_stage(data_dir):
    deck = ["p_card-01-act-0_001", "p_card-01-act-0_001", "p_card-01-men-3_001+1"]
    c = gbench.convert(problem(deck), 0, DATA)
    assert c["status"] == "ok", c["reasons"]
    cfg = c["config"]
    assert cfg["deck"] == ["リアクションの基本", "リアクションの基本", "願いの力+"]   # canonical master name in the rule DB
    assert cfg["turns"] == ["vi", "vo", "da", "vi"]                                 # slot 0's types, cut to 4 turns
    assert cfg["mults"] == {"vo": 12.92, "da": 6.68, "vi": 28.52}
    assert (cfg["stamina"], cfg["max_stamina"]) == (30, 36)
    assert cfg["events"] == {"3": "集中が4以上の場合、集中+10"}
    assert cfg["items"][1] == ["ビジュアルターンなら、ターン開始時、", "固定元気+2"]  # a stage item keeps its text
    assert cfg["gbench"]["item_names"] == ["天川ラーメン巡り", "初星オブジェ（紫） (stage)"]
    assert cfg["target"] == 1201 and cfg["gbench"]["best_known"] == 5000
    s, _ = build(ensure_compiled(cfg), 1)
    assert s.max_turns == 4 and s.max_stamina == 36 and s.stamina == 30


def test_convert_says_what_it_leaves_out(data_dir):
    c = gbench.convert(problem(["p_card-01-act-0_001/p_card_custom-100-g_effect-x"]), 1, DATA)
    assert c["status"] == "approx"
    assert any(r.startswith("customised cards played uncustomised: リアクションの基本") for r in c["reasons"])
    assert "no turn types for this slot (all ?)" in c["reasons"] and c["config"]["turns"] == ["?"] * 4
    c = gbench.convert(problem(["p_card-01-men-3_002"]), 0, DATA)
    assert c["status"] == "no" and c["config"] is None
    assert c["fatal"] == ["card not in our rule DB: どこにもない札"]


def test_pairing_needs_a_mutual_best_match():
    p = gbench.Pairing(["N.I.Aパンフ（紫）", "N.I.Aバンド（紫）", "願いの力+"], ["N.I.Aバンド(紫)", "願いのカ+"])
    assert p.get("N.I.Aバンド（紫）") == "N.I.Aバンド(紫)"   # NFKC
    assert p.get("N.I.Aパンフ（紫）") is None
    assert p.get("願いの力+") == "願いのカ+"


def test_geo_ratio():
    assert gbench.geo_ratio([(50, 100), (200, 100)]) == pytest.approx(1.0)
    assert gbench.geo_ratio([(0, 100)]) is None


def test_convert_applies_master_customisations(data_dir):
    customs = {
        "リアクションの基本": {
            "id": "p_card-01-act-0_001", "upgrade": 0, "max": 1, "lines": ["パラメータ+9"], "flags": [],
            "stamina": 4, "force_stamina": 0, "cost": None,
            "options": [{"id": "p_card_custom-040-g_effect-lesson_add-5", "label": "パラメータ+", "points": [40],
                         "grow": [[["LessonAdd", 5]]]}],
            "variants": [{"picks": [1], "lines": ["パラメータ+14"], "flags": [], "stamina": 4, "force_stamina": 0,
                          "cost": None}],
            "gaps": [],
        }
    }
    (data_dir / "master" / "customs.json").write_text(json.dumps(customs, ensure_ascii=False))
    gbench._master.cache_clear()
    c = gbench.convert(problem(["p_card-01-act-0_001/p_card_custom-040-g_effect-lesson_add-5"]), 0, DATA)
    assert c["status"] == "ok", c["reasons"]
    cfg = ensure_compiled(c["config"])
    assert cfg["rules"]["custom"]["リアクションの基本"]["rules"] == [{"do": "score", "value": 14}]


def test_convert_lesson_count_add_and_replay_ok(data_dir):
    cards = CARDS + [
        {"id": "p_card-01-act-2_059", "name": "立ち位置チェック+", "upgrade": 1, "plan": "センス", "type": "active"},
        {"id": "p_card-02-ido-3_203", "name": "光り輝く道しるべ+", "upgrade": 1, "plan": "ロジック", "type": "mental"},
    ]
    customs = {
        "立ち位置チェック+": {
            "id": "p_card-01-act-2_059", "upgrade": 1, "max": 2,
            "lines": ["集中消費3", "元気+15", "パラメータ+40（好調効果を2倍適用）", "元気増加無効2ターン"],
            "flags": ["once"], "stamina": 0, "force_stamina": 0, "cost": ["ExamLessonBuff", 3],
            "options": [{"id": "p_card_custom-100-g_effect-lesson_count_add-1", "label": "パラメータ上昇回数+",
                         "points": [100], "grow": [[["LessonCountAdd", 1]]]}],
            "variants": [{"picks": [1],
                          "lines": ["集中消費3", "元気+15", "パラメータ+40（好調効果を2倍適用）(2回)", "元気増加無効2ターン"],
                          "flags": ["once"], "stamina": 0, "force_stamina": 0, "cost": ["ExamLessonBuff", 3]}],
            "gaps": [],
        }
    }
    (data_dir / "master" / "cards.json").write_text(json.dumps(cards, ensure_ascii=False))
    (data_dir / "master" / "customs.json").write_text(json.dumps(customs, ensure_ascii=False))
    gbench._master.cache_clear()
    gbench._INDEX.clear()

    c = gbench.convert(
        problem(["p_card-01-act-2_059+1/p_card_custom-100-g_effect-lesson_count_add-1", "p_card-02-ido-3_203+1"]),
        0, DATA,
    )
    assert c["status"] == "ok", c["reasons"]
    cfg = ensure_compiled(c["config"])
    score_rules = [r for r in cfg["rules"]["custom"]["立ち位置チェック+"]["rules"] if r.get("do") == "score"]
    assert score_rules == [{"do": "score", "value": 40, "times": 2, "good_mult": 2}]


def test_lesson_problem_defaults_flat_multipliers(data_dir):
    p = problem(["p_card-01-act-0_001"])
    p["scene"]["kind"] = "lesson"
    p["loadout"].pop("score_bonus_permils")
    p["loadout"]["lesson_limit_up_score"] = 90
    c = gbench.convert(p, 0, DATA)
    assert c["status"] == "approx", c["reasons"]
    assert not c["fatal"]
    assert c["config"]["is_lesson"] is True
    assert c["config"]["mults"] == {"vo": 1.0, "da": 1.0, "vi": 1.0}
    assert "lesson score cap not simulated" in c["reasons"]

    # Non-lesson missing multipliers still fails as fatal ("no")
    p2 = problem(["p_card-01-act-0_001"])
    p2["loadout"].pop("score_bonus_permils")
    c2 = gbench.convert(p2, 0, DATA)
    assert c2["status"] == "no"
    assert "no score multipliers" in c2["fatal"]





def test_shared_item_name_keeps_requested_id(data_dir):
    alternate = {**ITEMS[0], "id": "pitem_00-3-010-variant", "lines": ["レッスン終了時、", "体力回復3"]}
    (data_dir / "master" / "items.json").write_text(json.dumps(ITEMS + [alternate], ensure_ascii=False))
    gbench._master.cache_clear()
    p = problem(["p_card-01-act-0_001"])
    p["loadout"]["produce_item_ids"] = [alternate["id"]]
    result = gbench.convert(p, 0, DATA)
    assert result["config"]["items"] == [alternate["lines"]]
