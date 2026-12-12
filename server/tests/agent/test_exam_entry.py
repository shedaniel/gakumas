from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.agent import exam_entry, produce, weekly
from gk.exam import produce_master

IDOL = "葛城リーリヤ【Agitato】"
STATS = {"vo":1488, "da":1390, "vi":1896}
PRIOR = dict(STATS, vi=1866)
PCT = {"vo":1374, "da":1466, "vi":1982}
MID = {"midterm_rank":1, "midterm_score":36833}
DATA = Path(__file__).resolve().parents[3] / "data"


def opening():
    def el(text, x, y):
        return dict(text=text, kind="text", box=[x, y, .12, .025])
    return {"elements": [el("審査基準", .15, .4), el("合格条件", .55, .4), el("3位以上", .55, .44),
                         el("950", .05, .48), el("1488", .2, .55), el("1390", .2, .60), el("1896", .2, .65),
                         el("916%", .5, .55), el("1321%", .5, .65), el("977%", .5, .66)]}


@pytest.fixture(autouse=True)
def master():
    if not (DATA / "master/produce_hajime_legend.json").is_file():
        pytest.skip("requires Legend master")


def test_pre_exam_values_are_distinct_from_combat():
    spec = produce_master.exam_spec("final", idol=IDOL)
    assert spec.score_mults(*PRIOR.values())["vi"] == 19.64
    assert exam_entry.opening(opening(), IDOL) == (STATS, PCT)
    for index, text in [(6,"1866"), (8,"1982%"), (7,"917%"), (1,""), (4,"")]:
        scene = opening()
        scene["elements"][index]["text"] = text
        with pytest.raises(ValueError):
            exam_entry.opening(scene, IDOL)


def checkpoint():
    info = dict(kind="final", idol=IDOL, origin="start", prior=PRIOR, observed=STATS, combat_pct=PCT,
                midterm=MID, captured=100, confirmed=110, source="opening.jpg")
    row = dict(week=18, as_of=120, source_run="segment", stats=STATS, entry_evidence=info, source="live")
    return SimpleNamespace(week=18,total_weeks=18,post_produce=False,dry_run=False,campaign_origin="start",
                           campaign_sources=["start","segment"],started_at=140,weekly_forecasts=[row],
                           idol=IDOL,stats=deepcopy(PRIOR),midterm_result=MID)


def test_resume_adopts_verified_absolute_values_once():
    state = checkpoint()
    verified = ("final", {"pct":PCT}, 12)
    assert exam_entry.reconcile(state, verified)
    assert state.stats == STATS
    assert not exam_entry.reconcile(state,verified)
    assert state.stats == STATS


@pytest.mark.parametrize("field,value", [
    ("started_at",100), ("campaign_origin","other"), ("campaign_sources",["unlinked"]),
    ("week",17), ("idol","other"), ("stats",dict(PRIOR,da=1400)), ("midterm_result",None),
])
def test_no_cross_run_or_earlier_week_updates(field,value):
    state = checkpoint()
    setattr(state,field,value)
    prev = deepcopy(state.stats)
    assert not exam_entry.reconcile(state, ("final", {"pct":PCT}, 12))
    assert state.stats == prev


def test_partial_or_contradictory_observation_ignored():
    for exam in [None, ("midterm",{"pct":PCT},10), ("final",{"pct":{"vi":1982}},12),
                 ("final",{"pct":dict(PCT,vi=1964)},12)]:
        state = checkpoint()
        assert not exam_entry.reconcile(state,exam)
        assert state.stats == PRIOR


def test_verified_later_entry_updates_only_final_forecast():
    paths = list((DATA/"produce/runs").glob("20261212-185005-*.json"))
    if not paths or not list((DATA/"produce/weekly").glob("20261212-184654-*.json")):
        pytest.skip("local W18 reconfirmation")
    content = json.loads(paths[0].read_text())
    points = weekly.read_saved(DATA, content)
    assert len(points)==18 and points[-2]["stats"] == PRIOR and points[-1]["stats"] == STATS
    state = produce.ProduceState.from_dict(dict(content, weekly_forecasts=points, post_produce=False))
    state.stats = dict(PRIOR)
    assert exam_entry.reconcile(state,("final",{"pct":PCT},12))
    assert produce._exam_battle_spec(state,"final")["mults"] == {"vo":13.74,"da":14.66,"vi":19.82}
