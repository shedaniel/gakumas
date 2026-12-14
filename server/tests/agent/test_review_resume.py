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
