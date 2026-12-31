import json
from pathlib import Path

import numpy as np
import pytest

from gk.agent import diagnostics, produce
from gk.agent.recovery import Rung, Uncertainty
from tests.agent.pause_replay import bundle_views, pause


@pytest.fixture
def write(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))

    def save(run="run", scene=None, screen="week_schedule", **report):
        return diagnostics.write_bundle(
            tmp_path, produce.ProduceState(run), why=Uncertainty(screen, "unreadable"),
            rung=Rung.PARK, views=[scene or pause(14)],
            frames=[np.zeros((12, 16, 3), np.uint8)], report=report)

    return save


def test_atomic_pause_replay(write, monkeypatch, tmp_path):
    rename = Path.rename
    def inspect(path, dest):
        assert not dest.exists()
        assert {f.name for f in path.iterdir()} == {"bundle.json", "frame-0.png"}
        return rename(path, dest)

    monkeypatch.setattr(Path, "rename", inspect)
    bundle = write(label="ログイン", token="secret")
    assert bundle == tmp_path / "produce/diagnostics/run/0001-week_schedule-r7"
    payload = json.loads((bundle / "bundle.json").read_text())
    assert payload["report"] == {"label": None}
    assert bundle_views(bundle) == [pause(14)]
    assert not (tmp_path / "produce/evidence").exists()


def test_sensitive_or_unsafe_paths_skipped(write, tmp_path):
    scene = pause(14)
    scene.elements[0].text = "パスワード"
    assert write(scene=scene) is None
    assert write(run="../escape") is None
    assert write(screen="../escape") is None
    assert not (tmp_path / "produce").exists()


def test_retention(write, tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "MAX_PER_RUN", 2)
    monkeypatch.setattr(diagnostics, "MAX_TOTAL", 3)
    first, second, third = write(), write(), write()
    assert not first.exists() and second.exists() and third.exists()
    assert write("other") and write("third")
    assert len(list(tmp_path.rglob("bundle.json"))) == 3


def test_io_failure_leaves_no_partial_bundle(write, tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(Path, "rename", fail)
    assert write() is None
    assert not list((tmp_path / "produce/diagnostics/run").iterdir())


def test_perception_receipt_requires_same_frame(tmp_path):
    import hashlib
    import cv2
    from gk.agent import produce_evidence

    view = pause(14)
    state = produce.ProduceState("receipt")
    folder = tmp_path / "produce/evidence" / state.run_id
    folder.mkdir(parents=True)
    path = folder / "scene-012.jpg"
    assert cv2.imwrite(str(path), np.zeros((12, 16, 3), np.uint8))
    raw = dict(ts=view.ts, produce_frame=dict(ts=view.ts, file=path.name, run_id=state.run_id,
                                               sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    assert produce_evidence.scene_image(raw, view, "different") is None
    assert produce_evidence.scene_image(dict(raw, ts=0), view, state.run_id) is None
    receipt = produce_evidence.scene_image(raw, view, state.run_id)
    assert receipt is not None

    def bundle():
        return diagnostics.write_bundle(tmp_path, state, why=Uncertainty("week_schedule", "wait"),
                                        rung=Rung.PARK, views=[view], frames=[receipt], report={})
    assert (bundle() / "frame-0.png").is_file()
    path.write_bytes(b"newer scene")
    assert not (bundle() / "frame-0.png").exists()
