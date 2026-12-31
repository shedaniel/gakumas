"""Replay archived handoffs without touching the game, original trace or any inventory."""
import asyncio
import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from gk.config import CONFIG
from gk.agent import produce, road
from gk.exam import sim, traces

DATA = CONFIG.data
WATER = "初星水"
WHEY = "初星ホエイプロテイン"


def capture(key):
    path = DATA / f"produce/reviews/20261212-reopen-{key}.jpg"
    if not all(p.exists() for p in [path, path.with_suffix(".json"), DATA / "zukan/zukan.json"]):
        pytest.skip("requires archived maps and P-drink catalogue")
    frame = cv2.imread(str(path))
    v = produce._as_view(json.loads(path.with_suffix(".json").read_text())["payload"])
    r = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=DATA)),
                        frame=lambda: asyncio.sleep(0, result=frame))
    return r, v


@pytest.mark.parametrize("key,battle,expected", [
    ("w7start", False, [WATER]), ("w7t3", True, [WATER]), ("w7t6", True, [WATER]),
    ("w9start", False, [WATER, WHEY]), ("w7retry", True, []),
])
def test_icons_recover_missing_tiles_only_on_anchored_toolbar(key, battle, expected):
    r, v = capture(key)
    assert not produce.extract_bottom_bar_drinks(v)
    st = produce.ProduceState(run_id="recover")
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=battle))
    assert st.drinks == expected


def test_partial_map_read_cannot_discard_another_known_drink(monkeypatch):
    r, v = capture("w9start")
    st = produce.ProduceState(run_id="partial", drinks=[WATER, WHEY])
    monkeypatch.setattr(road, "read_battle_drinks", lambda *a, **kw: [(0, WATER, (0, 0))])
    asyncio.run(produce._recover_visible_drinks(r, st, v))
    assert st.drinks == [WATER, WHEY]


def archived_trace():
    path = next((DATA / "road/traces").glob("*1797084408.jsonl"), None)
    if not path or not traces.snapshot_path(path).exists():
        pytest.skip("requires archived Agitato W7 trace")
    cfg = traces.compiled(json.loads(traces.snapshot_path(path).read_text()))
    rows, _ = traces.read_file(path)
    return cfg, rows


@pytest.mark.parametrize("opening,visible,expected", [
    ([], [WATER], [WATER]), ([WATER, WHEY], [WHEY], [WHEY]), ([WATER], [], []),
])
def test_replay_restores_only_current_inventory_and_preserves_lesson(tmp_path, opening, visible, expected):
    cfg, rows = archived_trace()
    cfg.update(drinks=opening, max_stamina=36)
    root = tmp_path / "road/traces"
    root.mkdir(parents=True)
    path = root / "copy.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows[:2]))
    snapshot = traces.snapshot_path(path)
    saved = json.dumps(cfg)
    snapshot.write_text(saved)
    steps = []
    run = SimpleNamespace(road_trace=path.name, service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
                          step=lambda *args: asyncio.sleep(0, result=steps.append(args)))
    m = road.Mirror(cfg["deck"], [1.] * 8, 21, road.load_cards(), is_lesson=True,
                    clear_score=90, perfect_score=250, drinks=visible)
    hud = dict(score=7, turns_left=6, held_drinks=visible)
    asyncio.run(road.resume_from_trace(run, m, dict(cfg, drinks=visible), 3, hud))
    assert "2 rows" in steps[0][0]
    assert m.remaining_drinks() == expected
    assert (m.s.turn, m.s.max_stamina, m.s.score) == (3, 36, 7)
    assert (m.s.is_lesson, m.s.clear_score, m.s.perfect_score) == (True, 90, 250)
    assert snapshot.read_text() == saved and cfg["drinks"] == opening
    m.sync_hand(rows[2]["hand"])
    assert [m.s.cards[i].name for i in m.s.hand] == rows[2]["hand"]


def test_drink_with_unchanged_hand_replays_exactly_once():
    cfg, rows = archived_trace()
    cfg["drinks"] = []
    drink = dict(rows[0], play="drink:" + WATER, drink_slots=[WATER])
    assert traces.played(drink, rows[0]) == "drink:" + WATER
    ev = traces.run([drink, rows[0]], cfg, upto=1)
    actions = [e for e in ev if e["at"] == "play"]
    assert len(actions) == 1 and actions[0]["card"] == "drink:" + WATER
    s = ev[-1]["state"]
    assert s.score == 10 and list(s.drinks) == [None]
    assert sim.drink_action(0) not in sim.legal_actions(s)


def test_opening_exam_does_not_inherit_lesson_and_keeps_utility():
    cfg, rows = archived_trace()
    cfg.update(is_lesson=False, objective="mean", battle_utility={"kind": "midterm", "fail_score": 25000},
               max_stamina=36)
    s, _ = traces.resume_state(rows[:1], traces.compiled(cfg))
    assert not s.is_lesson and s.clear_score is None and s.perfect_score is None
    assert sim.battle_utility(s)["fail_score"] == 25000
    assert s.max_stamina == 36


def test_duplicate_drink_preserves_the_unspent_slot():
    cfg, rows = archived_trace()
    row = dict(rows[0], play="drink:" + WATER, drink_slots=[WATER, WATER], drink_slot=1)
    s, _ = traces.resume_state([row], cfg)
    assert [d.name if d else None for d in s.drinks] == [WATER, None]
    assert s.score == 10


def test_midterm_turn_four_separates_bottle_rim_from_stage_edges():
    r, _ = capture("w10t4dial")
    frame = asyncio.run(r.frame())
    icons = road.read_battle_drinks(frame, zukan_root=DATA/"zukan", held_row=True)
    assert [n for _, n, _ in icons] == [WATER, WHEY]
    assert road.complete_drink_bar(frame, icons)
    # A missing first bottle is unknown. The second bottle alone cannot establish that it was consumed.
    assert not road.complete_drink_bar(frame, icons[1:])


def test_missing_first_slot_requires_same_hud_and_complete_positive_second_read():
    r, _ = capture("w10t4dial")
    frame = asyncio.run(r.frame())
    icons = road.read_battle_drinks(frame, zukan_root=DATA/"zukan", held_row=True)
    hand = [("存在感+", 0), ("ひと呼吸", 0), ("楽観的+", 0)]
    opening = dict(frame=frame, hand=hand, hp=25, score=2169, turns_left=7)
    obscured = frame.copy()
    cv2.circle(obscured, icons[0][2], round(.6*road._DRINK_MATCH_SIZE), (40, 40, 40), -1)
    current = dict(opening, frame=obscured)
    restored, complete = road.battle_drink_read(current, opening, DATA/"zukan")
    assert complete and [n for _, n, _ in restored] == [WATER, WHEY]
    for changed in (dict(turns_left=6), dict(score=2179), dict(hand=hand[::-1])):
        partial, complete = road.battle_drink_read(current, opening | changed, DATA/"zukan")
        assert not complete and [n for _, n, _ in partial] == [WHEY]


def test_empty_slots_overrule_older_inventory_but_obstruction_cannot():
    r, v = capture("w10t4dial")
    old = asyncio.run(r.frame())
    path = DATA / "produce/reviews/20261212-105104-t5.jpg"
    if not path.exists():
        pytest.skip("requires archived empty row")
    empty = cv2.imread(str(path))
    st = produce.ProduceState(run_id="empty", drinks=[WATER, WHEY])
    r.frame = lambda: asyncio.sleep(0, result=np.zeros_like(empty))
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=True))
    assert st.drinks == [WATER, WHEY]
    r.frame = lambda: asyncio.sleep(0, result=empty)
    asyncio.run(produce._recover_visible_drinks(r, st, v, battle=True))
    assert st.drinks == []
    hud = dict(frame=empty, turns_left=5, hand=[("a", 0)], score=5, hp=10)
    assert road.battle_drink_read(hud, dict(hud, frame=old), DATA/"zukan") == ([], True)
    hidden = dict(hud, frame=np.zeros_like(empty))
    assert road.battle_drink_read(hidden, dict(hud, frame=old), DATA/"zukan") == ([], False)


def test_midterm_full_hp_warning_requires_the_linked_drink():
    from gk.agent import exam_resume

    source = next(DATA.glob("produce/runs/20261213-124035-*.json"), None)
    if not source:
        pytest.skip("private midterm segment absent")
    saved = json.loads(source.read_text())
    name = exam_resume.interrupted_drink(DATA, source.stem, saved)
    assert name == "フレッシュビネガー"
    with (DATA / "produce/evidence" / source.stem / "events.jsonl").open() as log:
        for event in map(json.loads, log):
            if event["event"] == "scene":
                view = produce._as_view(event["scene"])
    guard = produce.ProduceGuard()
    assert not guard.classify(view).dangerous
    button = exam_resume.drink_cancel(view, name)
    assert button.text == "キャンセル"
    guard.check_tap(view, button.text, "cancel interrupted P-drink review", allow_cancel=True)
    guard.check_tap(view, "決定", f"confirm P-drink modal ({name})")
    assert not exam_resume.drink_cancel(view, WATER)


def test_midterm_inventory_count_recovery_only_from_linked_scan():
    from gk.agent import exam_resume

    source = next(DATA.glob("produce/runs/20261213-124853-*.json"), None)
    if not source:
        pytest.skip("private midterm inventory absent")
    saved = json.loads(source.read_text())
    assert exam_resume.same_exam_inventory(DATA, saved, 18)
    assert not exam_resume.same_exam_inventory(DATA, saved, 17)
    saved["campaign_origin"] = "other"
    assert not exam_resume.same_exam_inventory(DATA, saved, 18)


def test_supply_drink_transition_not_a_new_offer():
    folder = next(DATA.glob("produce/evidence/20261213-141712-*"), None)
    if not folder:
        pytest.skip("private supply review absent")
    state = produce.ProduceState.from_dict(json.loads((DATA/"produce/runs"/(folder.name+".json")).read_text()))
    state.history.pop()
    with (folder / "events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    from unittest.mock import patch
    with patch("gk.agent.terminal.rewards", side_effect=AssertionError("duplicate offer")):
        receipt = produce.scout_scene(scenes[-3]["scene"], state)
        assert receipt["recommendation"]["receipt_only"]
        assert state.drinks == ["烏龍茶"]
        state.history.append(dict(receipt, week=state.week, ts=scenes[-3]["scene"]["ts"]))
        bonus = produce.scout_scene(scenes[-2]["scene"], state)
        assert not bonus["planned_tap"]
        assert bonus["recommendation"]["action"] == "wait_reward_transition"
        assert produce.inspect_produce_screen(produce._as_view(scenes[-1]["scene"])).kind == "popup_reward"


def test_lesson_split_drink_title_requires_matching_effect():
    path = next(DATA.glob("produce/runs/20261213-152543-*.json"), None)
    if not path:
        pytest.skip("private W12 lesson receipt absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])
    _, name = produce._lesson_drink_receipt(view, state)
    assert name == "アイスコーヒー"
    view.find("集中+3").text = "集中+4"
    assert not produce._lesson_drink_receipt(view, state)


def test_lesson_drink_effect_wrap_and_stray_offer_tile():
    path = next(DATA.glob("produce/runs/20261213-153057-*.json"), None)
    if not path:
        pytest.skip("private W14 lesson receipt absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    with next(DATA.glob("produce/evidence/20261213-155923-*/events.jsonl")).open() as log:
        scenes = scenes[-3:] + [r for r in map(json.loads, log) if r["event"] == "scene"]
    for row in scenes:
        view = produce._as_view(row["scene"])
        _, name = produce._lesson_drink_receipt(view, state)
        assert name == "初星スペシャル青汁"
        if produce.inspect_produce_screen(view).kind == "drink_pick":
            assert produce.scout_scene(view, state)["screen"] == "popup_reward"
        view.find("札に").text = "札に追加"
        assert not produce._lesson_drink_receipt(view, state)


def test_lesson_recovery_drink_prefix():
    path = next(DATA.glob("produce/runs/20261213-163347-*.json"), None)
    if not path:
        pytest.skip("private W16 recovery drink absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    with (DATA/"produce/evidence"/path.stem/"events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    for row in scenes[-3:]:
        view = produce._as_view(row["scene"])
        _, name = produce._lesson_drink_receipt(view, state)
        assert name == "リカバリドリンク"


def test_effect_matches_allows_katakana_ocr_drops_and_blocks_semantic_changes(monkeypatch):
    from gk.agent import supply
    from gk.agent.scene import El, View

    assert supply.effect_matches("スキルカド使用数追加+1", "スキルカード使用数追加+1")
    assert supply.effect_matches("スキルド使用数追加+1", "スキルカード使用数追加+1")
    assert supply.effect_matches(
        "ランダムな強化済みスキルカード(SSR)を手札にû生成",
        "ランダムな強化済みスキルカード（SSR）を、手札に生成",
    )

    assert not supply.effect_matches("集中+4", "集中+3")
    assert not supply.effect_matches("パラメータ-10", "パラメータ+10")
    assert not supply.effect_matches(
        "ランダムな強化済みスキルカード(SR)を手札に生成",
        "ランダムな強化済みスキルカード(SSR)を手札に生成",
    )
    assert not supply.effect_matches(
        "ランダムな強化済みスキルカード(SSR)を手札に追加",
        "ランダムな強化済みスキルカード(SSR)を手札に生成",
    )

    assert (DATA / "master/produce_hajime_legend.json").is_file()
    monkeypatch.setenv("GK_DATA", str(DATA))

    ev_path = DATA / "produce/evidence/20261214-204631-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    seq878 = None
    step22_view = None
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene":
                if row.get("seq") == 878:
                    seq878 = produce._as_view(row["scene"])
                if row.get("step") == 22 and step22_view is None:
                    step22_view = produce._as_view(row["scene"])
    if seq878 is None:
        seq878 = View(
            [
                El("button", (0.0444, 0.0187, 0.2222, 0.0917), "Da.レッスン", "secondary"),
                El("button", (0.7352, 0.0187, 0.2222, 0.0917), "300 審查基準", "secondary"),
                El("text", (0.1741, 0.7135, 0.4296, 0.026), "スキルカド使用数追加+1"),
                El("text", (0.3093, 0.6656, 0.3926, 0.0344), "初星ホエイプロテイン"),
                El("text", (0.4556, 0.0406, 0.1426, 0.0281), "45/45"),
                El("text", (0.5148, 0.074, 0.0944, 0.0271), "110"),
                El("text", (0.1037, 0.5823, 0.1556, 0.0292), "獲得Pポ"),
                El("text", (0.8037, 0.5813, 0.0796, 0.0323), "80"),
            ],
            ts=10.0,
        )
    if step22_view is None:
        step22_view = View(
            [
                El("text", e.box, "スキルド使用数追加+1") if "スキルカド" in e.text else e
                for e in seq878.elements
            ],
            ts=seq878.ts,
        )

    for view in (seq878, step22_view):
        st = produce.ProduceState(
            run_id="drink-ocr-sim",
            week=4,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
        )
        st.history = [
            {
                "week": 4,
                "ts": view.ts - 5.0,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["獲得Pポイント"]},
                "planned_tap": {"label": "獲得Pポイント"},
            }
        ]
        receipt = produce._lesson_drink_receipt(view, st)
        assert receipt is not None
        assert receipt[1] == WHEY


def test_resume_unknown_lesson_drink_receipt_retries_transient_ocr_drop(tmp_path, monkeypatch):
    from gk.agent.scene import El, View
    from test_produce import FakeProduceRun

    assert (DATA / "master/produce_hajime_legend.json").is_file()
    monkeypatch.setenv("GK_DATA", str(DATA))
    monkeypatch.delenv("GK_TERMINAL_ORIGIN", raising=False)

    def make_view(effect_text: str, ts: float) -> View:
        return View(
            [
                El("button", (0.0444, 0.0187, 0.2222, 0.0917), "Da.レッスン", "secondary"),
                El("button", (0.7352, 0.0187, 0.2222, 0.0917), "300 審査基準", "secondary"),
                El("text", (0.1741, 0.7135, 0.4296, 0.026), effect_text),
                El("text", (0.3093, 0.6656, 0.3926, 0.0344), WHEY),
                El("text", (0.4556, 0.0406, 0.1426, 0.0281), "45/45"),
                El("text", (0.5148, 0.074, 0.0944, 0.0271), "110"),
                El("text", (0.1037, 0.5823, 0.1556, 0.0292), "獲得Pポ"),
                El("text", (0.8037, 0.5813, 0.0796, 0.0323), "80"),
            ],
            ts=ts,
        )

    def make_checkpoint(root, run_id: str) -> produce.ProduceState:
        st = produce.ProduceState(
            run_id=run_id,
            campaign_origin=run_id,
            week=4,
            scenario="初",
            difficulty="legend",
            idol="葛城リーリヤ【Agitato】",
            plan="センス",
            dry_run=False,
            status="stopped",
            p_points=190,
            stats={"vo": 150, "da": 260, "vi": 150},
            deck=["楽観的+", "始まりの合図"],
            drinks=[],
            history=[
                {
                    "week": 4,
                    "ts": 5.0,
                    "screen": "popup_reward",
                    "recommendation": {"action": "dismiss_popup", "cues": ["獲得Pポイント"]},
                    "planned_tap": {"label": "獲得Pポイント"},
                }
            ],
        )
        produce.save_run(root, st)
        return st

    pos_dir = tmp_path / "recover"
    ckpt = make_checkpoint(pos_dir, "ckpt-pos")
    bad_frame = make_view("スカド使用数追加+1", 10.0)
    good_frame = make_view("スキルカド使用数追加+1", 11.0)
    args = {
        "max_steps": "1",
        "dry_run": "0",
        "idol": "葛城リーリヤ【Agitato】",
        "scenario": "初",
        "difficulty": "legend",
        "resume_campaign": ckpt.run_id,
    }
    run = FakeProduceRun([bad_frame, good_frame], args=args, data_dir=pos_dir)
    result = asyncio.run(produce.produce_play(run))
    assert "stopped safely" not in result
    assert any(label == WHEY for label, _why, _pt in run.taps)

    neg_dir = tmp_path / "abort"
    ckpt_neg = make_checkpoint(neg_dir, "ckpt-neg")
    bad_frames = [make_view("スカド使用数追加+1", 10.0 + i) for i in range(4)]
    bad_run = FakeProduceRun(bad_frames, args={**args, "resume_campaign": ckpt_neg.run_id}, data_dir=neg_dir)
    seen_scenes = 0
    orig_scene = bad_run.scene

    async def counted_scene(*a, **kw):
        nonlocal seen_scenes
        seen_scenes += 1
        return await orig_scene(*a, **kw)

    bad_run.scene = counted_scene
    bad_result = asyncio.run(produce.produce_play(bad_run))
    assert bad_result == "stopped safely: unverified receipt (missing matching reward transition)"
    assert seen_scenes == 4
    assert not bad_run.taps


def test_supply_drink_transition_handles_wrapped_support_trigger_banner():
    from gk.agent import supply
    from gk.agent.scene import El, View

    st = produce.ProduceState(
        run_id="wrapped-drink-trigger",
        campaign_origin="origin",
        week=5,
        idol="葛城リーリヤ【Agitato】",
        dry_run=False,
        drinks=["烏龍茶"],
        history=[
            {
                "week": 5,
                "ts": 10.0,
                "screen": "drink_pick",
                "recommendation": {
                    "action": "confirm_drink",
                    "pick": "烏龍茶",
                    "resulting_drinks": ["烏龍茶"],
                },
                "planned_tap": {"label": "受け取る"},
            }
        ],
    )
    view = View(
        [
            El("text", (0.0940, 0.0280, 0.1200, 0.0210), "活動支給"),
            El("button", (0.3240, 0.8260, 0.3540, 0.0610), "受け取る", "dim"),
            El("button", (0.0370, 0.3420, 0.6310, 0.0940), "得時、ダンス上昇+4 Pドリンク獲", "secondary"),
        ],
        ts=12.0,
    )
    out = supply.drink_transition(view, st, {"screen": "drink_pick"})
    assert out is not None
    assert out["screen"] == "popup_reward"
    assert out["recommendation"] == {"action": "wait_reward_transition"}


def test_complete_drink_bar_matches_empty_cups_over_bright_background():
    from pathlib import Path
    from gk.agent import pile_scan

    tpl = cv2.imread(
        str(Path(road.__file__).with_name("refs") / "inventory/empty-drink.png"),
        cv2.IMREAD_GRAYSCALE,
    )
    assert tpl is not None
    th, tw = tpl.shape

    zukan_root = DATA / "zukan"
    zukan = json.loads((zukan_root / "zukan.json").read_text())
    aojiru = next(e for e in zukan["kinds"]["drink"] if e["name"] == "初星スペシャル青汁")
    aojiru_img = cv2.imread(str(zukan_root / aojiru["icon"]))
    assert aojiru_img is not None

    frame = np.full((road.H, road.W, 3), 50, dtype=np.uint8)
    # Minimal hamburger menu (x=491, y=900.5, w=26) + hollow bag (x=418.5, y=906) matching pile_scan.inventory_button.
    cv2.rectangle(frame, (478, 889), (503, 891), (245, 245, 245), -1)
    cv2.rectangle(frame, (478, 899), (503, 901), (245, 245, 245), -1)
    cv2.rectangle(frame, (478, 909), (503, 912), (245, 245, 245), -1)
    cv2.rectangle(frame, (405, 896), (431, 915), (245, 245, 245), 2)
    cv2.rectangle(frame, (412, 886), (424, 891), (245, 245, 245), 2)
    assert pile_scan.inventory_button(frame) is not None

    # Slot 0 (x=46, y=900): 初星スペシャル青汁 icon
    sz = road._DRINK_MATCH_SIZE
    icon_r = cv2.resize(aojiru_img, (sz, sz), interpolation=cv2.INTER_AREA)
    frame[900 - sz // 2:900 - sz // 2 + sz, 46 - sz // 2:46 - sz // 2 + sz] = icon_r

    # Slot 1 (x=110, y=900): bright floor background with low-contrast translucent empty cup
    frame[872:928, 82:138] = (212, 218, 224)
    cup_f = tpl.astype(np.float32)
    roi1 = frame[900 - th // 2:900 - th // 2 + th, 110 - tw // 2:110 - tw // 2 + tw].astype(np.float32)
    blended1 = np.clip(roi1 + 0.14 * (cup_f[..., None] - cup_f.mean()), 0, 255).astype(np.uint8)
    frame[900 - th // 2:900 - th // 2 + th, 110 - tw // 2:110 - tw // 2 + tw] = blended1

    # Slot 2 (x=174, y=900): darker floor background with translucent empty cup
    roi2 = frame[900 - th // 2:900 - th // 2 + th, 174 - tw // 2:174 - tw // 2 + tw].astype(np.float32)
    blended2 = np.clip(roi2 + 0.45 * np.maximum(0.0, cup_f[..., None] - 80.0), 0, 255).astype(np.uint8)
    frame[900 - th // 2:900 - th // 2 + th, 174 - tw // 2:174 - tw // 2 + tw] = blended2

    icons = road.read_battle_drinks(frame, zukan_root=zukan_root, held_row=True)
    assert [n for _, n, _ in icons] == ["初星スペシャル青汁"]
    assert road.complete_drink_bar(frame, icons)
    assert not road.complete_drink_bar(frame, [])

    ev_dir = DATA / "produce/evidence/20261214-220213-初-legend-葛城リーリヤ_Agitato_"
    for name in ("hud-019.png", "hud-020.png"):
        path = ev_dir / name
        if path.is_file():
            img = cv2.imread(str(path))
            arch_icons = road.read_battle_drinks(img, zukan_root=zukan_root, held_row=True)
            assert [n for _, n, _ in arch_icons] == ["初星スペシャル青汁"]
            assert road.complete_drink_bar(img, arch_icons)
            assert not road.complete_drink_bar(img, [])


def test_is_drink_header_and_interrupted_drink_confirm_ocr_variants():
    from gk.agent import exam_resume
    from gk.agent.scene import El, View

    for good in ("Pドリンク詳細", "・Pドリンク詳細", "ソPドリンク詳細", "✦Pドリンク詳細"):
        assert road._is_drink_header(good) is True
    assert road._is_drink_header("ソPドリンク使用確認", "Pドリンク使用確認") is True
    for bad in ("手持ちPドリンク詳細", "新Pドリンク詳細", "APドリンク詳細", "2Pドリンク詳細", "Pドリンク詳細確認"):
        assert road._is_drink_header(bad) is False

    drink = "フレッシュビネガー"
    # Synthetic `20261217-235207` ev[1340]: dimmed `Pドリンク使用確認` overlay with `ソPドリンク詳細`
    # and `×キャンセル` secondary button.
    confirm_overlay = View(
        [
            El("button", (0.10, 0.25, 0.65, 0.05), "Pドリンク使用確認", "dim"),
            El("text", (0.12, 0.12, 0.45, 0.04), "ソPドリンク詳細"),
            El("text", (0.28, 0.36, 0.42, 0.03), drink),
            El("text", (0.20, 0.48, 0.60, 0.03), "体力が最大のため効果が発動しません。"),
            El("text", (0.35, 0.54, 0.30, 0.03), "実行しますか？"),
            El("button", (0.12, 0.87, 0.35, 0.06), "×キャンセル", "secondary"),
            El("button", (0.52, 0.87, 0.35, 0.06), "決定", "primary"),
        ],
        ts=20.0,
    )
    assert road._drink_modal_matches(confirm_overlay, drink)
    close_btn = exam_resume.drink_cancel(confirm_overlay, drink)
    assert close_btn is not None and close_btn.text == "×キャンセル"

    # Underlying `Pドリンク詳細` sheet (`×キャンセル` secondary + `使う` primary).
    detail_sheet = View(
        [
            El("button", (0.10, 0.12, 0.60, 0.05), "Pドリンク詳細", "secondary"),
            El("text", (0.28, 0.36, 0.42, 0.03), drink),
            El("button", (0.12, 0.87, 0.35, 0.06), "×キャンセル", "secondary"),
            El("button", (0.52, 0.87, 0.35, 0.06), "使う", "primary"),
        ],
        ts=19.0,
    )
    assert road._drink_modal_matches(detail_sheet, drink)
    detail_close = exam_resume.drink_cancel(detail_sheet, drink)
    assert detail_close is not None and detail_close.text == "×キャンセル"

    # Negative safety checks.
    assert not road._drink_modal_matches(confirm_overlay, WATER)
    assert exam_resume.drink_cancel(confirm_overlay, WATER) is None

    # `"閉じる"` must NOT satisfy cancel lookup.
    close_word_view = View(
        [e if e.text != "×キャンセル" else El("button", e.box, "閉じる", "secondary") for e in detail_sheet.elements],
        ts=21.0,
    )
    assert exam_resume.drink_cancel(close_word_view, drink) is None

    # Dimmed `"×キャンセル"` must NOT be accepted.
    dimmed_cancel_view = View(
        [e if e.text != "×キャンセル" else El("button", e.box, "×キャンセル", "dim") for e in confirm_overlay.elements],
        ts=22.0,
    )
    assert exam_resume.drink_cancel(dimmed_cancel_view, drink) is None

    # Missing `"決定"` / missing `"使う"`.
    no_confirm_view = View([e for e in confirm_overlay.elements if e.text != "決定"], ts=23.0)
    assert exam_resume.drink_cancel(no_confirm_view, drink) is None
    no_use_view = View([e for e in detail_sheet.elements if e.text != "使う"], ts=24.0)
    assert exam_resume.drink_cancel(no_use_view, drink) is None

    # Kanji-prefixed `"新Pドリンク詳細"` must NOT match header checks.
    kanji_header_view = View(
        [e if e.text != "ソPドリンク詳細" else El("text", e.box, "新Pドリンク詳細") for e in confirm_overlay.elements],
        ts=25.0,
    )
    assert not road._drink_modal_matches(kanji_header_view, drink)
    assert exam_resume.drink_cancel(kanji_header_view, drink) is None

    # Verify against archived `20261217-235207-*` segment when present in DATA.
    source = next(DATA.glob("produce/runs/20261217-235207-*.json"), None)
    if source is not None:
        saved = json.loads(source.read_text())
        assert exam_resume.interrupted_drink(DATA, source.stem, saved) == "フレッシュビネガー"


def test_complete_drink_bar_masked_edge_handles_seam_and_stays_fail_closed(monkeypatch):
    """Wave 54B: translucent empty cup over bright garment + dark seam must match,
    while unconsumed drinks and cupless seams remain strictly fail-closed."""
    from pathlib import Path
    from types import SimpleNamespace
    from gk.agent import pile_scan
    from gk.agent.actions import Failed
    from gk.exam import sim

    tpl = cv2.imread(
        str(Path(road.__file__).with_name("refs") / "inventory/empty-drink.png"),
        cv2.IMREAD_GRAYSCALE,
    )
    assert tpl is not None
    th, tw = tpl.shape

    zukan_root = DATA / "zukan"
    zukan = json.loads((zukan_root / "zukan.json").read_text())
    drinks_meta = {e["name"]: e for e in zukan["kinds"]["drink"]}
    vinegar_img = cv2.imread(str(zukan_root / drinks_meta["フレッシュビネガー"]["icon"]))
    macchiato_img = cv2.imread(str(zukan_root / drinks_meta["厳選初星マキアート"]["icon"]))
    assert vinegar_img is not None and macchiato_img is not None

    def make_base_frame():
        frame = np.full((road.H, road.W, 3), 55, dtype=np.uint8)
        cv2.rectangle(frame, (478, 889), (503, 891), (245, 245, 245), -1)
        cv2.rectangle(frame, (478, 899), (503, 901), (245, 245, 245), -1)
        cv2.rectangle(frame, (478, 909), (503, 912), (245, 245, 245), -1)
        cv2.rectangle(frame, (405, 896), (431, 915), (245, 245, 245), 2)
        cv2.rectangle(frame, (412, 886), (424, 891), (245, 245, 245), 2)
        assert pile_scan.inventory_button(frame) is not None
        sz = road._DRINK_MATCH_SIZE
        icon0 = cv2.resize(vinegar_img, (sz, sz), interpolation=cv2.INTER_AREA)
        frame[900 - sz // 2:900 - sz // 2 + sz, 46 - sz // 2:46 - sz // 2 + sz] = icon0
        # Bright hoodie + soft diagonal sleeve seam behind slot 1 (x=110, y=900)
        frame[872:928, 82:138] = (224, 224, 228)
        cv2.line(frame, (86, 874), (134, 926), (175, 177, 184), 4)
        # Slot 2 (x=174, y=900): clean translucent empty cup
        cup_f = tpl.astype(np.float32)
        roi2 = frame[900 - th // 2:900 - th // 2 + th, 174 - tw // 2:174 - tw // 2 + tw].astype(np.float32)
        frame[900 - th // 2:900 - th // 2 + th, 174 - tw // 2:174 - tw // 2 + tw] = np.clip(
            roi2 + 0.45 * np.maximum(0.0, cup_f[..., None] - 80.0), 0, 255
        ).astype(np.uint8)
        return frame

    # Negative 1: bright hoodie + seam with NO empty cup drawn in slot 1 -> fail-closed
    no_cup_frame = make_base_frame()
    icons_no_cup = road.read_battle_drinks(no_cup_frame, zukan_root=zukan_root, held_row=True)
    assert [n for _, n, _ in icons_no_cup] == ["フレッシュビネガー"]
    assert not road.complete_drink_bar(no_cup_frame, icons_no_cup)

    # Positive: low-contrast translucent empty cup over the bright hoodie + diagonal seam
    seam_cup_frame = make_base_frame()
    cup_f = tpl.astype(np.float32)
    roi1 = seam_cup_frame[900 - th // 2:900 - th // 2 + th, 110 - tw // 2:110 - tw // 2 + tw].astype(np.float32)
    seam_cup_frame[900 - th // 2:900 - th // 2 + th, 110 - tw // 2:110 - tw // 2 + tw] = np.clip(
        roi1 + 0.22 * (cup_f[..., None] - cup_f.mean()), 0, 255
    ).astype(np.uint8)
    icons_seam = road.read_battle_drinks(seam_cup_frame, zukan_root=zukan_root, held_row=True)
    assert [n for _, n, _ in icons_seam] == ["フレッシュビネガー"]
    assert road.complete_drink_bar(seam_cup_frame, icons_seam)
    # Fail-closed: omitting the filled drink in slot 0 must NOT pass
    assert not road.complete_drink_bar(seam_cup_frame, [])

    # Negative 2: unconsumed 2nd drink in slot 1 -> complete_drink_bar must reject 1-drink list
    unconsumed_frame = make_base_frame()
    sz = road._DRINK_MATCH_SIZE
    icon1 = cv2.resize(macchiato_img, (sz, sz), interpolation=cv2.INTER_AREA)
    unconsumed_frame[900 - sz // 2:900 - sz // 2 + sz, 110 - sz // 2:110 - sz // 2 + sz] = icon1
    icons_both = road.read_battle_drinks(unconsumed_frame, zukan_root=zukan_root, held_row=True)
    assert [n for _, n, _ in icons_both] == ["フレッシュビネガー", "厳選初星マキアート"]
    assert road.complete_drink_bar(unconsumed_frame, icons_both)
    assert not road.complete_drink_bar(unconsumed_frame, icons_both[:1])

    # End-to-end reconcile_drink on synthetic consumed vs unconsumed frames
    deck = ["完全無欠", "至高のエンタメ+", "パンプアップ+"]
    cards_db = sim.load_cards()
    before = road.Mirror(deck, [1.0] * 8, 45, cards_db, drinks=["フレッシュビネガー", "厳選初星マキアート"])
    trial = road.Mirror(deck, [1.0] * 8, 45, cards_db, drinks=["フレッシュビネガー", "厳選初星マキアート"])
    trial.play_drink(1)
    hud = {"turns_left": 8, "skip": True, "select": False}
    fake_run = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=DATA)))

    async def fake_nap(_r, _dt):
        return None

    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "read_hud", lambda _r, _names: asyncio.sleep(0, result={**hud, "frame": seam_cup_frame}))
    asyncio.run(road.reconcile_drink(fake_run, before, trial, deck, hud, "厳選初星マキアート"))

    monkeypatch.setattr(road, "read_hud", lambda _r, _names: asyncio.sleep(0, result={**hud, "frame": unconsumed_frame}))
    with pytest.raises(Failed, match="unresolved inventory after 使う"):
        asyncio.run(road.reconcile_drink(fake_run, before, trial, deck, hud, "厳選初星マキアート"))

    # Archived Run #14 W14 (20261226-092325) frames when present in DATA
    ev_dir = DATA / "produce/evidence/20261226-092325-初-legend-葛城リーリヤ_Agitato_"
    if (ev_dir / "hud-006.png").is_file():
        for post_name in ("hud-006.png", "hud-007.png", "hud-008.png"):
            img = cv2.imread(str(ev_dir / post_name))
            arch_icons = road.read_battle_drinks(img, zukan_root=zukan_root, held_row=True)
            assert [n for _, n, _ in arch_icons] == ["フレッシュビネガー"]
            assert road.complete_drink_bar(img, arch_icons)
            assert not road.complete_drink_bar(img, [])
            monkeypatch.setattr(road, "read_hud", lambda _r, _names, f=img: asyncio.sleep(0, result={**hud, "frame": f}))
            asyncio.run(road.reconcile_drink(fake_run, before, trial, deck, hud, "厳選初星マキアート"))
        # Pre-use frame hud-005.png still has both drinks -> must fail closed if claiming consumption
        pre_img = cv2.imread(str(ev_dir / "hud-005.png"))
        pre_icons = road.read_battle_drinks(pre_img, zukan_root=zukan_root, held_row=True)
        assert [n for _, n, _ in pre_icons] == ["フレッシュビネガー", "厳選初星マキアート"]
        assert road.complete_drink_bar(pre_img, pre_icons)
        assert not road.complete_drink_bar(pre_img, pre_icons[:1])
        monkeypatch.setattr(road, "read_hud", lambda _r, _names: asyncio.sleep(0, result={**hud, "frame": pre_img}))
        with pytest.raises(Failed, match="unresolved inventory after 使う"):
            asyncio.run(road.reconcile_drink(fake_run, before, trial, deck, hud, "厳選初星マキアート"))
        # Also verify hud-001.png (2 drinks + bright-background empty cup in slot 2)
        hud1 = cv2.imread(str(ev_dir / "hud-001.png"))
        hud1_icons = road.read_battle_drinks(hud1, zukan_root=zukan_root, held_row=True)
        assert [n for _, n, _ in hud1_icons] == ["フレッシュビネガー", "厳選初星マキアート"]
        assert road.complete_drink_bar(hud1, hud1_icons)


@pytest.mark.parametrize("criteria_text,stamina_text", [
    ("審査基準", "27/33"),
    ("審查基準", "27/33"),
    ("審查基准", "27/33"),
    ("審査基准", "27/33"),
    ("審查基準", "27133"),
    ("審查基准", "27133"),
])
def test_wave73x_recover_visible_drinks_hud_ocr_jitter(
    tmp_path, monkeypatch, criteria_text, stamina_text
):
    """Wave 73X: _recover_visible_drinks must fold Simplified 基准 and parse slash-dropped stamina."""
    from gk.agent.scene import El, View

    frame = np.zeros((960, 540, 3), dtype=np.uint8)
    called = {"frame": 0}

    async def fake_frame():
        called["frame"] += 1
        return frame

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        frame=fake_frame,
    )
    v = View(
        [
            El("text", (0.781, 0.025, 0.124, 0.024), criteria_text),
            El("text", (0.443, 0.036, 0.159, 0.034), stamina_text),
        ],
        ts=1.0,
    )
    st = produce.ProduceState(
        run_id="wave73x-unit",
        drinks=["フレッシュビネガー", "ミックススムージー"],
    )
    monkeypatch.setattr(
        road,
        "read_battle_drinks",
        lambda *_a, **_kw: [
            (0, "フレッシュビネガー", (40, 900)),
            (1, "フレッシュビネガー", (110, 900)),
        ],
    )
    asyncio.run(produce._recover_visible_drinks(r, st, v))
    assert called["frame"] == 1
    assert st.drinks == ["フレッシュビネガー", "フレッシュビネガー"]


@pytest.mark.parametrize("case,elements", [
    ("missing_criteria", [("text", (0.443, 0.036, 0.159, 0.034), "27/33")]),
    ("missing_stamina", [("text", (0.781, 0.025, 0.124, 0.024), "審査基準")]),
    (
        "non_hud_digits",
        [
            ("text", (0.781, 0.025, 0.124, 0.024), "審查基准"),
            ("text", (0.443, 0.500, 0.159, 0.034), "27133"),
        ],
    ),
    (
        "dialog_active",
        [
            ("dialog", (0.10, 0.25, 0.80, 0.50), ""),
            ("text", (0.781, 0.025, 0.124, 0.024), "審査基準"),
            ("text", (0.443, 0.036, 0.159, 0.034), "27/33"),
        ],
    ),
])
def test_wave73x_recover_visible_drinks_fail_closed(tmp_path, monkeypatch, case, elements):
    """Wave 73X negative guards: missing criteria, missing/off-HUD stamina, or dialog must stay fail-closed."""
    from gk.agent.scene import El, View

    called = {"frame": 0}

    async def fake_frame():
        called["frame"] += 1
        return np.zeros((960, 540, 3), dtype=np.uint8)

    r = SimpleNamespace(
        service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
        frame=fake_frame,
    )
    v = View([El(kind, box, text) for kind, box, text in elements], ts=1.0)
    st = produce.ProduceState(
        run_id=f"wave73x-neg-{case}",
        drinks=["フレッシュビネガー", "ミックススムージー"],
    )
    monkeypatch.setattr(
        road,
        "read_battle_drinks",
        lambda *_a, **_kw: [(0, "初星水", (40, 900)), (1, "初星水", (110, 900))],
    )
    asyncio.run(produce._recover_visible_drinks(r, st, v))
    assert called["frame"] == 0
    assert st.drinks == ["フレッシュビネガー", "ミックススムージー"]


def test_wave73x_archived_w16_jitter_sequence_recovers_consistently(tmp_path):
    """Wave 73X saved-frame replay: all 5 W16 incident frames recover identical drinks and allow guard."""
    ev_dir = DATA / "produce/evidence/20261231-012544-初-legend-姫崎莉波_L_U_V_"
    events_path = ev_dir / "events.jsonl"
    if not (events_path.is_file() and (DATA / "zukan/zukan.json").is_file()):
        pytest.skip("requires archived Wave 73X evidence and zukan catalogue")
    from gk.agent.produce_guard import ProduceGuard

    target_seqs = (5453, 5455, 5457, 5459, 5461)
    captured = {}
    with events_path.open() as fh:
        for line in fh:
            ev = json.loads(line)
            if ev.get("seq") in target_seqs:
                captured[ev["seq"]] = ev
    assert set(captured) == set(target_seqs)

    # Isolate zukan lookup via tmp_path symlink so tests never mutate live DATA.
    (tmp_path / "zukan").symlink_to(DATA / "zukan")
    guard = ProduceGuard()
    for seq in target_seqs:
        ev = captured[seq]
        frame = cv2.imread(str(ev_dir / ev["image"]["file"]))
        assert frame is not None
        v = produce._as_view(ev["scene"])
        st = produce.ProduceState(
            run_id=f"wave73x-replay-{seq}",
            drinks=["フレッシュビネガー", "ミックススムージー"],
        )
        r = SimpleNamespace(
            service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path)),
            frame=lambda f=frame: asyncio.sleep(0, result=f),
        )
        asyncio.run(produce._recover_visible_drinks(r, st, v))
        assert st.drinks == ["フレッシュビネガー", "フレッシュビネガー"], f"seq {seq} drifted"
        ws = produce.parse_week_status(v)
        vi_opt = next(o for o in ws.options if o.kind == "lesson" and o.stat == "vi")
        assert guard.check_tap(v, vi_opt.label, "mean final evaluation")["decision"] == "allow"
