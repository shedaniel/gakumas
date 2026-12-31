import asyncio
from types import SimpleNamespace

import pytest

from gk.agent import card_change, produce
from gk.agent.scene import El, View


OLD = "ステップの基本"
NEW = "楽観的+"


def state():
    return produce.ProduceState(run_id="change", week=11, plan="センス", idol="葛城リーリヤ【Agitato】",
                                deck=[OLD, OLD, "思考の基本+"])


def view(*texts, ts=3):
    return View([El("text", (.2, .22+i*.08, .6, .03), t) for i, t in enumerate(texts)], ts)


def test_confirm_needs_same_preview_and_receipt_replaces_one_copy():
    st = state()
    scene = view(OLD, ts=2)
    btn = El("button", (.3, .85, .4, .1), "チェンジ", "primary")
    scene.elements.append(btn)
    rep = dict(recommendation=dict(action="confirm_change", change=OLD),
               planned_tap=dict(label=btn.text, point=list(btn.centre)), parsed=dict(selected_name=OLD))
    assert not card_change.confirmation(st, scene, rep)
    card_change.remember(st, view(ts=1), {"change": OLD})
    assert card_change.confirmation(st, scene, rep)
    # 091931 selected ステップの基本 then called the preview イメチェン.
    assert not card_change.confirmation(st, scene, dict(rep, parsed=dict(selected_name="イメチェン")))
    assert not card_change.confirmation(st, scene, dict(rep, parsed=dict(selected_name=OLD+"+")))
    card_change.remember(st, scene, rep["recommendation"])
    before = list(st.deck)
    triggers = dict(st.challenge_triggers)
    assert not card_change.receipt(st, view("にチェンジ", ts=2))
    assert st.deck == before
    line, record = card_change.receipt(st, view(NEW+"にチェンジしました！"))
    assert record["outgoing"] == OLD and record["replacement"] == NEW
    assert st.deck == [NEW, OLD, "思考の基本+"] and st.challenge_triggers == triggers
    assert not card_change.receipt(st, view(line.text, ts=4))


@pytest.mark.parametrize("texts", [("にチェンジ",), ("未確認にチェンジ",), ("楽観的", NEW, "にチェンジ"),
                                   ("別の札が楽観的にチェンジ",)])
def test_no_invented_card_from_an_unverified_receipt(texts):
    st = state()
    card_change.remember(st, view(ts=1), dict(action="confirm_change", change=OLD))
    assert not card_change.receipt(st, view(*texts))
    assert st.deck == state().deck


def test_controller_advances_by_change_line_after_verified_receipt():
    st = state()
    card_change.remember(st, view(ts=1), dict(action="confirm_change", change=OLD))
    v = view(NEW, "にチェンジしました！")
    r = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st, 1, produce.ProduceGuard()))
    assert r["screen"] == "popup_reward" and r["recommendation"]["replacement"] == NEW
    assert produce._anchored_tap(v, r["planned_tap"])
    assert st.deck == [NEW, OLD, "思考の基本+"]


def _w11_change_scene_elements(preview_title: str = "セリフの基本+") -> list[El]:
    """Exact OCR boxes from W11 live pause (`blocker_w11_change_scene.json`, seq 83344)."""
    return [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "ニチェンジ", "secondary"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "チェンジ", "primary"),
        El("text", (0.2611, 0.0802, 0.287, 0.0312), preview_title),
        El("text", (0.8815, 0.0854, 0.0648, 0.0292), "2"),
        El("text", (0.3907, 0.1198, 0.1278, 0.0292), "元気+2"),
        El("text", (0.3889, 0.1469, 0.1648, 0.0292), "好印象+3"),
        El("text", (0.3926, 0.176, 0.1611, 0.0281), "やる気+2"),
        El("text", (0.2667, 0.2062, 0.2259, 0.025), "レッスン中1回"),
        El("badge", (0.2093, 0.1313, 0.0204, 0.0115), ""),
        El("badge", (0.4407, 0.3469, 0.0204, 0.0115), ""),
        El("badge", (0.4407, 0.4615, 0.0204, 0.0115), ""),
        El("badge", (0.237, 0.576, 0.0204, 0.0115), ""),
        El("badge", (0.4407, 0.576, 0.0204, 0.0115), ""),
        El("badge", (0.6444, 0.576, 0.0204, 0.0115), ""),
        El("badge", (0.8481, 0.576, 0.0204, 0.0115), ""),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "セリフの基本", tile_class="card"),
        El("tile", (0.7241, 0.7688, 0.1648, 0.0927), "もう怖くないから", tile_class="card"),
        El("tile", (0.3167, 0.7688, 0.1648, 0.0938), "冒険心", tile_class="card"),
        El("tile", (0.7241, 0.5396, 0.1648, 0.0927), "幸せのおまじない", tile_class="card"),
        El("tile", (0.7241, 0.6552, 0.1648, 0.0938), "ファンシーチャーム+", tile_class="card"),
        El("tile", (0.113, 0.426, 0.1667, 0.0927), "開花", tile_class="card"),
        El("tile", (0.3167, 0.6552, 0.1648, 0.0927), "本番前夜", tile_class="card"),
        El("tile", (0.3148, 0.3115, 0.1667, 0.0927), "手拍子", tile_class="card"),
        El("tile", (0.3148, 0.5396, 0.1667, 0.0938), "励まし", tile_class="card"),
        El("tile", (0.5204, 0.7698, 0.1648, 0.0927), "成長痛", tile_class="card"),
        El("tile", (0.5204, 0.5396, 0.1648, 0.0927), "励まし", tile_class="card"),
        El("tile", (0.7222, 0.3115, 0.1648, 0.0927), "みんな大好き", tile_class="card"),
        El("tile", (0.3148, 0.426, 0.1667, 0.0927), "笑顔の基本", tile_class="card"),
        El("tile", (0.7222, 0.426, 0.1648, 0.0927), "盛り上げの基本", tile_class="card"),
        El("tile", (0.5204, 0.3115, 0.1648, 0.0927), "ゆるふわおしゃべり", tile_class="card"),
        El("tile", (0.113, 0.6552, 0.163, 0.0927), "本番前夜", tile_class="card"),
        El("tile", (0.113, 0.3115, 0.1648, 0.0927), "ファンサの基本", tile_class="card"),
        El("tile", (0.5204, 0.6552, 0.1648, 0.0927), "止められない想い", tile_class="card"),
        El("tile", (0.5204, 0.426, 0.1648, 0.0927), "笑顔の基本", tile_class="card"),
        El("tile", (0.113, 0.5396, 0.1648, 0.0938), "セリフの基本", tile_class="card"),
    ]


def _w11_logic_state(*, extra_deck: tuple[str, ...] = ()) -> produce.ProduceState:
    return produce.ProduceState(
        run_id="w11-change",
        week=11,
        plan="ロジック",
        idol="葛城リーリヤ【白線】",
        dry_run=False,
        campaign_origin="origin-run",
        deck=[
            "笑顔の基本",
            "笑顔の基本",
            "盛り上げの基本",
            "セリフの基本",
            "開花",
            "もう怖くないから",
            "手拍子+",
            "ゆるふわおしゃべり",
            "みんな大好き+",
            "止められない想い",
            "ファンシーチャーム+",
            "冒険心+",
            "幸せのおまじない+",
            "成長痛+",
            "本番前夜+",
            "本番前夜",
            "励まし+",
            *extra_deck,
        ],
    )


def test_w11_change_pick_upgraded_preview_matches_base_tile_and_receipt():
    st = _w11_logic_state()
    card_change.remember(st, View([], ts=100.0), {"change": "セリフの基本"})
    st.last_change_pick_base = "セリフの基本"
    st.last_change_pick_point = (0.1954, 0.58695)

    scene = View(_w11_change_scene_elements("セリフの基本+"), ts=102.0)
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st, 1, produce.ProduceGuard()))
    assert rep["screen"] == "change_pick"
    assert rep["recommendation"]["action"] == "confirm_change"
    assert rep["planned_tap"]["label"] == "チェンジ"

    # Remembering confirm_change keeps the tracked deck key (`セリフの基本`) so modal + receipt resolve cleanly.
    card_change.remember(st, scene, rep["recommendation"])
    assert st.pending_change is not None
    assert st.pending_change[0] == "セリフの基本"
    assert st.pending_change[1] == "receipt"

    line, record = card_change.receipt(st, view("セリフの基本+が励まし+にチェンジしました！", ts=104.0))
    assert line is not None
    assert record["outgoing"] == "セリフの基本"
    assert record["replacement"] == "励まし+"
    assert "セリフの基本" not in st.deck


@pytest.mark.parametrize("bad_preview", ["ポーズの基本", "ポーズの基本+"])
def test_w11_change_pick_rejects_different_card_preview(bad_preview):
    st = _w11_logic_state()
    card_change.remember(st, View([], ts=100.0), {"change": "セリフの基本"})
    st.last_change_pick_base = "セリフの基本"
    st.last_change_pick_point = (0.1954, 0.58695)

    scene = View(_w11_change_scene_elements(bad_preview), ts=102.0)
    confirm_btn = next(e for e in scene.all("button") if e.text == "チェンジ")
    fake_confirm = {
        "recommendation": {"action": "confirm_change", "change": bad_preview},
        "planned_tap": {"label": confirm_btn.text, "point": list(confirm_btn.centre)},
        "parsed": {"selected_name": bad_preview},
    }
    assert not card_change.confirmation(st, scene, fake_confirm)
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st, 1, produce.ProduceGuard()))
    assert rep["recommendation"].get("action") != "confirm_change"
    assert (rep.get("planned_tap") or {}).get("label") != "チェンジ"


def test_w11_change_pick_rejects_upgraded_preview_when_both_copies_in_deck():
    st = _w11_logic_state(extra_deck=("セリフの基本+",))
    card_change.remember(st, View([], ts=100.0), {"change": "セリフの基本"})
    st.last_change_pick_base = "セリフの基本"
    st.last_change_pick_point = (0.1954, 0.58695)

    scene = View(_w11_change_scene_elements("セリフの基本+"), ts=102.0)
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st, 1, produce.ProduceGuard()))
    assert rep["recommendation"] == {"action": "wait_change", "reason": "missing matching change preview"}
    assert rep["planned_tap"] is None


def _delete_pick_scene(preview_title: str, *, ts: float = 102.0) -> View:
    return View(
        [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "削除", "secondary"),
            El("button", (0.12, 0.8771, 0.35, 0.0583), "キャンセル", "secondary"),
            El("button", (0.52, 0.8771, 0.35, 0.0583), "削除", "primary"),
            El("text", (0.2611, 0.0802, 0.287, 0.0312), preview_title),
            El("badge", (0.2093, 0.1313, 0.0204, 0.0115), ""),
            El("badge", (0.237, 0.576, 0.0204, 0.0115), ""),
            El("tile", (0.05, 0.0854, 0.2, 0.1125), "セリフの基本", tile_class="card"),
            El("tile", (0.113, 0.5396, 0.1648, 0.0938), "セリフの基本", tile_class="card"),
            El("tile", (0.3148, 0.426, 0.1667, 0.0927), "笑顔の基本", tile_class="card"),
        ],
        ts=ts,
    )


def test_delete_pick_upgraded_preview_matches_base_tile_and_rejects_mismatch():
    # 1. Free delete_pick: base tile selected, top preview shows upgraded title `セリフの基本+`.
    st = _w11_logic_state()
    st.pending_delete = ("セリフの基本", "preview", 100.0)
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _delete_pick_scene("セリフの基本+"), st, 1, produce.ProduceGuard()))
    assert rep["screen"] == "delete_pick"
    assert rep["recommendation"] == {"action": "confirm_delete", "delete": "セリフの基本"}
    assert rep["planned_tap"]["label"] == "削除"

    # 2. Negative: different card in preview is still rejected.
    st_bad = _w11_logic_state()
    st_bad.pending_delete = ("セリフの基本", "preview", 100.0)
    rep_bad = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _delete_pick_scene("ポーズの基本"), st_bad, 1, produce.ProduceGuard()))
    assert rep_bad["recommendation"]["action"] == "stop_unverified_delete"
    assert rep_bad["planned_tap"] is None

    # 3. Negative: when both unupgraded and upgraded copies exist in deck, reject `セリフの基本+` preview.
    st_both = _w11_logic_state(extra_deck=("セリフの基本+",))
    st_both.pending_delete = ("セリフの基本", "preview", 100.0)
    rep_both = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _delete_pick_scene("セリフの基本+"), st_both, 1, produce.ProduceGuard()))
    assert rep_both["recommendation"]["action"] == "stop_unverified_delete"
    assert rep_both["planned_tap"] is None


def test_w11_resume_onto_preselected_change_pick_reselects_tile_then_confirms(monkeypatch):
    """Live resume (`20261221-001239`): `pending_change` is `None` after `restore_inventory`,
    while `セリフの基本+` is already selected on screen with an active `チェンジ` button.
    Step 1 re-selects the `セリフの基本` grid tile to establish `pending_change` (instead of
    deadlocking on `wait_change`), and Step 2 confirms `チェンジ`."""
    st = _w11_logic_state()
    assert st.pending_change is None
    assert st.last_change_pick_base is None
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("セリフの基本", 15200.0, 400.0, 0.8, 30.0),
            produce.produce_pick.PickEval("笑顔の基本", 15000.0, 200.0, 0.6, 30.0),
        ],
    )

    scene1 = View(_w11_change_scene_elements("セリフの基本+"), ts=100.0)
    rep1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene1, st, 1, produce.ProduceGuard()))
    assert rep1["screen"] == "change_pick"
    assert rep1["recommendation"] == {"action": "select_change", "change": "セリフの基本"}
    assert rep1["planned_tap"] is not None
    assert rep1["planned_tap"]["label"] == "セリフの基本"
    assert rep1["planned_tap"]["point"][1] > 0.30  # grid tile, never top preview tile
    assert produce._anchored_tap(scene1, rep1["planned_tap"])

    # Controller records the guarded tile tap into `pending_change`.
    card_change.remember(st, scene1, rep1["recommendation"])
    assert st.pending_change is not None
    assert st.pending_change[0] == "セリフの基本"
    assert st.pending_change[1] == "preview"

    # Step 2: same screen after tap -> now authorized to confirm `チェンジ`.
    scene2 = View(_w11_change_scene_elements("セリフの基本+"), ts=102.0)
    rep2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene2, st, 1, produce.ProduceGuard()))
    assert rep2["screen"] == "change_pick"
    assert rep2["recommendation"]["action"] == "confirm_change"
    assert rep2["planned_tap"]["label"] == "チェンジ"

    # Negative: custom card pre-selected on resume must NOT be re-selected or confirmed.
    st_custom = _w11_logic_state()
    st_custom.custom_cards["セリフの基本"] = {"effects": []}
    rep_custom = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene1, st_custom, 1, produce.ProduceGuard()))
    assert rep_custom["recommendation"] == {"action": "wait_change", "reason": "missing matching change preview"}
    assert rep_custom["planned_tap"] is None


def _w3_dup_change_scene(*, preview_title: str | None, ts: float) -> View:
    """Reproduces Run #1 W3 `change_pick` (seqs 355-379) where two tiles are labeled `盛り上げの基本`:
    tile 1 `[0.3148, 0.3104]` (actually `ファンサの基本`) and tile 2 `[0.5185, 0.5396]` (real `盛り上げの基本`)."""
    els: list[El] = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "二 チェン", "secondary"),
        El("button", (0.3259, 0.8771, 0.35, 0.0583), "チェンジ", "primary" if preview_title else "dim"),
        El("tile", (0.3148, 0.3104, 0.1667, 0.0938), "盛り上げの基本", tile_class="card"),
        El("tile", (0.5185, 0.5396, 0.1648, 0.0927), "盛り上げの基本", tile_class="card"),
        El("tile", (0.7241, 0.3115, 0.1648, 0.0927), "ゆるふわおしゃべり", tile_class="card"),
        El("tile", (0.3167, 0.5396, 0.1667, 0.0927), "笑顔の基本", tile_class="card"),
    ]
    if preview_title is None:
        els.append(El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"))
    else:
        els.append(El("text", (0.2648, 0.0802, 0.2963, 0.0312), preview_title))
        els.append(El("tile", (0.05, 0.0854, 0.2, 0.1125), preview_title, tile_class="card"))
    return View(els, ts=ts)


def test_change_pick_duplicate_tile_skips_disproved_tile_and_confirms_second(monkeypatch):
    """Run #1 W3 regression (seqs 355-379): tile 1 previews `ファンサの基本` instead of `盛り上げの基本`
    (even when `ファンサの基本` is within 1 SE of `ranked[0]`, which previously stalled on `wait_change`).
    The controller records tile 1 as disproved, immediately taps tile 2, verifies preview, and confirms."""
    st = _w11_logic_state(extra_deck=("ファンサの基本",))
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("盛り上げの基本", 13330.75, 0.0, 0.5, 250.0),
            produce.produce_pick.PickEval("ファンサの基本", 13199.25, -131.5, 0.5, 137.5),
            produce.produce_pick.PickEval("ゆるふわおしゃべり", 13248.0, -82.75, 0.56, 208.1),
        ],
    )

    # Step 1: unselected -> taps tile 1 `[0.3148, 0.3104]` (centre ~[0.398, 0.357]).
    s1 = _w3_dup_change_scene(preview_title=None, ts=100.0)
    r1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s1, st, 1, produce.ProduceGuard()))
    assert r1["screen"] == "change_pick"
    assert r1["recommendation"]["change"] == "盛り上げの基本"
    assert r1["planned_tap"] is not None
    assert abs(r1["planned_tap"]["point"][0] - 0.39815) < 0.01
    produce.record_picker_tap(st, "change_pick", r1["recommendation"], r1["planned_tap"])
    card_change.remember(st, s1, r1["recommendation"])

    # Step 2: preview shows `ファンサの基本` (wrong card, within 1 SE of ranked[0]) ->
    # must NOT stall on `wait_change` and must skip disproved tile 1 to tap tile 2 `[0.5185, 0.5396]`.
    s2 = _w3_dup_change_scene(preview_title="ファンサの基本", ts=102.0)
    r2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s2, st, 1, produce.ProduceGuard()))
    assert r2["screen"] == "change_pick"
    assert r2["recommendation"].get("action") != "confirm_change"
    assert r2["recommendation"].get("action") != "wait_change"
    assert r2["recommendation"]["change"] == "盛り上げの基本"
    assert r2["planned_tap"] is not None
    assert abs(r2["planned_tap"]["point"][0] - 0.6009) < 0.01
    assert abs(r2["planned_tap"]["point"][1] - 0.58595) < 0.01
    produce.record_picker_tap(st, "change_pick", r2["recommendation"], r2["planned_tap"])
    card_change.remember(st, s2, r2["recommendation"])

    # Step 3: preview now shows `盛り上げの基本` -> verifies preview, confirms `チェンジ`, clears disproved state.
    s3 = _w3_dup_change_scene(preview_title="盛り上げの基本", ts=104.0)
    r3 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s3, st, 1, produce.ProduceGuard()))
    assert r3["screen"] == "change_pick"
    assert r3["recommendation"]["action"] == "confirm_change"
    assert r3["planned_tap"]["label"] == "チェンジ"
    assert not st.picker_disproved_tiles


def test_change_pick_fails_closed_when_all_candidate_tiles_disproved(monkeypatch):
    """When every tile labeled `盛り上げの基本` previews a different card, fail closed safely
    (never tap `チェンジ` and never loop on disproved tiles)."""
    st = _w11_logic_state(extra_deck=("ファンサの基本",))
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("盛り上げの基本", 13330.75, 0.0, 0.5, 10.0),
            produce.produce_pick.PickEval("ゆるふわおしゃべり", 13000.0, -330.75, 0.4, 10.0),
        ],
    )

    s1 = _w3_dup_change_scene(preview_title=None, ts=100.0)
    r1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s1, st, 1, produce.ProduceGuard()))
    produce.record_picker_tap(st, "change_pick", r1["recommendation"], r1["planned_tap"])
    card_change.remember(st, s1, r1["recommendation"])

    # Tile 1 disproved -> switches to tile 2.
    s2 = _w3_dup_change_scene(preview_title="ファンサの基本", ts=102.0)
    r2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s2, st, 1, produce.ProduceGuard()))
    assert r2["planned_tap"] is not None
    assert abs(r2["planned_tap"]["point"][0] - 0.6009) < 0.01
    produce.record_picker_tap(st, "change_pick", r2["recommendation"], r2["planned_tap"])
    card_change.remember(st, s2, r2["recommendation"])

    # Tile 2 also previews a wrong card -> all matching tiles disproved -> fail closed safely.
    s3 = _w3_dup_change_scene(preview_title="笑顔の基本", ts=104.0)
    r3 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s3, st, 1, produce.ProduceGuard()))
    assert r3["screen"] == "change_pick"
    assert r3["recommendation"]["action"] == "wait_change"
    assert "disproved" in r3["recommendation"]["reason"]
    assert r3["planned_tap"] is None


def test_change_pick_disproved_state_resets_when_leaving_screen(monkeypatch):
    """Disproved-tile tracking is scoped to the current picker visit and resets on leaving `change_pick`."""
    st = _w11_logic_state(extra_deck=("ファンサの基本",))
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("盛り上げの基本", 13330.75, 0.0, 0.5, 10.0),
        ],
    )

    s1 = _w3_dup_change_scene(preview_title=None, ts=100.0)
    r1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), s1, st, 1, produce.ProduceGuard()))
    produce.record_picker_tap(st, "change_pick", r1["recommendation"], r1["planned_tap"])
    card_change.remember(st, s1, r1["recommendation"])

    s2 = _w3_dup_change_scene(preview_title="ファンサの基本", ts=102.0)
    asyncio.run(produce._scout_live_scene(SimpleNamespace(), s2, st, 1, produce.ProduceGuard()))
    assert st.picker_disproved_tiles.get("change_pick")

    # Leaving `change_pick` (e.g., to a modal) clears disproved-tile tracking cleanly.
    modal = View(
        [
            El("dialog", (0.037, 0.350, 0.928, 0.560), "チェンジ確認"),
            El("text", (0.083, 0.450, 0.780, 0.030), "スキルカードをチェンジしますか？"),
            El("button", (0.130, 0.876, 0.352, 0.060), "キャンセル", "secondary"),
            El("button", (0.520, 0.877, 0.354, 0.059), "決定", "primary"),
        ],
        ts=104.0,
    )
    produce.scout_scene(modal, st, deals=1, guard=produce.ProduceGuard())
    assert not st.picker_disproved_tiles
    assert st.picker_last_tap is None


def test_upgrade_pick_and_delete_pick_skip_disproved_tile_and_fail_closed(monkeypatch):
    """`upgrade_pick` and `delete_pick` also skip disproved duplicate tiles and fail closed if all are disproved."""
    # 1. `upgrade_pick` with two tiles labeled `笑顔の基本`.
    st_up = _w11_logic_state(extra_deck=("ファンサの基本",))
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_upgrades",
        lambda *a, **kw: [produce.produce_pick.PickEval("笑顔の基本", 14000.0, 200.0, 0.7, 10.0)],
    )

    def _up_scene(preview: str | None, ts: float) -> View:
        els = [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "強化", "secondary"),
            El("button", (0.3259, 0.8771, 0.35, 0.0583), "強化", "primary" if preview else "dim"),
            El("tile", (0.113, 0.5396, 0.1648, 0.0927), "笑顔の基本", tile_class="card"),
            El("tile", (0.5185, 0.5396, 0.1648, 0.0927), "笑顔の基本", tile_class="card"),
        ]
        if preview is None:
            els.append(El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"))
        else:
            els.append(El("text", (0.2648, 0.0802, 0.2963, 0.0312), preview))
        return View(els, ts=ts)

    u1 = produce.scout_scene(_up_scene(None, 200.0), st_up, deals=1, guard=produce.ProduceGuard())
    assert u1["screen"] == "upgrade_pick"
    assert abs(u1["planned_tap"]["point"][0] - 0.1954) < 0.01
    produce.record_picker_tap(st_up, "upgrade_pick", u1["recommendation"], u1["planned_tap"])

    u2 = produce.scout_scene(_up_scene("ファンサの基本", 202.0), st_up, deals=1, guard=produce.ProduceGuard())
    assert u2["recommendation"].get("action") != "confirm_upgrade"
    assert u2["planned_tap"] is not None
    assert abs(u2["planned_tap"]["point"][0] - 0.6009) < 0.01
    produce.record_picker_tap(st_up, "upgrade_pick", u2["recommendation"], u2["planned_tap"])

    u3 = produce.scout_scene(_up_scene("ポーズの基本", 204.0), st_up, deals=1, guard=produce.ProduceGuard())
    assert u3["recommendation"]["action"] == "wait_upgrade"
    assert u3["planned_tap"] is None

    # 2. `delete_pick` with two tiles labeled `笑顔の基本`.
    st_del = _w11_logic_state(extra_deck=("ファンサの基本",))
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [produce.produce_pick.PickEval("笑顔の基本", 14000.0, 200.0, 0.7, 10.0)],
    )

    def _del_scene(preview: str | None, ts: float) -> View:
        els = [
            El("button", (0.0, 0.0219, 0.3944, 0.0437), "削除", "secondary"),
            El("button", (0.12, 0.8771, 0.35, 0.0583), "キャンセル", "secondary"),
            El("button", (0.52, 0.8771, 0.35, 0.0583), "削除", "primary" if preview else "dim"),
            El("tile", (0.113, 0.5396, 0.1648, 0.0927), "笑顔の基本", tile_class="card"),
            El("tile", (0.5185, 0.5396, 0.1648, 0.0927), "笑顔の基本", tile_class="card"),
        ]
        if preview is None:
            els.append(El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"))
        else:
            els.append(El("text", (0.2648, 0.0802, 0.2963, 0.0312), preview))
        return View(els, ts=ts)

    d1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _del_scene(None, 300.0), st_del, 1, produce.ProduceGuard()))
    assert d1["screen"] == "delete_pick"
    assert abs(d1["planned_tap"]["point"][0] - 0.1954) < 0.01
    produce.record_picker_tap(st_del, "delete_pick", d1["recommendation"], d1["planned_tap"])
    st_del.pending_delete = ("笑顔の基本", "preview", 300.0)

    d2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _del_scene("ファンサの基本", 302.0), st_del, 1, produce.ProduceGuard()))
    assert d2["recommendation"].get("action") != "confirm_delete"
    assert d2["planned_tap"] is not None
    assert abs(d2["planned_tap"]["point"][0] - 0.6009) < 0.01
    produce.record_picker_tap(st_del, "delete_pick", d2["recommendation"], d2["planned_tap"])
    st_del.pending_delete = ("笑顔の基本", "preview", 302.0)

    d3 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), _del_scene("ポーズの基本", 304.0), st_del, 1, produce.ProduceGuard()))
    assert d3["recommendation"]["action"] in ("wait_delete", "stop_unverified_delete")
    assert d3["planned_tap"] is None


@pytest.mark.parametrize("btn_text", ["チェンジ", "チェンジする", "ニチェンジ", "二チェンジ", "⇄チェンジ", "ニチェンジする"])
def test_change_confirmation_accepts_icon_prefixed_confirm_button_and_rejects_bad_labels(btn_text):
    st = state()
    card_change.remember(st, view(ts=1), {"change": OLD})
    btn = El("button", (0.3259, 0.8771, 0.35, 0.0583), btn_text, "primary")
    scene = View([El("text", (0.26, 0.08, 0.36, 0.03), OLD), btn], ts=2)
    rep = dict(
        recommendation=dict(action="confirm_change", change=OLD),
        planned_tap=dict(label=btn.text, point=list(btn.centre)),
        parsed=dict(selected_name=OLD),
    )
    assert card_change.confirmation(st, scene, rep)

    for bad_label in ("実行する", "購入", "スキルカードチェンジ確認", "キャンセル", "決定"):
        bad_btn = El("button", (0.3259, 0.8771, 0.35, 0.0583), bad_label, "primary")
        bad_scene = View([El("text", (0.26, 0.08, 0.36, 0.03), OLD), bad_btn], ts=2)
        bad_rep = dict(
            recommendation=dict(action="confirm_change", change=OLD),
            planned_tap=dict(label=bad_btn.text, point=list(bad_btn.centre)),
            parsed=dict(selected_name=OLD),
        )
        assert not card_change.confirmation(st, bad_scene, bad_rep)


def test_w3_run19_change_pick_with_customize_toggle_and_icon_prefixed_confirm():
    st = produce.ProduceState(
        run_id="run19-w3",
        week=3,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-run19",
        deck=["シュプレヒコール+", "ステップの基本", "エキサイト+", "覚醒"],
    )
    card_change.remember(st, View([], ts=100.0), {"change": "シュプレヒコール+"})
    st.last_change_pick_base = "シュプレヒコール"
    st.last_change_pick_point = (0.8065, 0.35785)

    els = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "ニチェンジ", "secondary"),
        El("button", (0.0463, 0.2083, 0.2093, 0.0375), "カスタマイズ確認", "secondary"),
        El("button", (0.3259, 0.8771, 0.35, 0.0583), "ニチェンジ", "primary"),
        El("text", (0.2648, 0.0813, 0.3611, 0.0281), "シュプレヒコール+"),
        El("text", (0.3315, 0.1229, 0.163, 0.0219), "集中消費2"),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "シュプレヒコール", tile_class="card"),
        El("tile", (0.7241, 0.3104, 0.1667, 0.0927), "シュプレヒコール", tile_class="card"),
        El("tile", (0.5204, 0.3115, 0.1648, 0.0927), "エキサイト", tile_class="card"),
        El("tile", (0.3167, 0.3115, 0.1648, 0.0927), "ステップの基本", tile_class="card"),
    ]
    scene = View(els, ts=102.0)
    guard = produce.ProduceGuard()
    rep = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st, 1, guard))
    assert rep["screen"] == "change_pick"
    assert rep["recommendation"] == {"action": "confirm_change", "change": "シュプレヒコール+"}
    assert rep["planned_tap"]["label"] == "ニチェンジ"
    dec = guard.check_tap(scene, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])
    assert dec["decision"] == "allow"
    assert dec["in_consult_shop"] is False


def _w15_run21_change_scene(ts: float = 1798461284.67) -> View:
    """Exact OCR boxes from Run #21 W15 `change_pick` pause (`/tmp/run21_agitato_w7_scene.json`)."""
    els = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "二 チェンジ", "secondary"),
        El("button", (0.0463, 0.2083, 0.2093, 0.0375), "カスタマイズ確認", "secondary"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "チェンジ", "primary"),
        El("text", (0.2611, 0.0802, 0.2037, 0.0323), "演出計画+"),
        El("text", (0.3907, 0.1208, 0.2333, 0.025), "絶好調5ターン"),
        El("text", (0.337, 0.175, 0.25, 0.0302), "固定元気+2"),
        El("text", (0.3407, 0.2042, 0.1796, 0.0292), "元気+9"),
        El("badge", (0.2093, 0.1313, 0.0204, 0.0115), ""),
        El("badge", (0.237, 0.8052, 0.0204, 0.0115), ""),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "演出計画", tile_class="card"),
        El("tile", (0.113, 0.7688, 0.1648, 0.0938), "演出計画", tile_class="card"),
        El("tile", (0.7241, 0.3115, 0.1648, 0.0927), "エキサイト", tile_class="card"),
        El("tile", (0.3167, 0.7688, 0.1648, 0.0927), "存在感", tile_class="card"),
        El("tile", (0.1111, 0.3115, 0.1648, 0.0927), "ステップの基本", tile_class="card"),
    ]
    return View(els, ts=ts)


def test_w15_run21_single_copy_custom_card_resume_confirm_and_receipt_cleanup(monkeypatch):
    """Run #21 W15 regression (steps 334-337): single-copy customized `演出計画+` is already
    selected with the orange `チェンジ` button active. On resume (`pending_change=None`), the
    controller re-selects the grid tile, confirms `チェンジ`, and retires `演出計画+` from
    `custom_cards` / `custom_card_slots` / `custom_receipts` upon verified receipt."""
    from gk.exam import instances

    custom_plan = {
        "effects": [
            {"kind": "value", "line": "絶好調4ターン", "to": "絶好調5ターン"},
            {"kind": "add", "to": "元気+9", "after": "以降、アクティブスキルカード使用時、固定元気+2"},
        ],
        "source": "master",
        "picks": ["絶好調+ Lv1 + 元気追加"],
        "pick_counts": [0, 1, 1],
    }
    custom_presence = {
        "effects": [{"kind": "value", "line": "好調消費1ターン", "to": "好調消費0ターン"}],
        "source": "master",
        "picks": ["好調コスト値-"],
        "pick_counts": [1, 0],
    }
    st = produce.ProduceState(
        run_id="run21-w15",
        week=15,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-run21",
        deck=["演出計画+", "エキサイト+", "存在感+", "ステップの基本"],
        custom_cards={"演出計画+": custom_plan, "存在感+": custom_presence},
        custom_card_slots={"演出計画+": [4, 0], "存在感+": [4, 7]},
        custom_receipts={
            "演出計画+": {"variant": custom_plan, "slot": [4, 0], "copies": 1},
            "存在感+": {"variant": custom_presence, "slot": [4, 7], "copies": 1},
        },
    )
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("演出計画+", 17603.19, 966.12, 0.625, 636.73),
            produce.produce_pick.PickEval("エキサイト+", 17217.56, 580.5, 0.5938, 527.7),
        ],
    )
    guard = produce.ProduceGuard()

    # Step 1 (resume, pending_change=None): re-select grid tile for 演出計画+.
    v1 = _w15_run21_change_scene(ts=100.0)
    r1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v1, st, 1, guard))
    assert r1["screen"] == "change_pick"
    assert r1["recommendation"] == {"action": "select_change", "change": "演出計画+"}
    assert r1["planned_tap"]["label"] == "演出計画"
    assert r1["planned_tap"]["point"][1] > 0.30
    assert guard.check_tap(v1, r1["planned_tap"]["label"], r1["planned_tap"]["reason"])["decision"] == "allow"

    produce.record_picker_tap(st, "change_pick", r1["recommendation"], r1["planned_tap"])
    card_change.remember(st, v1, r1["recommendation"])

    # Step 2 (pending_change set): confirm orange チェンジ button.
    v2 = _w15_run21_change_scene(ts=102.0)
    r2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v2, st, 1, guard))
    assert r2["screen"] == "change_pick"
    assert r2["recommendation"] == {"action": "confirm_change", "change": "演出計画+"}
    assert r2["planned_tap"]["label"] == "チェンジ"
    dec2 = guard.check_tap(v2, r2["planned_tap"]["label"], r2["planned_tap"]["reason"])
    assert dec2["decision"] == "allow"
    assert dec2["in_consult_shop"] is False

    card_change.remember(st, v2, r2["recommendation"])

    # Step 3 (receipt): replaces 演出計画+ and retires its custom metadata while keeping 存在感+.
    v3 = View([El("text", (0.15, 0.55, 0.70, 0.04), "演出計画+が静かな意志+にチェンジしました！")], ts=104.0)
    r3 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v3, st, 1, guard))
    assert r3["screen"] == "popup_reward"
    assert r3["recommendation"]["outgoing"] == "演出計画+"
    assert r3["recommendation"]["replacement"] == "静かな意志+"
    assert "演出計画+" not in st.deck and "静かな意志+" in st.deck
    assert "演出計画+" not in st.custom_cards
    assert "演出計画+" not in st.custom_card_slots
    assert "演出計画+" not in st.custom_receipts
    assert "存在感+" in st.custom_cards
    cfg = instances.config(st.deck, st.custom_cards, st.custom_receipts, slots=st.custom_card_slots)
    assert not cfg.get("custom_unresolved")


def test_custom_change_fail_closed_for_multi_copy_and_upgrade_mismatch(monkeypatch):
    """Fail-closed negative tests: multi-copy customized card or base/+ custom mismatch must
    never be confirmed or selected for card change."""
    custom_plan = {"effects": [], "source": "master", "pick_counts": [0, 1, 1]}

    # Case 1: duplicate copies of 演出計画+ in deck (ambiguous which copy is customized).
    st_dup = produce.ProduceState(
        run_id="dup-custom",
        week=15,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-dup",
        deck=["演出計画+", "演出計画+", "エキサイト+", "ステップの基本"],
        custom_cards={"演出計画+": custom_plan},
    )
    assert card_change.custom_change_blocked(st_dup, "演出計画+")
    card_change.remember(st_dup, View([], ts=100.0), {"change": "演出計画+"})
    v = _w15_run21_change_scene(ts=102.0)
    confirm_rep = dict(
        screen="change_pick",
        recommendation=dict(action="confirm_change", change="演出計画+"),
        planned_tap=dict(label="チェンジ", point=[0.50185, 0.90625]),
        parsed=dict(selected_name="演出計画+"),
    )
    assert not card_change.confirmation(st_dup, v, confirm_rep)
    st_dup.pending_change = None
    assert card_change.reselect_for_resume(st_dup, v, confirm_rep) is None

    # Unselected planner must exclude the blocked multi-copy custom card from candidates.
    v_unsel = View([
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "二 チェンジ", "secondary"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "チェンジ", "dim"),
        El("text", (0.2315, 0.175, 0.5389, 0.024), "スキルカードが選択されていません"),
        El("tile", (0.113, 0.7688, 0.1648, 0.0938), "演出計画", tile_class="card"),
        El("tile", (0.7241, 0.3115, 0.1648, 0.0927), "エキサイト", tile_class="card"),
        El("tile", (0.1111, 0.3115, 0.1648, 0.0927), "ステップの基本", tile_class="card"),
    ], ts=103.0)
    seen_cands: list[str] = []

    def _fake_rank(_cfg, cands, **kw):
        seen_cands[:] = list(cands)
        return [produce.produce_pick.PickEval(cands[0], 17200.0, 500.0, 0.6, 100.0)]

    monkeypatch.setattr(produce.produce_pick, "rank_deletions", _fake_rank)
    rep_unsel = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v_unsel, st_dup, 1, produce.ProduceGuard()))
    assert rep_unsel["screen"] == "change_pick"
    assert "演出計画+" not in seen_cands
    assert rep_unsel["recommendation"].get("change") != "演出計画+"

    # Pre-selected multi-copy custom card on resume fails closed without tapping confirm.
    rep_dup = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v, st_dup, 1, produce.ProduceGuard()))
    assert rep_dup["screen"] == "change_pick"
    assert rep_dup["recommendation"].get("action") != "confirm_change"
    assert rep_dup["recommendation"].get("change") != "演出計画+"

    # Case 2: base/+ mismatch between custom_cards (`演出計画`) and deck/preview (`演出計画+`).
    st_mismatch = produce.ProduceState(
        run_id="mismatch-custom",
        week=15,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-mismatch",
        deck=["演出計画+", "エキサイト+"],
        custom_cards={"演出計画": custom_plan},
    )
    assert card_change.custom_change_blocked(st_mismatch, "演出計画+")
    card_change.remember(st_mismatch, View([], ts=100.0), {"change": "演出計画+"})
    assert not card_change.confirmation(st_mismatch, v, confirm_rep)
    st_mismatch.pending_change = None
    assert card_change.reselect_for_resume(st_mismatch, v, confirm_rep) is None


def test_w15_run21_long_simulation_anchors_pending_change_to_action_ts(monkeypatch):
    """Run #21 W15 regression (`20261228-125118`, steps 1–5): Step 1 captures `v1` at `t0`,
    runs a 62s `terminal.deck_actions` campaign simulation, then taps `演出計画` at `t0 + 62s`.
    Anchoring `card_change.remember(..., ts=action_ts)` to `_post_tap_ts(v1.ts, tap_ts)` keeps
    Step 2 (`t0 + 64.5s`) within the 60s preview window so Step 2 confirms `チェンジ`, while
    stale pre-tap frames (`v2.ts <= action_ts`) and genuinely expired frames (`> 60s` after tap)
    remain strictly fail-closed."""
    custom_plan = {
        "effects": [
            {"kind": "value", "line": "絶好調4ターン", "to": "絶好調5ターン"},
            {"kind": "add", "to": "元気+9", "after": "以降、アクティブスキルカード使用時、固定元気+2"},
        ],
        "source": "master",
        "picks": ["絶好調+ Lv1 + 元気追加"],
        "pick_counts": [0, 1, 1],
    }
    st = produce.ProduceState(
        run_id="run21-w15-wave61i",
        week=15,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-run21",
        deck=["演出計画+", "エキサイト+", "存在感+", "ステップの基本"],
        custom_cards={"演出計画+": custom_plan},
        custom_card_slots={"演出計画+": [6, 6]},
        custom_receipts={"演出計画+": {"variant": custom_plan, "slot": [6, 6], "copies": 1}},
    )
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("演出計画+", 17603.19, 966.12, 0.625, 636.73),
            produce.produce_pick.PickEval("エキサイト+", 17217.56, 580.5, 0.5938, 527.7),
        ],
    )
    guard = produce.ProduceGuard()

    t0 = 1798462284.4
    tap_ts = t0 + 61.74  # 62s campaign simulation before tap executes
    v1 = _w15_run21_change_scene(ts=t0)
    r1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v1, st, 1, guard))
    assert r1["screen"] == "change_pick"
    assert r1["recommendation"] == {"action": "select_change", "change": "演出計画+"}
    assert r1["planned_tap"]["label"] == "演出計画"

    action_ts = produce._post_tap_ts(v1.ts, tap_ts)
    assert action_ts == tap_ts
    produce.record_picker_tap(st, "change_pick", r1["recommendation"], r1["planned_tap"])
    card_change.remember(st, v1, r1["recommendation"], ts=action_ts)
    assert st.pending_change is not None
    assert st.pending_change[2] == action_ts

    # Negative fail-closed: pre-tap / same-ts frame (`v.ts <= action_ts`) is rejected.
    v_stale = _w15_run21_change_scene(ts=action_ts)
    rep_confirm = dict(
        screen="change_pick",
        recommendation=dict(action="confirm_change", change="演出計画+"),
        planned_tap=dict(label="チェンジ", point=[0.50185, 0.90625]),
        parsed=dict(selected_name="演出計画+"),
    )
    assert not card_change.confirmation(st, v_stale, rep_confirm)

    # Negative fail-closed: genuinely expired frame (`> 60s` after tap) is rejected.
    v_expired = _w15_run21_change_scene(ts=action_ts + 61.0)
    assert not card_change.confirmation(st, v_expired, rep_confirm)

    # Positive: Step 2 frame captured 2.5s after tap confirms orange `チェンジ`.
    v2 = _w15_run21_change_scene(ts=action_ts + 2.52)
    r2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), v2, st, 2, guard))
    assert r2["screen"] == "change_pick"
    assert r2["recommendation"] == {"action": "confirm_change", "change": "演出計画+"}
    assert r2["planned_tap"]["label"] == "チェンジ"
    dec2 = guard.check_tap(v2, r2["planned_tap"]["label"], r2["planned_tap"]["reason"])
    assert dec2["decision"] == "allow"
    assert dec2["in_consult_shop"] is False


def _w15_run21_wrapped_receipt_scene(
    *,
    suffix_el: El | None = ...,
    ts: float = 1798463390.83,
) -> View:
    """Exact OCR boxes from Run #21 W15 wrapped change receipt (`/tmp/run21_agitato_done_scene.json`, seq 28414)."""
    els: list[El] = [
        El("button", (0.0444, 0.0292, 0.2222, 0.0917), "授業", "secondary"),
        El("button", (0.7333, 0.0292, 0.2222, 0.0917), "審查基准 950", "secondary"),
        El("button", (0.0556, 0.7073, 0.3926, 0.0344), "ーリヤ", "dim"),
        El("text", (0.4537, 0.0479, 0.1463, 0.0312), "45/45"),
        El("text", (0.5111, 0.0823, 0.1, 0.0312), "480"),
        El("text", (0.4167, 0.6208, 0.1667, 0.0292), "大胆不敵+"),
        El("text", (0.1593, 0.7573, 0.6519, 0.0292), "演出計画+を大胆不敵+にチェンジしま"),
        El("tile", (0.3407, 0.4177, 0.3204, 0.2021), "大胆不敵", tile_class="card"),
        El("tile", (0.3833, 0.924, 0.0296, 0.0229), "", tile_class="item"),
    ]
    if suffix_el is ...:
        els.insert(3, El("icon", (0.1574, 0.7146, 0.1204, 0.1052), "した"))
    elif suffix_el is not None:
        els.insert(3, suffix_el)
    return View(els, ts=ts)


def _w15_run21_custom_state(*, extra_deck: tuple[str, ...] = (), custom_key: str = "演出計画+") -> produce.ProduceState:
    custom_plan = {
        "effects": [
            {"kind": "value", "line": "絶好調4ターン", "to": "絶好調5ターン"},
            {"kind": "add", "to": "元気+9", "after": "以降、アクティブスキルカード使用時、固定元気+2"},
        ],
        "source": "master",
        "picks": ["絶好調+ Lv1 + 元気追加"],
        "pick_counts": [0, 1, 1],
    }
    custom_presence = {
        "effects": [{"kind": "value", "line": "好調消費1ターン", "to": "好調消費0ターン"}],
        "source": "master",
        "picks": ["好調コスト値-"],
        "pick_counts": [1, 0],
    }
    return produce.ProduceState(
        run_id="run21-w15-wrapped-receipt",
        week=15,
        plan="センス",
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        campaign_origin="origin-run21",
        deck=["演出計画+", "エキサイト+", "存在感+", "ステップの基本", *extra_deck],
        custom_cards={custom_key: custom_plan, "存在感+": custom_presence},
        custom_card_slots={custom_key: [6, 6], "存在感+": [4, 7]},
        custom_receipts={
            custom_key: {"variant": custom_plan, "slot": [6, 6], "copies": 1},
            "存在感+": {"variant": custom_presence, "slot": [4, 7], "copies": 1},
        },
    )


@pytest.mark.parametrize(
    "suffix_el",
    [
        El("icon", (0.1574, 0.7146, 0.1204, 0.1052), "した"),
        El("text", (0.1593, 0.7900, 0.0800, 0.0292), "した"),
    ],
)
def test_w15_run21_wrapped_change_receipt_and_passive_receipt_retire_custom_card(suffix_el):
    """Run #21 W15 regression (`/tmp/run21_agitato_done_scene.json`, seq 28414):
    wrapped `演出計画+を大胆不敵+にチェンジしま` + `icon("した")` / `text("した")`
    resolves cleanly in both `receipt()` (active `pending_change`) and `passive_receipt()` /
    `scout_scene()` (resumed >60s later), retiring single-copy `演出計画+` custom metadata."""
    guard = produce.ProduceGuard()
    v = _w15_run21_wrapped_receipt_scene(suffix_el=suffix_el)

    # 1. Active `receipt()` with `pending_change`
    st_live = _w15_run21_custom_state()
    card_change.remember(st_live, View([], ts=v.ts - 5.0), {"action": "confirm_change", "change": "演出計画+"})
    got_live = card_change.receipt(st_live, v)
    assert got_live is not None
    el_live, rec_live = got_live
    assert el_live.kind == "text"
    assert rec_live["action"] == "dismiss_popup"
    assert rec_live["outgoing"] == "演出計画+"
    assert rec_live["replacement"] == "大胆不敵+"
    assert "演出計画+" not in st_live.deck and "大胆不敵+" in st_live.deck
    assert "演出計画+" not in st_live.custom_cards and "存在感+" in st_live.custom_cards
    assert "演出計画+" not in st_live.custom_card_slots and "存在感+" in st_live.custom_card_slots
    assert "演出計画+" not in st_live.custom_receipts and "存在感+" in st_live.custom_receipts
    assert guard.check_tap(v, el_live.text, "advance verified card replacement")["decision"] == "allow"

    # 2. Passive `passive_receipt()` + `scout_scene()` (pending_change=None, resumed >60s later)
    st_passive = _w15_run21_custom_state()
    rep = produce.scout_scene(v, st_passive, deals=1, guard=guard)
    assert rep["screen"] == "popup_reward"
    assert rep["recommendation"]["action"] == "dismiss_popup"
    assert rep["recommendation"]["outgoing"] == "演出計画+"
    assert rep["recommendation"]["replacement"] == "大胆不敵+"
    assert rep["planned_tap"] is not None
    assert produce._anchored_tap(v, rep["planned_tap"])
    assert guard.check_tap(v, rep["planned_tap"]["label"], rep["planned_tap"]["reason"])["decision"] == "allow"
    assert "演出計画+" not in st_passive.deck and "大胆不敵+" in st_passive.deck
    assert "演出計画+" not in st_passive.custom_cards and "存在感+" in st_passive.custom_cards
    assert "演出計画+" not in st_passive.custom_card_slots and "存在感+" in st_passive.custom_card_slots
    assert "演出計画+" not in st_passive.custom_receipts and "存在感+" in st_passive.custom_receipts


@pytest.mark.parametrize(
    "bad_suffix",
    [
        None,  # truncated `...にチェンジしま` without `した`
        El("icon", (0.5000, 0.7146, 0.1204, 0.1052), "した"),  # horizontally misaligned
        El("icon", (0.1574, 0.7100, 0.1204, 0.0300), "した"),  # strictly above line (bottom <= a_bottom)
        El("icon", (0.1574, 0.8500, 0.1204, 0.0300), "した"),  # too far below
        El("icon", (0.1574, 0.7146, 0.1204, 0.1052), "ますか"),  # question / blocked cue
    ],
)
def test_wrapped_change_receipt_fail_closed_on_missing_or_misaligned_suffix(bad_suffix):
    v = _w15_run21_wrapped_receipt_scene(suffix_el=bad_suffix)

    st_live = _w15_run21_custom_state()
    before = list(st_live.deck)
    card_change.remember(st_live, View([], ts=v.ts - 5.0), {"action": "confirm_change", "change": "演出計画+"})
    assert card_change.receipt(st_live, v) is None
    assert st_live.deck == before
    assert "演出計画+" in st_live.custom_cards

    st_passive = _w15_run21_custom_state()
    assert card_change.passive_receipt(st_passive, v) is None
    assert st_passive.deck == before
    assert "演出計画+" in st_passive.custom_cards


def test_passive_receipt_fail_closed_for_multi_copy_and_mismatch_custom_cards():
    v = _w15_run21_wrapped_receipt_scene()

    # Multi-copy customized card in deck -> strictly blocked
    st_dup = _w15_run21_custom_state(extra_deck=("演出計画+",))
    before_dup = list(st_dup.deck)
    assert card_change.passive_receipt(st_dup, v) is None
    assert st_dup.deck == before_dup
    assert "演出計画+" in st_dup.custom_cards

    # Base/+ mismatch in custom_cards -> strictly blocked
    st_mismatch = _w15_run21_custom_state(custom_key="演出計画")
    before_mis = list(st_mismatch.deck)
    assert card_change.passive_receipt(st_mismatch, v) is None
    assert st_mismatch.deck == before_mis
    assert "演出計画" in st_mismatch.custom_cards


def _w3_luv_icon_preview_change_scene(
    *,
    preview_title_el: El | None = ...,  # type: ignore[assignment]
    ts: float = 1798678319.9843144,
) -> View:
    """Exact OCR boxes from Speedrun Idol #8 W3 `おでかけ` `change_pick` pause (`seq 68984`),
    where the top preview title `笑顔の基本` was classified as `kind="icon"`."""
    if preview_title_el is ...:
        preview_title_el = El("icon", (0.2611, 0.0208, 0.2204, 0.0927), "笑顔の基本")
    elements = [
        El("button", (0.0, 0.0219, 0.3944, 0.0437), "二 チェンジ", "secondary"),
        El("button", (0.0463, 0.2083, 0.2093, 0.0375), "強化確認", "secondary"),
        El("button", (0.3259, 0.8771, 0.3519, 0.0583), "チェンジ", "primary"),
        El("text", (0.8796, 0.0854, 0.0667, 0.0292), "2"),
        El("text", (0.3889, 0.1198, 0.1296, 0.0292), "元気+4"),
        El("text", (0.3889, 0.1479, 0.1648, 0.0281), "好印象+2"),
        El("text", (0.2667, 0.1781, 0.2278, 0.025), "レッスン中1回"),
        El("badge", (0.6444, 0.3469, 0.0204, 0.0115), ""),
        El("badge", (0.237, 0.576, 0.0204, 0.0115), ""),
        El("badge", (0.4407, 0.576, 0.0204, 0.0115), ""),
        El("badge", (0.6444, 0.576, 0.0204, 0.0115), ""),
        El("tile", (0.05, 0.0854, 0.2, 0.1125), "笑顔の基本", tile_class="card"),
        El("tile", (0.3148, 0.3115, 0.1667, 0.0938), "盛り上げの基本", tile_class="card"),
        El("tile", (0.7222, 0.3115, 0.1667, 0.0927), "ラブリーウインク", tile_class="card"),
        El("tile", (0.3167, 0.5406, 0.1648, 0.0927), "ワクワクが止まらない", tile_class="card"),
        El("tile", (0.7241, 0.5406, 0.1648, 0.0927), "また、明日", tile_class="card"),
        El("tile", (0.113, 0.5396, 0.1648, 0.0927), "パステル気分", tile_class="card"),
        El("tile", (0.5204, 0.5406, 0.1648, 0.0927), "成長痛", tile_class="card"),
        El("tile", (0.7241, 0.426, 0.1648, 0.0927), "セリフの基本", tile_class="card"),
        El("tile", (0.113, 0.3104, 0.1648, 0.0927), "ファンサの基本", tile_class="card"),
        El("tile", (0.5204, 0.3104, 0.1648, 0.0927), "元気な挨拶", tile_class="card"),
        El("tile", (0.1111, 0.6542, 0.1667, 0.0948), "挨拶の基本", tile_class="card"),
        El("tile", (0.3167, 0.426, 0.1667, 0.0927), "笑顔の基本", tile_class="card"),
        El("tile", (0.5185, 0.426, 0.1648, 0.0927), "盛り上げの基本", tile_class="card"),
        El("tile", (0.1111, 0.425, 0.1667, 0.0938), "笑顔の基本", tile_class="card"),
    ]
    if preview_title_el is not None:
        elements.insert(1, preview_title_el)
    return View(elements, ts=ts)


def _w3_luv_state() -> produce.ProduceState:
    return produce.ProduceState(
        run_id="20261231-004249-初-legend-姫崎莉波_L_U_V_",
        week=3,
        plan="ロジック",
        idol="姫崎莉波【L.U.V】",
        dry_run=False,
        campaign_origin="20261231-004249-初-legend-姫崎莉波_L_U_V_",
        deck=[
            "笑顔の基本",
            "笑顔の基本",
            "盛り上げの基本",
            "セリフの基本",
            "ファンサの基本",
            "盛り上げの基本",
            "挨拶の基本",
            "また、明日",
            "成長痛+",
            "パステル気分+",
            "元気な挨拶+",
            "ラブリーウインク",
            "ワクワクが止まらない+",
        ],
    )


def test_w3_change_pick_icon_kind_preview_title_live_confirm_and_resume_replay(monkeypatch):
    """Wave 73U regression: Speedrun Idol #8 W3 `change_pick` where the top preview card title
    `笑顔の基本` is emitted with `kind="icon"` (`centre[1]=0.067 < 0.30`)."""
    guard = produce.ProduceGuard()
    scene = _w3_luv_icon_preview_change_scene()

    # 1. Active live step (step 183 after step 182 tapped `笑顔の基本`): confirms `チェンジ` immediately.
    st_live = _w3_luv_state()
    card_change.remember(st_live, View([], ts=scene.ts - 1.5), {"change": "笑顔の基本"})
    st_live.last_change_pick_base = "笑顔の基本"
    st_live.last_change_pick_point = (0.1954, 0.47235)
    rep_live = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st_live, 1, guard))
    assert rep_live["screen"] == "change_pick"
    assert rep_live["recommendation"] == {"action": "confirm_change", "change": "笑顔の基本"}
    assert rep_live["planned_tap"]["label"] == "チェンジ"
    assert produce._anchored_tap(scene, rep_live["planned_tap"])
    assert guard.check_tap(scene, rep_live["planned_tap"]["label"], rep_live["planned_tap"]["reason"])["decision"] == "allow"

    # 2. Resume path (`pending_change is None`): Step 1 re-selects `笑顔の基本`, Step 2 confirms `チェンジ`.
    st_resume = _w3_luv_state()
    assert st_resume.pending_change is None
    monkeypatch.setattr(
        produce.produce_pick,
        "rank_deletions",
        lambda *a, **kw: [
            produce.produce_pick.PickEval("笑顔の基本", 15566.25, 834.12, 0.625, 704.63),
            produce.produce_pick.PickEval("ファンサの基本", 14732.12, 0.0, 0.5, 0.0),
        ],
    )
    rep1 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st_resume, 1, guard))
    assert rep1["screen"] == "change_pick"
    assert rep1["recommendation"] == {"action": "select_change", "change": "笑顔の基本"}
    assert rep1["planned_tap"]["label"] == "笑顔の基本"
    assert produce._anchored_tap(scene, rep1["planned_tap"])
    assert guard.check_tap(scene, rep1["planned_tap"]["label"], rep1["planned_tap"]["reason"])["decision"] == "allow"

    card_change.remember(st_resume, scene, rep1["recommendation"], ts=scene.ts - 1.0)
    rep2 = asyncio.run(produce._scout_live_scene(SimpleNamespace(), scene, st_resume, 1, guard))
    assert rep2["screen"] == "change_pick"
    assert rep2["recommendation"] == {"action": "confirm_change", "change": "笑顔の基本"}
    assert rep2["planned_tap"]["label"] == "チェンジ"
    assert produce._anchored_tap(scene, rep2["planned_tap"])
    assert guard.check_tap(scene, rep2["planned_tap"]["label"], rep2["planned_tap"]["reason"])["decision"] == "allow"


@pytest.mark.parametrize(
    "bad_preview_el",
    [
        None,  # tile-only preview with zero OCR title -> must NOT confirm or reselect
        El("icon", (0.2611, 0.0208, 0.2204, 0.0927), "ファンサの基本"),  # mismatched card title
        El("icon", (0.2611, 0.0208, 0.2204, 0.0927), "笑顔の基本", "dim"),  # dimmed icon title
        El("icon", (0.2611, 0.0208, 0.2204, 0.0927), "笑顔の基本", "disabled"),  # disabled icon title
        El("icon", (0.2611, 0.3500, 0.2204, 0.0927), "笑顔の基本"),  # icon below preview band (centre[1] >= 0.30)
    ],
)
def test_w3_change_pick_icon_preview_fail_closed_negatives(bad_preview_el):
    scene = _w3_luv_icon_preview_change_scene(preview_title_el=bad_preview_el)
    confirm_btn = next(e for e in scene.all("button") if e.text == "チェンジ")
    fake_confirm = {
        "screen": "change_pick",
        "recommendation": {"action": "confirm_change", "change": "笑顔の基本"},
        "planned_tap": {"label": confirm_btn.text, "point": list(confirm_btn.centre)},
        "parsed": {"selected_name": "笑顔の基本"},
    }

    # Active `pending_change` must reject confirming `チェンジ`.
    st_live = _w3_luv_state()
    card_change.remember(st_live, View([], ts=scene.ts - 1.5), {"change": "笑顔の基本"})
    assert not card_change.confirmation(st_live, scene, fake_confirm)

    # Resume (`pending_change is None`) must also refuse to re-select without corroborated preview title.
    st_resume = _w3_luv_state()
    assert card_change.reselect_for_resume(st_resume, scene, fake_confirm) is None


def test_change_confirm_modal_rejects_mismatched_top_icon_title():
    st = _w3_luv_state()
    card_change.remember(st, View([], ts=100.0), {"action": "confirm_change", "change": "笑顔の基本"})
    confirm_btn = El("button", (0.52, 0.72, 0.32, 0.06), "チェンジする", "primary")
    modal_view = View(
        [
            El("dialog", (0.10, 0.20, 0.80, 0.60), "スキルカードチェンジ確認"),
            El("icon", (0.26, 0.05, 0.22, 0.06), "ファンサの基本"),
            El("text", (0.20, 0.45, 0.60, 0.04), "スキルカードをチェンジしますか？"),
            confirm_btn,
        ],
        ts=102.0,
    )
    rep = {
        "recommendation": {"modal": "スキルカードチェンジ確認"},
        "planned_tap": {"label": confirm_btn.text, "point": list(confirm_btn.centre)},
        "parsed": {},
    }
    assert not card_change.confirmation(st, modal_view, rep)
