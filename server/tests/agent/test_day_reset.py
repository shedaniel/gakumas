"""Offline checks. No service, game driver or campaign edits."""
import json
from pathlib import Path

import cv2
import pytest

from gk.agent import day_reset as reset, produce

ROOT=Path(__file__).resolve().parents[3]/"data"


def saved(key):
    path=ROOT/"produce"/"reviews"/("20261212-"+key+".json")
    if not path.is_file():
        pytest.skip("requires local Agitato ending captures")
    return produce._as_view(json.loads(path.read_text())["payload"])


@pytest.mark.parametrize("key,kind", [
    ("r2date","reset"),("retrytail-11458-1797105777","title"),("w18titleafter","login")])
def test_exact_controls(key,kind):
    scene=saved(key)
    event,button=reset.step(scene)
    assert event==kind and button in scene.elements
    assert produce.ProduceGuard().check_tap(scene,button.text,"verified interrupted final")["decision"]=="allow"
    scene.elements.remove(button)
    assert reset.step(scene) is None


def test_clipped_completion_needs_both_color_and_receipt():
    scene=saved("w18complete")
    frame=cv2.imread(str(ROOT/"produce/reviews/20261212-w18complete.jpg"))
    checked=reset.completion_next(scene,frame)
    assert checked and checked.text=="次"
    assert not reset.completion_next(scene,frame*0)
    scene.elements=[e for e in scene.elements if "履歴" not in e.text]
    assert not reset.completion_next(scene,frame)


def test_ignore_only_proven_completed_trace(tmp_path):
    root=tmp_path/"produce"
    (root/"reviews").mkdir(parents=True)
    (root/"runs").mkdir()
    marker={"origin":"start","source":"last","trace":"end.jsonl"}
    (root/"reviews/last.rollover.json").write_text(json.dumps(marker))
    assert not reset.completed_trace(tmp_path,"end.jsonl")
    row={"campaign_origin":"start","campaign_sources":["last"],"memory_generated":True,
         "final_score":13607,"status":"done","dry_run":False}
    (root/"runs/end.json").write_text(json.dumps(row))
    assert reset.completed_trace(tmp_path,"end.jsonl")
    assert not reset.completed_trace(tmp_path,"other.jsonl")
