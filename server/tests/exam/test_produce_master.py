"""Unit tests for gk.exam.produce_master and masterdata.produce_hajime_legend extraction."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from gk.exam import master, produce_master

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("masterdata", ROOT / "tools" / "exam" / "masterdata.py")
masterdata = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(masterdata)


def _fake_master_tables() -> dict[str, list]:
    """Minimal synthetic gakumasu-diff tables for testing masterdata.produce_hajime_legend()."""
    return {
        "Produce": [{
            "id": "produce-006",
            "name": "レジェンド",
            "steps": 18,
            "idolCardParameterGrowthLimit": 3000,
            "actionPointQuantity": 20,
            "maxRefreshCount": 4,
            "baseStepLevel": 5,
            "produceSettingId": "p_setting-6",
        }],
        "ProduceGroup": [{
            "id": "produce_group-001",
            "name": "定期公演『初』",
            "produceIds": ["produce-006"],
        }],
        "ProduceSetting": [{
            "id": "p_setting-6",
            "initialProducePoint": 0,
            "produceDrinkPossessLimit": 3,
            "produceDrinkPossessMaxLimit": 4,
            "refreshStaminaRecoveryPermil": 700,
            "stepSkipStaminaRecoveryPermil": 250,
            "beforeAuditionRefreshStaminaRecoveryPermil": 700,
            "customizeProduceCardCount": 2,
            "stepCustomizeStartAlertProducePointThreshold": 49,
            "examStartAlertStaminaThreshold": 10,
            "continueCount": 3,
            "maxLegendProduceCardCount": 1,
            "stepIntervalUpgradeProduceCardCount": 1,
            "stepIntervalCustomizeProduceCardCount": 2,
        }],
        "ProduceGrade": [
            {"produceGroupId": "produce_group-001", "grade": "ResultGrade_F", "threshold": 0},
            {"produceGroupId": "produce_group-001", "grade": "ResultGrade_A", "threshold": 10000},
            {"produceGroupId": "produce_group-001", "grade": "ResultGrade_S", "threshold": 13000},
            {"produceGroupId": "produce_group-001", "grade": "ResultGrade_Ssss", "threshold": 26000},
        ],
        "ProduceLegendProduceCard": [{
            "produceId": "produce-006",
            "examEffectType": "ProduceExamEffectType_ExamLessonBuff",
            "produceCardIds": ["p_card-fake-legend-1"],
        }],
        "ProduceCard": [
            {"id": "p_card-fake-legend-1", "upgradeCount": 0, "name": "架空レジェンド札"},
            {"id": "p_card-fake-sig-1", "upgradeCount": 0, "name": "架空固有札"},
        ],
        "ProduceItem": [
            {"id": "p_item-fake-before", "name": "架空Pアイテム"},
            {"id": "p_item-fake-after", "name": "架空Pアイテム+"},
        ],
        "ProduceStepLesson": [
            {
                "id": "p_step_lesson-produce_006-lesson_buff-normal-01",
                "name": "レジェンドレッスン",
                "produceStepLessonLevelId": "lv-norm-1",
            },
            {
                "id": "p_step_lesson-produce_006-lesson_buff-sp-01",
                "name": "レジェンドレッスン",
                "produceStepLessonLevelId": "lv-sp-1",
            },
        ],
        "ProduceStepLessonLevel": [
            {"id": "lv-norm-1", "limitTurn": 8, "successThreshold": 60, "resultTargetValueLimit": 120},
            {"id": "lv-sp-1", "limitTurn": 8, "successThreshold": 85, "resultTargetValueLimit": 160},
        ],
        "ProduceExamGimmickEffectGroup": [
            {
                "id": "p_exam_gimmick-produce_006-lesson_buff-normal",
                "startTurn": 4,
                "priority": 1,
                "isPositive": True,
                "fieldStatusType": "ProduceExamFieldStatusType_Unknown",
                "produceDescriptions": [{"produceDescriptionType": "ProduceDescriptionType_PlainText", "text": "集中+5"}],
            },
            {
                "id": "p_exam_gimmick-produce_006_mid-lesson_buff",
                "startTurn": 3,
                "priority": 1,
                "isPositive": True,
                "fieldStatusType": "ProduceExamFieldStatusType_Unknown",
                "produceDescriptions": [{"produceDescriptionType": "ProduceDescriptionType_PlainText", "text": "集中+2"}],
            },
            {
                "id": "p_exam_gimmick-produce_006_final-lesson_buff",
                "startTurn": 3,
                "priority": 1,
                "isPositive": True,
                "fieldStatusType": "ProduceExamFieldStatusType_Unknown",
                "produceDescriptions": [{"produceDescriptionType": "ProduceDescriptionType_PlainText", "text": "集中+3"}],
            },
        ],
        "ProduceExamBattleConfig": [
            {
                "id": "p_exam_battle_config-vovi-01-produce_006_mid",
                "turn": 10,
                "vocal": 500,
                "dance": 200,
                "visual": 300,
                "produceExamBattleScoreConfigId": "score-mid-produce_006",
            },
            {
                "id": "p_exam_battle_config-vovi-01-produce_006_final",
                "turn": 12,
                "vocal": 2000,
                "dance": 1000,
                "visual": 1000,
                "produceExamBattleScoreConfigId": "score-final-produce_006",
            },
        ],
        "ProduceExamBattleScoreConfig": [
            {"id": "score-mid-produce_006", "parameter": 0, "vocalPermil": 2000, "dancePermil": 1000, "visualPermil": 1500},
            {"id": "score-mid-produce_006", "parameter": 500, "vocalPermil": 6000, "dancePermil": 3000, "visualPermil": 4500},
            {"id": "score-final-produce_006", "parameter": 0, "vocalPermil": 1000, "dancePermil": 500, "visualPermil": 500},
            {"id": "score-final-produce_006", "parameter": 1000, "vocalPermil": 8000, "dancePermil": 4000, "visualPermil": 4000},
        ],
        "ProduceExamBattleNpcGroup": [
            {"id": "p_npc_group-fake-produce_006_mid", "number": 1, "scoreMin": 10000, "scoreMax": 12000},
            {"id": "p_npc_group-fake-produce_006_mid", "number": 3, "scoreMin": 3000, "scoreMax": 5000},
            {"id": "p_npc_group-fake-produce_006_final", "number": 1, "scoreMin": 150000, "scoreMax": 180000},
            {"id": "p_npc_group-fake-produce_006_final", "number": 3, "scoreMin": 50000, "scoreMax": 70000},
        ],
        "ProduceStepAuditionDifficulty": [
            {
                "id": "p_step_audition_difficulty-fake",
                "produceId": "produce-006",
                "stepType": "ProduceStepType_AuditionMid1",
                "rankThreshold": 3,
                "parameterBaseLine": 300,
                "baseScore": 12000,
                "produceExamBattleConfigId": "p_exam_battle_config-vovi-01-produce_006_mid",
                "produceExamBattleNpcGroupId": "p_npc_group-fake-produce_006_mid",
                "produceExamGimmickEffectGroupId": "p_exam_gimmick-produce_006_mid-lesson_buff",
            },
            {
                "id": "p_step_audition_difficulty-fake",
                "produceId": "produce-006",
                "stepType": "ProduceStepType_AuditionFinal",
                "rankThreshold": 3,
                "parameterBaseLine": 950,
                "baseScore": 175000,
                "produceExamBattleConfigId": "p_exam_battle_config-vovi-01-produce_006_final",
                "produceExamBattleNpcGroupId": "p_npc_group-fake-produce_006_final",
                "produceExamGimmickEffectGroupId": "p_exam_gimmick-produce_006_final-lesson_buff",
            },
        ],
        "ProduceStepEventDetail": [{
            "id": "event-detail-activity-001-produce_006-plan1-early-01",
            "produceStepEventSuggestionIds": [
                "p_s_e_s-event-detail-produce_006-activity-early-plan1-get_lesson_buff",
                "p_s_e_s-event-detail-produce_006-school-early-plan1-vocal-change_lesson_buff",
            ],
        }],
        "ProduceStepEventSuggestion": [
            {
                "id": "p_s_e_s-event-detail-produce_006-activity-early-plan1-get_lesson_buff",
                "producePoint": 80,
                "stamina": 0,
                "alwaysSuccessful": True,
                "successProbabilityPermyriad": 0,
                "produceEffectIds": ["eff-heal40", "eff-drink", "eff-card-lb"],
                "produceDescriptions": [{
                    "produceDescriptionType": "ProduceDescriptionType_PlainText",
                    "text": "最大体力の40%分回復\nPドリンク（SR以上）を選択して獲得\n集中関係のスキルカードを選択して獲得",
                }],
            },
            {
                "id": "p_s_e_s-event-detail-produce_006-school-early-plan1-vocal-change_lesson_buff",
                "producePoint": 0,
                "stamina": 0,
                "alwaysSuccessful": True,
                "successProbabilityPermyriad": 0,
                "produceEffectIds": ["eff-vo100", "eff-change-lb"],
                "produceCardId": "p_card-00-acc-0_002",
                "produceDescriptions": [{
                    "produceDescriptionType": "ProduceDescriptionType_PlainText",
                    "text": "ボーカル上昇+100\nスキルカードを選択して異なる集中関係のスキルカードにチェンジ",
                }],
            },
        ],
        "ProduceEffect": [
            {"id": "eff-heal40", "produceEffectType": "ProduceEffectType_StaminaRecoverMultiple", "effectValueMin": 400, "effectValueMax": 400},
            {"id": "eff-drink", "produceEffectType": "ProduceEffectType_ProduceRewardSet", "effectValueMin": 0, "effectValueMax": 0},
            {"id": "eff-card-lb", "produceEffectType": "ProduceEffectType_ProduceRewardSet", "effectValueMin": 0, "effectValueMax": 0},
            {"id": "eff-vo100", "produceEffectType": "ProduceEffectType_VocalAddition", "effectValueMin": 100, "effectValueMax": 100},
            {"id": "eff-change-lb", "produceEffectType": "ProduceEffectType_ProduceCardChange", "effectValueMin": 1, "effectValueMax": 1},
        ],
        "Character": [
            {"id": "fake", "lastName": "架空", "firstName": "花子"},
        ],
        "IdolCard": [{
            "id": "i_card-fake-3-001",
            "characterId": "fake",
            "name": "架空のステージ",
            "rarity": "IdolCardRarity_Ssr",
            "planType": "ProducePlanType_Plan1",
            "examEffectType": "ProduceExamEffectType_ExamLessonBuff",
            "produceVocal": 90,
            "produceDance": 60,
            "produceVisual": 75,
            "produceVocalGrowthRatePermil": 240,
            "produceDanceGrowthRatePermil": 80,
            "produceVisualGrowthRatePermil": 160,
            "produceStamina": 32,
            "produceCardId": "p_card-fake-sig-1",
            "beforeProduceItemId": "p_item-fake-before",
            "afterProduceItemId": "p_item-fake-after",
            "produceStepAuditionDifficultyId": "p_step_audition_difficulty-fake",
        }],
    }


def _fake_extract() -> dict:
    return {"commit": "0" * 40, **masterdata.produce_hajime_legend(_fake_master_tables())}


def test_missing_file_returns_none(tmp_path):
    missing = tmp_path / "nope.json"
    assert produce_master.load_hajime_legend(missing) is None
    assert produce_master.week_schedule(4, data={}) is None
    assert produce_master.lesson_spec(4, data={}) is None
    assert produce_master.exam_spec("final", data={}) is None
    assert produce_master.event_choice_effects("ボーカル上昇+100", data={}) == []
    assert produce_master.idol_plan("架空花子", data={}) is None
    assert produce_master.rank_for_score(10000, data={}) is None


def test_load_hajime_legend_from_disk_and_cache(tmp_path):
    p = tmp_path / "produce_hajime_legend.json"
    payload = _fake_extract()
    p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    loaded = produce_master.load_hajime_legend(p)
    assert loaded is not None
    assert loaded["scenario"]["id"] == "produce-006"
    assert loaded["scenario"]["stat_cap"] == 3000
    assert loaded["scenario"]["total_weeks"] == 18
    assert loaded["scenario"]["ap_cost"] == 20
    assert loaded["scenario"]["legend_cards"]["lesson_buff"][0]["name"] == "架空レジェンド札"


def test_week_schedule_and_lesson_spec():
    data = _fake_extract()
    w4 = produce_master.week_schedule(4, data=data)
    assert w4 is not None and w4["lesson_tier"] == 1 and "legend_lesson" in w4["steps"]
    w10 = produce_master.week_schedule(10, data=data)
    assert w10 is not None and w10["exam_kind"] == "midterm"
    w18 = produce_master.week_schedule(18, data=data)
    assert w18 is not None and w18["exam_kind"] == "final"
    assert produce_master.week_schedule(99, data=data) is None

    norm = produce_master.lesson_spec(4, sp=False, family="集中", data=data)
    assert norm is not None
    assert norm.tier == 1 and norm.turns == 8 and norm.clear_score == 60 and norm.perfect_score == 120
    assert norm.gimmicks and norm.gimmicks[0]["turn"] == 4 and "集中+5" in norm.gimmicks[0]["text"]

    sp = produce_master.lesson_spec(4, sp=True, family="集中", data=data)
    assert sp is not None and sp.kind == "sp" and sp.clear_score == 85 and sp.perfect_score == 160
    assert not sp.gimmicks

    # Non-lesson week returns None unless tier is specified explicitly.
    assert produce_master.lesson_spec(1, data=data) is None
    assert produce_master.lesson_spec(tier=1, sp=False, data=data) is not None


def test_exam_spec_and_score_curve():
    data = _fake_extract()
    mid = produce_master.exam_spec("midterm", idol="架空花子", data=data)
    assert mid is not None
    assert mid.kind == "midterm" and mid.week == 10 and mid.turns == 10
    assert mid.rank_threshold == 3 and mid.parameter_baseline == 300
    assert mid.weights == {"vo": 0.5, "da": 0.2, "vi": 0.3}
    assert mid.target_score(1) == 12001 and mid.target_score(3) == 5001
    assert mid.gimmicks and mid.gimmicks[0]["text"] == "集中+2"
    # Curve ‰ at 250 (4000 / 2000 / 3000), the shortfall of Vo and Vi under criteria (factor 700), +100 %,
    # then × 1.5 (gk-produce PRODUCE_EXAM_MULT_SCALE): 380 / 240 / 310 % → 5.7 / 3.6 / 4.65.
    mults = mid.score_mults(250, 250, 250)
    assert mults == {"vo": 5.7, "da": 3.6, "vi": 4.65}

    fin = produce_master.exam_spec("最終試験", idol="i_card-fake-3-001", data=data)
    assert fin is not None
    assert fin.kind == "final" and fin.week == 18 and fin.turns == 12
    assert fin.target_score(1) == 180001
    assert fin.score_mults(1000, 0, 500) == {"vo": 6.3, "da": 1.8, "vi": 2.85}


def test_consult_cost_and_rank_thresholds():
    data = _fake_extract()
    assert produce_master.consult_cost("upgrade", 0, data=data) == 100
    assert produce_master.consult_cost("upgrade", 2, data=data) == 150
    assert produce_master.consult_cost("削除", 1, data=data) == 125
    assert produce_master.consult_cost("card", rarity="SSR", data=data) == 140
    assert produce_master.consult_cost("drink", rarity="SR", data=data) == 50
    assert produce_master.consult_cost("unknown", data=data) is None

    assert produce_master.rank_for_score(0, data=data) == "F"
    assert produce_master.rank_for_score(10500, data=data) == "A"
    assert produce_master.rank_for_score(13000, data=data) == "S"
    assert produce_master.rank_for_score(28000, data=data) == "SSSS"


def test_event_choice_effects():
    data = _fake_extract()
    grants = {s["kind"]: s["granted_card_id"] for s in data["events"]["suggestions"]}
    assert grants == {"school": "p_card-00-acc-0_002", "activity": ""}
    hits = produce_master.event_choice_effects(
        "最大体力の40%分回復 Pドリンク（SR以上）を選択して獲得 集中関係のスキルカードを選択して獲得",
        kind="activity",
        phase="early",
        plan="センス",
        data=data,
    )
    assert len(hits) == 1
    hit = hits[0]
    assert hit.p_point_cost == 80 and hit.stamina_cost == 0 and hit.score == 1.0
    assert any(e["type"] == "stamina_recover_pct" and e["pct"] == 40.0 for e in hit.effects)

    sch = produce_master.event_choice_effects("ボーカル上昇+100", kind="school", data=data)
    assert sch and sch[0].stat == "vo"
    assert any(e["type"] == "stat_gain" and e["stat"] == "vo" and e["min"] == 100 for e in sch[0].effects)


def test_idol_plan_lookups():
    data = _fake_extract()
    for query in ("i_card-fake-3-001", "架空花子【架空のステージ】", "架空のステージ", "架空花子", "fake"):
        info = produce_master.idol_plan(query, data=data)
        assert info is not None, query
        assert info.plan == "センス" and info.specialty == "集中"
        assert info.stat_bias == ("vo", "vi", "da")
        assert info.signature_card_name == "架空固有札"
        assert info.signature_item_name == "架空Pアイテム"
        assert info.signature_item_upgraded_name == "架空Pアイテム+"


def test_real_hajime_legend_extract():
    """Validate the generated $GK_DATA/master/produce_hajime_legend.json when present."""
    data = produce_master.load_hajime_legend()
    if data is None:
        pytest.skip("produce_hajime_legend.json not present in GK_DATA/master")
    assert produce_master.stale(data) is None
    assert data["commit"] == master.pin()["commit"]

    sc = data["scenario"]
    assert sc["id"] == "produce-006"
    assert sc["group_name"] == "定期公演『初』"
    assert sc["name"] == "レジェンド"
    assert sc["total_weeks"] == 18
    assert sc["midterm_week"] == 10
    assert sc["final_week"] == 18
    assert sc["stat_cap"] == 3000
    assert sc["ap_cost"] == 20
    assert len(sc["rank_thresholds"]) >= 15
    assert produce_master.rank_for_score(26000) == "SSSS"

    # 18-week schedule & 5 lesson tiers.
    assert len(data["schedule"]) == 18
    for week, tier, norm_clear, sp_perfect in (
        (4, 1, 60, 160),
        (7, 2, 90, 210),
        (12, 3, 155, 310),
        (14, 4, 245, 460),
        (16, 5, 395, 710),
    ):
        ln = produce_master.lesson_spec(week, sp=False, family="集中")
        ls = produce_master.lesson_spec(week, sp=True, family="集中")
        assert ln is not None and ln.tier == tier and ln.turns == 8 and ln.clear_score == norm_clear
        assert ln.gimmicks and ln.gimmicks[0]["turn"] == 4
        assert ls is not None and ls.perfect_score == sp_perfect and not ls.gimmicks

    # Exams for a real idol (有村麻央).
    mao = produce_master.idol_plan("有村麻央")
    assert mao is not None and mao.character_id == "amao"
    assert mao.plan in ("センス", "ロジック", "アノマリー")
    assert len(mao.stat_bias) == 3

    mid = produce_master.exam_spec("midterm", idol=mao.id)
    fin = produce_master.exam_spec("final", idol=mao.id)
    assert mid is not None and mid.turns == 10 and mid.rank_threshold == 3 and mid.target_score(1)
    assert fin is not None and fin.turns == 12 and fin.rank_threshold == 3 and fin.target_score(1)
    assert fin.target_score(1) > mid.target_score(1)
    mults = fin.score_mults(1500, 1000, 1000)
    assert all(v > 1.0 for v in mults.values())

    # Event choices (132 produce_006 suggestions).
    assert len(data["events"]["suggestions"]) == 132
    ev = produce_master.event_choice_effects(
        "最大体力の60%分回復 Pドリンク（SR以上）を選択して獲得 好印象関係のスキルカードを選択して獲得",
        kind="activity",
        phase="final",
        plan="ロジック",
    )
    assert ev and ev[0].p_point_cost == 80
    assert any(e["type"] == "stamina_recover_pct" and e["pct"] == 60.0 for e in ev[0].effects)

    # All 167 idol cards present.
    assert len(data["idols"]) >= 150
