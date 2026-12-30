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

    # Jewel / blocked / empty retries must still be refused by review_resume.recover.
    for blocked in ("ジュエル50", "再挑戦チケット購入", "あと0回", ""):
        st_paid = produce.ProduceState.from_dict(saved)
        st_paid.campaign_parent = saved["run_id"]
        with pytest.raises(ValueError, match="final result or retry terms changed"):
            asyncio.run(review_resume.recover(
                Fresh([ranking_scene(blocked)]), root, st_paid, saved["run_id"], ranking_scene(blocked), ProduceGuard()
            ))

    # Fail closed if saved deck does NOT account for the extra 本番前夜+ copy via a base 本番前夜 upgrade.
    bad_saved = dict(saved, deck=[c for c in saved["deck"] if c != "本番前夜"])
    st_bad = produce.ProduceState.from_dict(bad_saved)
    with pytest.raises(ValueError, match="training records changed"):
        review_resume.archived_review(root, st_bad, bad_saved, allow_failed=True)


def test_final_archive_resume_exam_append_and_tamper(tmp_path):
    """Parent prefix sha256 + child full-file sha256 verify an appended resume_exam trace,
    while any tamper in the parent prefix, appended tail, boundary, or config fails closed."""
    import hashlib

    traces_dir = tmp_path / "road/traces"
    traces_dir.mkdir(parents=True)
    name = "葛城リーリヤ【白線】-produce-final-1797917540.jsonl"
    cfg_name = name.removesuffix(".jsonl") + ".config.json"

    prefix_lines = [
        {"turn": 1, "turns_left": 12, "play": "drink:おしゃれハーブティー"},
        {"turn": 1, "turns_left": 12, "play": "究極スマイル"},
    ]
    suffix_lines = [
        {"kind": "resume", "turn": 1, "turns_left": 12},
        {"turn": 1, "turns_left": 12, "play": "SKIP"},
        {"kind": "final", "turn": 13, "result": "合格", "score": 185549, "rank": 3},
    ]
    prefix_bytes = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in prefix_lines).encode()
    suffix_bytes = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in suffix_lines).encode()
    full_bytes = prefix_bytes + suffix_bytes
    cfg_bytes = json.dumps({"idol": "葛城リーリヤ【白線】", "from_turn": 1}).encode()

    trace_path = traces_dir / name
    cfg_path = traces_dir / cfg_name
    trace_path.write_bytes(full_bytes)
    cfg_path.write_bytes(cfg_bytes)

    def write_events(seg, trace_bytes_len, trace_sha, cfg_sha):
        ev_dir = tmp_path / "produce/evidence" / seg
        ev_dir.mkdir(parents=True, exist_ok=True)
        rows = [
            {"event": "trace_digest", "file": name, "bytes": trace_bytes_len, "sha256": trace_sha},
            {"event": "trace_digest", "file": cfg_name, "bytes": len(cfg_bytes), "sha256": cfg_sha},
        ]
        (ev_dir / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return rows[0]

    parent_sha = hashlib.sha256(prefix_bytes).hexdigest()
    child_sha = hashlib.sha256(full_bytes).hexdigest()
    cfg_sha = hashlib.sha256(cfg_bytes).hexdigest()

    write_events("parent-seg", len(prefix_bytes), parent_sha, cfg_sha)
    child_digest = write_events("child-seg", len(full_bytes), child_sha, cfg_sha)

    # Without appended child digest, parent's pre-append digest still fails closed against the longer file.
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume._final_archive(tmp_path, "parent-seg")

    # With verified child digest, parent prefix and child full file both verify cleanly.
    cfg_p, plays_p, _ = review_resume._final_archive(tmp_path, "parent-seg", appended=child_digest)
    cfg_c, rows_c, _ = review_resume._final_archive(tmp_path, "child-seg")
    assert cfg_p == cfg_c
    assert plays_p == prefix_lines
    assert rows_c == prefix_lines + suffix_lines

    # Tampered parent prefix fails closed even if child's full-file sha256 is recomputed.
    tampered_prefix = prefix_bytes.replace(b"12", b"11", 1) + suffix_bytes
    trace_path.write_bytes(tampered_prefix)
    forged_child = write_events(
        "child-seg", len(tampered_prefix), hashlib.sha256(tampered_prefix).hexdigest(), cfg_sha
    )
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume._final_archive(tmp_path, "parent-seg", appended=forged_child)

    # Tampered appended tail fails closed even though the parent prefix is untouched.
    tampered_tail = prefix_bytes + suffix_bytes.replace(b"185549", b"185548", 1)
    trace_path.write_bytes(tampered_tail)
    write_events("child-seg", len(full_bytes), child_sha, cfg_sha)
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume._final_archive(tmp_path, "child-seg")
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume._final_archive(tmp_path, "parent-seg", appended=child_digest)

    # Mid-line prefix boundary (not ending in newline) fails closed.
    trace_path.write_bytes(full_bytes)
    bad_len = len(prefix_bytes) - 1
    write_events("parent-seg", bad_len, hashlib.sha256(full_bytes[:bad_len]).hexdigest(), cfg_sha)
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume._final_archive(tmp_path, "parent-seg", appended=child_digest)


def test_resume_exam_appended_same_trace_review_and_tamper(monkeypatch, tmp_path):
    """Reproduce 20261222-054105 (resume_exam child appending to 20261222-053004's final trace)."""
    import hashlib
    import shutil

    root = CONFIG.data
    parent = "20261222-053004-初-legend-葛城リーリヤ_白線_"
    source = "20261222-054105-初-legend-葛城リーリヤ_白線_"
    trace_name = "葛城リーリヤ【白線】-produce-final-1797917540.jsonl"
    cfg_name = trace_name.removesuffix(".jsonl") + ".config.json"

    if not (root / "produce/runs" / f"{source}.json").exists():
        pytest.skip("local 20261222-054105 appended resume_exam run absent")

    for rel in (
        f"produce/runs/{parent}.json",
        f"produce/runs/{source}.json",
        f"produce/evidence/{parent}/events.jsonl",
        f"produce/evidence/{source}/events.jsonl",
        f"road/traces/{trace_name}",
        f"road/traces/{cfg_name}",
    ):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dst)

    saved = json.loads((tmp_path / f"produce/runs/{source}.json").read_text())
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: tmp_path / "unused.json")

    state = produce.ProduceState.from_dict(saved)
    state.campaign_parent = source
    terminal = review_resume.archived_review(tmp_path, state, saved, allow_failed=True)
    assert terminal["result"] == "合格"
    assert terminal["rank"] == 3
    assert terminal["score"] == 185549
    assert state.retry_context is not None
    assert state.retry_context["restriction"] is None
    assert state.retry_context["passing_trace"] == terminal

    # Tampering 1 byte in the appended tail must still raise changed final trace.
    trace_path = tmp_path / "road/traces" / trace_name
    orig_bytes = trace_path.read_bytes()
    tampered_tail = orig_bytes[:-2] + (b"0" if orig_bytes[-2:-1] != b"0" else b"1") + orig_bytes[-1:]
    trace_path.write_bytes(tampered_tail)
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)

    # Tampering 1 byte in the parent prefix (keeping valid JSON) must fail even if child's trace_digest is rewritten.
    tampered_prefix = orig_bytes.replace(b'"turns_left": 12', b'"turns_left": 11', 1)
    assert tampered_prefix != orig_bytes
    trace_path.write_bytes(tampered_prefix)
    child_ev_path = tmp_path / f"produce/evidence/{source}/events.jsonl"
    child_sha = hashlib.sha256(tampered_prefix).hexdigest()
    updated_lines = []
    for line in child_ev_path.read_text().splitlines():
        row = json.loads(line)
        if row.get("event") == "trace_digest" and row.get("file") == trace_name:
            row["sha256"] = child_sha
            row["bytes"] = len(tampered_prefix)
        updated_lines.append(json.dumps(row, ensure_ascii=False))
    child_ev_path.write_text("\n".join(updated_lines) + "\n")
    with pytest.raises(ValueError, match="changed final trace"):
        review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)


def test_review_resume_paid_remaining_allows_keep_final_and_blocks_retry_final(monkeypatch, tmp_path):
    """Unmodalized exam_ranking with あと3回 + 再挑戦 (no 無料, _payment is None) still
    verifies ranking and allows keep_final (次へ), while strictly blocking retry_final."""
    import asyncio
    import shutil
    import time
    from gk.agent.produce_guard import GuardBlocked, ProduceGuard
    from test_final_retry import Fresh

    root = CONFIG.data
    parent = "20261222-053004-初-legend-葛城リーリヤ_白線_"
    source = "20261222-054105-初-legend-葛城リーリヤ_白線_"
    trace_name = "葛城リーリヤ【白線】-produce-final-1797917540.jsonl"
    cfg_name = trace_name.removesuffix(".jsonl") + ".config.json"

    if not (root / "produce/runs" / f"{source}.json").exists():
        pytest.skip("local 20261222-054105 appended resume_exam run absent")

    for rel in (
        f"produce/runs/{parent}.json",
        f"produce/runs/{source}.json",
        f"produce/evidence/{parent}/events.jsonl",
        f"produce/evidence/{source}/events.jsonl",
        f"road/traces/{trace_name}",
        f"road/traces/{cfg_name}",
    ):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dst)

    saved = json.loads((tmp_path / f"produce/runs/{source}.json").read_text())
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: tmp_path / "unused-claim.json")

    def live_ranking_scene(badge="あと3回"):
        return produce._as_view({
            "ms": 712, "size": [540, 960], "misses": 11, "ts": time.time(),
            "elements": [
                {"kind": "text", "box": [0.0352, 0.2271, 0.1593, 0.0688], "text": "1st", "score": 0.985},
                {"kind": "text", "box": [0.2926, 0.2219, 0.1741, 0.0344], "text": "紫雲 清夏", "score": 0.927},
                {"kind": "text", "box": [0.2963, 0.2635, 0.1963, 0.025], "text": "394,099Pt", "score": 0.984},
                {"kind": "text", "box": [0.2981, 0.3375, 0.1685, 0.0292], "text": "有村 麻央", "score": 0.961},
                {"kind": "text", "box": [0.1056, 0.3677, 0.0759, 0.024], "text": "nd", "score": 0.93},
                {"kind": "text", "box": [0.2926, 0.3729, 0.2, 0.0302], "text": "251,199Pt", "score": 0.99},
                {"kind": "text", "box": [0.0444, 0.4531, 0.1481, 0.0625], "text": "3rd", "score": 0.959},
                {"kind": "text", "box": [0.2963, 0.4479, 0.2444, 0.0323], "text": "葛城リーリヤ", "score": 0.998},
                {"kind": "text", "box": [0.2981, 0.4885, 0.1944, 0.024], "text": "185,549pt", "score": 0.947},
                {"kind": "text", "box": [0.8481, 0.474, 0.0611, 0.0198], "text": "ログ", "score": 0.995},
                {"kind": "button", "box": [0.037, 0.5427, 0.9259, 0.1042], "text": "4th 篠澤広 158,426Pt", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.6552, 0.2074, 0.1042], "text": "5th", "score": 0.978, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.6552, 0.7185, 0.1042], "text": "春野 しおり 132,972Pt", "score": 0.928, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.7677, 0.9259, 0.0656], "text": "赤羽カオリ", "score": 0.99, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8615, 0.2556, 0.0448], "text": "再挑戦", "score": 0.97, "state": "secondary"},
                {"kind": "button", "box": [0.3259, 0.8562, 0.3519, 0.0583], "text": "次へ", "score": 1.0, "state": "primary"},
                *([{"kind": "text", "box": [0.0278, 0.8375, 0.1241, 0.026], "text": badge, "score": 0.994}] if badge else []),
            ],
        })

    # 1) _payment returns retry_allowance on あと3回, recover verifies ranking,
    #    and keep_final (次へ) is allowed when EV is non-positive.
    state = produce.ProduceState.from_dict(saved)
    state.campaign_parent = source
    first = live_ranking_scene()
    assert final_retry._payment(first) == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}

    run = Fresh([live_ranking_scene(), live_ranking_scene()])
    later = asyncio.run(review_resume.recover(run, tmp_path, state, source, first, ProduceGuard()))
    assert state.retry_context is not None
    assert not state.retry_context.get("keep_only")
    obs = final_retry._ranking(later, state.retry_context)
    assert obs is not None and obs["score"] == 185549 and obs["rank"] == 3

    monkeypatch.setattr(
        final_retry, "_evaluate",
        lambda c, o: {
            "retry": False, "reason": "keep: lower net gain -118.8", "semantics": "last",
            "delta": 350.25, "lower_gain": -118.8, "midterm_included": True,
            "current_evaluation": 15515, "score_is_bound": False,
            "scenarios": [{"ss_plus_probability": 0.04, "worse_probability": 0.29}],
        },
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, tmp_path, state, ProduceGuard(), later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次へ"
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "次へ").centre)
    assert report["retry_review"]["payment"] == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}
    assert produce._retry_review_step_message(report["retry_review"]).endswith("· あと3回")
    assert not (tmp_path / "unused-claim.json").exists()

    # 1b) Resuming via a failed empty-history attempt (e.g. crash before first history append)
    #     walks back to the parent exam_ranking segment and recovers cleanly.
    failed_id = "20261222-061201-初-legend-葛城リーリヤ_白線_"
    failed_seg = dict(
        saved,
        run_id=failed_id,
        status="failed",
        history=[],
        campaign_parent=source,
        campaign_sources=[*saved.get("campaign_sources", []), source],
        started_at=saved["updated_at"] + 10.0,
        updated_at=saved["updated_at"] + 20.0,
    )
    (tmp_path / f"produce/runs/{failed_id}.json").write_text(json.dumps(failed_seg, ensure_ascii=False))
    st_after_fail = produce.ProduceState.from_dict(failed_seg)
    st_after_fail.campaign_parent = failed_id
    st_after_fail.campaign_sources = [*failed_seg["campaign_sources"], failed_id]
    run_after_fail = Fresh([live_ranking_scene(), live_ranking_scene()])
    later_after_fail = asyncio.run(
        review_resume.recover(run_after_fail, tmp_path, st_after_fail, failed_id, live_ranking_scene(), ProduceGuard())
    )
    assert st_after_fail.retry_context is not None
    assert not st_after_fail.retry_context.get("keep_only")
    report_after_fail = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    asyncio.run(final_retry.review(run_after_fail, tmp_path, st_after_fail, ProduceGuard(), later_after_fail, report_after_fail))
    assert report_after_fail["recommendation"]["action"] == "keep_final"
    assert produce._retry_review_step_message(report_after_fail["retry_review"]).endswith("· あと3回")

    # 2) When _evaluate recommends retry_final on あと3回, review plans retry_final cleanly.
    st_retry = produce.ProduceState.from_dict(saved)
    st_retry.campaign_parent = source
    run_retry = Fresh([live_ranking_scene(), live_ranking_scene()])
    later_retry = asyncio.run(
        review_resume.recover(run_retry, tmp_path, st_retry, source, live_ranking_scene(), ProduceGuard())
    )
    monkeypatch.setattr(
        final_retry, "_evaluate",
        lambda c, o: {
            "retry": True, "reason": "positive lower bound", "semantics": "last",
            "delta": 900.0, "lower_gain": 330.0, "midterm_included": True,
            "current_evaluation": 15515, "score_is_bound": False,
            "scenarios": [{"ss_plus_probability": 0.4, "worse_probability": 0.1}],
        },
    )
    report_retry = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    asyncio.run(final_retry.review(run_retry, tmp_path, st_retry, ProduceGuard(), later_retry, report_retry))
    assert report_retry["recommendation"]["action"] == "retry_final"
    assert report_retry["planned_tap"]["label"] == "再挑戦"
    assert report_retry["planned_tap"]["final_retry"] is True
    assert not (tmp_path / "unused-claim.json").exists()

    # 3) Mixed retry terms across first/later frames must fail closed.
    st_mix = produce.ProduceState.from_dict(saved)
    st_mix.campaign_parent = source
    with pytest.raises(ValueError, match="final result or retry terms changed"):
        asyncio.run(review_resume.recover(
            Fresh([live_ranking_scene(final_retry.FREE)]), tmp_path, st_mix, source,
            live_ranking_scene("あと3回"), ProduceGuard(),
        ))

    # 4) authorize() must also refuse any keep_only / payment=None context.
    st_auth = produce.ProduceState.from_dict(saved)
    st_auth.campaign_parent = source
    v_auth = live_ranking_scene()
    btn = final_retry._control(v_auth, False)
    st_auth.retry_context = {
        "origin": st_auth.campaign_origin, "idol": st_auth.idol, "phase": "request",
        "keep_only": True, "payment": None, "verified": v_auth.ts,
        "decision": {"retry": True, "semantics": "last", "delta": 900.0, "lower_gain": 330.0},
        "observation": obs, "character": "葛城リーリヤ", "outcome": "合格", "stats": [1100, 1068, 2389],
    }
    with pytest.raises(GuardBlocked):
        final_retry.authorize(tmp_path, st_auth, ProduceGuard(), v_auth, btn, btn.centre)


def test_retry_review_step_message_and_recover_handle_none_payment(tmp_path):
    """Formatting and review_resume.recover must not crash when review['payment'] is None."""
    import asyncio
    from gk.agent.produce_guard import ProduceGuard

    assert produce._retry_review_step_message(
        {"summary": "keep: lower net gain -118.8", "payment": None}
    ) == "final retry · keep: lower net gain -118.8 · no free retry"
    assert produce._retry_review_step_message(
        {"summary": "retry", "payment": {"display": final_retry.FREE}}
    ) == f"final retry · retry · {final_retry.FREE}"

    source = "20261222-054105-test-none-payment"
    run_dir = tmp_path / "produce" / "runs"
    run_dir.mkdir(parents=True)
    saved = {
        "run_id": source,
        "status": "stopped",
        "idol": "葛城リーリヤ【白線】",
        "scenario": "初",
        "difficulty": "legend",
        "plan": "ロジック",
        "week": 18,
        "total_weeks": 18,
        "campaign_origin": "origin-1",
        "campaign_parent": None,
        "campaign_sources": [],
        "last_battle_spec": {"kind": "final", "week": 18, "turns": 12},
        "history": [
            {"screen": "lesson_or_exam"},
            {
                "screen": "exam_ranking",
                "planned_tap": None,
                "final_retry": {"payment": None, "summary": "keep", "observed": {}, "forecast": {}},
            },
        ],
    }
    (run_dir / f"{source}.json").write_text(json.dumps(saved, ensure_ascii=False))
    st = produce.ProduceState.from_dict(saved)
    st.campaign_parent = source
    with pytest.raises(ValueError, match="not an interrupted unspent final review"):
        asyncio.run(review_resume.recover(None, tmp_path, st, source, None, ProduceGuard()))


def test_w18_step74_dropped_2nd_and_single_turn_null_mult_resume(monkeypatch, tmp_path):
    """Verify `_verified_final_schedule` allows a single-turn HUD `mult=None` drop when that
    stat type's multiplier is verified on other turns, and replay exact Run #4 W18 step 74
    (`20261222-234458-初-legend-葛城リーリヤ_白線_`) through `campaign_state.restore`,
    `review_resume.recover`, and `final_retry.review` (read-only)."""
    import asyncio
    import time
    from gk.agent import campaign_state
    from gk.agent.produce_guard import ProduceGuard
    from test_final_retry import Fresh

    # 1. Pure schedule check: single turn with `mult=None` passes when same stat type is verified elsewhere.
    turns = ["vi", "da", "vi", "vo", "da", "da", "vi", "vo", "vi", "vo", "da", "vi"]
    mults = {"vo": 8.61, "da": 13.7, "vi": 19.56}
    opening = {"turns": turns, "from_turn": 1, "mults": mults}
    plays = [
        {"turn": t, "turns_left": 13 - t, "type": turns[t - 1],
         "mult": None if t == 3 else round(100 * mults[turns[t - 1]]), "play": "ファンシーチャーム+"}
        for t in range(1, 13)
    ]
    assert final_retry._verified_final_schedule(opening, opening, plays) is True
    # Fail closed if ALL turns of a stat type have `mult=None` or any non-None `mult` is wrong.
    all_vo_none = [dict(p, mult=None) if p["type"] == "vo" else p for p in plays]
    assert final_retry._verified_final_schedule(opening, opening, all_vo_none) is False
    bad_mult = [dict(p, mult=1370) if p["turn"] == 3 else p for p in plays]
    assert final_retry._verified_final_schedule(opening, opening, bad_mult) is False

    # 2. Hermetic read-only replay of Run #4 W18 step 74 using tmp_path symlinks when local evidence is present.
    live_root = CONFIG.data
    run_id = "20261222-234458-初-legend-葛城リーリヤ_白線_"
    source = live_root / "produce/runs" / f"{run_id}.json"
    ev_path = live_root / "produce/evidence" / run_id / "events.jsonl"
    if not source.exists() or not ev_path.exists():
        pytest.skip("local 20261222-234458 step 74 run absent")
    saved = json.loads(source.read_text())
    lineage_ids = [*(saved.get("campaign_sources") or []), run_id]
    if any(not (live_root / "produce/runs" / f"{seg}.json").exists() for seg in lineage_ids):
        pytest.skip("local 20261222-234458 lineage segment absent")

    hermetic = tmp_path / "data"
    (hermetic / "produce/runs").mkdir(parents=True)
    (hermetic / "produce/evidence").mkdir(parents=True)
    (hermetic / "road").mkdir(parents=True)
    for seg in lineage_ids:
        (hermetic / "produce/runs" / f"{seg}.json").symlink_to(live_root / "produce/runs" / f"{seg}.json")
        live_ev = live_root / "produce/evidence" / seg
        if live_ev.exists():
            (hermetic / "produce/evidence" / seg).symlink_to(live_ev)
    if (live_root / "road/traces").exists():
        (hermetic / "road/traces").symlink_to(live_root / "road/traces")

    events = [json.loads(line) for line in ev_path.open()]
    sc_1891 = next(e["scene"] for e in events if e.get("seq") == 1891)
    sc_1894 = next(e["scene"] for e in events if e.get("seq") == 1894)

    claim_unused = tmp_path / "unused.json"
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: claim_unused)
    state = produce.ProduceState(
        run_id="test-resume-step74",
        idol=saved["idol"],
        scenario=saved["scenario"],
        difficulty=saved["difficulty"],
        plan=saved["plan"],
        dry_run=False,
    )
    campaign_state.restore(hermetic, state, expected_id=run_id)
    now = time.time()
    first = produce._as_view(dict(sc_1891, ts=now))
    second = produce._as_view(dict(sc_1894, ts=now + 1.0))
    third = produce._as_view(dict(sc_1891, ts=now + 2.0))
    run = Fresh([second, third])
    guard = ProduceGuard()

    later = asyncio.run(review_resume.recover(run, hermetic, state, run_id, first, guard))
    assert state.retry_context is not None and state.retry_context.get("restriction") is None
    assert state.retry_context["passing_trace"]["rank"] == 2
    assert state.retry_context["passing_trace"]["score"] == 267673

    monkeypatch.setattr(
        final_retry, "_evaluate",
        lambda c, o: {
            "retry": False,
            "reason": "keep: limiting recorded turns / resampled opponents, mean gain +8.6, SE 287.9, lower net gain -555.7",
            "semantics": "last", "delta": 8.625, "lower_gain": -555.68, "midterm_included": True,
            "current_evaluation": 17128, "score_is_bound": False,
            "scenarios": [{"ss_plus_probability": 0.25, "worse_probability": 0.4583}],
        },
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, hermetic, state, guard, later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次"
    assert report["planned_tap"]["point"] == list(next(e for e in fresh.elements if e.text == "次").centre)
    assert not claim_unused.exists()


def test_w18_run15_alias_custom_unresolved_and_merged_log_row(monkeypatch, tmp_path):
    """Reproduce Live Run #15 W18 (`20261226-143713`) where `届いて!+` (rule-DB alias of `届いて！+`)
    left `custom_unresolved=['届いて！+']` (`incomplete final rules`) and `exam_ranking` merged
    the player row into `"2nd 278,093Pt 花海佑芽 ログ"`. Also verify fail-closed negative guards."""
    import asyncio
    import copy
    import time
    from gk.agent.produce_guard import ProduceGuard
    from test_final_retry import Fresh

    live_root = CONFIG.data
    run_id = "20261226-143713-初-legend-花海佑芽_The_Rolling_Riceball_"
    run_path = live_root / "produce/runs" / f"{run_id}.json"
    if not run_path.exists():
        pytest.skip("local Run #15 W18 run absent")
    saved = json.loads(run_path.read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete final rules",
    }

    def ranking_scene(include_next=True):
        return produce._as_view({
            "ms": 921, "size": [540, 960], "misses": 20, "ts": time.time(),
            "elements": [
                {"kind": "button", "box": [0.037, 0.2052, 0.2037, 0.1042], "text": "1st", "score": 0.977, "state": "dim"},
                {"kind": "button", "box": [0.2407, 0.2052, 0.7222, 0.1042], "text": "花海 咲季 393,639Pt", "score": 0.926, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.3177, 0.9259, 0.1042], "text": "2nd 278,093Pt 花海佑芽 ログ", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.4302, 0.2074, 0.1042], "text": "3rd", "score": 0.962, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.4302, 0.7185, 0.1042], "text": "月村手毬 259,900Pt", "score": 0.994, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8625, 0.2556, 0.0437], "text": "再挑戦", "score": 0.971, "state": "secondary"},
                *([{"kind": "button", "box": [0.3259, 0.8562, 0.3519, 0.0583], "text": "次へ", "score": 0.99, "state": "primary"}] if include_next else []),
                {"kind": "text", "box": [0.1759, 0.1281, 0.0407, 0.0177], "text": "位", "score": 1.0},
                {"kind": "text", "box": [0.2944, 0.5615, 0.2463, 0.0312], "text": "葛城リーリヤ", "score": 0.999},
                {"kind": "text", "box": [0.0796, 0.5844, 0.0963, 0.0354], "text": "4th", "score": 0.997},
                {"kind": "text", "box": [0.2926, 0.5979, 0.2, 0.0281], "text": "147,827Pt", "score": 0.95},
                {"kind": "text", "box": [0.0407, 0.676, 0.1556, 0.0635], "text": "5th", "score": 0.953},
                {"kind": "text", "box": [0.2926, 0.6719, 0.2074, 0.0344], "text": "久我山ユリ", "score": 0.994},
                {"kind": "text", "box": [0.2907, 0.7094, 0.2037, 0.0302], "text": "122,695 Pt", "score": 0.908},
                {"kind": "text", "box": [0.0278, 0.8385, 0.2278, 0.024], "text": final_retry.FREE, "score": 0.998},
            ],
        })

    claim_unused = tmp_path / "unused.json"
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: claim_unused)
    state = produce.ProduceState.from_dict(saved)
    state.campaign_parent = run_id
    first = ranking_scene()
    run = Fresh([ranking_scene(), ranking_scene()])
    guard = ProduceGuard()

    later = asyncio.run(review_resume.recover(run, live_root, state, run_id, first, guard))
    ctx = state.retry_context
    assert ctx is not None and ctx.get("restriction") is None
    assert not ctx["config"].get("custom_unresolved")
    assert not ctx["config"]["rules"]["partial"]
    assert "4" in ctx["config"]["rules"]["custom_instances"]

    monkeypatch.setattr(
        final_retry, "_evaluate",
        lambda c, o: {
            "retry": False,
            "reason": "keep: limiting recorded turns / observed opponents, mean gain -893.1, SE 179.3, lower net gain -1244.6",
            "semantics": "last", "delta": -893.125, "lower_gain": -1244.61, "midterm_included": True,
            "current_evaluation": 16841, "score_is_bound": False,
            "scenarios": [{"ss_plus_probability": 0.0, "sss_probability": 0.0, "worse_probability": 0.75}],
        },
    )
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, live_root, state, guard, later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"]["label"] == "次へ"
    target = next(e for e in fresh.elements if e.text == "次へ")
    assert guard.check_tap(fresh, target, report["planned_tap"]["point"])["decision"] == "allow"
    assert not claim_unused.exists()

    # Fail-closed 1: conflicting `custom["届いて!+"]` effects must NOT be overwritten.
    cfg_raw, _, _ = review_resume._final_archive(live_root, run_id)
    bad_cfg = copy.deepcopy(cfg_raw)
    bad_cfg["custom"]["届いて!+"]["effects"] = [{"kind": "value", "line": "x", "to": "y"}]
    resolved_bad = review_resume._resolve_upgraded_customs(bad_cfg, state, saved)
    assert resolved_bad.get("custom_unresolved") == ["届いて！+"]

    # Fail-closed 2: genuine unresolved card not in deck stays unresolved.
    bad_cfg2 = copy.deepcopy(cfg_raw)
    bad_cfg2["custom_unresolved"] = ["届いて！+", "未対応カード+"]
    resolved_bad2 = review_resume._resolve_upgraded_customs(bad_cfg2, state, saved)
    assert resolved_bad2.get("custom_unresolved") == ["未対応カード+"]
    assert any("未対応カード+" in p for p in resolved_bad2["rules"]["partial"])

    # Fail-closed 3: non-log words ending in `ログ` do not match `_log_elements`.
    non_log_view = produce._as_view({
        "ms": 100, "size": [540, 960], "misses": 0, "ts": time.time(),
        "elements": [
            {"kind": "text", "box": [0.1, 0.2, 0.3, 0.05], "text": "カタログ"},
            {"kind": "text", "box": [0.1, 0.3, 0.3, 0.05], "text": "プロローグ"},
            {"kind": "text", "box": [0.1, 0.4, 0.3, 0.05], "text": "ログイン"},
        ],
    })
    assert final_retry._log_elements(non_log_view) == []


def test_run21_w18_pre_row0_resume_exam_ranking_recovery(monkeypatch, tmp_path):
    """Isolated replay of Run #21 (20261228-143019 resuming 20261228-141212 on Turn 1 after
    初星黒酢 pile-picker crash before row 0): recovers verified Turn-1 opening deck/drinks/stamina
    for final_retry on exam_ranking, and fails closed on incomplete scans or tampered deltas."""
    import asyncio
    import copy
    import hashlib
    from pathlib import Path
    import shutil
    import time
    from gk.agent.produce_guard import ProduceGuard
    from test_final_retry import Fresh

    live_root = CONFIG.data
    source = "20261228-143019-初-legend-葛城リーリヤ_Agitato_"
    parent = "20261228-141212-初-legend-葛城リーリヤ_Agitato_"
    trace_name = "葛城リーリヤ【Agitato】-produce-final-1798467316.jsonl"
    cfg_name = trace_name.removesuffix(".jsonl") + ".config.json"

    if not (live_root / "produce/runs" / f"{source}.json").exists():
        pytest.skip("local Run #21 W18 run absent")

    # Copy Run #21 lineage + evidence + battle trace/config into isolated tmp_path.
    cur_id = source
    seen_ids = set()
    while cur_id and cur_id not in seen_ids:
        seen_ids.add(cur_id)
        src_run = live_root / "produce/runs" / f"{cur_id}.json"
        if not src_run.exists():
            break
        dst_run = tmp_path / "produce/runs" / f"{cur_id}.json"
        dst_run.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_run, dst_run)
        cur_id = json.loads(src_run.read_text()).get("campaign_parent")

    for rel in (
        f"produce/evidence/{parent}/events.jsonl",
        f"produce/evidence/{source}/events.jsonl",
        f"road/traces/{trace_name}",
        f"road/traces/{cfg_name}",
    ):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(live_root / rel, dst)

    saved = json.loads((tmp_path / "produce/runs" / f"{source}.json").read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete opening deck scan",
    }

    saved_scene_path = Path("/tmp/run21_agitato_w18final_scene.json")
    if saved_scene_path.exists():
        base_payload = json.loads(saved_scene_path.read_text())["payload"]
    else:
        base_payload = {
            "ms": 351, "size": [540, 960], "misses": 16,
            "elements": [
                {"kind": "button", "box": [0.037, 0.4302, 0.2074, 0.1042], "text": "3rd", "score": 0.957, "state": "dim"},
                {"kind": "button", "box": [0.2444, 0.4302, 0.4259, 0.1042], "text": "葛城リーリヤ 173,116Pt", "score": 0.999, "state": "dim"},
                {"kind": "button", "box": [0.6704, 0.4302, 0.2926, 0.1042], "text": "ログ", "score": 0.995, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.5427, 0.9259, 0.1042], "text": "篠澤広 th 137,479pt", "score": 1.0, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.7677, 0.9407, 0.0656], "text": "赤羽カオリ", "score": 0.99, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8615, 0.2556, 0.0448], "text": "再挑戦", "score": 0.925, "state": "secondary"},
                {"kind": "button", "box": [0.3259, 0.8562, 0.3519, 0.0583], "text": "次", "score": 1.0, "state": "primary"},
                {"kind": "text", "box": [0.037, 0.2271, 0.1556, 0.0688], "text": "1st", "score": 0.99},
                {"kind": "text", "box": [0.2944, 0.2229, 0.1722, 0.0333], "text": "紫雲 清夏", "score": 0.945},
                {"kind": "text", "box": [0.2963, 0.2635, 0.1963, 0.025], "text": "397,784Pt", "score": 0.986},
                {"kind": "text", "box": [0.2963, 0.3375, 0.1704, 0.0292], "text": "有村麻央", "score": 1.0},
                {"kind": "text", "box": [0.0981, 0.3667, 0.087, 0.026], "text": "nd", "score": 0.993},
                {"kind": "text", "box": [0.2963, 0.376, 0.1944, 0.025], "text": "261,024Pt", "score": 0.984},
                {"kind": "text", "box": [0.0426, 0.6781, 0.1481, 0.0594], "text": "5th", "score": 0.974},
                {"kind": "text", "box": [0.2944, 0.6719, 0.2074, 0.0344], "text": "春野 しおり", "score": 0.946},
                {"kind": "text", "box": [0.2963, 0.7135, 0.1944, 0.024], "text": "123,933Pt", "score": 0.954},
                {"kind": "text", "box": [0.0278, 0.8375, 0.1259, 0.026], "text": "あと3回", "score": 0.993},
            ],
        }

    def ranking_scene(free_badge=False):
        payload = copy.deepcopy(base_payload)
        payload["ts"] = time.time()
        if free_badge:
            payload["elements"] = [e for e in payload["elements"] if e.get("text") != "あと3回"]
            payload["elements"].append({
                "kind": "text", "box": [0.0278, 0.8375, 0.2278, 0.026],
                "text": final_retry.FREE, "score": 0.999,
            })
        return produce._as_view(payload)

    claim_unused = tmp_path / "unused-claim.json"
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: claim_unused)
    guard = ProduceGuard()

    # 1) Positive recovery on the actual Run #21 ranking scene (あと3回, no free badge):
    #    recovers verified opening (stamina 45, 3 drinks incl. 初星黒酢, 30/30 deck, restriction None)
    #    and plans retry_final tapping 再挑戦 when EV-positive, authorizing cleanly once.
    state = produce.ProduceState.from_dict(saved)
    state.campaign_parent = source
    first = ranking_scene(free_badge=False)
    run = Fresh([ranking_scene(free_badge=False), ranking_scene(free_badge=False)])
    later = asyncio.run(review_resume.recover(run, tmp_path, state, source, first, guard))
    ctx = state.retry_context
    assert ctx is not None and ctx.get("restriction") is None
    assert not ctx.get("keep_only")
    assert ctx["config"]["stamina"] == 45
    assert ctx["config"]["drinks"] == ["初星黒酢", "アイスコーヒ一", "ブーストエキス"]
    assert len(ctx["config"]["deck"]) == 30
    assert ctx["config"]["deck_read"]["opening"] is True

    positive_dec = {
        "retry": True, "reason": "retry: mean gain +2874.2", "semantics": "last",
        "delta": 2874.25, "lower_gain": 2219.69, "midterm_included": True,
        "current_evaluation": 15452, "score_is_bound": False,
        "scenarios": [{"ss_plus_probability": 0.67, "sss_probability": 0.21, "worse_probability": 0.0}],
    }
    monkeypatch.setattr(final_retry, "_evaluate", lambda c, o: positive_dec)
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, tmp_path, state, guard, later, report))
    assert report["recommendation"]["action"] == "retry_final"
    assert report["planned_tap"]["label"] == "再挑戦"
    assert report["planned_tap"]["final_retry"] is True
    assert report["retry_review"]["forecast"]["retry"] is True
    el = produce._el_for_planned_tap(fresh, report["planned_tap"])
    audit = final_retry.authorize(tmp_path, state, guard, fresh, el, report["planned_tap"]["point"])
    assert audit["decision"] == "allow"
    assert audit["payment"] == {"currency": "retry_allowance", "amount": 1, "display": "あと3回"}
    assert claim_unused.exists()
    claim_unused.unlink()

    # 2) Same Run #21 recovery with a verified free daily retry badge plans retry_final cleanly.
    st_free = produce.ProduceState.from_dict(saved)
    st_free.campaign_parent = source
    run_free = Fresh([ranking_scene(free_badge=True), ranking_scene(free_badge=True)])
    later_free = asyncio.run(
        review_resume.recover(run_free, tmp_path, st_free, source, ranking_scene(free_badge=True), guard)
    )
    assert st_free.retry_context is not None and not st_free.retry_context.get("keep_only")
    report_free = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    asyncio.run(final_retry.review(run_free, tmp_path, st_free, guard, later_free, report_free))
    assert report_free["recommendation"]["action"] == "retry_final"
    assert report_free["planned_tap"]["label"] == "再挑戦"

    # 3) Negative fail-closed cases:
    # 3a) Genuinely incomplete opening deck scan (complete=False) fails closed.
    cfg_path = tmp_path / "road/traces" / cfg_name
    orig_cfg_bytes = cfg_path.read_bytes()
    bad_cfg = json.loads(orig_cfg_bytes)
    bad_cfg["deck_read"]["complete"] = False
    bad_cfg_bytes = json.dumps(bad_cfg, ensure_ascii=False).encode()
    cfg_path.write_bytes(bad_cfg_bytes)
    child_ev_path = tmp_path / f"produce/evidence/{source}/events.jsonl"
    orig_child_ev = child_ev_path.read_text()
    updated_ev = []
    for line in orig_child_ev.splitlines():
        row = json.loads(line)
        if row.get("event") == "trace_digest" and row.get("file") == cfg_name:
            row["sha256"] = hashlib.sha256(bad_cfg_bytes).hexdigest()
            row["bytes"] = len(bad_cfg_bytes)
        updated_ev.append(json.dumps(row, ensure_ascii=False))
    child_ev_path.write_text("\n".join(updated_ev) + "\n")
    with pytest.raises(ValueError, match="unverified initial inventory"):
        review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)
    # Restore valid config/digest.
    cfg_path.write_bytes(orig_cfg_bytes)
    child_ev_path.write_text(orig_child_ev)

    # 3b) Missing guard_audit drink confirmation in parent fails closed.
    parent_path = tmp_path / "produce/runs" / f"{parent}.json"
    orig_parent = json.loads(parent_path.read_text())
    no_audit_parent = dict(orig_parent, guard_audit=[])
    parent_path.write_text(json.dumps(no_audit_parent, ensure_ascii=False))
    with pytest.raises(ValueError, match="unverified initial hand"):
        review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)

    # 3c) Stamina delta mismatch fails closed.
    bad_hp_parent = dict(orig_parent, stamina=orig_parent["stamina"] - 1)
    parent_path.write_text(json.dumps(bad_hp_parent, ensure_ascii=False))
    with pytest.raises(ValueError, match="unverified initial hand"):
        review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)


def test_turn1_passive_opening_score_helper_and_fail_closed():
    """Wave 71N: `pile_scan.turn1_passive_opening_score` accepts a fresh Turn-1 passive
    scoring P-item (with optional `stage_start remove_basic`) and fails closed otherwise."""
    from gk.agent import pile_scan

    da_score_item = [
        {
            "do": "trigger",
            "event": "turn_start",
            "then": [{"do": "score_pct", "res": "motivation", "pct": 50}],
            "cond": {"test": "turn_type", "name": "da"},
        }
    ]
    remove_basic_item = [
        {
            "do": "stage_start",
            "then": [
                {
                    "do": "if",
                    "cond": {"test": "deck_rarity_ge", "value": 21, "name": "R"},
                    "then": [{"do": "heal", "amount": 7}, {"do": "zone", "op": "remove_basic"}],
                }
            ],
        }
    ]
    counts = {"手札": 3, "山札": 20, "捨札": 0, "除外": 2}
    zones = {"手札": ["A", "B", "C"], "山札": ["D"] * 20, "捨札": [], "除外": ["距離感の基本+", "仕草の基本+"]}

    # Positive: Turn-1 `da` turn with matching `turn_start` score item + `remove_basic` item.
    assert pile_scan.turn1_passive_opening_score(counts, zones, [da_score_item, remove_basic_item], "da") is True
    # Positive: empty 除外 requires no `remove_basic` item.
    empty_removed_counts = {"手札": 3, "山札": 22, "捨札": 0, "除外": 0}
    empty_removed_zones = {"手札": ["A", "B", "C"], "山札": ["D"] * 22, "捨札": [], "除外": []}
    assert pile_scan.turn1_passive_opening_score(empty_removed_counts, empty_removed_zones, [da_score_item], "da") is True

    # Negative: wrong turn type (`vo` instead of `da`).
    assert pile_scan.turn1_passive_opening_score(counts, zones, [da_score_item, remove_basic_item], "vo") is False
    # Negative: no turn-1 scoring item.
    assert pile_scan.turn1_passive_opening_score(counts, zones, [remove_basic_item], "da") is False
    # Negative: non-zero discard (card already played).
    played_counts = {"手札": 2, "山札": 20, "捨札": 1, "除外": 2}
    played_zones = {**zones, "手札": ["A", "B"], "捨札": ["C"]}
    assert pile_scan.turn1_passive_opening_score(played_counts, played_zones, [da_score_item, remove_basic_item], "da") is False
    # Negative: non-基本 card in 除外 (a once-per-battle card already played).
    once_zones = {**zones, "除外": ["距離感の基本+", "トキメキ"]}
    assert pile_scan.turn1_passive_opening_score(counts, once_zones, [da_score_item, remove_basic_item], "da") is False
    # Negative: 除外 non-empty without `stage_start remove_basic` item.
    assert pile_scan.turn1_passive_opening_score(counts, zones, [da_score_item], "da") is False


def test_exam_ranking_mangled_next_button_fallback_and_fail_closed():
    """Wave 71N: `final_retry._primary_next_fallback` reuses `road.ranking_next_button`
    to locate OCR-mangled `→ 次へ` (e.g. `7`) on `exam_ranking` and fails closed on
    dialogs, dangerous screens, non-ranking screens, dim/narrow buttons, or ambiguity."""
    import copy
    import time

    from gk.agent import final_retry, produce
    from gk.agent.produce_guard import ProduceGuard

    base_payload = {
        "ms": 380, "size": [540, 960], "misses": 18, "ts": time.time(),
        "elements": [
            {"kind": "text", "box": [0.0333, 0.2271, 0.1593, 0.0646], "text": "1st", "score": 0.983},
            {"kind": "text", "box": [0.2944, 0.2615, 0.2, 0.0281], "text": "400,210pt", "score": 0.969},
            {"kind": "text", "box": [0.0278, 0.3344, 0.1815, 0.0813], "text": "2nd", "score": 0.981},
            {"kind": "text", "box": [0.2944, 0.374, 0.2, 0.0281], "text": "255,331pt", "score": 0.978},
            {"kind": "button", "box": [0.037, 0.4302, 0.6296, 0.1052], "text": "3rd 藤田ことね 172,111pt", "score": 0.963, "state": "dim"},
            {"kind": "button", "box": [0.6667, 0.4302, 0.2963, 0.1052], "text": "ログ", "score": 0.976, "state": "dim"},
            {"kind": "button", "box": [0.0278, 0.8615, 0.2556, 0.0448], "text": "再挑戦", "score": 0.987, "state": "secondary"},
            {"kind": "text", "box": [0.0241, 0.8354, 0.1333, 0.0292], "text": "あと3回", "score": 0.992},
            {"kind": "button", "box": [0.3222, 0.8542, 0.3556, 0.0625], "text": "7", "score": 0.803, "state": "primary"},
        ],
    }

    # Positive: unique wide bottom primary button OCR'd as `7` passes guard check_tap.
    v = produce._as_view(base_payload)
    btn = final_retry._primary_next_fallback(v)
    assert btn is not None and btn.text == "7" and btn.state == "primary"
    assert ProduceGuard().check_tap(v, btn.text, "keep final")["decision"] == "allow"

    # Negative: dialog open -> None.
    with_dialog = copy.deepcopy(base_payload)
    with_dialog["elements"].append({"kind": "dialog", "box": [0.1, 0.2, 0.8, 0.5], "text": "確認", "score": 0.99})
    assert final_retry._primary_next_fallback(produce._as_view(with_dialog)) is None

    # Negative: dangerous keyword on screen -> None.
    with_danger = copy.deepcopy(base_payload)
    with_danger["elements"].append({"kind": "text", "box": [0.1, 0.1, 0.3, 0.04], "text": "ジュエル購入", "score": 0.99})
    assert final_retry._primary_next_fallback(produce._as_view(with_danger)) is None

    # Negative: non-ranking screen (no ログ row) -> None.
    no_log = copy.deepcopy(base_payload)
    no_log["elements"] = [e for e in no_log["elements"] if e["text"] != "ログ"]
    assert final_retry._primary_next_fallback(produce._as_view(no_log)) is None

    # Negative: two bottom primary buttons -> None.
    two_primaries = copy.deepcopy(base_payload)
    two_primaries["elements"][6]["state"] = "primary"
    assert final_retry._primary_next_fallback(produce._as_view(two_primaries)) is None

    # Negative: dim button -> None.
    dim_next = copy.deepcopy(base_payload)
    dim_next["elements"][-1]["state"] = "dim"
    assert final_retry._primary_next_fallback(produce._as_view(dim_next)) is None

    # Negative: narrow button -> None.
    narrow_next = copy.deepcopy(base_payload)
    narrow_next["elements"][-1]["box"] = [0.45, 0.8542, 0.12, 0.0625]
    assert final_retry._primary_next_fallback(produce._as_view(narrow_next)) is None


def test_run30_kotone_w18_passive_turn1_score_resume_and_fail_closed(monkeypatch, tmp_path):
    """Wave 71N: Run #30 Kotone W18 final stopped on `exam_ranking` with
    `incomplete opening deck scan` even though `read_piles` retried to 28/28 `complete: true`,
    because Turn-1 `turn_start` P-item added 101 score before play (`opening: false`).
    Resuming in isolated `tmp_path` recovers the verified opening, evaluates `produce_final_retry`,
    plans tapping the OCR-mangled `→ 次へ` (`7`) passing `ProduceGuard.check_tap`, and fails closed
    on genuinely incomplete scans or missing passive-score evidence."""
    import asyncio
    import copy
    import hashlib
    from pathlib import Path
    import shutil
    import time

    from gk.agent import campaign_state, final_retry, produce
    from gk.agent.produce_guard import ProduceGuard
    from gk.config import CONFIG
    from test_final_retry import Fresh

    live_root = CONFIG.data
    source = "20261230-054519-初-legend-藤田ことね_ガラクタロード_"
    trace_name = "藤田ことね【ガラクタロード】-produce-final-1798609644.jsonl"
    cfg_name = "藤田ことね【ガラクタロード】-produce-final-1798609644.config.json"
    required = [
        live_root / "produce/runs" / f"{source}.json",
        live_root / "produce/evidence" / source / "events.jsonl",
        live_root / "road/traces" / trace_name,
        live_root / "road/traces" / cfg_name,
    ]
    if not all(p.exists() for p in required):
        pytest.skip("Run #30 live evidence not present on this box")

    # Copy full campaign chain into isolated tmp_path (NEVER touch live /media/gakumas/data).
    cur_id = source
    visited: set[str] = set()
    while cur_id and cur_id not in visited:
        visited.add(cur_id)
        src_run = live_root / "produce/runs" / f"{cur_id}.json"
        if not src_run.exists():
            break
        dst_run = tmp_path / "produce/runs" / f"{cur_id}.json"
        dst_run.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_run, dst_run)
        src_jsonl = live_root / "produce/runs" / f"{cur_id}.jsonl"
        if src_jsonl.exists():
            shutil.copy2(src_jsonl, tmp_path / "produce/runs" / f"{cur_id}.jsonl")
        cur_id = json.loads(src_run.read_text()).get("campaign_parent")

    for rel in (
        f"produce/evidence/{source}/events.jsonl",
        f"road/traces/{trace_name}",
        f"road/traces/{cfg_name}",
    ):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(live_root / rel, dst)

    saved = json.loads((tmp_path / "produce/runs" / f"{source}.json").read_text())
    assert saved["history"][-1]["recommendation"] == {
        "action": "stop_final_retry", "reason": "incomplete opening deck scan",
    }

    saved_scene_path = Path("/tmp/run30_kotone_paused12_scene.json")
    if saved_scene_path.exists():
        base_payload = json.loads(saved_scene_path.read_text())["payload"]
    else:
        base_payload = {
            "ms": 380, "size": [540, 960], "misses": 18,
            "elements": [
                {"kind": "text", "box": [0.2944, 0.2229, 0.1741, 0.0333], "text": "花海 咲季", "score": 0.947},
                {"kind": "text", "box": [0.2944, 0.2615, 0.2, 0.0281], "text": "400,210pt", "score": 0.969},
                {"kind": "text", "box": [0.2926, 0.3333, 0.1778, 0.0354], "text": "有村麻央", "score": 1.0},
                {"kind": "text", "box": [0.2944, 0.374, 0.2, 0.0281], "text": "255,331pt", "score": 0.978},
                {"kind": "button", "box": [0.037, 0.4302, 0.6296, 0.1052], "text": "3rd 藤田ことね 172,111pt", "score": 0.963, "state": "dim"},
                {"kind": "button", "box": [0.6667, 0.4302, 0.2963, 0.1052], "text": "ログ", "score": 0.976, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.6552, 0.9259, 0.1125], "text": "5th 森下ほのか 137,226Pt", "score": 0.979, "state": "dim"},
                {"kind": "button", "box": [0.037, 0.7677, 0.9259, 0.0656], "text": "蔓日ユミ", "score": 0.987, "state": "dim"},
                {"kind": "button", "box": [0.0278, 0.8615, 0.2556, 0.0448], "text": "再挑戦", "score": 0.987, "state": "secondary"},
                {"kind": "text", "box": [0.1833, 0.1302, 0.0278, 0.0146], "text": "位", "score": 0.901},
                {"kind": "text", "box": [0.0333, 0.2271, 0.1593, 0.0646], "text": "1st", "score": 0.983},
                {"kind": "text", "box": [0.0278, 0.3344, 0.1815, 0.0813], "text": "2nd", "score": 0.981},
                {"kind": "text", "box": [0.2944, 0.5604, 0.1741, 0.0323], "text": "花海 佑芽", "score": 0.917},
                {"kind": "text", "box": [0.063, 0.5781, 0.1185, 0.0458], "text": "4th", "score": 0.997},
                {"kind": "text", "box": [0.2944, 0.599, 0.2, 0.0281], "text": "139,211pt", "score": 0.975},
                {"kind": "text", "box": [0.0481, 0.7927, 0.1352, 0.051], "text": "bth", "score": 0.895},
                {"kind": "text", "box": [0.0241, 0.8354, 0.1333, 0.0292], "text": "あと3回", "score": 0.992},
                {"kind": "button", "box": [0.3222, 0.8542, 0.3556, 0.0625], "text": "7", "score": 0.803, "state": "primary"},
            ],
        }

    def ranking_scene():
        payload = copy.deepcopy(base_payload)
        payload["ts"] = time.time()
        return produce._as_view(payload)

    claim_unused = tmp_path / "unused-claim-run30.json"
    monkeypatch.setattr(final_retry, "_claim_path", lambda *_: claim_unused)
    guard = ProduceGuard()

    # 1) Full isolated campaign_state.restore + review_resume.recover + final_retry.review:
    #    evaluates keep_final (EV negative) and plans tapping OCR-mangled `7` (`→ 次へ`),
    #    passing ProduceGuard.check_tap == "allow".
    state = produce.ProduceState(
        run_id="resume-run30-test",
        scenario="初",
        difficulty="legend",
        idol="藤田ことね【ガラクタロード】",
        dry_run=False,
    )
    campaign_state.restore(tmp_path, state, expected_id=source)
    assert state.campaign_parent == source
    first = ranking_scene()
    run = Fresh([ranking_scene(), ranking_scene()])
    later = asyncio.run(review_resume.recover(run, tmp_path, state, source, first, guard))
    ctx = state.retry_context
    assert ctx is not None and ctx.get("restriction") is None
    assert ctx["config"]["deck_read"]["opening"] is True
    assert len(ctx["config"]["deck"]) == 28

    keep_dec = {
        "retry": False,
        "reason": "keep: limiting reshuffled turns / resampled opponents, mean gain -1071.7, SE 114.4, lower net gain -1296.0",
        "semantics": "last", "delta": -1071.71, "lower_gain": -1295.97,
        "midterm_included": True, "current_evaluation": 15603, "score_is_bound": False,
        "scenarios": [{"ss_plus_probability": 0.0, "sss_probability": 0.0, "worse_probability": 1.0}],
    }
    monkeypatch.setattr(final_retry, "_evaluate", lambda c, o: keep_dec)
    report = {"screen": "exam_ranking", "recommendation": {}, "planned_tap": None}
    fresh = asyncio.run(final_retry.review(run, tmp_path, state, guard, later, report))
    assert report["recommendation"]["action"] == "keep_final"
    assert report["planned_tap"] is not None
    assert report["planned_tap"]["label"] == "7"
    assert guard.check_tap(fresh, report["planned_tap"]["label"], report["planned_tap"]["reason"])["decision"] == "allow"

    # 2) Fail-closed negative cases (re-seal digest to isolate each invariant):
    cfg_path = tmp_path / "road/traces" / cfg_name
    ev_path = tmp_path / f"produce/evidence/{source}/events.jsonl"
    orig_cfg_bytes = cfg_path.read_bytes()
    orig_ev_text = ev_path.read_text()

    def write_cfg_and_reseal(mutator):
        mutated = json.loads(orig_cfg_bytes)
        mutator(mutated)
        raw = json.dumps(mutated, ensure_ascii=False).encode()
        cfg_path.write_bytes(raw)
        lines = []
        for line in orig_ev_text.splitlines():
            row = json.loads(line)
            if row.get("event") == "trace_digest" and row.get("file") == cfg_name:
                row["sha256"] = hashlib.sha256(raw).hexdigest()
                row["bytes"] = len(raw)
            lines.append(json.dumps(row, ensure_ascii=False))
        ev_path.write_text("\n".join(lines) + "\n")

    try:
        # 2a) Genuinely incomplete opening deck scan (complete=False) fails closed.
        write_cfg_and_reseal(lambda c: c["deck_read"].__setitem__("complete", False))
        with pytest.raises(ValueError, match="unverified initial hand"):
            review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)

        # 2b) Missing Turn-1 scoring P-item fails closed.
        def strip_score_item(c):
            c["rules"]["items"] = [
                r for r in c["rules"]["items"]
                if not any(isinstance(e, dict) and e.get("event") == "turn_start" for e in r)
            ]
        write_cfg_and_reseal(strip_score_item)
        with pytest.raises(ValueError, match="unverified initial hand"):
            review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)

        # 2c) Non-基本 card in 除外 fails closed (looks like a once-per-battle card was already played).
        def put_non_basic_in_removed(c):
            c["deck_read"]["zones"]["除外"][0] = "トキメキ"
        write_cfg_and_reseal(put_non_basic_in_removed)
        with pytest.raises(ValueError, match="unverified initial hand"):
            review_resume.archived_review(tmp_path, produce.ProduceState.from_dict(saved), saved, allow_failed=True)
    finally:
        cfg_path.write_bytes(orig_cfg_bytes)
        ev_path.write_text(orig_ev_text)
