"""Cross-process continuity, using only local JSON and an in-memory controller."""
import asyncio
from collections import Counter
import json
import shutil

import pytest

from gk.agent import campaign_state as cs, final_retry, produce as p
from gk.config import CONFIG
from test_produce import FakeProduceRun, _el, _view

IDOL = "葛城リーリヤ【Agitato】"


def state(name, **kw):
    return p.ProduceState(name, idol=IDOL, dry_run=False, **kw)


def checkpoint(root, **kw):
    st = state("first", campaign_origin="first", week=10, stamina=0, max_stamina=36,
               weeks_remaining=8, weeks_to_exam=0, p_points=445, stats=dict(vo=810, da=415, vi=716),
               school_weeks=[1, 2, 6], rest_weeks=[8], offer_rerolls_used=3,
               deck=["楽観的+", "楽観的+", "無自覚チャーム", "眠気", "スリリング+"],
               custom_cards={"楽観的+": {"variant": "test"}}, drinks=["初星水", "初星水"],
               setup_challenge_equipped=["初星名刺ケース（橙）"], challenge_triggers={"cards_acquired": 9},
               slot20_done={"step3_memory": True}, setup_rental_picked=True, setup_challenge_items_done=True,
               consult_delete_count=1, consult_upgrade_count=2, final_visit_confirmed=True,
               midterm_result={"score": 74393}, last_battle_spec={"kind": "final"},
               retry_context={"pending_ticket": True}, pending_delete=("眠気", "modal", 1.0),
               history=[{"week": 10, "screen": "card_pick", "planned_tap": {"label": "受け取る"},
                         "recommendation": {"action": "confirm_card", "pick": "スリリング+"}}], **kw)
    p.save_run(root, st)
    return st


@pytest.mark.parametrize("status", ["stopped", "running", "max_steps", "guard_blocked", "failed"])
def test_repeated_reentry_keeps_durable_values_without_replaying_actions(tmp_path, status):
    old = checkpoint(tmp_path, status=status)
    token = final_retry._claim_path(tmp_path, old.campaign_origin)
    token.parent.mkdir(parents=True)
    token.write_text("{}")
    p.save_run(tmp_path, p.ProduceState("dry", idol=IDOL, dry_run=True))
    fresh = state("second")
    assert p._resume_challenge(tmp_path, fresh, "card_pick") == old.run_id
    assert not fresh.history and not fresh.guard_audit
    assert not fresh.pending_delete and not fresh.retry_context and not fresh.last_battle_spec
    assert not fresh.tokubetsu_pending_confirm and not fresh.pending_reroll
    for key in (*cs.DURABLE, "drinks"):
        assert getattr(fresh, key) == getattr(old, key), key
    assert fresh.prior_history == old.history
    fresh.history.append({"week": 10, "screen": "popup_reward"})
    fresh.status = "stopped"
    path = p.save_run(tmp_path, fresh)
    row = json.loads(path.read_text())
    assert row["history"] == fresh.history and "prior_history" not in row
    assert row["campaign_parent"] == old.run_id
    after = state("third")
    assert cs.restore(tmp_path, after, expected_id="second") == "second"
    assert after.campaign_sources == ["first", "second"]
    assert after.prior_history == old.history + fresh.history
    assert after.deck == old.deck and after.challenge_triggers == old.challenge_triggers
    assert final_retry._claim_path(tmp_path, after.campaign_origin) == token
    live = p.build_live_payload(after, active=True)
    assert live["campaign_sources"] == after.campaign_sources and live["planned_tap"] is None
    assert cs.fresh_id(tmp_path, "second") != "second"


@pytest.mark.parametrize("change", [
    {"status": "done"}, {"history": [{"screen": "result"}]}, {"post_produce": True},
    {"memory_generated": True}, {"final_rank": "S"}, {"final_score": 1}, {"dry_run": True},
    {"idol": "葛城リーリヤ【白線】"}, {"plan": "ロジック"}, {"scenario": "NIA"},
    {"difficulty": "pro"}, {"campaign_parent": "missing"}, {"campaign_sources": ["wrong"]},
])
def test_rejects_unrelated_or_completed_without_mutating_target(tmp_path, change):
    old = checkpoint(tmp_path)
    (tmp_path / "produce/runs/first.json").write_text(json.dumps({**old.to_dict(), **change}))
    target = state("new")
    initial = target.to_dict()
    with pytest.raises(ValueError):
        cs.restore(tmp_path, target, expected_id="first")
    assert target.to_dict() == initial


def test_newer_live_segment_blocks_named_request_and_wrong_lineage(tmp_path):
    checkpoint(tmp_path)
    p.save_run(tmp_path, state("other", campaign_origin="other", campaign_parent="first"))
    for name in ("first", "other", "../other"):
        with pytest.raises(ValueError):
            cs.restore(tmp_path, state("new"), expected_id=name)


def test_guarded_direct_restore_precedes_initial_write_and_avoids_stale_or_dry_input(tmp_path, monkeypatch):
    old = checkpoint(tmp_path)
    view = _view(_el("text", "Vo.が64上昇した!"), _el("text", "Da.が66上昇した!"),
                 _el("text", "Vi.が165上昇した!"))
    assert p.inspect_produce_screen(view).kind == "popup_reward"
    args = {"max_steps": "1", "dry_run": "1", "idol": IDOL, "resume_campaign": old.run_id}
    run = FakeProduceRun([view], args=args, data_dir=tmp_path)
    assert "dry_run" in asyncio.run(p.produce_play(run))
    assert not run.taps and len(list(p.runs_dir(tmp_path).glob("*.json"))) == 1
    before = []
    save = p.save_run

    def capture(path, target, *a, **kw):
        before.append(target.to_dict())
        return save(path, target, *a, **kw)
    monkeypatch.setattr(p, "save_run", capture)
    monkeypatch.setattr(p, "make_run_id", lambda *args: old.run_id)
    run = FakeProduceRun([view], args={**args, "dry_run": "0", "resume_campaign": ""}, data_dir=tmp_path)
    asyncio.run(p.produce_play(run))
    assert before[0]["campaign_parent"] == "first" and before[0]["deck"] == old.deck
    assert before[0]["run_id"] != "first" and before[0]["history"] == []
    bad = FakeProduceRun([view], args={**args, "dry_run": "0"}, data_dir=tmp_path)
    assert "stopped safely" in asyncio.run(p.produce_play(bad)) and not bad.taps


def test_w7_to_w10_joins_complete_opening_and_exactly_one_post_lesson_reward(tmp_path):
    trace = next((CONFIG.data / "road/traces").glob("*-produce-lesson-*1797084408.config.json"), None)
    if trace is None:
        pytest.skip("requires archived W7 opening")
    files = [f for f in (CONFIG.data / "produce/runs").glob("20261212-*.json")
             if "20261212-101537" <= f.stem[:15] <= "20261212-143532"]
    for src in files:
        shutil.copyfile(src, p.runs_dir(tmp_path) / src.name)
    folder = tmp_path / "road/traces"
    folder.mkdir(parents=True)
    shutil.copyfile(trace, folder / trace.name)
    source = max(files).stem
    st = state("new")
    assert cs.restore(tmp_path, st, expected_id=source, interrupted_battle=True) == source
    assert st.week == 9 and st.rest_weeks == [8] and not st.drinks
    assert st.campaign_origin == min(files).stem
    assert len(st.deck) == 17 and Counter(st.deck)["楽観的+"] == 2
    assert st.resume_evidence["deck"]["reward_cards"] == ["スリリング+"]
    assert st.resume_evidence["deck"]["opening_count"] == 16 and st.deck.count("スリリング+") == 1
    assert st.challenge_triggers["cards_acquired"] == 9
    cfg = json.loads(trace.read_text())
    cfg["deck_read"]["tab_count"] -= 1
    assert cs._opening(cfg) is None
    p.save_run(tmp_path, st)
    again = state("last")
    cs.restore(tmp_path, again, expected_id=st.run_id)
    assert again.deck == st.deck and again.rest_weeks == [8]
    assert again.prior_history == st.prior_history


def test_lobby_missing_expired_or_conflicting_identity_never_creates_a_segment(tmp_path):
    args = {"idol": IDOL, "max_steps": "1", "dry_run": "0"}
    lobby = _view(_el("button", "プロデュース中"), _el("button", "ミッション"), _el("text", "10週目"))
    popup = _view(_el("text", "Vo.が64上昇した!"), _el("text", "Da.が66上昇した!"), _el("text", "Vi.が165上昇した!"))
    for view in (lobby, popup):
        run = FakeProduceRun([view], args=args, data_dir=tmp_path)
        assert "stopped safely" in asyncio.run(p.produce_play(run))
        assert not run.taps and not list(p.runs_dir(tmp_path).glob("*.json"))
    first = checkpoint(tmp_path)
    snapshot = first.to_dict()
    snapshot["updated_at"] -= 901
    path = p.runs_dir(tmp_path) / "first.json"
    path.write_text(json.dumps(snapshot))
    run = FakeProduceRun([lobby], args=args, data_dir=tmp_path)
    assert "stopped safely" in asyncio.run(p.produce_play(run))
    assert not run.taps and len(list(p.runs_dir(tmp_path).glob("*.json"))) == 1
    lobby.elements[-1].text = "3週目"
    named = {**args, "resume_campaign": first.run_id}
    run = FakeProduceRun([lobby], args=named, data_dir=tmp_path)
    assert "stopped safely" in asyncio.run(p.produce_play(run))
    assert not run.taps and len(list(p.runs_dir(tmp_path).glob("*.json"))) == 1
    lobby.elements[-1].text = "10週目"
    run = FakeProduceRun([lobby], args=named, data_dir=tmp_path)
    asyncio.run(p.produce_play(run))
    assert [tap[0] for tap in run.taps] == ["プロデュース中"]
    latest = cs.segments(tmp_path, state("next"))[-1]
    assert latest["campaign_parent"] == "first" and latest["deck"] == first.deck


def test_attached_campaign_ignores_partial_grid_with_same_count_and_missing_upgrade(tmp_path):
    from types import SimpleNamespace
    old = checkpoint(tmp_path)
    st = state("new")
    cs.restore(tmp_path, st)
    p._picker_eval_state_cfg(st, [SimpleNamespace(name=n.removesuffix("+")) for n in old.deck],
                             sync_threshold=1)
    assert st.deck == old.deck


def test_battle_interruption_cannot_skip_dedicated_verification(tmp_path):
    st = checkpoint(tmp_path, status="failed")
    st.history.extend([{"screen": "lesson_or_exam", "recommendation": {"action": "handoff_battle"}},
                       {"screen": "unknown"}])
    p.save_run(tmp_path, st)
    fresh = state("new")
    assert not p._resume_challenge(tmp_path, fresh, "lesson_or_exam")
    assert fresh.campaign_parent is None
    assert cs.restore(tmp_path, fresh, expected_id=st.run_id, interrupted_battle=True) == st.run_id
    assert fresh.deck == st.deck and not fresh.drinks


def test_partial_battle_preserves_prior_item_effects_and_last_valid_stats(tmp_path, monkeypatch):
    st = checkpoint(tmp_path)
    st.history.append({"screen": "week_schedule", "stats": st.stats.copy()})
    st.stats["vi"] = 9999
    st.items.append("仲良しアルバム")
    p.save_run(tmp_path, st)
    fresh = state("new")
    cs.restore(tmp_path, fresh)
    assert fresh.to_state_cfg()["stats"]["vi"] == 716

    async def battle(run, *args, **kwargs):
        run.battle_result = {"items": ["天性の才能"], "deck": ["眠気"] * len(st.deck)}
        return "PERFECT"

    monkeypatch.setattr(p.road, "play_battle", battle)
    asyncio.run(p._run_battle_handoff(FakeProduceRun([], data_dir=tmp_path), fresh, is_lesson=True))
    assert "仲良しアルバム" in fresh.items and fresh.deck == st.deck


def test_conflicting_event_and_parent_links_are_not_used(tmp_path):
    checkpoint(tmp_path)
    st = state("second")
    cs.restore(tmp_path, st)
    st.history = [{"screen": "lesson_or_exam", "resume_exam": "other-campaign"}]
    p.save_run(tmp_path, st)
    with pytest.raises(ValueError, match="conflicting campaign"):
        cs.restore(tmp_path, state("third"), expected_id=st.run_id)


def test_restore_seeds_stat_filters_and_blocks_wave18e_post_resume_dip(tmp_path):
    from gk.agent import weekly

    hakusen = "葛城リーリヤ【白線】"
    prior = p.ProduceState(
        "20261220-220347-prev",
        idol=hakusen,
        dry_run=False,
        campaign_origin="20261220-220347-prev",
        week=4,
        stamina=39,
        max_stamina=45,
        p_points=0,
        stats={"vo": 110, "da": 222, "vi": 540},
        deck=["笑顔の基本", "目線の基本", "眠気"],
        drinks=[],
    )
    p.save_run(tmp_path, prior)

    resumed = p.ProduceState("20261220-223221-next", idol=hakusen, dry_run=False)
    assert cs.restore(tmp_path, resumed, expected_id=prior.run_id) == prior.run_id
    assert all(resumed._stat_filter.seeded(k) for k in ("vo", "da", "vi"))
    assert resumed._stat_filter.confirmed("vi") == 540
    assert resumed._weekly_stat_filter.confirmed("vi") == 540

    # Wave 18E W5 steps 14-16: post-resume Vi misreads 10 -> 1 -> 10 must hold 540.
    for bad_vi in (10, 1, 10):
        resumed.update_from_week(p.WeekStatus(week=5, stats={"vo": 171, "da": 403, "vi": bad_vi}))
        assert resumed.stats == {"vo": 171, "da": 403, "vi": 540}
        assert resumed.stats_suspect["vi"] == bad_vi

    # Weekly forecast filter also rejects a first-frame post-resume Vi: 540 -> 10 dip.
    w5_event = {
        "screen": "week_schedule",
        "week": 5,
        "ts": resumed.started_at + 10.0,
        "stats": {"vo": 171, "da": 403, "vi": 10},
        "planned_tap": {"label": "休む"},
        "recommendation": {"kind": "rest"},
    }
    obs = weekly.observation(
        w5_event,
        resumed.to_dict(),
        [],
        stat_filter=resumed._weekly_stat_filter,
    )
    assert obs is not None
    assert obs["stats"] == {"vo": 171, "da": 403, "vi": 540}
    assert "filtered_drop_vi" in obs["assumptions"]

    # Step 17: subsequent valid gain 540 -> 638 commits immediately and clears pending.
    resumed.update_from_week(p.WeekStatus(week=5, stats={"vo": 171, "da": 403, "vi": 638}))
    assert resumed.stats == {"vo": 171, "da": 403, "vi": 638}
    assert "vi" not in resumed.stats_suspect

    # Genuine 3-frame consistent lower value still recovers if saved state was an overestimate.
    over = p.ProduceState("20261220-223222-over", idol=hakusen, dry_run=False)
    assert cs.restore(tmp_path, over, expected_id=prior.run_id) == prior.run_id
    for _ in range(2):
        over.update_from_week(p.WeekStatus(week=5, stats={"vo": 171, "da": 403, "vi": 320}))
        assert over.stats["vi"] == 540
    over.update_from_week(p.WeekStatus(week=5, stats={"vo": 171, "da": 403, "vi": 320}))
    assert over.stats["vi"] == 320


def test_restore_validates_saved_stats_and_resets_stale_stat_filter(tmp_path):
    # Corrupted/zero axes stay unseeded rather than acting as a hard floor.
    bad = checkpoint(tmp_path)
    bad.stats = {"vo": 810, "da": 0, "vi": 9999}
    p.save_run(tmp_path, bad)
    fresh = state("after-bad")
    assert cs.restore(tmp_path, fresh, expected_id=bad.run_id) == bad.run_id
    assert fresh._stat_filter.confirmed("vo") == 810
    assert not fresh._stat_filter.seeded("da")
    assert not fresh._stat_filter.seeded("vi")
    fresh.update_from_week(p.WeekStatus(week=10, stats={"vo": 10, "da": 415, "vi": 716}))
    assert fresh.stats == {"vo": 810, "da": 415, "vi": 716}

    # Placeholder {100, 100, 100} leaves filters unseeded.
    placeholder = state(
        "placeholder",
        campaign_origin="placeholder",
        week=1,
        stamina=30,
        max_stamina=36,
        p_points=0,
        stats={"vo": 100, "da": 100, "vi": 100},
        deck=["楽観的+", "眠気"],
        drinks=[],
    )
    p.save_run(tmp_path, placeholder)
    fresh_ph = state("after-placeholder")
    assert cs.restore(tmp_path, fresh_ph, expected_id=placeholder.run_id) == placeholder.run_id
    assert all(not fresh_ph._stat_filter.seeded(k) for k in ("vo", "da", "vi"))
    assert all(not fresh_ph._weekly_stat_filter.seeded(k) for k in ("vo", "da", "vi"))

    # Reused target with stale filter state is cleanly reset to the restored campaign stats,
    # and a saved real 100 on one axis is seeded when the other axes have moved.
    early = state(
        "early",
        campaign_origin="early",
        week=4,
        stamina=30,
        max_stamina=36,
        p_points=0,
        stats={"vo": 100, "da": 222, "vi": 540},
        deck=["楽観的+", "眠気"],
        drinks=[],
    )
    p.save_run(tmp_path, early)
    reused = state("reused", stats={"vo": 2200, "da": 2200, "vi": 2200})
    reused.update_from_week(p.WeekStatus(week=10, stats={"vo": 1200, "da": 2200, "vi": 2200}))
    assert reused._stat_filter.pending("vo") is not None
    assert cs.restore(tmp_path, reused, expected_id=early.run_id) == early.run_id
    assert reused._stat_filter.confirmed("vo") == 100
    assert reused._stat_filter.confirmed("vi") == 540
    assert reused._stat_filter.pending("vo") is None
    reused.update_from_week(p.WeekStatus(week=10, stats={"vo": 10, "da": 222, "vi": 10}))
    assert reused.stats == {"vo": 100, "da": 222, "vi": 540}


def _hakusen_state(name, **kw):
    return p.ProduceState(
        name,
        idol="葛城リーリヤ【白線】",
        plan="ロジック",
        scenario="初",
        difficulty="legend",
        dry_run=False,
        **kw,
    )


def test_restore_rolls_back_unacked_confirm_custom_after_data_update(tmp_path):
    from gk.agent import training, training_debit

    v1 = {
        "effects": [{"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"}],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1"],
        "pick_counts": [1, 0, 0],
    }
    v2 = {
        "effects": [
            {"kind": "value", "line": "好印象の200%分パラメータ上昇", "to": "好印象の235%分パラメータ上昇"},
            {"kind": "add", "to": "好印象+2", "after": "好印象の235%分パラメータ上昇"},
        ],
        "source": "master",
        "picks": ["好印象分パラメータ+ Lv1 + 好印象追加"],
        "pick_counts": [1, 0, 1],
    }
    other_v = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
        "source": "master",
        "picks": ["好印象+"],
        "pick_counts": [0, 1],
    }

    parent = _hakusen_state(
        "seg-1",
        campaign_origin="seg-1",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=490,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["手拍子+", "止められない想い+", "眠気"],
        drinks=["初星スペシャル青汁"],
        custom_cards={"手拍子+": v1, "止められない想い+": other_v},
        custom_card_slots={"手拍子+": [2, 6], "止められない想い+": [8, 6]},
        custom_receipts={
            "手拍子+": {"variant": v1, "slot": [2, 6], "copies": 1},
            "止められない想い+": {"variant": other_v, "slot": [8, 6], "copies": 1},
        },
        tokubetsu_customize_count=1,
        history=[
            {
                "step": 1,
                "screen": "consult",
                "week": 17,
                "p_points": 490,
                "planned_tap": {"label": "手拍子+をカスタマイズしました"},
                "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "手拍子+", "cost": 40, "balance": 490}},
            }
        ],
    )
    p.save_run(tmp_path, parent)

    seg2 = _hakusen_state(
        "seg-2",
        campaign_origin="seg-1",
        campaign_parent="seg-1",
        campaign_sources=["seg-1"],
        status="stopped",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=420,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["手拍子+", "止められない想い+", "眠気"],
        drinks=["初星スペシャル青汁"],
        custom_cards={"手拍子+": v2, "止められない想い+": other_v},
        custom_card_slots={"手拍子+": [2, 6], "止められない想い+": [8, 6]},
        custom_receipts={
            "手拍子+": {"variant": v1, "slot": [2, 6], "copies": 1},
            "止められない想い+": {"variant": other_v, "slot": [8, 6], "copies": 1},
        },
        tokubetsu_customize_count=1,
        history=[
            {
                "step": 1,
                "screen": "consult",
                "week": 17,
                "p_points": 490,
                "planned_tap": {"label": "実行する"},
                "recommendation": {"best": {"kind": "tap_customize_confirm", "target": "手拍子+", "cost": 70}},
                "training": {"budget": 490},
            },
            {
                "step": 2,
                "screen": "consult",
                "week": 17,
                "p_points": 490,
                "planned_tap": {"label": "実行する"},
                "recommendation": {
                    "best": {
                        "kind": "confirm_customize",
                        "target": "手拍子+",
                        "option": "好印象追加",
                        "variant": v2,
                        "cost": 70,
                    }
                },
                "training": {"budget": 490},
            },
            {
                "step": 3,
                "screen": "consult",
                "week": 17,
                "p_points": 420,
                "planned_tap": None,
                "recommendation": {"best": {"kind": "wait_training_grid"}},
            },
            {
                "step": 4,
                "screen": "unknown",
                "week": 17,
                "p_points": 420,
                "planned_tap": None,
                "recommendation": None,
                "reason": "In-produce transition limit reached (24/24) · server data update modal (データ更新)",
            },
        ],
    )
    p.save_run(tmp_path, seg2)

    resumed = _hakusen_state("seg-3")
    assert cs.restore(tmp_path, resumed, expected_id="seg-2") == "seg-2"
    assert resumed.p_points == 490
    assert resumed.custom_cards["手拍子+"] == v1
    assert resumed.custom_receipts["手拍子+"]["variant"] == v1
    assert resumed.custom_cards["止められない想い+"] == other_v
    assert resumed.tokubetsu_customize_count == 1
    assert resumed.resume_evidence["unacked_confirm_custom_rollback"] == {
        "segment": "seg-2",
        "card": "手拍子+",
        "cost": 70,
        "p_points_restored": 490,
        "had_prior_receipt": True,
    }
    assert (training_debit.last_training_action(resumed) or {}).get("kind") != "confirm_customize"
    assert training.visit_count(resumed) == 1


def test_restore_rolls_back_first_time_unacked_confirm_custom_and_visit_count(tmp_path):
    from gk.agent import training

    v1 = {
        "effects": [{"kind": "value", "line": "好印象+5", "to": "好印象+8"}],
        "source": "master",
        "picks": ["好印象+"],
        "pick_counts": [0, 1],
    }
    parent = _hakusen_state(
        "first-1",
        campaign_origin="first-1",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=300,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["止められない想い+", "眠気"],
        drinks=[],
        custom_cards={},
        custom_card_slots={},
        custom_receipts={},
        tokubetsu_customize_count=0,
    )
    p.save_run(tmp_path, parent)

    seg2 = _hakusen_state(
        "first-2",
        campaign_origin="first-1",
        campaign_parent="first-1",
        campaign_sources=["first-1"],
        status="stopped",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=230,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["止められない想い+", "眠気"],
        drinks=[],
        custom_cards={"止められない想い+": v1},
        custom_card_slots={"止められない想い+": [8, 6]},
        custom_receipts={},
        tokubetsu_customize_count=1,
        history=[
            {
                "step": 1,
                "screen": "consult",
                "week": 17,
                "p_points": 300,
                "planned_tap": {"label": "実行する"},
                "recommendation": {
                    "best": {
                        "kind": "confirm_customize",
                        "target": "止められない想い+",
                        "option": "好印象+",
                        "variant": v1,
                        "cost": 70,
                    }
                },
                "training": {"budget": 300},
            },
            {
                "step": 2,
                "screen": "unknown",
                "week": 17,
                "p_points": 230,
                "planned_tap": None,
                "reason": "server data update modal (データ更新)",
            },
        ],
    )
    p.save_run(tmp_path, seg2)

    resumed = _hakusen_state("first-3")
    assert cs.restore(tmp_path, resumed, expected_id="first-2") == "first-2"
    assert resumed.p_points == 300
    assert resumed.custom_cards == {}
    assert resumed.custom_card_slots == {}
    assert resumed.custom_receipts == {}
    assert resumed.tokubetsu_customize_count == 0
    assert training.visit_count(resumed) == 0


@pytest.mark.parametrize("case", [
    "no_confirm_history",
    "different_target",
    "already_acked",
    "wrong_p_points",
    "not_interrupted",
    "second_card_corrupted",
])
def test_restore_rejects_genuine_custom_receipts_mismatch(tmp_path, case):
    v1 = {"effects": [{"kind": "value", "line": "A", "to": "B"}], "source": "master", "picks": ["p1"], "pick_counts": [1, 0, 0]}
    v2 = {"effects": [{"kind": "value", "line": "A", "to": "C"}], "source": "master", "picks": ["p2"], "pick_counts": [1, 0, 1]}
    other1 = {"effects": [{"kind": "value", "line": "X", "to": "Y"}], "source": "master", "picks": ["x1"], "pick_counts": [0, 1]}
    other2 = {"effects": [{"kind": "value", "line": "X", "to": "Z"}], "source": "master", "picks": ["x2"], "pick_counts": [0, 2]}

    custom_cards = {"手拍子+": v2, "止められない想い+": other1}
    custom_slots = {"手拍子+": [2, 6], "止められない想い+": [8, 6]}
    custom_receipts = {
        "手拍子+": {"variant": v1, "slot": [2, 6], "copies": 1},
        "止められない想い+": {"variant": other1, "slot": [8, 6], "copies": 1},
    }
    p_points = 420
    confirm_ev = {
        "step": 1,
        "screen": "consult",
        "week": 17,
        "p_points": 490,
        "planned_tap": {"label": "実行する"},
        "recommendation": {"best": {"kind": "confirm_customize", "target": "手拍子+", "variant": v2, "cost": 70}},
    }
    unknown_ev = {"step": 2, "screen": "unknown", "week": 17, "p_points": 420, "planned_tap": None, "reason": "データ更新"}
    history = [confirm_ev, unknown_ev]

    if case == "no_confirm_history":
        history = [unknown_ev]
    elif case == "different_target":
        confirm_ev["recommendation"]["best"]["target"] = "止められない想い+"
    elif case == "already_acked":
        history = [
            confirm_ev,
            {
                "step": 2,
                "screen": "consult",
                "week": 17,
                "p_points": 420,
                "planned_tap": {"label": "手拍子+をカスタマイズしました"},
                "recommendation": {"best": {"kind": "ack_custom_receipt", "target": "手拍子+", "cost": 70, "balance": 420}},
            },
            unknown_ev,
        ]
    elif case == "wrong_p_points":
        p_points = 490
    elif case == "not_interrupted":
        history = [
            confirm_ev,
            {"step": 2, "screen": "consult", "week": 17, "p_points": 420, "planned_tap": None, "reason": "stopped"},
        ]
    elif case == "second_card_corrupted":
        custom_cards["止められない想い+"] = other2

    seg = _hakusen_state(
        f"bad-{case}",
        campaign_origin=f"bad-{case}",
        status="stopped",
        week=17,
        stamina=45,
        max_stamina=45,
        p_points=p_points,
        stats={"vo": 1100, "da": 1068, "vi": 2389},
        deck=["手拍子+", "止められない想い+", "眠気"],
        drinks=[],
        custom_cards=custom_cards,
        custom_card_slots=custom_slots,
        custom_receipts=custom_receipts,
        tokubetsu_customize_count=1,
        history=history,
    )
    p.save_run(tmp_path, seg)

    target = _hakusen_state(f"res-{case}")
    initial = target.to_dict()
    with pytest.raises(ValueError, match="inconsistent saved custom_receipts"):
        cs.restore(tmp_path, target, expected_id=seg.run_id)
    assert target.to_dict() == initial


def test_explicit_resume_with_blank_idol_adopts_checkpoint_identity_and_preserves_guards(tmp_path):
    saved = _hakusen_state(
        "20261223-031946-初-legend-葛城リーリヤ_白線_",
        campaign_origin="20261223-031946-初-legend-葛城リーリヤ_白線_",
        status="failed",
        week=2,
        stamina=40,
        max_stamina=45,
        p_points=120,
        stats={"vo": 200, "da": 187, "vi": 223},
        deck=["笑顔の基本", "もう怖くないから", "リズミカル+", "みんな大好き+"],
        items=["夢へのライフログ", "素敵なお仕事"],
        drinks=["ブーストエキス"],
        history=[{"step": 101, "screen": "event_choice", "week": 2}],
    )
    p.save_run(tmp_path, saved)

    # Exact live bug: resume_campaign given with blank idol & plan (default ProduceState plan='センス').
    blank = p.ProduceState("resume-blank", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    assert blank.idol == "" and blank.plan == "センス" and not blank.plan_explicit
    assert cs.restore(tmp_path, blank, expected_id=saved.run_id) == saved.run_id
    assert blank.idol == "葛城リーリヤ【白線】"
    assert blank.plan == "ロジック"
    assert blank.known_plan == "ロジック"
    assert blank.specialty == "好印象"
    assert blank.week == 2 and blank.stats == {"vo": 200, "da": 187, "vi": 223}
    assert blank.deck == saved.deck and blank.drinks == ["ブーストエキス"]

    # End-to-end dry_run verification on live Week 2 授業 event_choice (with P-item Vi 223 -> 234).
    view = _view(
        _el("button", "授業"),
        _el("button", "審査基準 300"),
        _el("icon", "200"),
        _el("icon", "187"),
        _el("icon", "234"),
        _el("button", "ダンス上昇+100 好印象関係のスキルカードを選択して獲得"),
        _el("button", "楽しい戦国時代を"),
        _el("button", "幕末の動乱を"),
        _el("button", "阿国の逸話を"),
        _el("button", "早送り"),
        _el("text", "40/45"),
        _el("text", "120"),
    )
    assert p.inspect_produce_screen(view).kind == "event_choice"
    run = FakeProduceRun(
        [view],
        args={"dry_run": "1", "idol": "", "plan": "", "resume_campaign": saved.run_id, "max_steps": "1"},
        data_dir=tmp_path,
    )
    assert asyncio.run(p.produce_play(run)) == "dry_run: matching campaign checkpoint"
    assert not run.taps

    # Automatic continuation (no expected_id) with blank idol must still fail closed.
    auto = p.ProduceState("resume-auto", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    auto_initial = auto.to_dict()
    with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
        cs.restore(tmp_path, auto)
    assert auto.to_dict() == auto_initial

    # Explicit conflicting plan, wrong scenario/difficulty, or non-exact idol must still fail closed.
    for kw in (
        {"idol": "", "plan": "センス"},
        {"idol": "", "plan": "", "difficulty": "pro"},
        {"idol": "", "plan": "", "scenario": "NIA"},
        {"idol": "白線", "plan": ""},
        {"idol": IDOL, "plan": ""},
    ):
        bad = p.ProduceState("resume-bad", dry_run=False, **kw)
        initial = bad.to_dict()
        with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
            cs.restore(tmp_path, bad, expected_id=saved.run_id)
        assert bad.to_dict() == initial

    # Completed campaign must still fail closed even with blank idol + explicit expected_id.
    for change in ({"status": "done"}, {"post_produce": True}, {"final_rank": "S"}, {"history": [{"screen": "result"}]}):
        (tmp_path / "produce/runs" / f"{saved.run_id}.json").write_text(json.dumps({**saved.to_dict(), **change}))
        target = p.ProduceState("resume-done", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
        initial = target.to_dict()
        with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
            cs.restore(tmp_path, target, expected_id=saved.run_id)
        assert target.to_dict() == initial


def test_explicit_resume_with_blank_idol_still_rejects_mismatched_lineage_idol(tmp_path):
    parent = checkpoint(tmp_path)  # IDOL = 葛城リーリヤ【Agitato】 (センス)
    child = _hakusen_state(
        "second",
        campaign_origin="first",
        campaign_parent="first",
        campaign_sources=["first"],
        status="failed",
        week=10,
        stamina=30,
        max_stamina=45,
        p_points=100,
        stats={"vo": 500, "da": 500, "vi": 500},
        deck=["笑顔の基本", "もう怖くないから"],
        drinks=[],
    )
    p.save_run(tmp_path, child)
    target = p.ProduceState("third", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    initial = target.to_dict()
    with pytest.raises(ValueError, match="inconsistent campaign lineage"):
        cs.restore(tmp_path, target, expected_id="second")
    assert target.to_dict() == initial


def test_explicit_resume_allows_null_campaign_origin_on_explicit_parent_ancestors(tmp_path):
    """Explicit campaign_parent chain succeeds when earlier segments predated campaign_origin stamping."""
    seg1 = p.ProduceState(
        "seg1", scenario="初", difficulty="legend", idol="", plan="センス", dry_run=False,
        status="stopped", week=1, stamina=45, max_stamina=45, p_points=100,
        stats={"vo": 100, "da": 100, "vi": 100}, deck=["基本"], drinks=[],
    )
    seg1.started_at, seg1.updated_at = 100.0, 101.0
    seg1.campaign_origin = None
    seg1.campaign_sources = []
    p.save_run(tmp_path, seg1)

    seg2 = p.ProduceState(
        "seg2", scenario="初", difficulty="legend", idol="葛城リーリヤ【Agitato】", plan="センス", dry_run=False,
        status="stopped", week=5, stamina=45, max_stamina=45, p_points=153,
        stats={"vo": 375, "da": 357, "vi": 524}, deck=["基本"], drinks=["ブーストエキス"],
    )
    seg2.started_at, seg2.updated_at = 200.0, 201.0
    seg2.campaign_origin = "seg1"
    seg2.campaign_parent = "seg1"
    seg2.campaign_sources = ["seg1"]
    p.save_run(tmp_path, seg2)

    target = p.ProduceState("seg3", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    restored = cs.restore(tmp_path, target, expected_id="seg2")
    assert restored == "seg2"
    assert target.campaign_sources == ["seg1", "seg2"]
    assert target.campaign_origin == "seg1"
    assert target.idol == "葛城リーリヤ【Agitato】"


def test_reconcile_opening_complete_drops_phantom_and_preserves_customs(monkeypatch):
    # Direct reconcile_opening(..., complete=True): drops absent phantom card while
    # preserving tracked order, permanent upgrade status, and adding genuinely new cards.
    tracked = ["至高のエンタメ+", "楽観的", "楽観的+", "アドリブ", "眠気"]
    observed = ["眠気", "楽観的+", "至高のエンタメ", "楽観的+", "天真爛漫"]
    assert cs.reconcile_opening(tracked, observed, complete=True) == [
        "至高のエンタメ+", "楽観的", "楽観的+", "眠気", "天真爛漫",
    ]
    # Exact matches take priority over upgrade variants when dropping an excess copy.
    assert cs.reconcile_opening(["楽観的", "楽観的+", "アドリブ", "眠気"], ["楽観的+", "眠気"], complete=True) == [
        "楽観的+", "眠気",
    ]
    # Empty observed list never wipes tracked deck even if complete=True.
    assert cs.reconcile_opening(tracked, [], complete=True) == tracked

    # End-to-end battle handoff preserves custom_cards / slots / receipts on all kept cards.
    custom_v = {
        "effects": [{"kind": "value", "line": "好調+3", "to": "好調+4"}],
        "source": "master",
        "picks": ["好調+"],
        "pick_counts": [1, 0],
    }
    st = state(
        "complete-handoff",
        week=16,
        deck=["至高のエンタメ+", "楽観的", "アドリブ", "眠気"],
        custom_cards={"至高のエンタメ+": custom_v},
        custom_card_slots={"至高のエンタメ+": [3, 5]},
        custom_receipts={"至高のエンタメ+": {"variant": custom_v, "slot": [3, 5], "copies": 1}},
    )

    async def battle(run, *args, **kwargs):
        run.battle_result = {
            "deck": ["眠気", "楽観的+", "至高のエンタメ+"],
            "deck_read": {
                "opening": True,
                "complete": True,
                "source": "piles",
                "turn_at_scan": 1,
                "tab_count": 3,
                "permanent_inventory": {"status": "verified_opening", "count": 3},
            },
            "read_deck_complete": True,
        }
        return "PERFECT"

    monkeypatch.setattr(p.road, "play_battle", battle)
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))
    # Verified Turn-1 opening with no battle-start upgrade P-item promotes 楽観的 -> 楽観的+.
    assert st.deck == ["至高のエンタメ+", "楽観的+", "眠気"]
    assert st.custom_cards == {"至高のエンタメ+": custom_v}
    assert st.custom_card_slots == {"至高のエンタメ+": [3, 5]}
    assert st.custom_receipts == {"至高のエンタメ+": {"variant": custom_v, "slot": [3, 5], "copies": 1}}


def test_reconcile_opening_promote_upgrades_and_guards(monkeypatch):
    # Positive: promote_upgrades=True promotes X -> X+ while never demoting X+ -> X.
    assert cs.reconcile_opening(
        ["無自覚チャーム", "至高のエンタメ+"],
        ["至高のエンタメ", "無自覚チャーム+"],
        complete=True,
        promote_upgrades=True,
    ) == ["無自覚チャーム+", "至高のエンタメ+"]

    # Negative: promote_upgrades=False (default) keeps tracked X unchanged.
    assert cs.reconcile_opening(
        ["無自覚チャーム", "至高のエンタメ+"],
        ["至高のエンタメ", "無自覚チャーム+"],
        complete=True,
        promote_upgrades=False,
    ) == ["無自覚チャーム", "至高のエンタメ+"]

    # End-to-end battle handoff promotes X -> X+ on verified complete Turn-1 opening...
    def make_battle(turn_at_scan=1):
        async def battle(run, *args, **kwargs):
            run.battle_result = {
                "deck": ["無自覚チャーム+", "至高のエンタメ"],
                "deck_read": {
                    "opening": True,
                    "complete": True,
                    "source": "piles",
                    "turn_at_scan": turn_at_scan,
                    "tab_count": 2,
                    "permanent_inventory": {"status": "verified_opening", "count": 2},
                },
                "read_deck_complete": True,
            }
            return "PERFECT"
        return battle

    st_ok = state("t1-promote", week=12, deck=["無自覚チャーム", "至高のエンタメ+"], items=[])
    monkeypatch.setattr(p.road, "play_battle", make_battle(turn_at_scan=1))
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st_ok, is_lesson=True))
    assert st_ok.deck == ["無自覚チャーム+", "至高のエンタメ+"]

    # ...but NOT when a battle-start/in-battle card-upgrade P-item is equipped...
    st_item = state("t1-item-guard", week=12, deck=["無自覚チャーム", "至高のエンタメ+"], items=["初恋の証・広"])
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st_item, is_lesson=True))
    assert st_item.deck == ["無自覚チャーム", "至高のエンタメ+"]

    # ...and NOT when turn_at_scan != 1.
    st_t2 = state("t2-guard", week=12, deck=["無自覚チャーム", "至高のエンタメ+"], items=[])
    monkeypatch.setattr(p.road, "play_battle", make_battle(turn_at_scan=2))
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st_t2, is_lesson=True))
    assert st_t2.deck == ["無自覚チャーム", "至高のエンタメ+"]


def test_reconcile_opening_incomplete_scan_refuses_to_drop_tracked_cards(monkeypatch):
    tracked = ["至高のエンタメ+", "楽観的+", "アドリブ", "眠気"]
    partial = ["至高のエンタメ+", "楽観的+", "眠気"]
    assert cs.reconcile_opening(tracked, partial) == tracked
    assert cs.reconcile_opening(tracked, partial, complete=False) == tracked

    # Unverified or incomplete battle_result deck_read variants must never drop tracked cards.
    cases = [
        {"deck": partial, "deck_read": {"opening": True, "complete": False, "source": "piles"}, "read_deck_complete": False},
        {"deck": partial, "deck_read": {"opening": True, "complete": False, "source": "piles"}, "read_deck_complete": True},
        {"deck": partial, "deck_read": {"opening": False, "complete": True, "source": "piles"}, "read_deck_complete": True},
        {"deck": partial, "deck_read": {"opening": True, "complete": True, "source": "tracked"}, "read_deck_complete": True},
        {
            "deck": partial,
            "deck_read": {"opening": True, "complete": True, "source": "piles", "permanent_inventory": {"status": "unknown"}},
            "read_deck_complete": True,
        },
        {
            "deck": partial,
            "deck_read": {"opening": True, "complete": True, "source": "piles", "tab_count": 4},
            "read_deck_complete": True,
        },
    ]
    for payload in cases:
        st = state("incomplete-handoff", week=16, deck=list(tracked))

        async def battle(run, *args, _payload=payload, **kwargs):
            run.battle_result = dict(_payload)
            return "PERFECT"

        monkeypatch.setattr(p.road, "play_battle", battle)
        asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))
        assert st.deck == tracked, payload


def test_run6_w16_opening_deck_reconcile_drops_phantom_adlib_and_fixes_r_plus_count(monkeypatch):
    from gk.exam import resolve, rulelang

    tracked_w16 = [
        "始まりの合図", "ステップの基本", "視線の基本", "思考の基本", "タイミングの基本",
        "ステージングの基本", "眠気", "無自覚チャーム+", "楽観的+", "ひと呼吸",
        "アドリブ", "トークタイム+", "スポットライト+", "立ち位置チェック", "コール＆レスポンス",
        "スリリング+", "大胆不敵", "至高のエンタメ+", "魅惑のパフォーマンス+", "天真爛漫",
        "国民的アイドル+", "最高傑作", "なりきりデビル+", "存在感+", "鳴り止まない拍手",
        "気合十分！+", "眠気",
    ]
    trace_path = CONFIG.data / "road/traces/葛城リーリヤ【Agitato】-produce-lesson-1798017292.config.json"
    if trace_path.exists():
        cfg = json.loads(trace_path.read_text())
        obs_deck = list(cfg["deck"])
        deck_read = dict(cfg["deck_read"])
    else:
        obs_deck = [
            "ステップの基本", "始まりの合図+", "タイミングの基本", "最高傑作", "魅惑のパフォーマンス+",
            "コール&レスポンス", "至高のエンタメ+", "立ち位置チェック", "トークタイム+", "ステージングの基本",
            "無自覚チャーム+", "国民的アイドル+", "鳴り止まない拍手", "天真爛漫", "なりきりデビル+",
            "スポットライト+", "存在感+", "スリリング+", "大胆不敵", "楽観的+",
            "ひと呼吸", "視線の基本", "思考の基本", "気合十分！+", "眠気",
        ]
        deck_read = {
            "pages": 15,
            "stop": "repeat",
            "counts": {"手札": 3, "山札": 22, "捨札": 0, "除外": 0},
            "observed": {"手札": 3, "山札": 22, "捨札": 0, "除外": 0},
            "observed_count": 25,
            "tab_count": 25,
            "complete": True,
            "source": "piles",
            "turn_at_scan": 1,
            "opening": True,
            "permanent_inventory": {"status": "verified_opening", "count": 25},
        }

    db = rulelang.card_db()

    def r_plus_count(deck):
        count = 0
        for name in deck:
            key = resolve.card_key(name)
            entry = db.get(key) or db.get(key.removesuffix("+")) or {}
            if entry.get("rarity") in ("R", "SR", "SSR"):
                count += 1
        return count

    # Before reconciliation, tracked deck has phantom アドリブ + phantom 2nd 眠気 -> 22 R+ after W16+W17 buys.
    post_w16_w17_adds = ["魅惑の視線+", "準備運動+", "成就+"]
    assert r_plus_count(tracked_w16 + post_w16_w17_adds) == 22

    st = state("run6-w16", week=16, deck=list(tracked_w16))

    async def battle(run, *args, **kwargs):
        run.battle_result = {
            "deck": list(obs_deck),
            "deck_read": dict(deck_read),
            "read_deck_complete": True,
        }
        return "PERFECT"

    monkeypatch.setattr(p.road, "play_battle", battle)
    asyncio.run(p._run_battle_handoff(FakeProduceRun([]), st, is_lesson=True))

    assert len(st.deck) == 25
    assert "アドリブ" not in st.deck
    assert st.deck.count("眠気") == 1
    assert Counter(resolve.card_key(c).removesuffix("+") for c in st.deck) == Counter(
        resolve.card_key(c).removesuffix("+") for c in obs_deck
    )
    assert r_plus_count(st.deck + post_w16_w17_adds) == 21


def test_card_change_followup_card_popup_does_not_add_phantom_duplicate():
    st = state(
        "run6-w1-change",
        week=1,
        deck=["アドリブ", "ステップの基本", "視線の基本", "思考の基本", "タイミングの基本",
              "ステージングの基本", "眠気", "無自覚チャーム", "楽観的", "ひと呼吸"],
        history=[
            {
                "step": 93,
                "screen": "popup_reward",
                "week": 1,
                "dry_run": False,
                "recommendation": {
                    "action": "dismiss_popup",
                    "cues": ["にチェンジ"],
                    "outgoing": "ステップの基本",
                    "replacement": "アドリブ",
                    "deck_count": 10,
                },
                "planned_tap": {"label": "ました", "point": [0.2241, 0.8036]},
            }
        ],
    )
    from gk.agent.scene import El
    view = _view(
        _el("button", "授業", 0.044, 0.029, 0.222, 0.092),
        _el("button", "300 審査基準", 0.735, 0.029, 0.222, 0.092),
        _el("button", "レッスン中1回", 0.102, 0.658, 0.294, 0.092),
        _el("button", "アドリブ", 0.396, 0.658, 0.504, 0.092),
        _el("text", "45/45", 0.446, 0.051, 0.154, 0.028),
        _el("text", "100", 0.513, 0.082, 0.10, 0.031),
        _el("text", "NEW", 0.10, 0.629, 0.107, 0.029),
        _el("text", "アドリブ", 0.461, 0.621, 0.08, 0.027),
        El(kind="tile", box=(0.344, 0.42, 0.317, 0.212), text="", tile_class="card"),
    )
    report = p.scout_scene(view, st)
    assert report["screen"] == "popup_reward"
    assert report["recommendation"]["acquired_card"] == "アドリブ"
    assert report["recommendation"].get("receipt_only") is True
    assert report["planned_tap"] is not None
    assert st.deck.count("アドリブ") == 1
    assert len(st.deck) == 10


def test_explicit_resume_allows_auto_started_blank_idol_checkpoint_and_preserves_guards(tmp_path):
    saved = p.ProduceState(
        run_id="20261223-190647-初-legend-auto",
        scenario="初",
        difficulty="legend",
        idol="",
        plan="",
        dry_run=False,
        status="stopped",
        week=1,
        stamina=45,
        max_stamina=45,
        p_points=70,
        stats={"vo": 115, "da": 243, "vi": 238},
        deck=["ステップの基本", "シュプレヒコール+"],
        items=["ほっこりまんぷく"],
        drinks=["ブーストエキス"],
    )
    assert saved.idol == "" and saved.plan == "センス" and saved.known_plan == ""
    p.save_run(tmp_path, saved)

    # Explicit expected_id with blank idol restores cleanly and keeps blank known_plan.
    resumed = p.ProduceState("resumed-1", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    assert cs.restore(tmp_path, resumed, expected_id=saved.run_id) == saved.run_id
    assert resumed.idol == ""
    assert resumed.plan == "センス"
    assert resumed.known_plan == ""
    assert resumed.deck == saved.deck
    assert resumed.drinks == saved.drinks
    assert resumed.campaign_parent == saved.run_id

    # Multi-segment auto-started lineage also restores on explicit expected_id.
    resumed.status = "stopped"
    resumed.updated_at = saved.updated_at + 10.0
    p.save_run(tmp_path, resumed)
    resumed2 = p.ProduceState("resumed-2", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    assert cs.restore(tmp_path, resumed2, expected_id=resumed.run_id) == resumed.run_id
    assert resumed2.campaign_sources == [saved.run_id, resumed.run_id]

    # Automatic continuation (no expected_id) still fails closed.
    auto = p.ProduceState("auto-no-id", scenario="初", difficulty="legend", idol="", plan="", dry_run=False)
    with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
        cs.restore(tmp_path, auto)

    # Conflicting explicit plan or wrong scenario/difficulty still fails closed.
    for kw in (
        {"idol": "", "plan": "ロジック"},
        {"idol": "", "plan": "", "difficulty": "pro"},
        {"idol": "", "plan": "", "scenario": "NIA"},
        {"idol": "葛城リーリヤ【白線】", "plan": ""},
    ):
        bad = p.ProduceState("resumed-bad", dry_run=False, **kw)
        with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
            cs.restore(tmp_path, bad, expected_id=resumed.run_id)


def test_restore_repairs_battle_reconciled_receipt_copies_and_keeps_delete_guard(tmp_path):
    """Reproduce Run #10 W14 saved checkpoint where battle opening reconcile dropped 3 -> 2 copies."""
    from gk.agent import terminal
    from gk.exam import customs

    card = "エキサイト+"
    master = customs.master_customs().get(customs.fold(card))
    if not master:
        pytest.skip("local training master")
    variant = next(v for v in master["variants"] if v["picks"] == [1, 1, 1])
    rec = dict(customs.master_variant(master, variant), pick_counts=[1, 1, 1])

    def _save_case(run_id: str, *, deck: list[str], spec_deck: list[str], tail_events: list[dict]):
        st = state(
            run_id,
            campaign_origin=run_id,
            status="stopped",
            week=14,
            stamina=45,
            max_stamina=45,
            p_points=140,
            stats={"vo": 1019, "da": 1094, "vi": 1386},
            deck=deck,
            items=["ほっこりまんぷく"],
            drinks=["初星ホエイプロテイン"],
            custom_cards={card: rec},
            custom_card_slots={card: [6, 6]},
            custom_receipts={card: {"variant": rec, "slot": [6, 6], "copies": 3}},
            last_battle_spec={"kind": "lesson", "week": 14, "deck": spec_deck},
            history=[
                {"step": 424, "week": 14, "screen": "lesson_or_exam",
                 "recommendation": {"action": "handoff_battle"}},
                *tail_events,
            ],
        )
        p.save_run(tmp_path, st)
        return st

    # Positive case: last_battle_spec had 3 copies, post-battle deck has 2, no delete/change in tail.
    saved = _save_case(
        "run10-reconciled",
        deck=["ステップの基本", card, "一発勝負", card, "一発勝負"],
        spec_deck=["ステップの基本", card, "一発勝負", card, card],
        tail_events=[
            {"step": 443, "week": 14, "screen": "card_pick",
             "recommendation": {"action": "wait_card", "reason": "unresolved trained card"}},
        ],
    )
    resumed = state("run10-resumed")
    assert cs.restore(tmp_path, resumed, expected_id=saved.run_id) == saved.run_id
    assert resumed.custom_receipts[card]["copies"] == 2
    assert resumed.resume_evidence["reconciled_receipt_copies"] == {
        "segment": saved.run_id,
        "cards": {card: {"before": 3, "after": 2}},
    }
    assert terminal.custom_slots(resumed) == {"1": [1, 1, 1]}

    # Negative case 1: a deletion occurred after handoff_battle -> must NOT repair (fail closed).
    deleted = _save_case(
        "run10-deleted",
        deck=["ステップの基本", card, "一発勝負", card],
        spec_deck=["ステップの基本", card, "一発勝負", card, card],
        tail_events=[
            {"step": 430, "week": 14, "screen": "consult",
             "recommendation": {"best": {"kind": "confirm_delete", "target": card}}},
        ],
    )
    resumed_del = state("run10-resumed-del")
    assert cs.restore(tmp_path, resumed_del, expected_id=deleted.run_id) == deleted.run_id
    assert resumed_del.custom_receipts[card]["copies"] == 3
    assert "reconciled_receipt_copies" not in resumed_del.resume_evidence
    with pytest.raises(ValueError, match="unresolved trained card"):
        terminal.custom_slots(resumed_del)

    # Negative case 2: last_battle_spec did NOT have 3 copies -> unproven drop -> must NOT repair.
    unproven = _save_case(
        "run10-unproven",
        deck=["ステップの基本", card, "一発勝負", card],
        spec_deck=["ステップの基本", card, "一発勝負", card],
        tail_events=[],
    )
    resumed_unp = state("run10-resumed-unp")
    assert cs.restore(tmp_path, resumed_unp, expected_id=unproven.run_id) == unproven.run_id
    assert resumed_unp.custom_receipts[card]["copies"] == 3
    with pytest.raises(ValueError, match="unresolved trained card"):
        terminal.custom_slots(resumed_unp)


def test_restore_allows_parked_failed_exit_modal_post_produce(tmp_path):
    """Run #13 W18: stopped post_produce=True parked on 再挑戦確認 after exam_ranking keep_final restores cleanly."""
    ume_id = "20261225-165024-初-legend-花海佑芽_The_Rolling_Riceball_"
    saved = p.ProduceState(
        ume_id,
        scenario="初",
        difficulty="legend",
        idol="花海佑芽【The Rolling Riceball】",
        plan="ロジック",
        dry_run=False,
        status="stopped",
        post_produce=True,
        week=18,
        total_weeks=18,
        stamina=28,
        max_stamina=44,
        p_points=360,
        stats={"vo": 970, "da": 1305, "vi": 1156},
        deck=["距離感の基本+", "元気な挨拶+", "本番前夜+"],
        items=["転がり続ける元気の源"],
        drinks=[],
        last_battle_spec={"kind": "final", "week": 18, "turns": 12},
        campaign_origin=ume_id,
        history=[
            {
                "step": 1,
                "screen": "exam_ranking",
                "recommendation": {"action": "keep_final"},
                "planned_tap": {"label": "次へ"},
                "final_retry": {
                    "observed": {
                        "score": None,
                        "rank": 4,
                        "rivals": [393372, 253706, 139967, 123518, 119328],
                        "pre_final_stats": [970, 1305, 1156],
                    }
                },
            },
            {
                "step": 2,
                "screen": "exam_ranking",
                "recommendation": {"action": "wait_exam_transition"},
                "planned_tap": None,
            },
            {
                "step": 3,
                "screen": "setup_modal",
                "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
                "planned_tap": None,
            },
            {
                "step": 4,
                "screen": "setup_modal",
                "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
                "planned_tap": None,
            },
        ],
    )
    p.save_run(tmp_path, saved)

    target = p.ProduceState(
        "resumed-ume",
        scenario="初",
        difficulty="legend",
        idol="花海佑芽【The Rolling Riceball】",
        plan="ロジック",
        dry_run=False,
    )
    assert cs.restore(tmp_path, target, expected_id=ume_id) == ume_id
    assert target.campaign_parent == ume_id
    assert target.campaign_origin == ume_id
    assert target.week == 18
    assert target.post_produce is False
    assert target.final_retries_used == 0


@pytest.mark.parametrize("case,overrides", [
    ("completed_done", {"status": "done"}),
    ("memory_generated", {"memory_generated": True}),
    ("final_rank_recorded", {"final_rank": "S"}),
    ("final_score_recorded", {"final_score": 15000}),
    ("retry_already_used", {"final_retries_used": 1}),
    ("passing_rank_keep_final", {
        "history": [
            {
                "step": 1,
                "screen": "exam_ranking",
                "recommendation": {"action": "keep_final"},
                "planned_tap": {"label": "次へ"},
                "final_retry": {"observed": {"score": 250000, "rank": 1}},
            },
            {
                "step": 2,
                "screen": "setup_modal",
                "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
                "planned_tap": None,
            },
        ],
    }),
    ("wrong_modal", {
        "history": [
            {"step": 1, "screen": "exam_ranking", "recommendation": {"action": "keep_final"}, "planned_tap": {"label": "次へ"}},
            {"step": 2, "screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "終了確認"}, "planned_tap": None},
        ],
    }),
    ("tapped_on_modal", {
        "history": [
            {"step": 1, "screen": "exam_ranking", "recommendation": {"action": "keep_final"}, "planned_tap": {"label": "次へ"}},
            {"step": 2, "screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"}, "planned_tap": {"label": "終了"}},
        ],
    }),
    ("post_exam_result_screen", {
        "history": [
            {"step": 1, "screen": "exam_ranking", "recommendation": {"action": "keep_final"}, "planned_tap": {"label": "次へ"}},
            {"step": 2, "screen": "result", "recommendation": {"action": "finish"}, "planned_tap": None},
            {"step": 3, "screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"}, "planned_tap": None},
        ],
    }),
    ("no_prior_exam_ranking", {
        "history": [
            {"step": 1, "screen": "week_schedule", "recommendation": {"kind": "rest"}, "planned_tap": None},
            {"step": 2, "screen": "setup_modal", "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"}, "planned_tap": None},
        ],
    }),
])
def test_restore_rejects_completed_or_non_failed_exit_post_produce(tmp_path, case, overrides):
    base = checkpoint(tmp_path, status="stopped", post_produce=True)
    payload = {
        **base.to_dict(),
        "last_battle_spec": {"kind": "final", "week": 18},
        "history": [
            {
                "step": 1,
                "screen": "exam_ranking",
                "recommendation": {"action": "keep_final"},
                "planned_tap": {"label": "次へ"},
                "final_retry": {"observed": {"score": None, "rank": 6}},
            },
            {
                "step": 2,
                "screen": "setup_modal",
                "recommendation": {"action": "dismiss_setup_modal", "modal": "再挑戦確認"},
                "planned_tap": None,
            },
        ],
        **overrides,
    }
    (tmp_path / "produce/runs/first.json").write_text(json.dumps(payload))
    target = state(f"reject-{case}")
    initial = target.to_dict()
    with pytest.raises(ValueError, match="wrong or completed Produce campaign"):
        cs.restore(tmp_path, target, expected_id="first")
    assert target.to_dict() == initial


