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
