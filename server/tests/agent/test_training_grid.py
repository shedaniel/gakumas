"""Special training grids contain only some of the deck and may arrive after the toolbar."""
import asyncio
from types import SimpleNamespace

from gk.agent import produce
from gk.agent.scene import El
from test_produce import FakeProduceRun, _el, _view


def _training(*cards, balance=445):
    return _view(
        _el("text", f"所持Pポイント {balance}", .52, .08, .35, .03),
        _el("button", "特別指導", .04, .02, .22, .09),
        _el("text", "カスタマイズするスキルカードを1つ選んでください", .1, .3, .8, .02),
        _el("button", "カスタマイズ", .32, .82, .36, .06, state="dim"),
        _el("button", "×終了", .78, .82, .22, .06, state="secondary"),
        *(El("tile", (.067 + .222 * (i % 4), .497 + .125 * (i // 4), .2, .1125), name, "", False, "card")
          for i, name in enumerate(cards)),
    )


def test_training_does_not_exit_while_waiting_for_card_tiles():
    st = produce.ProduceState(run_id="blank", week=17, p_points=445, deck=["ファンサ+"])
    report = produce.scout_scene(_training(), st)
    assert report["recommendation"]["best"]["kind"] == "wait_training_grid"
    assert report["planned_tap"] is None
    st.p_points = 10
    assert produce.scout_scene(_training(balance=10), st)["planned_tap"] is None


def test_training_preserves_hidden_cards_and_records_costs(monkeypatch):
    tiles = ["存在感+", "静かな意志+", "エキサイト+", "天真爛漫+", "軽い足取り+", "ひと呼吸+", "花萌ゆ季節+", "スタンドプレー+"]
    full = tiles + ["眠気", "ステップの基本", "ステップの基本", "楽観的"]
    state = produce.ProduceState(run_id="grid", week=17, p_points=445, deck=full.copy())

    def rank(cfg, name, options, **kwargs):
        assert cfg["deck"] == full
        return [produce.produce_pick.PickEval(label, 10, 3, .625, .5) for label, _ in options]

    monkeypatch.setattr(produce.produce_pick, "rank_customs", rank)
    report = produce.scout_scene(_training(*tiles), state)
    assert state.deck == full
    audit = report["parsed"]["training"]
    assert audit["min_cost"] == 20 and {r["target"] for r in audit["ranked"]} == set(tiles)
    assert report["recommendation"]["best"]["kind"] == "select_custom_card"


def test_partial_grid_upgrades_one_copy_and_keeps_multiplicity():
    state = produce.ProduceState(run_id="partial", deck=["ファンサ", "ファンサ", "眠気"])
    tiles = [SimpleNamespace(name=n) for n in ("ファンサ+", "ファンサ", "存在感+", "存在感+")]
    cfg = produce._picker_eval_state_cfg(state, tiles, filtered=True)
    assert sorted(cfg["deck"]) == sorted(["ファンサ+", "ファンサ", "眠気", "存在感+", "存在感+"])
    assert state.deck == ["ファンサ", "ファンサ", "眠気"]


def test_unverified_battle_scan_cannot_drop_last_card(monkeypatch):
    full = ["ファンサ+", "エキサイト+", "眠気"]
    state = produce.ProduceState(run_id="battle", deck=full.copy())
    for verified in (False, True):
        async def play(r, think, **kw):
            r.battle_result = {"deck": full[:-1], "read_deck_complete": verified}
            return "cleared"
        monkeypatch.setattr(produce.road, "play_battle", play)
        asyncio.run(produce._run_battle_handoff(FakeProduceRun([]), state, is_lesson=True))
        assert state.deck == (full[:-1] if verified else full)
