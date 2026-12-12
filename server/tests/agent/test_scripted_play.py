"""Scripted-play mode and retire_at handling in gk.agent.road (E0-E4 reshuffle experiments)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from gk.agent import actions, road
from gk.exam import deals, search, sim, traces
from gk.exam.effects import load_cards


# ───────────────────────────── parse_script / script_turn ─────────────────────────────

def test_parse_script_basic_and_empty():
    assert road.parse_script("") == []
    assert road.parse_script("   ") == []
    assert road.parse_script("SKIP;SKIP;アイドル魂,SKIP") == [["SKIP"], ["SKIP"], ["アイドル魂", "SKIP"]]
    assert road.parse_script("SKIP;SKIP;") == [["SKIP"], ["SKIP"]]
    assert road.parse_script("アイドル魂;;SKIP") == [["アイドル魂"], [], ["SKIP"]]


def test_parse_script_repeat_shorthand_and_wildcards():
    assert road.parse_script("SKIP*4") == [["SKIP"]] * 4
    assert road.parse_script("3*SKIP") == [["SKIP"]] * 3
    assert road.parse_script("アイドル魂;SKIP*3") == [["アイドル魂"], ["SKIP"], ["SKIP"], ["SKIP"]]
    assert road.parse_script("アイドル魂,SKIP*2") == [["アイドル魂", "SKIP"], ["アイドル魂", "SKIP"]]
    assert road.parse_script("SKIP*0") == []
    assert len(road.parse_script("SKIP*999")) == road.SCRIPT_REPEAT_CAP

    # Repeat-forever shorthand
    s_all = road.parse_script("SKIP*")
    assert s_all == [["SKIP"], ["..."]]
    assert [road.script_turn(s_all, t) for t in (1, 2, 5, 20)] == [["SKIP"]] * 4

    s_after = road.parse_script("アイドル魂;SKIP*")
    assert road.script_turn(s_after, 1) == ["アイドル魂"]
    assert road.script_turn(s_after, 2) == ["SKIP"]
    assert road.script_turn(s_after, 10) == ["SKIP"]

    s_dots = road.parse_script("0;SKIP;...")
    assert road.script_turn(s_dots, 1) == ["0"]
    assert road.script_turn(s_dots, 4) == ["SKIP"]

    # Explicit wildcard (search fallback)
    s_wild = road.parse_script("アイドル魂;*;SKIP")
    assert s_wild == [["アイドル魂"], ["*"], ["SKIP"]]
    assert road.script_turn(s_wild, 2) == ["*"]
    assert road.script_turn(s_wild, 4) is None

    s_mix = road.parse_script("アイドル魂,*")
    assert s_mix == [["アイドル魂", "*"]]
    assert road.parse_script("*") == [["*"]]


# ───────────────────────────── pick_scripted ─────────────────────────────

def _mirror_with_hand(names: list[str], stamina: int = 30) -> tuple[road.Mirror, list[tuple[str, float]], list[int]]:
    lib = load_cards()
    m = road.Mirror(names, [10.0] * 10, stamina, lib)
    hand = [(n, 100.0 + 120.0 * i) for i, n in enumerate(names)]
    inst = m.sync_hand(names)
    return m, hand, inst


def test_pick_scripted_skip_wildcard_and_bounds():
    m, hand, inst = _mirror_with_hand(["表情の基本", "目線の基本", "ラブリーウインク"])
    assert road.pick_scripted(m, hand, inst, None, 0) is None
    assert road.pick_scripted(m, hand, inst, [], 0) is None
    assert road.pick_scripted(m, hand, inst, ["*"], 0) is None
    assert road.pick_scripted(m, hand, inst, ["SEARCH"], 0) is None
    assert road.pick_scripted(m, hand, inst, ["AUTO"], 0) is None
    assert road.pick_scripted(m, hand, inst, ["SKIP"], 0) == sim.REST
    assert road.pick_scripted(m, hand, inst, ["rest"], 0) == sim.REST
    assert road.pick_scripted(m, hand, inst, ["-"], 0) == sim.REST
    # Extra play past scripted list for the turn ends the turn cleanly with SKIP
    assert road.pick_scripted(m, hand, inst, ["表情の基本"], 1) == sim.REST


def test_pick_scripted_name_substring_index_and_playability():
    m, hand, inst = _mirror_with_hand(["アイドル宣言", "アイドル宣言+", "目線の基本"])
    # Exact match wins over substring when both base and + are in hand
    assert road.pick_scripted(m, hand, inst, ["アイドル宣言"], 0) == inst[0]
    assert road.pick_scripted(m, hand, inst, ["アイドル宣言+"], 0) == inst[1]
    # Substring match
    assert road.pick_scripted(m, hand, inst, ["目線"], 0) == inst[2]
    # 0-based index match
    assert road.pick_scripted(m, hand, inst, ["0"], 0) == inst[0]
    assert road.pick_scripted(m, hand, inst, ["2"], 0) == inst[2]
    assert road.pick_scripted(m, hand, inst, ["9"], 0) == sim.REST
    # Missing card falls back to SKIP
    assert road.pick_scripted(m, hand, inst, ["存在しないカード"], 0) == sim.REST
    # Refused card is skipped
    assert road.pick_scripted(m, hand, inst, ["目線の基本"], 0, refused={"目線の基本": "refused"}) == sim.REST
    # Unplayable card (stamina 0, or banned) falls back to SKIP
    m.s.tbuff["no_mental"] = 1
    m.s.tbuff["no_active"] = 1
    assert road.pick_scripted(m, hand, inst, ["目線の基本"], 0) == sim.REST
    assert road.pick_scripted(m, hand, inst, ["0"], 0) == sim.REST


# ───────────────────────────── retire_at helpers & trace integration ─────────────────────────────

def test_parse_and_should_retire_at():
    assert road.parse_retire_at("") is None
    assert road.parse_retire_at(None) is None
    assert road.parse_retire_at("0") is None
    assert road.parse_retire_at("-3") is None
    assert road.parse_retire_at("abc") is None
    assert road.parse_retire_at("7") == 7
    assert road.parse_retire_at(7) == 7
    assert not road.should_retire_at(6, 7)
    assert road.should_retire_at(7, 7)
    assert road.should_retire_at(8, 7)
    assert not road.should_retire_at(7, None)


def test_retire_trace_row_records_post_reshuffle_hand_in_deals_and_replays_cleanly(tmp_path):
    lib = load_cards()
    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "盛り上げの基本", "冒険心", "がむしゃら"]
    m = road.Mirror(deck, [10.0] * 10, 30, lib)
    m.s.turn = 3
    hand = [("がむしゃら", 107.0), ("表情の基本", 270.0), ("冒険心", 433.0)]
    m.sync_hand([n for n, _ in hand])
    hud = {"turns_left": 8, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": []}
    ret_row = road.retire_trace_row(m, hud, hand, None, False, True, None)
    assert ret_row["play"] is None and ret_row["retired"] is True
    assert ret_row["hand"] == ["がむしゃら", "表情の基本", "冒険心"]

    # Write a full trace with T1 SKIP, T2 SKIP, T3 retire_at observation + final mark
    from gk.exam.compiler import compile_stage
    cfg = compile_stage({"idol": "テスト", "stage": 1, "stamina": 30, "mults": {"vo": 10.0, "da": 10.0, "vi": 10.0},
                         "turns": ["vo"] * 10, "events": {}, "items": [], "extra_draw": 0, "deck": deck, "custom": {}})
    tpath = tmp_path / "テスト-1-1000.jsonl"
    rows_in = [
        {"t": 1, "turn": 1, "turns_left": 10, "type": "vo", "mult": 1000, "hud": {"hp": 30, "genki": 0, "score": 0},
         "hand": deck[:3], "play": "SKIP"},
        {"t": 2, "turn": 2, "turns_left": 9, "type": "vo", "mult": 1000, "hud": {"hp": 30, "genki": 0, "score": 0},
         "hand": deck[3:6], "play": "SKIP"},
        ret_row,
        {"kind": "final", "t": 3, "turn": 3, "result": "retire", "score": None, "rank": None,
         "rivals": None, "mirror": 0, "why": "T3 reached retire_at=3", "prev_landed": None},
    ]
    tpath.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows_in) + "\n")
    (tmp_path / "テスト-1-1000.config.json").write_text(json.dumps(cfg, ensure_ascii=False))

    root = tmp_path / "deals"
    key = deals.record(root, "テスト", 1, tpath)
    rec = deals.load(root, "テスト", 1)
    tr = rec["deals"][key]["tries"][0]
    assert tr["draws"] == deck
    assert tr["plays"] == [[1, "SKIP"], [2, "SKIP"]]
    assert len(tr["reshuffles"]) == 1
    assert tr["reshuffles"][0]["turn"] == 3
    assert tr["reshuffles"][0]["src"] == deck
    assert tr["reshuffles"][0]["got"] == ["がむしゃら", "表情の基本", "冒険心"]

    # Replay handles the observation row cleanly without a false "missed tap" warning
    rows, marks = traces.read_file(tpath)
    rep = traces.replay(rows, cfg, marks)
    last_notes = rep["steps"][-1]["notes"]
    assert any("retired after reading the hand" in n["text"] for n in last_notes)
    assert not any("missed tap" in n["text"] for n in last_notes)


# ───────────────────────────── procedures declaration ─────────────────────────────

def test_procedures_declare_script_and_retire_at_params():
    procs = {p.id: p for p in road.procedures(actions.Procedure, actions.Param)}
    for pid in ("road-play", "road-clear"):
        names = {prm.name: prm for prm in procs[pid].params}
        assert "script" in names and names["script"].default == ""
        assert "retire_at" in names and names["retire_at"].default == ""


# ───────────────────────────── play_battle / road_clear integration ─────────────────────────────

class FakeRun:
    def __init__(self, tmp_path: Path, args: dict):
        (tmp_path / "zukan").mkdir(parents=True, exist_ok=True)
        (tmp_path / "zukan" / "zukan.json").write_text(json.dumps({"kinds": {"card": [], "item": []}}))
        (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
        (tmp_path / "road").mkdir(parents=True, exist_ok=True)
        self.args = dict(args)
        self.steps: list[tuple[str, str]] = []
        self.pokes: list[tuple[float, float]] = []
        self.road_stage = int(args["stage"]) if args.get("stage") else 1
        self.road_retire = True
        self.road_retired = False

        async def send(_msg):
            pass

        self.service = SimpleNamespace(
            cfg=SimpleNamespace(data=tmp_path, logs=tmp_path / "logs"),
            reader=SimpleNamespace(remote_up=False),
            send=send,
        )

    async def step(self, text: str, kind: str = "info") -> None:
        self.steps.append((kind, text))

    async def poke(self, x: float, y: float, kind: str = "tap", **extra) -> None:
        self.pokes.append((x, y))

    async def frame(self) -> np.ndarray:
        return np.zeros((960, 540, 3), np.uint8)

    async def _scene(self, want=lambda v: True, what="the screen", timeout=12.0):
        from gk.agent.scene import El, View

        return View([El("button", (0.4, 0.5, 0.1, 0.06), "SKIP")], 1.0)

    async def tap(self, el, why):
        assert el.text == "SKIP"
        self.pokes.append(el.centre)


def test_play_battle_scripted_skips_search_and_retires_at_turn(tmp_path, monkeypatch):
    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "盛り上げの基本", "冒険心", "がむしゃら"]
    huds = [
        # Setup wait_ready #1 and #2
        {"turns_left": 6, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(deck[:3])], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        {"turns_left": 6, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(deck[:3])], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        # Loop T1
        {"turns_left": 6, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(deck[:3])], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        # Loop T2 (first read + second read after turn change)
        {"turns_left": 5, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(deck[3:6])], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        {"turns_left": 5, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(deck[3:6])], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        # Loop T3 (reshuffled hand, triggers retire_at=3)
        {"turns_left": 4, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [("がむしゃら", 100.0), ("表情の基本", 200.0), ("冒険心", 300.0)], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
        {"turns_left": 4, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
         "hand": [("がむしゃら", 100.0), ("表情の基本", 200.0), ("冒険心", 300.0)], "hand_count": 3, "hand_partial": False,
         "frame": np.zeros((960, 540, 3), np.uint8)},
    ]
    it = iter(huds)
    retired_calls = []
    search_calls = []

    async def fake_wait_ready(r, names, timeout=30, allow_empty=False):
        return next(it)

    async def fake_read_piles(r, names, item_names):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [],
                "counts": {"手札": 3, "山札": 3, "捨札": 0, "除外": 0}, "texts": {}, "items": {}}

    async def fake_read_schedule(r, left):
        return {"current": 1, "pass_rank": 3, "pct": {"vo": 1000, "da": 1000, "vi": 1000},
                "later": {k: "vo" for k in range(1, 6)}, "events": {}}

    async def fake_read_statuses(r):
        return {}

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, s):
        pass

    async def fake_retire(r):
        retired_calls.append(True)
        return SimpleNamespace()

    def boom_search(*a, **kw):
        search_calls.append(True)
        raise AssertionError("search.evaluate should not be called on scripted turns")

    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "retire_battle", fake_retire)
    monkeypatch.setattr(search, "evaluate", boom_search)

    r = FakeRun(tmp_path, {"idol": "テスト", "stage": "1", "script": "SKIP*", "retire_at": "3", "master_check": "0"})
    res = asyncio.run(road.play_battle(r, budget=1.0))
    assert res.startswith("retired: T3 reached retire_at=3")
    assert r.road_retired is True
    assert retired_calls == [True]
    assert search_calls == []

    # Check the recorded deal has the post-reshuffle hand at T3!
    rec = deals.load(tmp_path / "road" / "deals", "テスト", 1)
    assert len(rec["deals"]) == 1
    d = next(iter(rec["deals"].values()))
    tr = d["tries"][0]
    assert tr["plays"] == [[1, "SKIP"], [2, "SKIP"]]
    assert tr["reshuffles"][0]["turn"] == 3
    assert tr["reshuffles"][0]["got"] == ["がむしゃら", "表情の基本", "冒険心"]


def test_road_clear_scripted_keeps_memory_set_and_runs_all_tries(tmp_path, monkeypatch):
    """When `script` and `retire_at` are set, road_clear runs every requested try without rotating memory sets."""
    from gk.agent import memform
    from gk.agent.scene import El, View

    setup_view = View([El("text", (0.1, 0.1, 0.2, 0.04), "STAGE 1"),
                       El("text", (0.1, 0.2, 0.2, 0.04), "テスト"),
                       El("text", (0.2, 0.3, 0.2, 0.04), "審査基準"),
                       El("button", (0.2, 0.8, 0.2, 0.04), "リセット"),
                       El("button", (0.5, 0.9, 0.3, 0.05), "挑戦する"),
                       El("text", (0.2, 0.5, 0.3, 0.04), "おすすめ効果")], 0)
    battle_view = View([El("button", (0.9, 0.6, 0.1, 0.04), "SKIP"),
                        El("text", (0.1, 0.1, 0.2, 0.04), "残りターン")], 0)

    class ClearRun(FakeRun):
        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            return setup_view

        async def tap(self, el, why, point=None):
            pass

    form_calls = []
    next_set_calls = []
    play_calls = []

    async def fake_open_idol(r, idol):
        return setup_view

    async def fake_setup_stage(r):
        return 1

    async def fake_form_ranked(r, idol, stage, state):
        form_calls.append(len(play_calls))
        state["chosen"] = {"order": [{"key": "M#0"}]}
        state["idx"] = 0
        r.road_memset = {"key": "M#0"}

    def boom_next_set(*a, **kw):
        next_set_calls.append(True)
        return True

    async def fake_start_stage(r, stage):
        return battle_view

    async def fake_play_battle(r, budget=2.0):
        play_calls.append(r.road_memset)
        r.road_retired = True
        return "retired: T3 reached retire_at=3"

    monkeypatch.setattr(road, "open_idol", fake_open_idol)
    monkeypatch.setattr(road, "setup_stage", fake_setup_stage)
    monkeypatch.setattr(road, "start_stage", fake_start_stage)
    monkeypatch.setattr(road, "play_battle", fake_play_battle)
    monkeypatch.setattr(memform, "form_ranked", fake_form_ranked)
    monkeypatch.setattr(memform, "next_set", boom_next_set)

    r = ClearRun(tmp_path, {
        "idol": "テスト", "upto": "10", "stage": "1", "rank": "1", "tries": "3",
        "think": "1", "setup_events": "0", "memsets": "1", "script": "SKIP*", "retire_at": "3",
    })
    res = asyncio.run(road.road_clear(r))
    assert "budget of 3 tries spent" in res
    assert len(play_calls) == 3
    assert form_calls == [0]  # formed once on try 0, kept for tries 1 and 2
    assert next_set_calls == []


def test_play_battle_wildcard_turn_falls_back_to_search(tmp_path, monkeypatch):
    """A wildcard `*` turn in `script` falls back to `search.evaluate` while scripted turns skip it."""
    deck = ["表情の基本", "目線の基本", "ラブリーウインク", "盛り上げの基本", "冒険心", "がむしゃら"]
    mk_hud = lambda left, cards: {  # noqa: E731
        "turns_left": left, "type": "vo", "mult": 1000, "hp": 30, "genki": 0, "score": 0, "rivals": [],
        "hand": [(n, 100.0 + 100.0 * i) for i, n in enumerate(cards)], "hand_count": len(cards),
        "hand_partial": False, "frame": np.zeros((960, 540, 3), np.uint8),
    }
    huds = [
        mk_hud(6, deck[:3]), mk_hud(6, deck[:3]),  # setup
        mk_hud(6, deck[:3]),  # T1 (scripted SKIP -> no search)
        mk_hud(5, deck[3:6]), mk_hud(5, deck[3:6]),  # T2 (wildcard `*` -> search called)
        mk_hud(4, deck[:3]), mk_hud(4, deck[:3]),  # T3 (retire_at=3)
    ]
    it = iter(huds)
    searched_turns = []

    async def fake_wait_ready(r, names, timeout=30, allow_empty=False):
        return next(it)

    async def fake_read_piles(r, names, item_names):
        return {"手札": deck[:3], "山札": deck[3:], "捨札": [], "除外": [],
                "counts": {"手札": 3, "山札": 3, "捨札": 0, "除外": 0}, "texts": {}, "items": {}}

    async def fake_read_schedule(r, left):
        return {"current": 1, "pass_rank": 3, "pct": {"vo": 1000, "da": 1000, "vi": 1000},
                "later": {k: "vo" for k in range(1, 6)}, "events": {}}

    async def fake_read_statuses(r):
        return {}

    async def fake_landed(r, names, sig):
        return True

    async def fake_skip_changes(r, limit, shown):
        return True

    async def fake_nap(r, s):
        pass

    async def fake_retire(r):
        return SimpleNamespace()

    def spy_search(s, budget, **kw):
        searched_turns.append(s.turn)
        return search.Stats({sim.REST: (s.score, 10)}, samples={sim.REST: [s.score] * 10})

    monkeypatch.setattr(road, "wait_ready", fake_wait_ready)
    monkeypatch.setattr(road, "read_piles", fake_read_piles)
    monkeypatch.setattr(road, "read_schedule", fake_read_schedule)
    monkeypatch.setattr(road, "read_statuses", fake_read_statuses)
    monkeypatch.setattr(road, "landed", fake_landed)
    monkeypatch.setattr(road, "skip_changes", fake_skip_changes)
    monkeypatch.setattr(road, "nap", fake_nap)
    monkeypatch.setattr(road, "retire_battle", fake_retire)
    monkeypatch.setattr(search, "evaluate", spy_search)

    r = FakeRun(tmp_path, {"idol": "テスト", "stage": "1", "script": "SKIP;*", "retire_at": "3", "master_check": "0"})
    res = asyncio.run(road.play_battle(r, budget=1.0))
    assert res.startswith("retired: T3 reached retire_at=3")
    assert searched_turns == [2]


def test_road_clear_scripted_without_memsets_does_not_rotate_form_deck(tmp_path, monkeypatch):
    from gk.agent.scene import El, View

    setup_view = View([El("text", (0.1, 0.1, 0.2, 0.04), "STAGE 1"),
                       El("text", (0.1, 0.2, 0.2, 0.04), "テスト"),
                       El("text", (0.2, 0.3, 0.2, 0.04), "審査基準"),
                       El("button", (0.2, 0.8, 0.2, 0.04), "リセット"),
                       El("button", (0.5, 0.9, 0.3, 0.05), "挑戦する")], 0)
    battle_view = View([El("button", (0.9, 0.6, 0.1, 0.04), "SKIP"),
                        El("text", (0.1, 0.1, 0.2, 0.04), "残りターン")], 0)

    class ClearRun(FakeRun):
        async def scene(self, want=lambda v: True, what="the screen", timeout=12.0):
            return setup_view

    offsets = []

    async def fake_open_idol(r, idol):
        return setup_view

    async def fake_setup_stage(r):
        return 1

    async def fake_form_deck(r, offset=0):
        offsets.append(offset)

    async def fake_start_stage(r, stage):
        return battle_view

    async def fake_play_battle(r, budget=2.0):
        r.road_retired = True
        return "retired: T3 reached retire_at=3"

    async def fake_nap(r, s):
        pass

    monkeypatch.setattr(road, "open_idol", fake_open_idol)
    monkeypatch.setattr(road, "setup_stage", fake_setup_stage)
    monkeypatch.setattr(road, "form_deck", fake_form_deck)
    monkeypatch.setattr(road, "start_stage", fake_start_stage)
    monkeypatch.setattr(road, "play_battle", fake_play_battle)
    monkeypatch.setattr(road, "nap", fake_nap)

    r = ClearRun(tmp_path, {
        "idol": "テスト", "upto": "10", "stage": "1", "rank": "1", "tries": "4",
        "think": "1", "setup_events": "0", "memsets": "0", "script": "SKIP*", "retire_at": "3",
    })
    res = asyncio.run(road.road_clear(r))
    assert "budget of 4 tries spent" in res
    assert offsets == [0]  # formed once on try 0 with offset 0, never rotated on try 2

