"""Regression tests for tools/agent/produce_time.py multi-resume clock validation."""
from __future__ import annotations

import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TOOLS_AGENT = ROOT / "tools/agent"


def _load_produce_time():
    import sys

    if str(TOOLS_AGENT) not in sys.path:
        sys.path.insert(0, str(TOOLS_AGENT))
    spec = importlib.util.spec_from_file_location("produce_time", TOOLS_AGENT / "produce_time.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fmt_ts(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%Y-%m-%d %H:%M:%S,") + f"{dt.microsecond // 1000:03d}"


def _log(ts: float, logger: str, msg: str) -> str:
    return f"{_fmt_ts(ts)} {logger} INFO {msg}"


def test_multi_resume_with_long_pre_start_preset_setup_succeeds():
    """Segment 0 with a long pre-start setup (before プロデュース開始) must not fail clock validation."""
    pt = _load_produce_time()
    t0 = 1_797_761_334.0  # arbitrary base epoch
    # Seg 0: 288s pre-start memory setup + 23s post-start play = 311s total, 23s active.
    start_tap = t0 + 288.0
    seg0_end = start_tap + 23.4
    # Seg 1 (resumed after a gap): runs a battle and finishes cleanly.
    seg1_start = seg0_end + 60.0
    battle_start = seg1_start + 10.0
    setup_end = battle_start + 5.0
    play_end = setup_end + 15.0
    battle_finish = play_end + 4.0
    seg1_end = battle_finish + 6.0

    runs = [
        {
            "run_id": "seg-0",
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "started_at": t0,
            "updated_at": seg0_end,
            "status": "stopped",
            "history": [],
        },
        {
            "run_id": "seg-1",
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "started_at": seg1_start,
            "updated_at": seg1_end,
            "status": "done",
            "history": [{"screen": "lesson_or_exam"}],
        },
    ]
    lines = [
        _log(start_tap, "gk.actions", "run 1 produce-play: tap 「プロデュース開始」 · start"),
        # Emitted 0.07s after save_run (seg0_end); total includes the 288s pre_start!
        _log(seg0_end + 0.07, "gk.agent.produce", "timing produce tail: total 311.16 scene 150.00/100 other 161.16"),
        _log(battle_start, "gk.actions", "run 2 produce-play: handing off lesson W2"),
        _log(battle_start + 0.01, "gk.agent.produce", "timing before the battle: total 9.90 scene 5.00/5 other 4.90"),
        _log(setup_end, "gk.exam", "timing battle setup: total 4.95 ocr 2.00/4 other 2.95"),
        _log(play_end, "gk.exam", "timing T1 play: total 14.90 think 3.00/1 other 11.90"),
        _log(battle_finish, "gk.actions", "run 2 produce-play: step 5: battle finished (クリア)"),
        _log(seg1_end + 0.05, "gk.agent.produce", "timing produce tail: total 9.80 scene 4.00/4 other 5.80"),
    ]

    report = pt.analyse(runs, lines)
    assert report["pre_start"] == pytest.approx(288.0, abs=0.05)
    assert report["active"] == pytest.approx(23.4 + (seg1_end - seg1_start), abs=0.05)
    assert report["unclocked"] >= 0.0
    assert report["unclocked"] < 1.0
    assert len(report["segments"]) == 2
    assert len(report["battles"]) == 1


def test_genuine_clock_overrun_still_raises():
    """A genuine clock overrun (e.g. duplicate/inflated timing totals) must still raise ValueError."""
    pt = _load_produce_time()
    t0 = 1_797_761_334.0
    start_tap = t0 + 1.0
    battle_start = start_tap + 10.0
    setup_end = battle_start + 5.0
    play_end = setup_end + 10.0
    battle_finish = play_end + 3.0
    seg_end = battle_finish + 2.0

    runs = [
        {
            "run_id": "seg-0",
            "idol": "葛城リーリヤ【白線】",
            "scenario": "初",
            "difficulty": "legend",
            "started_at": t0,
            "updated_at": seg_end,
            "status": "done",
            "history": [{"screen": "lesson_or_exam"}],
        }
    ]
    lines = [
        _log(start_tap, "gk.actions", "run 1 produce-play: tap 「プロデュース開始」 · start"),
        _log(battle_start, "gk.actions", "run 1 produce-play: handing off lesson W2"),
        _log(battle_start + 0.01, "gk.agent.produce", "timing before the battle: total 10.50 scene 5.00/5 other 5.50"),
        _log(setup_end, "gk.exam", "timing battle setup: total 50.00 ocr 2.00/4 other 48.00"),
        _log(play_end, "gk.exam", "timing T1 play: total 10.00 think 3.00/1 other 7.00"),
        _log(battle_finish, "gk.actions", "run 1 produce-play: step 5: battle finished (クリア)"),
    ]

    with pytest.raises(ValueError, match="Clock coverage exceeds active time"):
        pt.analyse(runs, lines)
