from __future__ import annotations

from .base import HandlerContext


class EventChoiceHandler:
    screen = "event_choice"

    def plan(self, view, info, state, result: dict, ctx: HandlerContext) -> dict:
        from gk.agent import produce as p

        ev = p.parse_event_screen(view)
        result["parsed"] = ev.to_dict()
        if ev.choices:
            previous = state.history[-1] if state.history else {}
            prior = previous.get("recommendation") or {}
            if (previous.get("screen") == self.screen and prior.get("degraded")
                    and prior.get("action") == "preview_choice"):
                # Complete only the same verified preview. No second default.
                from gk.agent.recovery import enabled

                if enabled(state):
                    p._review_event(view, ev, state, result, safe_default=True)
                rec = result.get("recommendation") or {}
                if rec.get("action") != "confirm_choice" or rec.get("choice_index") != prior.get("choice_index"):
                    result.update(planned_tap=None, recommendation=dict(
                        action="stop_unverified_event", reason="degraded event preview not verified"))
            else:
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
        return result

    async def reread(self, r, view, state, why):
        from gk.agent import produce as p

        updated, _ = await p._reread_event_tooltip(r, view, scale=3)
        return updated or view

    def fallback(self, rung, view, info, state, why):
        from gk.agent import produce as p
        from gk.agent.recovery import Rung
        from .base import empty_report

        event = p.parse_event_screen(view)
        if not event.choices:
            return None
        if rung == Rung.TRACKED:
            # Only bridge intervening no-input waits. Rust checks week, plan,
            # preview, labels, enabled mask and selected index again.
            while state.history:
                last = state.history[-1]
                if last.get("screen") != self.screen or last.get("week") != state.week:
                    return None
                if (last.get("recommendation") or {}).get("review"):
                    return True
                if last.get("planned_tap"):
                    return None
                state.history.pop()
            return None
        if rung == Rung.SAFE_DEFAULT:
            result = empty_report(info)
            result["parsed"] = event.to_dict()
            p._review_event(view, event, state, result, safe_default=True)
            return result
        return None
