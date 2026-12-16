"""Unit tests for `gk.exam._rust` library discovery precedence and `build_rust.py` CLI flags."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from gk.exam import _rust


@pytest.fixture(autouse=True)
def _clean_loader_env(monkeypatch):
    monkeypatch.delenv("GK_PY_SO", raising=False)
    monkeypatch.delenv("GK_PY_PROFILE", raising=False)
    _rust.reset_cache()
    yield
    _rust.reset_cache()


def _fake_module(path: Path) -> SimpleNamespace:
    return SimpleNamespace(source=path, version=lambda: "0.1.0-test")


def _install_fake_loader(monkeypatch, root: Path) -> list[Path]:
    loaded: list[Path] = []

    def fake_load_so(path: Path) -> SimpleNamespace:
        loaded.append(path)
        return _fake_module(path)

    monkeypatch.setattr(_rust, "_REPO_ROOT", root)
    monkeypatch.setattr(_rust, "_load_so", fake_load_so)
    return loaded


def test_gk_py_so_override_wins_over_everything(monkeypatch, tmp_path):
    loaded = _install_fake_loader(monkeypatch, tmp_path)
    rel_so = tmp_path / "target" / "release" / "libgk_py.so"
    dev_so = tmp_path / "target" / "dev-release" / "libgk_py.so"
    custom_so = tmp_path / "custom" / "libgk_py.so"
    for p in (rel_so, dev_so, custom_so):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    monkeypatch.setenv("GK_PY_SO", str(custom_so))
    monkeypatch.setenv("GK_PY_PROFILE", "dev-release")

    mod = _rust.load()
    assert mod.source == custom_so
    assert loaded == [custom_so]


def test_gk_py_profile_dev_release_selects_dev_release_even_when_release_exists(monkeypatch, tmp_path):
    loaded = _install_fake_loader(monkeypatch, tmp_path)
    rel_so = tmp_path / "target" / "release" / "libgk_py.so"
    dev_so = tmp_path / "target" / "dev-release" / "libgk_py.so"
    for p in (rel_so, dev_so):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    monkeypatch.setenv("GK_PY_PROFILE", "dev-release")

    mod = _rust.load()
    assert mod.source == dev_so
    assert loaded == [dev_so]


def test_release_preferred_over_dev_release_by_default(monkeypatch, tmp_path):
    loaded = _install_fake_loader(monkeypatch, tmp_path)
    rel_so = tmp_path / "target" / "release" / "libgk_py.so"
    dev_so = tmp_path / "target" / "dev-release" / "libgk_py.so"
    for p in (rel_so, dev_so):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    mod = _rust.load()
    assert mod.source == rel_so
    assert loaded == [rel_so]


def test_fallback_to_dev_release_when_only_dev_release_exists(monkeypatch, tmp_path):
    loaded = _install_fake_loader(monkeypatch, tmp_path)
    dev_so = tmp_path / "target" / "dev-release" / "libgk_py.so"
    dev_so.parent.mkdir(parents=True, exist_ok=True)
    dev_so.write_bytes(b"")

    mod = _rust.load()
    assert mod.source == dev_so
    assert loaded == [dev_so]


def test_raises_when_neither_release_nor_dev_release_exists(monkeypatch, tmp_path):
    _install_fake_loader(monkeypatch, tmp_path)
    monkeypatch.setattr(
        _rust.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ModuleNotFoundError(name)),
    )

    with pytest.raises(RuntimeError, match="gk_py extension not built"):
        _rust.load()


def test_explicit_dev_release_profile_does_not_silently_fallback_to_release(monkeypatch, tmp_path):
    _install_fake_loader(monkeypatch, tmp_path)
    rel_so = tmp_path / "target" / "release" / "libgk_py.so"
    rel_so.parent.mkdir(parents=True, exist_ok=True)
    rel_so.write_bytes(b"")

    monkeypatch.setenv("GK_PY_PROFILE", "dev-release")

    with pytest.raises(RuntimeError, match="GK_PY_PROFILE=dev-release"):
        _rust.load()


def test_unsupported_profile_raises(monkeypatch, tmp_path):
    _install_fake_loader(monkeypatch, tmp_path)
    monkeypatch.setenv("GK_PY_PROFILE", "bogus")

    with pytest.raises(RuntimeError, match="unsupported GK_PY_PROFILE"):
        _rust.load()


def test_cache_respects_profile_changes_without_manual_reset(monkeypatch, tmp_path):
    loaded = _install_fake_loader(monkeypatch, tmp_path)
    rel_so = tmp_path / "target" / "release" / "libgk_py.so"
    dev_so = tmp_path / "target" / "dev-release" / "libgk_py.so"
    for p in (rel_so, dev_so):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    assert _rust.load().source == rel_so
    monkeypatch.setenv("GK_PY_PROFILE", "dev-release")
    assert _rust.load().source == dev_so
    assert loaded == [rel_so, dev_so]


def test_build_rust_cli_flags():
    script = Path(__file__).resolve().parents[3] / "tools" / "exam" / "build_rust.py"
    spec = importlib.util.spec_from_file_location("build_rust_cli", str(script))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.parse_args([]).profile == "release"
    assert mod.parse_args(["--fast"]).profile == "dev-release"
    assert mod.parse_args(["--profile", "dev-release"]).profile == "dev-release"
    assert mod.parse_args(["--profile", "release"]).profile == "release"
    with pytest.raises(SystemExit):
        mod.parse_args(["--fast", "--profile", "release"])
