"""Unit tests for the bounded-step + multi-read stat OCR filter."""
from __future__ import annotations

from gk.agent import produce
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
