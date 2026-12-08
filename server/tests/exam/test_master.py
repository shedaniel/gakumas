"""gk.exam.master: matching a schedule read against master data and back-filling its events."""
from gk.exam import master
from gk.exam.compiler import compile_stage
from gk.exam.rulelang import stage_rules

EV = lambda t, text, p=None: {"turn": t, "priority": p or t, "positive": True, "cond": None, "text": text}  # noqa: E731

ROAD = {
    "commit": "1d29cc81e23515c1c78a525de4c7b5ef0909e92a",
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


def test_match_picks_the_family_and_fills_turn_one():
    m = master.match_stage(READ, ROAD)
    assert m and m["key"] == "exam_lesson_buff-0002" and m["stage"] == 18
    assert any("T2" in n and "master T3" in n for n in m["notes"])
    out = master.apply_master(READ, m, ROAD)
    assert out["events"]["1"].startswith("以降、アクティブスキルカード使用後、スランプ")
    assert "2" not in out["events"] and "3" in out["events"]
    assert out["events_ocr"] == READ["events"]
    assert out["rivals"][0]["max"] == 154237 and out["target"] == 154238
    assert out["master"]["schedule"] == "exam_lesson_buff-0002"
    events, _, _ = stage_rules(compile_stage(out))
    assert set(events) == {1, 3, 6, 12, 15}


def test_rematch_uses_the_kept_read():
    once = master.apply_master(READ, master.match_stage(READ, ROAD), ROAD)
    again = master.match_stage(once, ROAD)
    assert again["key"] == "exam_lesson_buff-0002" and again["notes"]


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
