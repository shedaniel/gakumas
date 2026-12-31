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

    setup_for = terminal.setup_for

    def replay_setup(state):
        setup = setup_for(state)
        setup["memories"] = _live_plan_memories(setup["plan"], len(setup["memories"]))
        return setup

    monkeypatch.setattr(terminal, "setup_for", replay_setup)
