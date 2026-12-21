"""Matching price, payment and identity evidence is needed even for the daily free retry."""
import json
from dataclasses import replace
import pytest

from gk.agent import produce,review_resume,final_retry
from gk.config import CONFIG


def current():
    root=CONFIG.data/"produce/reviews"
    path=root/"20261212-afterretry.json"
    if not path.exists():
        pytest.skip("local retry modal")
    return produce._as_view(json.loads(path.read_text())["payload"])


def test_intact_free_reroll_receipt():
    v=current()
    button,balance,remaining=review_resume.free_dialog(v)
    assert button.text=="決定" and balance=="239" and remaining=="3/3"
    assert final_retry._payment(v)=={"currency":"free","amount":0,"display":"本日あと1回無料"}


@pytest.mark.parametrize("bad",["fee","title","missing","partial","duplicate","changed","unrelated"])
def test_mismatched_retry_receipt(bad):
    v=current()
    if bad=="fee":
        v.elements.append(produce.El("text",(.2,.55,.3,.05),"ジュエル"))
    if bad=="title":
        v.elements=[e for e in v.elements if e.text!="再挑戦確認"]
    if bad=="missing":
        v.elements=[e for e in v.elements if not (e.kind=="icon" and e.text=="239")]
    if bad=="partial":
        v.elements=[e for e in v.elements if e.text!="本日あと1回無料"]
    if bad=="duplicate":
        v.elements.append(next(e for e in v.elements if e.text=="決定"))
    if bad=="changed":
        v.elements=[replace(e,text="238") if e.kind=="icon" and e.text=="239" else e for e in v.elements]
    if bad=="unrelated":
        v.elements=[e for e in v.elements if "再抽選" not in e.text]
    assert review_resume.free_dialog(v) is None


def test_passing_rank_linked_to_turn_one_and_two_matching_hands(monkeypatch, tmp_path):
    root=CONFIG.data
    source=next(root.glob("produce/runs/20261213-174435-*.json"),None)
    if not source:
        pytest.skip("private passing review absent")
    saved=json.loads(source.read_text())
    state=produce.ProduceState.from_dict(saved)
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: tmp_path/"unused")
    archive = review_resume._final_archive
    parent = saved["campaign_parent"]
    cfg, plays, events = archive(root, parent)
    assert [row["play"] for row in plays] == ["drink:初星スペシャル青汁", "スリリング"]
    with pytest.raises(ValueError, match="unverified initial inventory"):
        review_resume.passing_review(root,state,saved)
    # Only the fixture reconstructs the collapsed duplicate from two matching hands.
    read = cfg["deck_read"]
    read["zones"]["手札"] = plays[0]["hand"]
    cfg["deck"] = [n for k in ("手札", "山札", "捨札", "除外") for n in read["zones"][k]]
    read.update(complete=True, observed_count=len(cfg["deck"]), observed=dict(read["counts"]))
    monkeypatch.setattr(review_resume, "_final_archive",
                        lambda root, segment: (cfg, plays, events) if segment == parent else archive(root, segment))
    review_resume.passing_review(root,state,saved)
    with (root/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view=produce._as_view(row["scene"])
    ctx=state.retry_context
    assert len(ctx["config"]["deck"]) == 26
    assert len(ctx["config"]["drinks"]) == 3
    assert final_retry._ranking(view,ctx)["score"] == 207892
    ctx["passing_trace"]["score"] += 1
    assert final_retry._ranking(view,ctx) is None


def test_w18_incomplete_final_rules_resume_and_single_char_next_control(monkeypatch, tmp_path):
    """Reproduce 20261221-005836 resume on W18 ranking where 本番前夜 upgraded to 本番前夜+
    after training (leaving `custom_unresolved=['本番前夜+']` / `incomplete final rules`)
    and `次へ` OCR'd as `次`."""
    import asyncio
    import time
    from gk.agent.produce_guard import ProduceGuard
    from test_final_retry import Fresh

    root = CONFIG.data
    source = root / "produce/runs/20261221-005836-初-legend-葛城リーリヤ_白線_.json"
    if not source.exists():
        pytest.skip("local 20261221-005836 W18 run absent")
    saved = json.loads(source.read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete final rules",
    }

    def ranking_scene(cost=final_retry.FREE, next_label="次"):
        return produce._as_view({
            "ms": 568, "size": [540, 960], "misses": 10, "ts": time.time(),
            "elements": [
                {"kind": "button", "box": [0.037, 0.4302, 0.2074, 0.1042], "text": "3rd", "score": 0.956, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.4302, 0.4241, 0.1042], "text": "葛城リーリヤ 180,478Pt", "score": 0.999, "state": "dim"},
                {"kind": "button", "box": [0.6685, 0.4302, 0.2944, 0.1042], "text": "ログ", "score": 0.987, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.5427, 0.9259, 0.1042], "text": "4th 篠澤広 130,882Pt", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.6552, 0.2074, 0.1042], "text": "5th", "score": 0.981, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.6552, 0.7185, 0.1042], "text": "春野 しおり 118,551Pt", "score": 0.928, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.7677, 0.9259, 0.0656], "text": "赤羽カオリ", "score": 0.979, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8625, 0.2556, 0.0437], "text": "再挑戦", "score": 0.97, "state": "secondary"},
                {"kind": "button", "box": [0.3259, 0.8562, 0.3519, 0.0583], "text": next_label, "score": 1.0, "state": "primary"},
                {"kind": "text", "box": [0.037, 0.2271, 0.1556, 0.0667], "text": "1st", "score": 0.983},
                {"kind": "text", "box": [0.2944, 0.224, 0.1722, 0.0323], "text": "紫雲 清夏", "score": 0.96},
                {"kind": "text", "box": [0.2944, 0.2615, 0.1981, 0.0271], "text": "391,093Pt", "score": 0.97},
                {"kind": "text", "box": [0.2963, 0.3375, 0.1704, 0.0292], "text": "有村麻央", "score": 1.0},
                {"kind": "text", "box": [0.1056, 0.3677, 0.0759, 0.024], "text": "nd", "score": 0.933},
                {"kind": "text", "box": [0.2963, 0.376, 0.1944, 0.025], "text": "250,599Pt", "score": 0.981},
                *([{"kind": "text", "box": [0.0296, 0.8385, 0.2278, 0.024], "text": cost, "score": 0.999}] if cost else []),
            ],
        })

    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: tmp_path / "unused.json")
    state = produce.ProduceState.from_dict(saved)
    state.campaign_parent = saved["run_id"]
    first = ranking_scene()
    run = Fresh([ranking_scene(), ranking_scene()])
    later = asyncio.run(review_resume.recover(run, root, state, saved["run_id"], first, ProduceGuard()))
    ctx = state.retry_context
    assert ctx is not None and ctx["restriction"] is None
    assert not ctx["config"]["rules"]["partial"]
    assert {r["name"] for r in ctx["config"]["rules"]["custom_instances"].values()} == set(state.custom_receipts)

    # Evaluate and plan a guarded keep_final tap on the primary `次` control (no hardcoded coords).
    monkeypatch.setattr(
        final_retry, "_evaluate",
        lambda c, o: {
            "retry": False, "reason": "keep: mean gain -1942.1", "semantics": "last",
            "delta": -1942.1, "lower_gain": -2007.0, "midterm_included": True,
            "current_evaluation": 15121, "score_is_bound": False,
            "scenarios": [{"ss_plus_probability": 0.0, "worse_probability": 1.0}],
        },
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, root, state, ProduceGuard(), later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次"
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "次").centre)
    assert not list(tmp_path.glob("*"))

    # Paid retries must still be refused by review_resume.recover.
    for paid in ("再挑戦チケット×1", "ジュエル50", ""):
        st_paid = produce.ProduceState.from_dict(saved)
        st_paid.campaign_parent = saved["run_id"]
        with pytest.raises(ValueError, match="final result or retry terms changed"):
            asyncio.run(review_resume.recover(
                Fresh([ranking_scene(paid)]), root, st_paid, saved["run_id"], ranking_scene(paid), ProduceGuard()
            ))

    # Fail closed if saved deck does NOT account for the extra 本番前夜+ copy via a base 本番前夜 upgrade.
    bad_saved = dict(saved, deck=[c for c in saved["deck"] if c != "本番前夜"])
    st_bad = produce.ProduceState.from_dict(bad_saved)
    with pytest.raises(ValueError, match="training records changed"):
        review_resume.archived_review(root, st_bad, bad_saved, allow_failed=True)
