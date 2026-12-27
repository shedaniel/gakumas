"""High-coverage recording with local fixtures only. No game capture or external input."""
import hashlib
import json
import random
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import produce, produce_evidence as evidence
from gk.agent.scene import View
from test_post_exam_run import synthetic_home
import test_produce_evidence as sampled


@pytest.fixture(autouse=True)
def enable_full(monkeypatch):
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE", "full")


def test_exact_source_and_caps(tmp_path):
    st = produce.ProduceState("offline", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, st)
    assert rec.full and rec.request()["mode"] == "full"
    assert (evidence.FULL_IMAGES * evidence.FULL_IMAGE_CAP * 2 + evidence.FULL_LOG_CAP) < 16 * 1024**3
    rec.requests["campaign"] = 1500
    view = synthetic_home()
    raw = produce._view_to_scene(view)
    frame = np.random.default_rng(4).integers(0, 256, (960,540,3), np.uint8)
    req = rec.request()
    assert req["slot"] == 1500
    assert not evidence.perception_image(tmp_path, dict(req, slot=3800), raw, frame)
    assert not evidence.perception_image(tmp_path, dict(req, slot=-1), raw, frame)
    raw["produce_frame"] = evidence.perception_image(tmp_path, req, raw, frame)
    rec.scene(view,raw)
    rec.sent("tap",view.ts+1,view.elements[0])
    rec.requests["campaign"] = 3600
    assert rec.request() is None
    st.status = "done"
    assert 3792 <= rec.request()["slot"] < 3800
    rec.close()
    records = sampled.rows(rec)
    scene, = [r for r in records if r["event"] == "scene"]
    image = rec.folder / scene["image"]["file"]
    assert np.array_equal(cv2.imread(str(image)), frame)
    sent, = [r for r in records if r["event"]=="input"]
    assert sent["scene_ts"] == view.ts and sent["target"] == scene["scene"]["elements"][0]
    assert records[-1]["omitted"]["scene_budget"] == 1


def test_full_transport_preserves_final_and_resume(tmp_path, monkeypatch):
    sampled.test_offline_controller_exit_records_the_accepted_observations_and_input(tmp_path, monkeypatch)
    folder, = (tmp_path/"data/produce/evidence").iterdir()
    events = sampled.rows(SimpleNamespace(folder=folder))
    assert events[0]["mode"] == "full"
    snapshots = [e for e in events if e["event"] == "checkpoint"]
    assert [r["step"] for r in snapshots] == [0,1,2]
    assert snapshots[0]["campaign_parent"].startswith("20261212-200548-")
    assert snapshots[-1]["latest_event"]["home_after_exit"]["observed"]
    assert snapshots[-1]["snapshot"]["final_score"] == 13607
    settings, = [r for r in events if r["event"] == "settings"]
    assert settings["seed0"] == 5000 and settings["game_seed"] is None
    assert settings["resume"]["campaign"] == snapshots[0]["campaign_parent"]
    decision, = [r for r in events if r["event"] == "decision"]
    tap, = [r for r in events if r["event"] == "input"]
    assert tap["scene_ts"] == decision["scene_ts"]
    assert decision["screen"] == "result"
    assert decision["before_dispatch"]["deck"] == snapshots[0]["snapshot"]["deck"]
    manifests = [r for r in events if r["event"] == "manifest"]
    assert len(manifests) == 1
    assert "loaded_gk_py" in manifests[0]["on_disk_sha256"]
    assert "gk_py_loaded" in manifests[0]
    assert "gk_py_profile" in manifests[0]


def test_repeated_reads_reconstruct_card_drink_and_training_twice(tmp_path):
    st = produce.ProduceState("simulated", dry_run=False, deck=["楽観的+"], drinks=["初星水"], p_points=270)
    rec = evidence.Recorder.start(tmp_path,st)
    rec.setup("step2_support", [{"name":"天性の才能","level":35,"private":"do not persist"}],False)
    rec.setup("step3_memory", [{"idx":172,"phase":"start"}],True)
    st.campaign_origin = st.run_id
    produce.save_run(tmp_path,st)
    st.deck.append("始まりの合図+")
    st.history.append({"step":1,"screen":"card_pick","recommendation":{"action":"confirm_card"}})
    produce.save_run(tmp_path,st)
    st.p_points -= 70
    st.custom_cards = {"楽観的+": {"pick_counts":[0,0,1]}}
    st.history.append({"step":2,"screen":"consult","training":{"cost":70}})
    produce.save_run(tmp_path,st)
    st.history.append({"step":3,"screen":"lesson_or_exam"})
    produce.save_run(tmp_path,st)
    gen=random.Random(94)
    rec.battle(gen, {"deck":st.deck},False)
    st.drinks.clear()
    produce.save_run(tmp_path,st)
    root=tmp_path/"road/traces"
    root.mkdir(parents=True)
    for file in ("exam.jsonl","exam.config.json"):
        (root/file).write_text("{}\n")
    rec.trace("exam.jsonl",{"t":10,"turn":1,"play":"楽観的+"})
    rec.close()
    def reconstruct():
        events=sampled.rows(rec)
        frames={r["step"]:produce.ProduceState.from_dict(r["snapshot"]) for r in events if r["event"]=="checkpoint"}
        return [(k,v.deck,v.p_points,v.drinks,v.custom_cards) for k,v in frames.items()]
    first=reconstruct()
    assert first==reconstruct() and first[0][1]==["楽観的+"] and first[1][1][-1]=="始まりの合図+"
    assert first[1][2]==270 and first[-1][2:]==(200,[],st.custom_cards)
    events=sampled.rows(rec)
    assert "do not persist" not in str(events)
    opened,=[r for r in events if r["event"]=="battle_open"]
    result=random.Random()
    version,nums,last=opened["mirror_rng"]
    result.setstate((version,tuple(nums),last))
    assert result.random()==gen.random()
    links=[r for r in events if r["event"]=="trace_digest"]
    assert len(links)==2
    for link in links:
        assert link["sha256"]==hashlib.sha256((root/link["file"]).read_bytes()).hexdigest()


def test_private_and_skipped_observations_never_carry_text(tmp_path):
    st = produce.ProduceState("private",dry_run=False)
    rec = evidence.Recorder.start(tmp_path,st)
    v=synthetic_home()
    v.elements[0].text = "DMM password forbidden-marker-abc"
    raw=produce._view_to_scene(v)
    assert not evidence.perception_image(tmp_path, rec.request(),raw,np.zeros((16,16,3),np.uint8))
    rec.skipped(v,"stale")
    rec.scene(v,raw)
    rec.decision(1,v,{"screen":"unknown","parsed":{"test":"forbidden-marker-abc"}})
    rec.sent("tap",v.ts+1,v.elements[0])
    rec.close()
    events=sampled.rows(rec)
    assert "forbidden-marker-abc" not in str(events) and not list(rec.folder.glob("*.png"))
    assert any(e["event"]=="skipped_scene" and e["reason"]=="stale" for e in events)
    assert next(e for e in events if e["event"]=="input")["target"] is None


def test_delayed_exact_setup_image_reaches_ap_check(tmp_path, monkeypatch):
    """An encoder delayed beyond the sampled deadline must bind to the same AP scene."""
    import asyncio
    import time
    from pathlib import Path
    from gk.agent import perception, supervised
    from gk.config import CONFIG

    src = CONFIG.data / "shots/produce/06_step4_confirm.jpg"
    if not src.exists():
        pytest.skip("requires archived setup")
    frame = cv2.imread(str(src))
    scene = json.loads((Path(__file__).parent/"fixtures/setup/step4-confirm.json").read_text())
    owner = produce.ProduceState("delayed", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, owner)
    seen = []
    class Delivered(Exception):
        pass

    async def publish(msg):
        seen.append(json.loads(msg)["payload"])
        raise Delivered

    def delayed(*args):
        time.sleep(.13)
        return evidence.perception_image(*args)

    watcher = object.__new__(perception.Perception)
    watcher.grabber = SimpleNamespace(grab=lambda: frame)
    watcher.cfg = SimpleNamespace(data=tmp_path)
    watcher.ws = SimpleNamespace(send=publish)
    watcher.detector = lambda f: []
    watcher.reader = lambda f: dict(scene)
    watcher.name_tiles = lambda *args: None
    watcher._on({"topic":"perceive", "payload":{"produce_evidence":rec.request()}})
    monkeypatch.setattr(perception, "perception_image", delayed)
    monkeypatch.setattr(perception, "GRAB_EVERY", .01)
    try:
        with pytest.raises(Delivered):
            asyncio.run(asyncio.wait_for(watcher._watch(), 3))
        raw, = seen
        view = View.parse(raw)
        rec.scene(view, raw)
        report = {"parsed":{"ap_before":100,"ap_after":80},"recommendation":{"action":"start_produce"}}
        assert raw["produce_frame"]["ts"] == view.ts
        assert supervised.start_hold(view, report, rec, raw) is None
        assert supervised.start_hold(view, report, rec, dict(raw, ts=view.ts+1))
    finally:
        rec.close()


def test_full_mode_respects_jpeg_format_override(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_PRODUCE_EVIDENCE_FORMAT", "jpeg")
    st = produce.ProduceState("full-jpeg", dry_run=False)
    rec = evidence.Recorder.start(tmp_path, st)
    assert rec is not None and rec.full
    view = synthetic_home()
    raw = produce._view_to_scene(view)
    frame = np.random.default_rng(11).integers(0, 256, (120, 90, 3), np.uint8)
    req = rec.request()
    raw["produce_frame"] = evidence.perception_image(tmp_path, req, raw, frame)
    rec.scene(view, raw)
    rec.close()
    records = sampled.rows(rec)
    scene, = [r for r in records if r["event"] == "scene"]
    assert scene["image"] is not None
    assert scene["image"]["file"].endswith(".jpg")
    saved = rec.folder / scene["image"]["file"]
    assert hashlib.sha256(saved.read_bytes()).hexdigest() == scene["image"]["sha256"]
