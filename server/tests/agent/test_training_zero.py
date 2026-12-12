"""Before, after and charge are independent observations for a visible zero cost."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import produce as p, training, training_debit as debit

ROOT = Path(__file__).resolve().parents[3]


def archive(label):
    path = ROOT / f"data/produce/reviews/20261212-w17{label}.json"
    if not path.exists() or not path.with_suffix(".jpg").exists():
        pytest.skip("original local W17 receipt")
    return p._as_view(json.loads(path.read_text())["payload"]), cv2.imread(str(path.with_suffix(".jpg")))


@pytest.mark.parametrize("factor", [1, 1.5, 2])
def test_digit_on_exact_after_tile_only(factor):
    for stage, expected in (("presence2", [False,True]), ("presence3", [True])):
        view, image = archive(stage)
        frame = cv2.resize(image, None, fx=factor, fy=factor)
        tiles = sorted([t for t in view.all("tile") if t.tile_class=="card"], key=lambda t:t.centre[1])
        assert [bool(training.zero_cost_glyph(frame, tile)) for tile in tiles] == expected
        assert training.zero_cost_glyph(np.zeros_like(frame),tiles[-1]) is None


def test_other_upgraded_tiles_do_not_supply_cost():
    for stage in ("remaining","custom","third","thirdreceipt","post","after","plus","debit","presence"):
        view, image = archive(stage)
        for tile in view.all("tile"):
            if tile.tile_class=="card":
                assert not training.zero_cost_glyph(image,tile)


def quote():
    st=p.ProduceState(run_id="replay",idol="葛城リーリヤ【Agitato】",plan="センス")
    st.campaign_origin="source"
    st.week=17
    st.p_points=120
    st.deck=["存在感+"]
    st.final_visit_confirmed=True
    st.tokubetsu_target_card="存在感+"
    st.tokubetsu_target_option="好調コスト値-"
    st.tokubetsu_selected_slot=[2,6]
    st.tokubetsu_pending_cost=40
    step,=(x for x in p._training_steps("存在感+",st) if x["option_label"]==st.tokubetsu_target_option)
    st.tokubetsu_pending_variant=step["record"]
    return st,step


def test_ordinary_missing_cost_text_still_blocks(monkeypatch):
    view, image = archive("presence3")
    st, step = quote()
    monkeypatch.setattr(debit._rust.load(),"TRAINING_ZERO_TILE", False, raising=False)
    assert debit.verify(view,st,step,image) is None


@pytest.mark.parametrize("failure", ["same-frame", "blank", "changed", "price","glyph",None])
def test_require_two_independent_images_and_a_fresh_execution(monkeypatch,failure):
    view,frame = archive("presence3")
    st,step = quote()
    monkeypatch.setattr(debit._rust.load(),"TRAINING_ZERO_TILE",True,raising=False)
    monkeypatch.setattr(debit,"typed_guard",lambda:True)
    monkeypatch.setattr(p,"_rank_training",lambda *_:(step,100))
    later=replace(view,ts=view.ts+1)
    first=frame.copy()
    if failure=="same-frame":
        first=frame
    if failure=="blank":
        first[:]=0
    if failure=="price":
        later.elements=[replace(e,text="41") if e.text=="40" else e for e in later.elements]
    if failure=="glyph":
        box=debit._measured_cost(view,st,step,frame)
        x,y,w,h=[round(a*b) for a,b in zip(box,(frame.shape[1],frame.shape[0])*2)]
        first[y:y+h,x:x+w]=0
    if failure in {"same-frame","blank","price","glyph"}:
        with pytest.raises(ValueError):
            debit.authorize(st,view,later,frame,128,first_frame=first)
        assert st.training_authorization is None
        return
    debit.authorize(st,view,later,frame,128,first_frame=first)
    expected=st.training_authorization[2]
    third=np.zeros_like(frame) if failure=="changed" else frame.copy()
    run=SimpleNamespace(frame=lambda:asyncio.sleep(0,result=third))
    result=asyncio.run(debit.plan(run,later,st,{"parsed":{}}))
    assert st.training_authorization is None
    if failure:
        assert result["planned_tap"] is None
    else:
        assert result["planned_tap"]["reason"]=="confirm verified training at 40P 存在感+ 好調コスト値- 1,0"
        assert st.training_execution[3]==expected
