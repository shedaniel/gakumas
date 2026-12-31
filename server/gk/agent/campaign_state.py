"""Restore durable Produce state across controller segments, never pending UI authorizations."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from gk.config import runs_dir
from gk.exam import resolve

# Transient selections, confirmations, shop controls, dead-man timers, battle
# contexts and HUD state are deliberately absent. History remains segment-local.
FARM_FIELDS = ("run_mode", "farm_policy", "acquired_cards", "pass_estimate")
DURABLE = (
    *FARM_FIELDS,
    "terminal_version",
    "terminal_setup",
    "week", "total_weeks", "midterm_week", "weeks_remaining", "weeks_to_exam",
    "stamina", "max_stamina", "p_points", "stats", "stat_weights", "specialty", "family",
    "known_plan", "deck", "items", "custom_cards", "custom_card_slots", "custom_receipts", "consult_upgrade_count",
    "consult_delete_count", "tokubetsu_customize_count", "offer_rerolls_page", "rest_weeks",
    "challenge_triggers", "school_weeks", "week_completed",
    "setup_challenge_equipped", "growth_reading", "midterm_result", "offer_rerolls_used", "degraded_choices",
    "final_visit_confirmed", "slot20_done", "setup_rental_picked", "setup_challenge_items_done",
)


DIRECT_SCREENS = {"reopen", "week_schedule", "event_choice", "lesson_or_exam", "card_pick", "drink_pick",
                  "popup_reward", "upgrade_pick", "change_pick", "exam_ranking"}


def fresh_id(data, stem):
    """Two starts in the same second must never overwrite a previous checkpoint."""
    folder = runs_dir(data)
    candidate = stem
    suffix = 0
    while ((folder.parent / "evidence" / candidate).exists()
           or any((folder / (candidate + ext)).exists() for ext in (".json", ".jsonl"))):
        suffix += 1
        candidate = f"{stem}-{suffix}"
    return candidate


def _identity(row, target, *, allow_blank_idol: bool = False):
    from gk.agent.produce import exact_idol
    if any(row.get(k) != getattr(target, k) for k in ("scenario", "difficulty")):
        return False
    row_idol = (row.get("idol") or "").strip()
    if not row_idol:
        if not allow_blank_idol:
            return False
        row_plan = row.get("plan") or ""
        if not row_plan:
            return False
        if not target.idol:
            return not getattr(target, "plan_explicit", False) or target.plan == row_plan
        wanted = exact_idol(target.idol)
        return bool(wanted and wanted.plan == target.plan == row_plan)
    card = exact_idol(row_idol)
    if not card or row.get("plan") != card.plan:
        return False
    if not target.idol:
        if not allow_blank_idol:
            return False
        return not getattr(target, "plan_explicit", False) or target.plan == card.plan
    wanted = exact_idol(target.idol)
    return bool(wanted and card.id == wanted.id and card.plan == target.plan)


def _pending_free_review(row):
    history = row.get("history") or []
    # Legacy handling mistook the final retry ticket dialog for the exit warning.
    return bool(row.get("status")=="stopped" and len(history)>1
                and history[0].get("screen")=="exam_ranking"
                and (history[0].get("recommendation") or {}).get("action")=="retry_final"
                and (history[0].get("planned_tap") or {}).get("label")=="再挑戦"
                and ((history[0].get("final_retry") or {}).get("payment") or {}).get("currency")=="free"
                and history[-1].get("screen")=="setup_modal"
                and all(h.get("screen") in ("setup_modal","exam_ranking") and not h.get("planned_tap") for h in history[1:]))


def _confirmed_return(row):
    """The old dialog classifier set post_produce on a still-visible confirmation."""
    history=row.get("history") or []
    if not history or history[-1].get("screen")!="lesson_or_exam":
        return False
    request=history[0]
    review=request.get("final_retry") or {}
    return (request.get("screen")=="setup_modal"
            and (request.get("recommendation") or {}).get("action")=="confirm_final_ticket"
            and (request.get("planned_tap") or {}).get("label")=="決定"
            and (review.get("payment") or {}).get("currency")=="free"
            and (row.get("last_battle_spec") or {}).get("kind")=="final"
            and (history[-1].get("recommendation") or {}).get("action")=="handoff_battle"
            and any(e.get("phase")=="confirm" and e.get("origin")==row.get("campaign_origin")
                    and (e.get("payment") or {}).get("currency")=="free" for e in row.get("guard_audit", [])))


def _pending_failed_exit_modal(row):
    """A failed final exam that tapped 次へ (keep_final or advance_exam_ranking failed) and parked on the 再挑戦確認 exit-warning modal."""
    if (row.get("status") != "stopped" or not row.get("post_produce")
            or int(row.get("final_retries_used") or 0) not in (0, 1)
            or any(row.get(k) for k in ("memory_generated", "final_rank", "final_score"))):
        return False
    spec = row.get("last_battle_spec") or {}
    if spec and spec.get("kind") != "final":
        return False
    history = row.get("history") or []
    if len(history) < 2:
        return False
    last = history[-1]
    last_modal = str((last.get("recommendation") or {}).get("modal") or "")
    if last.get("screen") != "setup_modal" or last.get("planned_tap") or "再挑戦確認" not in last_modal:
        return False
    exam_idx = None
    for i in range(len(history) - 2, -1, -1):
        ev = history[i]
        if ev.get("screen") != "exam_ranking":
            continue
        rec = ev.get("recommendation") or {}
        obs = (ev.get("final_retry") or {}).get("observed") or {}
        rank = obs.get("rank")
        if isinstance(rank, int) and rank <= 3:
            return False
        if (rec.get("action") == "keep_final"
                or (rec.get("action") == "advance_exam_ranking" and rec.get("failed") is True)
                or (isinstance(rank, int) and rank >= 4)
                or obs.get("result") == "不合格"
                or rec.get("result") == "不合格"):
            exam_idx = i
            break
    if exam_idx is None:
        return False
    tail = history[exam_idx + 1:]
    return bool(
        tail
        and all(h.get("screen") in ("exam_ranking", "setup_modal") and not h.get("planned_tap") for h in tail)
        and all(
            h.get("recommendation") is None
            or "再挑戦確認" in str((h.get("recommendation") or {}).get("modal") or "")
            for h in tail if h.get("screen") == "setup_modal"
        )
    )


def _ongoing(row):
    return (row.get("status") in {"running", "stopped", "failed", "guard_blocked", "max_steps"}
            and (not row.get("post_produce") or _pending_free_review(row) or _confirmed_return(row)
                 or _pending_failed_exit_modal(row))
            and not any(row.get(k) for k in ("memory_generated", "final_rank", "final_score"))
            and not any(h.get("screen") == "result" for h in row.get("history", [])))


def segments(data, target):
    files = []
    for path in runs_dir(data).glob("*.json"):
        if path.stem == target.run_id:
            continue
        row = json.loads(path.read_text())
        if row.get("dry_run") is False:
            if row.get("run_id") != path.stem:
                raise ValueError("campaign filename and id disagree")
            files.append(row)
    return sorted(files, key=lambda r: (float(r["started_at"]), float(r["updated_at"])))


def _lineage(records, target, *, allow_blank_idol: bool = False):
    newest = records[-1]
    origin = newest.get("campaign_origin")
    lineage = [newest]
    for older in reversed(records[:-1]):
        child = lineage[0]
        first = (child.get("history") or [{}])[0]
        receipt = (first.get("resume_shop") or {}).get("sources", [])
        if receipt:
            break
        links = {v for v in (child.get("campaign_parent"), first.get("resume_exam"), first.get("resume_lesson")) if v}
        if len(links) > 1:
            raise ValueError("conflicting campaign links")
        explicit = next(iter(links), None)
        if not origin and not child.get("campaign_parent"):
            break
        if explicit and explicit != older["run_id"]:
            raise ValueError("campaign parent is not the preceding live segment")
        if not explicit and (not origin or older.get("campaign_origin") != origin):
            break
        if (not _identity(older, target, allow_blank_idol=allow_blank_idol) or not _ongoing(older)
                or (older.get("campaign_origin") is not None and older.get("campaign_origin") != origin)):
            raise ValueError("inconsistent campaign lineage")
        lineage.insert(0, older)
    # A shop receipt independently verified the retained earlier segments.
    first = (lineage[0].get("history") or [{}])[0]
    prior = (first.get("resume_shop") or {}).get("sources", [])
    if prior and origin and prior[0] == origin:
        if lineage[0].get("campaign_parent") not in (None, prior[-1]):
            raise ValueError("wrong receipt parent")
        prefix = records[:-len(lineage)][-len(prior):]
        if ([x["run_id"] for x in prefix] == prior
                and all(_identity(x, target, allow_blank_idol=allow_blank_idol) and _ongoing(x) for x in prefix)):
            lineage = prefix + lineage
        else:
            raise ValueError("missing shop lineage")
    elif lineage[0].get("campaign_parent"):
        raise ValueError("missing campaign parent")
    if origin and "campaign_sources" in lineage[0] and lineage[0]["run_id"] != origin:
        raise ValueError("missing campaign origin")
    for i, row in enumerate(lineage):
        if "campaign_sources" in row and row["campaign_sources"] != [r["run_id"] for r in lineage[:i]]:
            raise ValueError("campaign source list disagrees with parent")
    return lineage


def _seed_stat_filters(target, stats):
    """Reset and seed runtime stat filters from committed campaign stats."""
    from gk.agent.stat_filter import StatFilter

    sf = getattr(target, "_stat_filter", None)
    if isinstance(sf, StatFilter):
        sf.seed_all(stats, ignore_placeholder=True)
    wsf = getattr(target, "_weekly_stat_filter", None)
    if isinstance(wsf, StatFilter):
        wsf.seed_all(stats, ignore_placeholder=True)
    elif isinstance(sf, StatFilter):
        wsf = StatFilter()
        wsf.seed_all(stats, ignore_placeholder=True)
        target._weekly_stat_filter = wsf


def attach_shop(data, state, sources):
    """The shop verifier already reconciled balances, deck and counters against a receipt."""
    records = segments(data, state)[-len(sources):]
    if not sources or [r["run_id"] for r in records] != sources:
        raise ValueError("shop receipt superseded")
    _check_mode(state, records[-1])
    state.campaign_parent = sources[-1]
    state.campaign_sources = list(sources)
    state.prior_history = [h for r in records for h in r.get("history", [])]
    state.resume_evidence = {"segment": sources[-1], "deck": {"source": "shop_receipt"}}
    for key in (*FARM_FIELDS, "terminal_version", "degraded_choices", "offer_rerolls_used", "offer_rerolls_page", "final_visit_confirmed", "slot20_done",
                "custom_card_slots", "custom_receipts", "setup_rental_picked", "setup_challenge_items_done"):
        if key in records[-1]:
            setattr(state, key, deepcopy(records[-1][key]))
    _seed_stat_filters(state, getattr(state, "stats", None))


def _check_mode(target, latest):
    from gk.agent import farm

    if getattr(target, "_mode_args", None) is not None:
        farm.settings(target._mode_args, latest)


def restore_inventory(target, restored, latest):
    """Copy committed campaign facts only. A reused target must lose one-frame permissions too."""
    for key in ("custom_cards", "custom_card_slots", "custom_receipts"):
        if key in latest and getattr(restored, key) != latest[key]:
            raise ValueError(f"inconsistent saved {key}")
    _check_mode(target, latest)
    target.clear_consult_visit()
    for key in ("pending_change", "pending_reroll", "pending_delete", "training_authorization",
                "training_execution", "retry_entry", "retry_context", "last_battle_spec",
                "last_change_pick_base", "last_change_pick_point", "resume_lesson",
                "last_week_pick", "final_visit_pick", "activity_selection"):
        setattr(target, key, None)
    target.drink_cap_skip_pending = False
    target.stats_suspect = {}
    if not target.idol:
        target.idol = restored.idol
        target.plan = restored.plan
        target.known_plan = restored.known_plan
        target._applied_sig_card = getattr(restored, "_applied_sig_card", "")
    for key in DURABLE:
        if key in latest:
            setattr(target, key, deepcopy(getattr(restored, key)))
    target.drinks = list(restored.drinks)
    _seed_stat_filters(target, target.stats if "stats" in latest else None)


def reconcile_opening(tracked, observed, *, complete: bool = False, promote_upgrades: bool = False):
    """Preserve permanent upgrades and copy positions through opening-only reinforcement.

    The opening may reveal missing cards, but the positions are shuffled. A
    temporary + or a hidden N card must not replace a tracked copy. Consume
    exact matches before reconciling upgrade variants of the same base.

    When `complete` is True (a verified complete opening battle deck scan),
    tracked cards absent from `observed` (phantom cards) are dropped while
    preserving tracked names and relative order for all kept cards.
    When `complete` is False, any missing tracked card returns `list(tracked)`
    unchanged.

    When `promote_upgrades` is True (only on a verified complete Turn-1 opening
    scan with no battle-start card-upgrade P-item equipped), promote tracked `X`
    to observed `X+` while never demoting `X+` to `X`.
    """
    if not observed:
        return list(tracked)
    remaining = Counter(resolve.card_key(name) for name in observed)
    kept = [False] * len(tracked)
    resolved_names = list(tracked)
    unmatched = []
    for i, name in enumerate(tracked):
        key = resolve.card_key(name)
        if remaining[key]:
            remaining[key] -= 1
            kept[i] = True
        else:
            unmatched.append((i, key))
    for i, key in unmatched:
        other = key[:-1] if key.endswith("+") else key + "+"
        if remaining[other]:
            remaining[other] -= 1
            kept[i] = True
            if promote_upgrades and not key.endswith("+"):
                resolved_names[i] = next(
                    (obs for obs in observed if resolve.card_key(obs) == other),
                    resolved_names[i] + "+",
                )
        elif not complete:
            # The opening is filtered or disagrees with a confirmed acquisition.
            return list(tracked)
    merged = [name for name, keep in zip(resolved_names, kept) if keep]
    for name in observed:
        key = resolve.card_key(name)
        if remaining[key]:
            merged.append(name)
            remaining[key] -= 1
    return merged


def _opening(snapshot):
    report = snapshot.get("deck_read") or {}
    zones = ("手札", "山札", "捨札", "除外")
    counts = {z: len(report.get("zones", {}).get(z, [])) for z in zones}
    cards = [c for z in zones for c in report.get("zones", {}).get(z, [])]
    if (report.get("source") != "piles" or not report.get("opening") or report.get("turn_at_scan") != 1
            or snapshot.get("from_turn") != 1 or not cards or report.get("counts") != counts
            or report.get("observed") != counts or report.get("tab_count") != len(cards)
            or Counter(cards) != Counter(snapshot.get("deck", []))):
        return None
    passes = report.get("passes", [])
    if not report.get("complete") and (len(passes) < 2 or any(
        p.get("tab_count") != len(cards) or p.get("counts") != counts or p.get("observed") != counts
        for p in passes
    )):
        return None
    resolved = [resolve.rules_canonical("card", n) for n in cards]
    return resolved if all(resolved) else None


def _repair_legacy_deck(data, lineage, state):
    """Only an opening linked by identity, lesson and exact segment time can
    repair a legacy reset. Reapply a confirmed reward once against that base."""
    windows = []
    for row in lineage:
        spec = row.get("last_battle_spec") or {}
        if (spec.get("kind") == "lesson" and spec.get("turn_type") and isinstance(spec.get("turns"), int)
                and row.get("campaign_origin")):
            windows.append((row, spec))
    if not windows:
        return None
    choices = []
    for path in (data / "road" / "traces").glob("*-produce-lesson-*.config.json"):
        try:
            cfg = json.loads(path.read_text())
            stamp = float(cfg["saved"])
        except (ValueError, KeyError, OSError, TypeError):
            continue
        for row, spec in windows:
            if (row["started_at"] <= stamp <= row["updated_at"] and row["idol"] == cfg.get("idol")
                    and cfg.get("stage_key") == "produce-lesson" and cfg.get("is_lesson")
                    and cfg.get("turns") == [spec["turn_type"]] * spec["turns"]
                    and cfg.get("clear_score") == spec.get("clear_score")
                    and cfg.get("perfect_score") == spec.get("perfect_score")):
                deck = _opening(cfg)
                if deck:
                    choices.append((stamp, path.name, deck))
    if not choices:
        return None
    stamp, source, deck = max(choices)
    confirmed = []
    for row in lineage:
        for step in row.get("history", []):
            if step.get("ts", 0) <= stamp:
                continue
            rec = step.get("recommendation") or {}
            action = rec.get("action")
            if action in ("confirm_change", "confirm_delete", "confirm_upgrade", "confirm_exchange"):
                return None
            if action == "confirm_card" and step.get("planned_tap"):
                name = resolve.rules_canonical("card", rec.get("pick") or "")
                if not name or name not in row["deck"]:
                    return None
                confirmed.append(name)
    if (len(deck) + len(confirmed) < len(state.deck) or Counter(confirmed) - Counter(state.deck)
            or len(deck) + len(confirmed) == len(state.deck) and Counter(deck + confirmed) != Counter(state.deck)):
        return None
    state.deck = deck + confirmed
    return {"source": source, "opening_count": len(deck), "reward_cards": confirmed,
            "confidence": "matched_opening_counts", "upgrade_provenance": "observed_in_battle"}


def _verified_banner_duplicate(data, lineage, state):
    """A complete later opening must independently prove one exact excess copy."""
    if (lineage[-1].get("resume_evidence") or {}).get("duplicate_receipt"):
        return None

    def bases(cards):
        return Counter(resolve.card_key(c).removesuffix("+") for c in cards)

    for i in range(len(lineage)-1, 0, -1):
        segment = lineage[i]
        events = segment.get("history", [])
        spec = segment.get("last_battle_spec") or {}
        if spec.get("kind") != "lesson" or not spec.get("turn_type") or not spec.get("turns"):
            continue
        for pick, receipt in zip(events, events[1:]):
            selected = pick.get("recommendation") or {}
            popup = receipt.get("recommendation") or {}
            before, name = pick.get("offer_deck"), selected.get("pick")
            if (not name or not before or selected.get("action") != "confirm_card" or selected.get("legend")
                    or popup.get("acquired_card") != name or popup.get("receipt_only")
                    or pick.get("screen") != "card_pick" or receipt.get("screen") != "popup_reward"
                    or not pick.get("planned_tap") or not receipt.get("planned_tap")
                    or pick.get("week") != receipt.get("week") or not receipt.get("ts")
                    or Counter(segment["deck"]) != Counter([*before, name, name])
                    or state.deck.count(name) != before.count(name)+2):
                continue
            for path in (data / "road" / "traces").glob("*-produce-lesson-*.config.json"):
                try:
                    cfg = json.loads(path.read_text())
                    if (not receipt["ts"] < cfg["saved"] <= segment["updated_at"]
                            or cfg["idol"] != segment["idol"] or not cfg.get("is_lesson")
                            or cfg["turns"] != [spec["turn_type"]]*spec["turns"]
                            or cfg["deck_read"].get("complete") is not True):
                        continue
                    opening = _opening(cfg)
                except (KeyError, OSError, ValueError, TypeError):
                    continue
                if not opening or bases(opening) != bases([*before, name]):
                    continue
                # Replay only an unbroken series of net acquisitions. Require
                # the parent and logged Challenge counters to agree on that delta.
                prior = lineage[i-1]
                old = prior["challenge_triggers"]
                actual = state.challenge_triggers
                recorded = segment["challenge_triggers"]
                growth = len(segment["deck"])-len(prior["deck"])
                if (growth < 2 or recorded["cards_acquired"] != old["cards_acquired"] + growth
                        or any(old.get(k) != recorded.get(k) for k in ("slot1", "school_end", "every3"))
                        or actual.get("cards_acquired", 0) < recorded["cards_acquired"]):
                    continue
                state.deck.remove(name)
                actual["cards_acquired"] -= 1
                return {"segment": segment["run_id"], "card": name, "opening": path.name,
                        "count": len(opening)}
    return None


def _rollback_unacked_confirm_custom(lineage, latest):
    """Roll back a single unacknowledged speculative confirm_customize when the
    segment stopped on a server data update (データ更新) or unknown screen
    before receiving ack_custom_receipt.

    Returns `(cleaned_latest, trimmed_history, rollback_evidence)` when proven,
    or `None` otherwise so genuine mismatches still raise in `restore_inventory`.
    """
    history = latest.get("history") or []
    if not history:
        return None
    idx = None
    for i in range(len(history) - 1, -1, -1):
        if history[i].get("planned_tap"):
            idx = i
            break
    if idx is None:
        return None
    ev = history[idx]
    best = (ev.get("recommendation") or {}).get("best") or {}
    tap = ev.get("planned_tap") or {}
    if (ev.get("screen") != "consult" or ev.get("week") != latest.get("week")
            or best.get("kind") != "confirm_customize" or tap.get("label") != "実行する"):
        return None
    tail = history[idx + 1:]
    last = history[-1]
    last_reason = str(last.get("reason") or "")
    interrupted = (
        last.get("screen") == "unknown"
        or "データ更新" in last_reason
        or "server data update" in last_reason.lower()
    )
    if not interrupted:
        return None
    for after in tail:
        after_best = (after.get("recommendation") or {}).get("best") or {}
        if after.get("planned_tap") or after_best.get("kind") == "ack_custom_receipt":
            return None
        if after.get("screen") not in ("unknown", "consult"):
            return None
    name = best.get("target")
    variant = best.get("variant")
    cost = best.get("cost")
    before = ev.get("p_points")
    if (not isinstance(name, str) or not name or not isinstance(variant, dict)
            or type(cost) is not int or cost <= 0
            or type(before) is not int or before < cost
            or latest.get("p_points") != before - cost):
        return None
    raw_cards = latest.get("custom_cards")
    raw_slots = latest.get("custom_card_slots")
    raw_receipts = latest.get("custom_receipts")
    if (not isinstance(raw_cards, dict) or not isinstance(raw_slots, dict)
            or not isinstance(raw_receipts, dict)):
        return None
    if raw_cards.get(name) != variant:
        return None
    for other, receipt in raw_receipts.items():
        if other == name:
            continue
        if (other not in raw_cards or not isinstance(receipt, dict)
                or receipt.get("variant") != raw_cards[other]
                or receipt.get("slot") != raw_slots.get(other)
                or type(receipt.get("copies")) is not int or receipt["copies"] <= 0):
            return None

    parent = lineage[-2] if len(lineage) >= 2 else None
    cleaned = deepcopy(latest)
    prior_receipt = raw_receipts.get(name)
    if prior_receipt is not None:
        if (not isinstance(prior_receipt, dict) or not isinstance(prior_receipt.get("variant"), dict)
                or prior_receipt["variant"] == variant
                or prior_receipt.get("slot") != raw_slots.get(name)
                or type(prior_receipt.get("copies")) is not int or prior_receipt["copies"] <= 0):
            return None
        cleaned["custom_cards"][name] = deepcopy(prior_receipt["variant"])
    else:
        if parent is not None and name in (parent.get("custom_cards") or {}):
            return None
        cleaned["custom_cards"].pop(name, None)
        if parent is None or name not in (parent.get("custom_card_slots") or {}):
            cleaned["custom_card_slots"].pop(name, None)

    cleaned["p_points"] = before
    cur_count = int(latest.get("tokubetsu_customize_count") or 0)
    earlier_ack = any(
        ((h.get("recommendation") or {}).get("best") or {}).get("kind") == "ack_custom_receipt"
        for h in history[:idx]
    )
    if parent is not None and parent.get("week") == latest.get("week") and not earlier_ack:
        parent_count = int(parent.get("tokubetsu_customize_count") or 0)
        if cur_count == parent_count + 1:
            cleaned["tokubetsu_customize_count"] = parent_count
    elif prior_receipt is None and cur_count > 0:
        cleaned["tokubetsu_customize_count"] = cur_count - 1

    evidence = {
        "segment": latest["run_id"],
        "card": name,
        "cost": cost,
        "p_points_restored": before,
        "had_prior_receipt": prior_receipt is not None,
    }
    return cleaned, history[:idx], evidence


def _reconcile_battle_dropped_receipt_copies(latest):
    """Repair a saved checkpoint where battle opening reconciliation dropped a
    phantom tracked copy of a trained card without syncing `custom_receipts[name]['copies']`.

    Only fires when `last_battle_spec['deck']` proves the pre-battle copy count
    matched `receipt['copies']`, at least one copy remains in `latest['deck']`,
    and no card deletion/change occurred after the last `handoff_battle`.
    """
    raw_cards = latest.get("custom_cards")
    raw_slots = latest.get("custom_card_slots")
    raw_receipts = latest.get("custom_receipts")
    deck = latest.get("deck")
    spec = latest.get("last_battle_spec")
    if (not isinstance(raw_cards, dict) or not isinstance(raw_slots, dict)
            or not isinstance(raw_receipts, dict) or not isinstance(deck, list)
            or not isinstance(spec, dict) or not isinstance(spec.get("deck"), list)):
        return None
    spec_deck = spec["deck"]
    candidates = {}
    for name, receipt in raw_receipts.items():
        if (not isinstance(receipt, dict) or type(receipt.get("copies")) is not int
                or raw_cards.get(name) != receipt.get("variant")
                or raw_slots.get(name) != receipt.get("slot")):
            continue
        after_count = deck.count(name)
        if 1 <= after_count < receipt["copies"] and spec_deck.count(name) == receipt["copies"]:
            candidates[name] = (receipt["copies"], after_count)
    if not candidates:
        return None
    history = latest.get("history") or []
    battle_idx = None
    for i in range(len(history) - 1, -1, -1):
        if (history[i].get("recommendation") or {}).get("action") == "handoff_battle":
            battle_idx = i
            break
    if battle_idx is None:
        return None
    for ev in history[battle_idx + 1:]:
        scr = ev.get("screen")
        rec = ev.get("recommendation") or {}
        best = rec.get("best") if isinstance(rec.get("best"), dict) else {}
        if (scr in ("change_pick", "delete_pick")
                or rec.get("action") in ("confirm_delete", "confirm_change", "delete_card")
                or rec.get("delete")
                or best.get("kind") in ("confirm_delete", "delete_card")):
            return None
    cleaned = deepcopy(latest)
    for name, (_, after_count) in candidates.items():
        cleaned["custom_receipts"][name]["copies"] = after_count
    evidence = {
        "segment": latest["run_id"],
        "cards": {name: {"before": before, "after": after} for name, (before, after) in candidates.items()},
    }
    return cleaned, evidence


def restore(data_dir: Path, target, *, expected_id: str | None = None, interrupted_battle: bool = False):
    """Restore the exact latest matching live segment. Raise before changing
    target if any required identity, boundary or lineage check fails."""
    from gk.agent.produce import ProduceState
    if ((target.dry_run and expected_id is None) or
            (expected_id is not None and (not expected_id or Path(expected_id).name != expected_id))):
        raise ValueError("invalid campaign resume request")
    records = segments(data_dir, target)
    if not records or expected_id and records[-1]["run_id"] != expected_id:
        raise ValueError("expected latest live campaign segment")
    latest = records[-1]
    if not expected_id and not 0 <= target.started_at - float(latest["updated_at"]) <= 900:
        raise ValueError("automatic campaign continuation expired")
    if not _identity(latest, target, allow_blank_idol=bool(expected_id)) or not _ongoing(latest):
        raise ValueError("wrong or completed Produce campaign")
    if not expected_id and interrupted_battle:
        last = next((event for event in reversed(latest.get("history", [])) if event.get("screen") != "unknown"), {})
        if last.get("screen") == "lesson_or_exam":
            raise ValueError("interrupted battle requires its own verified resume")
    if target.campaign_origin and target.campaign_origin != latest.get("campaign_origin"):
        raise ValueError("different campaign already attached")
    if (not latest.get("deck") or not latest.get("stats")
            or any(latest.get(k) is None for k in ("week", "p_points", "stamina", "max_stamina", "items", "drinks"))):
        raise ValueError("incomplete campaign checkpoint")
    lineage_target = (
        SimpleNamespace(
            idol=latest.get("idol") or "",
            plan=latest.get("plan") or "",
            scenario=target.scenario,
            difficulty=target.difficulty,
        )
        if expected_id and not target.idol
        else target
    )
    lineage = _lineage(records, lineage_target, allow_blank_idol=bool(expected_id))
    rollback = _rollback_unacked_confirm_custom(lineage, latest)
    effective_latest = rollback[0] if rollback else latest
    reconciled_receipts = _reconcile_battle_dropped_receipt_copies(effective_latest)
    if reconciled_receipts:
        effective_latest = reconciled_receipts[0]
    restored = ProduceState.from_dict(effective_latest)
    from gk.agent import legend_reward
    correction = legend_reward.repair_duplicate(lineage, restored)
    banner = _verified_banner_duplicate(data_dir, lineage, restored)
    proof = None
    if latest.get("campaign_origin") and not latest.get("campaign_parent") and "campaign_sources" not in latest:
        proof = _repair_legacy_deck(data_dir, lineage, restored)
    restore_inventory(target, restored, effective_latest)
    # Only an original launch or authenticated shop receipt establishes retry identity.
    target.campaign_origin = latest.get("campaign_origin")
    from gk.gateway import produceweb
    target.weekly_forecasts = produceweb.derive_live_ops_weekly(data_dir, latest)
    target.campaign_parent = latest["run_id"]
    target.campaign_sources = [r["run_id"] for r in lineage]
    if rollback:
        target.prior_history = [h for r in lineage[:-1] for h in r.get("history", [])] + list(rollback[1])
    else:
        target.prior_history = [h for r in lineage for h in r.get("history", [])]
    for row in target.prior_history:
        rec = row.get("recommendation") or {}
        week = row.get("week")
        tap = row.get("planned_tap")
        if (row.get("screen") == "setup_modal" and rec.get("modal") == "休み確認"
                and isinstance(tap, dict) and tap.get("label") == "休む" and isinstance(week, int)
                and 0 < week < restored.week and week not in target.rest_weeks):
            target.rest_weeks.append(week)
    last = (latest.get("history") or [{}])[-1]
    interrupted_battle |= last.get("screen") == "lesson_or_exam" and latest.get("status") != "stopped"
    target.drinks = [] if interrupted_battle else list(restored.drinks)
    target.resume_evidence = {
        "segment": latest["run_id"],
        "deck": proof or (latest.get("resume_evidence") or {}).get("deck") or {"source": "persisted"},
        "drinks": "await_battle_read" if interrupted_battle else "persisted",
        "challenge_triggers": "saved_counters_only",
    }
    if interrupted_battle:
        # Evidence only. Never submit a use from an old toolbar or equate an
        # unobserved toolbar with a confirmed empty inventory.
        prior = (latest.get("resume_evidence") or {}).get("last_known_drinks")
        if restored.drinks:
            target.resume_evidence["last_known_drinks"] = {
                "segment": latest["run_id"], "names": list(restored.drinks)}
        elif isinstance(prior, dict) and prior.get("segment") in target.campaign_sources:
            target.resume_evidence["last_known_drinks"] = deepcopy(prior)
    if banner or (latest.get("resume_evidence") or {}).get("duplicate_receipt"):
        target.resume_evidence["duplicate_receipt"] = banner or latest["resume_evidence"]["duplicate_receipt"]
    if correction:
        target.resume_evidence["unique_receipt"] = correction
        target.resume_evidence["challenge_triggers"] = "replayed_single_receipt"
    if rollback:
        target.resume_evidence["unacked_confirm_custom_rollback"] = rollback[2]
    if reconciled_receipts:
        target.resume_evidence["reconciled_receipt_copies"] = reconciled_receipts[1]
    return latest["run_id"]
