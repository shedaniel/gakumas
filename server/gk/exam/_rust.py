"""Dynamic loader and `sim.State` bridge for the Rust exam engine & search extension (`gk_py`).

Controlled by environment variables:
- `GK_PY_SO=/path/to/libgk_py.so` overrides library discovery directly (highest precedence).
- `GK_PY_PROFILE=release|dev-release` selects `target/<profile>/` when `GK_PY_SO` is unset.
  When both are unset, `target/release/` is checked first and `target/dev-release/` is used
  only as a fallback if `target/release/libgk_py.so` does not exist.
- `GK_RUST_WORKERS=N` sets the default worker thread count for Rust search (default: 2).
- `GK_DISTILL_POLICY=/path/to/q_v2.npz` overrides the distilled rollout policy path (`none`/`0` disables it).
- `GK_DISTILL_PLANS=アノマリー,センス|all|none` overrides which plans use the distilled policy in timed search.
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from gk.config import PLANS

from .rulelang import rules_dir

if TYPE_CHECKING:
    from . import sim

log = logging.getLogger("gk.exam._rust")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SO_CANDIDATES = ("libgk_py.so", "gk_py.so", "libgk_py.dylib")
_VALID_PROFILES = frozenset(("release", "dev-release"))
_DEFAULT_POLICY_NAME = "q_v2.npz"
# POLICY[BATTLE-12] Switch rollout policy by time budget and plan.
_HYBRID_BUDGET_THRESHOLD = 0.5
_DEFAULT_HYBRID_PLANS = frozenset(("アノマリー", "センス"))
_ALL_PLANS = frozenset(PLANS)
_DISABLE_VALUES = frozenset(("none", "0", "off", "false"))
_PLAN_ALIASES = {
    "アノマリー": "アノマリー",
    "anomaly": "アノマリー",
    "強気": "アノマリー",
    "全力": "アノマリー",
    "センス": "センス",
    "sense": "センス",
    "sense-timed": "センス",
    "集中": "センス",
    "好調": "センス",
    "ロジック": "ロジック",
    "logic": "ロジック",
    "好印象": "ロジック",
    "やる気": "ロジック",
}

_LOCK = threading.Lock()
_MOD_CACHE: tuple[tuple[str, str], Any] | None = None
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


def _find_in_dir(target_dir: Path) -> Path | None:
    for name in _SO_CANDIDATES:
        cand = target_dir / name
        if cand.is_file():
            return cand
    return None


def _find_so(profile: str = "") -> Path | None:
    target_root = _REPO_ROOT / "target"
    if profile == "dev-release":
        return _find_in_dir(target_root / "dev-release")
    if profile == "release":
        return _find_in_dir(target_root / "release")
    if profile:
        return None
    return _find_in_dir(target_root / "release") or _find_in_dir(target_root / "dev-release")


def load() -> Any:
    """Return the loaded `gk_py` module, raising `RuntimeError` if not built."""
    override = os.environ.get("GK_PY_SO", "").strip()
    profile = os.environ.get("GK_PY_PROFILE", "").strip().lower()
    cache_key = (override, "" if override else profile)
    with _LOCK:
        global _MOD_CACHE
        if _MOD_CACHE is not None and _MOD_CACHE[0] == cache_key:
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
        elif profile and profile not in _VALID_PROFILES:
            err = f"unsupported GK_PY_PROFILE={profile!r} (expected 'release' or 'dev-release')"
        else:
            p = _find_so(profile)
            if p is not None:
                try:
                    mod = _load_so(p)
                    log.debug("loaded gk_py v%s from %s", mod.version(), p)
                except Exception as exc:  # noqa: BLE001
                    err = f"failed loading {p}: {exc}"
            elif profile:
                err = f"no gk_py library found in {_REPO_ROOT / 'target' / profile} for GK_PY_PROFILE={profile}"
            else:
                try:
                    mod = importlib.import_module("gk_py")
                    log.debug("loaded installed gk_py v%s", mod.version())
                except Exception:  # noqa: BLE001
                    err = None

        if mod is None:
            msg = "gk_py extension not built; run: cargo build --release -p gk-py (or tools/exam/build_rust.py --fast)"
            if err:
                msg = f"{msg} ({err})"
            raise RuntimeError(msg)
        _MOD_CACHE = (cache_key, mod)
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
    """Load and cache a `gk_py.PyDistillModel` from `.npz` or `.json`.

    Rust `PyDistillModel` wraps `Arc<DistillModel>`, so passing the cached handle to
    `evaluate()` / `playout()` / `rollout_deck()` has zero disk I/O overhead per call.
    """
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


def _canonical_plan(plan: str | None) -> str:
    if not plan:
        return ""
    raw = str(plan).strip()
    return _PLAN_ALIASES.get(raw, _PLAN_ALIASES.get(raw.lower(), raw))


def _data_dir() -> Path:
    raw = os.environ.get("GK_DATA", "").strip()
    return Path(raw).expanduser() if raw else _REPO_ROOT / "data"


def default_policy_path() -> Path | None:
    """Resolve the default distilled rollout policy path with `GK_DISTILL_POLICY` override.

    Discovery order when `GK_DISTILL_POLICY` is unset:
    1. `$GK_DATA/models/q_v2.npz`
    2. `~/.cache/gk-research/q_v2.npz`
    3. `None` (graceful fallback to heuristic when absent)

    Setting `GK_DISTILL_POLICY=none` or `0` disables the distilled policy.
    """
    override = os.environ.get("GK_DISTILL_POLICY", "").strip()
    if override:
        if override.lower() in _DISABLE_VALUES:
            return None
        p = Path(override).expanduser()
        return p.resolve() if p.is_file() else None

    for cand in (
        _data_dir() / "models" / _DEFAULT_POLICY_NAME,
        Path.home() / ".cache" / "gk-research" / _DEFAULT_POLICY_NAME,
    ):
        if cand.is_file():
            return cand.resolve()
    return None


def policy_for_plan(
    plan: str | None = None,
    budget: float | None = None,
    *,
    prefer_heuristic: bool = False,
) -> Path | None:
    """Return the distilled policy path to use for `plan` and `budget`, or `None` for heuristic.

    - `budget is None` (greedy rollouts / `rollout_deck` / fixed `max_rollouts`) or `budget >= 0.5`:
      uses `default_policy_path()` for all 3 plans (`アノマリー`, `センス`, `ロジック`, or `plan=None`),
      except when `prefer_heuristic=True` (e.g. Logic `ロジック` decks classified by Rust
      `should_use_heuristic_for_state`, where heuristic playouts match/beat `q_v2.npz` faster across
      both `好印象` and `やる気`).
    - `budget < 0.5` (tight timed battle search): hybrid mode (`アノマリー` + `センス` use `q_v2`,
      `ロジック` falls back to heuristic where faster rollouts win under tight wall-clock).
    - `GK_DISTILL_PLANS` overrides both `prefer_heuristic` and the timed-search plan set
      (`"all"`, `"none"`/`"0"`, or a comma-separated list such as `"アノマリー,センス"`).
    """
    path = default_policy_path()
    if path is None:
        return None

    env_plans = os.environ.get("GK_DISTILL_PLANS", "").strip()
    if env_plans:
        low = env_plans.lower()
        if low in ("all", "*"):
            return path
        if low in _DISABLE_VALUES:
            return None
        allowed = {_canonical_plan(tok) for tok in env_plans.split(",") if tok.strip()}
        if plan is None:
            return path if allowed >= _ALL_PLANS else None
        return path if _canonical_plan(plan) in allowed else None

    if prefer_heuristic:
        return None

    if budget is not None and budget < _HYBRID_BUDGET_THRESHOLD:
        return path if _canonical_plan(plan) in _DEFAULT_HYBRID_PLANS else None

    if plan is None:
        return path
    return path if _canonical_plan(plan) in _ALL_PLANS else None


def resolve_policy_model(
    policy_path: str | Path | None = None,
    *,
    plan: str | None = None,
    budget: float | None = None,
    model: Any | None = None,
    all_plans: bool = False,
    prefer_heuristic: bool = False,
) -> Any | None:
    """Resolve and load (cached) the `PyDistillModel` for search or rollouts.

    Precedence:
    1. Explicit `model` object (e.g. from `solver="race:model=..."`).
    2. Explicit `policy_path` (`""`/`"none"`/`"0"` forces heuristic; missing file raises `FileNotFoundError`).
    3. Auto-discovered default via `default_policy_path()` (when `all_plans=True`) or
       `policy_for_plan(plan, budget, prefer_heuristic=prefer_heuristic)`.
    """
    if model is not None:
        return model
    if policy_path is not None:
        if isinstance(policy_path, str):
            raw = policy_path.strip()
            if not raw or raw.lower() in _DISABLE_VALUES:
                return None
        loaded = distill_model(policy_path)
        if loaded is None:
            raise FileNotFoundError(f"distill model not found: {policy_path}")
        return loaded

    p = (
        default_policy_path()
        if all_plans
        else policy_for_plan(plan, budget=budget, prefer_heuristic=prefer_heuristic)
    )
    return distill_model(p) if p is not None else None


def state_to_exam(s: sim.State, seed: int = 0) -> Any:
    """Return a cloned `gk_py.PyExam` for `s` (microsecond clone, no JSON round-trip)."""
    return s.to_exam(seed)
