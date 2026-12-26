"""Unit and regression tests for trained_hand single-copy lift skipping and OCR timing spans."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np

from gk.agent import battle_targets, road, trained_hand
from gk.agent.timing import clock


def _master_record(effect_to: str = "パラメータ+6") -> dict:
    return {
        "source": "master",
        "picks": ["パラメータ追加"],
        "pick_counts": [0, 0, 1],
        "effects": [{"kind": "add", "to": effect_to, "after": "好調状態の場合、集中+1"}],
    }


def test_single_copy_verified_custom_skips_lift_targets():
    rec = _master_record()
    cfg = {
        "deck": ["楽観的+", "シュプレヒコール+", "アピールの基本"],
        "custom": {"シュプレヒコール+": rec},
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "pile_text"},
        },
    }
    # Full custom lookup still knows both cards (for training_suffix ++ recognition).
    assert set(trained_hand.mixed(cfg)) == {"楽観的+", "シュプレヒコール+"}
    # Neither single-copy verified card needs pre-rank lift disambiguation.
    assert trained_hand.lift_targets(cfg) == {}


def test_multi_copy_custom_card_still_requires_lift():
    rec = _master_record()
    cfg = {
        "deck": ["楽観的+", "楽観的+", "シュプレヒコール+", "アピールの基本"],
        "custom": {"シュプレヒコール+": rec},
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "exchangeable"},
        },
    }
    targets = trained_hand.lift_targets(cfg)
    assert set(targets) == {"楽観的+"}
    assert targets["楽観的+"] == rec


def test_unresolved_or_non_master_single_copy_fails_closed():
    rec = _master_record()
    cfg_unresolved_list = {
        "deck": ["楽観的+", "アピールの基本"],
        "custom_instances": {
            "0": {"name": "楽観的+", "record": rec, "slot": [1, 2], "basis": "exchangeable"},
        },
        "custom_unresolved": ["楽観的+"],
    }
    assert set(trained_hand.lift_targets(cfg_unresolved_list)) == {"楽観的+"}

    cfg_unresolved_flag = {
        "deck": ["楽観的+", "アピールの基本"],
        "custom_instances": {
            "0": {"name": "楽観的+", "record": dict(rec, unresolved=True), "slot": [1, 2], "basis": "exchangeable"},
        },
    }
    assert set(trained_hand.lift_targets(cfg_unresolved_flag)) == {"楽観的+"}


def test_current_slots_wraps_reader_in_ocr_span(monkeypatch):
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    seen_spans: list[str] = []

    def fake_reader(_f):
        seen_spans.append(clock(run).cur)
        return {"elements": []}

    async def fake_frame():
        return frame

    run = SimpleNamespace(frame=fake_frame, service=SimpleNamespace(reader=fake_reader))
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: None)
    monkeypatch.setattr(road, "visible_exam_slots", lambda _v, _f, hand, deck=None: hand)

    hud = {"hand": [("楽観的+", 120.0)], "frame": frame}
    out = asyncio.run(trained_hand.current_slots(run, hud, ["楽観的+"]))
    assert out["hand"] == [("楽観的+", 120.0)]
    assert seen_spans == ["ocr"]
    assert clock(run).counts["ocr"] == 1


def test_carried_proof_carries_multi_copy_identity_across_extra_play():
    hand = [("楽観的+", 100.0), ("眠気", 200.0)]
    hud = {"turns_left": 2, "score": 12000, "hp": 18, "genki": 6, "skip": True}
    proof = {"0": {"name": "楽観的+", "custom": True}}
    row = {
        "turns_left": 2,
        "hand": ["楽観的+", "存在感+", "眠気"],
        "hand_count": 3,
        "hand_partial": False,
        "play_slot": 1,
        "play": "存在感+",
        "hud": {"score": 11000},
        "hand_instances": proof,
        "sim_after": {"stamina": 18, "genki": 6, "plays_left": 1},
    }
    records = {"楽観的+": _master_record()}
    assert trained_hand.carried_proof(row, hud, hand, records) == proof
    # Does not carry if the played card itself was in records.
    assert trained_hand.carried_proof(row, hud, hand, {"楽観的+": _master_record(), "存在感+": _master_record()}) == {}


def _genki_aisatsu_record() -> dict:
    return {
        "source": "master",
        "picks": ["元気分パラメータ+ Lv3"],
        "pick_counts": [3, 0, 0],
        "effects": [
            {
                "kind": "value",
                "line": "元気の120%分パラメータ上昇",
                "to": "元気の200%分パラメータ上昇",
            }
        ],
    }


def _run13_genki_aisatsu_view(
    *,
    title: str = "元気な挨拶+",
    effect: str = "元気の200%分スコア上昇",
    cost: str = "体力消費3",
    icon_btn: str | None = "C",
):
    from gk.agent.scene import El, View

    els = [
        El("button", (0.8704, 0.5813, 0.1037, 0.0583), "SKIP", state="secondary"),
        El("text", (0.3796, 0.4625, 0.2426, 0.0312), title),
        El("text", (0.4611, 0.4938, 0.0796, 0.0177), "Active"),
        El("text", (0.2278, 0.5208, 0.1574, 0.0219), cost),
        El("text", (0.2815, 0.5469, 0.4167, 0.0271), effect),
        El("text", (0.1537, 0.5750, 0.3315, 0.0240), "試験・ステージ中1回"),
    ]
    if icon_btn is not None:
        els.insert(
            0,
            El("button", (0.2370, 0.5469, 0.1593, 0.0302), icon_btn, state="primary"),
        )
    return View(els, 1.0)


def test_run13_genki_aisatsu_button_icon_and_ordinary_battle_growth(monkeypatch):
    """Reproduces Run #13 W18 Attempt 2 元気な挨拶+ (button-classified 'C' icon + grown ordinary ++)."""
    frame = np.full((960, 540, 3), 248, dtype=np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189))
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, x: (round(x), 728))
    monkeypatch.setattr(road, "selected_label", lambda *_a: None)

    rec = _genki_aisatsu_record()
    name = "元気な挨拶+"

    # Trained Copy #1 (200%) with overlapping button-classified 'C' icon glyph -> True.
    ev = {}
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(effect="元気の200%分スコア上昇"), 83.0, name, rec, ev) is True
    assert ev == {}

    # Untrained Copy #2 (120%) with overlapping button-classified 'C' icon glyph -> False.
    ev = {}
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(effect="元気の120%分スコア上昇"), 269.0, name, rec, ev) is False
    assert ev == {}

    # Battle-grown Untrained Copy #2 (title 元気な挨拶++, 140% = 120% + 20% growth) -> False + battle_growth evidence.
    ev = {}
    assert trained_hand.preview_copy(
        frame,
        _run13_genki_aisatsu_view(title="元気な挨拶++", effect="元気の140%分スコア上昇"),
        351.0,
        name,
        rec,
        ev,
    ) is False
    assert ev == {"custom": False, "battle_growth": True}

    # Battle-grown Trained Copy #1 (title 元気な挨拶++, 220% = 200% + 20% growth) -> True.
    ev = {}
    assert trained_hand.preview_copy(
        frame,
        _run13_genki_aisatsu_view(title="元気な挨拶++", effect="元気の220%分スコア上昇"),
        83.0,
        name,
        rec,
        ev,
    ) is True
    assert ev == {}

    # Negative fail-closed guards:
    # 1. Unmarked card with mismatched pct (140% without ++ marker) -> None.
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(title="元気な挨拶+", effect="元気の140%分スコア上昇"), 269.0, name, rec) is None
    # 2. Marked card with unmodified ordinary base text (120% with ++ marker) -> None.
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(title="元気な挨拶++", effect="元気の120%分スコア上昇"), 269.0, name, rec) is None
    # 3. Marked card with lower-than-base pct (100%) -> None.
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(title="元気な挨拶++", effect="元気の100%分スコア上昇"), 269.0, name, rec) is None
    # 4. Mismatched stamina cost on trained copy -> None.
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(cost="体力消費2", effect="元気の200%分スコア上昇"), 83.0, name, rec) is None
    # 5. Digit or Japanese text in a button is NEVER stripped as an icon glyph -> fails closed.
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(icon_btn="5"), 83.0, name, rec) is None
    assert trained_hand.preview_copy(frame, _run13_genki_aisatsu_view(icon_btn="好"), 83.0, name, rec) is None
    # 6. battle_ordinary_growth strictly rejects values >= custom_val (200/220) or <= base_val (120).
    assert trained_hand.battle_ordinary_growth(name, rec, "体力消費3元気の140%分スコア上昇試験・ステージ中1回") is True
    assert trained_hand.battle_ordinary_growth(name, rec, "体力消費3元気の120%分スコア上昇試験・ステージ中1回") is False
    assert trained_hand.battle_ordinary_growth(name, rec, "体力消費3元気の200%分スコア上昇試験・ステージ中1回") is False
    assert trained_hand.battle_ordinary_growth(name, rec, "体力消費3元気の220%分スコア上昇試験・ステージ中1回") is False


def test_expected_preview_and_read_preview_for_battle_grown_ordinary(monkeypatch):
    frame = np.full((960, 540, 3), 248, dtype=np.uint8)
    monkeypatch.setattr(battle_targets, "tooltip", lambda _f: (71, 439, 398, 189))
    monkeypatch.setattr(battle_targets, "selected_card", lambda _f, x: (round(x), 728))
    monkeypatch.setattr(road, "selected_label", lambda *_a: None)

    rec = _genki_aisatsu_record()
    view = _run13_genki_aisatsu_view(title="元気な挨拶++", effect="元気の140%分スコア上昇")
    raw_scene = {
        "elements": [
            {"kind": e.kind, "box": list(e.box), "text": e.text, "state": e.state}
            for e in view.elements
        ]
    }
    reads = 0

    def fake_reader(_f):
        nonlocal reads
        reads += 1
        return raw_scene

    async def fake_frame():
        return frame

    run = SimpleNamespace(frame=fake_frame, service=SimpleNamespace(reader=fake_reader))
    got = asyncio.run(trained_hand.read_preview(run, 351.0, "元気な挨拶+", rec))
    # Requires 2 consecutive matching reads (same safety contract as battle_score).
    assert reads == 2
    assert got == {"custom": False, "battle_growth": True}
    assert trained_hand.expected_preview({"name": "元気な挨拶+", "custom": False, "battle_growth": True}) == {
        "custom": False,
        "battle_growth": True,
    }
    assert trained_hand.expected_preview({"name": "元気な挨拶+", "custom": True}) is True
    assert trained_hand.expected_preview({"name": "元気な挨拶+", "custom": False}) is False
    assert trained_hand.expected_preview({"name": "元気な挨拶+", "custom": True, "battle_score": 13}) == {
        "battle_score": 13,
    }


def test_run13_w18_saved_lift_artifacts_replay_when_present():
    import json
    import cv2
    from gk.agent.scene import View
    from gk.config import CONFIG

    traces_dir = CONFIG.data / "road/traces"
    stem = "花海佑芽【TheRollingRiceball】-produce-final-1798220398"
    cfg_path = traces_dir / f"{stem}.config.json"
    if not cfg_path.is_file():
        return
    cfg = json.loads(cfg_path.read_text())
    rec = trained_hand.mixed(cfg)["元気な挨拶+"]
    lifts = sorted(traces_dir.glob(f"{stem}.lift-*.json"))
    assert len(lifts) == 9
    trained_n = ordinary_n = grown_ordinary_n = 0
    for p in lifts:
        obs = json.loads(p.read_text())
        frame = cv2.imread(str(p.with_suffix(".jpg")))
        view = View.parse(obs["scene"])
        ev = {}
        verdict = trained_hand.preview_copy(frame, view, obs["slot_x"], obs["meant"], rec, ev)
        assert isinstance(verdict, bool), f"unexpected None on {p.name}"
        if verdict:
            trained_n += 1
        elif ev.get("battle_growth"):
            grown_ordinary_n += 1
        else:
            ordinary_n += 1
    assert trained_n == 3
    assert ordinary_n == 2
    assert grown_ordinary_n == 4
