"""Seeded delivery faults against one recorded route, with real controller assertions."""
from copy import deepcopy
import json
import os
from random import Random

import pytest

import test_campaign_replay as replay
from test_reward_transitions import reader
from gk.agent.scene import View


@pytest.fixture(scope="module")
def tape(reader):
    return replay.journey(False, reader)


def disturb(tape, seed):
    """Each recoverable disruption ends with a clean capture of the same screen."""
    rng = Random(seed)
    frames = []
    probes = []
    # Reference the observed transition, not a screen position.
    transitions = {1: "start", 8: "reward", 18: "ranking", 19: "memory", 27: "points"}
    assert tape[8][0].find("受け取る") and tape[19][0].find("メモリー効果")
    assert tape[27][0].find("獲得Pポイント")
    missing = {1: "プロデュース開始", 18: "ログ", len(tape)-2: "次"}
    stale = rng.sample([2, 4, 6, 14, 15, 16, 17, 20, 21, 22, 23, 24, 25, 26], 5)
    delayed = rng.sample(list(transitions), 3)
    for i, (source, image) in enumerate(tape):
        view = deepcopy(source)
        # Keep the original ten-second spacing at training. Two payment
        # observations must lie within the quote's 30-second lifetime.
        view.ts = 1000 + 30 * min(i, 30) + 10 * max(0, i - 30)
        if i in missing:
            label = missing[i]
            target = view.find(label)
            assert target and target.text == label
            for n in reversed(range(1, rng.randint(2, 4))):
                clipped = deepcopy(view)
                clipped.ts -= n
                clipped.elements.remove(clipped.find(label))
                frames.append((clipped, image))
        if i in stale:
            frames.extend((View([],view.ts-n), None) for n in reversed(range(1, rng.randint(2, 5))))
        frames.append((view, image))
        if i in stale:
            frames.extend([(view, image)] * rng.randint(1, 4))
        if i in delayed:
            count = rng.randint(1, 7)
            probes.append((transitions[i], view.ts, count))
            for n in range(1, count + 1):
                redraw = deepcopy(view)
                redraw.ts += n
                frames.append((redraw, image))
    return frames, probes


@pytest.mark.parametrize("seed", range(max(4, int(os.getenv("GK_CAMPAIGN_DRILLS", "4")))))
def test_seeded_route(tmp_path, monkeypatch, reader, tape, seed):
    frames, probes = disturb(tape, seed)
    monkeypatch.setattr(replay, "journey", lambda *_: frames)
    replay.test_sparse_campaign(tmp_path, monkeypatch, reader, "clean")
    path, = (tmp_path / "produce/runs").glob("*.json")
    result = json.loads(path.read_text())
    following = {"start": "授業", "reward": "楽観的+", "ranking": "メモリー効果",
                 "memory": "おでかけ", "points": "アイスコーヒー"}
    actions = [(row["ts"], row["planned_tap"]["label"]) for row in result["history"] if row["planned_tap"]]
    for name, submitted, repeats in probes:
        assert any(ts == submitted for ts, _ in actions)
        ts, label = next(item for item in actions if item[0] > submitted)
        assert ts > submitted + repeats and label == following[name]
    print("drill", seed, "Home", len(actions), "actions", probes)


@pytest.mark.parametrize("case", ["delayed_lobby", "stalled_start", "expired_training", "changed_price", "overwrite"])
def test_unsafe_route(tmp_path, monkeypatch, reader, tape, case):
    """A lingering lobby recovers. The four other controls must withhold input."""
    frames, _ = disturb(tape, 0)
    if case in ("delayed_lobby", "stalled_start"):
        pos = 0 if case == "delayed_lobby" else next(
            i for i, (v, _) in enumerate(frames) if any(e.text == "プロデュース開始" for e in v.elements))
        view, _ = frames[pos]
        repeated = []
        for offset in range(1, 8 if case == "delayed_lobby" else 11):
            stale_menu = deepcopy(view)
            stale_menu.ts += offset
            repeated.append((stale_menu, None))
        frames[pos+1:pos+1] = repeated
    elif case == "expired_training":
        first = next(i for i, (v, _) in enumerate(frames) if replay.training_debit.present(v))
        for view, _ in frames[first:]:
            view.ts += 40
    monkeypatch.setattr(replay, "journey", lambda *_: frames)
    replay.test_sparse_campaign(tmp_path, monkeypatch, reader, case)
