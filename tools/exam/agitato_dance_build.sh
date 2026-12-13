#!/usr/bin/env bash
# Rebuild the pre-item simulator with only the late activity and deck experiments.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
out=$(realpath -m "${1:?expected a fresh output directory outside the checkout}")
revision=$(git rev-parse --verify "${2:-HEAD}^{commit}")
data=${GK_DATA:-"$PWD/data"}
mkdir -m 700 "$out"
git archive 27b1a69 Cargo.toml Cargo.lock crates server/gk/exam/rules | tar -xC "$out"
git archive "$revision" tools/exam crates/gk-produce/examples/agitato_formations.rs | tar -xC "$out"
git diff c8ca78c bfa89be -- crates/gk-produce/src/{activity,sim,early_shop,pick}.rs > "$out/planner.patch"
mkdir -p "$out"/data/{inventory,master,models}
cp "$data"/inventory/{supports,memories}.json "$out/data/inventory/"
cp "$data"/master/{produce_hajime_legend,cards,supports,memories,customs}.json "$out/data/master/"
cp "$data/models/q_v2.npz" "$out/data/models/"
cd "$out"
git apply planner.patch
printf '%s\n' "$revision" > revision
nice -n 12 cargo build --locked --release -j 2 --target-dir "$out/target" -p gk-produce --example agitato_formations
