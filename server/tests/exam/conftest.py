import pytest

from gk.exam import search


@pytest.fixture(autouse=True)
def one_search_process(monkeypatch):
    """Searches run in this process unless a test asks for workers (seeded results stay reproducible)."""
    monkeypatch.setattr(search, "WORKERS", 1)
