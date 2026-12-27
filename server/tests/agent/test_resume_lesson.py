"""Restore an interrupted live lesson without reusing the previous solver's HUD readings."""
import asyncio
from gk.agent import produce

from test_produce import FakeProduceRun, _el, _view, _schedule_pair, _CHALLENGE_ITEMS


def _prior(tmp_path):
    st = produce.ProduceState(run_id="prior", week=4, idol="葛城リーリヤ【Agitato】", dry_run=False, status="stopped",
                              stamina=33, max_stamina=36, setup_challenge_equipped=_CHALLENGE_ITEMS,
                              drinks=["初星ホエイプロテイン"], p_points=250,
                              last_battle_spec={"kind": "lesson", "week": 4, "clear_score": 33, "lesson_limit_up": 90},
                              history=[*_schedule_pair(4, "lesson"), {"screen": "lesson_or_exam"}])
    produce.save_run(tmp_path, st)
    return st


def test_resume_lesson_requires_exact_interrupted_session(tmp_path, monkeypatch):
    prior = _prior(tmp_path)
    st = produce.ProduceState(run_id="new", idol=prior.idol, dry_run=False)
    assert not produce._resume_stopped_lesson(tmp_path, st, "older")
    assert not produce._resume_stopped_lesson(tmp_path, st, "../prior")
    st.idol = "月村手毬"
    assert not produce._resume_stopped_lesson(tmp_path, st, "prior")
    st.idol = prior.idol
    assert produce._resume_stopped_lesson(tmp_path, st, "prior")
    assert st.week == 4 and st.p_points == 250 and not st.drinks
    assert st.resume_lesson["stat"] == "vi"
    prior.status = "done"
    produce.save_run(tmp_path, prior)
    assert not produce._resume_stopped_lesson(tmp_path, st, "prior")


def test_sp_dial_overrides_missed_schedule_badge_and_bad_ocr(tmp_path, monkeypatch):
    async def battle(r, think, **kw):
        return "PERFECT"

    async def frame():
        return object()

    monkeypatch.setattr(produce.road, "play_battle", battle)
    monkeypatch.setattr("gk.agent.lesson_hud.lesson_sp_visible", lambda f: True)
    r = FakeProduceRun([], data_dir=tmp_path)
    r.frame = frame
    prior = _prior(tmp_path)
    st = produce.ProduceState(run_id="new", idol=prior.idol, dry_run=False)
    assert produce._resume_stopped_lesson(tmp_path, st, "prior")
    st.setup_challenge_equipped = []
    for state, gap in [(prior, 33), (st, 164)]:
        monkeypatch.setattr(produce, "_parse_battle_mode", lambda *args: (True, gap, None))
        asyncio.run(produce._run_battle_handoff(r, state))
        spec = state.last_battle_spec
        assert (spec["sp"], spec["turns"], spec["clear_score"], spec["perfect_score"]) == (True, 8, 85, 250)
        assert spec["turn_type"] == "vi"


def test_resume_refuses_a_home_frame_without_taps(tmp_path):
    prior = _prior(tmp_path)
    r = FakeProduceRun([_view(_el("button", "プロデュース", .3, .7))],
                       args={"dry_run": "0", "idol": prior.idol, "resume_lesson": "prior"}, data_dir=tmp_path)
    assert "cannot resume" in asyncio.run(produce.produce_play(r))
    assert not r.taps


def test_verification_only_resume_links_only_to_confirmed_matching_lesson(tmp_path):
    prior = _prior(tmp_path)
    failed = produce.ProduceState(run_id="failed", idol=prior.idol, dry_run=False, status="failed", week=4,
                                  last_battle_spec={**prior.last_battle_spec, "sp": True},
                                  history=[{"screen": "lesson_or_exam",
                                            "recommendation": {"action": "handoff_battle"}}])
    produce.save_run(tmp_path, failed)
    st = produce.ProduceState(run_id="new", idol=prior.idol, dry_run=False)
    assert produce._resume_stopped_lesson(tmp_path, st, "failed")
    assert st.resume_lesson["sp"] and st.week == 4
    failed.history.insert(0, {"screen": "lobby"})
    produce.save_run(tmp_path, failed)
    assert not produce._resume_stopped_lesson(tmp_path, st, "failed")


def test_resume_stopped_lesson_allows_passive_scenario_select_transition_and_rejects_tapped(tmp_path):
    """Wave 58G (Run #17 W4): passive (`planned_tap=None`) `scenario_select` transition misclassifications
    between confirmed `Da.レッスン` and `lesson_or_exam` must not block `_resume_stopped_lesson`, while a
    tapped `scenario_select` event must still fail closed."""
    prior = _prior(tmp_path)
    prior.status = "failed"
    prior.history = [
        *prior.history[:-1],
        {"screen": "scenario_select", "week": 4, "recommendation": {"action": "switch_scenario"}, "planned_tap": None},
        {"screen": "popup_reward", "week": 4, "recommendation": {"action": "dismiss_popup"}, "planned_tap": {"label": "?素敵なお仕事"}},
        {"screen": "scenario_select", "week": 4, "recommendation": {"action": "switch_scenario"}, "planned_tap": None},
        {"screen": "unknown", "week": 4, "planned_tap": None},
        prior.history[-1],
    ]
    produce.save_run(tmp_path, prior)
    st = produce.ProduceState(run_id="resume-ok", idol=prior.idol, dry_run=False)
    assert produce._resume_stopped_lesson(tmp_path, st, prior.run_id) is True
    assert st.week == 4 and st.resume_lesson["stat"] == "vi"

    # Negative (fail-closed): an actual scenario_select tap breaks the pre-lesson transition chain.
    prior.history[-3]["planned_tap"] = {"label": "前のシナリオ (<)"}
    produce.save_run(tmp_path, prior)
    st_bad = produce.ProduceState(run_id="resume-bad", idol=prior.idol, dry_run=False)
    assert produce._resume_stopped_lesson(tmp_path, st_bad, prior.run_id) is False


def test_resume_after_verified_stat_gain_matches_multiple_totals(tmp_path):
    prior = _prior(tmp_path)
    prior.stats = {"vo": 469, "da": 190, "vi": 346}
    prior.history.append({"screen": "unknown"})
    produce.save_run(tmp_path, prior)
    state = produce.ProduceState(run_id="next", idol=prior.idol, dry_run=False)
    lines = [
        _el("text", "县Vo.が64上昇した!", .17, .74),
        _el("text", "Da.が66上昇した!", .27, .81),
        _el("text", "Vi.が165上昇した!", .17, .86),
        _el("text", "533", .17, .44),
    ]
    assert not produce._resume_stopped_lesson(tmp_path, state, prior.run_id, reward=_view(*lines))
    view = _view(*lines, _el("text", "511", .75, .44))
    assert produce._resume_stopped_lesson(tmp_path, state, prior.run_id, reward=view)
    assert state.week == 4 and state.resume_lesson is None and state.stamina == prior.stamina
    assert produce.scout_scene(view, state)["planned_tap"]["point"] == list(lines[1].centre)


def test_resume_lesson_closes_scrolled_open_inventory_modal(tmp_path, monkeypatch):
    """`resume_lesson` must close an open `□ 所持スキルカド` modal (scrolled to `捨札`/`除外`) via `閉じる`."""
    prior = produce.ProduceState(
        run_id="prior-w12",
        campaign_origin="prior-w12",
        week=12,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        difficulty="legend",
        scenario="初",
        dry_run=False,
        status="failed",
        stamina=21,
        max_stamina=36,
        setup_challenge_equipped=_CHALLENGE_ITEMS,
        p_points=185,
        last_battle_spec={"kind": "lesson", "week": 12, "sp": True, "turn_type": "vi",
                          "clear_score": 190, "lesson_limit_up": 90},
        history=[*_schedule_pair(12, "lesson"), {"screen": "lesson_or_exam"}],
    )
    produce.save_run(tmp_path, prior)

    def open_inventory(ts):
        v = _view(
            _el("button", "□ 所持スキルカド", 0.0, 0.02, 0.39, 0.04, state="secondary"),
            _el("button", "獲得ガイド", 0.79, 0.03, 0.17, 0.03, state="dim"),
            _el("text", "+捨札 (0)", 0.04, 0.56, 0.20, 0.04),
            _el("icon", "+除外 (0)", 0.03, 0.58, 0.20, 0.10),
            _el("button", "スキルカード(24)", 0.04, 0.79, 0.49, 0.06, state="secondary"),
            _el("button", "Pアイテム", 0.53, 0.79, 0.44, 0.06, state="secondary"),
            _el("button", "閉じる", 0.32, 0.88, 0.36, 0.06, state="secondary"),
        )
        v.ts = ts
        return v

    lesson_hud = _view(
        _el("text", "残り8ターン", 0.05, 0.05, 0.22, 0.04),
        _el("text", "CLEARまで 190", 0.35, 0.10, 0.30, 0.04),
        _el("button", "SKIP", 0.80, 0.60, 0.12, 0.05),
    )
    lesson_hud.ts = 3.0

    class HandedOff(Exception):
        pass

    handed_off = []

    async def fake_battle_handoff(r, st, **kw):
        handed_off.append((st.week, dict(st.resume_lesson or {})))
        raise HandedOff

    monkeypatch.setattr(produce, "_run_battle_handoff", fake_battle_handoff)
    monkeypatch.setattr(produce, "_parse_battle_mode", lambda v, st: (True, 190, None))

    r = FakeProduceRun(
        [open_inventory(1.0), open_inventory(2.0), lesson_hud],
        args={"dry_run": "0", "idol": prior.idol, "plan": prior.plan,
              "difficulty": prior.difficulty, "scenario": prior.scenario,
              "resume_lesson": prior.run_id},
        data_dir=tmp_path,
    )
    try:
        asyncio.run(produce.produce_play(r))
    except HandedOff:
        pass
    assert len(r.taps) == 1
    assert r.taps[0][0] == "閉じる"
    assert handed_off and handed_off[0][0] == 12 and handed_off[0][1]["sp"] is True
