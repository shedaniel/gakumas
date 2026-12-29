#!/usr/bin/env bash
# Build the Rust `gk-wasm` crate and export the masterdata/model bundle into `site/public/wasm/`.
# Usage: bash site/scripts/build_wasm.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SITE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SITE_DIR/.." && pwd)"
OUT_DIR="$SITE_DIR/public/wasm"
DATA_DIR="${GK_DATA:-/media/gakumas/data}"

mkdir -p "$OUT_DIR"

if command -v wasm-pack >/dev/null 2>&1; then
  echo "[gk-wasm] Building via wasm-pack -> $OUT_DIR"
  wasm-pack build "$REPO_ROOT/crates/gk-wasm" \
    --target web \
    --release \
    --out-dir "$OUT_DIR" \
    --out-name gk_wasm
  rm -f "$OUT_DIR/.gitignore" "$OUT_DIR/package.json" "$OUT_DIR/README.md"
  echo "[gk-wasm] Done: $OUT_DIR/gk_wasm.js + gk_wasm_bg.wasm"
elif command -v wasm-bindgen >/dev/null 2>&1; then
  echo "[gk-wasm] Building via cargo + wasm-bindgen -> $OUT_DIR"
  (
    cd "$REPO_ROOT"
    cargo build --target wasm32-unknown-unknown --release -p gk-wasm
  )
  TARGET_ROOT="${CARGO_TARGET_DIR:-$REPO_ROOT/target}"
  wasm-bindgen \
    --target web \
    --out-dir "$OUT_DIR" \
    --out-name gk_wasm \
    "$TARGET_ROOT/wasm32-unknown-unknown/release/gk_wasm.wasm"
  echo "[gk-wasm] Done: $OUT_DIR/gk_wasm.js + gk_wasm_bg.wasm"
else
  echo "ERROR: Neither 'wasm-pack' nor 'wasm-bindgen' is installed." >&2
  echo "Install one of:" >&2
  echo "  cargo install wasm-pack" >&2
  echo "  cargo install wasm-bindgen-cli" >&2
  echo "And ensure the Rust wasm32 target is installed:" >&2
  echo "  rustup target add wasm32-unknown-unknown" >&2
  exit 1
fi

if [[ "${SKIP_WASM_BUNDLE:-0}" != "1" ]]; then
  if [[ -f "$DATA_DIR/master/produce_hajime_legend.json" ]]; then
    echo "[gk-wasm] Exporting masterdata + Q-model bundle from $DATA_DIR -> $OUT_DIR"
    python3 "$REPO_ROOT/tools/export_wasm_bundle.py" \
      --data-dir "$DATA_DIR" \
      --out-dir "$OUT_DIR"
  else
    echo "[gk-wasm] Skipping bundle.json export (masterdata not found under $DATA_DIR/master)." >&2
    echo "[gk-wasm] Run: python3 tools/export_wasm_bundle.py --data-dir <GK_DATA> --out-dir $OUT_DIR" >&2
  fi
fi
