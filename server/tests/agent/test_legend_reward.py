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
