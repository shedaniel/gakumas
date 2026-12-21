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
