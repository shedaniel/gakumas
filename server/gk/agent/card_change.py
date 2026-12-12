"""Match change previews and observed receipts without deleting a card speculatively."""
from __future__ import annotations

import re

from gk.agent import slot20
from gk.agent.scene import norm
from gk.exam import produce_pick, resolve, rulelang

MODALS = ("スキルカードチェンジ確認", "チェンジ確認")


def remember(state, view, rec):
    """Only called after a guarded input. Never persist authority to submit a replacement."""
    name = rec.get("change")
    state.pending_change = None
    if name:
        phase = "receipt" if rec.get("action") == "confirm_change" else "preview"
        state.pending_change = (resolve.card_key(name), phase, view.ts, tuple(state.deck))


def _source(state, view, phase):
    pending = state.pending_change
    if not pending or pending[1] != phase or not 0 < view.ts-pending[2] <= 60 or tuple(state.deck) != pending[3]:
        return None
    old = pending[0]
    if state._deck_index(old) is None or old not in rulelang.card_db():
        return None
    if any(resolve.card_key(k).removesuffix("+") == old.removesuffix("+") for k in state.custom_cards):
        return None
    return old


def confirmation(state, view, report):
    """Accept a canonical preview of the just-tapped tile, or its own continuation modal."""
    rec = report.get("recommendation") or {}
    modal = rec.get("modal") in MODALS
    if not modal and rec.get("action") != "confirm_change":
        return True
    old = _source(state, view, "receipt" if modal else "preview")
    tap = report.get("planned_tap") or {}
    buttons = [e for e in view.all("button") if e.state == "primary" and e.text == tap.get("label")
               and list(e.centre) == tap.get("point")]
    if not old or len(buttons) != 1:
        return False
    titles = {name for e in view.elements if e.kind == "text"
              and (name := resolve.rules_canonical("card", e.text))}
    if modal:
        return (view.dialog is not None and norm(view.dialog.text) in MODALS
                and norm(buttons[0].text) in ("決定", "チェンジ", "はい", "OK")
                and not titles - {old} and any("スキルカードをチェンジしますか" in norm(e.text) for e in view.elements))
    selected = report["parsed"].get("selected_name")
    return (not view.dialog and selected and old == resolve.card_key(selected)
            and old in titles and norm(buttons[0].text) in ("チェンジ", "チェンジする"))


def receipt(state, view):
    """An observed replacement is one for one. Preserve duplicate multiplicity and exact upgrades."""
    old = _source(state, view, "receipt")
    if not old or view.dialog:
        return None
    replacement = set()
    lines = []
    for e in view.elements:
        if e.kind not in ("text", "button"):
            continue
        text = norm(e.text)
        m = re.fullmatch(r"(.*?)にチェンジ(?:しました|した)?[!。]?", text)
        if not m:
            continue
        lines.append(e)
        prefix = m[1]
        for particle in ("が", "を"):
            if prefix.startswith(old + particle):
                prefix = prefix[len(old + particle):]
        if prefix:
            name = resolve.rules_canonical("card", prefix.strip("「」"))
            if not name:
                return None
            replacement.add(name)
    if len(lines) != 1 or lines[0].state in ("dim", "disabled"):
        return None
    for e in view.elements:
        if e.kind in ("text", "button") and (name := resolve.rules_canonical("card", e.text)) and name != old:
            replacement.add(name)
    if len(replacement) != 1:
        return None
    new = replacement.pop()
    db = rulelang.card_db()
    if (new == old or new not in db or not slot20.plan_allows(state.plan, db[new].get("plan"))
            or any(e.state == "primary" and e != lines[0] and resolve.card_key(e.text) != new
                   for e in view.all("button"))):
        return None
    i = state._deck_index(old)
    other = state.deck[:i]+state.deck[i+1:]
    if len(produce_pick._add_card_to_deck(other, new, db)) != len(state.deck):
        return None
    state.deck[i] = new
    state.pending_change = None
    return lines[0], {"action": "dismiss_popup", "cues": ["にチェンジ"], "outgoing": old,
                      "replacement": new, "deck_count": len(state.deck)}
