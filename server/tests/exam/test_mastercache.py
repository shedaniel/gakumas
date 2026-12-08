import hashlib
import importlib.util
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOL = Path(__file__).resolve().parents[3] / "tools" / "exam" / "mastercache.py"
spec = importlib.util.spec_from_file_location("mastercache", TOOL)
mastercache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mastercache)

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


# newest first: c3 changed AssetDownload, c2 changed ProduceCard + Tower, c1 changed ProduceItem
COMMITS = [("c3", at(30), {"AssetDownload"}), ("c2", at(20), {"ProduceCard", "Tower"}),
           ("c1", at(10), {"ProduceItem"}), ("c0", at(0), {"ExamSetting"})]


def test_client_at_newest():
    local = {"AssetDownload": at(29.5), "ProduceCard": at(21), "Tower": at(21), "ProduceItem": at(11)}
    assert mastercache.client_commit(local, COMMITS) == "c3"


def test_client_behind_newest():
    local = {"AssetDownload": at(5), "ProduceCard": at(20.5), "Tower": at(20.5), "ProduceItem": at(11)}
    assert mastercache.client_commit(local, COMMITS) == "c2"


def test_partial_rewrite_does_not_count():
    local = {"AssetDownload": at(5), "ProduceCard": at(21), "Tower": at(5), "ProduceItem": at(11)}
    assert mastercache.client_commit(local, COMMITS) == "c1"


def test_tables_missing_locally_are_skipped():
    local = {"Tower": at(25)}
    assert mastercache.client_commit(local, COMMITS) == "c2"
    assert mastercache.client_commit({}, COMMITS) is None


def test_local_tables_maps_md5_names(tmp_path):
    for name in ("ProduceCard", "Tower"):
        f = tmp_path / f"{hashlib.md5(name.encode()).hexdigest().upper()}_0123456789ABCDEF0123456789ABCDEF"
        f.write_bytes(b"")
        os.utime(f, (at(3).timestamp(), at(3).timestamp()))
    (tmp_path / "unrelated").write_bytes(b"")
    got = mastercache.local_tables(tmp_path, ["ProduceCard", "Tower", "ProduceItem"])
    assert got == {"ProduceCard": at(3), "Tower": at(3)}
