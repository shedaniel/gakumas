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
