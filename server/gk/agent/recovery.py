"""Bounded Produce decision recovery. Only produce_play dispatches inputs."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import IntEnum
import json
import os
from typing import Any

from . import diagnostics, handlers, produce_evidence, terminal
from .actions import Failed
from .handlers.base import empty_report


class Rung(IntEnum):
    FRESH_VOTE = 1
    REREAD = 2
    TRACKED = 3
    SAFE_DEFAULT = 4
    REENTER = 5
    REBUILD = 6
    PARK = 7


@dataclass(frozen=True)
class Uncertainty:
    screen: str
    reason: str
    field: str | None = None
    category: str | None = None


@dataclass
class LadderState:
    decision_key: str
    rung: Rung = Rung.FRESH_VOTE
    attempts: int = 0
    frames: list[Any] = field(default_factory=list)


@dataclass(frozen=True)
class Step:
    rung: Rung
    view: Any
    report: dict | None
    estimated: tuple[str, ...] = ()


# POLICY[RECOVERY-01] Bound fallback decisions across every segment of a campaign.
MAX_DEGRADED_PER_RUN = 6
_PICKERS = {"change_pick", "upgrade_pick", "delete_pick"}
_RECOVERABLE = _PICKERS | {"week_schedule", "event_choice", "popup_reward", "consult"}
_READ_ONLY = {"blind_confirm", "unexpected_popup"}


def enabled(state):
    return not state.dry_run and os.getenv("GK_RECOVERY_LADDER") != "0"


def _excluded(view, report, state, why, guard):
    from . import produce as p

    rec = report.get("recommendation") or {}
    action = str(rec.get("action") or rec.get("kind") or "")
    info = report.get("screen_info") or {}
    cues = info.get("cues") or ()
    return (why.screen not in _RECOVERABLE or report.get("screen") != why.screen
            or info.get("dangerous") or (info.get("danger") or {}).get("dangerous")
            or rec.get("memory_card") or "メモリー効果" in cues
            or (report.get("parsed") or {}).get("training")
            or action.startswith("stop_") or "memory" in action or "retry" in action
            or why.category and why.category not in _READ_ONLY
            or state.post_produce or state.retry_context or state.retry_entry
            or view.dialog or guard.classify(view).dangerous
            or p._is_post_produce_memory_screen(view, report)
            or any(p._RETRY_CONFIRM_MODAL_TITLE in p._clean(el.text) for el in view.elements)
            or p._has_system_interrupt_text(view) or p._has_loading_text(view)
            or p._campaign_reopen(view)
            or any(c in p._SUPPLY_GIFT_CUES for c in cues))


def _visit(state, screen):
    return sum(row.get("screen") != screen and bool(row.get("planned_tap"))
               for row in (*state.prior_history, *state.history))


def decision_key(state, screen):
    return f"{state.week}/{screen}/{_visit(state, screen)}"


def _offer(report, state):
    """Use detector order within the same visit, never OCR display strings."""
    parsed = report.get("parsed") or {}
    screen = report["screen"]
    slots = []
    if screen == "event_choice":
        for row in sorted((report.get("recommendation") or {}).get("ranked", []),
                          key=lambda row: row["choice_index"]):
            slots.append(dict(slot=row["choice_index"], kind="event", catalog_id=row.get("matched_effect_id"),
                              enabled=row.get("available"), price=row.get("p_point_cost")))
    else:
        for group in ("options", "candidates", "cards", "drinks"):
            for row in parsed.get(group) or ():
                slots.append(dict(slot=len(slots), kind=row.get("kind", group),
                                  catalog_id=row.get("name") or row.get("stat"),
                                  price=row.get("price"), enabled=row.get("enabled")))
    return json.dumps(dict(screen=screen, week=parsed.get("week"),
                           visit=_visit(state, screen), slots=slots))


def _changed(a, b, state):
    return terminal._rust.load().offer_key_compare(_offer(a, state), _offer(b, state)) == "changed"


def _can_degrade(state, ladder):
    return state.degraded_choices < MAX_DEGRADED_PER_RUN and not any(
        row.get("recovery_key") == ladder.decision_key and (row.get("recommendation") or {}).get("degraded")
        for row in (*state.prior_history, *state.history)
    )


def _in_flight(state):
    return any((state.training_authorization, state.training_execution, state.tokubetsu_pending_confirm,
                state.tokubetsu_pending_variant, state.consult_pending_confirm, state.consult_selected_target,
                state.consult_delete_request, state.consult_upgrade_request, state.pending_drink_replace,
                state.pending_reroll, state.pending_delete, state.pending_change, state.week_confirm_pending))


def _consult_exit(view, info):
    from . import produce as p

    shop = p.parse_consult_screen(view)
    button = p._find_consult_exit(view, ("相談を終了", "相談終了", "終了"))
    if (not button or not p._has_consult_header(view) or shop.is_exchange_confirm
            or shop.is_exit_confirm or shop.is_tokubetsu_shido or shop.is_custom_picker
            or shop.is_customize_confirm or shop.selected_name
            or (shop.confirm_el and shop.confirm_el.state not in ("dim", "disabled"))):
        return None
    report = empty_report(info)
    report.update(parsed=shop.to_dict(), recommendation=dict(best=dict(kind="exit")),
                  planned_tap=dict(label=button.text, point=list(button.centre), reason="leave consult without buying"))
    return report


async def _plan(r, view, trial, ctx):
    from . import produce as p

    if trial.terminal_version:
        return await terminal.scout(r, view, trial, ctx.deals, ctx.guard)
    return view, await p._scout_live_scene(r, view, trial, ctx.deals, ctx.guard)


async def _candidate(r, view, info, trial, rung, why, ctx):
    handler = handlers.REGISTRY.get(info.kind)
    if rung == Rung.REREAD and handler:
        view = await handler.reread(r, view, trial, why)
        if ctx.guard.classify(view).dangerous:
            return view, None
    if rung == Rung.REBUILD:
        # No restore() here. Keep campaign identity, ledger and paid receipts.
        trial.clear_pending()
        trial._consult_shop_cache.clear()
        trial._week_hud_incomplete_streak = 0
    if Rung.TRACKED <= rung <= Rung.REENTER:
        if handler:
            fallback = handler.fallback(rung, view, info, trial, why)
            if fallback is not True:
                return view, fallback or None
        elif rung != Rung.SAFE_DEFAULT:
            return view, None
        elif info.kind == "consult":
            return view, _consult_exit(view, info)
        elif info.kind in _PICKERS:
            # Reuse the free picker ranker and all receipt/legality gates.
            if info.danger.in_consult_shop:
                return view, None
            version = trial.terminal_version
            try:
                trial.terminal_version = 0
                return await _plan(r, view, trial, ctx)
            finally:
                trial.terminal_version = version
    return await _plan(r, view, trial, ctx)


def _legal_target(view, candidate, state):
    from . import produce as p

    tap = candidate.get("planned_tap")
    screen = candidate["screen"]
    if not tap or not candidate.get("recommendation"):
        return False
    if not (p._anchored_tap(view, tap)
            or screen == "popup_reward" and p._anchored_tap_to_next_prompt(view, tap)):
        return False
    rec = candidate.get("recommendation") or {}
    if screen == "consult":
        return (rec.get("best") or {}).get("kind") == "exit"
    if screen in _PICKERS:
        mode = screen.removesuffix("_pick")
        target = rec.get(mode)
        if not target or target not in state.deck:
            return False
        parsed = candidate["parsed"]
        if rec.get("action") == f"confirm_{mode}":
            return selected_slot(state.picker_last_tap, candidate)
        return any(row["name"] == target and p._slot_key(row["point"]) == p._slot_key(tap["point"])
                   for row in parsed["selectable_candidates"])
    return True


def selected_slot(previous, report):
    from . import produce as p

    parsed = report["parsed"]
    if not previous or previous[0] != report["screen"] or not parsed.get("confirm_enabled"):
        return False
    _, target, point = previous
    return (target == parsed.get("selected_name") and
            [p._slot_key(row["point"]) for row in parsed["candidates"] if row["name"] == target]
            == [p._slot_key(point)])


async def recover(r, view, report, state, ladder, why: Uncertainty, ctx) -> Step:
    """Try each rung once. A lost screen, stale observation or danger parks immediately."""
    from . import produce as p

    if not enabled(state):
        return Step(Rung.PARK, view, None)
    views = []

    def observe(current):
        views.append(current)
        raw = getattr(getattr(r, "service", None), "scene_raw", None) or {}
        ladder.frames.append(produce_evidence.scene_image(raw, current, state.run_id))

    observe(view)
    if not callable(getattr(terminal._rust.load(), "offer_key_compare", None)):
        p.log.warning("Parking Produce recovery because loaded gk-py lacks offer_key_compare")
        ladder.rung = Rung.PARK
    try:
        while ladder.rung < Rung.PARK and not _excluded(view, report, state, why, ctx.guard):
            rung = ladder.rung
            if rung > Rung.REREAD and (why.category or _in_flight(state)):
                break
            ladder.attempts += 1
            ladder.rung = Rung(rung + 1)
            if rung == Rung.SAFE_DEFAULT and not _can_degrade(state, ladder):
                continue
            previous = None
            for _ in range(2 if rung == Rung.FRESH_VOTE else 1):
                after = view.ts
                view = await r.scene(lambda v: v.ts > after, "fresh Produce recovery screen")
                observe(view)
                if view.ts <= after or _excluded(view, report, state, why, ctx.guard):
                    ladder.rung = Rung.PARK
                    break
                info = p.inspect_produce_screen(view, guard=ctx.guard)
                if (info.kind != why.screen or info.danger.dangerous or info.is_produce_complete
                        or info.is_generated_memory_detail or info.is_memory_photo_select
                        or "メモリー効果" in info.cues):
                    ladder.rung = Rung.PARK
                    break
                trial = terminal._trial_state(state)
                observed = view
                view, candidate = await _candidate(r, view, info, trial, rung, why, ctx)
                if view is not observed:
                    observe(view)
                if ctx.guard.classify(view).dangerous:
                    ladder.rung = Rung.PARK
                    break
                if not candidate:
                    break
                if _excluded(view, candidate, trial, why, ctx.guard) or _changed(report, candidate, state):
                    ladder.rung = Rung.PARK
                    break
                if not _legal_target(view, candidate, state) or terminal._same_planned_tap(report, candidate):
                    break
                if rung == Rung.FRESH_VOTE:
                    if previous is None:
                        previous = candidate
                        continue
                    if _changed(previous, candidate, state) or not terminal._same_planned_tap(previous, candidate):
                        break
                if why.category:
                    break
                rec = candidate["recommendation"]
                if rung == Rung.SAFE_DEFAULT:
                    rec["degraded"] = {"rung": 4, "reason": why.reason}
                # The tracked preview can change the trial's history cursor only.
                trial.history = state.history
                terminal.commit_trial(state, trial)
                ladder.rung = Rung.PARK
                return Step(rung, view, candidate, tuple(rec.get("estimated", ())))
    except (Failed, TimeoutError, OSError):
        pass
    ladder.rung = Rung.PARK
    await asyncio.to_thread(diagnostics.write_bundle, p._data_dir_for(r), state, why=why, rung=Rung.PARK,
                            views=views, frames=ladder.frames, report=report)
    return Step(Rung.PARK, view, None)
