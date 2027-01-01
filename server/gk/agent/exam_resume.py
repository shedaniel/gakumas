"""Verify a specifically named interrupted Produce exam before planning any play."""
from __future__ import annotations

import json
import time
import re
import asyncio
from pathlib import Path

from gk.agent import battle_targets, ocr_norm, pile_scan, road
from gk.agent.scene import El, View, norm
from gk.config import runs_dir
from gk.exam import produce_master, resolve


def identify(idol, schedule, remaining, *, bonus=None):
    """Resolve a real schedule, never the preceding guessed event week."""
    heading = norm(schedule.get("heading", ""))
    if "中間試験" in heading and "最終試験" in heading:
        raise ValueError("contradictory schedule title")
    current = schedule.get("current")
    if not remaining or remaining < 0 or (current is not None and current <= 0):
        raise ValueError("unreadable turn count")
    kind = produce_master._rust_master().schedule_exam_kind(
        idol, heading, current, remaining,
        {int(k): road.normalise(t) for k, t in schedule["events"].items()})
    specs = [produce_master.exam_spec(k, idol=idol) for k in ("midterm", "final")]
    if bonus is not None:
        # An extended total alone cannot distinguish a midterm from a final.
        saved_spec = bonus.spec
        expected_mults = bonus.mults or saved_spec["mults"]
        spec = next((s for s in specs if s and s.kind == kind), None)
        if (not spec or not current or current + remaining - 1 != bonus.snapshot["state"]["max_turns"]
                or not any(title in heading for title in ("中間試験", "最終試験"))
                or any(saved_spec.get(k) != getattr(spec, k) for k in (
                    "kind", "week", "turns", "rank_threshold", "criteria", "battle_config_id",
                    "audition_difficulty_id"))
                or schedule["pass_rank"] != spec.rank_threshold
                or schedule["pct"] != {k: round(expected_mults[k] * 100) for k in spec.criteria}):
            raise ValueError("inconsistent bonus exam schedule")
        return spec
    possible = [s for s in specs if s and 0 < remaining <= s.turns and (not current or current+remaining == s.turns+1)]
    if kind:
        possible = [s for s in possible if s.kind == kind]
    elif not current:
        raise ValueError("schedule lacks title, matching events or current turn")
    if len(possible) != 1:
        raise ValueError("inconsistent exam schedule")
    return possible[0]


def entry(data_dir, state, source):
    if not source or Path(source).name != source:
        raise ValueError("invalid exam checkpoint")
    saved = json.loads((runs_dir(data_dir) / (source + ".json")).read_text())
    event = saved["history"][-1]
    if (saved.get("dry_run", True) or saved["status"] not in ("failed", "stopped")
            or not state.campaign_origin or saved.get("campaign_origin") != state.campaign_origin
            or any(saved[k] != getattr(state, k) for k in ("scenario", "difficulty", "idol", "plan"))
            or event["screen"] != "lesson_or_exam" or event.get("planned_tap")
            or event["recommendation"]["action"] != "handoff_battle"
            or saved["last_battle_spec"]["kind"] not in ("midterm", "final")):
        raise ValueError("no matching interrupted exam")
    return saved


def full_score(frame, view):
    layout=battle_targets.exam_regions(frame)
    if not layout or "score" not in layout[0] or view.dialog:
        return None
    x,y,w,h=layout[0]["score"][:4]
    height,width=frame.shape[:2]
    scores=[]
    for e in view.all("text"):
        if (x-.1*w<=e.centre[0]*width<=x+w and y<=e.centre[1]*height<=y+h
                and e.box[0]*width>=x-.18*w and (e.box[0]+e.box[2])*width<=x+1.15*w
                and re.fullmatch(r"\d{1,6}|\d{1,3}[,.]\d{3}",norm(e.text))):
            scores.append(int(re.sub(r"[,.]","",norm(e.text))))
    return scores[0] if len(scores)==1 else None


async def steady_exam(r, names, previous=None):
    """Allow the schedule animation to settle and normalize exact master aliases."""
    deadline = time.monotonic() + (15 if previous else 8)
    hud = {}
    # read_hud grabs the live frame on every iteration, never a stored scene.
    while time.monotonic() < deadline:
        captured = time.time()
        hud = await road.read_hud(r, names)
        if captured <= getattr(r,"tapped_at",0):
            await asyncio.sleep(.16)
            continue
        if (hud.get("turns_left") and hud.get("skip") and not hud.get("select")
                and hud.get("score") is None and hud.get("frame") is not None):
            raw = await asyncio.to_thread(r.service.reader,hud["frame"])
            hud["score"] = full_score(hud["frame"], View.parse({**raw,"ts":captured}))
        if (hud.get("turns_left") and hud.get("skip") and not hud.get("select")
                and hud.get("hp") is not None and hud.get("score") is not None):
            hand_ready = bool(hud.get("hand"))
            if not hand_ready:
                hand_ready = bool(hud.get("empty_hand")) or (
                    r is not None and await road.empty_hand(r, frame=hud.get("frame"))
                )
                if hand_ready:
                    hud["empty_hand"] = True
            if hand_ready and (
                    not previous or (all(hud[k] == previous[k] for k in ("turns_left", "hp", "score"))
                    and [resolve.card_key(n) for n, _ in hud["hand"]]
                    == [resolve.card_key(n) for n, _ in previous["hand"]])):
                return hud
        await asyncio.sleep(.33 if previous else .16)
    keys = ("turns_left", "hp", "score", "hand", "select", "skip")
    reads = [{k: row.get(k) for k in keys} for row in (previous or {}, hud)]
    raise ValueError(f"unresolved exam HUD: expected vs observed {reads}")


def tooltip_titles(frame, view, panel):
    """Card titles overlapping the tooltip header band, including vertically merged OCR boxes."""
    left, top, w, _ = panel
    h_img, w_img = frame.shape[:2]
    return {
        road._norm_card_key(e.text) for e in view.elements
        if left < e.centre[0] * w_img < left + w
        and ((top < e.centre[1] * h_img < top + .10 * w)
             or (e.box[1] * h_img < top + .10 * w
                 and top < (e.box[1] + e.box[3]) * h_img < top + .12 * w))
    } - {""}


def preview(frame, view, deck):
    """Recognize a lifted card using its tooltip, actual slot marker and the saved deck."""
    panel = battle_targets.tooltip(frame)
    if not panel or view.dialog or not road.battle_skip_button(view):
        return None
    left, top, w, _ = panel
    candidates = tooltip_titles(frame, view, panel)
    owned = {resolve.card_key(n) for n in deck}
    matches = candidates & owned
    marker = battle_targets.selected_card(frame, None)
    if not marker:
        return None
    if not matches:
        # A temporary enhancement can exist only in this battle. Require
        # the same exact upgraded title both in the sheet and on its own strip.
        for e in view.elements:
            card = resolve.rules_canonical("card", e.text)
            if (card and card.endswith("+") and card in candidates and card[:-1] in owned
                    and abs(e.centre[0]*frame.shape[1]-marker[0]) < .10*w
                    and e.centre[1]*frame.shape[0] > marker[1]):
                matches.add(card)
    if not matches:
        # A temporary upgrade badge can hide the small strip title. The raised
        # tile must still identify the same base. Require the exact upgraded
        # tooltip plus its complete matching effect lines before a replan.
        from gk.exam import rulelang
        height, width = frame.shape[:2]
        on_slot = [e for e in view.all("tile") if e.tile_class == "card"
                   and abs(e.centre[0]*width-marker[0]) < .10*w
                   and e.box[1]*height < marker[1] < (e.box[1]+e.box[3])*height]
        for candidate in candidates:
            info = rulelang.card_db().get(candidate) or {}
            base = candidate.removesuffix("+")
            if (not candidate.endswith("+") or not info.get("upgraded") or base not in owned
                    or len(on_slot)!=1):
                continue
            seen = on_slot[0]
            if seen.text:
                if resolve.card_key(seen.text).removesuffix("+")!=base:
                    continue
            else:
                # A support badge can occlude the strip. Exact tooltip evidence
                # then also needs a raised tile and a co-located selection label.
                peer = [t for t in view.all("tile") if t.tile_class=="card" and t!=seen
                        and .8*seen.box[2]<t.box[2]<1.2*seen.box[2]]
                labels = [e for e in view.all("text") if e.text in ("SELECT","SELEC","SELEC1")
                          and abs(e.centre[0]-seen.centre[0])<.4*seen.box[2]
                          and 1 < (e.centre[1]-seen.box[1])/seen.box[3] < 1.4]
                if not peer or len(labels)!=1 or any(t.box[1]<=seen.box[1]+.04*seen.box[3] for t in peer):
                    continue
            expected = [norm(t) for t in info.get("source_text",[]) if t]
            effects = [norm(e.text) for e in sorted(view.all("text"),key=lambda e:e.centre[1])
                       if left < e.centre[0]*width < left+w and top+.10*w < e.centre[1]*height < top+panel[3]]
            if len(expected)>=2 and all(effects.count(t)==1 for t in expected):
                matches.add(candidate)
    if not matches:
        # A crowded hand may have no detected card tile. Require independently
        # anchored marker, matching visible title prefix, complete upgraded
        # effect rows and an independently recognized selection label.
        from gk.exam import rulelang
        body = [norm(e.text) for e in view.all("text") if left<e.centre[0]*frame.shape[1]<left+w
                and top+.10*w <e.centre[1]*frame.shape[0]<top+panel[3]]
        nearby = [e for e in view.elements if e.centre[1]*frame.shape[0]>marker[1]
                  and abs(e.centre[0]*frame.shape[1]-marker[0])<.19*w]
        signals = [e for e in nearby if re.fullmatch("SELE[A-Z0-9]{1,2}",norm(e.text))]
        for key in candidates:
            info=rulelang.card_db().get(key) or {}
            effects=[norm(t) for t in info.get("source_text",[]) if t]
            if (not info.get("upgraded") or key.removesuffix("+") not in owned or len(signals)!=1
                    or len(effects)<2 or not all(body.count(t)==1 for t in effects)):
                continue
            if any(e.text and norm(key).startswith(norm(e.text)) and e.centre[1]<signals[0].centre[1] for e in nearby):
                matches.add(key)
    if not matches:
        # The upgrade badge can bisect the lifted title into two OCR fragments.
        # Require an exact known title on the detail, SELECT in the same slot,
        # and a distinct name prefix and upgraded suffix on the raised card.
        def xy(e):
            return e.centre[0]*frame.shape[1], e.centre[1]*frame.shape[0]
        labels = [e for e in view.elements if e.text == "SELECT"
                  and abs(xy(e)[0]-marker[0]) < .10*w and xy(e)[1] > marker[1]]
        if len(labels) == 1:
            sx, sy = xy(labels[0])
            parts = sorted((xy(e)[0], e.text) for e in view.elements
                           if e.kind in ("text", "button") and e.text
                           and abs(xy(e)[0]-sx) < .18*w and 0 < sy-xy(e)[1] < .09*w)
            if len(parts) == 2 and parts[0][0] < sx < parts[1][0]:
                prefix, suffix = (part[1] for part in parts)
                for key in candidates:
                    name = resolve.rules_canonical("card", key)
                    if (name and name.endswith("+") and name[:-1] in owned
                            and len(prefix) >= 2 and len(suffix) >= 3 and suffix.endswith("+")
                            and name.startswith(prefix) and name.endswith(suffix)
                            and abs(len(name)-len(prefix)-len(suffix)) <= 2):
                        matches.add(name)
    if len(matches) != 1:
        return None
    title = matches.pop()
    # SELECT may OCR as SELEC1. The independent geometric detector already
    # requires a unique, lifted orange marker below the verified title panel.
    if marker:
        return title, marker[0]
    return None


def drink_cancel(view, name):
    if not road._drink_modal_matches(view, name):
        return None
    labels = [norm(e.text) for e in view.elements]
    close = road._drink_modal_close_btn(view)
    if not close or close.state != "secondary" or norm(close.text) not in ("キャンセル", "Xキャンセル", "×キャンセル"):
        return None
    if any(road._is_drink_header(e.text, "Pドリンク使用確認") for e in view.elements):
        if (not road._drink_button(view, "決定") or "体力が最大のため効果が発動しません。" not in labels
                or not any(lbl in ("実行しますか?", "実行しますか？") for lbl in labels)):
            return None
    elif not road._drink_button(view, "使う") or "決定" in labels:
        return None
    return close


def interrupted_drink(data, source, saved):
    from gk.agent import produce as p

    path = data / "produce/evidence" / source / "events.jsonl"
    last = scene = detail = None
    with path.open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                scene = row["scene"]
            elif row["event"] == "input":
                last, detail = row, scene
                scene = None
    if (not last or not detail or not scene or last.get("scene_ts") != detail["ts"]
            or (last.get("target") or {}).get("text") != "使う"):
        raise ValueError("missing interrupted drink input")
    matches = [name for name in set(saved["drinks"]) if road._drink_modal_matches(p._as_view(detail), name)
               and drink_cancel(p._as_view(scene), name)]
    if len(matches) != 1:
        raise ValueError("ambiguous interrupted drink")
    return matches[0]


def is_open_drink_modal(view: View) -> bool:
    """True when `view` displays an open `Pドリンク使用確認` or `Pドリンク詳細` modal."""
    return (
        any(road._is_drink_header(e.text, "Pドリンク使用確認") for e in view.elements)
        or road._drink_button(view, "使う") is not None
    )


def _resolve_interrupted_drink(
    data_dir: Path,
    source: str,
    saved: dict,
    view: View,
    *,
    require_evidence: bool,
) -> str:
    """Identify the single interrupted P-drink whose modal is open, fail-closed."""
    evidence_path = data_dir / "produce/evidence" / source / "events.jsonl"
    if require_evidence or evidence_path.is_file():
        return interrupted_drink(data_dir, source, saved)
    matches = [name for name in set(saved.get("drinks") or ()) if drink_cancel(view, name)]
    if len(matches) != 1:
        raise ValueError("ambiguous interrupted drink")
    return matches[0]


async def cancel_interrupted_drink(
    r,
    data_dir: Path,
    state,
    guard,
    source: str,
    saved: dict,
    first: View,
    *,
    hud_ready,
    require_evidence: bool = True,
) -> tuple[View, El] | None:
    """Verify and dismiss an open `Pドリンク詳細` / `Pドリンク使用確認` modal on battle resume.

    Never taps `使う` or `決定`. In `dry_run` mode, returns `(verified_view, cancel_btn)`
    without tapping; in live mode, taps `キャンセル` and returns `None`.
    """
    from gk.agent import produce as p

    name = _resolve_interrupted_drink(data_dir, source, saved, first, require_evidence=require_evidence)
    for _ in range(2):
        second = await r.scene(lambda v: v.ts > first.ts, what="verify interrupted drink")
        close = drink_cancel(second, name)
        if (not close or not drink_cancel(first, name) or guard.classify(second).dangerous
                or bool(road._drink_button(first, "決定")) != bool(road._drink_button(second, "決定"))):
            raise ValueError("unverified drink review")
        if state.dry_run:
            return second, close
        await p.guarded_tap(
            r, guard, second, close, "cancel interrupted P-drink review",
            capability={"kind": "cancel"}, lease="in_produce",
            state=state, data_dir=data_dir, allow_cancel=True,
        )
        if not road._drink_button(second, "決定"):
            break
        first = await r.scene(
            lambda v: v.ts > second.ts and not road._drink_button(v, "決定")
            and (drink_cancel(v, name) or hud_ready(v)),
            what="drink detail or battle HUD",
        )
        if not drink_cancel(first, name):
            break
    return None


def same_exam_inventory(data, saved, count):
    """Permit closure only, never restore cards from a count or trust a cached deck."""
    import hashlib

    parent = saved.get("campaign_parent")
    if (not parent or Path(parent).name != parent or saved["history"][0].get("resume_exam") != parent):
        return False
    prior = json.loads((runs_dir(data) / (parent + ".json")).read_text())
    kind = saved["last_battle_spec"]["kind"]
    if (prior["campaign_origin"] != saved["campaign_origin"] or prior["idol"] != saved["idol"]
            or prior["last_battle_spec"]["kind"] != kind or prior["status"] != "failed"):
        return False
    with (data / "produce/evidence" / parent / "events.jsonl").open() as stream:
        refs = [row for row in map(json.loads, stream) if row["event"] == "trace_digest"
                and row["file"].endswith(".config.json") and f"-produce-{kind}-" in row["file"]]
    if len(refs) != 1 or Path(refs[0]["file"]).name != refs[0]["file"]:
        return False
    raw = (data / "road/traces" / refs[0]["file"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != refs[0]["sha256"]:
        return False
    cfg = json.loads(raw)
    read = cfg["deck_read"]
    return (cfg["idol"] == saved["idol"] and read["complete"] and read["opening"]
            and read["observed"] == read["counts"] and read["source"] == "piles"
            and count == read["tab_count"] == read["observed_count"] == len(cfg["deck"]))


def _exam_trace_windows(data_dir: Path, state, saved: dict) -> list[tuple[float, float]]:
    """Return `(started_at, updated_at)` windows for contiguous interrupted exam segments."""
    spec = saved.get("last_battle_spec") or {}
    windows: list[tuple[float, float]] = []
    for segment in reversed(state.campaign_sources or [saved["run_id"]]):
        if not segment or Path(segment).name != segment:
            break
        run = json.loads((runs_dir(data_dir) / (segment + ".json")).read_text())
        prior = run.get("last_battle_spec") or {}
        if (
            run.get("run_id") != segment
            or run.get("campaign_origin") != state.campaign_origin
            or run.get("idol") != state.idol
            or run.get("dry_run", True)
            or run.get("status") not in ("failed", "stopped")
            or not run.get("history")
            or run["history"][-1].get("screen") != "lesson_or_exam"
            or any(prior.get(k) != spec.get(k) for k in ("kind", "week", "battle_config_id", "audition_difficulty_id"))
        ):
            break
        windows.append((float(run["started_at"]), float(run["updated_at"])))
    return windows


async def verify(r, data_dir, state, guard, source, *, initial: View | None = None):
    from gk.agent import campaign_state, produce as p

    if campaign_state.restore(data_dir, state, expected_id=source, interrupted_battle=True) != source:
        raise ValueError("exam checkpoint superseded")
    saved = entry(data_dir, state, source)
    first = initial if initial is not None else await r.scene(
        lambda v: v.ts >= state.started_at, what="verify interrupted exam",
    )
    close = p._interrupted_inventory_close(first)
    if is_open_drink_modal(first):
        if await cancel_interrupted_drink(
            r, data_dir, state, guard, source, saved, first,
            hud_ready=lambda v: bool(p.parse_battle_hud(v).get("is_exam_cue")),
            require_evidence=True,
        ) is not None:
            return None
    elif close:
        second = await r.scene(lambda v: v.ts > first.ts, what="verify exam inventory")
        close = p._interrupted_inventory_close(second)
        count = pile_scan.tab_count(first)
        if (not close or not count or count != pile_scan.tab_count(second) or second.ts <= first.ts
                or (count < len(state.deck) and not same_exam_inventory(data_dir, saved, count))
                or guard.classify(second).dangerous):
            raise ValueError("unverified or changed inventory")
        if state.dry_run:
            return None
        await p.guarded_tap(r, guard, second, close, "close verified interrupted exam inventory",
                            capability={"kind": "cancel"}, lease="in_produce",
                            dry_run=False, state=state, data_dir=data_dir)
    elif battle_targets.is_battle_pile_picker(first):
        from gk.agent.actions import Failed

        if first.dialog or guard.classify(first).dangerous:
            raise ValueError("unsafe pile picker modal")
        windows = _exam_trace_windows(data_dir, state, saved)
        if not windows:
            raise ValueError("no matching exam trace window for pile picker")
        r.exam_trace_windows = windows
        try:
            recovered = await road._maybe_recover_open_pile_picker(
                r,
                saved["last_battle_spec"],
                road.load_cards(),
                budget=float(r.args.get("think") or 1.0),
                guard=guard,
                is_lesson=False,
                view=first,
                dry_run=state.dry_run,
            )
        except Failed as exc:
            raise ValueError(str(exc)) from exc
        if not recovered:
            raise ValueError("unverified exam pile picker modal")
        if state.dry_run:
            return None
        r.road_resumed = True
    elif road.status_overlay_close(first, await r.frame()):
        second = await r.scene(lambda v: v.ts > first.ts, what="verify interrupted exam status")
        close = road.status_overlay_close(second, await r.frame())
        if not close or guard.classify(second).dangerous:
            raise ValueError("unverified status overlay")
        if state.dry_run:
            return None
        await p.guarded_tap(r, guard, second, close, "close verified interrupted exam status",
                            capability={"kind": "cancel"}, lease="in_produce",
                            dry_run=False, state=state, data_dir=data_dir)
    elif first.dialog or guard.classify(first).dangerous or not p.parse_battle_hud(first).get("is_exam_cue"):
        raise ValueError("not an exam or its inventory")
    r.road_produce, r.road_lesson = True, None
    if state.deck:
        r.road_tracked_deck = list(state.deck)
    returned = await r.scene(lambda v: not v.dialog and p.parse_battle_hud(v).get("is_exam_cue")
                  and not guard.classify(v).dangerous, what="returned exam HUD")
    if state.dry_run:
        return None
    names = sorted(road.load_cards())
    frame = await r.frame()
    if battle_targets.tooltip(frame):
        lifted = preview(frame, returned, state.deck)
        if not lifted:
            raise ValueError("unverified preview on exam entry")
        fresh = await r.scene(lambda v: v.ts > returned.ts, what="matching selected card")
        other = preview(await r.frame(), fresh, state.deck)
        if (not other or other[0] != lifted[0] or abs(other[1]-lifted[1]) > frame.shape[1]*.04
                or guard.classify(fresh).dangerous):
            raise ValueError("exam card preview changed")
        await road._deselect_lift(r)
        await asyncio.sleep(.45)
        r.verified_preview = other
    hud = await steady_exam(r, names)
    sched = await road.read_schedule(r, hud["turns_left"])
    prior = saved.get("last_battle_spec")
    after = await steady_exam(r, names, hud)
    bonus = None
    if prior and sched["current"] and sched["current"] + after["turns_left"] - 1 > prior["turns"]:
        from gk.agent import exam_checkpoint

        bonus = exam_checkpoint.verify_bonus(
            data_dir, road.current_battle(r), (state.campaign_origin, state.campaign_sources),
            source, state.idol, prior, sched, hud, after)
    spec = identify(state.idol, sched, after["turns_left"], bonus=bonus)
    week = saved["week"]
    if (week not in (spec.week - 1, spec.week) or
            spec.kind == "midterm" and (state.midterm_result or state.retry_entry)):
        raise ValueError(f"schedule {spec.kind} conflicts with checkpoint week {week}")
    r.verified_exam_bonus = bonus
    state.week, state.stamina = spec.week, after["hp"]
    state.weeks_to_exam = 0
    state.weeks_remaining = state.total_weeks - spec.week
    state.last_battle_spec = None
    r.verified_exam_hud = after
    r.verified_exam = (spec.kind, sched, after["turns_left"])
    await r.step(f"verified {spec.kind} schedule: W{spec.week}, {after['turns_left']} remaining, HP {state.stamina}")
    return await r.scene(lambda v: not v.dialog and p.parse_battle_hud(v).get("is_exam_cue")
                         and not p._parse_battle_mode(v, state)[0]
                         and p.inspect_produce_screen(v, guard=guard).kind == "lesson_or_exam",
                         what="verified exam handoff")
