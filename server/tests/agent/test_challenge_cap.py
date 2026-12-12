"""Challenge lesson cap after a partial inventory read or a resumed setup."""
from gk.agent import produce

GEAR = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]


def test_recovered_slot_reaches_the_schedule_and_exam_once():
    state = produce.ProduceState(run_id="partial", week=16, setup_challenge_equipped=GEAR[:2],
                                 items=[*GEAR[1:], "天性の才能"])
    assert state.challenge_items() == GEAR
    assert state.lesson_limit_up() == 90
    assert produce.WeekStatus(week=16).to_status_dict(state)["lesson_limit_up"] == 90
    assert state.to_state_cfg()["challenge_items"] == GEAR
    assert produce.ProduceState.from_dict(state.to_dict()).lesson_limit_up() == 90


def test_clipped_read_does_not_erase_persistent_challenge_items():
    items = produce._merge_battle_items([*GEAR, "天性の才能"], ["天性の才能", GEAR[0]])
    assert set(GEAR).issubset(items)
    assert produce._known_challenge_items(GEAR, ["ボイスレコーダー"]) == GEAR
    assert produce._known_challenge_items([], [*GEAR, "ボイスレコーダー"]) == []


def test_unobserved_challenge_never_awards_a_lesson_bonus():
    state = produce.ProduceState(run_id="unknown", week=16, idol="葛城リーリヤ【Agitato】")
    assert state.lesson_limit_up() == 0
    assert "lesson_limit_up" not in produce.WeekStatus(week=16).to_status_dict(state)
