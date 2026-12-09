"""A road battle resumed mid-way: the trace's rows replayed into the mirror (road.resume_mirror,
gk.exam.traces.resume_state) bring back what no status read shows, here a 「以降…」 trigger and a delayed effect."""
import asyncio
import json
import random
from types import SimpleNamespace

import pytest

from gk.agent import road
from gk.exam import sim, stage
from gk.exam.compiler import compile_catalogue, ensure_compiled, write_json
from gk.exam.rulelang import stage_rules

from tests.exam.test_emulator import CARDS, entry

SHINE = entry(5, "shine", ["以降、ターン終了時、パラメータ+10"])   # like 輝くキミへ+: a trigger for the rest of the battle
LATER = entry(6, "later", ["2ターン後、パラメータ+30"])
CONFIG = {
    "idol": "テスト", "stage": 1, "saved": 0, "stamina": 30, "pass_rank": 3, "from_turn": 1,
    "turns": [{"type": "vi", "mult": 2.0}, {"type": "da", "mult": 3.0}, {"type": "vo", "mult": 4.0},
              {"type": "vi", "mult": 2.0}],
    "events": {}, "items": [], "extra_draw": 0,
    "deck": ["shine", "later", "hit", "hit", "imp", "genki", "big", "hit"], "custom": {},
}


def row(t, turn, hand, play, score, type_, mult, hp=30):
    return {"t": t, "turn": turn, "turns_left": 5 - turn, "type": type_, "mult": mult,
            "hud": {"hp": hp, "genki": 0, "score": score, "rivals": []}, "statuses": {}, "hand": hand,
            "play": play, "ranked": [[play, 100]], "sim_before": {}, "sim_after": {}}


# T1 shine sets the trigger, T2 later schedules +30 at T4's start; the game is then cut and resumes at T3
ROWS = [row(1000, 1, ["shine", "hit", "imp"], "shine", 0, "vi", 200),
        row(1010, 2, ["later", "hit", "genki"], "later", 20, "da", 300, hp=28)]


@pytest.fixture
def config(tmp_path, monkeypatch):
    cards, _ = compile_catalogue({"kinds": {"card": CARDS + [SHINE, LATER]}})
    write_json(tmp_path / "rules" / "cards.json", cards)
    monkeypatch.setenv("GK_RULES", str(tmp_path / "rules"))
    return ensure_compiled(CONFIG)


def fresh_mirror(config: dict, now: int) -> road.Mirror:
    """The mirror play_battle builds from the reads at a resume (no trace)."""
    _, lib = stage._cards(config)
    ev, items, cards = stage_rules(config)
    st = stage.stage_turns(config)
    m = road.Mirror(config["deck"], stage.turn_mults(st), 30, lib, cards)
    m.rng = random.Random(0)
    m.s.turn = now
    sim.add_stage(m.s, ev, items, st["turns"], now=now)
    return m


def test_resume_replays_a_trigger_and_a_delayed_effect(config):
    m = fresh_mirror(config, 3)
    base = fresh_mirror(config, 3)
    assert not any(t[4] is not None and m.s.cards[t[4]].name == "shine" for t in m.s.triggers)
    assert road.resume_mirror(m, ROWS, config, 3) == 2
    s = m.s
    assert s.turn == 3 and not s.done and not s.turn_over and s.hand == []
    assert len(s.mults) == len(base.s.mults) == 4 and s.max_turns == 4
    assert any(t[4] is not None and s.cards[t[4]].name == "shine" for t in s.triggers)   # the 以降 trigger is back
    assert any(when == 4 and not at_end for when, at_end, _ in s.delayed)                 # later's +30 at T4
    assert len(s.triggers) == len(base.s.triggers) + 1
    # ending T3 (vo ×4) scores the trigger in the resumed mirror only
    s.score = base.s.score = 100
    m.end_turn()
    base.end_turn()
    trigger_at_t3_end, later_at_t4_start = 10 * 4, 30 * 2
    assert s.score - 100 == trigger_at_t3_end + later_at_t4_start and base.s.score == 100
    assert s.turn == base.s.turn == 4


def test_resume_leaves_another_battles_trace_alone(config):
    m = fresh_mirror(config, 2)
    s = m.s
    assert road.resume_mirror(m, ROWS[1:], config, 1) == 0 and m.s is s      # no dial read: by turn number
    assert road.resume_mirror(m, ROWS, config, 2, left=5) == 0 and m.s is s   # every row past the resume
    assert road.resume_mirror(m, [], config, 2, left=3) == 0 and m.s is s


ADDED = [ROWS[0], ROWS[1], {**row(1020, 3, ["hit", "imp", "big"], "hit", 40, "vi", 200), "turns_left": 3}]
EVENT = {**CONFIG, "events": {"4": "パラメータ+7"}}


@pytest.fixture
def config_event(config):
    return ensure_compiled(EVENT)


def test_resume_aligns_the_trace_by_turns_left_after_an_added_turn(config_event):
    config = config_event
    m = fresh_mirror(config, 2)
    stage_event = [d for d in m.s.delayed if d[0] == 4]
    assert len(stage_event) == 1
    assert road.resume_rows(ADDED, 2, 3) == (ADDED, 3)
    assert road.resume_mirror(m, ADDED, config, 2, left=3) == 3
    s = m.s
    assert s.turn == 2 and s.max_turns == 4 and not s.done and s.hand == []
    assert any(t[4] is not None and s.cards[t[4]].name == "shine" for t in s.triggers)
    later = [d for d in s.delayed if d not in stage_event]
    assert [d[0] for d in later] == [3]
    assert stage_event[0] in s.delayed


def test_resume_drops_rows_past_the_resume(config):
    rows = ADDED + [{**row(1030, 4, ["hit", "big"], "hit", 60, "da", 300), "turns_left": 2}]
    assert road.resume_rows(rows, 2, 3) == (ADDED, 3)
    assert road.resume_rows(rows, 2, 4) == (ROWS[:1], 1 + 4 - 4)
    m = fresh_mirror(config, 2)
    assert road.resume_mirror(m, rows, config, 2, left=3) == 3 and m.s.turn == 2


def test_resume_from_trace_replays_after_an_added_turn(config, tmp_path):
    r, p = resume_run(tmp_path, ADDED)
    m = fresh_mirror(config, 2)
    asyncio.run(road.resume_from_trace(r, m, config, 2, {"turns_left": 3, "score": 70}))
    assert m.s.score == 70 and m.s.turn == 2 and r.steps[-1][1] == "info"
    assert json.loads(p.read_text().splitlines()[-1])["replayed"] == 3


def test_trace_turns_counts_the_rows_after_a_resume_as_before_it():
    # cut in T3 (the added turn) with 3 left, resumed as the schedule's turn 2; then T3 there is the trace's T4
    after = [{**row(1040, 2, ["hit", "big"], "hit", 50, "da", 300), "turns_left": 3},
             {**row(1050, 3, ["hit", "imp"], "hit", 60, "vo", 400), "turns_left": 2}]
    mark = {"kind": "resume", "turn": 2, "turns_left": 3, "at": 3}
    got = road.trace_turns(ADDED + after, [mark])
    assert [r["turn"] for r in got] == [1, 2, 3, 3, 4]
    assert road.resume_rows(got, 4, 1) == (got, 5)
    assert road.trace_turns(ADDED + after, []) == ADDED + after
    assert road.trace_turns(ADDED, [{**mark, "at": 0}]) == ADDED


def test_battle_stage_takes_the_resumed_stage():
    assert road.battle_stage(SimpleNamespace(road_stage=26), None) == 26
    assert road.battle_stage(SimpleNamespace(road_stage=None), 5) == 5
    assert road.battle_stage(SimpleNamespace(), 5) == 5


def resume_run(tmp_path, rows: list[dict], marks: list[dict] = ()):
    """A Run as resume_from_trace sees it, its trace holding `rows` and `marks`; steps land in `.steps`."""
    d = tmp_path / "data" / "road" / "traces"
    d.mkdir(parents=True)
    name = "テスト-1-1000.jsonl"
    (d / name).write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in [*rows, *marks]))
    steps: list[tuple] = []

    async def step(text, level="info"):
        steps.append((text, level))

    r = SimpleNamespace(service=SimpleNamespace(cfg=SimpleNamespace(data=tmp_path / "data")), road_trace=name,
                        step=step, steps=steps)
    return r, d / name


def test_resume_from_trace_takes_the_hud_score(config, tmp_path):
    r, p = resume_run(tmp_path, ROWS)
    m = fresh_mirror(config, 3)
    asyncio.run(road.resume_from_trace(r, m, config, 3, {"turns_left": 2, "score": 55}))
    assert m.s.score == 55 and any(t[4] is not None and m.s.cards[t[4]].name == "shine" for t in m.s.triggers)
    mark = json.loads(p.read_text().splitlines()[-1])
    assert mark["kind"] == "resume" and mark["replayed"] == 2


def test_resume_from_trace_falls_back_on_any_error(config, tmp_path, monkeypatch):
    r, p = resume_run(tmp_path, ROWS)
    m = fresh_mirror(config, 3)
    s = m.s

    def boom(*_):
        raise RuntimeError("engine")

    monkeypatch.setattr(road.Mirror, "end_turn", boom)   # fails after the replay took the mirror
    asyncio.run(road.resume_from_trace(r, m, config, 3, {"turns_left": 2, "score": 55}))
    assert m.s is s and r.steps[-1][1] == "warn" and "RuntimeError" in r.steps[-1][0]
    assert json.loads(p.read_text().splitlines()[-1])["replayed"] == 0


def test_resume_from_trace_skips_a_finished_battle(config, tmp_path):
    r, _ = resume_run(tmp_path, ROWS, [{"kind": "final", "t": 1100, "turn": 4, "result": "合格"}])
    m = fresh_mirror(config, 3)
    s = m.s
    asyncio.run(road.resume_from_trace(r, m, config, 3, {"turns_left": 2, "score": 55}))
    assert m.s is s and "final mark" in r.steps[-1][0]


def test_tap_landed():
    assert road.tap_landed(None, None, ["a"]) is None
    assert road.tap_landed(("a", ["a", "b"]), {"meant": "a", "played": "b"}, None) is False
    assert road.tap_landed(("a", ["a", "b"]), None, None) is True
    assert road.tap_landed(("a", ["a", "b"]), None, ["b"]) is True
    assert road.tap_landed(("a", ["a", "a", "b"]), None, ["a", "b"]) is True
    assert road.tap_landed(("a", ["a", "b"]), None, ["a", "b"]) is False
    assert road.tap_landed(("SKIP", ["a"]), None, ["a"]) is False


def test_hand_count_pools_the_settling_reads():
    full = {"hand": [("a", 100.0), ("b", 190.0), ("c", 280.0)]}
    part = {"hand": [("a", 101.0), ("c", 285.0)]}
    other = {"hand": [("b", 191.0), ("d", 370.0)]}
    assert road.hand_count([full]) == 3
    assert road.hand_count([part, other]) == 4
    got = road.counted(part, [part, other])
    assert got["hand_count"] == 4 and got["hand_partial"] is True
    assert road.counted(full, [full]) | {"hand": None} == {"hand": None, "hand_count": 3, "hand_partial": False}
    assert road.counted({"hand": []}, []) == {"hand": [], "hand_count": 0, "hand_partial": False}
