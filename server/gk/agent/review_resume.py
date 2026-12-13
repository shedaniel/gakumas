"""Resume review of an unspent final retry after an incomplete ranking read."""
import json
from pathlib import Path

from gk.agent import final_retry as retry


async def recover(run, root, state, source, first, guard):
    from gk.agent import produce as p

    if not source or source!=state.campaign_parent or Path(source).name != source:
        raise ValueError("unlinked review")
    saved = json.loads((root/"produce"/"runs"/(source+".json")).read_text())
    rows = saved["history"]
    last = rows[-1]
    if not last.get("final_retry"):
        if (last.get("screen") == "exam_ranking" and last.get("reason") == "unverified final ranking"
                and rows[-2].get("screen") == "lesson_or_exam"):
            return await _passing_read(run, root, state, saved, first, guard)
        return first
    review = last["final_retry"]
    if (last.get("planned_tap") or last.get("screen")!="exam_ranking" or len(rows)<2
            or rows[-2].get("screen")!="lesson_or_exam" or saved["status"]!="stopped"
            or saved["last_battle_spec"]["kind"]!="final" or saved["campaign_origin"]!=state.campaign_origin
            or retry._claim_path(root,state.campaign_origin).exists()
            or review["payment"]["currency"]!="free" or review["payment"]["amount"]!=0):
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
                and terminal.get("turn")==12 and terminal.get("result")=="不合格"
                and terminal.get("rivals")==review["observed"]["rivals"]):
            linked.append(path.name)
    if len(linked)!=1:
        raise ValueError("no unique final trace")
    original=retry.linked_opening(root,recorded,linked[0],stage,
                                  (recorded.campaign_origin,tuple(recorded.campaign_sources)))
    if not original:
        raise ValueError("missing verified opening")
    later=await run.scene(lambda v:v.ts>first.ts,"reread ranking and free retry",timeout=18)
    state.last_battle_spec=recorded.last_battle_spec
    retry.capture(state,original[0],{"is_lesson":False,"outcome":"不合格"},original[1])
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
            or any(q in text for q in retry.BLOCK if q!="プロデュース終了")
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
    if not source or state.campaign_parent!=source or not state.campaign_origin or state.post_produce:
        raise ValueError("unlinked retry prompt")
    claim=retry._claim_path(root,state.campaign_origin)
    approval=json.loads(claim.read_text())
    saved=json.loads((root/"produce"/"runs"/(source+".json")).read_text())
    events=[e for e in saved["history"] if e.get("planned_tap")]
    if len(events)!=1:
        raise ValueError("unmatched retry request")
    ev=events[0]
    if (approval["run_id"]!=source or approval["origin"]!=state.campaign_origin or approval["idol"]!=state.idol
            or approval["phase"]!="request" or approval["label"]!="再挑戦" or approval["decision"]!="allow"
            or approval["payment"]!={"currency":"free","amount":0,"display":retry.FREE}
            or not saved["started_at"]<=approval["ts"]<=saved["updated_at"] or saved["status"]!="stopped"
            or saved["dry_run"] or ev["recommendation"]["action"]!="retry_final"
            or ev["final_retry"]["payment"]!=approval["payment"] or not retry._positive(ev["final_retry"]["forecast"])
            or claim.with_suffix(".confirmation.json").exists()):
        raise ValueError("retry not reserved for this exact segment")
    prior=json.loads((root/"produce"/"runs"/(saved["campaign_parent"]+".json")).read_text())
    old=p.ProduceState.from_dict(prior)
    stage_path=root/"road"/"stages"/(state.idol+"-produce-final.json")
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
    later=await run.scene(lambda v:v.ts>first.ts,"verify unchanged free retry",timeout=18)
    one,two=free_dialog(first),free_dialog(later)
    if not one or not two or one[1:]!=two[1:] or any(guard.classify(v).dangerous for v in (first,later)):
        raise ValueError("free retry not corroborated")
    state.last_battle_spec=prior["last_battle_spec"]
    retry.capture(state,original[0],{"is_lesson":False,"outcome":"不合格"},original[1])
    if not state.retry_context or state.retry_context.get("restriction"):
        raise ValueError("unavailable original retry stage")
    state.retry_context.update(decision=ev["final_retry"]["forecast"],observation=ev["final_retry"]["observed"],
        pending_ticket=True,reservation=approval,payment=approval["payment"],summary=ev["final_retry"]["summary"],
        sent=first.ts,free_receipt=two[1:])
    return later


def _final_archive(root, segment):
    """Use only the unique trace and immutable config linked by the evidence recorder."""
    import hashlib
    with (root/"produce/evidence"/segment/"events.jsonl").open() as log:
        events = list(map(json.loads, log))
    files = {}
    for row in events:
        if row["event"] != "trace_digest" or "-produce-final-" not in row["file"]:
            continue
        name = row["file"]
        if Path(name).name != name:
            raise ValueError("invalid trace path")
        raw = (root/"road/traces"/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("changed final trace")
        files[name] = raw
    path, = [n for n in files if n.endswith(".jsonl")]
    cfg = json.loads(files[path.removesuffix(".jsonl")+".config.json"])
    return cfg, list(map(json.loads, files[path].splitlines())), events


def passing_review(root, state, saved):
    from collections import Counter
    from gk.agent import produce

    source = saved["run_id"]
    parent = saved["campaign_parent"]
    if (not parent or parent != saved["history"][0].get("resume_exam")
            or saved["status"] != "stopped" or saved["campaign_origin"] != state.campaign_origin
            or saved["last_battle_spec"]["kind"] != "final" or saved["week"] != state.total_weeks
            or saved["history"][-1].get("planned_tap") or retry._claim_path(root,state.campaign_origin).exists()):
        raise ValueError("not a linked unspent final")
    before = json.loads((root/"produce/runs"/(parent+".json")).read_text())
    if (before["campaign_origin"] != state.campaign_origin or before["status"] != "failed"
            or before["last_battle_spec"]["kind"] != "final" or before["idol"] != state.idol):
        raise ValueError("unlinked original final")
    cfg, plays, events = _final_archive(root, parent)
    current, rows, _ = _final_archive(root, source)
    terminal = rows[-1]
    for i, row in enumerate(rows[:-1]):
        if (i and row.get("mult") is None and rows[i-1].get("mult") == rows[i+1].get("mult")
                and all(rows[i-1].get(k) == row[k] == rows[i+1].get(k)
                        for k in ("turn", "type", "turns_left"))):
            row["mult"] = rows[i-1]["mult"]
    if (terminal.get("kind") != "final" or terminal["turn"] != 12 or terminal["result"] != "合格"
            or not 1 <= terminal["rank"] <= 3 or not terminal.get("score")
            or not saved["started_at"] <= terminal["t"] <= saved["updated_at"]
            or cfg["idol"] != current["idol"] or cfg["mults"] != current["mults"]
            or cfg["challenge"] != current["challenge"] or cfg["turns"] != current["turns"]
            or not retry._verified_final_schedule(cfg, current, plays + rows[:-1])):
        raise ValueError("unverified final trace")
    read = cfg["deck_read"]
    hand = plays[0]["hand"]
    # The pile scan may collapse two identical adjacent titles. The complete rack
    # before any action and the later turn-one inventory must independently agree.
    if (not read["opening"] or read["source"] != "piles" or read["counts"]["手札"] != len(hand)
            or plays[0]["turn"] != 1 or plays[0]["hand_partial"] or plays[0]["drink_slots"] != cfg["drinks"]
            or plays[0]["hud"]["hp"] != cfg["stamina"] or not before["started_at"] <= cfg["saved"] <= plays[0]["t"] <= before["updated_at"]
            or len({r["captured"] for r in events if r["event"] == "hud" and r["captured"] < plays[0]["t"]
                    and r["hud"]["hand"] == hand and not r["hud"]["select"]}) < 2):
        raise ValueError("unverified initial hand")
    missing = Counter(hand) - Counter(read["zones"]["手札"])
    if (len(plays) != 2 or plays[0]["play"] != "drink:初星スペシャル青汁" or plays[1]["play"] != "スリリング"
            or plays[1]["turn"] != 1 or plays[1]["hand"][:-1] != hand
            or sum(missing.values()) != 1 or not set(missing) <= set(read["zones"]["手札"])
            or read["tab_count"] != len(cfg["deck"])+1 or not current["deck_read"]["complete"]
            or current["from_turn"] != 1 or not current["deck_read"]["opening"]
            or Counter(current["deck"]) != Counter(cfg["deck"]) + missing + Counter([plays[1]["hand"][-1], "眠気"])
            or any(len(read["zones"][k]) != n for k,n in read["counts"].items() if k != "手札")):
        raise ValueError("unverified inventory difference")
    records = {r["name"]:(r["record"],r["slot"]) for r in cfg.get("custom_instances",{}).values()}
    if records != {name:(r["variant"],r["slot"]) for name,r in state.custom_receipts.items()}:
        raise ValueError("training records changed")
    cfg["deck"].extend(missing.elements())
    read["zones"]["手札"] = hand
    read.update(complete=True, observed_count=len(cfg["deck"]), observed=dict(read["counts"]),
                recovery="two opening HUDs and linked turn-one scan")
    state.last_battle_spec = saved["last_battle_spec"]
    retry.capture(state, cfg, {"is_lesson":False,"outcome":"合格"}, before["started_at"])
    if not state.retry_context or state.retry_context.get("restriction"):
        raise ValueError("unverified retry setup")
    state.retry_context["passing_trace"] = terminal


async def _passing_read(run, root, state, saved, first, guard):
    passing_review(root, state, saved)
    later = await run.scene(lambda v:v.ts > first.ts, "verify passing final and free retry", timeout=18)
    for view in (first, later):
        if (guard.classify(view).dangerous or not retry._control(view, False)
                or (retry._payment(view) or {}).get("currency") != "free"
                or not retry._ranking(view, state.retry_context)):
            raise ValueError("passing result or retry terms changed")
    return later
