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
