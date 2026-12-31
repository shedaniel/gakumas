"""Resolve setup gestures against this scene's controls and formation layout."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from gk.agent import slot20
from gk.agent.scene import El, View, norm

Point = tuple[float, float]


@dataclass(frozen=True)
class SetupTarget:
    el: El
    point: Point
    drag_to: Point | None
    anchors: tuple[str, ...]

    def plan(self, reason: str) -> dict[str, Any]:
        tap = {"label": self.el.text, "point": list(self.point), "reason": reason, "anchors": list(self.anchors)}
        if self.drag_to is not None:
            tap["drag_to"] = list(self.drag_to)
        return tap


def next_control(view: View) -> El | None:
    """Keep the state of a detected Next, even when disabled. Never infer it from empty space."""
    candidates = [e for e in view.all("button") if norm(e.text) in ("次へ", "→次へ", "次")]
    if view.dialog or len(candidates) != 1:
        return None
    button = candidates[0]
    if norm(button.text) == "次":
        # Dropped へ (Run 30). Require the actual button between both footer controls.
        for label, left in (("育成情報", True), ("編成詳細", False)):
            hits = [e for e in view.elements if e.kind in ("button", "text") and label in norm(e.text)]
            if len(hits) != 1 or not button.y0 <= hits[0].cy <= button.y1:
                return None
            if not (hits[0].x1 <= button.x0 if left else button.x1 <= hits[0].x0):
                return None
    return button


_SCENARIO_ICONS = {
    "switch_scenario": {"<", "‹", "◀", "←", "前のシナリオ", "前のシナリオ(<)"},
    "toggle_legend_mode": {"⇄", "⇆", "初レジェンド切替", "レジェンド切替"},
}


def _scenario_icon(frame: np.ndarray, kind: str) -> El | None:
    """Match white strokes at component scale across the full frame, without a search window."""
    if frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
        return None
    mask = cv2.inRange(frame, (190, 190, 190), (255, 255, 255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    height, width = mask.shape
    arrow = kind == "switch_scenario"
    # Unit-square templates for a left chevron and the upper half of the ⇄ glyph.
    y, x = (np.indices((32, 32)) + .5) / 32
    if arrow:
        template = np.abs(x - (.13 + .84 * np.abs(2 * y - 1))) < .17
    else:
        template = (y > .72) | (np.abs(x - (.55 + .48 * y)) < .11)

    def matches(component: np.ndarray) -> bool:
        actual = cv2.resize(component.astype(np.float32), template.shape, interpolation=cv2.INTER_LINEAR) > .5
        return np.count_nonzero(actual & template) > (.68 if arrow else .60) * np.count_nonzero(actual | template)

    aspect_min, aspect_max = (.62, .9) if arrow else (1.8, 2.8)
    hits, tops, bottoms = [], [], []
    for i, (x0, y0, w, h, area) in enumerate(stats[1:].tolist(), 1):
        if w < (.025 if arrow else .015) * width or not .2 < area / (w * h) < .65:
            continue
        if not (aspect_min < w / h < aspect_max):
            continue
        component = labels[y0:y0 + h, x0:x0 + w] == i
        if matches(component):
            (hits if arrow else tops).append((x0, y0, w, h))
        if not arrow and matches(component[::-1, ::-1]):
            bottoms.append((x0, y0, w, h))
    for x0, y0, w, h in tops:
        for bx, by, bw, bh in bottoms:
            if (abs(bx - x0) < .1 * w and abs(bw - w) < .15 * w and abs(bh - h) < .25 * h
                    and h < by - y0 < 1.65 * h):
                hits.append((x0, y0, w, by + bh - y0))
    if len(hits) != 1:
        return None
    x0, y0, w, h = hits[0]
    return El("icon", (x0 / width, y0 / height, w / width, h / height), "<" if arrow else "⇄")


def _formation_target(view: View, kind: str, memory: bool | None) -> SetupTarget | None:
    # The classifier may still know the step when the short header drops out.
    steps = {cue.startswith("メモリー") for e in view.elements for cue in slot20.SETUP_PRESET_CUES
             if e.kind in ("button", "text") and cue in norm(e.text)}
    if memory is not None:
        steps.add(memory)
    if len(steps) != 1:
        return None
    memory = steps.pop()
    grid = slot20.view_slot_grid(view, memory)
    if not grid:
        return None
    anchors = tuple(e.text for e in grid.anchors)
    cols = len(grid.cells) // 2
    if kind == "rental_slot" and not memory:
        start, end, label = len(grid.cells) - 1, None, "レンタル枠"
    elif kind in ("next_setup_preset", "prev_setup_preset"):
        prev = kind == "prev_setup_preset"
        start = 0 if prev else cols - 1
        end = grid.centre(cols - 1 - start)
        label = "‹ 前の編成" if prev else "次の編成 ›"
    else:
        return None
    # Prefer a named card detected in the cell. When only the headers are read,
    # the layout detector supplies the full cell bounds to both guards.
    cell = El.from_xyxy("tile", *grid.cells[start], text=label)
    tiles = [e for e in view.all("tile") if e.text and cell.x0 <= e.cx <= cell.x1 and cell.y0 <= e.cy <= cell.y1]
    if len(tiles) > 1:
        return None
    if tiles:
        el = tiles[0]
        anchors += (el.text,)
        # Stay on the same row even when only one side has a detected tile.
        if end is not None:
            end = (end[0], el.cy)
        return SetupTarget(el, el.centre, end, anchors)
    return SetupTarget(cell, grid.centre(start), end, anchors)


def setup_target(view: View, frame: np.ndarray | None, kind: str, *, memory: bool | None = None) -> SetupTarget | None:
    """Resolve one enabled target. OCR ambiguity always vetoes visual recovery."""
    if view.dialog:
        return None
    target = None
    if kind == "setup_next":
        el = next_control(view)
    elif kind in _SCENARIO_ICONS:
        hits = [e for e in view.elements if e.kind in ("button", "icon") and norm(e.text) in _SCENARIO_ICONS[kind]]
        if len(hits) > 1:
            return None
        el = hits[0] if hits else None
        if el is None and frame is not None:
            el = _scenario_icon(frame, kind)
    else:
        target = _formation_target(view, kind, memory)
        el = target.el if target else None
    if (el is None or not el.text or el.state in ("dim", "disabled")
            or not (0 <= el.x0 < el.x1 <= 1 and 0 <= el.y0 < el.y1 <= 1)):
        return None
    if target is None:
        anchors = (el.text, "育成情報", "編成詳細") if norm(el.text) == "次" else (el.text,)
        return SetupTarget(el, el.centre, None, anchors)
    if target.drag_to and not all(0 < c < 1 for c in target.drag_to):
        return None
    return target
