from __future__ import annotations

from .base import HandlerContext


class EventChoiceHandler:
    screen = "event_choice"

    def plan(self, view, info, state, result: dict, ctx: HandlerContext) -> dict:
        from gk.agent import produce as p

        ev = p.parse_event_screen(view)
        result["parsed"] = ev.to_dict()
        if ev.choices:
            p._review_event(view, ev, state, result, deals=ctx.deals)
        elif ev.skip_el is not None:
            result["recommendation"] = {"action": "skip"}
            result["planned_tap"] = {"label": ev.skip_el.text, "point": list(ev.skip_el.centre), "reason": "skip dialogue"}
        elif ev.fast_forward_el is not None:
            result["recommendation"] = {"action": "fast_forward"}
            result["planned_tap"] = {"label": ev.fast_forward_el.text, "point": list(ev.fast_forward_el.centre), "reason": "fast-forward dialogue"}
        elif ev.advance_el is not None:
            result["recommendation"] = {"action": "advance"}
            result["planned_tap"] = {"label": ev.advance_el.text, "point": list(ev.advance_el.centre), "reason": "advance event"}
        else:
            bottom_ctrl = next(
                (
                    e for e in view.elements
                    if e.centre[1] >= 0.88
                    and any(tok in p._clean(e.text).upper() for tok in ("AUTO", "オート", "ログ"))
                ),
                None,
            )
            if bottom_ctrl is not None:
                result["recommendation"] = {"action": "skip"}
                result["planned_tap"] = {
                    "label": "SKIP",
                    "point": [0.30, round(bottom_ctrl.centre[1], 4)],
                    "reason": "skip dialogue (bottom bar fallback)",
                }
        return result
