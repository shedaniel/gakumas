#!/usr/bin/env python3
"""Tell which gakumasu-diff commit the game client's own master cache is at, and whether masterdata.py's pin is it.

    server/.venv/bin/python -I tools/exam/mastercache.py [--commit SHA] [--dir PATH]

The client keeps one SQLCipher file per master table under
<prefix>/pfx/drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas/<MD5("master")>/,
named <MD5(table)>_<hash>. Their key comes from the MasterGet API each launch and is not stored on disk, so the rows
cannot be read (docs/display.md, "Master data in the client cache"). What can be read is which tables the client
rewrote and when: this matches that against the tables each gakumasu-diff commit changed. The newest commit whose
tables were all rewritten after the commit before it is the one the client runs.

Read only: the cache is never opened for writing. Exit 0 if the pin is the client's version, 1 if the client is past
it (`masterdata.py --update --commit <sha>` moves the pin), 2 if the pin is ahead of the client or the cache is unreadable.
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from masterdata import COMMIT  # noqa: E402

API = "https://api.github.com/repos/vertesan/gakumasu-diff"
SAVE_DIR = "drive_c/users/steamuser/AppData/LocalLow/BANDAI NAMCO Entertainment Inc_/gakumas"


def cache_dir() -> Path:
    compat = Path(os.environ.get("STEAM_COMPAT_DATA_PATH")
                  or Path.home() / ".dmmgameplayerfastlauncher" / "proton-fork").expanduser()
    return compat / "pfx" / SAVE_DIR / hashlib.md5(b"master").hexdigest().upper()


def local_tables(directory: Path, names: list[str]) -> dict[str, datetime]:
    """{table: last rewrite time} for the cache files whose MD5 prefix is one of names."""
    by_hash = {hashlib.md5(n.encode()).hexdigest().upper(): n for n in names}
    out = {}
    for f in directory.iterdir():
        name = by_hash.get(f.name.split("_")[0])
        if name and f.is_file():
            out[name] = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)
    return out


def client_commit(local: dict[str, datetime], commits: list[tuple[str, datetime, set[str]]]) -> str | None:
    """commits newest first as (sha, time, changed tables). The newest commit whose present tables the client rewrote
    after the commit before it; that version's data is what the client holds. None if none qualifies."""
    for (sha, _, tables), (_, before, _) in zip(commits, commits[1:]):
        present = [t for t in tables if t in local]
        if present and all(local[t] > before for t in present):
            return sha
    return None


def get(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def history(pin: str) -> list[tuple[str, datetime, set[str]]]:
    """gakumasu-diff commits newest first, from the newest down to one past the pin and at least 10 (30 without the pin)."""
    pinned = datetime.fromisoformat(get(f"{API}/commits/{pin}")["commit"]["committer"]["date"].replace("Z", "+00:00"))
    since = (pinned - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    listed = get(f"{API}/commits?per_page=100&since={since}")
    shas = [c["sha"] for c in listed]
    keep = shas[:max(shas.index(pin) + 2, 10)] if pin in shas else shas[:30]
    out = []
    for sha in keep:
        c = get(f"{API}/commits/{sha}")
        tables = {f["filename"].removesuffix(".yaml") for f in c.get("files", []) if f["filename"].endswith(".yaml")}
        out.append((sha, datetime.fromisoformat(c["commit"]["committer"]["date"].replace("Z", "+00:00")), tables))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=COMMIT)
    ap.add_argument("--dir", type=Path, default=None)
    a = ap.parse_args()
    directory = a.dir or cache_dir()
    if not directory.is_dir():
        print(f"no master cache at {directory}")
        return 2
    names = [t["path"].removesuffix(".yaml") for t in get(f"{API}/git/trees/{a.commit}")["tree"]
             if t["path"].endswith(".yaml")]
    local = local_tables(directory, names)
    files = sum(1 for f in directory.iterdir() if f.is_file())
    print(f"client cache {directory}: {files} files, {len(local)} of {len(names)} gakumasu-diff tables")
    commits = history(a.commit)
    sha = client_commit(local, commits)
    if sha is None:
        print("no gakumasu-diff commit matches the client's rewrites")
        return 2
    when = next(t for s, t, _ in commits if s == sha)
    order = [s for s, _, _ in commits]
    rel = ("is the pin" if sha == a.commit else
           "is newer than the pin: run masterdata.py --update --commit <sha>" if a.commit not in order or order.index(sha) < order.index(a.commit)
           else "is older than the pin: the client has not updated")
    print(f"client master = gakumasu-diff {sha[:10]} ({when:%Y-%m-%d %H:%M}Z), {rel} ({a.commit[:10]})")
    return 0 if sha == a.commit else 1 if "newer" in rel else 2


if __name__ == "__main__":
    sys.exit(main())
