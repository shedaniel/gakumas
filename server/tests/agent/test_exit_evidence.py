"""Offline receipt checks. These synthetic records never count as live evidence."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy

import pytest

from gk.agent import produce
from test_post_exam_run import actual, checkpoint, synthetic_home

VERIFY = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/agent/verify_produce_exit.py"))["verify"]


def assemble(tmp_path, mutation):
    doc = json.loads(checkpoint("201257").read_text())
    run_id = doc["run_id"]
    _, summary = actual("w18complete")
    # Earlier copy of the same completed summary. Delivery after the last
    # restart and the following Home are reconstructed for this test.
    summary.ts = doc["started_at"] + 1
    home = synthetic_home()
    home.ts = doc["updated_at"] + 1
    doc["updated_at"] = home.ts + 1
    signal = dict(observed=True, summary_ts=summary.ts, home_ts=home.ts, controls=["プロデュース", "ミッション"])
    doc["history"].append(dict(screen="lobby", ts=home.ts + .5, step=2, dry_run=False,
                               recommendation={"action": "observe_home"}, planned_tap=None,
                               home_after_exit=signal))
    tap = dict(event="input", kind="tap", sent_at=home.ts - 1, step=1)
    start = dict(event="start", run_id=run_id, version=1)
    end = dict(event="end", run_id=run_id, status="done", dropped=0)
    before = dict(event="scene", step=1, scene=produce._view_to_scene(summary))
    after = dict(event="scene", step=2, scene=produce._view_to_scene(home))
    rows = [start, before, tap, after, end]
    if mutation == "dry":
        doc["dry_run"] = True
    elif mutation == "blocked":
        doc["guard_audit"][-1]["decision"] = "block"
    elif mutation == "timeout":
        signal["observed"] = False
    elif mutation == "wrong_timestamp":
        after["scene"]["ts"] = summary.ts - 1
    elif mutation == "stale":
        signal["home_ts"] = after["scene"]["ts"] = tap["sent_at"]
    elif mutation == "modal":
        after["scene"]["elements"][0]["kind"] = "dialog"
    elif mutation == "controls":
        signal["controls"].pop()
    elif mutation == "wrong_step":
        tap["step"] = 2
    elif mutation == "wrong_start":
        start["run_id"] = "other"
    elif mutation == "wrong_end":
        end["run_id"] = "other"
    elif mutation == "duplicate":
        rows.insert(3, deepcopy(tap))
    elif mutation == "input_after":
        rows.insert(-1, deepcopy(tap))
    elif mutation == "missing":
        rows.remove(before)
    elif mutation == "unverified":
        before["scene"]["elements"].clear()
    elif mutation == "wrong_target":
        doc["history"][0]["planned_tap"]["point"] = list(home.elements[0].centre)
    elif mutation == "missing_input":
        rows.remove(tap)
    elif mutation == "reordered":
        rows[2], rows[3] = rows[3], rows[2]
    elif mutation == "dropped":
        end["dropped"] = 1
    elif mutation == "truncated":
        rows.pop()
    raw = json.dumps(doc, ensure_ascii=False).encode()
    end["run_sha256"] = hashlib.sha256(raw).hexdigest()
    for index, row in enumerate(rows, 1):
        row["seq"] = index
    if mutation == "seq":
        end["seq"] += 1
    if mutation == "digest":
        raw += b" "
    root = tmp_path / "produce"
    (root / "runs").mkdir(parents=True)
    (root / "runs" / f"{run_id}.json").write_bytes(raw)
    directory = root / "evidence" / run_id
    directory.mkdir(parents=True)
    (directory / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return run_id


def test_recorded_exit_verifier_accepts_a_linked_sequence(tmp_path):
    run_id = assemble(tmp_path, None)
    receipt = VERIFY(tmp_path, run_id)
    assert receipt["run_id"] == run_id
    assert receipt["summary_ts"] < receipt["exit_ts"] < receipt["home_ts"]


@pytest.mark.parametrize("mutation", [
    "dry", "blocked", "timeout", "wrong_timestamp", "stale", "modal", "controls", "wrong_start", "wrong_end", "wrong_step",
    "duplicate", "input_after", "missing", "unverified", "wrong_target", "missing_input", "reordered",
    "dropped", "truncated", "seq", "digest",
])
def test_changed_exit_not_verified(tmp_path, mutation):
    run_id = assemble(tmp_path, mutation)
    with pytest.raises(ValueError):
        VERIFY(tmp_path, run_id)


def test_actual_historical_exit_remains_unverified():
    path = checkpoint("201257")
    with pytest.raises(ValueError, match="missing post-exit observation"):
        VERIFY(path.parents[2], path.stem)


def test_actual_recorder_and_verifier_agree_on_reconstructed_exit(tmp_path, monkeypatch):
    from test_produce_evidence import test_offline_controller_exit_records_the_accepted_observations_and_input

    monkeypatch.delenv("GK_PRODUCE_EVIDENCE", raising=False)
    test_offline_controller_exit_records_the_accepted_observations_and_input(tmp_path, monkeypatch)
    root = tmp_path / "data"
    folder, = (root / "produce/evidence").iterdir()
    assert VERIFY(root, folder.name)["run_id"] == folder.name
