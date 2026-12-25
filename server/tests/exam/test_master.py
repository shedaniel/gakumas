"""gk.exam.master: matching a schedule read against master data and back-filling its events."""
from gk.exam import master
from gk.exam.compiler import compile_stage
from gk.exam.rulelang import stage_rules

EV = lambda t, text, p=None: {"turn": t, "priority": p or t, "positive": True, "cond": None, "text": text}  # noqa: E731

ROAD = {
    "commit": "0123456789abcdef0123456789abcdef01234567",
    "towers": {"hkne": "氷渡香名江"},
    "schedules": {
        "exam_lesson_buff-0002": {"18": [
            EV(1, "以降、アクティブスキルカード使用後、スランプ2ターン"),
            EV(3, "集中が6以上の場合、以降、ターン開始後、スキルカードを引く"),
            EV(6, "直前にメンタルスキルカードを使用していた場合、スキルカード使用数追加+1"),
            EV(12, "集中が27以上の場合、集中2倍"),
            EV(15, "スコアが30000以上の場合、パラメータ上昇量増加300%（4ターン）"),
        ]},
        "exam_review-0002": {"18": [
            EV(1, "以降、メンタルスキルカード使用後、不調2ターン"),
            EV(3, "好印象が6以上の場合、以降、ターン開始後、スキルカードを引く"),
            EV(6, "直前にアクティブスキルカードを使用していた場合、スキルカード使用数追加+1"),
            EV(12, "好印象が27以上の場合、好印象2倍"),
            EV(15, "スコアが30000以上の場合、パラメータ上昇量増加300%（4ターン）"),
        ]},
    },
    "stage_items": {},
    "rivals": {"hkne": {"exam_lesson_buff": {"18": [{"place": 1, "min": 152237, "max": 154237},
                                                    {"place": 2, "min": 98789, "max": 100789}]}}},
    "constants": {},
}

READ = {  # stage 18 as the road agent read it: no turn 1, the T3 row numbered 2, OCR noise
    "idol": "氷渡香名江", "stage": 18, "from_turn": 1, "mults": {"vo": 12.73, "da": 6.98, "vi": 34.83},
    "turns": ["vi"] * 18, "items": [], "custom": {},
    "events": {"2": "`集中が6以上の場合、以降、夕ーン開始後、スキルカードを引く",
               "6": "直前にメンタルスキルカードを使用していた場合、スキルカード使用数追加+1",
               "12": "集中が27以上の場合、`集中2倍",
               "15": "スコアが30000以上の場合、スコア上昇↑量増加300%(4ターン)"},
}


def test_one_event_a_turn_lowest_priority_wins():
    road = {"schedules": {"k": {"1": [EV(2, "b", 5), EV(2, "a", 1)]}}}
    assert master.schedule(road, "k", 1) == {2: "a"}


def test_match_picks_the_family_and_keeps_master_aside():
    m = master.match_stage(READ, ROAD)
    assert m and m["key"] == "exam_lesson_buff-0002" and m["stage"] == 18
    assert any("T2" in n and "master T3" in n for n in m["notes"])
    ref = master.reference(READ, m, ROAD)
    assert ref["missing"] == {"1": "以降、アクティブスキルカード使用後、スランプ2ターン"}
    assert ref["rivals"][0]["max"] == 154237 and ref["target"] == 154238
    assert ref["schedule"] == "exam_lesson_buff-0002"
    saved = {**READ, "reference": ref}
    events, _, _ = stage_rules(compile_stage(saved))  # the read is what the mirror plays: no turn 1
    assert set(events) == {2, 6, 12, 15}
    events, _, _ = stage_rules(compile_stage(master.with_reference(saved)))  # offline studies only
    assert set(events) == {1, 3, 6, 12, 15}


def test_rematch_from_a_saved_config():
    saved = {**READ, "reference": master.reference(READ, master.match_stage(READ, ROAD), ROAD)}
    again = master.match_stage(saved, ROAD)
    assert again["key"] == "exam_lesson_buff-0002" and again["notes"]


def test_old_backfilled_files_migrate(tmp_path):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "master_stages", Path(__file__).resolve().parents[3] / "tools" / "exam" / "master_stages.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    old = {**READ, "events": {"1": "x"}, "events_ocr": READ["events"], "master": {"schedule": "k"},
           "rivals": [], "target": 5, "rules": {}}
    new = tool.migrate(old)
    assert new["events"] == READ["events"] and not {"events_ocr", "master", "rivals", "target", "rules"} & set(new)


def test_no_match_without_a_clear_winner():
    assert master.match_stage({**READ, "events": {"6": "スキルカード使用数追加+1"}}, ROAD) is None
    assert master.match_stage({**READ, "stage": "x", "events": {}}, ROAD) is None
    assert master.match_stage({**READ, "events": {}}, ROAD) is None
    assert master.match_stage({**READ, "events": {}}, ROAD, prefer="exam_review-0002")["key"] == "exam_review-0002"


def test_idol_id_tolerates_ocr():
    assert master.idol_id(ROAD, "永渡香名江") == "hkne"
    assert master.idol_id(ROAD, "花海咲季") is None


def test_unknown_stage_number_is_found():
    road = {**ROAD, "schedules": {k: {**v, "3": [EV(2, "好調3ターン")]} for k, v in ROAD["schedules"].items()}}
    m = master.match_stage({**READ, "stage": "x"}, road)
    assert m["key"] == "exam_lesson_buff-0002" and m["stage"] == 18


def test_masterdata_keeps_every_stage_item():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from masterdata import PITEM
    first = PITEM.match("pitem_tower_001-exam_lesson_buff-1-stage_024")
    second = PITEM.match("pitem_tower_001-exam_lesson_buff-1-stage_024-1")
    assert first and second and (second["fam"], second["slot"], second["n"]) == ("exam_lesson_buff", "1", "024")
    assert not PITEM.match("pitem_00-3-011-0")


def test_divergence_adds_known_customisations():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from divergence import with_custom
    cfg = {"deck": ["カードA+", "カードB"], "custom": {"カードB": ["x"]}}
    customs = {"アイドル": {"カードA+": ["好印象+5"], "カードB": ["y"], "カードC": ["z"]}}
    got, added = with_custom(cfg, "アイドル", customs)
    assert added == ["カードA+"] and got["custom"] == {"カードB": ["x"], "カードA+": ["好印象+5"]}
    assert with_custom(cfg, "other", customs) == (cfg, [])


def test_divergence_keeps_a_memorys_customisation_to_its_sets():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from divergence import with_custom
    cfg = {"deck": ["カードA+"], "custom": {}}
    rec = {"effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+6"}], "memories": ["M#4"]}
    customs = {"アイドル": {"カードA+": rec}}
    assert with_custom(cfg, "アイドル", customs, ["M#0", "M#1"])[1] == []
    assert with_custom(cfg, "アイドル", customs, ["M#0", "M#4"])[1] == ["カードA+"]
    assert with_custom(cfg, "アイドル", customs, None)[1] == ["カードA+"]   # the set is not known


def _desc(kind, text="", et="Unknown", origin="", label="", **kw):
    d = {"produceDescriptionType": f"ProduceDescriptionType_{kind}", "examDescriptionType": f"ExamDescriptionType_{et}",
         "text": text, "originProduceExamEffectId": origin, "targetId": label}
    if kind == "ProduceExamEffectType":
        d["examEffectType"] = f"ProduceExamEffectType_{label}"
        d["targetId"] = ""
    d.update(kw)
    return d


def test_masterdata_renders_customisation_picks():
    """A made-up card in the master tables' shape: 好印象+5 / 好印象の80%分パラメータ上昇 / a trigger, with a
    number option (2 levels), a cost option, a clause change and an added effect."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from masterdata import card_customs
    dot = lambda o: _desc("ProduceDescriptionName", origin=o, targetId="Label_StyleDot")
    descs = [_desc("Exam", et="CustomizeInitialAdd"),
             dot("e1"), _desc("ProduceExamEffectType", "好印象", origin="e1", label="ExamReview"),
             _desc("PlainText", "<nobr>+", origin="e1"), _desc("Exam", "5", "CustomizeEffectValue1", "e1"),
             _desc("PlainText", "</nobr>", origin="e1"),
             dot("e2"), _desc("ProduceExamEffectType", "好印象", origin="e2", label="ExamReview"),
             _desc("PlainText", "の<nobr>", origin="e2"),
             _desc("Exam", "80", "CustomizeEffectValuePercent1", "e2", effectValue1=800),
             _desc("PlainText", "%</nobr>分パラメータ上昇", origin="e2"),
             dot("e3"), _desc("PlainText", "以降、ターン終了時、好印象+1", origin="e3"),
             _desc("Exam", et="CustomizeEffectAdd"),
             _desc("ProduceDescription", "レッスン中1回", targetId="Label_ProduceCardMovePositionType_Lost")]
    card = {"id": "p_card-t", "name": "テスト+", "upgradeCount": 1, "stamina": 5, "forceStamina": 0,
            "costType": "ExamCostType_Unknown", "maxCustomizeCount": 2, "produceDescriptions": descs,
            "produceCardCustomizeIds": ["c-pct", "c-cost", "c-change", "c-add"]}
    cust = [{"id": "c-pct", "customizeCount": 1, "description": "", "produceCardGrowEffectIds": ["g-pct1"], "producePoint": 40},
            {"id": "c-pct", "customizeCount": 2, "description": "", "produceCardGrowEffectIds": ["g-pct2"], "producePoint": 70},
            {"id": "c-cost", "customizeCount": 1, "description": "", "produceCardGrowEffectIds": ["g-cost"], "producePoint": 20},
            {"id": "c-change", "customizeCount": 1, "description": "持続効果+", "produceCardGrowEffectIds": ["g-ch"],
             "producePoint": 100},
            {"id": "c-add", "customizeCount": 1, "description": "好印象追加", "produceCardGrowEffectIds": ["g-add"],
             "producePoint": 70}]
    T = "ProduceCardGrowEffectType_"
    grow = [{"id": "g-pct1", "effectType": T + "LessonDependExamReviewAdd", "value": 350},
            {"id": "g-pct2", "effectType": T + "LessonDependExamReviewAdd", "value": 1150},
            {"id": "g-cost", "effectType": T + "CostReduce", "value": 2},
            {"id": "g-ch", "effectType": T + "EffectChange", "value": 0, "playProduceExamEffectId": "e3b",
             "targetPlayProduceExamEffectIds": ["e3"]},
            {"id": "g-add", "effectType": T + "EffectAdd", "value": 0, "playProduceExamEffectId": "e4"}]
    effects = [{"id": "e1", "effectType": "ProduceExamEffectType_ExamReview"},
               {"id": "e2", "effectType": "ProduceExamEffectType_ExamLessonDependExamReview"},
               {"id": "e3b", "effectType": "ProduceExamEffectType_ExamStatusEnchant", "customizeProduceDescriptions":
                [dot("e3b"), _desc("PlainText", "以降、ターン終了時、好印象+1・パラメータ+3", origin="e3b")]},
               {"id": "e4", "effectType": "ProduceExamEffectType_ExamReview",
                "customizeProduceDescriptions": [_desc("PlainText", "好印象<nobr>+2</nobr>", origin="e4")]}]
    out = card_customs({"ProduceCard": [card], "ProduceCardCustomize": cust, "ProduceCardGrowEffect": grow,
                        "ProduceExamEffect": effects, "ProduceExamTrigger": [], "ProduceCardStatusEnchant": [],
                        "ProduceDescriptionProduceCardGrowEffect": [
                            {"type": T + "LessonDependExamReviewAdd", "produceCardCustomizeDescription": "好印象分パラメータ+"},
                            {"type": T + "CostReduce", "produceCardCustomizeDescription": "コスト値-"}]})
    e = out["テスト+"]
    assert e["lines"] == ["好印象+5", "好印象の80%分パラメータ上昇", "以降、ターン終了時、好印象+1"]
    assert e["flags"] == ["once"] and e["stamina"] == 5
    assert [o["label"] for o in e["options"]] == ["好印象分パラメータ+", "コスト値-", "持続効果+", "好印象追加"]
    v = {tuple(x["picks"]): x for x in e["variants"]}
    assert v[(2, 0, 0, 0)]["lines"][1] == "好印象の195%分パラメータ上昇"
    assert v[(1, 1, 0, 0)]["lines"][1] == "好印象の115%分パラメータ上昇" and v[(1, 1, 0, 0)]["stamina"] == 3
    assert v[(0, 0, 1, 0)]["lines"][2] == "以降、ターン終了時、好印象+1・パラメータ+3"
    assert v[(0, 0, 0, 1)]["lines"] == e["lines"] + ["好印象+2"]
    assert (2, 1, 0, 0) not in v   # 3 levels, the card takes 2


def test_card_customs_value_grow_skips_status_enchant_triggers():
    """Value-grow options (e.g. ReviewAdd) mutate direct play effects, never ExamStatusEnchant triggers."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools" / "exam"))
    from masterdata import card_customs
    dot = lambda o: _desc("ProduceDescriptionName", origin=o, targetId="Label_StyleDot")
    descs = [
        dot("e1"),
        _desc("ProduceExamEffectType", "好印象", origin="e1", examEffectType="ProduceExamEffectType_ExamReview"),
        _desc("PlainText", "+", origin="e1"),
        _desc("Exam", "4", "CustomizeEffectValue1", "e1", effectValue1=4),
        dot("e2"),
        _desc("PlainText", "以降、ターン終了時、", origin="e2"),
        _desc("ProduceExamEffectType", "好印象", origin="e2", examEffectType="ProduceExamEffectType_ExamReview"),
        _desc("PlainText", "が3以上の場合、", origin="e2"),
        _desc("ProduceExamEffectType", "好印象", origin="e2", examEffectType="ProduceExamEffectType_ExamReview"),
        _desc("PlainText", "+", origin="e2"),
        _desc("Exam", "3", "CustomizeEffectValue1", "e2", effectValue1=3),
        _desc("ProduceDescription", "レッスン中1回", targetId="Label_ProduceCardMovePositionType_Lost"),
    ]
    card = {
        "id": "p_card-02-men-3_042",
        "name": "虹色ドリーマー+",
        "upgradeCount": 1,
        "stamina": 9,
        "forceStamina": 0,
        "costType": "ExamCostType_Unknown",
        "maxCustomizeCount": 1,
        "produceDescriptions": descs,
        "produceCardCustomizeIds": ["c-rev"],
    }
    T = "ProduceCardGrowEffectType_"
    cust = [{"id": "c-rev", "customizeCount": 1, "description": "", "produceCardGrowEffectIds": ["g-rev"], "producePoint": 70}]
    grow = [{"id": "g-rev", "effectType": T + "ReviewAdd", "value": 3}]
    effects = [
        {"id": "e1", "effectType": "ProduceExamEffectType_ExamReview"},
        {"id": "e2", "effectType": "ProduceExamEffectType_ExamStatusEnchant"},
    ]
    out = card_customs({
        "ProduceCard": [card],
        "ProduceCardCustomize": cust,
        "ProduceCardGrowEffect": grow,
        "ProduceExamEffect": effects,
        "ProduceExamTrigger": [],
        "ProduceCardStatusEnchant": [],
        "ProduceDescriptionProduceCardGrowEffect": [
            {"type": T + "ReviewAdd", "produceCardCustomizeDescription": "好印象+"},
        ],
    })
    e = out["虹色ドリーマー+"]
    assert e["lines"] == ["好印象+4", "以降、ターン終了時、好印象が3以上の場合、好印象+3"]
    assert len(e["variants"]) == 1
    assert e["variants"][0]["lines"] == ["好印象+7", "以降、ターン終了時、好印象が3以上の場合、好印象+3"]
