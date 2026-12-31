"""Offline attribution from segment metadata and companion decision logs."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def timings(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools"))
    import run_timings

    return run_timings


def _segment(directory, name, start, end, rows, **metadata):
    doc = dict(started_at=start, updated_at=end, **metadata)
    (directory / f"{name}.json").write_text(json.dumps(doc))
    (directory / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_decisions_partition_scene_and_wait(tmp_path, timings, capsys):
    _segment(tmp_path, "a", 0, 130, [
        dict(ts=2, screen="setup_wizard"),
        dict(ts=4, screen="event_choice", planned_tap={"reason": "skip dialogue"}),
        dict(ts=5, screen="unknown", wait_kind="post-skip transition"),
        dict(ts=7, screen="unknown", wait_kind="loading/transition"),
        dict(ts=17, screen="week_schedule", terminal={"elapsed": 9}),
        dict(ts=20, screen="card_pick", recommendation={"action": "wait_offer_changed"}),
        dict(ts=22, screen="lesson_or_exam"),
        dict(ts=118, screen="unknown", wait_kind="loading/transition"),
        dict(ts=122, screen="unknown", wait_kind="loading/transition"),
        dict(ts=125, screen="week_schedule", recommendation={"action": {"kind": "class"}}),
        dict(ts=127, screen="popup_reward"),
    ], final_score=1)
    args = ["--runs-dir", str(tmp_path), "--all"]
    assert timings.main([*args, "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["wait_detail_s"] == {"skip_dialogue_wait": 3, "loading/transition": 4}
    assert row["scene_detail_s"] == {
        "event_choice": 2, "wait_offer_changed": 3, "lesson_or_exam": 2,
        "week_schedule": 3, "popup_reward": 2,
    }
    assert row["dialogue_waits_s"] == [3]
    assert row["wait_s"] == 7 and row["scene_s"] == 12
    assert row["battle_s"] == 96 and row["think_s"] == 10
    assert sum(row[f"{k}_s"] for k in ("setup", "think", "battle", "wait", "scene", "mem")) == row["active_s"]
    assert timings.main(args) == 0
    text = capsys.readouterr().out
    assert "skip_dialogue_wait" in text and "wait_offer_changed" in text


def test_skip_context_ends_at_tap_or_segment_boundary(tmp_path, timings):
    skip = dict(screen="event_choice", planned_tap={"reason": "skip dialogue (bottom bar fallback)"})
    _segment(tmp_path, "a", 10, 17, [
        dict(ts=11, **skip),
        dict(ts=12, screen="unknown", wait_kind="loading/transition", planned_tap={"reason": "reveal"}),
        dict(ts=14, screen="unknown", wait_kind="in-produce transition"),
        dict(ts=15, **skip),
    ])
    _segment(tmp_path, "b", 100, 105, [
        dict(ts=103, screen="unknown", wait_kind="loading/transition"),
    ], campaign_parent="a", final_score=1)
    row, = timings.analyze_runs(str(tmp_path), include_all=True)
    assert row.active_s == 12 and row.irl_s == 95
    assert row.wait_detail_s == {"skip_dialogue_wait": 1, "in-produce transition": 2, "loading/transition": 3}
    assert row.scene_detail_s == {"event_choice": 2, "segment_tail": 2}
    assert row.dialogue_waits_s == [1, 0]
    assert row.mem_s == 2
