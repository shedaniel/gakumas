import pytest

from gk.exam import resolve


@pytest.fixture(autouse=True)
def _reset_resolver():
    """Agent tests snap OCR names against the real master extract when `GK_DATA` has one (as the live agent
    does); a test that installs its own resolver with `resolve.use_resolver` gets the default back after."""
    yield
    resolve.use_resolver(None)


@pytest.fixture
def no_masterdata_snapping():
    """For the few tests whose fixtures use made-up card / item names (`初星ブレス`, `ハプニング`): keep names
    as read even when `GK_DATA` has a master extract. Use with `@pytest.mark.usefixtures(...)`."""
    resolve.use_resolver(False)
    yield
    resolve.use_resolver(None)


@pytest.fixture
def rebind_archived_memories(monkeypatch):
    """Keep the verified campaign setup but resolve memory slots against today's inventory."""
    from gk.agent import terminal
    from test_terminal import _live_plan_memories

    normalize = terminal._normalize_setup

    def replay_setup(raw):
        setup = normalize(raw)
        setup["memories"] = _live_plan_memories(setup["plan"], len(setup["memories"]))
        return setup

    monkeypatch.setattr(terminal, "_normalize_setup", replay_setup)


@pytest.fixture
def draw_skip_plate(monkeypatch):
    """Render a synthetic button relative to a simulated inventory detection."""
    from gk.agent import battle_targets

    def draw(frame, dx=0, dy=0):
        height, width = frame.shape[:2]
        bag = (round(.76 * width) + dx, round(.92 * height) + dy)
        monkeypatch.setattr(battle_targets, "inventory_button", lambda _: bag)
        box = battle_targets.skip_plate(frame)
        x, y, w, h = box
        plate = frame[y:y+h, x:x+w]
        plate[:] = 240
        plate[:, :round(.08 * w)] = 20
        plate[:, round(.88 * w):] = 150
        return box

    return draw
