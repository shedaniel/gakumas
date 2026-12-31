"""No shared inventory, campaign logs, game or input transport."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import produce, slot20, terminal
from gk.agent.scene import View
from gk.config import runs_dir


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))
    master = tmp_path / "master"
    master.mkdir()
    (master / "cards.json").write_text(json.dumps([
        dict(id="c", name="届いて！", plan="ロジック"),
        dict(id="wrong", name="別カード", plan="センス"),
    ]))
    (master / "produce_hajime_legend.json").write_text(json.dumps({"idols": {
        "idol": dict(id="idol", signature_card_id="p_card-02-ido-1", plan="ロジック"),
    }}))
    inv = tmp_path / "inventory"
    inv.mkdir()
    (inv / "supports.json").write_text('{"supports":[]}')
    owned = dict(idx=9, plan="センス", idol_card_id="portrait", phase="EndAuditionMid",
                 cards=[dict(id="p_card-02-ido-1", name="固有"),
                        dict(id="c", name="届いて！+", upgraded=True, produce=True)],
                 abilities=[dict(id="a"), dict(id="b")])
    rows = [dict(owned, idx=1, abilities=[dict(id="a")]), owned]
    entry = dict(idx=1, card=dict(id="c", name="届いて!＋", after_midterm=True),
                 idol_card_id="idol", abilities=["b", "a"])
    report = dict(idol="idol", plan="ロジック", memories=[entry])
    path = tmp_path / "loadout.json"
    state = produce.ProduceState("test", idol="idol", plan="ロジック", campaign_origin="origin")
    state.run_data_dir = tmp_path

    def save():
        (inv / "memories.json").write_text(json.dumps(dict(memories=rows)))
        path.write_text(json.dumps(report))
        start = dict(run_id="origin", idol=state.idol, dry_run=False, terminal_setup=report,
                     history=[dict(recommendation=dict(action="start_produce"), planned_tap=True)])
        (runs_dir(tmp_path, mkdir=True) / "origin.json").write_text(json.dumps(start))
        return slot20.load_winner(path, inv)

    return SimpleNamespace(save=save, rows=rows, entry=entry, report=report, path=path, state=state)


def test_drift_rebinds_slot_writer_and_terminal_without_mutating_evidence(inventory, tmp_path):
    f = inventory
    winner = f.save()
    assert slot20.plan_problems(winner, f.state.plan) == []
    assert [m["idx"] for m in winner.memories] == [9]
    setup = terminal.setup_for(f.state)
    assert setup == winner.bound_setup()
    assert setup["memories"][0]["card"]["name"] == "届いて！+"
    assert setup["memories"][0]["idol_card_id"] == "idol"
    assert json.loads(f.path.read_text()) == f.report
    run = SimpleNamespace(step=AsyncMock())
    report = dict(parsed=dict(step="step3_memory"), recommendation=dict(action="write_slot20"))
    result = asyncio.run(produce._slot20_hook(run, None, f.state, report, View([], 1),
                                              str(f.path), tmp_path, dry_run=True))
    assert result == "slot20_dry_run"
    assert "#9 " in run.step.await_args.args[0]
    f.rows.reverse()
    f.rows[0]["idx"] = 3
    f.save()
    assert terminal.setup_for(f.state)["memories"][0]["idx"] == 3


@pytest.mark.parametrize("change", [
    dict(card=dict(name="別カード")), dict(card=dict(name="届いて！")), dict(upgraded=False),
    dict(phase="ProduceStart"), dict(card=dict(id="wrong")), dict(idol_card_id="portrait"),
    dict(abilities=["a", "b", "b"]), dict(card=None), dict(abilities=None),
])
def test_mismatch_never_uses_stale_index(inventory, change):
    f = inventory
    f.entry.update(change)
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="0 matches"):
        terminal.setup_for(f.state)


def test_ambiguous_even_when_one_idx_matches(inventory):
    f = inventory
    f.rows[0] = dict(deepcopy(f.rows[1]), idx=1)
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="2 matches"):
        terminal.setup_for(f.state)


@pytest.mark.parametrize("entry", [9, {"idx": 9}, {"idx": 9, "plan": "ロジック"}])
def test_legacy_index_requires_legal_memory_and_produce_card(inventory, entry):
    f = inventory
    f.report["memories"] = [entry]
    assert slot20.plan_problems(f.save(), f.state.plan) == []
    assert terminal.setup_for(f.state)["memories"][0]["card"]["after_midterm"]
    f.rows[1]["cards"][1].update(id="wrong", name="別カード")
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="produce card"):
        terminal.setup_for(f.state)
    f.rows[1]["cards"] = []
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="no produce card"):
        terminal.setup_for(f.state)


def test_duplicate_binding_is_refused(inventory):
    f = inventory
    f.report["memories"].append(9)
    assert "a memory twice" in slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="twice"):
        terminal.setup_for(f.state)


def test_unknown_card_plan_or_duplicate_inventory_index_never_falls_back(inventory):
    f = inventory
    f.report["memories"] = [9]
    original = deepcopy(f.rows[1])
    f.rows[1]["cards"][1].update(id="unknown", name="未登録")
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="produce card"):
        terminal.setup_for(f.state)
    f.rows.append(original)
    assert slot20.plan_problems(f.save(), f.state.plan)
    with pytest.raises(ValueError, match="duplicate inventory"):
        terminal.setup_for(f.state)
