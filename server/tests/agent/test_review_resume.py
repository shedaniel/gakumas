"""Matching price, payment and identity evidence is needed even for the daily free retry."""
import json
from dataclasses import replace
from pathlib import Path
import pytest

from gk.agent import produce,review_resume,final_retry


def current():
    root=Path(__file__).resolve().parents[3]/"data/produce/reviews"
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
