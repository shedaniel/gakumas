# Wave 69G — Refresh Human-Facing `about/` Documentation for Waves 64–69

## Goal
Bring `about/` (`about/README.md` and core per-component human-facing docs) up to date in plain English with all live milestones, personal bests, speed records, console/controller upgrades, and the Public Release two-piece stack shipped through Waves 64–69, with zero code edits.

## Commit SHA
`pending` (branch `t3/wave-69g-about-docs-refresh`)

## Key Changes
- **`about/README.md`:** Updated recent milestones from Waves 14C–37 (Runs #4–#11) to Waves 14C–69 (Runs #1–#27): `Agitato` `SSS+ / 23,070` PB (Run #22), `メタモルフォーゼ` `SS+ / 18,984` PB (Run #27), `白線` `SS+ / 18,960` (Run #12), `花海佑芽` `SS / 16,977` (Run #15), new `初` レジェンド speed records (`70.7m` active / `Think 16.8m` / `Battle 26.1m`), Idol Road Stage 24 cleared at `1,326,124 Pt`, Wave 69A live-ops `予測評価値`, Wave 69B lossless terminal option deduplication, Waves 64–67 battle/HUD hardening, and the Waves 68A–69C Public Release stack (`crates/gk-wasm` `1.62 MiB` gzipped + `0.36 MiB` masterdata bundle, `box_v1` codec, `tools/build_computed_wiki.py`, 100% static `site/` Computed Wiki & WASM Optimizer, and `crates/gk-ffi` + strictly read-only `android/` `MediaProjection` Companion Scanner). Updated the Rust core architecture diagram and Component Guide row.
- **`about/gateway-and-console.md`:** Updated "Following the weekly Produce forecast" for Wave 69A (`予測評価値` derived directly from live ops `produce_terminal` W1–W17 and `produce_final_retry` W18, zero separate web-only background predictor, legacy fallback only for pre-Wave-69A runs).
- **`about/produce-agent.md`:** Aligned weekly forecast description with Wave 69A and updated live `初` レジェンド progress to Runs #1–#27, all-time PBs, speed records, Wave 69B lossless terminal deduplication, and Waves 64–67 battle/HUD/rental/training hardening.
- **`about/road-agent.md`:** Added Idol Road Stage 24 `1,326,124 Pt` clear milestone and Waves 64–67 battle settle (`pixel_stable` `89.1%` / `Battle 26.1m`), Road `選択` overlay hardening (Waves 66C–66E), and fail-closed post-stage `Run.home()` exits (Waves 67A–67C).
- **`about/exam-engine.md`:** Added `crates/gk-wasm` and `crates/gk-ffi` to the shared Rust workspace table and noted `box_v1.rs` in `crates/gk-produce`.
- **`about/roadmap.md`:** Updated M2/M4 milestone progress to Runs #1–#27 & Stage 24 `1,326,124 Pt`, and updated the shared Rust core & Public Release two-piece stack summary (`site/` + `android/`).

## Verification Results
- Verified all relative markdown links across every file under `about/` resolve to real files on disk (`0` broken links).
- `python3 tools/check_policy_tags.py`: passed.
- `git diff --check`: clean.

## Next Steps
- Integrate `t3/wave-69g-about-docs-refresh` into `main` after review.
