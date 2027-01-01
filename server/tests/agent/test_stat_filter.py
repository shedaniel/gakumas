"""Unit tests for the bounded-step + multi-read stat OCR filter."""
from __future__ import annotations

import pytest

from gk.agent import produce
from gk.agent.scene import El, View
from gk.agent.stat_filter import StatFilter


def test_initial_seed_accepts_any_valid_stat_up_to_3000():
    sf = StatFilter()
    assert sf.update("vo", 140) == (140, "seed")
    assert sf.update("da", 2450) == (2450, "seed")
    assert sf.update("vi", 3000) == (3000, "seed")
    # Out-of-range values are rejected
    sf2 = StatFilter()
    assert sf2.update("vo", 0) == (None, "invalid")
    assert sf2.update("vo", 3001) == (None, "invalid")
    assert sf2.update("vo", -10) == (None, "invalid")
    assert sf2.update("vo", True) == (None, "invalid")


def test_plausible_upward_gains_commit_immediately_with_zero_lag():
    sf = StatFilter({"vo": 300, "da": 200, "vi": 400})
    assert sf.update("vo", 450) == (450, "accepted")
    assert sf.update("vo", 900) == (900, "accepted")  # exact +450 boundary
    assert sf.update("vo", 900) == (900, "unchanged")
    assert sf.pending("vo") is None


def test_single_frame_downward_dip_ignored_and_3_frame_self_correction():
    # Wave 17D W3-W5 bug: Vi ~420 -> 130 -> 570
    sf = StatFilter({"vo": 210, "da": 192, "vi": 428})
    assert sf.update("vi", 128) == (428, "pending_drop")
    assert sf.pending("vi") == {"dir": "down", "value": 128, "count": 1}
    # Next frame recovers to real 542 -> plausible +114 gain commits immediately, clears pending
    assert sf.update("vi", 542) == (542, "accepted")
    assert sf.pending("vi") is None

    # 2 consecutive drops still do not overwrite confirmed value
    assert sf.update("vi", 200) == (542, "pending_drop")
    assert sf.update("vi", 205) == (542, "pending_drop")  # within +/-15
    assert sf.confirmed("vi") == 542

    # 3rd consecutive independent frame agreeing within +/-15 self-corrects downward
    assert sf.update("vi", 198) == (198, "confirmed_drop")
    assert sf.confirmed("vi") == 198
    assert sf.pending("vi") is None


def test_downward_drops_outside_tolerance_reset_count():
    sf = StatFilter({"vo": 1000, "da": 1000, "vi": 1000})
    assert sf.update("vo", 200) == (1000, "pending_drop")
    assert sf.update("vo", 215) == (1000, "pending_drop")  # exact +/-15 boundary
    assert sf.update("vo", 250) == (1000, "pending_drop")  # diff 35 > 15 -> resets to count 1
    assert sf.pending("vo") == {"dir": "down", "value": 250, "count": 1}
    assert sf.update("vo", 245) == (1000, "pending_drop")
    assert sf.update("vo", 255) == (255, "confirmed_drop")


def test_single_frame_upward_spike_never_latches_wave15_bug():
    # Wave 15 Logic W05 bug: vo 110 -> 2751 -> 110/275
    sf = StatFilter({"vo": 110, "da": 259, "vi": 643})
    assert sf.update("vo", 2751) == (110, "pending_jump")
    assert sf.confirmed("vo") == 110
    # Next frame reads real value -> spike never latched!
    assert sf.update("vo", 275) == (275, "accepted")
    assert sf.confirmed("vo") == 275
    assert sf.pending("vo") is None


def test_kotone_week16_repeated_prefix_cannot_become_an_accepted_gain():
    # 20261231-231434 step 579 (scene-1069). Exact stat boxes after the +200 class.
    result = View([
        El("icon", (0.2093, 0.1719, 0.1519, 0.1052), "808"),
        El("icon", (0.3907, 0.1708, 0.2296, 0.1073), "1259"),
        El("icon", (0.5889, 0.1719, 0.2333, 0.1062), "1664"),
        El("text", (0.2111, 0.1292, 0.1352, 0.0292), "+200"),
        El("text", (0.2296, 0.2729, 0.113, 0.025), "/3000"),
        El("text", (0.45, 0.274, 0.1093, 0.0219), "/3000"),
        El("text", (0.6704, 0.274, 0.1111, 0.0219), "/3000"),
    ], 1.0)
    actual = produce.parse_week_status(result).stats
    assert actual == {"vo": 808, "da": 1259, "vi": 1664}
    # W16 scenes were omitted. Reproduce the step 602 value on the saved
    # ring, then replay the four HUD waits and fifth read against step 597.
    result.elements[0].text = "1808"
    bad = produce.parse_week_status(result).stats
    assert bad["vo"] == 1808
    state = produce.ProduceState("w16", week=15, stats=dict(actual, vo=608))
    ws = produce.WeekStatus(week=16, stats=dict(bad, vi=1681))
    for _ in range(6):
        state.update_from_week(ws)
        assert state.stats == {"vo": 608, "da": 1259, "vi": 1681}
        assert state.stats_suspect == {"vo": 1808}
        assert ws.to_status_dict(state)["stats"] == state.stats
    state.update_from_week(produce.WeekStatus(week=16, stats=dict(actual, vi=1681)))
    assert state.stats["vo"] == 808
    assert not state.stats_suspect


@pytest.mark.parametrize(("before", "gain"), [(608, 250), (808, 150), (608, 400), (1600, 208)])
def test_legitimate_gains_need_no_extra_read(before, gain):
    state = produce.ProduceState("gain", stats={"vo": before, "da": 1259, "vi": 1681})
    state.update_from_week(produce.WeekStatus(stats={"vo": before + gain}))
    assert state.stats["vo"] == before + gain
    assert not state.stats_suspect


def test_over_limit_read_cannot_confirm_a_nearby_in_range_jump():
    sf = StatFilter({"vi": 600})
    for reading in (1550, 1551, 1551, 1550):
        assert sf.update("vi", reading) == (600, "pending_jump")
    assert sf.update("vi", 1550) == (1550, "confirmed_jump")


def test_verified_reward_and_matching_total_can_resolve_an_extreme_jump():
    state = produce.ProduceState("reward", stats={"vo": 608, "da": 1259, "vi": 1681})
    state.update_from_week(produce.WeekStatus(stats={"vo": 1808}))
    banner = El("text", (0.2, 0.3, 0.6, 0.1), "Vo.が1200上昇した")
    total = El("icon", (0.2, 0.5, 0.15, 0.1), "1808")
    assert produce._apply_observed_stat_gain(state, View([banner], 1.0)) == {}
    assert state.stats_suspect == {"vo": 1808}
    assert produce._apply_observed_stat_gain(state, View([banner, total], 2.0)) == {"vo": 1808}
    assert state.stats["vo"] == state._stat_filter.confirmed("vo") == 1808
    assert not state.stats_suspect


@pytest.mark.parametrize(("week", "previous", "accepted"), [
    (15, 1589, True),
    (14, 1589, False),
    (15, 1100, False),
    (15, 1700, False),
])
def test_extreme_recovery_requires_previous_week_evidence(week, previous, accepted):
    # Wave 72P. A stale timer read of 10 had already overwritten Vi on resume.
    state = produce.ProduceState("restore", week=16, stats={"vo": 376, "da": 963, "vi": 10},
                                 prior_history=[{"week": week, "stats": {"vi": previous}}])
    ws = produce.WeekStatus(week=16, stats={"vi": 1613})
    for _ in range(4):
        state.update_from_week(ws)
        assert state.stats_suspect == {"vi": 1613}
        assert state.stats["vi"] == 10
    state.update_from_week(ws)
    assert state.stats["vi"] == (1613 if accepted else 10)
    assert state.stats_suspect == ({} if accepted else {"vi": 1613})


def test_large_real_sp_lesson_commits_on_second_agreeing_frame():
    # Wave 16 W16 SP lesson: Vi 1754 -> 2458 (+704 > 450)
    sf = StatFilter({"vo": 1015, "da": 1112, "vi": 1754})
    assert sf.update("vi", 2458) == (1754, "pending_jump")
    assert sf.confirmed("vi") == 1754
    assert sf.update("vi", 2458) == (2458, "confirmed_jump")
    assert sf.confirmed("vi") == 2458
    assert sf.pending("vi") is None

    # Tolerance +/-15 also works for slight OCR jitter on large jumps
    sf2 = StatFilter({"vo": 597, "da": 635, "vi": 1853})
    assert sf2.update("vi", 2655) == (1853, "pending_jump")
    assert sf2.update("vi", 2665) == (2665, "confirmed_jump")


def test_update_all_reports_filtered_assumptions():
    sf = StatFilter({"vo": 110, "da": 259, "vi": 643})
    out, notes = sf.update_all({"vo": 2751, "da": 200, "vi": 700})
    assert out == {"vo": 110, "da": 259, "vi": 700}
    assert notes == ["filtered_jump_vo", "filtered_drop_da"]


def test_produce_state_accept_stat_uses_bounded_step_filter():
    st = produce.ProduceState(run_id="t-stat-filter", idol="葛城リーリヤ【白線】")
    # Initial placeholder {100, 100, 100} seeds cleanly even above +450 (mid-run resume)
    st.update_from_week(produce.WeekStatus(stats={"vo": 110, "da": 259, "vi": 643}))
    assert st.stats == {"vo": 110, "da": 259, "vi": 643}

    # 1-frame upward spike (110 -> 2751) is held and does NOT latch
    st.update_from_week(produce.WeekStatus(stats={"vo": 2751, "da": 259, "vi": 643}))
    assert st.stats["vo"] == 110

    # Recovery frame clears pending spike
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 643}))
    assert st.stats["vo"] == 275

    # Real large SP lesson (+704) commits on 2nd frame
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 1347}))
    assert st.stats["vi"] == 643
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 1347}))
    assert st.stats["vi"] == 1347

    # Downward dip needs 3 consecutive frames to self-correct
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 400}))
    assert st.stats["vi"] == 1347
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 400}))
    assert st.stats["vi"] == 1347
    st.update_from_week(produce.WeekStatus(stats={"vo": 275, "da": 259, "vi": 400}))
    assert st.stats["vi"] == 400


def test_wave18e_w5_post_resume_dip_540_to_10_rejected_and_recovers_to_638():
    # Exact Wave 18E W4->W5 resume (`20261220-220347` -> `20261220-223221` steps 14-17):
    # committed W4 stats were {vo: 110, da: 222, vi: 540}, then W5 clock-OCR fallback read
    # Vi as 10 -> 1 -> 10 before recovering to real 638.
    sf = StatFilter()
    assert sf.seed_all({"vo": 110, "da": 222, "vi": 540}, ignore_placeholder=True) == {
        "vo": 110,
        "da": 222,
        "vi": 540,
    }
    # Step 14: single-frame post-resume dip 540 -> 10 is rejected (holds 540).
    assert sf.update("vi", 10) == (540, "pending_drop")
    assert sf.confirmed("vi") == 540
    assert sf.pending("vi") == {"dir": "down", "value": 10, "count": 1}

    # Steps 15-16: oscillating small noise 10 -> 1 -> 10 must NOT agree across a 10x ratio.
    assert sf.update("vi", 1) == (540, "pending_drop")
    assert sf.pending("vi") == {"dir": "down", "value": 1, "count": 1}
    assert sf.update("vi", 10) == (540, "pending_drop")
    assert sf.pending("vi") == {"dir": "down", "value": 10, "count": 1}

    # Step 17: subsequent valid stat gain 540 -> 638 (+98) commits immediately.
    assert sf.update("vi", 638) == (638, "accepted")
    assert sf.confirmed("vi") == 638
    assert sf.pending("vi") is None


def test_seeded_overestimate_still_recovers_on_three_consistent_lower_frames():
    sf = StatFilter()
    sf.seed_all({"vo": 110, "da": 222, "vi": 540}, ignore_placeholder=True)

    # Consistent 3-frame lower value recovers even at low magnitude.
    assert sf.update("vi", 10) == (540, "pending_drop")
    assert sf.update("vi", 10) == (540, "pending_drop")
    assert sf.update("vi", 10) == (10, "confirmed_drop")
    assert sf.confirmed("vi") == 10
    assert sf.pending("vi") is None

    # Consistent 3-frame realistic overestimate recovery within +/-15 tolerance.
    sf2 = StatFilter()
    sf2.seed_all({"vo": 110, "da": 222, "vi": 540}, ignore_placeholder=True)
    assert sf2.update("vi", 400) == (540, "pending_drop")
    assert sf2.update("vi", 405) == (540, "pending_drop")
    assert sf2.update("vi", 398) == (398, "confirmed_drop")
    assert sf2.confirmed("vi") == 398


def test_seed_all_validates_stats_and_resets_stale_state():
    sf = StatFilter({"vo": 900, "da": 900, "vi": 900})
    sf.update("vi", 300)
    assert sf.pending("vi") == {"dir": "down", "value": 300, "count": 1}

    # Uninitialized placeholder {100, 100, 100} leaves axes unseeded and clears stale state.
    assert sf.seed_all({"vo": 100, "da": 100, "vi": 100}, ignore_placeholder=True) == {}
    assert all(not sf.seeded(k) and sf.pending(k) is None for k in ("vo", "da", "vi"))

    # Corrupted / zero / bool values are ignored so they never become a hard floor.
    seeded = sf.seed_all({"vo": 0, "da": True, "vi": 9999}, ignore_placeholder=True)
    assert seeded == {}
    assert sf.update("vo", 150) == (150, "seed")
    assert sf.update("da", 220) == (220, "seed")
    assert sf.update("vi", 540) == (540, "seed")

    # Real early save where only one axis is 100 still seeds all three axes.
    seeded_early = sf.seed_all({"vo": 100, "da": 222, "vi": 540}, ignore_placeholder=True)
    assert seeded_early == {"vo": 100, "da": 222, "vi": 540}
    assert sf.update("vo", 10) == (100, "pending_drop")
