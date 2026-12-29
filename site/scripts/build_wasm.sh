#!/usr/bin/env bash
# Build the Rust `gk-wasm` crate into static web assets under `site/public/wasm/`.
# Usage: bash site/scripts/build_wasm.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SITE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SITE_DIR/.." && pwd)"
OUT_DIR="$SITE_DIR/public/wasm"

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
  exit 0
fi

if command -v wasm-bindgen >/dev/null 2>&1; then
  echo "[gk-wasm] Building via cargo + wasm-bindgen -> $OUT_DIR"
  (
    cd "$REPO_ROOT"
    cargo build --target wasm32-unknown-unknown --release -p gk-wasm
  )
  wasm-bindgen \
    --target web \
    --out-dir "$OUT_DIR" \
    --out-name gk_wasm \
    "$REPO_ROOT/target/wasm32-unknown-unknown/release/gk_wasm.wasm"
  echo "[gk-wasm] Done: $OUT_DIR/gk_wasm.js + gk_wasm_bg.wasm"
  exit 0
fi

echo "ERROR: Neither 'wasm-pack' nor 'wasm-bindgen' is installed." >&2
echo "Install one of:" >&2
echo "  cargo install wasm-pack" >&2
echo "  cargo install wasm-bindgen-cli" >&2
echo "And ensure the Rust wasm32 target is installed:" >&2
echo "  rustup target add wasm32-unknown-unknown" >&2
exit 1
