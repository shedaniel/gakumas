"""Resume review of an unspent final retry after an incomplete ranking read."""
import json
from pathlib import Path

from gk.agent import final_retry as retry, pile_scan
from gk.config import runs_dir


async def recover(run, root, state, source, first, guard):
    from gk.agent import produce as p

    if not source or source!=state.campaign_parent or Path(source).name != source:
        raise ValueError("unlinked review")
    saved = json.loads((runs_dir(root)/(source+".json")).read_text())
    seen = {source}
    while (not saved.get("history")
           and saved.get("status") == "failed"
           and not saved.get("dry_run")
           and saved.get("campaign_origin") == state.campaign_origin
           and saved.get("idol") == state.idol
           and saved.get("week") == state.total_weeks):
        parent = saved.get("campaign_parent")
        if (not parent or parent in seen or Path(parent).name != parent
                or parent not in state.campaign_sources):
            break
        seen.add(parent)
        saved = json.loads((runs_dir(root)/(parent+".json")).read_text())
    rows = saved.get("history") or []
    if not rows:
        return first
    last = rows[-1]
    if not last.get("final_retry"):
        if (len(rows) >= 2 and last.get("screen") == "exam_ranking" and rows[-2].get("screen") == "lesson_or_exam"):
            if last.get("reason") == "unverified final ranking":
                return await _passing_read(run, root, state, saved, first, guard)
            if last.get("reason") in (
                "incomplete opening deck scan",
                "incomplete final rules",
                "unverified retry button or payment",
            ):
                return await _archived_review_read(run, root, state, saved, first, guard)
        return first
    review = last["final_retry"]
    payment = review.get("payment") or {}
    if (last.get("planned_tap") or last.get("screen")!="exam_ranking" or len(rows)<2
            or rows[-2].get("screen")!="lesson_or_exam" or saved["status"]!="stopped"
            or saved["last_battle_spec"]["kind"]!="final" or saved["campaign_origin"]!=state.campaign_origin
            or retry._claim_path(root,state.campaign_origin).exists()
            or payment.get("currency")!="free" or payment.get("amount")!=0):
        raise ValueError("not an interrupted unspent final review")
    recorded = p.ProduceState.from_dict(saved)
    stage_path=root/"road"/"stages"/(state.idol+"-produce-final.json")
    stage=json.loads(stage_path.read_text())
    if not saved["started_at"] <= stage["saved"] <= saved["updated_at"]:
        raise ValueError("unrelated stage")
    linked=[]
    for path in (root/"road"/"traces").glob(stage_path.stem+"-*.jsonl"):
        raw = path.read_text().splitlines()
        if not raw:
            continue
        terminal=json.loads(raw[-1])
        if (terminal.get("kind")=="final" and saved["started_at"]<=terminal["t"]<=saved["updated_at"]
                and 12 <= (terminal.get("turn") or 0) <= 16 and terminal.get("result")=="不合格"
                and terminal.get("rivals")==review["observed"]["rivals"]):
            linked.append((path.name, terminal))
    if len(linked)!=1:
        raise ValueError("no unique final trace")
    trace_name, terminal = linked[0]
    original=retry.linked_opening(root,recorded,trace_name,stage,
                                  (recorded.campaign_origin,tuple(recorded.campaign_sources)))
    if not original:
        raise ValueError("missing verified opening")
    later=await run.scene(lambda v:v.ts>first.ts,"reread ranking and free retry",timeout=18)
    state.last_battle_spec=recorded.last_battle_spec
    retry.capture(state,original[0],{"is_lesson":False,"outcome":"不合格","score":terminal.get("mirror")},original[1])
    ctx=state.retry_context
    if not ctx or ctx.get("restriction"):
        raise ValueError("incomplete retry evidence")
    for view in (first,later):
        if (guard.classify(view).dangerous or retry._payment(view)!=review["payment"] or
                not retry._control(view,False)):
            raise ValueError("free retry not verified")
        obs=retry._ranking(view,ctx)
        if not obs or obs["rank"]!=6 or obs["rivals"]!=review["observed"]["rivals"]:
            raise ValueError("failed ranking not corroborated")
    return later


def free_dialog(view):
    """The game shows its ticket description even when today's price is zero."""
    from gk.agent.scene import norm
    import re
    if view.dialog:
        return None
    def only(text):
        hits=[e for e in view.elements if norm(e.text)==text]
        return hits[0] if len(hits)==1 else None
    header,price,inventory,left,confirm = [only(t) for t in ("再挑戦確認",retry.FREE,"所持","残り再挑戦回数","決定")]
    cancel=[e for e in view.all("button") if norm(e.text) in ("Xキャンセル","×キャンセル","キャンセル","メキャンセル")
            and e.state=="secondary"]
    if (not all((header,price,inventory,left,confirm)) or len(cancel)!=1
            or confirm.kind!="button" or confirm.state!="primary" or price.state!="primary"
            or not header.centre[1]<price.centre[1]<inventory.centre[1]<left.centre[1]<confirm.centre[1]
            or not cancel[0].centre[0]<confirm.centre[0]
            or abs(cancel[0].centre[1]-confirm.centre[1])>confirm.box[3]/2):
        return None
    labels=[norm(e.text) for e in view.elements if e.centre[1]>=header.box[1]]
    text="".join(labels)
    if ("再挑戦チケットを消費して、試験に再挑戦しますか?" not in text or "再挑戦チケット" not in labels
            or not any("スキルカードを引く順番やライバルの行動が再抽選" in t for t in labels)
            or retry._has_blocked_text(labels)
            or sum("無料" in t for t in labels)!=1 or sum("消費" in t for t in labels)!=1):
        return None
    numbers=sorted([e for e in view.elements if inventory.centre[0]<e.centre[0]
                    and price.box[1]<e.centre[1]<left.box[1] and norm(e.text).isdigit()],key=lambda e:e.centre[0])
    count=[e for e in view.elements if re.fullmatch(r"[1-9]/[1-9]",norm(e.text)) and
           abs(e.centre[1]-left.centre[1])<left.box[3]/2 and e.centre[0]>left.centre[0]]
    if (len(numbers)!=2 or norm(numbers[0].text)!=norm(numbers[1].text) or len(count)!=1
            or not numbers[0].centre[0] < price.centre[0] < numbers[1].centre[0]
            or any(abs(e.centre[1]-inventory.centre[1])>inventory.box[3] for e in numbers)):
        return None
    return confirm,norm(numbers[0].text),norm(count[0].text)


async def confirm_free(run, root, state, source, first, guard):
    from gk.agent import produce as p
    from gk.agent.scene import norm
    if not source or state.campaign_parent!=source or not state.campaign_origin or state.post_produce:
        raise ValueError("unlinked retry prompt")
    claim=retry._claim_path(root,state.campaign_origin)
    approval=json.loads(claim.read_text())
    saved=json.loads((runs_dir(root)/(source+".json")).read_text())
    taps=[e for e in saved["history"] if e.get("planned_tap")]
    events=[e for e in taps if (e.get("recommendation") or {}).get("action")=="retry_final"]
    if len(events)!=1 or taps[-1] is not events[0]:
        raise ValueError("unmatched retry request")
    ev=events[0]
    reserved_pay = approval.get("payment") or {}
    is_free = reserved_pay == {"currency":"free","amount":0,"display":retry.FREE}
    is_ticket = (
        reserved_pay.get("currency") in ("retry_allowance", "item-produce_continue-1")
        and reserved_pay.get("amount") == 1
    )
    if (approval["run_id"]!=source or approval["origin"]!=state.campaign_origin or approval["idol"]!=state.idol
            or approval["phase"]!="request" or approval["label"]!="再挑戦" or approval["decision"]!="allow"
            or not (is_free or is_ticket)
            or not saved["started_at"]<=approval["ts"]<=saved["updated_at"] or saved["status"]!="stopped"
            or saved["dry_run"] or ev["recommendation"]["action"]!="retry_final"
            or ev["final_retry"]["payment"]!=reserved_pay or not retry._positive(ev["final_retry"]["forecast"])
            or claim.with_suffix(".confirmation.json").exists()):
        raise ValueError("retry not reserved for this exact segment")
    later=await run.scene(lambda v:v.ts>first.ts,"verify unchanged retry confirmation",timeout=18)
    if any(guard.classify(v).dangerous for v in (first,later)):
        raise ValueError("retry confirmation unsafe")
    free_receipt = None
    if is_free:
        one,two=free_dialog(first),free_dialog(later)
        if not one or not two or one[1:]!=two[1:]:
            raise ValueError("free retry not corroborated")
        free_receipt = two[1:]
    else:
        one,two=retry._ticket_confirm_dialog(first),retry._ticket_confirm_dialog(later)
        if not one or not two or one[1]!=two[1] or not retry.modal_payment_matches(reserved_pay, two[1]):
            raise ValueError("ticket retry not corroborated")
    evidence_events = root / "produce" / "evidence" / source / "events.jsonl"
    use_archive = (
        (saved.get("last_battle_spec") or {}).get("kind") == "final"
        and evidence_events.exists()
        and any(
            row.get("event") == "trace_digest" and "-produce-final-" in row.get("file", "")
            for line in evidence_events.read_text().splitlines()
            if (row := json.loads(line))
        )
    )
    if use_archive:
        terminal = archived_review(root, state, saved, allow_failed=True, allow_reserved=True)
        if terminal.get("result") != "不合格" or terminal.get("rivals") != ev["final_retry"]["observed"]["rivals"]:
            raise ValueError("unmatched archived final result")
    else:
        prior=json.loads((runs_dir(root)/(saved["campaign_parent"]+".json")).read_text())
        old=p.ProduceState.from_dict(prior)
        stage_path=root/"road"/"stages"/(state.idol+"-produce-final.json")
        if not stage_path.exists():
            stage_path=root/"road"/"stages"/(norm(state.idol)+"-produce-final.json")
        stage=json.loads(stage_path.read_text())
        linked=[]
        for path in (root/"road"/"traces").glob(stage_path.stem+"-*.jsonl"):
            rows=path.read_text().splitlines()
            if not rows:
                continue
            end=json.loads(rows[-1])
            if (end.get("kind")=="final" and prior["started_at"]<=end["t"]<=prior["updated_at"]
                    and end["result"]=="不合格" and end["rivals"]==ev["final_retry"]["observed"]["rivals"]):
                linked.append(path.name)
        if len(linked)!=1:
            raise ValueError("unmatched result")
        original=retry.linked_opening(root,old,linked[0],stage,(old.campaign_origin,tuple(old.campaign_sources)))
        if not original:
            raise ValueError("missing opening for the retry")
        state.last_battle_spec=prior["last_battle_spec"]
        retry.capture(state,original[0],{"is_lesson":False,"outcome":"不合格"},original[1])
        if not state.retry_context or state.retry_context.get("restriction"):
            raise ValueError("unavailable original retry stage")
    update_ctx = dict(
        decision=ev["final_retry"]["forecast"],
        observation=ev["final_retry"]["observed"],
        pending_ticket=True,
        reservation=approval,
        payment=reserved_pay,
        summary=ev["final_retry"]["summary"],
        sent=first.ts,
    )
    if free_receipt is not None:
        update_ctx["free_receipt"] = free_receipt
    state.retry_context.update(update_ctx)
    return later


def _final_trace_digests(events):
    digests = {}
    for row in events:
        if row.get("event") != "trace_digest" or "-produce-final-" not in row.get("file", ""):
            continue
        name = row["file"]
        if Path(name).name != name:
            raise ValueError("invalid trace path")
        digests[name] = row
    return digests


def _final_archive(root, segment, *, appended=None):
    """Use only the unique trace and immutable config linked by the evidence recorder."""
    import hashlib
    with (root/"produce/evidence"/segment/"events.jsonl").open() as log:
        events = list(map(json.loads, log))
    files = {}
    for name, row in _final_trace_digests(events).items():
        raw = (root/"road/traces"/name).read_bytes()
        if appended and name.endswith(".jsonl") and appended.get("file") == name:
            size = row.get("bytes")
            if (type(size) is not int or not 0 < size <= len(raw)
                    or type(appended.get("bytes")) is not int or appended["bytes"] != len(raw)
                    or hashlib.sha256(raw).hexdigest() != appended.get("sha256")
                    or (size < len(raw) and not raw[:size].endswith(b"\n"))
                    or hashlib.sha256(raw[:size]).hexdigest() != row["sha256"]):
                raise ValueError("changed final trace")
            files[name] = raw[:size]
        else:
            if hashlib.sha256(raw).hexdigest() != row["sha256"]:
                raise ValueError("changed final trace")
            files[name] = raw
    path, = [n for n in files if n.endswith(".jsonl")]
    cfg = json.loads(files[path.removesuffix(".jsonl")+".config.json"])
    return cfg, list(map(json.loads, files[path].splitlines())), events


def passing_review(root, state, saved):
    return archived_review(root, state, saved, allow_failed=False)


def _dedupe_dropped_plus_overcount(cfg, saved):
    """Repair an archived opening pile scan with an unambiguous `+`-dropped scroll duplicate.

    Only applies when `deck_read` is a Turn-1 opening `piles` scan (`stop == "repeat"`) whose
    `tab_count` and zone header `counts` equal `len(saved["deck"])`, every zone has at least
    its header count, base-name counts have zero unseen tracked cards, and every overcounted
    non-hand zone's excess equals the exact count of un-upgraded `X` cards whose `X+` is
    already present in that same zone and accounts for the base-name surplus.
    """
    from collections import Counter
    import copy
    from gk.exam import compiler

    read = cfg.get("deck_read")
    tracked = saved.get("deck") or []
    cfg_deck = cfg.get("deck") or []
    if (not isinstance(read, dict) or not tracked or not cfg_deck
            or not read.get("opening") or read.get("source") != "piles"
            or read.get("turn_at_scan") != 1 or read.get("stop") != "repeat"
            or read.get("complete") is True):
        return cfg
    counts = read.get("counts")
    observed = read.get("observed")
    zones = read.get("zones")
    if (not isinstance(counts, dict) or not isinstance(observed, dict) or not isinstance(zones, dict)
            or read.get("tab_count") != len(tracked)
            or sum(counts.values()) != len(tracked)
            or read.get("observed_count") != len(cfg_deck)
            or sum(observed.values()) != len(cfg_deck)
            or len(cfg_deck) <= len(tracked)
            or any(len(zones.get(z) or ()) != observed.get(z, 0) or observed.get(z, 0) < counts.get(z, 0)
                   for z in pile_scan.ZONES)):
        return cfg
    flattened = [n for z in pile_scan.ZONES for n in zones[z]]
    if flattened != cfg_deck:
        return cfg
    base_tracked = Counter(n.removesuffix("+") for n in tracked)
    base_scanned = Counter(n.removesuffix("+") for n in cfg_deck)
    if base_tracked - base_scanned:
        return cfg
    extra_base = base_scanned - base_tracked
    if sum(extra_base.values()) != len(cfg_deck) - len(tracked):
        return cfg

    removed_deck_indices: list[int] = []
    removed_by_zone: dict[str, list[int]] = {}
    remaining_extra = Counter(extra_base)
    offset = 0
    for z in pile_scan.ZONES:
        zcards = zones[z]
        over = observed[z] - counts[z]
        if over > 0:
            if z == "手札":
                return cfg
            candidates = [i for i, c in enumerate(zcards)
                          if not c.endswith("+") and f"{c}+" in zcards and remaining_extra[c] > 0]
            if len(candidates) != over:
                return cfg
            cand_counts = Counter(zcards[i] for i in candidates)
            if cand_counts - remaining_extra:
                return cfg
            remaining_extra -= cand_counts
            removed_by_zone[z] = candidates
            removed_deck_indices.extend(offset + i for i in candidates)
        offset += len(zcards)
    if remaining_extra or len(removed_deck_indices) != len(cfg_deck) - len(tracked):
        return cfg

    removed_set = set(removed_deck_indices)
    existing = cfg.get("custom_instances") or {}
    if any(str(idx) in existing for idx in removed_set):
        return cfg

    rebuilt = copy.deepcopy(cfg)
    rebuilt_read = rebuilt["deck_read"]
    for z, indices in removed_by_zone.items():
        for i in reversed(indices):
            rebuilt_read["zones"][z].pop(i)
        rebuilt_read["observed"][z] = counts[z]
    rebuilt["deck"] = [c for i, c in enumerate(cfg_deck) if i not in removed_set]
    rebuilt_read["observed_count"] = len(rebuilt["deck"])
    rebuilt_read["complete"] = True
    rebuilt_read["permanent_inventory"] = {"status": "verified_opening", "count": len(rebuilt["deck"])}
    if existing:
        shifted = {}
        for k, v in existing.items():
            old_i = int(k)
            new_i = old_i - sum(1 for r in removed_deck_indices if r < old_i)
            if rebuilt["deck"][new_i] != v["name"]:
                return cfg
            shifted[str(new_i)] = v
        rebuilt["custom_instances"] = shifted
    rebuilt.pop("rules", None)
    return compiler.compile_stage(rebuilt)


def _resolve_upgraded_customs(cfg, state, saved):
    """Resolve an archived unverified training copy when either:
    1. extra X+ copies match upgraded base X, or
    2. battle opening reconciliation dropped a phantom pre-battle tracked copy
       (`spec_deck.count(name) > cfg_deck.count(name) == saved_deck.count(name) == receipt['copies']`), or
    3. an uncustomized `X` copy was over-tracked as `X+`, so `cfg_deck` has `>= 1` `X+` copy
       with deficit `receipt['copies'] - cfg_deck.count(name)` matched by extra base `X`
       (`cfg_deck.count(base) - saved_deck.count(base) >= deficit`), or
    4. the opening pile scan stored a rule-DB OCR alias spelling (`届いて!+` for `届いて！+`)
       with the exact tracked copy count (`receipt['copies']`) and no conflicting `custom` record.
    """
    from gk.exam import compiler, instances, resolve

    unresolved = list(cfg.get("custom_unresolved") or ())
    if not unresolved:
        return cfg
    cfg_deck = cfg.get("deck") or []
    saved_deck = saved.get("deck") or []
    spec_deck = (saved.get("last_battle_spec") or {}).get("deck") or []
    existing = dict(cfg.get("custom_instances") or {})
    existing_keys = {resolve.rules_canonical("card", r["name"]) or r["name"] for r in existing.values()}
    custom_map = dict(cfg.get("custom") or {})
    remaining = []
    changed = False
    for name in unresolved:
        canon = resolve.rules_canonical("card", name) or name
        receipt = state.custom_receipts.get(name)
        record = state.custom_cards.get(name)
        saved_count = sum(1 for c in saved_deck if instances._same_card(c, name))
        if (canon in existing_keys or not instances._valid(name, receipt)
                or receipt["variant"] != record or receipt["slot"] != state.custom_card_slots.get(name)
                or saved_count != receipt["copies"]):
            remaining.append(name)
            continue
        matched_indices = [i for i, c in enumerate(cfg_deck) if instances._same_card(c, name)]
        spec_count = sum(1 for c in spec_deck if instances._same_card(c, name))
        extra = len(matched_indices) - receipt["copies"]
        if extra == 0:
            has_alias_mismatch = any(cfg_deck[i] != name for i in matched_indices)
            if spec_count <= receipt["copies"] and not has_alias_mismatch:
                remaining.append(name)
                continue
        elif extra > 0:
            base = canon[:-1] if canon.endswith("+") else ""
            saved_base = sum(1 for c in saved_deck if instances._same_card(c, base)) if base else 0
            cfg_base = sum(1 for c in cfg_deck if instances._same_card(c, base)) if base else 0
            if not base or extra > saved_base - cfg_base:
                remaining.append(name)
                continue
        else:
            base = canon[:-1] if canon.endswith("+") else ""
            deficit = -extra
            saved_base = sum(1 for c in saved_deck if instances._same_card(c, base)) if base else 0
            cfg_base = sum(1 for c in cfg_deck if instances._same_card(c, base)) if base else 0
            if not base or len(matched_indices) < 1 or cfg_base - saved_base < deficit:
                remaining.append(name)
                continue
        # Fail closed if an alias-keyed `custom` entry exists with conflicting effects.
        alias_custom_keys = [k for k in custom_map if instances._same_card(k, name)]
        if any(
            not isinstance(custom_map[k], dict)
            or custom_map[k].get("source") != "master"
            or custom_map[k].get("unresolved")
            or custom_map[k].get("effects") != receipt["variant"].get("effects")
            for k in alias_custom_keys
        ):
            remaining.append(name)
            continue
        for k in alias_custom_keys:
            custom_map.pop(k, None)
        idx = matched_indices[0]
        existing[str(idx)] = {"name": cfg_deck[idx], "record": receipt["variant"], "slot": receipt["slot"],
                              "basis": "exchangeable"}
        existing_keys.add(canon)
        changed = True
    if not changed:
        return cfg
    rebuilt = dict(cfg, custom=custom_map, custom_instances=existing)
    if remaining:
        rebuilt["custom_unresolved"] = remaining
    else:
        rebuilt.pop("custom_unresolved", None)
    rebuilt.pop("rules", None)
    return compiler.compile_stage(rebuilt)


def _recover_pre_row0_turn1_opening(before, saved, current, rows, parent_events, child_events):
    """Recover a verified Turn-1 opening config when `resume_exam` resumed before row 0.

    Strictly fail-closed: requires a complete Turn-1 `piles` scan whose base multiset
    matches `before["deck"]`, corroborated pre-resume and post-resume Turn-1 HUD captures,
    and either zero drinks spent or a single parsed, non-deck-mutating hand-pick drink
    whose stamina cost and guard audit match the `before -> current` delta.
    """
    from collections import Counter
    import copy
    from gk.exam import resolve, sim
    from gk.exam.effects import CardMod, Consume, Draw, Heal, If, LoseStamina, Zone

    plays = [row for row in rows[:-1] if row.get("kind") != "resume"]
    turns = current.get("turns") or ()
    read = current.get("deck_read")
    if (not plays or not turns or current.get("from_turn") != 1
            or plays[0].get("turn") != 1 or plays[0].get("turns_left") != len(turns)
            or plays[0].get("hand_partial")
            or (plays[0].get("hud") or {}).get("score") != 0
            or (plays[0].get("hud") or {}).get("hp") != current.get("stamina")
            or not saved["started_at"] <= float(current.get("saved") or 0) <= plays[0]["t"] <= saved["updated_at"]):
        raise ValueError("unverified initial hand")
    first_drink = next((p for p in plays if "drink_slots" in p), None)
    if first_drink is not None and first_drink["drink_slots"] != current.get("drinks"):
        raise ValueError("unverified initial hand")
    before_deck = before.get("deck") or []
    cur_deck = current.get("deck") or []
    hand = plays[0].get("hand") or []
    if (not isinstance(read, dict) or read.get("source") != "piles"
            or read.get("turn_at_scan") != 1 or read.get("complete") is not True
            or (read.get("counts") or {}).get("手札") != len(hand)
            or read.get("tab_count") != len(cur_deck) or read.get("observed_count") != len(cur_deck)
            or len(cur_deck) != len(before_deck)
            or Counter(c.removesuffix("+") for c in cur_deck) != Counter(c.removesuffix("+") for c in before_deck)):
        raise ValueError("unverified initial inventory")

    before_drinks = list(before.get("drinks") or [])
    cur_drinks = list(current.get("drinks") or [])
    spent = Counter(before_drinks) - Counter(cur_drinks)
    added = Counter(cur_drinks) - Counter(before_drinks)
    if added or sum(spent.values()) not in (0, 1):
        raise ValueError("unverified initial hand")
    if not spent:
        if before.get("stamina") != current.get("stamina"):
            raise ValueError("unverified initial hand")
        pick_n = 0
    else:
        used_drink = next(iter(spent))
        drink_obj = sim.load_drinks().get(resolve.rules_canonical("drink", used_drink) or used_drink)
        if not drink_obj or not drink_obj.parsed or drink_obj.unknown:
            raise ValueError("unverified initial hand")
        hand_picks = [e for e in drink_obj.effects if isinstance(e, Zone) and e.op == "hand_pick"]
        if (len(hand_picks) != 1
                or any(isinstance(e, Zone) and e.op != "hand_pick" for e in drink_obj.effects)
                or any(isinstance(e, (Draw, Heal, LoseStamina, CardMod, If))
                       for e in drink_obj.effects)):
            raise ValueError("unverified initial hand")
        hp_cost = sum(e.amount for e in drink_obj.effects if isinstance(e, Consume) and e.res == "stamina")
        if int(before.get("stamina") or 0) - int(current.get("stamina") or 0) != hp_cost:
            raise ValueError("unverified initial hand")
        if not any(a.get("decision") == "allow" and used_drink in (a.get("reason") or "")
                   for a in (before.get("guard_audit") or ())):
            raise ValueError("unverified initial hand")
        pick_n = int(hand_picks[0].n)

    hand_bases = Counter(c.removesuffix("+") for c in hand)
    parent_huds = {
        r["captured"] for r in parent_events
        if r.get("event") == "hud" and r["captured"] <= before["updated_at"]
        and (h := r.get("hud") or {}).get("turns_left") == len(turns)
        and h.get("score") == 0 and h.get("hp") == before.get("stamina") and not h.get("select")
        and len(h.get("hand") or ()) + pick_n == len(hand)
        and not (Counter(c.removesuffix("+") for c in (h.get("hand") or ())) - hand_bases)
    }
    child_huds = {
        r["captured"] for r in child_events
        if r.get("event") == "hud" and r["captured"] < plays[0]["t"]
        and (h := r.get("hud") or {}).get("turns_left") == len(turns)
        and h.get("score") == 0 and h.get("hp") == current.get("stamina") and not h.get("select")
        and Counter(c.removesuffix("+") for c in (h.get("hand") or ())) == hand_bases
    }
    if len(parent_huds) < 2 or len(child_huds) < 2:
        raise ValueError("unverified initial hand")

    cfg = copy.deepcopy(current)
    cfg["stamina"] = before["stamina"]
    cfg["drinks"] = before_drinks
    cfg["deck_read"] = dict(read, opening=True)
    return cfg, plays, child_events


def archived_review(root, state, saved, *, allow_failed=False, allow_reserved=False):
    from collections import Counter

    source = saved["run_id"]
    parent = saved.get("campaign_parent")
    resume_exam = (saved.get("history") or [{}])[0].get("resume_exam")
    if (saved["status"] != "stopped" or saved["campaign_origin"] != state.campaign_origin
            or saved["last_battle_spec"]["kind"] != "final" or saved["week"] != state.total_weeks
            or saved["history"][-1].get("planned_tap")
            or (not allow_reserved and retry._claim_path(root, state.campaign_origin).exists())):
        raise ValueError("not a linked unspent final")
    pre_row0_resume = False
    if resume_exam:
        if not parent or parent != resume_exam:
            raise ValueError("not a linked unspent final")
        before = json.loads((runs_dir(root) / (parent + ".json")).read_text())
        if (before["campaign_origin"] != state.campaign_origin or before["status"] != "failed"
                or before["last_battle_spec"]["kind"] != "final" or before["idol"] != state.idol):
            raise ValueError("unlinked original final")
        current, rows, child_events = _final_archive(root, source)
        child_jsonl = [row for row in _final_trace_digests(child_events).values() if row["file"].endswith(".jsonl")]
        with (root / "produce/evidence" / parent / "events.jsonl").open() as log:
            parent_events = list(map(json.loads, log))
        parent_digests = _final_trace_digests(parent_events)
        if len(child_jsonl) == 1 and child_jsonl[0]["file"] in parent_digests:
            cfg, plays, events = _final_archive(root, parent, appended=child_jsonl[0])
            if not plays or len(rows) < 2 or rows[:len(plays)] != plays:
                raise ValueError("changed final trace")
            combined = [row for row in rows[:-1] if row.get("kind") != "resume"]
        elif (not parent_digests and len(rows) >= 3
              and rows[0].get("kind") == "resume" and rows[0].get("turn") == 1
              and rows[0].get("replayed") == 0):
            cfg, plays, events = _recover_pre_row0_turn1_opening(
                before, saved, current, rows, parent_events, child_events,
            )
            combined = plays
            pre_row0_resume = True
        else:
            cfg, plays, events = _final_archive(root, parent)
            combined = [row for row in (plays + rows[:-1]) if row.get("kind") != "resume"]
    else:
        before = saved
        cfg, archive_rows, events = _final_archive(root, source)
        if len(archive_rows) < 2:
            raise ValueError("unverified final trace")
        current, plays, rows = cfg, archive_rows[:-1], [archive_rows[-1]]
        combined = plays
    terminal = rows[-1]
    if (cfg.get("mults") == current.get("mults") and isinstance(cfg.get("mults"), dict)
            and any(not retry.road._sane_mult(v) for v in cfg["mults"].values())):
        spec_mults = (saved.get("last_battle_spec") or {}).get("mults")
        repaired, _ = retry.road.sanitize_setup_mults(cfg["mults"], spec_mults)
        if set(repaired) == set(cfg["mults"]) and all(retry.road._sane_mult(v) for v in repaired.values()):
            cfg = dict(cfg, mults=repaired)
            current = dict(current, mults=repaired)
    for i, row in enumerate(combined):
        if (i and row.get("mult") is None and combined[i-1].get("mult") is not None
                and all(combined[i-1].get(k) == row.get(k) for k in ("turn", "type", "turns_left"))):
            row["mult"] = combined[i-1]["mult"]
    result = terminal.get("result")
    valid_outcome = (
        (result == "合格" and 1 <= (terminal.get("rank") or 0) <= 3 and bool(terminal.get("score")))
        or (allow_failed and result == "不合格" and 3 <= len(terminal.get("rivals") or ()) <= 5)
    )
    if (terminal.get("kind") != "final" or not combined or terminal["turn"] != combined[-1]["turn"]
            or not 12 <= terminal["turn"] <= 16 or not valid_outcome
            or not saved["started_at"] <= terminal["t"] <= saved["updated_at"]
            or cfg["idol"] != current["idol"] or cfg["mults"] != current["mults"]
            or cfg["challenge"] != current["challenge"] or cfg["turns"] != current["turns"]
            or not retry._verified_final_schedule(cfg, current, combined)):
        raise ValueError("unverified final trace")
    read = cfg["deck_read"]
    hand = plays[0]["hand"]
    first_drink = next((p for p in combined if "drink_slots" in p), None)
    if (not pre_row0_resume and not read.get("opening")
            and cfg.get("from_turn") == 1 and read.get("source") == "piles"
            and read.get("turn_at_scan") == 1 and read.get("complete") is True
            and plays[0].get("turn") == 1
            and plays[0].get("turns_left") == len(cfg.get("turns") or ())
            and ((plays[0].get("hud") or {}).get("score") or 0) > 0
            and pile_scan.turn1_passive_opening_score(
                read.get("counts"),
                read.get("zones"),
                (cfg.get("rules") or {}).get("items") or (),
                (cfg.get("turns") or (None,))[0],
            )):
        import copy
        cfg = copy.deepcopy(cfg)
        cfg["deck_read"]["opening"] = True
        read = cfg["deck_read"]
    if not pre_row0_resume and (
            not read["opening"] or read["source"] != "piles" or read["counts"]["手札"] != len(hand)
            or plays[0]["turn"] != 1 or plays[0]["hand_partial"]
            or (first_drink is not None and first_drink["drink_slots"] != cfg["drinks"])
            or plays[0]["hud"]["hp"] != cfg["stamina"] or not before["started_at"] <= cfg["saved"] <= plays[0]["t"] <= before["updated_at"]
            or len({r["captured"] for r in events if r["event"] == "hud" and r["captured"] < plays[0]["t"]
                    and r["hud"]["hand"] == hand and not r["hud"]["select"]}) < 2):
        raise ValueError("unverified initial hand")
    # Never infer a permanent opening inventory from a later in-battle scan.
    cfg = _dedupe_dropped_plus_overcount(cfg, saved)
    read = cfg["deck_read"]
    zones = read["zones"]
    if (not pile_scan.verified_opening_read(read, cfg["deck"])
            or Counter(zones["手札"]) != Counter(hand)
            or {k: len(v) for k, v in zones.items()} != read["counts"]
            or Counter(n for zone in zones.values() for n in zone) != Counter(cfg["deck"])):
        raise ValueError("unverified initial inventory")
    cfg = _resolve_upgraded_customs(cfg, state, saved)
    from gk.exam import resolve
    custom_inst = cfg.get("custom_instances", {})
    records = {resolve.rules_canonical("card", r["name"]) or r["name"]: (r["record"], r["slot"])
               for r in custom_inst.values()}
    expected_records = {resolve.rules_canonical("card", name) or name: (r["variant"], r["slot"])
                        for name, r in state.custom_receipts.items()}
    if len(records) != len(custom_inst) or records != expected_records:
        raise ValueError("training records changed")
    state.last_battle_spec = saved["last_battle_spec"]
    retry.capture(state, cfg, {"is_lesson": False, "outcome": result, "score": terminal.get("mirror")}, before["started_at"])
    if not state.retry_context or state.retry_context.get("restriction"):
        raise ValueError("unverified retry setup")
    if result == "合格":
        state.retry_context["passing_trace"] = terminal
    return terminal


def recover_failed_exit_context(root, state):
    """Recover verified final retry context & prior failed observation for a parked
    `再挑戦確認` failed-exit modal from the linked archived final segment."""
    from gk.agent import produce as p

    if not root or not state or not state.campaign_origin:
        return None, None
    prior_obs = None
    for row in reversed(list(state.prior_history) + list(state.history)):
        obs = (row.get("final_retry") or {}).get("observed")
        if isinstance(obs, dict) and obs.get("rivals") and obs.get("pre_final_stats"):
            prior_obs = dict(obs)
            break
    if not prior_obs:
        return None, None
    candidates: list[str] = []
    if state.campaign_parent:
        candidates.append(state.campaign_parent)
    for src in reversed(list(state.campaign_sources or ())):
        if src and src not in candidates:
            candidates.append(src)
    for seg_id in candidates:
        if Path(seg_id).name != seg_id:
            continue
        run_path = Path(root) / "produce" / "runs" / f"{seg_id}.json"
        if not run_path.exists():
            continue
        try:
            saved = json.loads(run_path.read_text())
            if (saved.get("campaign_origin") != state.campaign_origin
                    or saved.get("idol") != state.idol
                    or (saved.get("last_battle_spec") or {}).get("kind") != "final"
                    or saved.get("week") != state.total_weeks):
                continue
            tmp = p.ProduceState.from_dict(saved)
            tmp.post_produce = False
            terminal = archived_review(Path(root), tmp, saved, allow_failed=True)
            if terminal.get("result") != "不合格" or terminal.get("rivals") != prior_obs["rivals"]:
                continue
            if tmp.retry_context and not tmp.retry_context.get("restriction"):
                if not state.last_battle_spec and saved.get("last_battle_spec"):
                    state.last_battle_spec = saved["last_battle_spec"]
                return tmp.retry_context, prior_obs
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return None, None


async def recover_failed_exit(run, root, state, source, first, guard):
    """Resume a produce parked on the failed-exit `再挑戦確認` modal with a verified free retry."""
    if not source or state.campaign_parent != source or not state.campaign_origin:
        raise ValueError("unlinked failed-exit modal")
    if retry.retries_used(root, state) >= 1:
        raise ValueError("final retry already used")
    if guard.classify(first).dangerous or retry.failed_exit_free_modal(first) is None:
        raise ValueError("free retry not verified on failed-exit modal")
    ctx, obs = recover_failed_exit_context(root, state)
    if not ctx or not obs:
        raise ValueError("missing verified final context for failed-exit modal")
    later = await run.scene(lambda v: v.ts > first.ts, "verify failed-exit free retry modal", timeout=18)
    if guard.classify(later).dangerous or retry.failed_exit_free_modal(later) is None:
        raise ValueError("failed-exit free retry modal changed")
    state.post_produce = False
    state.retry_context = dict(ctx, observation=obs, failed_exit_modal=True)
    return later


async def recover_failed_exit_dismiss(run, root, state, source, first, guard):
    """Resume a produce parked on the failed-exit `再挑戦確認` modal when no free retry
    is available/allowed, so the controller can safely dismiss via `プロデュース終了`."""
    from gk.agent import campaign_state

    if not source or state.campaign_parent != source or not state.campaign_origin or Path(source).name != source:
        raise ValueError("unlinked failed-exit modal")
    saved = json.loads((runs_dir(root) / (source + ".json")).read_text())
    if (saved.get("campaign_origin") != state.campaign_origin
            or saved.get("idol") != state.idol
            or not campaign_state._pending_failed_exit_modal(saved)):
        raise ValueError("unverified failed-exit campaign segment")
    if retry.failed_exit_free_modal(first) is not None and retry.retries_used(root, state) == 0:
        raise ValueError("free retry available on failed-exit modal")
    labels_first = retry._texts(first)
    if (guard.classify(first).dangerous
            or not retry.is_failed_exit_modal(first)
            or "不合格" not in labels_first
            or not any("失敗となります" in t for t in labels_first)):
        raise ValueError("failed-exit modal not verified")
    later = await run.scene(lambda v: v.ts > first.ts, "verify failed-exit modal", timeout=18)
    labels_later = retry._texts(later)
    if (guard.classify(later).dangerous
            or not retry.is_failed_exit_modal(later)
            or "不合格" not in labels_later
            or not any("失敗となります" in t for t in labels_later)):
        raise ValueError("failed-exit modal changed")
    state.post_produce = True
    state.retry_context = None
    return later


_ALLOWED_RESUME_CURRENCIES = frozenset(("free", "item-produce_continue-1", "retry_allowance"))


def _verify_resume_views(first, later, guard, state, err_msg, *, terminal=None):
    payments = []
    for view in (first, later):
        if guard.classify(view).dangerous or not retry._control(view, False):
            raise ValueError(err_msg)
        payment = retry._payment(view)
        if not payment or payment.get("currency") not in _ALLOWED_RESUME_CURRENCIES:
            raise ValueError(err_msg)
        payments.append(payment)
        obs = retry._ranking(view, state.retry_context)
        if not obs:
            raise ValueError(err_msg)
        if terminal and terminal["result"] == "不合格" and (obs["rank"] <= 3 or obs["rivals"] != terminal["rivals"]):
            raise ValueError("failed ranking not corroborated")
    if payments[0] != payments[1]:
        raise ValueError(err_msg)


async def _read_verified_resume_views(run, first, guard, state, err_msg, *, what, terminal=None):
    first = await retry._reread_unmodal_retry(run, guard, first)
    later = await run.scene(lambda v: v.ts > first.ts, what, timeout=18)
    later = await retry._reread_unmodal_retry(run, guard, later)
    _verify_resume_views(first, later, guard, state, err_msg, terminal=terminal)
    return later


async def _passing_read(run, root, state, saved, first, guard):
    passing_review(root, state, saved)
    return await _read_verified_resume_views(
        run, first, guard, state, "passing result or retry terms changed",
        what="verify passing final and retry terms",
    )


async def _archived_review_read(run, root, state, saved, first, guard):
    terminal = archived_review(root, state, saved, allow_failed=True)
    return await _read_verified_resume_views(
        run, first, guard, state, "final result or retry terms changed",
        what="verify final ranking and retry terms", terminal=terminal,
    )
