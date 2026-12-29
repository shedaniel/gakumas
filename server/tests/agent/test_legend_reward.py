"""Linked ranking, Legend receipt and confirmed lesson regression."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from gk.agent import campaign_state, legend_reward, produce
from gk.agent.scene import El, View
from gk.config import CONFIG

IDOL = "葛城リーリヤ【Agitato】"


def test_linked_archives_restore_exactly_one_legend_card(tmp_path):
    path = next((CONFIG.data/"produce/runs").glob("20261212-160414-*Agitato*.json"), None)
    if path is None:
        pytest.skip("requires linked midterm and W12 archives")
    latest = json.loads(path.read_text())
    target = produce.ProduceState("test", idol=IDOL, dry_run=False)
    for source in [*latest["campaign_sources"], latest["run_id"]]:
        (produce.runs_dir(tmp_path)/(source+".json")).symlink_to((path.parent/(source+".json")).resolve())
    assert produce._resume_stopped_lesson(tmp_path, target, latest["run_id"])
    assert target.week == 12 and target.resume_lesson["sp"] and target.resume_lesson["stat"] == "vi"
    assert target.midterm_result == {"midterm_rank": 1, "midterm_score": 36833}
    assert len(target.deck) == 21 and target.deck.count("天下無双") == 1
    assert target.deck[-4:] == ["国民的アイドル+", "シュプレヒコール+", "至高のエンタメ+", "天下無双"]
    assert target.challenge_triggers["cards_acquired"] == 13 and not target.drinks
    assert target.items.count("はつぼしメダル（橙）") == 1
    rare = {c["name"]: c["rarity"] for c in json.loads((CONFIG.data/"master/cards.json").read_text())}
    assert sum(rare[n] != "N" for n in target.deck) == 15
    target.add_card("天下無双")
    assert len(target.deck) == 21 and target.challenge_triggers["cards_acquired"] == 13
    produce.save_run(tmp_path, target)
    fresh = produce.ProduceState("next", idol=IDOL)
    campaign_state.restore(tmp_path, fresh, expected_id="test")
    assert fresh.deck == target.deck and fresh.challenge_triggers == target.challenge_triggers
    for field, value in [("stat", "da"), ("label", "other")]:
        wrong = deepcopy(latest)
        wrong["history"][-3]["recommendation"]["action"][field] = value
        assert not produce._confirmed_lesson(produce.ProduceState.from_dict(wrong))


def test_legend_matches_preview_and_modal_not_background(monkeypatch):
    s = produce.ProduceState("test", idol=IDOL, week=10, dry_run=False)
    assert s.to_state_cfg()["exam_kind"] == "midterm"
    s.midterm_result = {"midterm_score": 36833, "midterm_rank": 1}
    def rank(cfg, opts, **kwargs):
        assert cfg["exam_kind"] == "final" and cfg["week"] == 10
        assert not kwargs["allow_skip"]
        return [produce.produce_pick.PickEval(name, 400-i, 100-i, .8, 3) for i, name in enumerate(opts)]
    monkeypatch.setattr(produce.produce_pick, "rank_card_picks", rank)
    names = ["天下無双", "舞台の支配者", "最高傑作", "王者の風格", "完全無欠"]
    header = El("button", (.01, .02, .3, .04), "SELECT 獲得", "secondary")
    preview = El("text", (.25, .15, .4, .04), "選択されていません")
    confirm = El("button", (.4, .86, .26, .06), "獲得", "dim")
    tiles = [El("tile", (.05 + .22*(i%4), .36 + .15*(i//4), .18, .12), n, tile_class="card")
             for i,n in enumerate(names)]
    grid = View([header, preview, confirm, *tiles], 1)
    first = produce.scout_scene(grid, s)
    assert first["planned_tap"]["point"] == list(tiles[0].centre)
    bad = deepcopy(grid)
    bad.all("tile")[0].text = "不明"
    assert not produce.scout_scene(bad, s)["planned_tap"]
    s.history.append(first)
    preview.text = names[1]
    confirm.state = "primary"
    assert not produce.scout_scene(grid, s)["planned_tap"]
    preview.text = names[0]
    second = produce.scout_scene(grid, s)
    assert second["planned_tap"]["point"] == list(confirm.centre)
    s.history.append(second)
    modal = View([El("dialog", (.04,.13,.9,.74), legend_reward.MODAL),
                  El("button", (.5,.83,.4,.06), "決定", "primary"), El("text", (.3,.37,.2,.03), names[0]),
                  El("button", (.05,.83,.3,.06), "キャンセル", "secondary")], 3)
    assert produce.scout_scene(modal, s)["recommendation"]["action"] == "receive_legend"
    modal.all("text")[0].text = names[2]
    assert not produce.scout_scene(modal, s)["planned_tap"]
    assert names[0] not in s.deck


def test_confirmed_repeatable_banner_counts_once_and_separate_picks_still_count():
    s = produce.ProduceState("test", idol=IDOL, week=15, dry_run=False)
    card = "始まりの合図+"
    for count in (1, 2):
        before = list(s.deck)
        s.add_card(card)
        event = {"screen": "card_pick", "week": 15, "offer_deck": before,
                 "recommendation": {"action": "confirm_card", "pick": card},
                 "planned_tap": {"label": "受け取る"}}
        s.history.append(event)
        assert legend_reward.is_receipt(s, card) and not legend_reward.is_receipt(s, "始まりの合図")
        s.history.append({"week": 15, "screen": "popup_reward",
                          "recommendation": {"acquired_card": card, "receipt_only": True}})
        assert legend_reward.is_receipt(s, card) and s.deck.count(card) == count
        s.history.append({"screen": "week_schedule", "week": 15})
        assert not legend_reward.is_receipt(s, card)


def test_w16_complete_opening_proves_one_duplicate_only(tmp_path):
    receipt = next((CONFIG.data/"produce/runs").glob("20261212-165708-*Agitato*.json"), None)
    trace = next((CONFIG.data/"road/traces").glob("*1797094067.config.json"), None)
    if not receipt or not trace:
        pytest.skip("requires W15 receipt and W16 opening")
    snapshot = json.loads(receipt.read_text())
    for source in [*snapshot["campaign_sources"], snapshot["run_id"]]:
        (produce.runs_dir(tmp_path)/(source+".json")).symlink_to((receipt.parent/(source+".json")).resolve())
    folder = tmp_path/"road/traces"
    folder.mkdir(parents=True)
    opening = json.loads(trace.read_text())
    for complete, count in [(False, 26), (True, 25)]:
        opening["deck_read"]["complete"] = complete
        (folder/trace.name).write_text(json.dumps(opening))
        restored = produce.ProduceState("isolated", idol=IDOL, dry_run=True)
        campaign_state.restore(tmp_path, restored, expected_id=receipt.stem)
        assert len(restored.deck) == count and restored.deck.count("始まりの合図+") == count-24
        assert restored.deck.count("楽観的+") == 2
        assert restored.challenge_triggers["cards_acquired"] == count-8
        assert restored.challenge_triggers["every3"] == 5
    restored.add_card("始まりの合図+")
    assert restored.deck.count("始まりの合図+") == 2
    restored.dry_run = False
    produce.save_run(tmp_path, restored)
    another = produce.ProduceState("next", idol=IDOL, dry_run=True)
    campaign_state.restore(tmp_path, another, expected_id=restored.run_id)
    assert another.deck == restored.deck


def test_archived_upgrade_badges_before_ranking_and_after_receipt(monkeypatch):
    root = CONFIG.data/"produce/reviews/20261212-101537-offers"
    files = [root / (stamp+".json") for stamp in ["1797071226529", "1797073494213", "1797073498551"]]
    if not all(p.is_file() for p in files):
        pytest.skip("requires captured allowance and lesson offers")
    def capture(path):
        raw = json.loads(path.read_text())
        return View.parse(raw.get("payload", raw))
    s = produce.ProduceState("test", idol=IDOL, week=4, dry_run=False)
    def rank(state, cp, names, deals, view):
        assert names == ["気合十分！+", "演出計画", "静かな意志+"]
        return [produce.produce_pick.PickEval(names[-1], 100., 10., .6, 1.)], None
    monkeypatch.setattr(produce, "_card_offer_decision", rank)
    chosen = produce.scout_scene(capture(files[0]), s)
    assert chosen["recommendation"]["pick"] == "静かな意志+"
    before = list(s.deck)
    selected = produce.scout_scene(capture(files[1]), s)
    assert selected["recommendation"]["pick"] == "大声援+"
    s.add_card("大声援+")
    s.history.append(dict(selected, week=4, offer_deck=before))
    earned = produce.scout_scene(capture(files[2]), s)
    assert earned["recommendation"]["receipt_only"] and s.deck.count("大声援+") == 1


def test_terminal_rechecks_legend_names_independently_of_detector_order(monkeypatch):
    from gk.agent import terminal
    path = CONFIG.data/"produce/reviews/20261213-130306-legend.json"
    run = next((CONFIG.data/"produce/runs").glob("20261213-130306-*Agitato*.json"), None)
    if not run or not path.is_file():
        pytest.skip("requires the private midterm offer")
    state = produce.ProduceState.from_dict(json.loads(run.read_text()))
    view = produce._as_view(json.loads(path.read_text())["payload"])
    requests = []

    def rewards(state, names, deals, kind, skip):
        requests.append(names)
        return [produce.produce_pick.PickEval(n, 400-i, 100-i, .8, 3) for i, n in enumerate(names)], {}

    monkeypatch.setattr(terminal, "rewards", rewards)
    first = produce.scout_scene(view, deepcopy(state))
    view.elements.reverse()
    second = produce.scout_scene(view, deepcopy(state))
    assert first["planned_tap"] == second["planned_tap"] and first["planned_tap"]
    assert len(requests) == 2 and len(requests[0]) == 5 and requests[0] == requests[1]


@pytest.mark.parametrize("segment", ["133205", "134618"])
def test_legend_banner_without_tile_title_is_receipt_only(segment):
    source = next(CONFIG.data.glob("produce/runs/20261213-133205-*.json"), None)
    if not source:
        pytest.skip("private post-Legend receipt absent")
    state = produce.ProduceState.from_dict(json.loads(source.read_text()))
    with (next(CONFIG.data.glob(f"produce/evidence/20261213-{segment}-*"))/"events.jsonl").open() as log:
        for row in map(json.loads, log):
            if row["event"] == "scene":
                view = produce._as_view(row["scene"])
    state.prior_history, state.history = state.history, []
    first = produce.scout_scene(view, state)
    assert first["recommendation"]["receipt_only"] and first["planned_tap"]["label"] == "最高傑作"
    assert state.deck.count("最高傑作") == 1
    state.history.append(first)
    assert not legend_reward.reveal(view, state, {})


@pytest.mark.parametrize("segment", ["134757","135807"])
def test_post_midterm_comparison_recovers_missing_stat_columns(segment):
    import asyncio
    import cv2
    from types import SimpleNamespace
    from gk.agent import growth
    from gk.agent.reader import Reader

    path = next(CONFIG.data.glob(f"produce/runs/20261213-{segment}-*.json"), None)
    if not path:
        pytest.skip("private W11 schedule absent")
    state = produce.ProduceState.from_dict(json.loads(path.read_text()))
    folder = CONFIG.data / "produce/evidence" / path.stem
    with (folder / "events.jsonl").open() as log:
        scenes = [row for row in map(json.loads, log) if row["event"] == "scene"]
    run = SimpleNamespace(service=SimpleNamespace(reader=Reader()))
    for row in scenes[-2:]:
        frame = cv2.imread(str(folder / row["image"]["file"]))
        run.frame = lambda: asyncio.sleep(0, result=frame)
        view = produce._as_view(row["scene"])
        stats = produce.parse_week_status(view).stats
        stats.update(asyncio.run(growth.missing_map_stats(run, view, state)))
        assert stats == {"vo": 440, "da": 450, "vi": 1404}


def test_supply_card_repeated_title_and_support_bonus(monkeypatch):
    from gk.agent import terminal
    source = next(CONFIG.data.glob("produce/runs/20261213-144110-*.json"), None)
    if not source:
        pytest.skip("private supply card receipt absent")
    state = produce.ProduceState.from_dict(json.loads(source.read_text()))
    state.history.pop()
    with (CONFIG.data/"produce/evidence"/source.stem/"events.jsonl").open() as log:
        scenes = [r for r in map(json.loads, log) if r["event"] == "scene"]
    monkeypatch.setattr(terminal, "evaluate", lambda *args: pytest.fail("ranked a receipt"))
    for row in scenes[-4:-2]:
        receipt = produce.scout_scene(row["scene"], state)
        assert receipt["recommendation"]["receipt_only"]
        assert receipt["planned_tap"]["label"] == "大声援+"
        assert state.deck.count("大声援+") == 1
    bonus = produce.scout_scene(scenes[-2]["scene"], state)
    assert not bonus["planned_tap"]
    assert bonus["recommendation"]["action"] == "wait_reward_transition"
    assert produce.inspect_produce_screen(produce._as_view(scenes[-1]["scene"])).kind == "week_schedule"


def test_lesson_confirmation_between_select_and_fade():
    source = next(CONFIG.data.glob("produce/runs/20261213-150522-*.json"), None)
    if not source:
        pytest.skip("private W12 lesson absent")
    state = produce.ProduceState.from_dict(json.loads(source.read_text()))
    _, action = produce._confirmed_lesson(state)
    assert action["stat"] == "vi" and action["sp"]
    state.history[2]["planned_tap"]["label"] = "決定"
    assert produce._confirmed_lesson(state) is None


def test_unnamed_reveal_tile_over_dim_confirm_is_receipt_only(monkeypatch):
    from gk.agent import terminal

    def base_chrome():
        return [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "Da.レッスン", "secondary"),
            El("button", (0.7352, 0.0187, 0.2222, 0.0917), "300 審査基準", "secondary"),
            El("button", (0.7463, 0.3271, 0.1778, 0.0292), "獲得ガイド", "dim"),
            El("button", (0.1093, 0.8156, 0.1389, 0.0250), "あと1回", "dim"),
            El("button", (0.3241, 0.8260, 0.3537, 0.0615), "受け取る", "dim"),
            El("button", (0.7204, 0.9177, 0.1111, 0.0625), "+'", "dim"),
            El("text", (0.4556, 0.0406, 0.1426, 0.0281), "45/45"),
            El("text", (0.5148, 0.0740, 0.0963, 0.0271), "110"),
            El("text", (0.1444, 0.7135, 0.2556, 0.0240), "パラメータ+9"),
            El("text", (0.2444, 0.7406, 0.1981, 0.0281), "好調4ターン"),
            El("text", (0.7870, 0.8146, 0.1296, 0.0260), "あと3回"),
            El("text", (0.0889, 0.8448, 0.1926, 0.0240), "カード除去"),
            El("text", (0.8019, 0.8458, 0.0944, 0.0229), "再抽選"),
        ]

    seq39_syn = View(
        [
            *base_chrome(),
            El("tile", (0.3667, 0.4375, 0.2704, 0.1708), "", tile_class="card"),
            El("text", (0.4315, 0.6083, 0.1389, 0.0219), "アドリブ+"),
            El("button", (0.1056, 0.6604, 0.7907, 0.0448), "団アドリブ+", "primary"),
        ],
        ts=100.0,
    )
    seq42_syn = View(
        [
            *base_chrome(),
            El("tile", (0.3407, 0.4177, 0.3204, 0.2052), "", tile_class="card"),
            El("text", (0.4204, 0.6219, 0.1648, 0.0281), "アドリブ+"),
            El("text", (0.4019, 0.6677, 0.2130, 0.0281), "田アドリブ+"),
        ],
        ts=128.0,
    )
    positives = [seq39_syn, seq42_syn]
    ev_path = CONFIG.data / "produce/evidence/20261214-210228-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") in (39, 42):
                positives.append(produce._as_view(row["scene"]))

    def make_state(*, terminal_version: int) -> produce.ProduceState:
        return produce.ProduceState(
            "unnamed-reveal-test",
            week=4,
            idol=IDOL,
            dry_run=False,
            terminal_version=terminal_version,
            deck=["楽観的+", "アドリブ+"],
            prior_history=[
                {
                    "week": 4,
                    "screen": "card_pick",
                    "offer_deck": ["楽観的+"],
                    "recommendation": {"action": "confirm_card", "pick": "アドリブ+"},
                    "planned_tap": {"label": "受け取る"},
                }
            ],
        )

    monkeypatch.setattr(terminal, "evaluate", lambda *a, **kw: pytest.fail("ranked an earned-card receipt"))
    for view in positives:
        st = make_state(terminal_version=1)
        out = produce.scout_scene(view, st)
        assert out["screen"] == "popup_reward"
        assert out["recommendation"]["action"] == "dismiss_popup"
        assert out["recommendation"]["receipt_only"] is True
        assert out["recommendation"]["acquired_card"] == "アドリブ+"
        assert out["planned_tap"]["label"] == "アドリブ+"
        assert st.deck.count("アドリブ+") == 1

    monkeypatch.setattr(
        produce,
        "_card_offer_decision",
        lambda state, cp, names, deals, view: ([produce.produce_pick.PickEval(names[0], 100.0, 10.0, 0.6, 1.0)], None),
    )
    with_prompt = View(
        [*seq39_syn.elements, El("text", (0.20, 0.30, 0.60, 0.03), "受け取るスキルカードを選んでください。")],
        ts=130.0,
    )
    with_other_card = View(
        [*seq39_syn.elements, El("text", (0.6056, 0.6417, 0.1778, 0.0300), "仕切り直し")],
        ts=131.0,
    )
    with_narrow_tile = View(
        [
            *[e for e in seq39_syn.elements if e.kind != "tile"],
            El("tile", (0.4111, 0.6417, 0.1778, 0.1000), "", tile_class="card"),
        ],
        ts=132.0,
    )
    for neg_view in (with_prompt, with_other_card, with_narrow_tile):
        out = produce.scout_scene(neg_view, make_state(terminal_version=0))
        assert out["screen"] == "card_pick"
        assert not out["recommendation"].get("receipt_only")


def test_wrapped_support_trigger_banner_waits_for_reward_transition(monkeypatch):
    from gk.agent import terminal

    def base_chrome():
        return [
            El("button", (0.0444, 0.0187, 0.2222, 0.0917), "Da.レッスン", "secondary"),
            El("button", (0.7352, 0.0187, 0.2222, 0.0917), "300 審査基準", "secondary"),
            El("button", (0.1093, 0.8156, 0.1389, 0.0250), "あと1回", "dim"),
            El("button", (0.3241, 0.8260, 0.3537, 0.0615), "受け取る", "dim"),
            El("text", (0.4556, 0.0406, 0.1426, 0.0260), "45/45"),
            El("text", (0.5148, 0.0740, 0.0944, 0.0271), "110"),
            El("text", (0.7889, 0.8146, 0.1259, 0.0260), "あと3回"),
            El("text", (0.1204, 0.8458, 0.1574, 0.0219), "カード除去"),
            El("text", (0.8037, 0.8458, 0.0926, 0.0229), "再抽選"),
            El("tile", (0.2185, 0.6417, 0.1796, 0.1000), "アドリブ", tile_class="card"),
            El("tile", (0.4130, 0.6417, 0.1796, 0.1000), "仕切り直し", tile_class="card"),
            El("tile", (0.6056, 0.6417, 0.1778, 0.1000), "楽観的", tile_class="card"),
        ]

    seq14_syn = View(
        [
            *base_chrome(),
            El("button", (0.0370, 0.3417, 0.6315, 0.0938), "得時、ビジュアル上昇+2 アクティブスキルカード獲", "secondary"),
            El("button", (0.0370, 0.4448, 0.6315, 0.0927), "得時、ダンス上昇+2 アクティブスキルカード獲", "secondary"),
        ],
        ts=200.0,
    )
    non_stat_syn = View(
        [
            *base_chrome(),
            El("button", (0.0370, 0.3417, 0.6315, 0.0938), "得時、体力回復2 スキルカード獲", "secondary"),
        ],
        ts=201.0,
    )
    positives = [seq14_syn, non_stat_syn]
    ev_path = CONFIG.data / "produce/evidence/20261214-211251-初-legend-葛城リーリヤ_Agitato_/events.jsonl"
    if ev_path.is_file():
        for raw in ev_path.read_text().splitlines():
            row = json.loads(raw)
            if row.get("event") == "scene" and row.get("seq") == 14:
                positives.append(produce._as_view(row["scene"]))

    monkeypatch.setattr(terminal, "evaluate", lambda *a, **kw: pytest.fail("ranked fading offers behind support trigger banner"))
    for view in positives:
        st = produce.ProduceState("wrapped-trigger-test", week=4, idol=IDOL, dry_run=False, terminal_version=1)
        out = produce.scout_scene(view, st)
        assert out["screen"] == "popup_reward"
        assert out["recommendation"] == {"action": "wait_reward_transition"}
        assert out["planned_tap"] is None

    monkeypatch.setattr(
        produce,
        "_card_offer_decision",
        lambda state, cp, names, deals, view: ([produce.produce_pick.PickEval(names[0], 100.0, 10.0, 0.6, 1.0)], None),
    )
    normal_header_view = View(
        [
            *base_chrome(),
            El("text", (0.3500, 0.2500, 0.3000, 0.0300), "スキルカード獲得"),
        ],
        ts=205.0,
    )
    st_neg = produce.ProduceState("normal-header-test", week=4, idol=IDOL, dry_run=False, terminal_version=0)
    neg_out = produce.scout_scene(normal_header_view, st_neg)
    assert neg_out["screen"] == "card_pick"
    assert neg_out["recommendation"]["action"] == "select_card"


def test_resume_stopped_lesson_follows_pre_lesson_pitem_popup_across_segments(tmp_path):
    import time

    now = time.time()
    pos_dir = tmp_path / "pos"
    seg1 = produce.ProduceState(
        "20261214-215538-seg1",
        campaign_origin="20261214-215538-seg1",
        idol=IDOL,
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=7,
        dry_run=False,
        status="stopped",
        started_at=now - 30.0,
        updated_at=now - 10.0,
        history=[
            {
                "week": 7,
                "ts": now - 25.0,
                "screen": "week_schedule",
                "recommendation": {"action": {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン"}},
                "planned_tap": {"label": "Da.レッスン"},
            },
            {
                "week": 7,
                "ts": now - 23.0,
                "screen": "week_schedule",
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "SELECT"},
            },
            {"week": 7, "ts": now - 21.0, "screen": "week_schedule", "planned_tap": None},
            {"week": 7, "ts": now - 19.0, "screen": "unknown", "planned_tap": None},
            {
                "week": 7,
                "ts": now - 12.0,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "とうちょーのきろく"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(pos_dir, seg1)

    seg2 = produce.ProduceState(
        "20261214-220213-seg2",
        campaign_origin="20261214-215538-seg1",
        campaign_parent="20261214-215538-seg1",
        campaign_sources=["20261214-215538-seg1"],
        idol=IDOL,
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=7,
        dry_run=False,
        status="failed",
        started_at=now - 8.0,
        updated_at=now - 2.0,
        last_battle_spec={"kind": "lesson", "week": 7, "turn_type": "da", "lesson_limit_up": 90, "sp": False},
        history=[
            {
                "week": 7,
                "ts": now - 7.0,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "とうちょーのきろく"},
                "planned_tap": {"label": "äとうちょーのきろく"},
            },
            {"week": 7, "ts": now - 5.0, "screen": "unknown", "planned_tap": None},
            {
                "week": 7,
                "ts": now - 3.0,
                "screen": "lesson_or_exam",
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(pos_dir, seg2)

    target = produce.ProduceState("resume-target", idol=IDOL, scenario="初", difficulty="legend", plan="センス", dry_run=False)
    assert produce._resume_stopped_lesson(pos_dir, target, seg2.run_id)
    assert target.resume_lesson is not None
    assert target.resume_lesson["stat"] == "da"
    assert target.resume_lesson["lesson_limit_up"] == 90
    assert len(target.resume_lesson["trace_windows"]) == 2

    neg_dir = tmp_path / "neg"
    produce.save_run(neg_dir, seg1)
    seg_bad = produce.ProduceState.from_dict({
        **seg2.to_dict(),
        "run_id": "20261214-220213-bad",
        "history": [
            seg2.history[0],
            {"week": 7, "ts": now - 4.0, "screen": "card_pick", "planned_tap": {"label": "受け取る"}},
            seg2.history[2],
        ],
    })
    produce.save_run(neg_dir, seg_bad)
    target_bad = produce.ProduceState("resume-bad", idol=IDOL, scenario="初", difficulty="legend", plan="センス", dry_run=False)
    assert not produce._resume_stopped_lesson(neg_dir, target_bad, seg_bad.run_id)


def test_resume_stopped_lesson_follows_three_segment_chain_with_missing_turn_type(tmp_path):
    import time

    now = time.time()
    pos_dir = tmp_path / "pos"
    seg1 = produce.ProduceState(
        "20261214-215538-seg1",
        campaign_origin="20261214-215538-seg1",
        idol=IDOL,
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=7,
        dry_run=False,
        status="stopped",
        started_at=now - 40.0,
        updated_at=now - 20.0,
        history=[
            {
                "week": 7,
                "ts": now - 35.0,
                "screen": "week_schedule",
                "recommendation": {"action": {"kind": "lesson", "stat": "da", "sp": False, "label": "Da.レッスン"}},
                "planned_tap": {"label": "Da.レッスン"},
            },
            {
                "week": 7,
                "ts": now - 33.0,
                "screen": "week_schedule",
                "recommendation": {"kind": "confirm_selected"},
                "planned_tap": {"label": "SELECT"},
            },
            {"week": 7, "ts": now - 30.0, "screen": "week_schedule", "planned_tap": None},
            {
                "week": 7,
                "ts": now - 25.0,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "とうちょーのきろく"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(pos_dir, seg1)

    seg2 = produce.ProduceState(
        "20261214-220213-seg2",
        campaign_origin="20261214-215538-seg1",
        campaign_parent="20261214-215538-seg1",
        campaign_sources=["20261214-215538-seg1"],
        idol=IDOL,
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=7,
        dry_run=False,
        status="failed",
        started_at=now - 18.0,
        updated_at=now - 10.0,
        last_battle_spec={"kind": "lesson", "week": 7, "lesson_limit_up": 90, "sp": False},
        history=[
            {
                "week": 7,
                "ts": now - 17.0,
                "screen": "popup_reward",
                "recommendation": {"action": "dismiss_popup", "cues": ["pitem_popup"], "item": "とうちょーのきろく"},
                "planned_tap": {"label": "äとうちょーのきろく"},
            },
            {"week": 7, "ts": now - 15.0, "screen": "unknown", "planned_tap": None},
            {
                "week": 7,
                "ts": now - 12.0,
                "screen": "lesson_or_exam",
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
            },
        ],
    )
    produce.save_run(pos_dir, seg2)

    seg3 = produce.ProduceState(
        "20261214-221638-seg3",
        campaign_origin="20261214-215538-seg1",
        campaign_parent="20261214-220213-seg2",
        campaign_sources=["20261214-215538-seg1", "20261214-220213-seg2"],
        idol=IDOL,
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=7,
        dry_run=False,
        status="failed",
        started_at=now - 8.0,
        updated_at=now - 2.0,
        last_battle_spec={"kind": "lesson", "week": 7, "turn_type": "da", "lesson_limit_up": 90, "sp": True},
        history=[
            {
                "week": 7,
                "ts": now - 5.0,
                "screen": "lesson_or_exam",
                "recommendation": {"action": "handoff_battle"},
                "planned_tap": None,
                "resume_lesson": "20261214-220213-seg2",
            },
        ],
    )
    produce.save_run(pos_dir, seg3)

    target = produce.ProduceState("resume-target-3hop", idol=IDOL, scenario="初", difficulty="legend", plan="センス", dry_run=False)
    assert produce._resume_stopped_lesson(pos_dir, target, seg3.run_id)
    assert target.resume_lesson is not None
    assert target.resume_lesson["stat"] == "da"
    assert target.resume_lesson["lesson_limit_up"] == 90
    assert len(target.resume_lesson["trace_windows"]) == 3

    neg_dir = tmp_path / "neg"
    seg1_bad = produce.ProduceState.from_dict({
        **seg1.to_dict(),
        "history": [
            {
                "week": 7,
                "ts": now - 35.0,
                "screen": "week_schedule",
                "recommendation": {"action": {"kind": "lesson", "stat": "vo", "sp": False, "label": "Vo.レッスン"}},
                "planned_tap": {"label": "Vo.レッスン"},
            },
            *seg1.history[1:],
        ],
    })
    produce.save_run(neg_dir, seg1_bad)
    produce.save_run(neg_dir, seg2)
    produce.save_run(neg_dir, seg3)
    target_bad = produce.ProduceState("resume-bad-3hop", idol=IDOL, scenario="初", difficulty="legend", plan="センス", dry_run=False)
    assert not produce._resume_stopped_lesson(neg_dir, target_bad, seg3.run_id)


def _run27_legend_modal_payload() -> dict:
    path = Path("/tmp/run27_meta_paused_scene.json")
    if path.is_file():
        raw = json.loads(path.read_text())
        return raw.get("payload", raw)
    return {
        "ts": 1798543636.0434773,
        "size": [540, 960],
        "elements": [
            {"kind": "button", "box": [0.0, 0.0219, 0.3944, 0.0437], "text": "SELECT 獲得", "state": "dim"},
            {"kind": "button", "box": [0.037, 0.2229, 0.7667, 0.049], "text": "レジェンドスキルカード獲得確認", "state": "dim"},
            {"kind": "button", "box": [0.1259, 0.875, 0.3556, 0.0625], "text": "キャンセル", "state": "secondary"},
            {"kind": "button", "box": [0.5222, 0.8771, 0.3519, 0.0583], "text": "決定", "state": "primary"},
            {"kind": "text", "box": [0.2648, 0.0833, 0.1704, 0.0281], "text": "天下無双"},
            {"kind": "text", "box": [0.0722, 0.3646, 0.2593, 0.024], "text": "獲得しますか?"},
            {"kind": "text", "box": [0.2796, 0.45, 0.1759, 0.0323], "text": "天下無双"},
            {"kind": "text", "box": [0.0778, 0.7177, 0.8037, 0.0208], "text": "レェンドスキルカード所持可能枚数 あと1枚"},
            {"kind": "tile", "box": [0.05, 0.0865, 0.2019, 0.1115], "class": "card", "text": "天下無双"},
            {"kind": "tile", "box": [0.0944, 0.4531, 0.1778, 0.0969], "class": "card", "text": "天下無双"},
        ],
    }


def _make_run27_retry_state() -> produce.ProduceState:
    return produce.ProduceState(
        run_id="run27-legend-retry",
        campaign_origin="run27-legend-retry",
        idol="氷渡香名江【メタモルフォーゼ】",
        scenario="初",
        difficulty="legend",
        plan="センス",
        week=10,
        midterm_result={"midterm_score": 39845, "midterm_rank": 1},
        deck=["天下無双"],
        dry_run=False,
        prior_history=[
            {
                "week": 10,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"action": "select_card", "legend": True, "pick": "天下無双"},
                "planned_tap": {"label": "天下無双", "point": [0.1676, 0.49795]},
            },
            {
                "week": 10,
                "screen": "card_pick",
                "dry_run": False,
                "recommendation": {"action": "confirm_card", "legend": True, "pick": "天下無双"},
                "planned_tap": {"label": "獲得", "point": [0.5639, 0.90625]},
            },
            {
                "week": 10,
                "screen": "setup_modal",
                "dry_run": False,
                "recommendation": {
                    "action": "receive_legend",
                    "pick": "天下無双",
                    "modal": legend_reward.MODAL,
                },
                "planned_tap": {"label": "決定", "point": [0.69815, 0.94895]},
            },
            {
                "week": 10,
                "screen": "setup_modal",
                "dry_run": False,
                "recommendation": {
                    "action": "wait_legend",
                    "reason": "unverified Legend acquisition confirmation",
                },
                "planned_tap": None,
            },
        ],
    )


def test_legend_confirm_retry_positive_and_no_double_record(tmp_path):
    """Run #27 W10 regression: when step 433's `決定` tap fires during modal slide-in and misses,
    retried frames (and `resume_campaign`) must re-verify `レジェンドスキルカード獲得確認`,
    plan `決定` with ProduceGuard allow, and never double-record the Legend card."""
    from gk.agent import produce_guard

    guard = produce_guard.ProduceGuard()
    modal_view = View.parse(_run27_legend_modal_payload())
    st = _make_run27_retry_state()

    assert legend_reward.verify_pending_confirm(modal_view, st) is True
    assert legend_reward.already_received(st, "天下無双") is True

    rep = produce.scout_scene(modal_view, st, deals=8, guard=guard)
    assert rep["screen"] == "setup_modal"
    assert rep["recommendation"] == {
        "action": "receive_legend",
        "pick": "天下無双",
        "modal": legend_reward.MODAL,
    }
    assert rep["planned_tap"] is not None
    assert rep["planned_tap"]["label"] == "決定"
    el = produce._el_for_planned_tap(modal_view, rep["planned_tap"])
    assert guard.check_tap(modal_view, el.text, rep["planned_tap"]["reason"])["decision"] == "allow"

    # Simulate the post-tap booking check in produce.py: already_received skips a second add_card.
    before_deck = list(st.deck)
    before_triggers = dict(st.challenge_triggers)
    if not legend_reward.already_received(st, str(rep["recommendation"]["pick"])):
        st.add_card(str(rep["recommendation"]["pick"]))
    assert st.deck == before_deck
    assert st.challenge_triggers == before_triggers

    # Also replay the real Run #27 checkpoint in isolated tmp_path when available.
    run_id = "20261229-105406-初-legend-氷渡香名江_メタモルフォーゼ_"
    src_json = CONFIG.data / "produce/runs" / f"{run_id}.json"
    if src_json.is_file():
        meta = json.loads(src_json.read_text())
        rdir = produce.runs_dir(tmp_path)
        for sid in [*meta.get("campaign_sources", []), run_id]:
            for ext in (".json", ".jsonl"):
                src = src_json.parent / f"{sid}{ext}"
                if src.is_file():
                    (rdir / f"{sid}{ext}").symlink_to(src.resolve())
        resumed = produce.ProduceState(
            "run27-resumed",
            idol=meta["idol"],
            scenario=meta["scenario"],
            difficulty=meta["difficulty"],
            plan=meta["plan"],
            dry_run=False,
        )
        campaign_state.restore(tmp_path, resumed, expected_id=run_id)
        assert resumed.week == 10
        assert resumed.deck.count("天下無双") == 1
        assert legend_reward.verify_pending_confirm(modal_view, resumed) is True
        assert legend_reward.already_received(resumed, "天下無双") is True
        rep_live = produce.scout_scene(modal_view, resumed, deals=8, guard=guard)
        assert rep_live["recommendation"]["action"] == "receive_legend"
        assert rep_live["planned_tap"]["label"] == "決定"
        el_live = produce._el_for_planned_tap(modal_view, rep_live["planned_tap"])
        assert guard.check_tap(modal_view, el_live.text, rep_live["planned_tap"]["reason"])["decision"] == "allow"


def test_legend_confirm_retry_fail_closed_negatives():
    """Fail-closed checks on Legend confirmation modal: mismatched card, jewel/shop cue,
    non-Legend modal title, disabled/duplicate `決定`, retry cap, and broken history chain."""
    from gk.agent import produce_guard

    guard = produce_guard.ProduceGuard()
    base_payload = _run27_legend_modal_payload()
    st = _make_run27_retry_state()

    # 1. Wrong/mismatched Legend card inside the modal body.
    wrong_card = View.parse({
        **base_payload,
        "elements": [
            {**e, "text": "最高傑作"} if e.get("text") == "天下無双" and e["box"][1] > 0.25 else e
            for e in base_payload["elements"]
        ],
    })
    assert legend_reward.verify_pending_confirm(wrong_card, st) is False
    assert produce.scout_scene(wrong_card, st, deals=8, guard=guard)["planned_tap"] is None

    # 2. Jewel / billing / shop cue on the modal.
    for cue in ("ジュエル100個消費", "ショップで購入", "500円"):
        danger_view = View.parse({
            **base_payload,
            "elements": [
                *base_payload["elements"],
                {"kind": "text", "box": [0.1, 0.74, 0.5, 0.025], "text": cue},
            ],
        })
        assert legend_reward.verify_pending_confirm(danger_view, st) is False
        assert produce.scout_scene(danger_view, st, deals=8, guard=guard)["planned_tap"] is None

    # 3. Non-Legend confirmation modal (`スキルカード獲得確認` instead of `レジェンドスキルカード獲得確認`).
    non_legend_modal = View.parse({
        **base_payload,
        "elements": [
            {**e, "text": "スキルカード獲得確認"} if e.get("text") == legend_reward.MODAL else e
            for e in base_payload["elements"]
        ],
    })
    assert legend_reward.verify_pending_confirm(non_legend_modal, st) is False

    # 4. Disabled (`dim`) `決定` button and duplicate `決定` button.
    dim_decide = View.parse({
        **base_payload,
        "elements": [
            {**e, "state": "dim"} if e.get("text") == "決定" else e
            for e in base_payload["elements"]
        ],
    })
    assert legend_reward.verify_pending_confirm(dim_decide, st) is False
    assert produce.scout_scene(dim_decide, st, deals=8, guard=guard)["planned_tap"] is None

    dup_decide = View.parse({
        **base_payload,
        "elements": [
            *base_payload["elements"],
            {"kind": "button", "box": [0.52, 0.80, 0.35, 0.05], "text": "決定", "state": "secondary"},
        ],
    })
    assert legend_reward.verify_pending_confirm(dup_decide, st) is False
    assert produce.scout_scene(dup_decide, st, deals=8, guard=guard)["planned_tap"] is None

    # 5. Retry cap reached (`MAX_CONFIRM_RETRIES` prior `receive_legend` taps).
    capped = _make_run27_retry_state()
    extra_retry = {
        "week": 10,
        "screen": "setup_modal",
        "dry_run": False,
        "recommendation": {"action": "receive_legend", "pick": "天下無双", "modal": legend_reward.MODAL},
        "planned_tap": {"label": "決定", "point": [0.69815, 0.90625]},
    }
    capped.prior_history.extend([extra_retry, extra_retry])
    modal_view = View.parse(base_payload)
    assert legend_reward.verify_pending_confirm(modal_view, capped) is False
    rep_capped = produce.scout_scene(modal_view, capped, deals=8, guard=guard)
    assert rep_capped["planned_tap"] is None
    assert rep_capped["recommendation"]["action"] == "wait_legend"

    # 6. Orphan `receive_legend` without originating `confirm_card(legend=True)`.
    orphan = _make_run27_retry_state()
    orphan.prior_history = [orphan.prior_history[2]]
    assert legend_reward.verify_pending_confirm(modal_view, orphan) is False
    assert produce.scout_scene(modal_view, orphan, deals=8, guard=guard)["planned_tap"] is None

    # 7. Non-transparent screen intervening after `receive_legend`.
    intervened = _make_run27_retry_state()
    intervened.prior_history.append({"week": 10, "screen": "week_schedule", "dry_run": False, "planned_tap": None})
    assert legend_reward.verify_pending_confirm(modal_view, intervened) is False
    assert produce.scout_scene(modal_view, intervened, deals=8, guard=guard)["planned_tap"] is None
