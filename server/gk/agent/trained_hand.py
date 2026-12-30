"""Link an earned training effect to a physical hand slot using a live preview."""
from __future__ import annotations

import asyncio
import re
import time

import numpy as np

from gk.agent import battle_targets, ocr_norm
from gk.agent.actions import Failed
from gk.agent.scene import View, norm
from gk.agent.timing import clock
from gk.exam import customs, instances, resolve, sim


class CardReadMismatch(Failed):
    """The proof for this card failed before play; the hand needs to be read again."""
    def __init__(self,name,x,detail="training preview mismatch"):
        super().__init__(detail)
        self.name,self.x=name,x


class UnreadablePreview(CardReadMismatch):
    """Both reads of the same lifted copy failed to establish its effects."""


def training_suffix(name, title, record):
    """The extra blue plus is eligible only for a known master edit, never as a general alias."""
    return (name.endswith("+") and resolve.card_key(title or "") == name + "+"
            and record.get("source") == "master" and not record.get("unresolved")
            and not resolve.rules_canonical("card", name + "+"))


def battle_score(name, record, text):
    """Only one score parameter gain can vary. Costs, added clauses and durations stay literal."""
    expected = customs.card_lines(name, record)
    scores = [m.group(0) for line in expected for m in re.finditer(r"パラメータ[+]\d+", customs.key(line))]
    if len(scores) != 1 or any(e["kind"] == "add" and scores[0] in customs.key(e["to"])
                               for e in record["effects"]):
        return None
    pattern = re.escape(customs.key("".join(expected))).replace(
        re.escape(scores[0]), r"パラメータ\+([1-9][0-9]{0,3})", 1)
    match = re.fullmatch(pattern, customs.key(text))
    return int(match[1]) if match else None


def battle_buff_gain(name, record, text):
    """A marked (blue '+') non-score card can grow one existing buff gain (+N) in battle."""
    expected = customs.card_lines(name, record)
    gains = [
        (m.group(0), m.group(1), int(m.group(2)))
        for line in expected
        for m in re.finditer(r"(集中|好印象|やる気|元気|全力値)\+(\d+)", customs.key(line))
    ]
    if len(gains) != 1 or any(
        e["kind"] == "add" and gains[0][0] in customs.key(e["to"])
        for e in record["effects"]
    ):
        return None
    token, stat, base = gains[0]
    pattern = re.escape(customs.key("".join(expected))).replace(
        re.escape(token), rf"{re.escape(stat)}\+([1-9][0-9]{{0,3}})", 1
    )
    match = re.fullmatch(pattern, customs.key(text))
    if not match:
        return None
    val = int(match[1])
    return val if val > base else None


def battle_pct_score(name, record, text):
    """A marked (blue '+') Logic/percentage card can grow one existing `%分パラメータ上昇` in battle."""
    expected = customs.card_lines(name, record)
    pcts = [
        (m.group(0), m.group(1), int(m.group(2)))
        for line in expected
        for m in re.finditer(r"(好印象|やる気|元気|集中)の(\d+)%分パラメータ上昇", customs.key(line))
    ]
    if len(pcts) != 1 or any(
        e["kind"] == "add" and pcts[0][0] in customs.key(e["to"])
        for e in record["effects"]
    ):
        return None
    token, stat, base = pcts[0]
    pattern = re.escape(customs.key("".join(expected))).replace(
        re.escape(token), rf"{re.escape(stat)}の([1-9][0-9]{{0,3}})%分パラメータ上昇", 1
    )
    match = re.fullmatch(pattern, customs.key(text))
    if not match:
        return None
    val = int(match[1])
    return val if val > base else None


def battle_reduced_stamina(name, record, text):
    """A marked (blue '+') card can have its stamina cost reduced in battle while all other lines stay literal."""
    expected = customs.card_lines(name, record)
    costs = [
        (m.group(0), int(m.group(1)))
        for line in expected
        for m in re.finditer(r"体力消費(\d+)", customs.key(line))
    ]
    if len(costs) != 1 or any(
        "体力消費" in customs.key(e.get("line", "")) or "体力消費" in customs.key(e.get("to", ""))
        for e in record["effects"]
    ):
        return None
    token, base = costs[0]
    pattern = re.escape(customs.key("".join(expected))).replace(
        re.escape(token), r"体力消費([0-9]{1,2})", 1
    )
    match = re.fullmatch(pattern, customs.key(text))
    if not match:
        return None
    val = int(match[1])
    return val if 0 <= val < base else None


def battle_ordinary_growth(name, record, text):
    """A marked (blue '+') ordinary copy can grow in battle along one axis while remaining
    strictly distinguishable from the trained variant."""
    from gk.exam import rulelang

    entry = rulelang.card_db().get(name)
    if not entry:
        return False
    base_lines = entry.get("source_text") or []
    base_key = customs.key("".join(base_lines))
    custom_key = customs.key("".join(customs.card_lines(name, record)))
    text_key = customs.key(text)
    if not base_key or not custom_key or base_key == custom_key or text_key in (base_key, custom_key):
        return False

    # (regex_in_base, replacement_template, increasing?)
    axes = (
        (r"(好印象|やる気|元気|集中)の(\d+)%分パラメータ上昇", lambda m: rf"{re.escape(m.group(1))}の([1-9][0-9]{{0,3}})%分パラメータ上昇", True, 2),
        (r"(集中|好印象|やる気|元気|全力値)\+(\d+)", lambda m: rf"{re.escape(m.group(1))}\+([1-9][0-9]{{0,3}})", True, 2),
        (r"パラメータ\+(\d+)", lambda _m: r"パラメータ\+([1-9][0-9]{0,3})", True, 1),
        (r"体力消費(\d+)", lambda _m: r"体力消費([0-9]{1,2})", False, 1),
    )
    for rx, repl_fn, increasing, val_group in axes:
        found = [m for line in base_lines for m in re.finditer(rx, customs.key(line))]
        if len(found) != 1:
            continue
        m = found[0]
        base_val = int(m.group(val_group))
        pattern = re.escape(base_key).replace(re.escape(m.group(0)), repl_fn(m), 1)
        match = re.fullmatch(pattern, text_key)
        if not match:
            continue
        val = int(match.group(1))
        if increasing:
            if val <= base_val:
                continue
        else:
            if not (0 <= val < base_val):
                continue
        # If the trained copy edits the exact same axis, require the observed value to lie
        # strictly between base and trained so a battle-grown trained copy can never collide.
        custom_match = re.fullmatch(pattern, custom_key)
        if custom_match:
            custom_val = int(custom_match.group(1))
            if increasing:
                if not (base_val < val < custom_val):
                    continue
            else:
                if not (custom_val < val < base_val):
                    continue
        return True
    return False


_JP_CHAR_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def is_tooltip_icon_glyph(el, peers) -> bool:
    """True for a stat/buff icon glyph aligned to the left of Japanese effect text inside a tooltip.

    Handles both standard OCR text glyphs (via `ocr_norm.is_aligned_icon_glyph`) and
    detector-misclassified `button` icon badges (e.g. blue 元気 diamond read as `'C'`)
    whose bounding box can overlap the left edge of the Japanese effect line.
    Never strips digits, '+'/'-' signs, or Japanese text.
    """
    if ocr_norm.is_aligned_icon_glyph(el, peers):
        return True
    if el.kind not in ("button", "text"):
        return False
    tok = norm(el.text)
    if not (1 <= len(tok) <= 2):
        return False
    is_single_letter = len(tok) == 1 and tok.isascii() and tok.isalpha()
    is_symbol = all(
        not ch.isalnum()
        and ch not in "+＋-−ー%％()（）・"
        and not _JP_CHAR_RE.match(ch)
        for ch in tok
    )
    if not (is_single_letter or is_symbol):
        return False
    ex, _ey, ew, eh = el.box
    ecx, ecy = el.centre
    for peer in peers:
        if peer is el or peer.kind != "text" or not _JP_CHAR_RE.search(peer.text):
            continue
        px, _py, _pw, ph = peer.box
        pcx, pcy = peer.centre
        if abs(pcy - ecy) >= max(ph, eh) * 0.6:
            continue
        if eh > ph * 2.0:
            continue
        if ex < px and ecx < pcx and (px - (ex + ew)) <= 1.2 * ew:
            return True
    return False


def expected_preview(slot_proof: dict):
    """Expected `read_preview` return value corresponding to a verified `proof[pos]` entry."""
    if "battle_score" in slot_proof:
        return {"battle_score": slot_proof["battle_score"]}
    if slot_proof.get("battle_growth") and not slot_proof.get("custom"):
        return {"custom": False, "battle_growth": True}
    return slot_proof.get("custom")


def is_title_cost_badge(text: str, cx: float, left: float, width: float) -> bool:
    """Top-right resource cost badge (icon glyph like '?' + '-N' number) sits far off-centre in the title band.
    Never strips '+'/'++' training suffixes or Japanese title text."""
    token = norm(text)
    dx = cx - (left + width / 2)
    if re.fullmatch(r"[+\-−ー]?\d+", token) and abs(dx) > .30 * width:
        return True
    return dx > .30 * width and bool(re.fullmatch(r"[?？!！\-−ーA-Za-z]{1,2}", token))


def preview_copy(frame, view, x, name, record, evidence=None):
    """An exact title, marker and full effect lines. Blank trailing space matters for added lines."""
    from gk.agent import road

    panel = battle_targets.tooltip(frame)
    if (not panel or view.dialog or not road.battle_skip_button(view)
            or not (battle_targets.selected_card(frame, x) or road.selected_label(frame, view, x, name))):
        return None
    left, top, width, height = panel
    h, w = frame.shape[:2]
    panel_els = [
        e for e in view.elements
        if e.kind in ("text", "button") and e.text
        and left < e.centre[0] * w < left + width
        and top < e.centre[1] * h < top + height
    ]
    growth_y = min(
        (e.centre[1] * h for e in panel_els if norm(e.text) == "成長効果"),
        default=None,
    )
    body, titles = [], []
    for e in view.elements:
        # The title icon box can straddle the panel's upper seam.
        if (e.kind == "icon" and (resolve.card_key(e.text) == resolve.card_key(name)
                                 or training_suffix(name, e.text, record))
                and e.box[1]*h < top < (e.box[1]+e.box[3])*h < top+.10*width
                and abs(e.centre[0]*w - (left+width/2)) < .08*width):
            titles.append(resolve.card_key(e.text))
            continue
        if e.kind not in ("text", "button") or not e.text:
            continue
        cx, cy = e.centre[0] * w, e.centre[1] * h
        if not left < cx < left+width or not top < cy < top+height:
            continue
        if cy < top + .10*width:
            if is_title_cost_badge(e.text, cx, left, width):
                continue
            titles.append(resolve.card_key(e.text))
        elif norm(e.text).lower() not in ("mental", "active", "trouble", "↓"):
            if growth_y is not None and cy >= growth_y - .01 * width:
                continue
            # Strip standalone stat/buff icon glyphs (e.g. 'M' for the 集中 flame icon or
            # button-classified 'C' for the blue 元気 diamond icon) aligned to Japanese effect text.
            if is_tooltip_icon_glyph(e, panel_els):
                continue
            body.append((cy, cx, e.text))
    marked = len(titles) == 1 and training_suffix(name, titles[0], record)
    if not body or (not marked and titles != [resolve.card_key(name)]):
        return None
    # OCR may emit the right half of a single effect line first.
    lines = []
    for y, cx, text in sorted(body):
        if not lines or y-lines[-1][0] > .03*width:
            lines.append((y, []))
        lines[-1][1].append((cx, text))
    text = "".join(t for _, row in lines for _, t in sorted(row))
    text = re.sub(r"(?<=\d)タン", "ターン", text.replace("絕", "絶"))
    value = instances.matches(name, record, text)
    ordinary_grown = False
    if marked and value is None:
        if (score := battle_score(name, record, text)) is not None:
            if evidence is not None:
                evidence["battle_score"] = score
            value = True
        elif battle_buff_gain(name, record, text) is not None:
            value = True
        elif battle_pct_score(name, record, text) is not None:
            value = True
        elif battle_reduced_stamina(name, record, text) is not None:
            value = True
        elif battle_ordinary_growth(name, record, text):
            if evidence is not None:
                evidence["custom"] = False
                evidence["battle_growth"] = True
            value = False
            ordinary_grown = True
    if marked and value is not True and not ordinary_grown:
        return None
    if value is False and any(e["kind"] == "add" for e in record["effects"]):
        # An OCR omission of the added line cannot turn it into the ordinary card.
        bottom = top + height
        if bottom-lines[-1][0] > .135*width:
            tail = frame[round(lines[-1][0]+.04*width):round(bottom-.05*width),
                         round(left+.08*width):round(left+.92*width)]
            if not tail.size or np.mean(np.min(tail, axis=2) < 170) > .006:
                return None
    return value


async def clipped_duration(run, frame, view):
    """Recover a truncated duration only from two matching enlarged reads."""
    from gk.agent import road

    panel = battle_targets.tooltip(frame)
    if not panel or view.dialog:
        return
    left, top, width, height = panel
    h, w = frame.shape[:2]
    candidates = [el for el in view.all("text") if re.fullmatch("絶?好調[0-9]+[夕タ]", norm(el.text))
                  and left < el.centre[0]*w < left+width and top < el.centre[1]*h < top+height]
    if len(candidates) != 1:
        return
    el = candidates[0]
    x, y, a, b = [round(z*k) for z,k in zip(el.box,(w,h,w,h))]
    x -= round(.2*b)
    y -= round(.04*b)
    if a <= 0 or b <= 0 or x < left or y < top or x+2*a > left+width:
        return
    rows = await road.ocr_regions(run, frame, {str(k):(x,y,2*a,round(1.08*b),k) for k in (2,3)})
    expected = norm(el.text)[:-1] + "ターン"
    if len(rows) == 2 and all(len(row) == 1 and norm(row[0]["text"]) == expected for row in rows.values()):
        el.text = expected


async def read_preview(r, x, name, record):
    from gk.agent import road

    previous = None
    for _ in range(2):
        frame = await r.frame()
        with clock(r).span("ocr"):
            raw = {"ts": time.time(), **await asyncio.to_thread(r.service.reader, frame)}
        view = View.parse(raw)
        await clipped_duration(r, frame, view)
        evidence = {}
        value = preview_copy(frame, view, x, name, record, evidence)
        if evidence:
            if previous == evidence:
                return evidence
            previous = evidence
        elif previous is None and value is not None:
            return value
    road.record_lift_observation(r, frame, raw, name, x)
    raise UnreadablePreview(name,x,f"unverified training effect on lifted {name}")


def mixed(config):
    records = {name: record for name, record in config.get("custom", {}).items()
               if isinstance(record, dict) and record.get("source") == "master"
               and not record.get("unresolved") and config["deck"].count(name) == 1}
    records.update({row["name"]: row["record"] for row in config.get("custom_instances", {}).values()})
    return records


def lift_targets(config):
    """Subset of customized cards that require live card-lift verification to disambiguate copies.

    When a customized card has `deck.count(name) == 1` and its master customization is
    unambiguously verified in battle setup (not in `custom_unresolved`, single verified copy),
    copy identity in hand is already unique — lifting/OCR'ing/deselecting it before every play
    is redundant. Multi-copy cards (`deck.count(name) >= 2`) and any unverified/unresolved card
    always remain in `lift_targets`.
    """
    deck = config.get("deck") or []
    unresolved = set(config.get("custom_unresolved") or ())
    out = {}
    for name, record in mixed(config).items():
        if (
            deck.count(name) == 1
            and name not in unresolved
            and isinstance(record, dict)
            and record.get("source") == "master"
            and not record.get("unresolved")
        ):
            continue
        out[name] = record
    return out


async def current_slots(r, hud, names):
    """A crowded hand can slide during a draw. Verify every label again before the first lift."""
    from gk.agent import road
    frame = await r.frame()
    with clock(r).span("ocr"):
        view = View.parse({"ts":time.time(), **await asyncio.to_thread(r.service.reader,frame)})
    if view.dialog or battle_targets.tooltip(frame):
        raise Failed("mixed card hand covered before selection")
    live = road.visible_exam_slots(view,frame,hud["hand"],deck=names)
    if live and [n for n,_ in live] == [n for n,_ in hud["hand"]]:
        hud["hand"] = live
        hud["frame"] = frame
    return hud


async def identify(r, s, hud, hand, names, records, verified_slots=()):
    """Before ranking, verify the physical copies of same-title cards in the current hand."""
    from gk.agent import road

    proof = {}
    for pos, (name, x) in enumerate(hand):
        if name not in records:
            continue
        hud_hand = road.apply_verified_slots(hud["hand"], verified_slots)
        if (hud.get("select") or not hud.get("skip") or hud.get("hand_partial")
                or any(hud.get(k) is None for k in ("hp", "score", "turns_left"))
                or [n for n, _ in hud_hand] != [n for n, _ in hand]
                or [s.cards[i].name for i in s.hand] != [n for n, _ in hand]
                or battle_targets.tooltip(hud["frame"])):
            raise CardReadMismatch(name,x,f"incomplete hand for training preview of {name}")
        verdict, title = await road.select_card(r, x, name, names)
        # The suffix alone never establishes copy identity.
        marked = training_suffix(name, title, records[name])
        if verdict == "wrong" or title and not marked and resolve.card_key(title) != resolve.card_key(name):
            raise CardReadMismatch(name,x,f"training preview title changed: {name} vs {title}")
        # The controller handles typed mismatches in one place. It verifies
        # the marker before at most one dismissal, then observes the settled HUD.
        edited = await read_preview(r, x, name, records[name])
        is_custom = edited["custom"] if isinstance(edited, dict) and "custom" in edited else bool(edited)
        ordinary_grown = isinstance(edited, dict) and bool(edited.get("battle_growth")) and not is_custom
        if marked and not is_custom and not ordinary_grown:
            raise CardReadMismatch(name, x, f"training marker conflicts with ordinary copy of {name}")
        proof[str(pos)] = {"name": name, "custom": is_custom}
        if isinstance(edited, dict):
            proof[str(pos)].update(edited)
        await road._deselect_lift(r)
        fresh = await road.wait_ready(r, names, timeout=30, prior=hud)
        if not road.same_battle_decision(hud, fresh):
            if not hasattr(r, "scene"):
                raise CardReadMismatch(name,None,"hand changed during training preview")
            # A just-landed card can settle the score after the previews begin.
            # Reconfirm twice, without selecting again. Never bind a stale hand.
            fresh = await road.observe_late_hud(r, names, prior=hud)
            if fresh and fresh.get("turns_left")==hud.get("turns_left") and fresh["turns_left"]>0:
                late_hand = road.apply_verified_slots(fresh["hand"], verified_slots)
                if (all(fresh.get(k) is not None for k in ("hp","genki","score"))
                        and [n for n,_ in late_hand]==[n for n,_ in hand]
                        and not any(abs(a-b)>=fresh["frame"].shape[1]*.04
                                    for (_,a),(_,b) in zip(late_hand,hand))):
                    if any(fresh.get(k)!=hud.get(k) for k in ("hp","genki","score")):
                        await r.step("freshly verified resources after a delayed effect; reranking")
                        s.stamina, s.genki, s.score = fresh["hp"], fresh["genki"], fresh["score"]
                        hud.update(fresh)
        fresh_hand = road.apply_verified_slots(fresh["hand"], verified_slots) if fresh else []
        if (not fresh or fresh.get("select") or not fresh.get("skip") or fresh.get("hand_partial")
                or battle_targets.tooltip(fresh["frame"])
                or any(fresh.get(k) != hud.get(k) for k in ("turns_left", "hp", "score", "genki"))
                or [n for n, _ in fresh_hand] != [n for n, _ in hand]
                or any(abs(a-b) >= fresh["frame"].shape[1]*.04
                       for (_, a), (_, b) in zip(fresh_hand, hand))):
            raise CardReadMismatch(name,None,"hand changed during training preview")
        hud = fresh
        hand[:] = fresh_hand
    if proof:
        try:
            sim.align_previews(s, proof)
        except ValueError as exc:
            # A conflicting pair invalidates the matched title, not an
            # unrelated card that happened to be scanned later.
            failed = next(iter(proof.values()))["name"]
            raise CardReadMismatch(failed, None, str(exc)) from exc
        await r.step(f"verified training previews {proof}")
    return proof


def carried_proof(row, hud, hand, records):
    """Carry identity through an extra play only if no effect can draw or change the other cards."""
    from gk.exam import rulelang

    if (not isinstance(row,dict) or row.get("turns_left") != hud.get("turns_left") or row.get("hand_partial") is not False
            or hud.get("select") or hud.get("hand_partial") or not hud.get("skip")
            or row.get("misplay") or row.get("choices") or not isinstance(row.get("hand_instances"),dict)
            or not isinstance(row.get("hand"),list) or not isinstance(row.get("hud"),dict)
            or not isinstance(row.get("sim_after"),dict)):
        return {}
    slots = list(row.get("hand") or [])
    move = row.get("play_slot")
    if (type(move) is not int or not 0<=move<len(slots) or slots[move]!=row.get("play")
            or row.get("hand_count")!=len(slots) or slots[move] in records):
        return {}
    rules=(rulelang.card_db().get(slots[move]) or {}).get("rules", [])
    if (not any(r.get("do")=="extra_play" for r in rules)
            or any(r.get("do") not in ("gain","extra_play") for r in rules)):
        return {}
    after=row.get("sim_after") or {}
    previous_score = row["hud"].get("score")
    if (not after.get("plays_left") or after.get("stamina")!=hud.get("hp")
            or after.get("genki")!=hud.get("genki")
            or any(type(n) not in (int, float) for n in (previous_score, hud.get("score")))
            or hud["score"] < previous_score):
        return {}
    survivors = [(i,n) for i,n in enumerate(slots) if i!=move]
    if [n for _,n in survivors]!=[n for n,_ in hand]:
        return {}
    result={}
    for new,(old,name) in enumerate(survivors):
        if name not in records:
            continue
        item=row["hand_instances"].get(str(old),{})
        if not isinstance(item,dict) or item.get("name")!=name or type(item.get("custom")) is not bool or slots.count(name)!=1:
            return {}
        result[str(new)]=dict(item)
    return result
