"""Frozen Agitato student, one second-run final, three actual menu contrasts."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np

import agitato_student as student
from agitato_medal import capture
from agitato_offer_check import inputs
import sys as _sys
from pathlib import Path as _Path
_EXAM_DIR = str(_Path(__file__).resolve().parents[2])
if _EXAM_DIR not in _sys.path:
    _sys.path.insert(0, _EXAM_DIR)
from produce_deck_review import DATA, ROOT

WEIGHTS = Path(__file__).with_name("agitato_student_model.json")
SHA = "5a305cef8cd1c3050149f8a3462b0af302e8cb696a9170af4e4cb08c5de77ff3"
SEEDS = list(range(56500000, 56500008))
# Original 26-card deck plus two replacements per menu. Keep all other slots.
PAGES = [(14,"164107",9,["天真爛漫","仕切り直し","覚醒"]),
         (15,"164107",29,["始まりの合図","エキサイト","パンプアップ"]),
         (16,"170708",3,["トークタイム","仕切り直し","静かな意志"])]


def weights():
    if hashlib.sha256(WEIGHTS.read_bytes()).hexdigest() != SHA:
        raise ValueError("changed weights")
    model = json.loads(WEIGHTS.read_text())
    if model["schema"] != student.SCHEMA or set(SEEDS).intersection(model["train_seeds"]):
        raise ValueError("schema or training overlap")
    return model


def setup():
    cfg = capture()
    old, old_pages = inputs()
    spec = dict(stamina=36, max_stamina=36, exam_kind="final", plan="センス",
                drinks=["厳選初星マキアート","アイスコーヒー"],
                **{k: cfg[k] for k in ("extra_draw","turns","mults","deck")},
                **{k: cfg["rules"][k] for k in ("events","items","custom_instances")})
    assert cfg["drinks"] == ["厳選初星マキアート","アイスコーヒ一"]
    arms = [spec["deck"]]
    cards = json.loads((ROOT/"server/gk/exam/rules/cards.json").read_text())
    for week,stamp,step,page in PAGES:
        path, = (DATA/"produce/runs").glob(f"20261212-{stamp}-*Agitato*.json")
        history = json.loads(path.read_text())["history"]
        event, = (e for e in history if e["step"]==step)
        if week == 15:
            receipt, = (e for e in history if e["step"] == 31)
            assert receipt["planned_tap"]["label"] == "始まりの合図+"
        assert event["week"] == week
        assert [r["candidate"] for r in event["recommendation"]["ranked"]] == page
        owned = page[0]+"+" if week == 15 else page[0]
        assert arms[0].count(owned) == 1
        for card in page[1:]:
            arm = arms[0].copy()
            arm[arm.index(owned)] = card
            assert "unique" not in cards[card]["flags"] or sum(n.rstrip("+")==card for n in arm)==1
            arms.append(arm)
    prior = [old["deck"]]+[[c if n==page[0] else n for n in old["deck"]]
                           for page in old_pages for c in page[1:]]
    # Require a material distribution shift against all five original decks.
    overlap = [sum((Counter(a)&Counter(b)).values()) for a in arms for b in prior]
    assert len({tuple(a) for a in arms}) == 7 and (min(overlap),max(overlap)) == (9,11)
    return spec,arms


def generate(out):
    weights()
    spec,arms = setup()
    out.mkdir()
    student.build(out)
    (out/"spec").rename(out/"training_spec")
    (out/"transfer_spec").write_text(json.dumps([spec,arms,SEEDS],ensure_ascii=False))
    with (out/"rows.jsonl").open("x") as log:
        subprocess.run([out/"student","transfer",WEIGHTS],input=json.dumps([spec,arms,SEEDS]),
                       cwd=ROOT,text=True,stdout=log,check=True,timeout=360)


def validate(data):
    """Keep only complete, ordered seed blocks. No dropping difficult states."""
    ids = [(seed, arm) for seed in SEEDS for arm in range(7)]
    if [(r["seed"],r["arm"]) for r in data] != ids:
        raise ValueError("expected eight complete paired seed blocks")
    for r in data:
        if not r["rows"] or not all(np.isfinite(r[k]) for k in ("q","student","score")):
            raise ValueError("incomplete final")
        for row in r["rows"]:
            x = np.asarray(row["x"])
            n = len(row["names"])
            if (n < 2 or not 0 <= row["y"] < n or x.shape != (n,23) or not np.isfinite(x).all()
                    or not np.all(x[:,student.ACTION:] == x[0,student.ACTION:])):
                raise ValueError("invalid transfer move")


def interval(values):
    # Paired t interval with 7 degrees of freedom. Each of the eight distinct
    # seeds is one observation, regardless of how many arms or moves it yielded.
    if len(values) != 8:
        raise ValueError("expected one contrast per seed")
    avg = np.mean(values)
    half = 2.364624251 * np.std(values, ddof=1) / np.sqrt(8)
    return [round(x,2) for x in (avg,avg-half,avg+half)]


def rank_summary(matrix):
    """Three shared-reference menus, each containing two alternative cards."""
    menus = []
    comparisons = []
    for i,(week,_,_,page) in enumerate(PAGES):
        cols = [0,2*i+1,2*i+2]
        s = matrix[:,cols,:]
        if week == 15:
            page = [page[0]+"+", *page[1:]]
        menus.append(dict(week=week, page=page, means=s.mean(axis=0).round().tolist(),
                          top=np.argmax(s.mean(axis=0),axis=0).tolist()))
        for a,b in [(1,0),(2,0),(2,1)]:
            d = s[:,a,:]-s[:,b,:]
            comparisons.append(dict(week=week, contrast=[page[a],page[b]],
                                    q=interval(d[:,0]),student=interval(d[:,1]),search=interval(d[:,2]),
                                    bias=interval(d[:,1]-d[:,2])))
    return menus,comparisons


def report(out):
    model = weights()
    spec,arms = setup()
    if json.loads((out/"transfer_spec").read_text()) != [spec,arms,SEEDS]:
        raise ValueError("mismatched transfer deck or seed manifest")
    data = student.read(out/"rows.jsonl")
    validate(data)
    all_rows = [row for r in data for row in r["rows"]]
    # Only the move names and features enter either inference implementation.
    payload = "".join(json.dumps([r["names"],r["x"]])+"\n" for r in all_rows)
    rust = subprocess.check_output([out/"student","verify",WEIGHTS],input=payload,text=True)
    logits = student.logits(all_rows,model["names"],np.asarray(model["weights"]))
    np.testing.assert_allclose(np.concatenate(list(map(json.loads,rust.splitlines()))),logits,
                               rtol=1e-10,atol=1e-9)
    scores = np.asarray([[r[k] for k in ("q","student","score")] for r in data]).reshape(8,7,3)
    # Aggregate across arms within seed. Actions within each final are dependent.
    per_final = []
    hits = []
    unseen = []
    offset = 0
    for r in data:
        start = len(hits)
        for row in r["rows"]:
            n = len(row["names"])
            hits.append((row["y"] == np.argmax(np.asarray(row["x"])[:,0]),
                         row["y"] == np.argmax(logits[offset:offset+n])))
            unseen.append(row["names"][row["y"]] not in model["names"])
            offset += n
        per_final.append(np.mean(hits[start:],axis=0))
    per_seed = np.mean(np.asarray(per_final).reshape(8,7,2),axis=1)
    menu,contrasts = rank_summary(scores)
    print(json.dumps(dict(moves=len(hits), move_agreement=np.mean(hits,axis=0).tolist(),
                          unseen_chosen=int(sum(unseen)),
                          unseen_move_agreement=np.mean(np.asarray(hits)[unseen],axis=0).tolist(),
                          clustered_pp=interval(100*(per_seed[:,1]-per_seed[:,0])),
                          means=scores.mean(axis=(0,1)).tolist(),
                          seeds_below_search=int(np.sum(scores[:,:,1].mean(axis=1) < scores[:,:,2].mean(axis=1))),
                          student_minus_q=interval((scores[:,:,1]-scores[:,:,0]).mean(axis=1)),
                          student_minus_search=interval((scores[:,:,1]-scores[:,:,2]).mean(axis=1)),
                          menus=menu, contrasts=contrasts),ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    parser.add_argument("--generate",action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if args.generate:
        generate(out)
    report(out)
