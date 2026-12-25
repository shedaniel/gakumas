"""Produce forecast transport and immutable, point-in-time archive reconstruction.

This module has no game transport. The grade distribution belongs to Rust.
Sidecars preserve already recorded segments and can also serve late results
from the background estimator after an action has stopped.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from gk.agent.stat_filter import MAX_PLAUSIBLE_STEP, MAX_SINGLE_STEP_JUMP, StatFilter
from gk.config import runs_dir

log = logging.getLogger(__name__)
AXES = ("vo", "da", "vi")
MODEL = "legend_stats_v1"


def _valid_id(s):
    return isinstance(s, str) and s and not s.startswith(".") and Path(s).name == s and "\\" not in s


def _file(data, run_id):
    if not _valid_id(run_id):
        raise ValueError("invalid weekly forecast segment")
    return Path(data) / "produce" / "weekly" / (run_id + ".json")


def _valid_stats(stats):
    return isinstance(stats, dict) and all(type(stats.get(k)) is int and 0 < stats[k] <= 3000 for k in AXES)


def _valid_result(result):
    return (isinstance(result, dict) and type(result.get("midterm_score")) is int and result["midterm_score"] > 0
            and type(result.get("midterm_rank")) is int and 1 <= result["midterm_rank"] <= 3)


def _valid_row(row):
    return (isinstance(row, dict) and row.get("source") in ("live", "replay")
            and type(row.get("week")) is int and 1 <= row["week"] <= 18
            and type(row.get("n")) is int and row["n"] > 0
            and all(type(row.get(k)) in (int, float) and math.isfinite(row[k]) and row[k] >= 0
                    for k in ("mean", "p10", "p90", "as_of"))
            and row["p10"] <= row["p90"])


def merge(*groups):
    by_week = {}
    for rows in groups:
        for row in rows if isinstance(rows, list) else ():
            if not _valid_row(row):
                continue
            old = by_week.get(row["week"])
            if not old or (row["source"] == "live", row["as_of"]) > (old["source"] == "live", old["as_of"]):
                by_week[row["week"]] = row
    return [by_week[w] for w in sorted(by_week)]


def read_saved(data, snapshot):
    """Do not mix campaigns, stale origins, identities or dry runs."""
    if snapshot.get("dry_run"):
        return []
    saved = merge(snapshot.get("weekly_forecasts"))
    own, origin = snapshot.get("run_id"), snapshot.get("campaign_origin")
    if not _valid_id(own) or not snapshot.get("idol"):
        return saved
    sources, parent = snapshot.get("campaign_sources"), snapshot.get("campaign_parent")
    ancestors = []
    if (_valid_id(origin) and isinstance(sources, list) and sources
            and sources[-1] == parent and sources[0] == origin
            and all(_valid_id(k) for k in sources) and own not in sources):
        ancestors = sources
    # Every sidecar is cumulative. Earlier pinned controllers may lack a
    # sidecar of their own. Only walk backwards through explicit ancestors.
    for key in (own, *reversed(ancestors)):
        try:
            path = _file(data, key)
            if not path.is_file() or path.is_symlink():
                continue
            sidecar = json.loads(path.read_text())
            if sidecar.get("run_id") != key or any(
                    sidecar.get(k) != snapshot.get(k) for k in ("idol", "campaign_origin")):
                continue
            rows = merge(sidecar["weekly_forecasts"])
            if key != own:
                start = snapshot.get("started_at", snapshot.get("updated"))
                if type(start) not in (float, int):
                    continue
                rows = [row for row in rows if row["as_of"] <= start]
            if rows:
                return merge(saved, rows)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    return saved


def write_saved(data, snapshot, rows):
    if snapshot.get("dry_run") or not snapshot.get("idol") or not rows:
        return
    path = _file(data, snapshot["run_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    content = {k: snapshot.get(k) for k in ("run_id", "idol", "campaign_origin")}
    content["weekly_forecasts"] = merge(rows, read_saved(data, snapshot))
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(content, tmp, ensure_ascii=False, allow_nan=False)
    Path(tmp.name).replace(path)


def _deck_context(source, *, fallback=None):
    """Extract optional point-in-time deck/item/drink/custom context for dynamic K calibration."""
    if source is None and fallback is None:
        return None
    def _get(obj, key, default=None):
        if obj is None:
            return default
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)
    deck = _get(source, "deck") or _get(fallback, "deck")
    if not isinstance(deck, (list, tuple)) or not deck:
        return None
    clean_deck = [str(c) for c in deck if isinstance(c, str) and c]
    if not clean_deck:
        return None
    ctx = {"deck": clean_deck}
    drinks = _get(source, "drinks")
    if drinks is None:
        drinks = _get(fallback, "drinks")
    if isinstance(drinks, (list, tuple)):
        clean_drinks = [str(d) for d in drinks if isinstance(d, str) and d]
        if clean_drinks:
            try:
                from gk.exam import resolve
                clean_drinks = resolve.canonical_list("drink", clean_drinks)
            except Exception:
                pass
        ctx["drinks"] = clean_drinks
    items = _get(source, "items")
    if items is None:
        items = _get(fallback, "items")
    if isinstance(items, (list, tuple)):
        ctx["items"] = [str(it) for it in items if isinstance(it, str) and it]
    for hp_key in ("stamina", "max_stamina"):
        val = _get(source, hp_key)
        if val is None:
            val = _get(fallback, hp_key)
        if type(val) is int and val > 0:
            ctx[hp_key] = val
    extra_draw = _get(source, "extra_draw")
    if extra_draw is None:
        extra_draw = _get(fallback, "extra_draw")
    if type(extra_draw) is int and extra_draw > 0:
        ctx["extra_draw"] = extra_draw
    for map_key in ("custom_cards", "custom_card_slots", "custom_receipts"):
        val = _get(source, map_key)
        if not val:
            val = _get(fallback, map_key)
        if isinstance(val, dict) and val:
            ctx[map_key] = dict(val)
    return ctx


def _compile_deck_payload(inputs):
    """Compile optional custom_cards/custom_instances into Rust Observation JSON fields."""
    payload = dict(inputs)
    deck = payload.get("deck")
    if not isinstance(deck, list) or not deck:
        return payload
    custom_cards = payload.pop("custom_cards", None)
    custom_slots = payload.pop("custom_card_slots", None)
    custom_receipts = payload.pop("custom_receipts", None)
    if custom_cards or custom_receipts:
        try:
            from gk.exam import instances, produce_pick
            inst_cfg = instances.config(
                deck,
                custom_cards or {},
                custom_receipts or {},
                slots=custom_slots or {},
            )
            stage_cfg = {
                "idol": payload.get("idol"),
                "week": payload.get("week"),
                "stats": payload.get("stats"),
                "deck": deck,
                "drinks": payload.get("drinks") or [],
                "items": payload.get("items") or [],
                "stamina": payload.get("stamina") or 30,
                "max_stamina": payload.get("max_stamina") or payload.get("stamina") or 30,
                **inst_cfg,
            }
            norm = produce_pick.normalize_state_cfg(stage_cfg)
            rules = norm.get("rules") or {}
            if rules.get("custom"):
                payload["custom_rules"] = rules["custom"]
            if rules.get("custom_instances"):
                payload["custom_instances"] = rules["custom_instances"]
        except Exception:
            log.debug("weekly forecast custom card compile skipped for W%s", payload.get("week"), exc_info=True)
    return payload


def estimate(inputs, source):
    from gk.exam import _rust, produce_master, rulelang
    master = produce_master._rust_master()
    if master is None:
        raise ValueError("missing Legend master")
    backend = _rust.load()
    if not hasattr(backend, "produce_weekly_forecast"):
        raise RuntimeError("weekly projection requires a matching release extension")
    payload = _compile_deck_payload(inputs)
    payload_json = json.dumps(payload, ensure_ascii=False)
    if payload.get("deck"):
        rules_dir = str(rulelang.rules_dir()) if hasattr(rulelang, "rules_dir") else str(rulelang.RULES_DIR)
        try:
            model = _rust.resolve_policy_model(all_plans=True)
        except Exception:
            model = None
        try:
            result = backend.produce_weekly_forecast(master, payload_json, rules_dir, model)
        except TypeError:
            result = backend.produce_weekly_forecast(master, payload_json)
    else:
        result = backend.produce_weekly_forecast(master, payload_json)
    if result is None:
        return None
    point = dict(result, source=source, model=MODEL, as_of=inputs["as_of"],
                 week=inputs["week"], phase="post_midterm" if inputs.get("midterm") else "pre_midterm",
                 assumptions=inputs["assumptions"] + result.get("assumptions", []),
                 source_run=inputs["source_run"], stats=inputs["stats"])
    return point if _valid_row(point) else None


def observation(event, snapshot, prior, *, midterm=None, growth=None, equipped=(), triggers=None,
                battle=None, deck_state=None, refresh_opening=False, stat_filter=None):
    """Only map decisions and verified exam entries, before rewards or results."""
    if (snapshot.get("scenario") != "初" or snapshot.get("difficulty") != "legend" or not snapshot.get("idol")
            or snapshot.get("dry_run") or not _valid_id(snapshot.get("run_id"))):
        return None
    screen, week = event.get("screen"), event.get("week")
    ts = event.get("ts")
    if (type(week) is not int or not 1 <= week <= 18 or type(ts) not in (float, int)
            or not math.isfinite(ts) or not _valid_stats(event.get("stats"))):
        return None
    rec = event.get("recommendation") or {}
    assumptions = []
    if screen == "lesson_or_exam":
        if not battle or battle.get("kind") not in ("midterm", "final"):
            return None
        expected = 10 if battle["kind"] == "midterm" else 18
        if battle.get("week") != expected or week not in (expected-1, expected):
            return None
        week = expected
    elif screen == "week_schedule":
        if rec.get("kind") in ("wait_visit", "locate_selected") or not event.get("planned_tap"):
            return None
        if week == 10 and _valid_result(midterm) and rec.get("kind") in ("outing", "allowance", "rest"):
            week = 11
            assumptions.append("post_midterm_map")
        if week in (10, 18):
            return None
    else:
        return None
    if week > 10 and not _valid_result(midterm):
        return None
    if week <= 10 and midterm:
        return None
    if prior and prior[-1]["week"] > week:
        return None
    is_opening_refresh = bool(
        refresh_opening and screen == "lesson_or_exam" and prior and prior[-1]["week"] == week
    )
    if prior and prior[-1]["week"] == week and not is_opening_refresh and (
            screen != "week_schedule" or rec.get("kind") != "confirm_selected"):
        return None
    stats = dict(event["stats"])
    if all(stats[k] == 100 for k in AXES):
        return None
    if stat_filter is not None:
        week_gap = max(1, week - prior[-1]["week"]) if prior else 1
        filtered, filter_notes = stat_filter.update_all(
            stats,
            max_step=MAX_PLAUSIBLE_STEP * week_gap,
        )
        if len(filtered) == len(AXES):
            stats = filtered
            assumptions.extend(filter_notes)
        if prior and prior[-1]["week"] == week and prior[-1]["stats"] == stats and not is_opening_refresh:
            return None
    elif prior:
        week_gap = max(1, week - prior[-1]["week"])
        jump_limit = MAX_SINGLE_STEP_JUMP * week_gap
        for k in AXES:
            old = prior[-1]["stats"][k]
            if stats[k] < old:
                stats[k] = old
                assumptions.append("filtered_drop_" + k)
            elif stats[k] - old > jump_limit:
                stats[k] = old
                assumptions.append("filtered_jump_" + k)
        if prior[-1]["week"] == week and prior[-1]["stats"] == stats and not is_opening_refresh:
            return None
    if not equipped and isinstance(battle, dict) and battle.get("challenge_items"):
        equipped = battle["challenge_items"]
    as_of = max(ts, prior[-1]["as_of"] + 1e-3) if is_opening_refresh else ts
    entry = dict(week=week, as_of=as_of, source_run=snapshot["run_id"], idol=snapshot["idol"], stats=stats,
                 assumptions=assumptions, challenge_items=list(equipped or ()))
    if isinstance(triggers, dict) and all(type(triggers.get(k)) is int and triggers[k] >= 0
                                          for k in ("slot1", "school_end", "every3")):
        entry["challenge_triggers"] = dict(triggers)
    elif week == 18 and equipped:
        # Preserve challenge_items so P-item exam effects are not wiped; Rust falls back
        # to planner_rival_prior when challenge_triggers is omitted.
        assumptions.append("missing_challenge_counts")
    if growth:
        entry["growth_pct"] = growth
    if week > 10:
        entry["midterm"] = dict(midterm)
        opening = next((p for p in prior if p["week"] == 10), None)
        if opening:
            entry["before_midterm"] = opening["stats"]
    deck_ctx = _deck_context(battle if screen == "lesson_or_exam" else None, fallback=deck_state)
    if deck_ctx:
        entry.update(deck_ctx)
    if is_opening_refresh:
        prev = prior[-1]
        if not any(
            entry.get(k) != prev.get(k)
            for k in ("deck", "drinks", "items", "extra_draw", "stamina", "max_stamina")
        ):
            return None
    return entry


def _context(snapshot):
    from gk.agent import growth, slot20
    reading = growth.validated(snapshot.get("growth_reading"), snapshot["idol"])
    equipped = list(snapshot.get("setup_challenge_equipped") or ())
    if not equipped:
        lbs = snapshot.get("last_battle_spec") or {}
        equipped = list(lbs.get("challenge_items") or ())
    if not equipped and isinstance(snapshot.get("items"), list):
        equipped = [it for it in snapshot["items"] if it in slot20.CHALLENGE_ITEMS]
    return (reading or {}).get("growth_pct"), equipped


def reconstruct(segments):
    """Yield only prefixes of history. Segment-end fields become usable on the next segment."""
    history, midterm, growth, equipped, triggers, deck_state = [], None, None, [], None, None
    stat_filter = StatFilter()
    for record in segments:
        events = record.get("history") or []
        for i, event in enumerate(events):
            # A multi-battle file stores only the last spec. Earlier handoffs
            # cannot be annotated with an exam that had not started.
            battle = None
            if event.get("screen") == "lesson_or_exam" and not any(
                    h.get("screen") == "lesson_or_exam" for h in events[i+1:]):
                battle = record.get("last_battle_spec")
            point = observation(event, record, history, midterm=midterm, growth=growth,
                                equipped=equipped, triggers=triggers, battle=battle,
                                deck_state=deck_state, stat_filter=stat_filter)
            if point:
                if history and history[-1]["week"] == point["week"]:
                    history.pop()
                history.append(point)
        yield record, history.copy()
        if _valid_result(record.get("midterm_result")):
            midterm = record["midterm_result"]
        triggers = record.get("challenge_triggers") or triggers
        seen_growth, seen_gear = _context(record)
        growth, equipped = seen_growth or growth, seen_gear or equipped
        seen_deck = _deck_context(record)
        if seen_deck:
            deck_state = seen_deck


def load_segments(data, run_id):
    root = runs_dir(data).resolve()
    def load(key):
        if not _valid_id(key):
            raise ValueError("invalid run ID")
        path = (root / (key+".json")).resolve()
        if path.parent != root:
            raise ValueError("run outside archive")
        row = json.loads(path.read_text())
        if row["run_id"] != key or row.get("dry_run") is not False:
            raise ValueError("invalid live archive")
        return row
    end = load(run_id)
    keys = [*end.get("campaign_sources", []), run_id]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate segment link")
    chain = [load(k) for k in keys[:-1]] + [end]
    for i, row in enumerate(chain):
        if (any(row.get(k) != end.get(k) for k in ("idol", "plan", "scenario", "difficulty"))
                or row.get("campaign_origin") not in (None, end.get("campaign_origin"))
                or i and (row.get("campaign_parent") not in (None, keys[i-1])
                          or row["started_at"] < chain[i-1]["updated_at"])):
            raise ValueError("unverified campaign lineage")
    return chain


def queue(r, state, data, event, *, battle=None, refresh_opening=False):
    """Capture before an activity. The worker cannot tap, alter a decision or block the action loop."""
    if state.dry_run or state.post_produce or not event or state.status != "running":
        return
    try:
        loop = asyncio.get_running_loop()
        identity = {key: getattr(state, key) for key in (
            "run_id", "campaign_origin", "idol", "scenario", "difficulty", "dry_run")}
        previous = getattr(state, "_weekly_inputs", state.weekly_forecasts)
        equipped = state.setup_challenge_equipped or (
            state.challenge_items() if callable(getattr(state, "challenge_items", None)) else ()
        )
        stat_filter = getattr(state, "_weekly_stat_filter", None)
        if stat_filter is None:
            stat_filter = StatFilter()
            state._weekly_stat_filter = stat_filter
        point = observation(event, identity, previous, midterm=state.midterm_result,
                            growth=(state.growth_reading or {}).get("growth_pct"),
                            equipped=equipped, triggers=state.challenge_triggers,
                            battle=battle, deck_state=_deck_context(state),
                            refresh_opening=refresh_opening, stat_filter=stat_filter)
        if not point:
            return
        state._weekly_inputs = [p for p in previous if p["week"] != point["week"]] + [point]
        pending = getattr(state, "_weekly_task", None)

        async def run():
            try:
                if pending is not None:
                    await pending
                value = await asyncio.to_thread(estimate, point, "live")
                if value is None:
                    return
                state.weekly_forecasts = merge(state.weekly_forecasts, [value])
                await asyncio.to_thread(write_saved, data, identity, state.weekly_forecasts)
                latest = getattr(state, "_weekly_payload", None)
                send = getattr(getattr(r, "service", None), "send", None)
                if latest and latest.get("active") and state.status == "running" and callable(send):
                    from gk.proto import envelope
                    await send(envelope("produce", dict(latest, weekly_forecasts=state.weekly_forecasts)))
            except Exception:
                log.exception("weekly forecast unavailable for W%s", point["week"])

        state._weekly_task = loop.create_task(run())
    except Exception:
        log.exception("weekly observation unavailable")
