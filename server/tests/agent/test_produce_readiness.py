"""Archive replays and fail-closed reporting tests. No game transport."""
import asyncio
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import runpy

import pytest

from gk.agent import produce, road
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
    assert Counter(r["status"] for r in rows) == {"failed": 38, "stopped": 26, "guard_blocked": 1, "prelog": 9}
    assert len({r["class"] for r in rows if r["kind"] != "external"}) == 35
    assert not any(r["kind"] == "unknown" for r in rows)
    assert sum(r["week"] == 17 and r["screen"] == "consult" for r in rows) == 13
    assert sum(r["class"] == "battle-timeout" for r in rows) == 5
    assert {int(name.split()[0][1:]) for name in QA["CHECKS"] if name.startswith("W")} == set(range(1, 19))


def test_partial_checks_and_stops_cannot_pass_readiness(capsys):
    gate, node = QA["gate"], QA["node"]
    tests = {node(test): ["passed"] for _, *group in QA["CHECKS"].values() for test in group}
    assert gate("new failure", tests) == "unsupported"
    assert gate("midterm-next", tests) == "hold"
    assert gate("unexpected-deletion", tests) == "resume"
    assert gate("inventory-toggle", tests) == "sequence"
    assert QA["report"](QA["incidents"](), tests, 0) == 1
    assert "BLOCKED" in capsys.readouterr().out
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
