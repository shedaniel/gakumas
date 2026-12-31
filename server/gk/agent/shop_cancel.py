"""Cancellation-only recovery of an interrupted, tracked P-point deletion."""
from __future__ import annotations

import re

from gk.agent.scene import norm
from gk.exam import resolve

_CANCEL_RE = re.compile(r"^[×Xx✕✖]?[:：・]?キャンセル$")


def payment(view, state):
    from gk.agent import produce as p

    events = state.prior_history
    if len(events) < 4 or not state.campaign_origin:
        return None
    shop, choose, preview, stop = events[-4:]
    if not all(e.get("week") == state.week for e in events[-4:]):
        return None
    best = (shop.get("recommendation") or {}).get("best") or {}
    card = (choose.get("recommendation") or {}).get("delete")
    last = preview.get("recommendation") or {}
    if (shop.get("screen") != "consult" or best.get("kind") != "delete" or not card
            or last.get("action") != "confirm_delete" or last.get("delete") != card
            or (stop.get("recommendation") or {}).get("action") != "stop_unverified_delete"
            or card not in state.deck or not all(e.get("planned_tap") for e in (shop, choose, preview))
            or not best.get("price")):
        return None
    labels = [norm(e.text) for e in view.elements]
    if (p.inspect_produce_screen(view).danger.dangerous
            or "Pポイントを使用してスキルカードを削除しますか?" not in labels
            or str(state.p_points) not in labels or str(state.p_points - best["price"]) not in labels
            or "→" not in labels or not any(resolve.card_key(t.text) == resolve.card_key(card)
                                             for t in view.all("tile"))):
        return None
    return cancel_button(view)


def cancel_button(view):
    controls = [e for e in view.all("button") if _CANCEL_RE.fullmatch(norm(e.text))
                and e.state == "secondary"]
    return controls[0] if len(controls) == 1 else None


async def recover(r, guard, first, state):
    from gk.agent import produce as p

    if not payment(first, state):
        raise ValueError("missing matching shop payment")
    second = await r.scene(lambda v: v.ts > first.ts, "matching deletion prompt")
    cancel = payment(second, state)
    if not cancel or guard.classify(second).dangerous:
        raise ValueError("shop payment changed")
    if state.dry_run:
        return first
    await p.guarded_tap(r, guard, second, cancel, "cancel unverified P-point removal", allow_cancel=True,
                        capability={"kind": "cancel"}, lease="in_produce")
    picker = await r.scene(lambda v: v.ts > second.ts and p.inspect_produce_screen(v).kind == "delete_pick"
        and not any("スキルカードを削除しますか" in norm(e.text) for e in v.elements)
        and cancel_button(v) and v.all("tile"), "returned deletion picker")
    if picker.dialog or guard.classify(picker).dangerous:
        raise ValueError("unexpected screen after cancellation")
    await p.guarded_tap(r, guard, picker, cancel_button(picker), "cancel unverified picker", allow_cancel=True,
                        capability={"kind": "cancel"}, lease="in_produce")
    shop = await r.scene(lambda v: v.ts > picker.ts and p.inspect_produce_screen(v).kind == "consult"
        and not v.dialog and p.parse_consult_screen(v).p_points == state.p_points, "unchanged shop balance")
    state.consult_skip_actions.add("delete")
    for event in reversed(state.prior_history):
        if event.get("week") != state.week:
            break
        best = (event.get("recommendation") or {}).get("best") or {}
        if best.get("kind") == "confirm_exchange":
            state.mark_consult_slot_bought(best.get("slot"))
    return shop
