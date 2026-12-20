#!/usr/bin/env python3
"""Build the PyO3 Rust exam search extension (`libgk_py.so`) and verify loading.

    server/.venv/bin/python tools/exam/build_rust.py            # shipping release (ThinLTO, CGU=1)
    server/.venv/bin/python tools/exam/build_rust.py --fast     # fast iteration (dev-release: lto="off", CGU=256, incremental=true, -O0 UI/FFI)
    server/.venv/bin/python tools/exam/build_rust.py --profile dev-release
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))

_PROFILES = ("release", "dev-release")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--profile",
        choices=_PROFILES,
        default=None,
        help="Cargo build profile (default: release).",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Shorthand for --profile dev-release (lto='off', codegen-units=256, incremental=true, -O0 for gk-py/gk-produce-ui).",
    )
    args = parser.parse_args(argv)
    if args.fast and args.profile == "release":
        parser.error("--fast cannot be combined with --profile release")
    args.profile = "dev-release" if args.fast else (args.profile or "release")
    return args


def _built_so(profile: str) -> Path:
    from gk.exam import _rust

    target_dir = ROOT / "target" / profile
    for name in _rust._SO_CANDIDATES:
        cand = target_dir / name
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"built gk_py extension not found under {target_dir}")


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    profile = args.profile

    t0 = time.perf_counter()
    cmd = ["cargo", "build", "--profile", profile, "-p", "gk-py"]
    env = os.environ.copy()
    env.setdefault("PYO3_PYTHON", sys.executable)
    if profile == "dev-release":
        # Avoid sccache IPC overhead on incremental dev-release builds (release keeps sccache).
        env["RUSTC_WRAPPER"] = ""
    print(f"+ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    dt = time.perf_counter() - t0

    so_path = _built_so(profile)
    os.environ["GK_PY_SO"] = str(so_path)

    from gk.exam import _rust

    _rust.reset_cache()
    mod = _rust.load()
    lib = _rust.library()
    print(
        f"built [{profile}] and loaded gk_py v{mod.version()} from {so_path} "
        f"in {dt:.1f}s ({len(lib)} cards, {lib.item_count()} items)"
    )


if __name__ == "__main__":
    main()
