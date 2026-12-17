"""Pure OCR equivalence, moving-hand stress and disjoint timing accounting."""
import asyncio
from pathlib import Path
import random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from gk.agent import road
import latency_reference as baseline
from test_late_hud import READS, replay


def test_ocr_keys_scores_aliases_and_merged_boundaries():
    rng = random.Random(1797101489)
    examples = ["", "眠気", "レッスン中", "ト一クタイム+", "トークタイム＋", "アイドル", "アイドル魂",
                "アイドル魂+", "スター！", "スター!", "存在感", "存在感+", "ステージングの基本"]
    inputs = [*examples, "眠気眠気", "トークタイムアイドル魂+", "口 アイドル魂+ パラメータ+3"]
    for _ in range(180):
        a,b = rng.choices(examples, k=2)
        inputs.append(a[:rng.randrange(len(a)+1)] + rng.choice(["", "?", "＋"]) + b)
    for text in inputs:
        rng.shuffle(examples)
        names = examples[:rng.randint(1,len(examples))]
        threshold = rng.choice((.6,.7,.75,.8,1.0))
        assert road.best_name(text,names,threshold) == baseline.best_name(text,names,threshold)
        assert road.split_labels(text,names) == baseline.split_labels(text,names)
        assert road._split_wide_entry(text,names,True) == baseline._split_wide_entry(text,names,True)
    assert road.best_name("スター!",["スター！","スター!"]) == ("スター！",1.)
    assert road.best_name("スター!",["スター!","スター！"]) == ("スター!",1.)


@pytest.mark.parametrize("key",list(READS))
def test_moving_hands_require_fresh_evidence(monkeypatch, key):
    _, observed = replay(key)
    run = SimpleNamespace(road_produce=True, road_lesson=dict(turns=8))
    monkeypatch.setattr(road,"nap",AsyncMock())
    observed.update(exact_slots=True, rivals=[])
    rng = random.Random(1797101489)
    for i in range(16):
        changed = []
        stride = rng.choice((-24, -18, -12, 12, 18, 24))
        slot = rng.randrange(len(observed["hand"]))
        alternate = rng.sample(["ステップの基本+", "初星のきらめき", "静かな意志+", "天下無双"], 2)
        # The labels drift through a draw animation or one card changes
        # while the other slots remain. Only the last pair is settled.
        for offset in range(4,0,-1):
            hand = list(observed["hand"])
            if i % 2:
                hand[slot] = (alternate[offset % 2],hand[slot][1])
            else:
                hand = [(n,x-offset*stride) for n,x in hand]
            changed.append(dict(observed, hand=hand, genki=rng.choice([observed["genki"],None])))
        reads = AsyncMock(side_effect=[*changed,dict(observed),dict(observed)])
        monkeypatch.setattr(road,"read_hud",reads)
        got = asyncio.run(road.wait_ready(run,[]))
        assert reads.await_count == len(changed)+2
        assert got["double_checked"] and road.same_battle_decision(observed,got)


def test_disjoint_latency_model_does_not_credit_overlap(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]/"tools/agent"))
    from produce_latency import model
    report = dict(wall=120., gaps=20., active=100., unclocked=15., phases={"play":85.,"outside":15.},
                  exclusive={"play":dict(think=5., total=85., scene=40., ocr=20.)},
                  inclusive=dict(settle=55., statuses=30.), battles=[dict(moves=10)])
    result = model(report, target=70)
    assert result["read_reduction"]["50"] == 70 and result["required_read_reduction"] == .5
    assert result["no_foreground_search"] == 95 and result["full_budget_stress"]["2.0"] == 115
    assert result["read_reduction"]["100"] == 40
    with pytest.raises(ValueError):
        model(dict(report,unclocked=16.))

@pytest.mark.parametrize("field", ["genki","score","type","mult"])
def test_conflicting_resource_read_requires_fresh_pair(monkeypatch, field):
    _, hud = replay("w18t11")
    hud.update(exact_slots=True,rivals=[])
    anomalous = dict(hud,**{field: "vo" if field == "type" else hud[field]+1})
    reads = AsyncMock(side_effect=[anomalous,dict(hud),dict(hud)])
    monkeypatch.setattr(road,"read_hud",reads)
    monkeypatch.setattr(road,"nap",AsyncMock())
    got = asyncio.run(road.wait_ready(SimpleNamespace(road_produce=True),[]))
    assert reads.await_count == 3
    assert got["double_checked"] and road.same_battle_decision(hud,got)


def test_consistent_omission_still_recovers(monkeypatch):
    _, hud = replay("w18t11")
    partial = dict(hud,hand=hud["hand"][1:],hp=None)
    reads = AsyncMock(side_effect=[hud,partial,hud,partial])
    monkeypatch.setattr(road,"read_hud",reads)
    monkeypatch.setattr(road,"nap",AsyncMock())
    got = asyncio.run(road.wait_ready(SimpleNamespace(road_produce=True),[]))
    assert reads.await_count == 4 and not got["hand_partial"] and road.same_battle_decision(hud,got)


def test_between_step_latency_defaults_and_compact_save(tmp_path, monkeypatch):
    import json
    from gk.agent import actions, produce

    monkeypatch.delenv("GK_TAP_RING_DELAY", raising=False)
    assert actions.tap_ring_delay_s() == pytest.approx(0.05)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0")
    assert actions.tap_ring_delay_s() == 0.0
    monkeypatch.setenv("GK_TAP_RING_DELAY", "0.12")
    assert actions.tap_ring_delay_s() == pytest.approx(0.12)
    monkeypatch.setenv("GK_TAP_RING_DELAY", "-1")
    assert actions.tap_ring_delay_s() == 0.0
    monkeypatch.setenv("GK_TAP_RING_DELAY", "not-a-number")
    assert actions.tap_ring_delay_s() == pytest.approx(0.05)

    assert produce.SETTLE_DIALOGUE_S == pytest.approx(0.15)
    assert produce.SETTLE_FAST_S == pytest.approx(0.18)
    assert produce.SETTLE_MODERATE_S == pytest.approx(0.45)

    st = produce.ProduceState("compact-save", idol="葛城リーリヤ【Agitato】", plan="センス", p_points=120)
    out_path = produce.save_run(tmp_path, st, {"step": 1, "screen": "week_schedule"})
    raw_text = out_path.read_text(encoding="utf-8")
    assert "\n  " not in raw_text
    loaded = produce.ProduceState.from_dict(json.loads(raw_text))
    assert loaded.run_id == st.run_id and loaded.p_points == 120

    # `_plan_tokubetsu_shido` uses `deals` directly when `terminal_version > 0`, and `max(128, deals)` otherwise.
    cs = SimpleNamespace(is_customize_confirm=True, is_exit_confirm=False)
    st_legacy = produce.ProduceState("legacy-tr", terminal_version=0, p_points=100)
    rep_legacy = {"parsed": {}}
    produce._plan_tokubetsu_shido(SimpleNamespace(elements=[]), cs, st_legacy, rep_legacy, deals=16, frame=None, pending=None)
    assert rep_legacy["parsed"]["training"]["deals"] == 128

    st_term = produce.ProduceState("term-tr", terminal_version=1, p_points=100)
    rep_term = {"parsed": {}}
    produce._plan_tokubetsu_shido(SimpleNamespace(elements=[]), cs, st_term, rep_term, deals=16, frame=None, pending=None)
    assert rep_term["parsed"]["training"]["deals"] == 16
