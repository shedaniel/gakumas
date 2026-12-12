"""The original final and its retry may confirm an upgrade together, never unilaterally."""
from collections import Counter
from copy import deepcopy
import json

import pytest

from gk.agent import pile_scan
from gk.config import CONFIG
from gk.exam import resolve


def recordings():
    def read(stamp):
        path = next((CONFIG.data/"road/traces").glob(f"*Agitato*{stamp}.config.json"), None)
        if path is None:
            pytest.skip("requires both second-campaign exam openings")
        return json.loads(path.read_text())
    original, retry = read(1797101489), read(1797104494)
    hud = dict(turns_left=len(retry["turns"]), score=0, hp=retry["stamina"], skip=True, select=False)
    return original, retry["deck"], retry["deck_read"], hud


def test_short_retry_preserves_two_confirmed_upgrades_only():
    prior, tracked, report, hud = recordings()
    original = deepcopy(report)
    edits = pile_scan.retry_upgrades(prior, tracked, report, hud)
    assert set(edits.values()) == {"ステージングの基本+", "成功への道筋+"}
    corrected = [edits.get(i, name) for i, name in enumerate(tracked)]
    assert Counter(map(resolve.card_key, corrected)) == Counter(map(resolve.card_key, prior["deck"]))
    assert corrected.count("楽観的+") == 2 and corrected.count("楽観的") == 1
    assert report == original and not report["complete"] and report["observed_count"] == 25
    assert pile_scan.permanent_inventory(corrected, report, tracked)[0] is None


def test_unseen_upgrade_never_carries_to_a_new_attempt():
    prior, tracked, report, hud = recordings()
    hand = report["zones"]["手札"]
    hand.remove("成功への道筋+")
    report["observed"]["手札"] -= 1
    report["observed_count"] -= 1
    edits = pile_scan.retry_upgrades(prior, tracked, report, hud)
    assert list(edits.values()) == ["ステージングの基本+"]


@pytest.mark.parametrize("change", ["no_tab", "wrong_base", "current_plus_only", "missing_trace", "after_draw",
                                    "contradiction", "missing_count", "generated", "other_stage", "prior_partial"])
def test_no_correction_on_contradictory_readings(change):
    prior, tracked, report, hud = recordings()
    if change == "no_tab":
        report["tab_count"] = None
    elif change == "wrong_base":
        tracked[0] = "眠気"
    elif change == "current_plus_only":
        report["zones"]["手札"][0] = "ひと呼吸+"
    elif change == "missing_trace":
        prior = {}
    elif change == "after_draw":
        hud["turns_left"] -= 1
    elif change == "contradiction":
        report["zones"]["手札"][0] = "成功への道筋"
    elif change == "missing_count":
        report["observed_count"] -= 1
    elif change == "generated":
        report["zones"]["手札"].append("眠気")
    elif change == "other_stage":
        prior["stage_key"] = "produce-midterm"
    elif change == "prior_partial":
        prior["deck_read"]["complete"] = False
    assert not pile_scan.retry_upgrades(prior, tracked, report, hud)
