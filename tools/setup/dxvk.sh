#!/bin/bash
set -euo pipefail
GAME="${GK_GAME_DIR:-$HOME/games/gakumas}"
SRC="https://raw.githubusercontent.com/Portalboy07/gakumas-launcher-fork/79fb6c2235d19a9a8a368c671fa50ca7f5342d69/assets/dxvk/x86_64"
declare -A SHA=(
  [d3d11.dll]=3ba898530288520aedfe0876c6a98939c2684af1792c720d259f3b1d30393296
  [dxgi.dll]=793f542bd38669757c59f87c7f188e30bb51f01f86a7177a4c6a1fe3fff8090f
)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for f in d3d11.dll dxgi.dll; do
  curl -fsSL -o "$tmp/$f" "$SRC/$f"
  echo "${SHA[$f]}  $tmp/$f" | sha256sum -c --quiet
  for dir in "$GAME" "$GAME/gakumas_Data/Plugins/x86_64/VuplexWebViewChromium"; do
    install -m 644 "$tmp/$f" "$dir/$f"
  done
done
echo "installed into $GAME and its VuplexWebViewChromium folder"
