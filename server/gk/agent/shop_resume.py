"""Rebuild a stopped shop only from an explicitly selected, unchanged chain of evidence."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from gk.agent import growth, produce as p
from gk.agent.scene import View, norm
from gk.exam import produce_master, resolve


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def scene(path):
    return View.parse(read(path)["payload"])


def shop_key(v: View):
    """Use only observed controls, tile readings, and their directly aligned price tags."""
    info = p.inspect_produce_screen(v)
    cs, hud = p.parse_consult_screen(v), p.parse_week_status(v)
    require(info.kind == "consult" and not info.danger.dangerous and info.danger.in_consult_shop
            and not v.dialog and not cs.selected_name and not cs.is_tokubetsu_shido
            and cs.exit_el and cs.confirm_el and cs.confirm_el.state == "dim"
            and cs.upgrade_el and cs.delete_el and cs.upgrade_el.state != "dim" and cs.delete_el.state != "dim"
            and cs.upgrade_cost and cs.delete_cost and cs.p_points == hud.p_points and hud.stamina is not None
            and hud.max_stamina is not None and cs.p_points is not None, "expected an idle, unselected 相談 shop")
    cards, drinks = _offers(v)
    require(len(cards) == len(drinks) == 4, "incomplete shop grid")
    return {"hp": hud.stamina, "max_hp": hud.max_stamina, "points": cs.p_points,
            "cards": [(c.name, c.price) for c in cards], "drinks": [(d.name, d.price) for d in drinks],
            "upgrade": cs.upgrade_cost, "delete": cs.delete_cost}


def _offers(v):
    offers = {"card": [], "drink": []}
    for tile in v.all("tile"):
        if tile.tile_class not in ("card", "drink") or not tile.text:
            continue
        x, y, w, h = tile.box
        below = [e for e in v.elements if x <= e.centre[0] <= x + w
                 and y+h <= e.centre[1] < y+1.5*h and e.kind in ("button", "text")]
        prices = [e for e in below if e.kind == "button" and re.fullmatch(r"[P?]?\d+", norm(e.text))]
        # OCR can separate the currency icon from sale numbers, or emit a plain text
        # price when the pill detector misses a faded/purchased (交換済) price tag.
        # Still require a single unambiguous numeric line strictly below this tile
        # and no competing non-icon button in the price strip.
        if not prices and all(norm(e.text) in ("", "P", "?") for e in below if e.kind == "button"):
            prices = [e for e in below if e.kind == "text" and re.fullmatch(r"[P?]?\d+", norm(e.text))]
        require(len(prices) == 1, "missing or ambiguous price for " + tile.text)
        raw = norm(prices[0].text).lstrip("P?")
        if len(raw) > 3:
            # A sale label must supply one unambiguous before/after pair.
            split = [(int(raw[:i]), int(raw[i:])) for i in range(2, len(raw) - 1)
                     if i <= 3 and len(raw) - i <= 3 and raw[i] != "0"
                     and int(raw[:i]) > int(raw[i:])]
            require(len(split) == 1 and any(norm(e.text).upper() == "SALE"
                    and x <= e.centre[0] <= x + w and y <= e.centre[1] <= y + 1.5*h
                    for e in v.elements), "unverified sale price")
            amount = split[0][1]
        else:
            amount = int(raw)
        require(amount > 0 and tile.state != "dim" and prices[0].state != "dim", "unavailable offer")
        name = resolve.canonical(tile.tile_class, tile.text)
        if tile.tile_class == "card" and any(x <= b.centre[0] <= x+w and y <= b.centre[1] <= y+h
                                              for b in v.all("badge")):
            name = name.rstrip("+") + "+"
        offers[tile.tile_class].append(p.OfferCandidate(name, tile.text, 1.0, tile.box, tile.centre,
                                                        tile, amount, tile.tile_class))
    for row in offers.values():
        row.sort(key=lambda el: el.point[0])
        require(len({c.name for c in row}) == len(row), "duplicate tile identity")
    return offers["card"], offers["drink"]


def price_restored_offers(key, v, cs):
    """Never retain a guessed inventory fallback price in the restored shop."""
    cs.cards, cs.drinks = [], []
    try:
        cards, drinks = _offers(v)
    except ValueError:
        return False
    if not cards and not drinks or cs.is_tokubetsu_shido:
        return False
    # A faded upgrade marker never authorizes buying the base version.
    cards = [c for c in cards if (c.name, c.price) in key["cards"]]
    if any((c.name, c.price) not in key["drinks"] for c in drinks):
        return False
    cs.cards, cs.drinks = cards, drinks
    return True


def _file(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    require(path.is_relative_to(root.resolve()) and path.suffix == ".json" and path.is_file(),
            "missing or invalid evidence file")
    return path


def build_receipt(archive: Path, run_ids: list[str], readings: list[str], stats: str) -> dict:
    """Record references and file digests. No mutable state or prior tap is accepted from the caller."""
    require(run_ids and len(set(run_ids)) == len(run_ids) and len(set(readings)) == len(readings) == 2,
            "need distinct run IDs and two independent shop observations")
    require(all(Path(i).name == i for i in run_ids), "invalid run ID")
    files = [_file(archive / "runs", i + ".json") for i in run_ids]
    files += [_file(archive / "reviews", i) for i in [*readings, stats]]
    return {"format": "produce-shop-v1", "runs": run_ids, "readings": readings, "stats": stats,
            "sha256": [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]}


def recover_archive(archive: Path, receipt: dict, idol: str, *, verify: Path | None = None):
    """Offline check. Reconstruct only linked segments of the same exact card and campaign."""
    info = p.exact_idol(idol)
    require(info, "specify an exact idol card ID or full name")
    ids = receipt["runs"]
    require(receipt == build_receipt(archive, ids, receipt["readings"], receipt["stats"]),
            "stale or changed shop receipt")
    logs = [read(_file(archive / "runs", i + ".json")) for i in ids]
    for i, (name, log) in enumerate(zip(ids, logs)):
        prior_idol = p.exact_idol(log["idol"])
        require(log["run_id"] == name and prior_idol and prior_idol.id == info.id and log["plan"] == info.plan
                and log["scenario"] == p.DEFAULT_SCENARIO and log["difficulty"] == p.DEFAULT_DIFFICULTY
                and not log["dry_run"] and not log.get("post_produce") and not log.get("memory_generated")
                and not log.get("final_rank") and log.get("history")
                and log["status"] in ("failed", "stopped", "guard_blocked"), "run identity mismatch")
        if not i:
            continue
        previous = logs[i-1]
        first, last = log["history"][0], previous["history"][-1]
        require(previous["updated_at"] <= log["started_at"] and previous["week"] == first["week"],
                "non-contiguous run history")
        if first.get("resume_lesson"):
            require(first["resume_lesson"] == previous["run_id"], "different lesson link")
        elif first["screen"] == last["screen"] == "week_schedule":
            require((last.get("recommendation") or {}).get("kind") == "class"
                    and (first.get("recommendation") or {}).get("kind") == "confirm_selected"
                    and last.get("planned_tap") and first.get("planned_tap"), "unlinked class")
        else:
            require(first["screen"] == last["screen"] == "lesson_or_exam"
                    and log["last_battle_spec"]["turn_type"] == previous["last_battle_spec"]["turn_type"],
                    "unlinked lesson")
    saved = logs[-1]
    state = p.ProduceState.from_dict(saved)
    require(state.status == "stopped", "expected a stopped segment")
    schedule = [e for e in saved["history"] if e["screen"] == "week_schedule"]
    require(len(schedule) >= 2 and [e["recommendation"]["kind"] for e in schedule[-2:]] == ["consult", "confirm_selected"]
            and all(e["week"] == state.week and e.get("planned_tap") for e in schedule[-2:])
            and schedule[-2]["planned_tap"]["label"] == "相談"
            and all(e["screen"] in ("popup_reward", "unknown") for e in saved["history"][saved["history"].index(schedule[-1])+1:]),
            "expected confirmed shop entry with no intervening decisions")
    reviews = archive / "reviews"
    first, last = (scene(_file(reviews, i)) for i in receipt["readings"])
    require(saved["updated_at"] <= first.ts < last.ts, "stale shop observations")
    shop = shop_key(last)
    require(shop == shop_key(first), "shop changed between observations")
    require((shop["hp"], shop["max_hp"], shop["points"]) == (state.stamina, state.max_stamina, state.p_points),
            "saved stamina or points disagree")
    if verify:
        require(shop == shop_key(scene(verify)), "new shop does not match the archived one")
    pre = scene(_file(reviews, receipt["stats"]))
    stats = p.parse_week_status(pre)
    require(saved["started_at"] <= pre.ts <= schedule[-2]["ts"] and stats.p_points == state.p_points
            and all(0 < (stats.stats.get(k) or 0) <= cap for k, cap in p.LEGEND_STAT_CAPS.items()),
            "invalid stat capture")
    original = dict(state.stats)
    for key in state.stats:
        state.stats[key] = max(state.stats[key], stats.stats[key])
    hits = 0
    school_weeks = set(state.school_weeks)
    for log in logs:
        for e in log["history"]:
            if not e.get("planned_tap"):
                continue
            rec = e.get("recommendation") or {}
            if e["screen"] == "week_schedule" and rec.get("kind") == "confirm_selected":
                if (produce_master.week_schedule(e["week"]) or {}).get("steps") == ["school"]:
                    school_weeks.add(e["week"])
            if (rec.get("action") == "confirm_card" and rec.get("pick")) or rec.get("acquired_card"):
                hits += 1
    require(len(state.deck) < 17 and not state.consult_delete_count
            and hits >= state.challenge_triggers.get("cards_acquired", 0) and not state.challenge_triggers.get("slot1"),
            "cannot infer 17-card activation history")
    state.school_weeks = []
    state.challenge_triggers = {}
    for week in sorted(school_weeks):
        state.week = week
        state.note_school_week()
    state.week = saved["week"]
    for _ in range(hits):
        state.note_card_acquired()
    if not state.campaign_origin and logs[0]["history"][0].get("week") == 1:
        # Old archives predate campaign_origin. Use only a verified chain from the start.
        state.campaign_origin = ids[0]
    state.clear_consult_visit()
    state.growth_reading = growth.validated(saved.get("growth_reading"), state.idol)
    return state, shop, {"sources": ids, "recorded_stats": original, "observed_stats": stats.stats,
                         "stat_read": receipt["stats"], "receipt": receipt,
                         "uncertainty": "Tracked deck may include temporary cards. Re-read piles before relying on counts. "
                                        "Challenge counts are estimates from the saved controller events."}


def validate_resume(data_dir: Path, target: p.ProduceState, name: str, views: tuple[View, View]):
    """Require the latest real campaign and two new independent observations before restoring anything."""
    archive = data_dir / "produce"
    require(Path(name).name == name, "invalid receipt filename")
    receipt = read(_file(archive / "reviews", name))
    state, shop, evidence = recover_archive(archive, receipt, target.idol)
    require((target.scenario, target.difficulty, target.plan) == (state.scenario, state.difficulty, state.plan),
            "incompatible scenario, difficulty or plan")
    latest = max((f for f in (archive / "runs").glob("*.json") if not read(f).get("dry_run", True)),
                 key=lambda f: read(f)["started_at"])
    require(latest.stem == state.run_id, "newer live segment exists")
    before = scene(_file(archive / "reviews", receipt["readings"][-1]))
    now = time.time()
    require(before.ts < views[0].ts < views[1].ts <= now and max(target.started_at, now - 30) <= views[0].ts,
            "fresh shop observations required")
    eligible = set(shop["cards"])
    for v in views:
        observed = shop_key(v)
        # Every base identity, slot and price must still match. A missed +
        # excludes just that card from consideration for the whole visit.
        for (item, price), (expected, cost) in zip(observed["cards"], shop["cards"], strict=True):
            require(price == cost and item in (expected, expected.removesuffix("+")), "shop card changed")
        eligible.intersection_update(observed["cards"])
        require({**observed, "cards": shop["cards"]} == shop, "shop or balance changed")
        held = p.extract_bottom_bar_drinks(v)
        require(not held or held == state.drinks, "held drinks changed")
    for key in ("campaign_origin", "midterm_result", "week", "weeks_to_exam", "weeks_remaining", "stats", "stat_weights", "stamina", "max_stamina",
                "p_points", "deck", "drinks", "items", "setup_challenge_equipped", "growth_reading",
                "challenge_triggers", "school_weeks", "custom_cards", "rest_weeks", "consult_upgrade_count",
                "consult_delete_count"):
        setattr(target, key, getattr(state, key))
    target.restored_shop = {**shop, "cards": [card for card in shop["cards"] if card in eligible]}
    evidence["excluded_cards"] = [name for name, cost in shop["cards"] if (name, cost) not in eligible]
    return evidence
