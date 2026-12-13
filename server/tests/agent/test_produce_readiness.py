"""Archive replays and fail-closed reporting tests. No game transport."""
import asyncio
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import runpy

import pytest

from gk.agent import final_retry, produce, road
from gk.agent.actions import Failed
from test_battle_inventory_live import ALIAS, COFFEE, DATA, saved
from test_produce import FakeProduceRun

ROOT = Path(__file__).resolve().parents[3]
QA = runpy.run_path(str(ROOT / "tools/agent/produce_readiness.py"))


@pytest.mark.parametrize("capture", ["w16post", "w16post2"])
def test_w16_drink_reward(capture):
    archive = ROOT / "data/produce"
    path = archive / f"reviews/20261212-{capture}.json"
    log = next((archive / "runs").glob("20261212-165708-*.json"), None)
    if not path.exists() or not log:
        pytest.skip("requires W16 receipt and interrupted action history")
    view = produce._as_view(json.loads(path.read_text())["payload"])
    state = produce.ProduceState("offline", week=16, dry_run=False)
    run = FakeProduceRun([])

    def scout():
        return asyncio.run(produce._scout_live_scene(run, view, state, 4, produce.ProduceGuard()))

    assert scout()["planned_tap"] is None
    state.history = [e for e in json.loads(log.read_text())["history"] if e["step"] <= 8]
    assert state.history[-1]["planned_tap"]["label"] == "獲得Pポイント"
    result = scout()
    assert result["screen"] == "popup_reward"
    assert result["planned_tap"]["label"] == "アイスコーヒー"
    assert result["planned_tap"]["point"] == list(view.find("アイスコーヒー").centre)
    assert not run.taps  # Planning a verified next action does not prove it landed.


def test_interruption_census():
    rows = QA["incidents"]()
    assert Counter(r["status"] for r in rows) == {"failed": 43, "stopped": 29, "guard_blocked": 1, "prelog": 12}
    assert Counter(r["kind"] for r in rows) == {"read": 62, "ambiguous": 20, "external": 3}
    assert len({r["class"] for r in rows if r["kind"] != "external"}) == 44
    assert sum(r["reason"].startswith("cancelled") for r in rows) == 4
    assert rows[73]["utc"] == "20261212-192336"
    assert [r["utc"][9:] for r in rows[74:] if r["status"] == "prelog"] == ["192823", "200239", "200357"]
    assert all(r["week"] == 18 for r in rows[74:])
    assert "×タイトルへ" in rows[-3]["reason"] and "TAP TO START" in rows[-2]["reason"]
    assert rows[-1]["class"] == "completion-next" and "100/240" in rows[-1]["reason"]
    assert not any(r["kind"] == "unknown" for r in rows)
    assert sum(r["week"] == 17 and r["screen"] == "consult" for r in rows) == 13
    assert sum(r["class"] == "battle-timeout" for r in rows) == 5
    assert {int(name.split()[0][1:]) for name in QA["CHECKS"] if name.startswith("W")} == set(range(1, 19))


def archived(path):
    if not path.is_file():
        pytest.skip(f"requires Agitato archive {path.name}")
    return json.loads(path.read_text())


def test_recorded_campaign_receipts():
    """Historical lineage only. The last saved action leaves the summary, before Home."""
    data = ROOT / "data"
    archive = data / "produce"
    rows = QA["incidents"]()
    saved = [r for r in rows if r["status"] != "prelog"]
    endpoint = QA["FINISH"] + "-初-legend-葛城リーリヤ_Agitato_"
    done = archived(archive / "runs" / (endpoint + ".json"))
    assert done["status"] == "done" and not done["dry_run"] and done["run_id"] == endpoint
    # The initial 101342 setup was outside the linked resume chain.
    assert [name[:15] for name in done["campaign_sources"]] == [r["utc"] for r in saved[1:]]
    origin = done["campaign_origin"]
    assert origin == done["campaign_sources"][0] and origin.startswith("20261212-101537-")
    for row, name in zip(saved[1:], done["campaign_sources"], strict=True):
        run = archived(archive / "runs" / (name + ".json"))
        assert not run["dry_run"] and run["run_id"] == name and run["idol"] == QA["IDOL"]
        assert (run["status"], str(run["week"]), run["history"][-1]["screen"]) == (
            row["status"], row["logged_week"], row["screen"])
    request = final_retry._claim_path(data, origin)
    for phase, stamp, path in [("request", "193519", request),
                               ("confirm", "193930", request.with_suffix(".confirmation.json"))]:
        proof = archived(path)
        assert proof["origin"] == origin and proof["phase"] == phase and proof["decision"] == "allow"
        assert proof["run_id"] in done["campaign_sources"] and proof["run_id"][9:15] == stamp
        assert proof["payment"]["currency"] == "free" and proof["payment"]["amount"] == 0
    reset, pending = done["campaign_sources"][-2:]
    marker = archived(archive / "reviews" / (reset + ".rollover.json"))
    assert marker["source"] == reset and marker["origin"] == origin
    assert marker["trace"] == QA["IDOL"] + "-produce-final-1797104494.jsonl"
    assert pending == done["campaign_parent"]
    stalled = archived(archive / "runs" / (pending + ".json"))
    assert all(e["recommendation"]["action"] == "wait_result" and not e["planned_tap"]
               for e in stalled["history"][-100:])
    assert stalled["history"][-101]["planned_tap"]
    for segment in (stalled, done):
        assert segment["memory_generated"] and segment["final_score"] == 13607
        assert segment["final_rank"] is None  # Grade emblem was absent from the original OCR.
    action, = done["history"]
    assert action["screen"] == "result" and action["recommendation"]["action"] == "finish_produce"
    assert action["planned_tap"]["label"] == "次"


def test_saved_grade_from_score():
    raw = archived(ROOT / "data/produce/reviews/20261212-final-evidence-11598-1797106126.json")
    result = produce.parse_result_screen(produce._as_view(raw["payload"]))
    assert (result["score"], result["rank"]) == (13607, "S")


def test_partial_checks_and_stops_cannot_pass_readiness(capsys):
    gate, node = QA["gate"], QA["node"]
    tests = {node(test): ["passed"] for _, *group in QA["CHECKS"].values() for test in group}
    assert gate("new failure", tests) == "unsupported"
    assert gate("changed-preview", tests) == "hold"
    assert gate("midterm-next", tests) == gate("lesson-reward", tests) == "resume"
    assert gate("W17 training", tests) == gate("card-transition", tests) == "sequence"
    assert gate("unexpected-deletion", tests) == "resume"
    assert gate("inventory-toggle", tests) == "sequence"
    assert gate("sparse W1–18 replay", tests) == "sequence"
    assert gate("archived continuity", tests) == "resume"
    assert gate("battle-timeout", tests) == "resume"
    assert gate("fresh Home after exit", tests) == "unsupported"
    assert gate("continuous W1 through lobby", tests) == "unsupported"
    assert QA["report"](QA["incidents"](), tests, 0) == 1
    out = capsys.readouterr().out
    assert "BLOCKED through 20261212-201257" in out
    assert "85 interruptions: 73 saved + 12 before save" in out
    assert "81 non-cancelled" in out and "44 classes + 38 repeats" in out
    assert "Unreviewed later" not in out
    key = node("inventory_reentry.grid_recovers_without_repeating_a_tap")
    tests[key].append("skipped")
    assert gate("inventory-toggle", tests) == "incomplete"
    tests[key].append("failed")
    assert gate("inventory-toggle", tests) == "failed"
    del tests[key]
    assert gate("inventory-toggle", tests) == "incomplete"


def test_extract_preserves_unsaved_failure_even_without_stop_prefix(tmp_path):
    start = QA["START"]
    run = dict(dry_run=False, idol=QA["IDOL"], scenario="初", difficulty="legend",
               started_at=100, updated_at=105, history=[dict(screen="unknown")], week=1, status="stopped")
    (tmp_path / (start + ".json")).write_text(json.dumps(run))

    def line(msg, pid="1"):
        return json.dumps({"__REALTIME_TIMESTAMP": 101000000, "_PID": pid, "MESSAGE": "run 1 produce-play: " + msg})

    launch = f"start Play dry_run=0, idol={QA['IDOL']}"
    lines = [line(launch), line(f"log={start}.json"), line("cancelled"),
             line(launch, "2"), line("could not locate the turn schedule dial", "2")]
    saved, fail = QA["extract"](lines, tmp_path, start)
    assert saved[1] == "stopped"
    assert fail[1] == "prelog" and fail[-1] == "could not locate the turn schedule dial"
    with pytest.raises(ValueError, match="order disagree"):
        list(QA["extract"](lines[3:], tmp_path, start))


def test_extract_requires_linked_completion_and_preserves_reset_stops(tmp_path):
    start, finish = QA["START"], QA["FINISH"]
    saved = dict(dry_run=False, idol=QA["IDOL"], scenario="初", difficulty="legend",
                 started_at=100, updated_at=105, history=[dict(screen="result")], week=18, status="stopped")
    pending = "20261212-200548"
    done = dict(saved, status="done", final_score=13607, memory_generated=True, campaign_sources=[pending])
    for key, run in ((start, saved), (pending, saved), (finish, done)):
        (tmp_path / (key + ".json")).write_text(json.dumps(run))
    launch = f"start Play dry_run=0, idol={QA['IDOL']}"
    messages = [
        launch, f"log={start}.json", "cancelled", launch.replace("dry_run=0", "dry_run=1"),
        "stopped safely: test", launch, "tap 「TAP TO START」 · return from daily reset to the existing final",
        "stopped safely: linked reset recovery (unrecognized daily transition)",
        launch, f"log={pending}.json", "step 204: waiting for post-produce result transition (100/240)", "cancelled",
        launch, f"log={finish}.json", "produce complete: rank ?, score 13,607 (1 steps)",
    ]
    lines = [json.dumps({"__REALTIME_TIMESTAMP": 101000000, "_PID": "1",
                         "MESSAGE": "run 1 produce-play: " + msg}) for msg in messages]
    first, prelog, stalled = QA["extract"](lines, tmp_path, finish)
    assert first[-1] == "cancelled"
    assert prelog[1] == "prelog" and "TAP TO START" in prelog[-1]
    assert stalled[0] == pending and "100/240" in stalled[-1]
    with pytest.raises(ValueError, match="unverified campaign completion"):
        list(QA["extract"](lines[:-1], tmp_path, finish))
    (tmp_path / (finish + ".json")).write_text(json.dumps(dict(done, campaign_sources=[])))
    with pytest.raises(ValueError, match="unverified campaign completion"):
        list(QA["extract"](lines, tmp_path, finish))


@pytest.mark.parametrize("delay", [1, 6, None])
def test_delayed_drink_post(monkeypatch, delay):
    """Probe the old five-second boundary with W18 controls. No claim of W16 continuity."""
    before, image = saved("w18drink3")
    modal, _ = saved("drinkobs-10554")
    post, _ = saved("w18t6")
    icons = road.read_battle_drinks(image, zukan_root=DATA / "zukan", held_row=True)
    slot, point = road.drink_screen_coord([None, COFFEE], 1, live_drinks=icons)

    async def read(want, what, timeout):
        if what == "P-drink confirm":
            assert want(modal)
            return modal
        assert what == "P-drink post"
        if delay is None or delay > timeout:
            raise Failed("missing post")
        assert want(post)
        return post

    monkeypatch.setattr(road, "nap", AsyncMock())
    run = SimpleNamespace(road_produce=True, poke=AsyncMock(), tap=AsyncMock(), _scene=read)
    attempt = road.use_drink(run, slot, ALIAS, coord=point, cur_view=before, guard=produce.ProduceGuard())
    if delay is None:
        with pytest.raises(Failed, match="missing post"):
            asyncio.run(attempt)
    else:
        assert asyncio.run(attempt)
    run.poke.assert_awaited_once_with(*point)
    assert [call.args[0].text for call in run.tap.await_args_list] == ["使う"]


def test_new_or_missing_interruption_never_disappears(tmp_path):
    ledger = QA["LEDGER"].read_text()
    path = tmp_path / "extended.tsv"
    path.write_text(ledger + "20261212-235959\tfailed\t18\tunknown\tunseen reason\n")
    rows = QA["incidents"](path)
    assert rows[-1]["kind"] == "unknown"
    assert QA["gate"](rows[-1]["class"], {}) == "unsupported"
    path.write_text("\n".join(ledger.splitlines()[:-1]))
    with pytest.raises(ValueError, match="missing"):
        QA["incidents"](path)
