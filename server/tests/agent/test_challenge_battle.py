"""December 12 Agitato stage and trace regressions. No live game or saved data needed."""
import json

import pytest

from gk.agent import produce, road
from gk.exam import compiler, rulelang, sim, stage, traces

ITEMS = ["メイクアップミラー", "はつぼし手鏡（紫）", "初星名刺ケース（橙）"]
TEXT = [
    "【高難易度】授業終了時、好調関係のスキルカードを選択して獲得以降の試験開始時のみ、集中+1ライバルのスコアが15%増加（プロデュース中3回）",
    "【高難易度】スキルカードを3枚獲得するごとに、以降の試験開始時のみ、集中+1パラメータ上昇量増加3%ライバルのスコアが8%増加（プロデュース中5回）",
]


def _config(lesson=False):
    return compiler.compile_stage({
        "deck": ["アピールの基本"] * 6, "turns": ["vi"] * 10, "mults": {"vo": 1, "da": 1, "vi": 1},
        "items": TEXT, "is_lesson": lesson,
        "challenge": {"items": ITEMS, "counts": {"school_end": 3, "every3": 4}},
    })


def _check(s, focus, pct):
    assert s.focus == focus
    assert list(s.pct.get("score_boost", ())) == ([(pct, None)] if pct else [])


def test_challenge_turn_zero_and_live_status_replacement():
    cfg = _config()
    assert not cfg["rules"]["partial"]
    assert [i["name"] for i in stage.stage_items(cfg)] == ITEMS[1:]
    _check(stage.build(cfg, seed=1)[0], 7, 12)
    lesson = _config(True)
    assert not lesson["rules"]["partial"]
    assert lesson["rules"]["items"] == [[], []]
    _check(stage.build(lesson, seed=1)[0], 0, 0)
    del lesson["challenge"]
    assert compiler.ensure_compiled(lesson)["rules"]["items"] == [[], []]

    m = road.Mirror(cfg["deck"], [1.0] * 10, 30, rulelang.load_cards())
    events, items, _ = rulelang.stage_rules(cfg)
    m.s.turn = 1
    sim.add_stage(m.s, events, items, cfg["turns"], now=1)
    sim.seed_challenge(m.s, cfg, items, m.rng)
    m.sync_status({"好調": {"n": 0}}, None, None)
    _check(m.s, 7, 12)
    for _ in range(2):
        m.sync_status({"集中": {"n": 13}, "パラメータ上昇量増加": {"stacks": [[15, None]]}}, None, None)
        _check(m.s, 13, 15)


def test_challenge_resume_rebuilds_once_and_preserves_a_clipped_read():
    cfg = _config()
    row = {"turn": 1, "turns_left": 10, "type": "vi", "mult": 100, "hud": {}, "hand": cfg["deck"][:3],
           "statuses": {"集中": {"n": 13}, "パラメータ上昇量増加": {"pct": 15}}, "play": "SKIP"}
    s, _ = traces.resume_state([row], cfg)
    _check(s, 13, 15)
    m = traces.Mirror(cfg, 4)
    m.sync(dict(row, statuses={}), statuses=True)
    _check(m.s, 7, 12)


def test_unknown_history_or_different_text_stays_partial_and_cache_tracks_counts():
    cfg = _config()
    cfg["challenge"]["counts"] = {}
    assert not rulelang.is_compiled(cfg)
    assert len(compiler.ensure_compiled(cfg)["rules"]["partial"]) == 2
    cfg = _config()
    cfg["items"] = [TEXT[0] + "未知の効果", TEXT[1]]
    assert len(compiler.ensure_compiled(cfg)["rules"]["partial"]) == 1
    cfg = _config()
    cfg["is_lesson"] = True
    assert compiler.ensure_compiled(cfg)["rules"]["items"] == [[], []]


def test_direct_resume_keeps_counts_without_replaying_a_school_week(tmp_path):
    prior = produce.ProduceState(run_id="prior", idol="葛城リーリヤ【Agitato】", dry_run=False,
                                 status="guard_blocked", setup_challenge_equipped=ITEMS,
                                 school_weeks=[1], challenge_triggers={"cards_acquired": 2, "school_end": 1},
                                 history=[{"screen": "week_schedule"}])
    path = produce.save_run(tmp_path, prior)
    st = produce.ProduceState(run_id="new", idol=prior.idol, dry_run=False, started_at=prior.updated_at + 405)
    assert not produce._resume_challenge(tmp_path, st, "setup_wizard")
    assert produce._resume_challenge(tmp_path, st, "week_schedule") == prior.run_id
    st.note_school_week()
    st.note_card_acquired()
    assert st.challenge_triggers == {"cards_acquired": 3, "school_end": 1, "every3": 1, "slot1": 0}
    assert st.rival_mult() == pytest.approx(1.23)
    st.started_at += 901
    assert not produce._resume_challenge(tmp_path, st, "event_choice")
    st.started_at = prior.updated_at + 30
    path.write_text(json.dumps({**prior.to_dict(), "history": [{"screen": "result"}]}))
    assert not produce._resume_challenge(tmp_path, st, "lesson_or_exam")


@pytest.mark.parametrize(("read", "clean"), [
    ("好調が13ターン以上の場合、除外にあるスキルカードを山札のー番下に移動",
     "好調が13ターン以上の場合、除外にあるスキルカードを山札の一番下に移動"),
    ("不可(1夕)直前にメンタルスキルカードを使用していた場合、ァクティブスキルカード使用",
     "直前にメンタルスキルカードを使用していた場合、アクティブスキルカード使用不可(1ターン)"),
    ("好調が10タン以上の場合、タン追加+1", "好調が10ターン以上の場合、ターン追加+1"),
    ("日低下状態好調が3ターン以下の場合、回復1", "好調が3ターン以下の場合、低下状態回復1"),
    ("すべての日低下状態回復", "すべての低下状態回復"),
    ("ターン追加やる気が22以上の場合、+1", "やる気が22以上の場合、ターン追加+1"),
    ("鸿やる気が21以下の場合、ぐ元気増加無効1ターン", "やる気が21以下の場合、元気増加無効1ターン"),
    ("好調が4ターン以上の場合、の絶好調7ターン", "好調が4ターン以上の場合、絶好調7ターン"),
    ("日低下状態回復1集中が7以上の場合、", "集中が7以上の場合、低下状態回復1"),
    ("集中が9以上の場合、低下状態回復1三", "集中が9以上の場合、低下状態回復1"),
    ("やる気が18以下の場合、û消費体力追加2X三", "やる気が18以下の場合、消費体力追加2"),
    ("好印象が24以上の場合、スキルカード使用数追加+1自三", "好印象が24以上の場合、スキルカード使用数追加+1"),
    ("スコアが3200以上の場合、絶好調5ターンボーカルダンス", "スコアが3200以上の場合、絶好調5ターン"),
    ("?ビジュアルスコアが6400以上の場合、スコア+30", "スコアが6400以上の場合、スコア+30"),
    ("好印象が18以上の場合、スキルカー+1ド使用数追加+1", "好印象が18以上の場合、スキルカード使用数追加+1"),
])
def test_saved_schedule_ocr(read, clean):
    rules, _, status = compiler.compile_text(read)
    assert status == "ok" and rules == compiler.compile_text(clean)[0]


def test_adjacent_class_rewards_with_stale_week_and_unchanged_unique():
    st = produce.ProduceState(run_id="early", idol="葛城リーリヤ【Agitato】", setup_challenge_equipped=ITEMS)
    st.note_school_week()
    st.history = [{"week": 1, "screen": "week_schedule", "planned_tap": {"label": "SELECT"},
                   "recommendation": {"kind": "confirm_selected"}}]
    st.note_school_week()
    assert st.school_weeks == [1]
    st.history.append({"week": 1, "screen": "card_pick", "planned_tap": {"label": "受け取る"},
                       "recommendation": {"action": "confirm_card"}})
    st.note_school_week()
    st.note_school_week()
    assert st.school_weeks == [1, 2]
    assert st.challenge_triggers["school_end"] == 2
    name = next(n for n, card in rulelang.load_cards().items() if card.unique and not card.upgraded)
    st.deck = [name]
    st.add_card(name)
    assert st.challenge_triggers["cards_acquired"] == 0


def test_mislabeled_midterm_schedule_replaces_the_whole_exam_spec():
    st = produce.ProduceState(run_id="mid", idol="葛城リーリヤ【Agitato】", setup_challenge_equipped=ITEMS,
                              challenge_triggers={"school_end": 3, "every3": 4})
    spec = produce._exam_battle_spec(st, "final")
    mid = produce._exam_battle_spec(st, "midterm")
    spec["alternate_exam"] = mid
    observed = {2: "好調状態の場合、好調1ターン", 4: "好調が4ターン以上の場合、好調2ターン",
                6: "好調が9ターン以上の場合、好調4ターン三"}
    assert road.confirm_exam_spec(spec, st.idol, {"current": 1, "events": observed}, 10)
    assert spec == mid
    assert spec["battle_utility"]["fail_score"] == spec["pass_target_score"]
    assert spec["rival_mult"] == pytest.approx(1.77)
    cfg, _ = road.apply_battle_spec_gimmicks({"events": {str(k + 1): t for k, t in observed.items()}}, spec)
    assert cfg["events"] == {"3": observed[2], "5": observed[4], "7": observed[6][:-1]}
    assert not compiler.compile_stage(cfg)["rules"]["partial"]
    assert not road.confirm_exam_spec(spec, st.idol, {"current": 1, "events": observed}, 10)


def test_late_final_does_not_become_midterm_from_dial_or_one_row():
    st = produce.ProduceState(run_id="final", idol="葛城リーリヤ【Agitato】")
    spec = produce._exam_battle_spec(st, "final")
    mid = produce._exam_battle_spec(st, "midterm")
    spec["alternate_exam"] = mid
    assert not road.confirm_exam_spec(spec, st.idol, {"events": {2: "好調状態の場合、好調1ターン"}}, 10)
    assert spec["kind"] == "final"
    spec["alternate_exam"] = mid
    assert road.confirm_exam_spec(spec, st.idol, {"heading": "3位以上で中間試験突破", "events": {}}, 2)
    assert spec["kind"] == "midterm"


def test_actual_final_gimmicks_and_caps_survive_recompilation():
    st = produce.ProduceState(run_id="end", idol="葛城リーリヤ【Agitato】")
    spec = produce._exam_battle_spec(st, "final")
    spec["alternate_exam"] = produce._exam_battle_spec(st, "midterm")
    observed = {2: "好調状態の場合、好調2タン", 4: "好調が8ターン以上の場合、集中+3",
                6: "好調が12ターン以上の場合、集中+46", 8: "好調が17ターン以上の場合、好調6ターン"}
    assert not road.confirm_exam_spec(spec, st.idol, {"current": 1, "events": observed}, 12)
    cfg = _config()
    cfg["turns"] = ["vi"] * 12
    cfg["challenge"]["counts"] = {"school_end": 4, "every3": 6}
    cfg["events"] = {str(k + 1): t for k, t in observed.items()}
    corrected, _ = road.apply_battle_spec_gimmicks(cfg, spec)
    compiled = compiler.ensure_compiled(corrected)
    assert compiled["events_ocr"]["7"].endswith("+46")
    assert compiled["rules"]["events"]["7"][0]["then"] == [{"do": "gain", "res": "focus", "amount": 4}]
    s, _ = stage.build(compiled, seed=1)
    _check(s, 8, 15)
    assert not stage.unparsed(s, compiled)


def test_explicit_lesson_resume_restores_the_school_deduplication_key(tmp_path):
    prior = produce.ProduceState(
        run_id="previous", dry_run=False, idol="葛城リーリヤ【Agitato】", week=4, status="stopped",
        setup_challenge_equipped=ITEMS, school_weeks=[1, 2],
        challenge_triggers={"cards_acquired": 5, "school_end": 2, "every3": 1, "slot1": 0},
        last_battle_spec={"kind": "lesson", "week": 4},
        history=[
            {"screen": "week_schedule", "planned_tap": True, "recommendation": {"action": {"kind": "lesson"}}},
            {"screen": "week_schedule", "planned_tap": True, "recommendation": {"kind": "confirm_selected"}},
            {"screen": "lesson_or_exam"},
        ],
    )
    produce.save_run(tmp_path, prior)
    st = produce.ProduceState(run_id="next", dry_run=False, idol=prior.idol)
    assert produce._resume_stopped_lesson(tmp_path, st, prior.run_id)
    assert st.school_weeks == prior.school_weeks and st.challenge_triggers == prior.challenge_triggers
    st.note_card_acquired()
    assert st.challenge_triggers["every3"] == 2


@pytest.mark.parametrize("source", ["piles", "opening_trace"])
def test_live_pile_scan_preserves_excluded_copies(source):
    cfg = _config()
    zones = dict(手札=cfg["deck"][:2], 山札=cfg["deck"][2:3], 捨札=cfg["deck"][3:4], 除外=cfg["deck"][4:])
    cfg["deck_read"] = dict(source=source, complete=True, tab_count=6, zones=zones,
                            counts={z: len(v) for z, v in zones.items()})
    s = traces.Mirror(cfg, 1).s
    assert (s.hand, s.deck, s.discard, s.removed) == ([0, 1], [2], [3], [4, 5])
    assert traces.Mirror(cfg, 0).s.deck == list(range(6))
    cfg["deck_read"]["complete"] = False
    assert traces.Mirror(cfg, 1).s.deck == list(range(6))
    cfg["deck_read"]["complete"] = True
    zones["除外"][0] = "別の札"
    assert traces.Mirror(cfg, 1).s.deck == list(range(6))
