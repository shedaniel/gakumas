"""Offline W17 audit. Read saved files only. Never drive a client."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

from gk.agent import final_visit, produce  # noqa: E402
from gk.agent.scene import El, View  # noqa: E402
from gk.exam import _rust  # noqa: E402


def main():
    root = Path(os.environ.get("GK_DATA", ROOT / "data")) / "produce"
    run = json.loads(next((root / "runs").glob("20261212-092213-*Agitato*.json")).read_text())
    rows = {e["step"]: e for e in run["history"]}
    actions = [rows[i]["recommendation"]["action"] for i in (107, 109)]
    assert [a["kind"] for a in actions] == ["consult", "consult"]
    assert [a["label"] for a in actions] == ["特别指導", "相談"]
    assert rows[108]["planned_tap"]["label"] == "SELECT"
    assert "まだカスタマイズ可能" in run["guard_audit"][72]["screen_summary"]
    # These are two recorded boxes from separate frames. No frame image survives.
    hud = El("text", (.03, .04, .2, .04), "最終まで 1週")
    boxes = [El("button", tuple(a["box"]), a["label"]) for a in actions]
    for order in [boxes, boxes[::-1]]:
        report = produce.scout_scene(View([hud, *order], 1.0))
        assert report["screen"] == "week_schedule" and report["planned_tap"] is None
        if hasattr(_rust.load(), "produce_final_visit"):
            assert {o["kind"] for o in report["parsed"]["options"]} == final_visit.VENUES
        print("Missing HUD", [o["kind"] for o in report["parsed"]["options"]], report["recommendation"])
    if not hasattr(_rust.load(), "produce_final_visit"):
        print("Old extension safely withheld both taps. Rebuild for forecasts.")
        return

    stage = json.loads((root / "reviews/20261212-175135.stage.json").read_text())
    assert stage["deck"] == run["deck"] and len(stage["deck"]) == 17
    # Sensitivity controls only. The later inventory is not a W17 observation.
    st = produce.ProduceState.from_dict(run)
    st.stamina, st.max_stamina = rows[107]["stamina"], rows[107]["max_stamina"]
    st.stats = rows[107]["stats"]
    st.drinks = [d.replace("アイスコーヒ一", "アイスコーヒー") for d in stage["drinks"]]
    base = list(st.deck)
    assert _rust.resolve_policy_model(None, all_plans=True) is not None
    for name, points, deck, count, expected in [
        ("partial inventory", rows[107]["p_points"], base, 0, None),
        ("training only affordable", 80, base, 0, "special_guidance"),
        ("no upgraded cards", 100, [c.rstrip("+") for c in base], 0, "consult"),
        ("prior service use", 100, [c.rstrip("+") for c in base], 1, None),
        ("no budget", 0, base, 0, None),
    ]:
        st.p_points, st.deck = points, deck
        st.consult_upgrade_count = st.consult_delete_count = count
        before = st.to_dict()
        start = time.monotonic()
        result = final_visit.forecast(st, True, 16)
        assert before == st.to_dict()
        assert all(0 <= r["spent"] <= points and "buy_" not in r["receipt"] for r in result["ranked"])
        if expected or name in ("prior service use", "no budget"):
            assert result["winner"] == expected, result
        print(name, round(time.monotonic() - start, 3), "seconds", json.dumps(result, ensure_ascii=False))
        if name == "partial inventory":
            repeat = final_visit.forecast(st, True, 16, seed=12190000)
            print("fresh purchase and final deals", json.dumps(repeat, ensure_ascii=False))


if __name__ == "__main__":
    main()
