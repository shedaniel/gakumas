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

    assert produce.SETTLE_DIALOGUE_S == pytest.approx(0.12)
    assert produce.SETTLE_FAST_S == pytest.approx(0.12)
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
    assert produce.UNKNOWN_RETRY_SLEEP_S == pytest.approx(0.20)
    assert produce.UNKNOWN_LOADING_RETRY_SLEEP_S == pytest.approx(0.25)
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


def test_frame_gate_skips_redundant_scene_while_unchanged_or_dark_then_exits_on_change(monkeypatch):
    """`_wait_frame_change_or_settle` polls locally while unchanged/dark, settles `MIN_SETTLE_AFTER_TAP` on change, and no-ops without `frame()`."""
    import numpy as np
    from gk.agent import actions, produce

    naps: list[float] = []

    async def fake_nap(_r, sec: float) -> None:
        naps.append(sec)

    monkeypatch.setattr(produce, "nap", fake_nap)

    # 1. Frame-less mock runner: graceful no-op (returns None, 0 naps).
    r_no_frame = SimpleNamespace()
    assert asyncio.run(produce._wait_frame_change_or_settle(r_no_frame)) is None
    assert naps == []

    # 2. Static loading frame unchanged for 2 polls, then changes on poll 3 -> exits immediately + 0.12s settle.
    frame_a = np.full((64, 64, 3), 90, dtype=np.uint8)
    frame_b = np.full((64, 64, 3), 140, dtype=np.uint8)
    seq = iter([frame_a, frame_a, frame_a, frame_b])
    frame_calls = 0

    async def _frame_change():
        nonlocal frame_calls
        frame_calls += 1
        return next(seq)

    r_change = SimpleNamespace(frame=_frame_change)
    res = asyncio.run(
        produce._wait_frame_change_or_settle(
            r_change,
            max_wait_s=1.80,
            poll_s=0.15,
        )
    )
    assert res == "changed"
    assert frame_calls == 4  # ref + 2 unchanged polls + 1 changed poll
    assert naps == pytest.approx([0.15, 0.15, 0.15, actions.MIN_SETTLE_AFTER_TAP])

    # 3. Dark/blank transition frame stays dark for 2 polls then reveals UI -> exits + 0.12s settle.
    naps.clear()
    black = np.zeros((64, 64, 3), dtype=np.uint8)
    ui = np.full((64, 64, 3), 120, dtype=np.uint8)
    seq_dark = iter([black, black, black, ui])

    async def _frame_dark():
        return next(seq_dark)

    r_dark = SimpleNamespace(frame=_frame_dark)
    res_dark = asyncio.run(
        produce._wait_frame_change_or_settle(
            r_dark,
            max_wait_s=1.80,
            poll_s=0.15,
        )
    )
    assert res_dark == "changed"
    assert naps == pytest.approx([0.15, 0.15, 0.15, actions.MIN_SETTLE_AFTER_TAP])

    # 4. Bounded wait cap: never-changing frame hits max_wait_s and returns "timeout" so r.scene() still runs.
    naps.clear()

    async def _frame_stuck():
        return frame_a

    r_stuck = SimpleNamespace(frame=_frame_stuck)
    res_stuck = asyncio.run(
        produce._wait_frame_change_or_settle(
            r_stuck,
            max_wait_s=0.45,
            poll_s=0.15,
        )
    )
    assert res_stuck == "timeout"
    assert naps == pytest.approx([0.15, 0.15, 0.15])


def test_produce_play_frame_gate_loading_cap_and_post_tap_settle(tmp_path, monkeypatch):
    """End-to-end `produce_play`: loading frame-gate preserves fail-closed limits, and post-tap gate requires fresh `r.scene()` + `MIN_SETTLE_AFTER_TAP`."""
    import numpy as np
    from gk.agent import actions, produce
    from gk.agent.scene import El, View

    naps: list[float] = []

    async def fake_nap(_r, sec: float) -> None:
        naps.append(sec)

    monkeypatch.setattr(produce, "nap", fake_nap)
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_MAX_RETRIES", 2)
    monkeypatch.setattr(produce, "FRAME_GATE_TRANSITION_MAX_S", 0.30)
    monkeypatch.setattr(produce, "FRAME_GATE_POST_TAP_MAX_S", 0.45)

    # 1. Stuck loading screen: bounded frame-gate still fires r.scene() and hits UNKNOWN_LOADING_MAX_RETRIES fail-closed!
    loading_view = View([El("text", (0.3, 0.5, 0.4, 0.05), "NOW LOADING")], ts=100.0)
    static_frame = np.full((64, 64, 3), 60, dtype=np.uint8)
    scene_calls = 0

    async def _stuck_scene(*_a, **_kw):
        nonlocal scene_calls
        scene_calls += 1
        return View(list(loading_view.elements), ts=100.0 + scene_calls)

    async def _stuck_frame():
        return static_frame

    async def _step(_msg, _kind="info"):
        return None

    r_stuck = SimpleNamespace(
        args={"dry_run": "0", "max_steps": "5"},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "stuck")),
        tapped_at=0.0,
        scene=_stuck_scene,
        frame=_stuck_frame,
        step=_step,
    )
    out = asyncio.run(produce.produce_play(r_stuck))
    assert out == "stopped safely on unknown screen after 2 step(s)"
    assert scene_calls == 2
    # Step 1 polled locally up to 0.30s (2 * 0.15s) before calling r.scene() for step 2; step 2 hit limit and stopped.
    assert naps == pytest.approx([0.15, 0.15])

    # 2. Loading -> event_choice transition + post-tap frame-gate: waits >= MIN_SETTLE_AFTER_TAP for frame change,
    #    then calls fresh r.scene() before every tap.
    naps.clear()
    ev_v1 = View(
        [
            El("text", (0.12, 0.72, 0.30, 0.04), "ストーリー会話"),
            El("button", (0.20, 0.90, 0.14, 0.04), "SKIP", "secondary"),
            El("text", (0.64, 0.90, 0.12, 0.04), "AUTO"),
        ],
        ts=200.0,
    )
    ev_v2 = View(
        [
            El("text", (0.12, 0.72, 0.30, 0.04), "次の会話"),
            El("button", (0.20, 0.90, 0.14, 0.04), "SKIP", "secondary"),
            El("text", (0.64, 0.90, 0.12, 0.04), "AUTO"),
        ],
        ts=201.0,
    )
    frame_load = np.full((64, 64, 3), 40, dtype=np.uint8)
    frame_before = np.full((64, 64, 3), 70, dtype=np.uint8)
    frame_after = np.full((64, 64, 3), 180, dtype=np.uint8)
    # Grab sequence per step:
    # Step 1 (loading_view): ref -> frame_load; poll 1 -> frame_before (changed -> settle 0.12s).
    # Step 2 (ev_v1): pre_tap_thumb -> frame_before; after MIN_SETTLE_AFTER_TAP -> frame_before (unchanged); poll 1 -> frame_after (changed -> settle 0.12s).
    # Step 3 (ev_v2): pre_tap_thumb -> frame_after; after MIN_SETTLE_AFTER_TAP -> frame_before (changed immediately -> settle 0.12s).
    frame_seq = iter([frame_load, frame_before, frame_before, frame_before, frame_after, frame_after, frame_before])
    views = iter([View(list(loading_view.elements), ts=199.0), ev_v1, ev_v2])
    events_log: list[str] = []

    async def _ev_scene(*_a, **_kw):
        events_log.append("scene")
        return next(views)

    async def _ev_frame():
        return next(frame_seq)

    async def _ev_tap(el, why, point=None, **_kw):
        events_log.append(f"tap:{el.text}")
        r_ev.tapped_at = 200.5

    r_ev = SimpleNamespace(
        args={"dry_run": "0", "max_steps": "3", "loadout": "none"},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "ev")),
        tapped_at=0.0,
        scene=_ev_scene,
        frame=_ev_frame,
        tap=_ev_tap,
        step=_step,
    )
    out_ev = asyncio.run(produce.produce_play(r_ev))
    assert out_ev.startswith("reached max_steps=3")
    # Every tap is strictly preceded by its own fresh r.scene() View!
    assert events_log == ["scene", "scene", "tap:SKIP", "scene", "tap:SKIP"]
    # Step 1: 0.15s poll + 0.12s settle; Step 2: 0.12s + 0.15s + 0.12s; Step 3: 0.12s + 0.12s.
    assert naps == pytest.approx([
        0.15,
        actions.MIN_SETTLE_AFTER_TAP,
        actions.MIN_SETTLE_AFTER_TAP,
        0.15,
        actions.MIN_SETTLE_AFTER_TAP,
        actions.MIN_SETTLE_AFTER_TAP,
        actions.MIN_SETTLE_AFTER_TAP,
    ])


def test_battle_items_verified_lifecycle_and_fail_closed_invalidation(tmp_path, monkeypatch):
    """Wave 64A-4: `battle_items_verified` starts False (Battle 1 does not set `items_verified=True`),
    becomes True only after a full `Pアイテム` scan (`items_scanned=True, items_skipped=False`),
    stays True across skipped scans, round-trips via `to_dict`/`from_dict`, and flips back to False
    on P-item acquisition, `pitem_popup`, or Midterm exam completion."""
    from gk.agent import produce, road
    from gk.agent.scene import El, View

    st = produce.ProduceState(
        run_id="items-verified-test",
        idol="花海咲季",
        plan="センス",
        week=1,
        items=["初星ブレス"],
    )
    assert st.battle_items_verified is False

    seen_specs: list[dict] = []
    battle_results = iter([
        # Battle 1 (W1 Lesson): full P-item scan reconciles items -> sets battle_items_verified=True.
        {"stamina": 25, "max_stamina": 35, "items": ["初星ブレス", "夢へのリスタート"], "items_scanned": True, "items_skipped": False},
        # Battle 2 (W2 Lesson): receives items_verified=True, skips P-item tab -> keeps battle_items_verified=True.
        {"stamina": 20, "max_stamina": 35, "items": ["初星ブレス", "夢へのリスタート"], "items_scanned": False, "items_skipped": True},
        # Battle 3 (W3 Lesson, after new P-item acquired): items_verified is NOT set -> full scan restores True.
        {"stamina": 18, "max_stamina": 35, "items": ["初星ブレス", "夢へのリスタート", "はつぼしブレスレット"], "items_scanned": True, "items_skipped": False},
        # Battle 4 (W10 Midterm Exam): receives items_verified=True, but completing Midterm invalidates to False
        # because Midterm clear can upgrade the idol's signature P-item without changing Pアイテム(N).
        {"stamina": 15, "max_stamina": 35, "items": ["初星ブレス", "夢へのリスタート", "はつぼしブレスレット"], "items_scanned": False, "items_skipped": True},
    ])

    async def fake_play_battle(r, think, **kwargs):
        seen_specs.append(dict(kwargs.get("battle_spec") or {}))
        r.battle_result = next(battle_results)
        return "CLEAR"

    monkeypatch.setattr(road, "play_battle", fake_play_battle)

    async def _step(_msg, _kind="info"):
        return None

    r = SimpleNamespace(
        args={},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        step=_step,
    )
    guard = produce.ProduceGuard()

    # Battle 1: starts False -> battle_spec must NOT set items_verified=True.
    asyncio.run(produce._run_battle_handoff(r, st, think=0.1, guard=guard, is_lesson=True))
    assert seen_specs[-1].get("items_verified") is None
    assert st.battle_items_verified is True

    # Serialization preserves battle_items_verified=True across checkpoints (while legacy dicts default False).
    restored = produce.ProduceState.from_dict(st.to_dict())
    assert restored.battle_items_verified is True
    legacy_dict = st.to_dict()
    legacy_dict.pop("battle_items_verified", None)
    assert produce.ProduceState.from_dict(legacy_dict).battle_items_verified is False

    # Battle 2: battle_items_verified=True -> passes items_verified=True; skipped scan keeps it True.
    st.week = 2
    asyncio.run(produce._run_battle_handoff(r, st, think=0.1, guard=guard, is_lesson=True))
    assert seen_specs[-1].get("items_verified") is True
    assert st.battle_items_verified is True

    # Wave 78L-2: Acquiring a verified canonical masterdata item preserves battle_items_verified=True.
    st.add_item("はつぼしブレスレット")
    assert st.battle_items_verified is True

    # Acquiring an unverified/unknown item MUST still fail-closed invalidate battle_items_verified -> False.
    st.add_item("未登録テストアイテム")
    assert st.battle_items_verified is False

    # Battle 3: invalidated -> battle_spec omits items_verified; full scan sets it back to True.
    st.week = 3
    asyncio.run(produce._run_battle_handoff(r, st, think=0.1, guard=guard, is_lesson=True))
    assert seen_specs[-1].get("items_verified") is None
    assert st.battle_items_verified is True

    # Unrecognized `pitem_popup` in `scout_scene` also invalidates fail-closed.
    popup_v = View(
        [
            El("text", (0.2, 0.25, 0.6, 0.05), "Pアイテム獲得"),
            El("text", (0.15, 0.65, 0.7, 0.06), "ターン終了時、スコア+5"),
            El("button", (0.35, 0.85, 0.3, 0.06), "次へ", "primary"),
        ],
        ts=10.0,
    )
    info = produce.inspect_produce_screen(popup_v)
    assert info.kind == "popup_reward" and "pitem_popup" in info.cues
    produce.scout_scene(popup_v, st)
    assert st.battle_items_verified is False

    # Restore True before Midterm exam; completing Midterm MUST invalidate to False.
    st.battle_items_verified = True
    st.week = st.midterm_week
    asyncio.run(produce._run_battle_handoff(r, st, think=0.1, guard=guard, is_lesson=False))
    assert seen_specs[-1].get("items_verified") is True
    assert st.battle_items_verified is False


def test_frame_gate_require_still_waits_out_animations_and_exits_on_two_still_frames(tmp_path, monkeypatch):
    """Wave 64A-4: `require_still=True` waits out moving animation frames up to `FRAME_GATE_STILL_MAX_S` (2.5s),
    resets on blank frames, exits immediately on 2 consecutive still non-blank frames (`diff < 0.5`),
    and in `produce_play` activates on `attempts >= 2` while always falling through to `r.scene()`."""
    import numpy as np
    from gk.agent import produce
    from gk.agent.scene import El, View

    assert produce.FRAME_GATE_STILL_MAX_S == pytest.approx(2.50)
    assert produce.FRAME_GATE_STILL_CONSECUTIVE == 2

    naps: list[float] = []

    async def fake_nap(_r, sec: float) -> None:
        naps.append(sec)

    monkeypatch.setattr(produce, "nap", fake_nap)

    f_blank = np.zeros((64, 64, 3), dtype=np.uint8)
    f_anim1 = np.full((64, 64, 3), 60, dtype=np.uint8)
    f_anim2 = np.full((64, 64, 3), 100, dtype=np.uint8)
    f_anim3 = np.full((64, 64, 3), 140, dtype=np.uint8)
    f_settled = np.full((64, 64, 3), 190, dtype=np.uint8)

    # 1. Moving animation -> blank -> settled -> 2 consecutive still frames => exits immediately with "still".
    seq = iter([f_anim1, f_anim2, f_anim3, f_blank, f_settled, f_settled, f_settled])

    async def anim_then_still_frame():
        return next(seq, f_settled)

    res = asyncio.run(
        produce._wait_frame_change_or_settle(
            SimpleNamespace(frame=anim_then_still_frame),
            require_still=True,
            max_wait_s=2.50,
            poll_s=0.15,
        )
    )
    assert res == "still"
    # Polls: anim2 (diff), anim3 (diff), blank (reset), settled (prev=settled, still=0), settled (still=1), settled (still=2 -> exit).
    assert naps == pytest.approx([0.15] * 6)

    # 2. Continuous moving animation hits bounded cap (2.50s / 0.60s test cap) and returns "timeout" (never hangs).
    naps.clear()
    tick = [0]

    async def endless_anim_frame():
        tick[0] += 1
        return np.full((64, 64, 3), 50 + (tick[0] * 37) % 180, dtype=np.uint8)

    res_cap = asyncio.run(
        produce._wait_frame_change_or_settle(
            SimpleNamespace(frame=endless_anim_frame),
            require_still=True,
            max_wait_s=0.60,
            poll_s=0.15,
        )
    )
    assert res_cap == "timeout"
    assert naps == pytest.approx([0.15] * 4)

    # 3. End-to-end `produce_play`: loading attempt 1 uses `require_still=False`, attempt 2 uses `require_still=True`,
    #    and EVERY step still falls through to `r.scene()` (preserving UNKNOWN_LOADING_MAX_RETRIES fail-closed limit).
    naps.clear()
    monkeypatch.setattr(produce, "UNKNOWN_LOADING_MAX_RETRIES", 3)
    gate_calls: list[bool] = []

    async def spy_gate(r, **kw):
        gate_calls.append(bool(kw.get("require_still", False)))
        return "still" if kw.get("require_still") else "changed"

    monkeypatch.setattr(produce, "_wait_frame_change_or_settle", spy_gate)
    loading_view = View([El("text", (0.3, 0.5, 0.4, 0.05), "NOW LOADING")], ts=300.0)
    scene_calls = 0

    async def _loading_scene(*_a, **_kw):
        nonlocal scene_calls
        scene_calls += 1
        return View(list(loading_view.elements), ts=300.0 + scene_calls)

    async def _step(_msg, _kind="info"):
        return None

    r_loading = SimpleNamespace(
        args={"dry_run": "0", "max_steps": "5"},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "still_loading")),
        tapped_at=0.0,
        scene=_loading_scene,
        frame=endless_anim_frame,
        step=_step,
    )
    out = asyncio.run(produce.produce_play(r_loading))
    assert out == "stopped safely on unknown screen after 3 step(s)"
    assert scene_calls == 3
    assert gate_calls == [False, True]
