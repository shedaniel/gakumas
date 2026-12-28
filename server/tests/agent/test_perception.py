"""Tests for gk-perception fast settle, immediate wake, exact-frame cache, and blank-frame YOLO skip."""
from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace

import numpy as np
import pytest

from gk.agent import perception, produce, produce_evidence as evidence
from gk.agent.scene import View


def _make_watcher(tmp_path, grab_fn, reader_fn, detector_fn=None, name_tiles_fn=None, catalogue=None):
    watcher = object.__new__(perception.Perception)
    watcher.cfg = SimpleNamespace(data=tmp_path, logs=tmp_path)
    watcher.grabber = SimpleNamespace(grab=grab_fn, region=None, apply_status=lambda p: None)
    watcher.reader = reader_fn
    watcher.detector = detector_fn or (lambda f: [])
    watcher.name_tiles = name_tiles_fn or (lambda f, s, found: None)
    watcher.catalogue = catalogue
    watcher.ws = None
    watcher.evidence_request = None
    watcher.force = False
    watcher._wake = asyncio.Event()
    watcher._last_frame_cache = None
    return watcher


def test_perception_constants():
    assert perception.GRAB_EVERY == pytest.approx(0.10)
    assert perception.FORCE_CALM_FOR == pytest.approx(0.40)
    assert perception.FORCE_RESTLESS == pytest.approx(1.5)
    assert perception.CALM_FOR == pytest.approx(1.5)
    assert perception.RESTLESS == pytest.approx(3.0)


def test_perceive_wakes_watch_immediately(tmp_path, monkeypatch):
    """A `perceive` message wakes `_watch()` immediately instead of waiting a full GRAB_EVERY interval."""
    frame = np.full((60, 45, 3), 80, np.uint8)
    published: list[dict] = []
    ready = asyncio.Event()

    async def exercise():
        grabs = 0

        def grab():
            nonlocal grabs
            grabs += 1
            if grabs == 2:
                ready.set()
            return frame

        watcher = _make_watcher(
            tmp_path,
            grab_fn=grab,
            reader_fn=lambda f: {"size": [45, 60], "ms": 5, "by": "remote", "elements": [{"kind": "text", "box": [0, 0, 0.1, 0.1], "text": "ok"}]},
        )

        async def send(raw):
            published.append(json.loads(raw)["payload"])

        watcher.ws = SimpleNamespace(send=send)

        # Initial watch runs fast enough to settle once, then enters a long GRAB_EVERY sleep.
        monkeypatch.setattr(perception, "GRAB_EVERY", 0.01)
        task = asyncio.create_task(watcher._watch())
        try:
            await asyncio.wait_for(ready.wait(), timeout=2.0)
            while not published:
                await asyncio.sleep(0.01)
            # Switch GRAB_EVERY to a huge value and verify `_on("perceive")` wakes immediately.
            monkeypatch.setattr(perception, "GRAB_EVERY", 5.0)
            await asyncio.sleep(0.03)
            t0 = time.perf_counter()
            watcher._on({"topic": "perceive"})
            while len(published) < 2:
                await asyncio.sleep(0.005)
                assert time.perf_counter() - t0 < 1.0, "perceive did not wake _watch promptly"
            elapsed = time.perf_counter() - t0
            assert elapsed < 0.5
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())


def test_fast_forced_calm_and_restless_settle(tmp_path, monkeypatch):
    """Forced `perceive` uses FORCE_CALM_FOR and FORCE_RESTLESS; idle watch retains CALM_FOR and RESTLESS."""
    clock = [100.0]
    monkeypatch.setattr(perception.time, "time", lambda: clock[0])
    monkeypatch.setattr(perception, "GRAB_EVERY", 0.001)

    # Gently oscillating frames: diff ~3.0 (above SETTLED=1.5, below CALM=5.0).
    calm_a = np.full((60, 45, 3), 100, np.uint8)
    calm_b = np.full((60, 45, 3), 103, np.uint8)

    async def run_calm(forced: bool) -> float:
        clock[0] = 100.0
        idx = [0]
        published = []

        def grab():
            clock[0] += 0.10
            idx[0] += 1
            return calm_a if idx[0] % 2 else calm_b

        watcher = _make_watcher(
            tmp_path,
            grab_fn=grab,
            reader_fn=lambda f: {"size": [45, 60], "ms": 1, "by": "remote", "elements": []},
        )

        class Done(Exception):
            pass

        async def send(raw):
            published.append(json.loads(raw)["payload"])
            raise Done

        watcher.ws = SimpleNamespace(send=send)
        if forced:
            watcher._on({"topic": "perceive"})
        with pytest.raises(Done):
            await asyncio.wait_for(watcher._watch(), timeout=2.0)
        return published[0]["ts"] - 100.10

    forced_calm_dt = asyncio.run(run_calm(forced=True))
    idle_calm_dt = asyncio.run(run_calm(forced=False))
    assert forced_calm_dt == pytest.approx(perception.FORCE_CALM_FOR, abs=0.11)
    assert idle_calm_dt == pytest.approx(perception.CALM_FOR, abs=0.11)
    assert forced_calm_dt < idle_calm_dt

    # Rapidly oscillating frames: diff = 20.0 (above CALM=5.0 -> never calms, hits RESTLESS/FORCE_RESTLESS).
    rest_a = np.full((60, 45, 3), 80, np.uint8)
    rest_b = np.full((60, 45, 3), 100, np.uint8)

    async def run_restless(forced: bool) -> float:
        clock[0] = 200.0
        idx = [0]
        published = []

        def grab():
            clock[0] += 0.10
            idx[0] += 1
            return rest_a if idx[0] % 2 else rest_b

        watcher = _make_watcher(
            tmp_path,
            grab_fn=grab,
            reader_fn=lambda f: {"size": [45, 60], "ms": 1, "by": "remote", "elements": []},
        )

        class Done(Exception):
            pass

        async def send(raw):
            published.append(json.loads(raw)["payload"])
            raise Done

        watcher.ws = SimpleNamespace(send=send)
        if forced:
            watcher._on({"topic": "perceive"})
        with pytest.raises(Done):
            await asyncio.wait_for(watcher._watch(), timeout=2.0)
        return published[0]["ts"] - 200.10

    forced_rest_dt = asyncio.run(run_restless(forced=True))
    idle_rest_dt = asyncio.run(run_restless(forced=False))
    assert forced_rest_dt == pytest.approx(perception.FORCE_RESTLESS, abs=0.11)
    assert idle_rest_dt == pytest.approx(perception.RESTLESS, abs=0.11)
    assert forced_rest_dt < idle_rest_dt


def test_exact_frame_cache_deep_copies_preserves_evidence_and_invalidates_on_catalogue_or_pixel_change(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(perception, "GRAB_EVERY", 0.005)
    zukan_dir = tmp_path / "zukan"
    zukan_dir.mkdir()
    zukan_json = zukan_dir / "zukan.json"
    zukan_json.write_text('{"kinds":{}}')

    cat = SimpleNamespace(root=zukan_dir, mtime=0.0)
    frame1 = np.full((60, 45, 3), 64, np.uint8)
    frame2 = frame1.copy()
    frame2[0, 0, 0] = 65  # 1-pixel difference -> must miss cache
    current_frame = [frame1]

    counts = {"reader": 0, "detector": 0, "name_tiles": 0}

    def reader(f):
        counts["reader"] += 1
        return {
            "size": [45, 60],
            "ms": 33,
            "by": "remote",
            "elements": [
                {"kind": "button", "box": [0.1, 0.2, 0.3, 0.1], "text": "プロデュース"},
                {"kind": "tile", "box": [0.1, 0.4, 0.2, 0.2]},
            ],
        }

    def detector(f):
        counts["detector"] += 1
        return [("card", (1, 2, 10, 10), 0.9)]

    def name_tiles(f, scene, found):
        counts["name_tiles"] += 1
        cat.mtime = zukan_json.stat().st_mtime
        scene["elements"][1]["text"] = f"tile-{counts['name_tiles']}"

    st = produce.ProduceState("cachetest", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, st)
    assert rec is not None

    published: list[dict] = []
    got = asyncio.Event()

    async def exercise():
        watcher = _make_watcher(
            tmp_path,
            grab_fn=lambda: current_frame[0],
            reader_fn=reader,
            detector_fn=detector,
            name_tiles_fn=name_tiles,
            catalogue=cat,
        )

        async def send(raw):
            published.append(json.loads(raw)["payload"])
            got.set()

        watcher.ws = SimpleNamespace(send=send)
        task = asyncio.create_task(watcher._watch())
        try:
            async def wait_next():
                got.clear()
                await asyncio.wait_for(got.wait(), timeout=2.0)
                return published[-1]

            # 1. First forced read -> full pipeline runs.
            watcher._on({"topic": "perceive"})
            s1 = await wait_next()
            assert counts == {"reader": 1, "detector": 1, "name_tiles": 1}
            assert s1["elements"][1]["text"] == "tile-1"

            # Mutate s1 elements to prove cached snapshot is deep-copied and isolated.
            s1["elements"][0]["text"] = "MUTATED"

            # 2. Second forced read on exact same frame with produce_evidence -> cache HIT + fresh receipt!
            req = rec.request()
            watcher._on({"topic": "perceive", "payload": {"produce_evidence": req}})
            s2 = await wait_next()
            assert counts == {"reader": 1, "detector": 1, "name_tiles": 1}
            assert s2["cached"] is True
            assert s2["ms"] == 0
            assert s2["ts"] >= s1["ts"]
            assert s2["elements"][0]["text"] == "プロデュース"
            assert s2["elements"][1]["text"] == "tile-1"
            assert "produce_frame" in s2
            assert s2["produce_frame"]["ts"] == s2["ts"]
            assert (rec.folder / s2["produce_frame"]["file"]).is_file()
            rec.scene(View.parse(s2), s2)

            # 3. Updating zukan.json invalidates the exact-frame cache.
            zukan_json.write_text('{"kinds":{"card":[]}}')
            os.utime(zukan_json, (time.time() + 2, time.time() + 2))
            watcher._on({"topic": "perceive"})
            s3 = await wait_next()
            assert counts == {"reader": 2, "detector": 2, "name_tiles": 2}
            assert s3["elements"][1]["text"] == "tile-2"

            # 4. Changing even a single pixel invalidates the exact-frame cache.
            current_frame[0] = frame2
            watcher._on({"topic": "perceive"})
            s4 = await wait_next()
            assert counts == {"reader": 3, "detector": 3, "name_tiles": 3}
            assert s4["elements"][1]["text"] == "tile-3"
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    try:
        asyncio.run(exercise())
    finally:
        rec.close()


def test_blank_frame_skips_yolo_detector(tmp_path, monkeypatch):
    monkeypatch.setattr(perception, "GRAB_EVERY", 0.005)
    blank = np.full((60, 45, 3), 4, np.uint8)
    non_blank = np.full((60, 45, 3), 40, np.uint8)
    assert perception.is_blank_frame(blank)
    assert not perception.is_blank_frame(non_blank)

    # Dark background with bright text (mean < 10 but std >= 8) must NOT be treated as blank.
    dark_with_text = np.zeros((60, 45, 3), np.uint8)
    dark_with_text[10:20, 10:20] = 255
    assert dark_with_text.mean() < 10.0 and dark_with_text.std() >= 8.0
    assert not perception.is_blank_frame(dark_with_text)

    current = [blank]
    reader_calls = 0
    detector_calls = 0
    seen_found = []
    got = asyncio.Event()

    def reader(f):
        nonlocal reader_calls
        reader_calls += 1
        return {"size": [45, 60], "ms": 3, "by": "remote", "elements": []}

    def detector(f):
        nonlocal detector_calls
        detector_calls += 1
        return [("card", (0, 0, 10, 10), 0.9)]

    def name_tiles(f, s, found):
        seen_found.append(list(found))

    async def exercise():
        watcher = _make_watcher(
            tmp_path,
            grab_fn=lambda: current[0],
            reader_fn=reader,
            detector_fn=detector,
            name_tiles_fn=name_tiles,
        )

        async def send(raw):
            got.set()

        watcher.ws = SimpleNamespace(send=send)
        task = asyncio.create_task(watcher._watch())
        try:
            watcher._on({"topic": "perceive"})
            await asyncio.wait_for(got.wait(), timeout=2.0)
            assert reader_calls == 1
            assert detector_calls == 0
            assert seen_found == [[]]

            got.clear()
            current[0] = non_blank
            watcher._on({"topic": "perceive"})
            await asyncio.wait_for(got.wait(), timeout=2.0)
            assert reader_calls == 2
            assert detector_calls == 1
            assert len(seen_found[1]) == 1
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())


def test_recover_dropped_buttons_handles_remote_drop_and_skips_covered_or_local(tmp_path):
    """Perception recovers dropped primary orange pills on remote scenes without extra OCR when already covered."""
    frame = np.full((960, 540, 3), 40, np.uint8)
    frame[840:900, 174:366] = (66, 110, 255)
    frame[860:882, 240:320:4] = (255, 255, 255)

    ocr_only_calls: list[tuple[int, int]] = []

    def fake_reader(img: np.ndarray, *, ocr_only: bool = False) -> dict:
        assert ocr_only is True
        h, w = img.shape[:2]
        ocr_only_calls.append((w, h))
        return {
            "size": [w, h],
            "ms": 12,
            "by": "remote",
            "elements": [{"kind": "text", "box": [0.35, 0.28, 0.45, 0.43], "text": "チェンジ", "score": 1.0}],
        }

    watcher = _make_watcher(tmp_path, grab_fn=lambda: frame, reader_fn=fake_reader)

    # 1. Remote scene with dropped bottom button -> recovers primary button via ocr_only crop.
    remote_scene = {"size": [540, 960], "ms": 200, "by": "remote", "elements": []}
    watcher.recover_dropped_buttons(frame, remote_scene)
    assert ocr_only_calls == [(192, 60)]
    assert len(remote_scene["elements"]) == 1
    btn = remote_scene["elements"][0]
    assert btn["kind"] == "button"
    assert btn["state"] == "primary"
    assert btn["text"] == "チェンジ"
    assert btn["box"] == [0.3222, 0.875, 0.3556, 0.0625]

    # 2. Calling again when already covered does ZERO extra OCR calls.
    watcher.recover_dropped_buttons(frame, remote_scene)
    assert ocr_only_calls == [(192, 60)]

    # 3. Local scenes are skipped (local Recogniser already performs dropped-pill recovery).
    local_scene = {"size": [540, 960], "ms": 200, "by": "local", "elements": []}
    watcher.recover_dropped_buttons(frame, local_scene)
    assert ocr_only_calls == [(192, 60)]
    assert local_scene["elements"] == []


def test_recover_dropped_buttons_recovers_dialog_white_secondary_pill_on_remote_scene(tmp_path):
    """Remote dialog scenes recover dropped bottom-straddling white secondary pills (`×タイトルへ`) with 0 extra calls once covered."""
    frame = np.full((960, 540, 3), 40, np.uint8)
    frame[706:754, 20:520] = (40, 180, 255)
    frame[758:870, 20:520] = (255, 255, 255)
    frame[836:902, 170:370] = (110, 110, 110)
    frame[840:898, 174:366] = (250, 250, 250)
    frame[860:880, 210:330:4] = (70, 70, 70)

    ocr_only_calls: list[tuple[int, int]] = []

    def fake_reader(img: np.ndarray, *, ocr_only: bool = False) -> dict:
        assert ocr_only is True
        h, w = img.shape[:2]
        ocr_only_calls.append((w, h))
        return {
            "size": [w, h],
            "ms": 14,
            "by": "remote",
            "elements": [{"kind": "text", "box": [0.18, 0.25, 0.65, 0.45], "text": "×タイトルへ", "score": 0.95}],
        }

    watcher = _make_watcher(tmp_path, grab_fn=lambda: frame, reader_fn=fake_reader)
    remote_scene = {
        "size": [540, 960],
        "ms": 200,
        "by": "remote",
        "elements": [
            {"kind": "dialog", "box": [0.037, 0.7354, 0.9259, 0.1708], "text": "日付変更", "score": 1.0},
            {"kind": "button", "box": [0.037, 0.7354, 0.7667, 0.049], "text": "日付変更", "score": 0.998, "state": "dim"},
            {"kind": "button", "box": [0.037, 0.7896, 0.9259, 0.1167], "text": "日付が変わりました。", "score": 1.0, "state": "secondary"},
        ],
    }

    watcher.recover_dropped_buttons(frame, remote_scene)
    assert ocr_only_calls == [(192, 58)]
    recovered = [e for e in remote_scene["elements"] if e.get("text") == "×タイトルへ"]
    assert len(recovered) == 1
    assert recovered[0]["kind"] == "button"
    assert recovered[0]["state"] == "secondary"
    assert recovered[0]["box"] == [0.3222, 0.875, 0.3556, 0.0604]

    # Second pass when button is present makes ZERO extra OCR calls.
    watcher.recover_dropped_buttons(frame, remote_scene)
    assert ocr_only_calls == [(192, 58)]


def _install_fake_openvino(monkeypatch, *, available_devices, fail_compile_devices=(), fail_infer_devices=()):
    """Install a lightweight fake `openvino` module for offline Detector unit tests."""
    import sys
    from types import ModuleType

    compiled_calls: list[tuple[object, str]] = []
    properties_set: list[dict] = []

    class _FakeModel:
        def __init__(self, dev: str):
            self.dev = dev
            self.inputs = [SimpleNamespace(shape=[1, 3, 768, 448])]
            self.outputs = ["out0"]

        def __call__(self, x):
            if self.dev in fail_infer_devices:
                raise RuntimeError(f"fake {self.dev} inference error")
            # (1, 4 + 3, 1) -> single high-conf card box at center
            out = np.zeros((1, 7, 1), dtype=np.float32)
            out[0, 0, 0] = 224.0
            out[0, 1, 0] = 384.0
            out[0, 2, 0] = 100.0
            out[0, 3, 0] = 100.0
            out[0, 4, 0] = 0.95
            return {"out0": out}

    class _FakeCore:
        def __init__(self):
            self.available_devices = list(available_devices)

        def set_property(self, props):
            properties_set.append(dict(props))

        def compile_model(self, model_path, device):
            compiled_calls.append((model_path, device))
            if device in fail_compile_devices:
                raise RuntimeError(f"fake {device} compile error")
            return _FakeModel(device)

    fake_ov = ModuleType("openvino")
    fake_ov.Core = _FakeCore
    monkeypatch.setitem(sys.modules, "openvino", fake_ov)
    return compiled_calls, properties_set


def test_detector_device_selection_cache_dir_and_cpu_fallback(tmp_path, monkeypatch):
    """Detector selects GPU by default when available, configures CACHE_DIR, honors GK_DETECTOR_DEVICE, and falls back to CPU."""
    from gk.agent import detector as det_mod

    model_path = tmp_path / "model.xml"
    model_path.write_text("<net/>")
    cache_dir = tmp_path / "cache" / "openvino"
    monkeypatch.delenv("GK_DETECTOR_DEVICE", raising=False)

    # 1. Default auto-selects GPU when GPU is available and creates CACHE_DIR.
    compiled, props = _install_fake_openvino(monkeypatch, available_devices=["CPU", "GPU"])
    det = det_mod.Detector(model_path, cache_dir=cache_dir)
    assert bool(det) is True
    assert det.device == "GPU"
    assert det.cache_dir == cache_dir
    assert cache_dir.is_dir()
    assert props == [{"CACHE_DIR": str(cache_dir)}]
    assert compiled == [(model_path, "GPU")]

    # 2. Explicit GK_DETECTOR_DEVICE=CPU overrides GPU default.
    monkeypatch.setenv("GK_DETECTOR_DEVICE", "cpu")
    compiled, _ = _install_fake_openvino(monkeypatch, available_devices=["CPU", "GPU"])
    det_cpu = det_mod.Detector(model_path, cache_dir=cache_dir)
    assert det_cpu.device == "CPU"
    assert compiled == [(model_path, "CPU")]

    # 3. No GPU available -> defaults to CPU.
    monkeypatch.delenv("GK_DETECTOR_DEVICE", raising=False)
    compiled, _ = _install_fake_openvino(monkeypatch, available_devices=["CPU"])
    det_nogpu = det_mod.Detector(model_path, cache_dir=cache_dir)
    assert det_nogpu.device == "CPU"
    assert compiled == [(model_path, "CPU")]

    # 4. GPU compile failure automatically falls back to CPU.
    compiled, _ = _install_fake_openvino(
        monkeypatch, available_devices=["CPU", "GPU"], fail_compile_devices=("GPU",)
    )
    det_fb = det_mod.Detector(model_path, cache_dir=cache_dir)
    assert bool(det_fb) is True
    assert det_fb.device == "CPU"
    assert compiled == [(model_path, "GPU"), (model_path, "CPU")]

    # 5. GPU runtime inference failure automatically recompiles on CPU and succeeds.
    compiled, _ = _install_fake_openvino(
        monkeypatch, available_devices=["CPU", "GPU"], fail_infer_devices=("GPU",)
    )
    det_rt = det_mod.Detector(model_path, cache_dir=cache_dir)
    assert det_rt.device == "GPU"
    found = det_rt(np.full((960, 540, 3), 120, dtype=np.uint8))
    assert det_rt.device == "CPU"
    assert len(found) == 1
    assert found[0][0] == "card"
    assert compiled == [(model_path, "GPU"), (model_path, "CPU")]


def test_settled_locally_skips_stale_prev_settle_stall_and_waits_out_blank_frames(tmp_path, monkeypatch):
    """`perceive` with `settled_locally=True` reads the first non-blank grab immediately, while still waiting out blank transition frames."""
    monkeypatch.setattr(perception, "GRAB_EVERY", 0.005)
    monkeypatch.setattr(perception, "FORCE_CALM_FOR", 5.0)
    monkeypatch.setattr(perception, "FORCE_RESTLESS", 10.0)

    stale_pre_tap = np.full((60, 45, 3), 50, np.uint8)
    post_tap_a = np.full((60, 45, 3), 180, np.uint8)
    post_tap_b = np.full((60, 45, 3), 210, np.uint8)
    blank = np.full((60, 45, 3), 3, np.uint8)

    async def exercise():
        grabs = 0
        seq = [stale_pre_tap, post_tap_a, post_tap_b]
        published: list[dict] = []
        got = asyncio.Event()
        read_frames: list[int] = []

        def grab():
            nonlocal grabs
            f = seq[min(grabs, len(seq) - 1)]
            grabs += 1
            return f

        def reader(f):
            read_frames.append(int(f.mean()))
            return {"size": [45, 60], "ms": 2, "by": "remote", "elements": []}

        watcher = _make_watcher(tmp_path, grab_fn=grab, reader_fn=reader)

        async def send(raw):
            published.append(json.loads(raw)["payload"])
            got.set()

        watcher.ws = SimpleNamespace(send=send)
        task = asyncio.create_task(watcher._watch())
        try:
            # First grab seeds stale `prev` (brightness 50) without settling yet, then `perceive(settled_locally=True)` arrives.
            await asyncio.sleep(0.015)
            # Replace remaining sequence with post_tap_a (huge diff=130 vs stale prev=50!).
            grabs_before = grabs
            seq[:] = [post_tap_a]
            grabs = 0
            got.clear()
            watcher._on({"topic": "perceive", "payload": {"settled_locally": True}})
            await asyncio.wait_for(got.wait(), timeout=1.0)
            # Read immediately on the very first grab (no GRAB_EVERY/FORCE_CALM_FOR stall)!
            assert grabs == 1
            assert read_frames[-1] == 180

            # Now test fail-closed blank frame guard: 2 blank frames followed by post_tap_b.
            seq[:] = [blank, blank, post_tap_b]
            grabs = 0
            got.clear()
            watcher._on({"topic": "perceive", "payload": {"settled_locally": True}})
            await asyncio.wait_for(got.wait(), timeout=1.0)
            # Must skip the 2 blank transition frames and read post_tap_b on grab 3!
            assert grabs == 3
            assert read_frames[-1] == 210
            assert grabs_before >= 1
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())


def test_passive_background_reads_throttled_while_active_and_resume_when_idle(tmp_path, monkeypatch):
    """Passive background reads are suppressed during ACTIVE_PASSIVE_GRACE after `perceive`, then resume automatically."""
    monkeypatch.setattr(perception, "GRAB_EVERY", 0.005)
    monkeypatch.setattr(perception, "ACTIVE_PASSIVE_GRACE", 0.08)
    monkeypatch.setattr(perception, "PASSIVE_THROTTLE_POLL", 0.01)

    frame_a = np.full((60, 45, 3), 80, np.uint8)
    frame_b = np.full((60, 45, 3), 170, np.uint8)
    current = [frame_a]
    reader_calls = 0
    published: list[dict] = []
    got = asyncio.Event()

    def reader(f):
        nonlocal reader_calls
        reader_calls += 1
        return {"size": [45, 60], "ms": 2, "by": "remote", "elements": []}

    async def exercise():
        watcher = _make_watcher(tmp_path, grab_fn=lambda: current[0], reader_fn=reader)

        async def send(raw):
            published.append(json.loads(raw)["payload"])
            got.set()

        watcher.ws = SimpleNamespace(send=send)
        task = asyncio.create_task(watcher._watch())
        try:
            # 1. Active `perceive` reads frame_a immediately.
            got.clear()
            watcher._on({"topic": "perceive", "payload": {"settled_locally": True}})
            await asyncio.wait_for(got.wait(), timeout=1.0)
            assert reader_calls == 1

            # 2. Screen changes to frame_b while within ACTIVE_PASSIVE_GRACE -> NO passive read!
            current[0] = frame_b
            await asyncio.sleep(0.035)
            assert reader_calls == 1

            # 3. Once ACTIVE_PASSIVE_GRACE elapses with no `perceive`, passive background read resumes for Web Console!
            got.clear()
            await asyncio.wait_for(got.wait(), timeout=1.0)
            assert reader_calls == 2
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())


def test_actions_request_read_sends_settled_locally_flag():
    """Actions.request_read(settled_locally=True) includes `settled_locally: True` in the `perceive` envelope."""
    from gk.agent import actions
    from gk.config import Config

    svc = actions.Actions(Config())
    sent: list[dict] = []

    async def fake_send(raw: str) -> bool:
        sent.append(json.loads(raw))
        return True

    svc.send = fake_send  # type: ignore[method-assign]

    async def exercise():
        assert await svc.request_read() is True
        assert await svc.request_read(settled_locally=True) is True

    asyncio.run(exercise())
    assert sent[0]["topic"] == "perceive"
    assert sent[0]["payload"] == {}
    assert sent[1]["topic"] == "perceive"
    assert sent[1]["payload"] == {"settled_locally": True}
