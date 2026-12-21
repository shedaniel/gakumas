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
    assert produce.UNKNOWN_RETRY_SLEEP_S == pytest.approx(0.45)
    assert produce.UNKNOWN_LOADING_RETRY_SLEEP_S == pytest.approx(0.55)
    assert actions.SCENE_PREDICATE_RETRY_S == pytest.approx(0.15)


def test_run_scene_clears_stale_event_and_rerequests_inflight_stale_frame():
    """`Run._scene` must not spin on a pre-set `scene_event` and must re-request promptly after an in-flight stale frame."""
    import time
    from gk.agent import actions
    from gk.agent.scene import El, View

    async def _run():
        now = time.time()
        old_v = View([El("text", (0.1, 0.1, 0.2, 0.05), "old")], ts=now - 2.0)
        inflight_stale = View([El("text", (0.1, 0.1, 0.2, 0.05), "inflight")], ts=now - 0.1)
        fresh_v = View([El("text", (0.1, 0.1, 0.2, 0.05), "fresh")], ts=now + 0.05)

        ev = asyncio.Event()
        ev.set()  # stale flag left set from previous step
        skipped: list[tuple[str | None, str]] = []
        reads = 0

        class _Svc:
            view = old_v
            scene_raw = {}
            scene_event = ev

            async def request_read(self):
                nonlocal reads
                reads += 1
                deliver = inflight_stale if reads == 1 else fresh_v

                async def _deliver():
                    await asyncio.sleep(0.01)
                    self.view = deliver
                    self.scene_event.set()

                asyncio.create_task(_deliver())

        class _Rec:
            def scene(self, v, raw):
                pass

            def skipped(self, v, reason):
                skipped.append((v.elements[0].text if v and v.elements else None, reason))

        async def _no_blank(*_a, **_kw):
            return None, None

        run = SimpleNamespace(
            service=_Svc(),
            tapped_at=now - actions.SETTLE_AFTER_TAP,
            produce_evidence=_Rec(),
            _pre_tap_thumb=None,
            _wait_non_blank=_no_blank,
        )
        t0 = time.perf_counter()
        got = await actions.Run._scene(run, lambda v: True, "fresh", timeout=3.0)
        elapsed = time.perf_counter() - t0
        assert got is fresh_v
        assert reads == 2
        assert elapsed < 0.5, f"expected prompt re-request without 1.5s stall, took {elapsed:.3f}s"
        # No duplicate 0ms spin on old_v: old_v skipped once, inflight_stale skipped once.
        assert skipped == [("old", "stale"), ("inflight", "stale")]

    asyncio.run(_run())


def test_run_scene_predicate_mismatch_rerequests_promptly(monkeypatch):
    """When a fresh scene fails `want(v)`, `Run._scene` re-requests after `SCENE_PREDICATE_RETRY_S` instead of stalling 1.5s."""
    import time
    from gk.agent import actions
    from gk.agent.scene import El, View

    monkeypatch.setattr(actions, "SCENE_PREDICATE_RETRY_S", 0.01)

    async def _run():
        now = time.time()
        v_wrong = View([El("text", (0.1, 0.1, 0.2, 0.05), "loading")], ts=now + 0.05)
        v_right = View([El("text", (0.1, 0.1, 0.2, 0.05), "ready")], ts=now + 0.10)
        ev = asyncio.Event()
        reads = 0

        class _Svc:
            view = None
            scene_raw = {}
            scene_event = ev

            async def request_read(self):
                nonlocal reads
                reads += 1
                deliver = v_wrong if reads == 1 else v_right

                async def _deliver():
                    await asyncio.sleep(0.01)
                    self.view = deliver
                    self.scene_event.set()

                asyncio.create_task(_deliver())

        async def _no_blank(*_a, **_kw):
            return None, None

        run = SimpleNamespace(
            service=_Svc(),
            tapped_at=now - actions.SETTLE_AFTER_TAP,
            _pre_tap_thumb=None,
            _wait_non_blank=_no_blank,
        )
        t0 = time.perf_counter()
        got = await actions.Run._scene(
            run,
            lambda v: any(e.text == "ready" for e in v.elements),
            "ready",
            timeout=3.0,
        )
        elapsed = time.perf_counter() - t0
        assert got is v_right
        assert reads == 2
        assert elapsed < 0.5, f"expected fast predicate retry without 1.5s stall, took {elapsed:.3f}s"

    asyncio.run(_run())


def test_produce_tail_clock_flush_and_terminal_think_span(tmp_path, caplog, monkeypatch):
    """`produce_play` flushes `timing produce tail:` on exit and `_scout_live_scene` clocks terminal evals as `think`."""
    import logging
    from gk.agent import produce
    from gk.agent.produce_guard import ProduceGuard
    from gk.agent.scene import El, View
    from gk.agent.timing import clock

    async def _run():
        v = View([El("text", (0.1, 0.1, 0.3, 0.05), "不明画面")], ts=100.0)
        r = SimpleNamespace(
            args={"dry_run": "1", "max_steps": "1"},
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
            steps=[],
        )

        async def _scene(*args, **kwargs):
            with clock(r).span("scene"):
                return v

        async def _step(text, kind="info"):
            r.steps.append((text, kind))

        r.scene = _scene
        r.step = _step

        with caplog.at_level(logging.INFO, logger="gk.agent.produce"):
            await produce.produce_play(r)
        assert any("timing produce tail: total " in rec.message for rec in caplog.records)

        # `_scout_live_scene` clocks `scout_scene` under `think` when `terminal_version > 0`.
        r2 = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)))
        st = produce.ProduceState("think-span", terminal_version=1)
        monkeypatch.setattr(produce, "scout_scene", lambda *a, **kw: {"screen": "unknown", "parsed": {}, "recommendation": None, "planned_tap": None})
        await produce._scout_live_scene(r2, v, st, 8, ProduceGuard())
        assert clock(r2).counts.get("think", 0) >= 1

    asyncio.run(_run())


def test_produce_time_clocks_produce_tail_and_excludes_gaps_from_after_last_battle(monkeypatch):
    """`produce_time.analyse` absorbs `timing produce tail:` into `between` and excludes inter-segment gaps from `after_last_battle`."""
    from datetime import datetime
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools/agent"))
    import produce_latency
    import produce_time

    def fmt(ts: float) -> str:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]

    t0 = 1797600000.0
    runs = [
        {
            "run_id": "seg1",
            "idol": "idol",
            "scenario": "初",
            "difficulty": "legend",
            "started_at": t0 + 1.0,
            "updated_at": t0 + 100.0,
            "status": "stopped",
            "history": [{"screen": "lesson_or_exam"}],
        },
        {
            "run_id": "seg2",
            "idol": "idol",
            "scenario": "初",
            "difficulty": "legend",
            "started_at": t0 + 700.0,  # 600s gap after seg1!
            "updated_at": t0 + 740.0,
            "status": "done",
            "history": [{"screen": "result"}],
        },
    ]
    lines = [
        f"{fmt(t0 + 1.0)} gk.actions INFO run 1 produce-play: tap 「プロデュース開始」 · start",
        f"{fmt(t0 + 20.0)} gk.actions INFO run 1 produce-play: handing off lesson (think=1.0s)",
        f"{fmt(t0 + 20.1)} gk.road INFO timing before the battle: total 19.00 scene 10.00/8 sleep 4.00/6 think 3.00/1 other 2.00",
        f"{fmt(t0 + 35.0)} gk.road INFO timing battle setup: total 15.00 scene 5.00/2 ocr 5.00/10 sleep 3.00/5 other 2.00",
        f"{fmt(t0 + 65.0)} gk.road INFO timing T1 アイドル魂: total 30.00 ocr 10.00/12 sleep 10.00/20 think 1.00/1 other 9.00",
        f"{fmt(t0 + 70.0)} gk.actions INFO run 1 produce-play: battle finished (ok)",
        # Logged 40ms AFTER seg1 updated_at (finally: runs after save_run) — must still be captured!
        f"{fmt(t0 + 100.04)} gk.agent.produce INFO timing produce tail: total 35.00 scene 15.00/10 sleep 10.00/10 other 10.00",
        f"{fmt(t0 + 701.0)} gk.actions INFO run 2 produce-play: step 1",
        # Also logged 40ms AFTER seg2 updated_at — must be captured without exceeding active or stealing across segments.
        f"{fmt(t0 + 740.04)} gk.agent.produce INFO timing produce tail: total 40.00 scene 20.00/12 sleep 10.00/10 other 10.00",
    ]
    report = produce_time.analyse(runs, lines)
    # Active time = (100 - 1) + 40 = 139s; tail_overrun = 0.04 + 0.04 = 0.08s; clocked = 139s -> unclocked == 0.08s.
    assert report["active"] == pytest.approx(139.0, abs=0.05)
    assert report["unclocked"] == pytest.approx(0.08, abs=0.05)
    assert report["exclusive"]["between"]["total"] == pytest.approx(94.0, abs=0.05)
    assert report["exclusive"]["between"]["think"] == pytest.approx(3.0, abs=0.05)
    # Active time after last battle finish (t0 + 70) is (100 - 70) + 40 = 70s, NOT 670s!
    assert report["phases"]["after_last_battle"] == pytest.approx(70.0, abs=0.05)
    assert report["phases"]["outside_battles"] >= 0.0
    # Must satisfy all disjoint latency model invariants.
    modeled = produce_latency.model(report, target=100.0)
    assert modeled["unclocked"] == pytest.approx(0.08, abs=0.05)

    # Adjacent segments separated by only 1.0s: seg1's tail window is capped at next_a - 0.001,
    # so it NEVER steals seg2's produce tail line (even if seg2 is <2s after seg1).
    runs_close = [
        dict(runs[0], updated_at=t0 + 100.0),
        dict(runs[1], started_at=t0 + 101.0, updated_at=t0 + 101.5),
    ]
    lines_close = [
        f"{fmt(t0 + 1.0)} gk.actions INFO run 1 produce-play: tap 「プロデュース開始」 · start",
        f"{fmt(t0 + 20.0)} gk.actions INFO run 1 produce-play: handing off lesson (think=1.0s)",
        f"{fmt(t0 + 20.1)} gk.road INFO timing before the battle: total 19.00 scene 10.00/8 other 9.00",
        f"{fmt(t0 + 35.0)} gk.road INFO timing battle setup: total 15.00 scene 5.00/2 ocr 5.00/10 other 5.00",
        f"{fmt(t0 + 65.0)} gk.road INFO timing T1 アイドル魂: total 30.00 ocr 10.00/12 other 20.00",
        f"{fmt(t0 + 70.0)} gk.actions INFO run 1 produce-play: battle finished (ok)",
        f"{fmt(t0 + 100.05)} gk.agent.produce INFO timing produce tail: total 35.00 scene 15.00/10 other 20.00",
        f"{fmt(t0 + 101.1)} gk.actions INFO run 2 produce-play: step 1",
        f"{fmt(t0 + 101.55)} gk.agent.produce INFO timing produce tail: total 0.50 scene 0.50/1",
    ]
    rep_close = produce_time.analyse(runs_close, lines_close)
    assert rep_close["exclusive"]["between"]["total"] == pytest.approx(54.5, abs=0.05)
    assert rep_close["unclocked"] == pytest.approx(0.10, abs=0.05)
