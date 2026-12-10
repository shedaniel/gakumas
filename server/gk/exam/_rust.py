"""Dynamic loader and `sim.State` bridge for the Rust exam engine & search extension (`gk_py`).

Controlled by environment variables:
- `GK_PY_SO=/path/to/libgk_py.so` overrides the default `<repo>/target/release/libgk_py.so`.
- `GK_RUST_WORKERS=N` sets the default worker thread count for Rust search (default: 2).
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .rulelang import rules_dir

if TYPE_CHECKING:
    from . import sim

log = logging.getLogger("gk.exam._rust")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SO_CANDIDATES = ("libgk_py.so", "gk_py.so", "libgk_py.dylib")

_LOCK = threading.Lock()
_MOD_CACHE: tuple[str, Any] | None = None
_LIB_CACHE: tuple[tuple[str, tuple[float, float, float]], Any] | None = None
_MODEL_CACHE: dict[tuple[str, float], Any] = {}


def rust_workers(workers: int | None = None) -> int:
    """Thread count for Rust search: explicit `workers`, else `GK_RUST_WORKERS`, else 2.

    The Rust core releases the GIL via `py.allow_threads` and `road.py` may run `ahead` and
    choice-point searches concurrently on `asyncio.to_thread`, so a default of 2 keeps CPU
    headroom for the running game while giving ~40-60x speedup over single-threaded Python.
    """
    if workers is not None:
        return max(1, int(workers))
    env = os.environ.get("GK_RUST_WORKERS", "").strip()
    if env:
        try:
            return max(1, int(env))
        except ValueError:
            pass
    return max(1, min(2, os.cpu_count() or 1))


def _load_so(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("gk_py", str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create import spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _find_so() -> Path | None:
    rel_dir = _REPO_ROOT / "target" / "release"
    for name in _SO_CANDIDATES:
        cand = rel_dir / name
        if cand.is_file():
            return cand
    return None


def load() -> Any:
    """Return the loaded `gk_py` module, raising `RuntimeError` if not built."""
    override = os.environ.get("GK_PY_SO", "").strip()
    with _LOCK:
        global _MOD_CACHE
        if _MOD_CACHE is not None and _MOD_CACHE[0] == override:
            return _MOD_CACHE[1]

        mod = None
        err = None
        if override:
            p = Path(override)
            if p.is_file():
                try:
                    mod = _load_so(p)
                    log.debug("loaded gk_py v%s from GK_PY_SO=%s", mod.version(), p)
                except Exception as exc:  # noqa: BLE001
                    err = f"failed loading GK_PY_SO={p}: {exc}"
            else:
                err = f"GK_PY_SO={p} does not exist"
        else:
            p = _find_so()
            if p is not None:
                try:
                    mod = _load_so(p)
                    log.debug("loaded gk_py v%s from %s", mod.version(), p)
                except Exception as exc:  # noqa: BLE001
                    err = f"failed loading {p}: {exc}"
            else:
                try:
                    mod = importlib.import_module("gk_py")
                    log.debug("loaded installed gk_py v%s", mod.version())
                except Exception:  # noqa: BLE001
                    err = None

        if mod is None:
            msg = "gk_py extension not built; run: cargo build --release -p gk-py"
            if err:
                msg = f"{msg} ({err})"
            raise RuntimeError(msg)
        _MOD_CACHE = (override, mod)
        return mod


def reset_cache() -> None:
    """Clear cached module/library/model handles (for tests)."""
    with _LOCK:
        global _MOD_CACHE, _LIB_CACHE
        _MOD_CACHE = None
        _LIB_CACHE = None
        _MODEL_CACHE.clear()


def _rules_mtimes(root: Path) -> tuple[float, float, float]:
    return (
        (root / "cards.json").stat().st_mtime if (root / "cards.json").is_file() else 0.0,
        (root / "overrides.json").stat().st_mtime if (root / "overrides.json").is_file() else 0.0,
        (root / "drinks.json").stat().st_mtime if (root / "drinks.json").is_file() else 0.0,
    )


def library() -> Any:
    """Return a cached `gk_py.PyLibrary` synchronized with `rules_dir()`."""
    mod = load()
    root = rules_dir()
    key = (str(root), _rules_mtimes(root))
    with _LOCK:
        global _LIB_CACHE
        if _LIB_CACHE is not None and _LIB_CACHE[0] == key:
            return _LIB_CACHE[1]
        lib = mod.PyLibrary.from_dir(str(root))
        _LIB_CACHE = (key, lib)
        return lib


def distill_model(path: str | Path) -> Any | None:
    """Load and cache a `gk_py.PyDistillModel` from `.npz` or `.json`."""
    mod = load()
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        return None
    key = (str(p), p.stat().st_mtime)
    with _LOCK:
        cached = _MODEL_CACHE.get(key)
        if cached is not None:
            return cached
        m = mod.PyDistillModel.load(str(p))
        _MODEL_CACHE[key] = m
        return m


def state_to_exam(s: sim.State, seed: int = 0) -> Any:
    """Return a cloned `gk_py.PyExam` for `s` (microsecond clone, no JSON round-trip)."""
    return s.to_exam(seed)
