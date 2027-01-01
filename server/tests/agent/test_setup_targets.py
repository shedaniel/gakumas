"""Offline setup target and guard binding regressions."""
import ast
import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import cv2
import numpy as np
import pytest

from gk.agent import produce, slot20
from gk.agent.produce_guard import GuardBlocked, ProduceGuard
from gk.agent.scene import El, View
from gk.agent.setup_targets import setup_target


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("GK_DATA", str(tmp_path))


def archived(name):
    path = Path(__file__).parent / "fixtures" / "setup" / f"{name}.json"
    return View.parse(json.loads(path.read_text()))


def shifted(view):
    return View([replace(e, box=(.12 + .76 * e.x0, .07 + .8 * e.y0, .76 * e.w, .8 * e.h))
                 for e in view.elements], view.ts, (1200, 2100))


@pytest.mark.parametrize("name,memory", [("step2-support-20", False), ("step3-memory-20-empty", True)])
def test_swipes_follow_archived_cells(name, memory):
    view = archived(name)
    for scene in (view, shifted(view)):
        grid = slot20.view_slot_grid(scene, memory)
        left, right = grid.centre(0), grid.centre(1 if memory else 2)
        for action, start, end in (("next_setup_preset", right, left), ("prev_setup_preset", left, right)):
            hit = setup_target(scene, None, action)
            assert (hit.point, hit.drag_to) == (start, end)
            assert hit.el.x0 < start[0] < hit.el.x1 and hit.el.y0 < start[1] < hit.el.y1
            assert hit.anchors == tuple(e.text for e in grid.anchors)
            rec = {"action": action, "step": "step3_memory" if memory else "step2_support"}
            tap = hit.plan("change preset")
            assert produce._bound_setup_target(scene, rec, tap) == hit.el
            assert produce._bound_setup_target(scene, rec, dict(tap, drag_to=list(start))) is None
        for anchor in grid.anchors:
            for change in ([e for e in scene.elements if e is not anchor], [*scene.elements, anchor]):
                altered = replace(scene, elements=change)
                assert setup_target(altered, None, "next_setup_preset", memory=memory) is None
                assert setup_target(altered, None, "rental_slot") is None


def test_real_tile_is_bound_and_conflicting_tile_vetoes_swipe():
    view = archived("step2-support-20")
    grid = slot20.view_slot_grid(view, False)
    tile = El.from_xyxy("tile", *grid.cells[2], text="カード")
    view.elements.append(tile)
    hit = setup_target(view, None, "next_setup_preset")
    assert hit.el is tile
    assert produce._bound_setup_target(view, {"action": "next_setup_preset"}, hit.plan("swipe")) is tile
    view.elements.append(replace(tile, text="別のカード"))
    assert setup_target(view, None, "next_setup_preset") is None


def test_missing_grid_plans_no_swipe_and_spends_no_attempt():
    view = archived("step2-support-20")
    view.elements = [e for e in view.elements if e.text != "リセット"]
    state = produce.ProduceState(run_id="offline", target_preset=1)
    report = produce.scout_scene(view, state)
    assert report["recommendation"]["reason"] == "preset_grid_not_found"
    assert report["planned_tap"] is None and not state.setup_preset_cycles


def test_empty_memory_without_grid_cannot_fall_through_to_next():
    scene = archived("step3-memory-20-empty")
    scene.elements.remove(scene.find("おまかせ"))
    state = produce.ProduceState(run_id="offline", target_preset=None)
    report = produce.scout_scene(scene, state)
    assert report["planned_tap"] is None
    assert report["recommendation"]["reason"] == "preset_grid_not_found"


def test_next_requires_a_unique_detected_enabled_button():
    for scene in (archived("step3-memory-20-empty"), shifted(archived("step3-memory-20-empty"))):
        button = scene.find("次へ")
        hit = setup_target(scene, None, "setup_next")
        assert hit.el is button and hit.point == button.centre
        assert produce._bound_setup_target(scene, {"action": "setup_next"}, hit.plan("advance")) is button
        scene.elements.remove(button)
        assert setup_target(scene, None, "setup_next") is None  # both footer neighbours remain
        for bad in ([button, button], [replace(button, kind="text")], [replace(button, state="dim")],
                    [replace(button, state="disabled")], [button, replace(button, kind="dialog")]):
            assert setup_target(replace(scene, elements=scene.elements + bad), None, "setup_next") is None


@pytest.fixture
def after_rental(tmp_path):
    scene = archived("step2-support-20")
    scene.elements = [replace(e, text="レンタル", kind="text") if "レンタルのみ" in e.text else e
                      for e in scene.elements]
    # Confirmation clears the picker's transient setup_rental_picked flag before loading.
    state = produce.ProduceState(run_id="offline", dry_run=False,
                                 slot20_done={"step2_support": True}, setup_rental_verified=True)
    state.run_data_dir = tmp_path
    state.history = [
        {"screen": "setup_wizard", "recommendation": {"action": "confirm_rental", "step": "rental_picker"},
         "planned_tap": {"label": "決定"}, "dry_run": False},
        {"screen": "unknown", "wait_kind": "loading/transition"},
    ]
    return scene, state


def test_post_rental_dim_next_waits_then_binds_bright_button(after_rental):
    scene, state = after_rental
    run = SimpleNamespace(frame=AsyncMock(), service=SimpleNamespace(reader=object()))
    wait = asyncio.run(produce._scout_live_scene(run, scene, state, 0, ProduceGuard()))
    run.frame.assert_not_awaited()
    assert wait["recommendation"]["action"] == "wait_setup_transition"
    assert wait["planned_tap"] is None
    state.history.append(wait)
    button = scene.find("次へ")
    bright = replace(button, state="primary")
    fresh = replace(scene, ts=scene.ts + 1, elements=[bright if e is button else e for e in scene.elements])
    report = produce.scout_scene(fresh, state)
    assert report["recommendation"]["action"] == "setup_next"
    assert produce._bound_setup_target(fresh, report["recommendation"], report["planned_tap"]) is bright


@pytest.mark.parametrize("missing", [False, True])
def test_post_rental_next_stays_disabled(after_rental, missing):
    scene, state = after_rental
    if missing:
        scene.elements.remove(scene.find("次へ"))
    for _ in range(produce.NO_PLANNED_TAP_MAX_STREAK):
        wait = produce.scout_scene(scene, state)
        assert wait["recommendation"]["action"] == "wait_setup_transition"
        assert wait["planned_tap"] is None
        state.history.append(wait)
    stop = produce.scout_scene(scene, state)
    assert stop["recommendation"]["action"] == "stop_no_matching_preset"
    assert stop["recommendation"]["reason"] == "next_disabled"
    assert stop["planned_tap"] is None


@pytest.mark.parametrize("restored,verified", [(False, True), (True, True), (False, False)])
def test_post_rental_missing_next_needs_visual_proof(after_rental, monkeypatch, restored, verified):
    scene, state = after_rental
    if restored:
        state.history.clear()
    if not verified:
        state.setup_rental_verified = False
        state.setup_rental_target = {}
        state.setup_rental_reopen_attempts = produce.RENTAL_PICKER_MAX_REOPENS
    button = scene.find("次へ")
    scene.elements.remove(button)  # Both incident scenes omitted the orange button entirely.
    bright = replace(button, state="primary")
    pill = AsyncMock(side_effect=[None, bright])
    monkeypatch.setattr(produce, "_next_pill", pill)
    run = SimpleNamespace(frame=AsyncMock(), service=SimpleNamespace(reader=object()))
    guard = ProduceGuard()
    wait = asyncio.run(produce._scout_live_scene(run, scene, state, 0, guard))
    assert wait["recommendation"]["action"] == ("stop_no_matching_preset" if restored else "wait_setup_transition")
    assert wait["planned_tap"] is None
    if not restored:
        state.history.append(wait)
    report = asyncio.run(produce._scout_live_scene(run, scene, state, 0, guard))
    if not verified:
        assert report["recommendation"]["action"] == "stop_rental_unverified"
        assert report["planned_tap"] is None
        return
    assert report["recommendation"]["action"] == "setup_next"
    assert produce._bound_setup_target(scene, report["recommendation"], report["planned_tap"]) is bright


def test_rental_pick_without_confirmation_cannot_defer_preset_stop(after_rental):
    scene, state = after_rental
    state.setup_rental_picked = True
    state.history[0]["recommendation"]["action"] = "select_rental_card"
    report = produce.scout_scene(scene, state)
    assert report["recommendation"]["action"] == "stop_no_matching_preset"
    assert report["planned_tap"] is None


@pytest.mark.parametrize("kind,glyph", [("switch_scenario", "<"), ("toggle_legend_mode", "⇄")])
def test_explicit_scenario_icon_identity_and_ambiguity(kind, glyph):
    icon = El("icon", (.09, .41, .05, .05), glyph)
    for view in (View([icon], 0), shifted(View([icon], 0))):
        hit = setup_target(view, None, kind)
        assert hit.el is view.elements[0] and hit.point == hit.el.centre
        view.elements.append(replace(icon, box=(.19, .36, .06, .06)))
        assert setup_target(view, None, kind) is None
    assert setup_target(View([], 0), None, kind) is None


@pytest.mark.parametrize("action", ["switch_scenario", "toggle_legend_mode"])
@pytest.mark.parametrize("scale,dx,dy", [(1, 0, 0), (2, 37, 55)])
def test_visual_scenario_controls(action, scale, dx, dy):
    # Reproduce the white strokes on the archived carousel and RPM lobby.
    arrow = action == "switch_scenario"
    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    if arrow:
        cv2.polylines(frame, [np.array([(36, 429), (14, 445), (36, 461)])], False, (255, 255, 255), 5)
        centre = (25, 445)
    else:
        for i, line in enumerate(("        ##      ", "        ###     ", "         ###    ",
                                  "          ####  ", "            ### ", "################", "################")):
            for j, ch in enumerate(line):
                if ch == "#":
                    frame[588+i, 57+j] = frame[603-i, 72-j] = 255
        centre = (65, 596)
    image = cv2.copyMakeBorder(cv2.resize(frame, None, fx=scale, fy=scale), dy, 0, dx, 0, cv2.BORDER_CONSTANT)
    view = View([El("text", (.25, .32, .4, .04), "H.I.F" if arrow else "定期公演『初』"),
                 El("button", (.14, .68, .28, .08), "20 選抜試験" if arrow else "レギュラー REGULAR"),
                 El("button", (.55, .68, .28, .08), "20 本戦" if arrow else "マスター MASTER")], 1)
    target = setup_target(view, image, action)
    assert target is not None
    h, w = image.shape[:2]
    assert (target.point[0]*w, target.point[1]*h) == pytest.approx(
        (centre[0]*scale+dx, centre[1]*scale+dy), abs=scale*2)
    assert setup_target(view, np.zeros_like(image), action) is None
    assert setup_target(view, np.hstack([image, image]), action) is None
    run = SimpleNamespace(frame=AsyncMock(return_value=image))
    report = asyncio.run(produce._scout_live_scene(run, view, produce.ProduceState(run_id="replay"), 0, ProduceGuard()))
    assert report["recommendation"]["action"] == action
    assert report["planned_tap"]["point"] == list(target.point)
    bound = produce._bound_setup_target(view, report["recommendation"], report["planned_tap"])
    assert bound is view.elements[-1] and bound == target.el


def test_no_fixed_setup_coordinates():
    tree = ast.parse(Path(produce.__file__).read_text())
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not names & {"SETUP_NEXT_POINT", "SCENARIO_PREV_ARROW_POINT", "LEGEND_TOGGLE_POINT"}
    assert not any(name.startswith(("SETUP_PRESET_", "STEP2_", "STEP3_")) for name in names)


@pytest.mark.parametrize("mode", ["shadow", "enforce"])
def test_dispatch_passes_detected_tile_to_both_guards(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("GK_ACCOUNT_GUARD", mode)
    view = archived("step3-memory-5")
    grid = slot20.view_slot_grid(view, True)
    tile = view.find("存在感", ("tile",))
    run = SimpleNamespace(
        args={"max_steps": "1", "dry_run": "0", "target_preset": "20"},
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        scene=AsyncMock(return_value=view), step=AsyncMock(), drag=AsyncMock(), tap=AsyncMock(),
    )
    seen = []
    check = produce.account_guard.check

    def audit(scene, el, point, drag_to, capability, lease, *args):
        seen.append((el, point, drag_to))
        assert any(item is el for item in scene.elements)
        assert capability == {"kind": "navigate_setup"} and lease == "setup"
        return check(scene, el, point, drag_to, capability, lease, *args)

    monkeypatch.setattr(produce.account_guard, "check", audit)
    if mode == "enforce":
        # The Rust policy currently reserves preset tiles for EditPreset20.
        # Keep the tile identity and veto. A missing gate must also stop input.
        with pytest.raises(GuardBlocked) as exc:
            asyncio.run(produce.produce_play(run))
        assert exc.value.category in {"capability", "unavailable"}
        run.drag.assert_not_awaited()
    else:
        asyncio.run(produce.produce_play(run))
        run.drag.assert_awaited_once()
    assert len(seen) == 1 and seen[0][0] is tile
    assert seen[0][1] == tile.centre
    assert seen[0][2] == pytest.approx((grid.centre(1)[0], tile.cy))
    run.tap.assert_not_awaited()
