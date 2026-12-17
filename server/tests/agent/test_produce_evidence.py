"""Offline transport and source frame checks. No bus, real game or input driver."""
import asyncio
import hashlib
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np

from gk.agent import actions, campaign_state, produce, produce_evidence as evidence
from gk.agent.scene import El, View
from test_actions_queue import _make_actions
from test_post_exam_run import actual, checkpoint, synthetic_home


def rows(rec):
    return [json.loads(s) for s in (rec.folder / "events.jsonl").read_text().splitlines()]


def test_exact_game_image_is_from_the_original_ocr_array(tmp_path):
    state = produce.ProduceState("run", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, state)
    assert rec and evidence.Recorder.start(tmp_path, state) is None
    assert campaign_state.fresh_id(tmp_path, "run") == "run-1"
    raw = produce._view_to_scene(synthetic_home())
    original = np.random.default_rng(30).integers(0, 256, size=(128, 96, 3), dtype=np.uint8)
    frame = original.copy()
    request = rec.request()
    assert evidence.perception_image(tmp_path, dict(request, run_id=".."), raw, frame) is None
    assert evidence.perception_image(tmp_path, dict(request, session="wrong"), raw, frame) is None
    assert evidence.perception_image(tmp_path, dict(request, slot=-1), raw, frame) is None
    ref = raw["produce_frame"] = evidence.perception_image(tmp_path, request, raw, frame)
    frame.fill(0)
    assert not evidence.perception_image(tmp_path, request, raw, frame)
    rec.scene(View.parse(raw), raw)
    rec.scene(View.parse(dict(raw, ts=raw["ts"]+1)), raw)
    rec.close()
    first, second = rows(rec)[1:3]
    assert first["image"]["sha256"] == ref["sha256"] and second["image"] is None
    saved_path = rec.folder / ref["file"]
    assert saved_path.suffix == ".jpg"
    saved_bytes = saved_path.read_bytes()
    assert hashlib.sha256(saved_bytes).hexdigest() == ref["sha256"]
    ok, expected_jpg = cv2.imencode(".jpg", original, [cv2.IMWRITE_JPEG_QUALITY, evidence.JPEG_QUALITY])
    assert ok and saved_bytes == expected_jpg.tobytes()
    assert first["scene"]["elements"][0]["text"] == "プロデュース"
    assert rows(rec)[-1]["status"] == "prelog"
    assert not evidence.perception_image(tmp_path, dict(request, slot=1), raw, frame)


def test_evidence_format_env_override_png_and_jpeg(tmp_path, monkeypatch):
    original = np.random.default_rng(77).integers(0, 256, size=(96, 72, 3), dtype=np.uint8)
    raw = produce._view_to_scene(synthetic_home())

    monkeypatch.setenv("GK_PRODUCE_EVIDENCE_FORMAT", "png")
    st_png = produce.ProduceState("fmt-png", dry_run=False)
    rec_png = evidence.Recorder.start(tmp_path, st_png)
    ref_png = raw["produce_frame"] = evidence.perception_image(tmp_path, rec_png.request(), raw, original)
    rec_png.scene(View.parse(raw), raw)
    rec_png.hud({"turns_left": 5, "hp": 20, "score": 100, "hand": []}, original, 10.0)
    rec_png.close()
    assert ref_png["file"].endswith(".png")
    assert np.array_equal(original, cv2.imread(str(rec_png.folder / ref_png["file"])))
    assert len(list(rec_png.folder.glob("hud-*.png"))) == 1

    monkeypatch.setenv("GK_PRODUCE_EVIDENCE_FORMAT", "jpeg")
    st_jpg = produce.ProduceState("fmt-jpg", dry_run=False)
    rec_jpg = evidence.Recorder.start(tmp_path, st_jpg)
    ref_jpg = raw["produce_frame"] = evidence.perception_image(tmp_path, rec_jpg.request(), raw, original)
    rec_jpg.scene(View.parse(raw), raw)
    rec_jpg.hud({"turns_left": 5, "hp": 20, "score": 100, "hand": []}, original, 10.0)
    rec_jpg.close()
    assert ref_jpg["file"].endswith(".jpg")
    assert hashlib.sha256((rec_jpg.folder / ref_jpg["file"]).read_bytes()).hexdigest() == ref_jpg["sha256"]
    assert len(list(rec_jpg.folder.glob("hud-*.jpg"))) == 1


def test_storage_caps_and_privacy_do_not_disclose_auth_data(tmp_path, monkeypatch):
    dry = produce.ProduceState("dry")
    assert evidence.Recorder.start(tmp_path, dry) is None
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE", "0")
    dry.dry_run = False
    assert evidence.Recorder.start(tmp_path, dry) is None and not (tmp_path / "produce").exists()
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE", "1")
    rec = evidence.Recorder.start(tmp_path, dry)
    assert rec is not None
    view = synthetic_home()
    view.elements.append(El("text", (0., 0., 1., 1.), "DMM ログイン private@example.com"))
    frame = np.zeros((40, 50, 3), np.uint8)
    assert not evidence.perception_image(tmp_path, rec.request(), produce._view_to_scene(view), frame)
    rec.scene(view, {})
    for _ in range(evidence.SCENES):
        rec.request()
    assert rec.request() is None
    dry.week = dry.total_weeks
    assert rec.request()["slot"] < evidence.SCENES
    dry.memory_generated = True
    assert rec.request()["slot"] >= evidence.SCENES
    dry.status = "done"
    assert rec.request()["slot"] >= evidence.SCENES + evidence.ENDING - 2
    monkeypatch.setattr(evidence, "LOG_CAP", rec.size)
    rec.sent("tap", 3.)
    rec.close()
    assert rows(rec)[-1]["dropped"] == 1
    assert rows(rec)[1]["event"] == "omitted_scene"
    assert "private" not in (rec.folder / "events.jsonl").read_text().splitlines()[1]
    assert not list(rec.folder.glob("*.png")) and not list(rec.folder.glob("*.jpg"))


def test_offline_controller_exit_records_the_accepted_observations_and_input(tmp_path, monkeypatch):
    # The original game summary and reconstructed Home are deliberately local.
    # Never copy a record from this fake transport back to the live archive.
    source = checkpoint("200548")
    prior = json.loads(source.read_text())
    path, summary = actual("w18complete")
    frame = cv2.imread(str(path.with_suffix(".jpg")))
    root = tmp_path / "data"
    for key in [*prior["campaign_sources"], source.stem]:
        original = source.parent / (key + ".json")
        (produce.runs_dir(root) / original.name).symlink_to(original.resolve())
    monkeypatch.setattr(produce.weekly, "queue", lambda *a, **k: None)
    monkeypatch.setattr(actions.Run, "frame", lambda *a: asyncio.sleep(0, result=frame))
    monkeypatch.setattr(actions, "SETTLE_AFTER_TAP", 0)

    async def exercise():
        service, socket = _make_actions(tmp_path)
        proc = next(pr for pr in actions.PROCEDURES if pr.id == "produce-play")
        run = service.current = actions.Run(service, proc, dict(
            idol=prior["idol"], dry_run="0", resume_campaign=source.stem, max_steps="5"))
        scenes = iter([summary, synthetic_home()])
        send = socket.send

        async def reply(text):
            msg = json.loads(text)
            await send(text)
            if msg["topic"] == "perceive":
                observation = next(scenes)
                observation.ts = time.time()
                payload = produce._view_to_scene(observation)
                if observation is summary:
                    payload["produce_frame"] = evidence.perception_image(
                        root, msg["payload"]["produce_evidence"], payload, frame)
                await service._on({"topic":"scene", "payload":payload})

        socket.send = reply
        await service._execute(run)
        assert run.state == "done", run.steps[-1]
        assert len(socket.by_topic("input")) == 1
        assert run.produce_evidence is None
    asyncio.run(exercise())
    folder, = (root / "produce/evidence").iterdir()
    doc = (root / "produce/runs" / (folder.name + ".json")).read_bytes()
    after = json.loads(doc)
    items = rows(SimpleNamespace(folder=folder))
    assert [r["seq"] for r in items] == list(range(1, len(items)+1))
    if items[0].get("mode") == "full":
        items = [r for r in items if r["event"] in ("start", "scene", "input", "end")]
    assert [r["event"] for r in items] == ["start", "scene", "input", "scene", "end"]
    assert items[-1]["dropped"] == 0 and items[-1]["run_sha256"] == hashlib.sha256(doc).hexdigest()
    signal = after["history"][-1]["home_after_exit"]
    assert items[1]["scene"]["ts"] == signal["summary_ts"] < items[2]["sent_at"] < signal["home_ts"]
    assert items[2]["kind"] == "tap" and "x" not in items[2] and "label" not in items[2]
    assert items[1]["image"] and not items[3]["image"]
    assert items[3]["scene"]["ts"] == signal["home_ts"] and View.parse(items[3]["scene"]).is_home
    assert [r["step"] for r in items[1:4]] == [1, 1, 2]
    assert not (folder / ".active").exists()


def test_perception_watch_attaches_pixels_from_the_reader_without_an_extra_grab(tmp_path):
    from gk.agent import perception

    st = produce.ProduceState("perception", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, st)
    original = np.full((60, 45, 3), 31, np.uint8)
    later = np.full_like(original, 65)
    frames = iter([original, original, later])
    seen = []
    class Finished(Exception):
        pass

    async def publish(text):
        seen.append(json.loads(text)["payload"])
        raise Finished

    async def exercise():
        watcher = object.__new__(perception.Perception)
        watcher.grabber = SimpleNamespace(grab=lambda: next(frames))
        watcher.cfg = SimpleNamespace(data=tmp_path)
        watcher.ws = SimpleNamespace(send=publish)
        watcher.detector = lambda f: []
        watcher.reader = lambda f: produce._view_to_scene(synthetic_home())
        watcher.name_tiles = lambda *a: None
        watcher._on({"topic":"perceive", "payload":{"produce_evidence":rec.request()}})
        try:
            await asyncio.wait_for(watcher._watch(), 3.)
        except Finished:
            pass
    try:
        asyncio.run(exercise())
        scene, = seen
        rec.scene(View.parse(scene), scene)
        image = rec.folder / scene["produce_frame"]["file"]
        assert image.suffix == ".jpg"
        assert np.allclose(cv2.imread(str(image)), original, atol=2)
        assert next(frames) is later
        assert scene["produce_frame"]["ts"] == scene["ts"]
        assert not evidence._allowed([{"text":"プロデュース"}, {"text":"パス"}, {"text":"ワード"}])
        assert not evidence._allowed([{"text":"プロデュース"}, {"text":"Ｐａｓｓ ｗｏｒｄ"}])
    finally:
        rec.close()
