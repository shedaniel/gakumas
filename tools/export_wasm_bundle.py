#!/usr/bin/env python3
"""Export `$GK_DATA/master/*.json` + `rules/*.json` + `q_v2.npz` for `crates/gk-wasm`.

Stdlib-only script that packages the exact `BundleJson` schema expected by
`crates/gk-wasm`'s `GkEngine::new(bundle_json, q_model_npz)` into `<out-dir>/bundle.json`
and copies `q_v2.npz` alongside it (e.g. `site/public/wasm/`).

Usage:
  python3 tools/export_wasm_bundle.py --out-dir site/public/wasm
  python3 tools/export_wasm_bundle.py --data-dir /media/gakumas/data --out-dir /tmp/wasm_bundle_smoke
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# Exact field mapping for `crates/gk-wasm/src/lib.rs::BundleJson`.
REQUIRED_FILES: tuple[tuple[str, str, str], ...] = (
    ("legend", "master", "produce_hajime_legend.json"),
    ("rules_cards", "rules", "cards.json"),
)

OPTIONAL_FILES: tuple[tuple[str, str, str], ...] = (
    ("rules_overrides", "rules", "overrides.json"),
    ("rules_drinks", "rules", "drinks.json"),
    ("rules_items", "rules", "items.json"),
    ("customs", "master", "customs.json"),
    ("master_cards", "master", "cards.json"),
    ("master_items", "master", "items.json"),
    ("master_drinks", "master", "drinks.json"),
    ("master_supports", "master", "supports.json"),
    ("master_memories", "master", "memories.json"),
)


def _read_minified_json_string(path: Path) -> str:
    """Read a JSON file, validate it parses cleanly, and return compact UTF-8 JSON text."""
    raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))


def build_wasm_bundle_dict(data_dir: Path, rules_dir: Path) -> dict[str, str]:
    """Assemble the exact `BundleJson` dictionary expected by `crates/gk-wasm::GkEngine`."""
    master_dir = data_dir / "master" if (data_dir / "master").is_dir() else data_dir
    roots = {"master": master_dir, "rules": rules_dir}

    bundle: dict[str, str] = {}
    for key, root_kind, filename in REQUIRED_FILES:
        src = roots[root_kind] / filename
        if not src.is_file():
            raise FileNotFoundError(f"required WASM bundle input missing: {src}")
        bundle[key] = _read_minified_json_string(src)

    for key, root_kind, filename in OPTIONAL_FILES:
        src = roots[root_kind] / filename
        if src.is_file():
            bundle[key] = _read_minified_json_string(src)

    return bundle


def export_wasm_bundle(
    *,
    data_dir: Path,
    rules_dir: Path,
    out_dir: Path,
    model_path: Path | None = None,
    include_model: bool = True,
) -> dict[str, Any]:
    """Write `bundle.json` (and optional `q_v2.npz`) into `out_dir` and return size metrics."""
    bundle = build_wasm_bundle_dict(data_dir, rules_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bundle_path = out_dir / "bundle.json"
    bundle_text = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
    bundle_bytes = bundle_text.encode("utf-8")
    bundle_path.write_bytes(bundle_bytes)
    bundle_gz_bytes = len(gzip.compress(bundle_bytes, compresslevel=9))

    resolved_model: Path | None = None
    if include_model:
        if model_path is not None:
            if not model_path.is_file():
                raise FileNotFoundError(f"--model not found: {model_path}")
            resolved_model = model_path
        else:
            candidate = data_dir / "models/q_v2.npz"
            if candidate.is_file():
                resolved_model = candidate

    model_out_path: Path | None = None
    model_bytes = 0
    if resolved_model is not None:
        model_out_path = out_dir / "q_v2.npz"
        shutil.copy2(resolved_model, model_out_path)
        model_bytes = model_out_path.stat().st_size

    return {
        "out_dir": str(out_dir),
        "bundle_path": str(bundle_path),
        "bundle_keys": sorted(bundle.keys()),
        "bundle_bytes": len(bundle_bytes),
        "bundle_gzip_bytes": bundle_gz_bytes,
        "model_path": str(model_out_path) if model_out_path is not None else None,
        "model_bytes": model_bytes,
    }


def _default_data_dir() -> Path:
    return Path(os.environ.get("GK_DATA", "/media/gakumas/data"))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Package $GK_DATA/master + rules + q_v2.npz into a gk-wasm browser bundle."
    )
    ap.add_argument(
        "--data-dir",
        type=Path,
        default=_default_data_dir(),
        help="Path to GK_DATA directory containing master/ and models/ (default: $GK_DATA or /media/gakumas/data)",
    )
    ap.add_argument(
        "--rules-dir",
        type=Path,
        default=REPO_ROOT / "server/gk/exam/rules",
        help="Path to exam rules directory (default: server/gk/exam/rules)",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        default=REPO_ROOT / "site/public/wasm",
        help="Output directory for bundle.json and q_v2.npz (default: site/public/wasm)",
    )
    ap.add_argument(
        "--model",
        type=Path,
        default=None,
        help="Optional explicit path to q_v2.npz (default: <data-dir>/models/q_v2.npz if present)",
    )
    ap.add_argument(
        "--no-model",
        action="store_true",
        help="Skip copying q_v2.npz even if present under <data-dir>/models/",
    )
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = export_wasm_bundle(
        data_dir=args.data_dir,
        rules_dir=args.rules_dir,
        out_dir=args.out_dir,
        model_path=args.model,
        include_model=not args.no_model,
    )
    bundle_mb = summary["bundle_bytes"] / (1024 * 1024)
    bundle_gz_mb = summary["bundle_gzip_bytes"] / (1024 * 1024)
    print(
        f"[wasm-bundle] Wrote {summary['bundle_path']} "
        f"({summary['bundle_bytes']:,} B / {bundle_mb:.2f} MiB raw, "
        f"{summary['bundle_gzip_bytes']:,} B / {bundle_gz_mb:.2f} MiB gzip, "
        f"{len(summary['bundle_keys'])} keys)"
    )
    if summary["model_path"]:
        model_kb = summary["model_bytes"] / 1024
        print(
            f"[wasm-bundle] Copied {summary['model_path']} "
            f"({summary['model_bytes']:,} B / {model_kb:.1f} KiB)"
        )
    else:
        print("[wasm-bundle] Note: q_v2.npz not copied (not found or --no-model)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
