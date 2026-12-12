import asyncio
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.agent import produce, supply
from gk.agent.scene import El, View


def screen():
    return View([El("button", (.7352, .0167, .2222, .1104), "950 審查基準", "secondary"),
                 El("text", (.0981, .0292, .1185, .0208), "活動支給"),
                 El("text", (.45, .0385, .1611, .0312), "23/36"), El("text", (.5093, .0719, .1, .0312), "270")], 1)


def test_real_two_gift_screen_and_detector_translation():
    path = Path(__file__).resolve().parents[3] / "data/shots/produce/45_week13_katsudo_shikyu.jpg"
    if not path.exists():
        pytest.skip("requires saved W13 supply frame")
    f = cv2.imread(str(path))
    v = screen()
    box = supply.chest(f, v, "活動支給")
    assert box and any(abs(box.centre[0]*540-x)<5 and abs(box.centre[1]*960-y)<5
                       for x, y in ((271, 550), (332, 745)))
    shifted = supply.chest(np.roll(f, (-27, 11), axis=(0, 1)), v, "活動支給")
    assert shifted.centre == pytest.approx((box.centre[0]+11/540, box.centre[1]-27/960))
    r = SimpleNamespace(frame=lambda: asyncio.sleep(0, result=f))
    report = asyncio.run(produce._scout_live_scene(r, v, produce.ProduceState(run_id="test"), 1, produce.ProduceGuard()))
    assert report["planned_tap"]["point"] == list(box.centre)
    assert produce._anchored_tap(v, report["planned_tap"])


def test_title_without_chest_cannot_advance_or_accept_an_overlay():
    v = screen()
    f = np.zeros((960, 540, 3), np.uint8)
    assert not supply.chest(f, v, "活動支給")
    template = next((Path(supply.__file__).parent / "refs/rewards").glob("*.png"))
    f[395:475, 155:251] = cv2.imread(str(template))
    assert supply.chest(f, v, "活動支給")
    for el in (El("button", (.4, .5, .3, .1), "受け取る", "primary"),
               El("text", (.4, .5, .3, .1), "Pドリンク獲得"), El("dialog", (.1, .2, .7, .5), "")):
        assert not supply.chest(f, View(v.elements+[el], 2), "活動支給")
