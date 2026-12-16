#!/usr/bin/env bash
# Idempotent user-space setup for fast Rust iteration builds (no root/sudo required):
# - Installs pinned official prebuilt `sccache` and `mold` into ~/.local/bin/ (SHA-256 verified)
# - Configures ~/.cargo/config.toml with sccache, SCCACHE_DIR, SCCACHE_CACHE_SIZE, clang + mold
#   while backing up any existing config and preserving unrelated sections.
#
# Usage:
#   tools/setup/rust_fast_build.sh [--force]
set -euo pipefail

FORCE=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    -h|--help)
      sed -n '2,8p' "$0"
      exit 0
      ;;
    *)
      echo "unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

OS="$(uname -s)"
ARCH="$(uname -m)"
if [[ "$OS" != "Linux" || "$ARCH" != "x86_64" ]]; then
  echo "error: rust_fast_build.sh supports Linux x86_64 only (found ${OS} ${ARCH})" >&2
  exit 1
fi

for cmd in curl tar sha256sum python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "error: required command not found: $cmd" >&2
    exit 1
  fi
done

if ! command -v clang >/dev/null 2>&1; then
  echo "error: clang is required as the linker driver for mold (install clang first)" >&2
  exit 1
fi

SCCACHE_VERSION="0.21.0"
SCCACHE_URL="https://github.com/mozilla/sccache/releases/download/v${SCCACHE_VERSION}/sccache-v${SCCACHE_VERSION}-x86_64-unknown-linux-musl.tar.gz"
SCCACHE_SHA256="178e37c0b0d48f8f95f72b6ea9e1f2c1327be93822dc98de36d25c851dc65c80"

MOLD_VERSION="3.0.0"
MOLD_URL="https://github.com/rui314/mold/releases/download/v${MOLD_VERSION}/mold-${MOLD_VERSION}-x86_64-linux.tar.gz"
MOLD_SHA256="6c90d4a474c7c0409dfb575be03a5345878ac14fdba18de8b40fa58c60121189"

BIN_DIR="$HOME/.local/bin"
CARGO_DIR="${CARGO_HOME:-$HOME/.cargo}"
CARGO_CONFIG="$CARGO_DIR/config.toml"
SCCACHE_BIN="$BIN_DIR/sccache"
MOLD_BIN="$BIN_DIR/mold"

if [[ -n "${SCCACHE_DIR:-}" ]]; then
  CACHE_DIR="$SCCACHE_DIR"
elif [[ -d /media/gakumas && -w /media/gakumas ]]; then
  CACHE_DIR="/media/gakumas/cache/sccache"
else
  CACHE_DIR="$HOME/.cache/sccache"
fi
CACHE_SIZE="${SCCACHE_CACHE_SIZE:-10G}"

mkdir -p "$BIN_DIR" "$CARGO_DIR" "$CACHE_DIR"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

install_tarball_bin() {
  local name="$1"
  local want_ver="$2"
  local url="$3"
  local sha256="$4"
  local dest="$5"
  local find_path="$6"

  if [[ "$FORCE" -eq 0 && -x "$dest" ]]; then
    local cur_ver
    cur_ver="$("$dest" --version 2>/dev/null || true)"
    if [[ "$cur_ver" == *"$want_ver"* ]]; then
      echo "[ok] $name already installed: $cur_ver ($dest)"
      return 0
    fi
  fi

  local archive="$TMP_DIR/${name}.tar.gz"
  local unpack="$TMP_DIR/${name}-unpack"
  mkdir -p "$unpack"

  echo "[download] $name $want_ver from $url"
  curl -fsSL -o "$archive" "$url"
  echo "${sha256}  ${archive}" | sha256sum -c --quiet
  tar -xzf "$archive" -C "$unpack"

  local extracted
  extracted="$(find "$unpack" -type f -path "$find_path" | head -n 1)"
  if [[ -z "$extracted" || ! -f "$extracted" ]]; then
    echo "error: could not locate $name binary ($find_path) in archive" >&2
    exit 1
  fi

  install -m 755 "$extracted" "$dest"
  echo "[installed] $("$dest" --version) -> $dest"
}

install_tarball_bin "sccache" "$SCCACHE_VERSION" "$SCCACHE_URL" "$SCCACHE_SHA256" "$SCCACHE_BIN" "*/sccache"
install_tarball_bin "mold" "$MOLD_VERSION" "$MOLD_URL" "$MOLD_SHA256" "$MOLD_BIN" "*/bin/mold"

python3 - "$CARGO_CONFIG" "$SCCACHE_BIN" "$CACHE_DIR" "$CACHE_SIZE" "$MOLD_BIN" <<'PY'
import datetime
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

config_path = Path(sys.argv[1])
sccache_bin = sys.argv[2]
cache_dir = sys.argv[3]
cache_size = sys.argv[4]
mold_bin = sys.argv[5]

def q(val: str) -> str:
    return json.dumps(val)

rustflags_list = ["-C", f"link-arg=-fuse-ld={mold_bin}"]
rustflags_toml = "[" + ", ".join(q(item) for item in rustflags_list) + "]"

desired_sections = {
    "build": [
        ("rustc-wrapper", q(sccache_bin), sccache_bin),
    ],
    "env": [
        ("SCCACHE_DIR", q(cache_dir), cache_dir),
        ("SCCACHE_CACHE_SIZE", q(cache_size), cache_size),
    ],
    "target.x86_64-unknown-linux-gnu": [
        ("linker", q("clang"), "clang"),
        ("rustflags", rustflags_toml, rustflags_list),
    ],
}

original = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
if original.strip():
    # Validate existing TOML before modifying.
    tomllib.loads(original)

HEADER_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
ARRAY_HEADER_RE = re.compile(r"^\s*\[\[.*\]\]\s*(?:#.*)?$")
KEY_RE = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=(.*)$")

def _bracket_delta(text: str) -> int:
    in_dq = False
    in_sq = False
    escaped = False
    delta = 0
    for ch in text:
        if escaped:
            escaped = False
            continue
        if in_dq:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
            continue
        if in_sq:
            if ch == "'":
                in_sq = False
            continue
        if ch == "#":
            break
        if ch == '"':
            in_dq = True
        elif ch == "'":
            in_sq = True
        elif ch == "[":
            delta += 1
        elif ch == "]":
            delta -= 1
    return delta

def upsert_toml(text: str, updates: dict[str, list[tuple[str, str, object]]]) -> str:
    lines = text.splitlines(keepends=True)
    # Parse line ranges per table header
    sections: list[tuple[str | None, int, int]] = []
    cur_name: str | None = None
    cur_start = 0
    for idx, line in enumerate(lines):
        if ARRAY_HEADER_RE.match(line):
            sections.append((cur_name, cur_start, idx))
            cur_name = f"__array_{idx}"
            cur_start = idx
        else:
            m = HEADER_RE.match(line)
            if m:
                sections.append((cur_name, cur_start, idx))
                cur_name = m.group(1).strip()
                cur_start = idx
    sections.append((cur_name, cur_start, len(lines)))

    seen_sections: set[str] = set()
    out_lines: list[str] = []

    for sec_name, start, end in sections:
        sec_lines = lines[start:end]
        if sec_name not in updates:
            out_lines.extend(sec_lines)
            continue

        seen_sections.add(sec_name)
        kv_map = {k: rendered for k, rendered, _ in updates[sec_name]}
        replaced_keys: set[str] = set()
        new_sec: list[str] = []

        i = 0
        # Keep the header line itself
        if sec_lines:
            new_sec.append(sec_lines[0])
            i = 1

        while i < len(sec_lines):
            line = sec_lines[i]
            km = KEY_RE.match(line)
            if km and km.group(1) in kv_map:
                key = km.group(1)
                rhs = km.group(2)
                depth = _bracket_delta(rhs)
                i += 1
                while depth > 0 and i < len(sec_lines):
                    depth += _bracket_delta(sec_lines[i])
                    i += 1
                if key not in replaced_keys:
                    new_sec.append(f"{key} = {kv_map[key]}\n")
                    replaced_keys.add(key)
                continue
            new_sec.append(line)
            i += 1

        missing = [(k, rendered) for k, rendered, _ in updates[sec_name] if k not in replaced_keys]
        if missing:
            # Insert missing keys before trailing blank lines of the section
            trail = len(new_sec)
            while trail > 1 and new_sec[trail - 1].strip() == "":
                trail -= 1
            if trail > 0 and not new_sec[trail - 1].endswith("\n"):
                new_sec[trail - 1] += "\n"
            insert_block = [f"{k} = {rendered}\n" for k, rendered in missing]
            new_sec[trail:trail] = insert_block

        out_lines.extend(new_sec)

    for sec_name, items in updates.items():
        if sec_name in seen_sections:
            continue
        if out_lines:
            if not out_lines[-1].endswith("\n"):
                out_lines[-1] += "\n"
            if out_lines[-1].strip() != "":
                out_lines.append("\n")
        out_lines.append(f"[{sec_name}]\n")
        for k, rendered, _ in items:
            out_lines.append(f"{k} = {rendered}\n")

    return "".join(out_lines)

updated = upsert_toml(original, desired_sections)
parsed = tomllib.loads(updated)

# Verify resulting TOML matches every desired value
assert parsed["build"]["rustc-wrapper"] == sccache_bin
assert parsed["env"]["SCCACHE_DIR"] == cache_dir
assert parsed["env"]["SCCACHE_CACHE_SIZE"] == cache_size
assert parsed["target"]["x86_64-unknown-linux-gnu"]["linker"] == "clang"
assert parsed["target"]["x86_64-unknown-linux-gnu"]["rustflags"] == rustflags_list

if config_path.exists() and updated == original:
    print(f"[ok] {config_path} already up to date")
    sys.exit(0)

if config_path.exists():
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = config_path.with_name(f"{config_path.name}.bak.{ts}")
    shutil.copy2(config_path, backup)
    print(f"[backup] saved existing config to {backup}")

tmp_out = config_path.with_name(f".{config_path.name}.tmp.{os.getpid()}")
tmp_out.write_text(updated, encoding="utf-8")
os.replace(tmp_out, config_path)
print(f"[updated] wrote {config_path}")
PY

echo "[summary]"
echo "  sccache:     $("$SCCACHE_BIN" --version) ($SCCACHE_BIN)"
echo "  mold:        $("$MOLD_BIN" --version) ($MOLD_BIN)"
echo "  cargo cfg:   $CARGO_CONFIG"
echo "  SCCACHE_DIR: $CACHE_DIR (max $CACHE_SIZE)"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "  note: add $BIN_DIR to PATH to invoke sccache/mold directly from your shell"
fi
