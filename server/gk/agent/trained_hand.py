"""Link an earned training effect to a physical hand slot using a live preview."""
from __future__ import annotations

import asyncio
import time

import numpy as np

from gk.agent import battle_targets
from gk.agent.actions import Failed
from gk.agent.scene import View, norm
from gk.exam import instances, resolve


class CardReadMismatch(Failed):
    """The proof for this card failed before play; the hand needs to be read again."""
    def __init__(self,name,x,detail="training preview mismatch"):
        super().__init__(detail)
        self.name,self.x=name,x


def preview_copy(frame, view, x, name, record):
    """An exact title, marker and full effect lines. Blank trailing space matters for added lines."""
    from gk.agent import road

    panel = battle_targets.tooltip(frame)
    if (not panel or view.dialog or not road.battle_skip_button(view)
            or not (battle_targets.selected_card(frame, x) or road.selected_label(frame, view, x, name))):
        return None
    left, top, width, height = panel
    h, w = frame.shape[:2]
    body, titles = [], []
    for e in view.elements:
        if e.kind not in ("text", "button") or not e.text:
            continue
        cx, cy = e.centre[0] * w, e.centre[1] * h
        if not left < cx < left+width or not top < cy < top+height:
            continue
        if cy < top + .10*width:
            titles.append(resolve.card_key(e.text))
        elif norm(e.text).lower() not in ("mental", "active", "trouble", "↓"):
            body.append((cy, cx, e.text))
    if titles != [resolve.card_key(name)] or not body:
        return None
    # OCR may emit the right half of a single effect line first.
    lines = []
    for y, cx, text in sorted(body):
        if not lines or y-lines[-1][0] > .03*width:
            lines.append((y, []))
        lines[-1][1].append((cx, text))
    value = instances.matches(name, record, "".join(t for _, row in lines for _, t in sorted(row)))
    if value is False and any(e["kind"] == "add" for e in record["effects"]):
        # An OCR omission of the added line cannot turn it into the ordinary card.
        bottom = top + height
        if bottom-lines[-1][0] > .135*width:
            tail = frame[round(lines[-1][0]+.04*width):round(bottom-.05*width),
                         round(left+.08*width):round(left+.92*width)]
            if not tail.size or np.mean(np.min(tail, axis=2) < 170) > .006:
                return None
    return value


async def read_preview(r, x, name, record):
    from gk.agent import road

    for _ in range(2):
        frame = await r.frame()
        raw = {"ts": time.time(), **await asyncio.to_thread(r.service.reader, frame)}
        value = preview_copy(frame, View.parse(raw), x, name, record)
        if value is not None:
            return value
    road.record_lift_observation(r, frame, raw, name, x)
    raise CardReadMismatch(name,x,f"unverified training effect on lifted {name}")


def mixed(config):
    return {row["name"]: row["record"] for row in config.get("custom_instances", {}).values()
            if config["deck"].count(row["name"]) > 1}


async def current_slots(r, hud, names):
    """A crowded hand can slide during a draw. Verify every label again before the first lift."""
    from gk.agent import road
    frame = await r.frame()
    view = View.parse({"ts":time.time(), **await asyncio.to_thread(r.service.reader,frame)})
    if view.dialog or battle_targets.tooltip(frame):
        raise Failed("mixed card hand covered before selection")
    live = road.visible_exam_slots(view,frame,hud["hand"])
    if live and [n for n,_ in live] == [n for n,_ in hud["hand"]]:
        hud["hand"] = live
        hud["frame"] = frame
    return hud


async def identify(r, s, hud, hand, names, records):
    """Before ranking, verify the physical copies of same-title cards in the current hand."""
    from gk.agent import road

    proof = {}
    for pos, (name, x) in enumerate(hand):
        if name not in records:
            continue
        if (hud.get("select") or not hud.get("skip") or hud.get("hand_partial")
                or any(hud.get(k) is None for k in ("hp", "score", "turns_left"))
                or [n for n, _ in hud["hand"]] != [n for n, _ in hand]
                or [s.cards[i].name for i in s.hand] != [n for n, _ in hand]
                or battle_targets.tooltip(hud["frame"])):
            raise CardReadMismatch(name,x,f"incomplete hand for training preview of {name}")
        verdict, title = await road.select_card(r, x, name, names)
        if verdict == "wrong" or title and resolve.card_key(title) != resolve.card_key(name):
            raise CardReadMismatch(name,x,f"training preview title changed: {name} vs {title}")
        try:
            edited = await read_preview(r, x, name, records[name])
        except Failed as exc:
            if not str(exc).startswith("unverified training effect"):
                raise
            latest = await r.frame()
            if battle_targets.tooltip(latest):
                if not battle_targets.selected_card(latest,x):
                    raise
                await road._deselect_lift(r)
            fresh=await road.observe_late_hud(r,names)
            if (not fresh or any(hud.get(k)!=fresh.get(k) for k in ("hp","score","turns_left","genki"))
                    or [n for n,_ in hand]!=[n for n,_ in fresh["hand"]]):
                raise CardReadMismatch(name,x,"hand changed after unavailable training preview")
            hud.update(fresh)
            hand[:] = fresh["hand"]
            return None
        proof[str(pos)] = {"name": name, "custom": edited}
        await road._deselect_lift(r)
        fresh = await road.wait_ready(r, names, timeout=30, prior=hud)
        if not road.same_battle_decision(hud, fresh):
            if not hasattr(r, "scene"):
                raise CardReadMismatch(name,x,"hand changed during training preview")
            # A just-landed card can settle the score after the previews begin.
            # Reconfirm twice, without selecting again. Never bind a stale hand.
            fresh = await road.observe_late_hud(r, names, prior=hud)
            if fresh and fresh.get("turns_left")==hud.get("turns_left") and fresh["turns_left"]>0:
                if (all(fresh.get(k) is not None for k in ("hp","genki","score"))
                        and [n for n,_ in fresh["hand"]]==[n for n,_ in hand]
                        and not any(abs(a-b)>=fresh["frame"].shape[1]*.04
                                    for (_,a),(_,b) in zip(fresh["hand"],hand))):
                    if any(fresh.get(k)!=hud.get(k) for k in ("hp","genki","score")):
                        await r.step("freshly verified resources after a delayed effect; reranking")
                        s.stamina, s.genki, s.score = fresh["hp"], fresh["genki"], fresh["score"]
                        hud.update(fresh)
        if (not fresh or fresh.get("select") or not fresh.get("skip") or fresh.get("hand_partial")
                or battle_targets.tooltip(fresh["frame"])
                or any(fresh.get(k) != hud.get(k) for k in ("turns_left", "hp", "score", "genki"))
                or [n for n, _ in fresh["hand"]] != [n for n, _ in hand]
                or any(abs(a-b) >= fresh["frame"].shape[1]*.04
                       for (_, a), (_, b) in zip(fresh["hand"], hand))):
            raise CardReadMismatch(name,x,"hand changed during training preview")
        hud = fresh
        hand[:] = fresh["hand"]
    if proof:
        try:
            instances.align_hand(s, proof)
        except ValueError as exc:
            raise CardReadMismatch(name,x,str(exc)) from exc
        await r.step(f"verified training previews {proof}")
    return proof


def carried_proof(row, hud, hand, records):
    """Carry identity through an extra play only if no effect can draw or change the other cards."""
    from gk.exam import rulelang

    if (not row or row.get("turns_left") != hud.get("turns_left") or row.get("hand_partial") is not False
            or hud.get("select") or hud.get("hand_partial") or not hud.get("skip")
            or row.get("misplay") or row.get("choices") or not row.get("hand_instances")):
        return {}
    slots = list(row.get("hand") or [])
    move = row.get("play_slot")
    if (type(move) is not int or not 0<=move<len(slots) or slots[move]!=row.get("play")
            or row["hand_count"]!=len(slots) or slots[move] in records):
        return {}
    rules=(rulelang.card_db().get(slots[move]) or {}).get("rules", [])
    if (not any(r.get("do")=="extra_play" for r in rules)
            or any(r.get("do") not in ("gain","extra_play") for r in rules)):
        return {}
    after=row.get("sim_after") or {}
    if (not after.get("plays_left") or after.get("stamina")!=hud.get("hp")
            or after.get("genki")!=hud.get("genki") or hud.get("score") is None
            or hud.get("score") < (row.get("hud") or {}).get("score", 0)):
        return {}
    survivors = [(i,n) for i,n in enumerate(slots) if i!=move]
    if [n for _,n in survivors]!=[n for n,_ in hand]:
        return {}
    result={}
    for new,(old,name) in enumerate(survivors):
        if name not in records:
            continue
        item=row["hand_instances"].get(str(old),{})
        if item.get("name")!=name or type(item.get("custom")) is not bool or slots.count(name)!=1:
            return {}
        result[str(new)]=dict(item)
    return result
