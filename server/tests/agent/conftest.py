import pytest

from gk.exam import resolve


@pytest.fixture(autouse=True)
def no_masterdata_snapping():
    """Agent tests use made-up card / item names: keep them as read even when `GK_DATA` has a master extract.
    Resolver tests install their own fixture catalog with `resolve.use_resolver`."""
    resolve.use_resolver(False)
    yield
    resolve.use_resolver(None)
