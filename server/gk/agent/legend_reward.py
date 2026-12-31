"""Ground a post-midterm Legend reward in visible card tiles and its confirmation."""
from __future__ import annotations

from gk.agent import produce_guard
from gk.agent.scene import norm
from gk.exam import produce_pick, resolve, rulelang

MODAL = "レジェンドスキルカード獲得確認"
MAX_CONFIRM_RETRIES = 3


def _legend(text):
    name = resolve.rules_canonical("card", text)
    return name if name and (rulelang.card_db().get(name) or {}).get("rarity", "").lower() == "legend" else None


def _plan(report, rec, el=None):
    report["recommendation"] = rec
    report["planned_tap"] = None
    if el is not None:
        report["planned_tap"] = {"label": el.text, "point": list(el.centre),
                                 "reason": f"{rec['action']} verified Legend card {rec['pick']}"}
    return report


def _wait(report, reason):
    return _plan(report, {"action": "wait_legend", "reason": reason})


def _is_transparent_wait(row):
    if row.get("planned_tap"):
        return False
    if row.get("screen") == "unknown":
        return True
    return (row.get("recommendation") or {}).get("action") == "wait_legend"


def _last(state):
    for row in reversed(state.prior_history + state.history):
        if row.get("dry_run") or row.get("week") not in (None, state.week):
            return {}
        if row.get("planned_tap"):
            return row.get("recommendation") or {}
        if _is_transparent_wait(row):
            continue
        return {}
    return {}


def card_grid(view, state, cp, report, deals):
    if not state.midterm_result or state.week != state.midterm_week:
        return None
    controls = [e for e in view.all("button") if norm(e.text) in ("獲得", "獲得する", "SELECT獲得")]
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if not (any("SELECT" in norm(e.text) for e in view.elements) or any(_legend(e.text) for e in tiles)):
        return None
    if view.dialog or not controls:
        return _wait(report, "missing Legend acquisition control")
    confirm = max(controls, key=lambda e: e.centre[1])
    if confirm.text != getattr(cp.confirm_el, "text", None) or any(e.centre[1] >= confirm.centre[1] for e in tiles):
        return _wait(report, "ambiguous Legend controls")
    intent = _last(state)
    if confirm.state == "primary" or (confirm.state == "secondary" and cp.selected_name):
        selected = _legend(cp.selected_name or "")
        titles = {_legend(e.text) for e in view.elements if e.kind in ("icon", "text", "button")}
        if (not selected or selected not in titles or intent.get("action") != "select_card"
                or intent.get("pick") != selected or not intent.get("legend")):
            return _wait(report, "preview does not match calculated Legend card")
        return _plan(report, {"action": "confirm_card", "legend": True, "pick": selected}, confirm)
    if confirm.state != "dim" or not tiles or any(e.state in ("dim", "disabled") for e in tiles):
        return _wait(report, "await unselected Legend grid")
    choices = {_legend(e.text): e for e in tiles}
    if None in choices or len(choices) != len(tiles):
        return _wait(report, "unknown or duplicate Legend tile")
    if state.terminal_version:
        from gk.agent import terminal
        try:
            with terminal.effort_floor("balanced"):
                rows, report["parsed"]["terminal"] = terminal.rewards(state, sorted(choices), deals, "card", False)
        except (RuntimeError, ValueError, TypeError, KeyError, AttributeError, ImportError, OSError) as exc:
            return _wait(report, str(exc))
    else:
        rows = produce_pick.rank_card_picks(state.to_state_cfg(), list(choices), allow_skip=False, deals=deals)
    audit = report["parsed"].get("terminal") or {}
    if audit.get("farm_rule"):
        best = audit["choices"][audit["best_index"]]["name"]
        return _plan(report, {"action": "select_card", "legend": True, "pick": best,
                              "farm_rule": audit["farm_rule"]}, choices[best])
    if not rows or rows[0].candidate not in choices:
        return _wait(report, "no legal Legend pick")
    best = rows[0].candidate
    return _plan(report, {"action": "select_card", "legend": True, "pick": best,
                          "ranked": [dict(candidate=r.candidate, mean_score=r.mean_score,
                                          delta_vs_base=r.delta_vs_base, se=r.se,
                                          win_rate_vs_base=r.win_rate_vs_base) for r in rows]}, choices[best])


def _pending_legend_pick(state):
    """Return `(card_name, prior_receive_count)` for an active Legend confirmation chain, or None."""
    retry_card = None
    retry_count = 0
    for row in reversed(state.prior_history + state.history):
        if row.get("dry_run") or row.get("week") not in (None, state.week):
            return None
        if row.get("planned_tap"):
            rec = row.get("recommendation") or {}
            action = rec.get("action")
            pick = rec.get("pick")
            if action == "receive_legend" and rec.get("modal") == MODAL and pick:
                if retry_card is not None and pick != retry_card:
                    return None
                retry_card = pick
                retry_count += 1
                continue
            if action == "confirm_card" and rec.get("legend") and pick:
                if retry_card is not None and pick != retry_card:
                    return None
                return (pick, retry_count)
            return None
        if _is_transparent_wait(row):
            continue
        return None
    return None


def already_received(state, card):
    """Return True when `card` was already booked by a prior `receive_legend` in the active confirm chain."""
    pending = _pending_legend_pick(state)
    return bool(pending is not None and pending[0] == card and pending[1] > 0)


def confirm(view, state, report):
    if produce_guard.classify_danger(view).dangerous:
        return _wait(report, "dangerous cue on Legend confirmation")
    pending = _pending_legend_pick(state)
    if pending is None:
        return _wait(report, "unverified Legend acquisition confirmation")
    card, retry_count = pending
    if retry_count >= MAX_CONFIRM_RETRIES:
        return _wait(report, "Legend confirmation retry limit reached")
    titles = [e for e in view.elements if norm(e.text) == MODAL]
    decides = [e for e in view.all("button") if norm(e.text) == "決定"]
    cancels = [e for e in view.all("button") if "キャンセル" in norm(e.text)]
    if (len(titles) != 1 or len(decides) != 1 or decides[0].state != "primary" or len(cancels) != 1
            or not card or not state.midterm_result or state.week != state.midterm_week):
        return _wait(report, "unverified Legend acquisition confirmation")
    lower = titles[0].box[1]
    matches = {_legend(e.text) for e in view.elements if lower < e.centre[1] < decides[0].centre[1]}
    if matches - {None} != {card}:
        return _wait(report, "Legend confirmation does not match preview")
    return _plan(report, {"action": "receive_legend", "pick": card, "modal": MODAL}, decides[0])


def verify_pending_confirm(view, state):
    """Return True when `view` is a verified pending Legend confirmation modal for `state`."""
    probe = confirm(view, state, {})
    rec = probe.get("recommendation") or {}
    return bool(probe.get("planned_tap") and rec.get("action") == "receive_legend")


def repair_duplicate(lineage, state):
    """Undo the old double-booking only when three linked receipts prove the entire delta."""
    from collections import Counter

    if len(lineage) < 2:
        return None
    prior = lineage[-2]
    rows = lineage[-1]["history"]
    for offer, modal, banner in zip(rows, rows[1:], rows[2:]):
        request, received, popup = [(r.get("recommendation") or {}) for r in (offer, modal, banner)]
        name = request.get("pick")
        if (not name or not request.get("legend") or request.get("action") != "confirm_card"
                or received.get("action") != "receive_legend" or received.get("pick") != name
                or popup.get("acquired_card") != name or popup.get("receipt_only")
                or not all(e.get("planned_tap") for e in (offer, modal, banner))
                or _legend(name) != name or "unique" not in rulelang.card_db()[name].get("flags", ())):
            continue
        old = prior["deck"]
        counters = prior["challenge_triggers"]
        if (offer.get("offer_deck") != old or name in old
                or Counter(state.deck) != Counter([*old, name, name])
                or state.challenge_triggers.get("cards_acquired") != counters.get("cards_acquired", 0) + 2):
            continue
        state.deck.remove(name)
        state.challenge_triggers = dict(counters)
        state.note_card_acquired()
        return {"source": lineage[-1]["run_id"], "unique_card": name, "receipt": "modal_and_banner"}
    return None


def is_receipt(state, name):
    # A second independently confirmed pick of the same repeatable card
    # is legitimate. Only its immediately following receipt is redundant.
    # Waiting for the banner can span a restart. Only transparent no-tap
    # transition/wait frames can intervene. A new interaction ends this receipt's scope.
    for prev in reversed(state.prior_history + state.history):
        if prev.get("week") != state.week or prev.get("dry_run"):
            return False
        if prev.get("planned_tap"):
            break
        action = (prev.get("recommendation") or {}).get("action")
        if (prev.get("screen") == "unknown" and prev.get("wait_kind") in
                ("loading/transition", "in-produce transition") and not prev.get("lesson_clear_hints")):
            continue
        if prev.get("screen") == "popup_reward" and action == "wait_reward_transition":
            continue
        if (prev.get("screen") in ("popup_reward", "card_pick", "unknown")
                and action == "wait_offer_changed" and not prev.get("lesson_clear_hints")):
            continue
        if prev.get("screen") == "card_pick" and action == "wait_card":
            continue
        break
    else:
        return False
    rec = prev.get("recommendation") or {}
    if rec.get("receipt_only") and rec.get("acquired_card") == name:
        return True
    return bool(prev.get("planned_tap") and rec.get("pick") == name and (
        rec.get("action") == "receive_legend" or (
            rec.get("action") == "confirm_card" and not rec.get("legend")
            and prev.get("offer_deck") and state.deck.count(name) == prev["offer_deck"].count(name)+1)))


def overlay_roles(view, tile, matches):
    """Identify the small title and wide banner of one card reveal."""
    titles, bars = [], []
    for e in view.elements:
        if e.kind not in ("text", "button") or not matches(e.text):
            continue
        if e.kind == "text":
            titles.append(e)
        elif e.state in ("primary", "secondary"):
            (bars if e.state == "primary" or e.box[2] > tile.box[2] * 1.2 else titles).append(e)
    return titles, bars


def reveal(view, state, report):
    """A single Legend reveal may have an unnamed tile but two matching titles."""
    if view.dialog or state.week != state.midterm_week or not state.midterm_result:
        return None
    previous = next((row for row in reversed(state.prior_history + state.history)
                     if row.get("planned_tap")), {})
    rec = previous.get("recommendation") or {}
    name = rec.get("pick")
    if (previous.get("dry_run") or previous.get("week") != state.week
            or rec.get("action") != "receive_legend" or rec.get("modal") != MODAL
            or not name or _legend(name) != name or state.deck.count(name) != 1
            or any(e.state == "primary" for e in view.all("button"))):
        return None
    tiles = [e for e in view.all("tile") if e.tile_class == "card"]
    if len(tiles) != 1:
        return None
    tile = tiles[0]
    titles, bars = overlay_roles(view, tile, lambda text: _legend(text) == name)
    has_title = len(titles) == 1 and tile.centre[1] < titles[0].centre[1] < bars[0].centre[1] if len(bars) == 1 else False
    tile_matches = bool(tile.text) and _legend(tile.text) == name
    if (len(bars) != 1 or len(titles) > 1
            or (tile.text and not tile_matches)
            or not (has_title or (not titles and tile_matches and tile.centre[1] < bars[0].centre[1]))
            or not any("重複不可" in norm(e.text) and e.centre[1] > bars[0].centre[1]
                       for e in view.all("text"))):
        return None
    target = titles[0] if titles else tile
    report.update(screen="popup_reward", recommendation={"action": "dismiss_popup",
                  "acquired_card": name, "receipt_only": True},
                  planned_tap={"label": target.text or name, "point": list(target.centre),
                               "reason": "acknowledge confirmed Legend card reveal"})
    return report
