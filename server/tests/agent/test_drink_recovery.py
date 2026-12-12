"""Replay archived handoffs without touching the game, original trace or any inventory."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest

from gk.agent import produce, road
from gk.exam import sim, traces

DATA = Path(__file__).resolve().parents[3] / "data"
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
