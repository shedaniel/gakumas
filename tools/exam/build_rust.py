#!/usr/bin/env python3
"""Build the release PyO3 Rust exam search extension (`target/release/libgk_py.so`) and verify loading.

    server/.venv/bin/python tools/exam/build_rust.py
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))


def main() -> None:
    t0 = time.perf_counter()
    cmd = ["cargo", "build", "--release", "-p", "gk-py"]
    print(f"+ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=ROOT, check=True)
    dt = time.perf_counter() - t0

    from gk.exam import _rust

    _rust.reset_cache()
    mod = _rust.load()
    if mod is None:
        raise SystemExit("build succeeded but gk.exam._rust.load() returned None (check GK_RUST_SEARCH)")
    lib = _rust.library()
    assert lib is not None
    print(f"built and loaded gk_py v{mod.version()} in {dt:.1f}s ({len(lib)} cards, {lib.item_count()} items)")


if __name__ == "__main__":
    main()
