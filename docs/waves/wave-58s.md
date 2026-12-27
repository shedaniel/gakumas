# Wave 58S — Root-Cause W9 `ゆめみごこち+` `カスタマイズ実行確認` `GUARD BLOCKED [blind_confirm]` (Run #18) & Record Loaded `gk_py` in Evidence Manifest

## 1. Goal

Diagnose Live Run #18 (`20261227-081215-初-legend-葛城リーリヤ_白線_`) W9 `特別指導` `カスタマイズ実行確認` pause on `ゆめみごこち+` (`好印象コスト値-`, `40P`, `250 → 210`), which stopped safely with:
`GUARD BLOCKED [blind_confirm] tap='実行する' (confirm verified training at 40P ゆめみごこち+ 好印象コスト値- 1,0) matched='実行する' reason=unverified training payment or wrong confirmation scene=-40 | カスタマイズ実行確認 | 好印象コスト値- | 40 | 250`

Verify read-only replay against `/tmp/run18_hakusen_w9d_scene.json` + `/tmp/run18_hakusen_w9d_end.jpg` and Run #18 evidence `seq=13`/`seq=15`, prevent silent stale-profile mismatches in evidence manifests, and add regression tests (pure Python, zero Rust changes, zero hardcoded names/coordinates).

## 2. Commit SHA

See commit SHA in [README.md](README.md) (recorded on branch `t3/wave-58s-training-manifest`).

## 3. Root Cause & Key Changes

- **Exact Root Cause (Stale `dev-release` `libgk_py.so` loaded by `gk-actions`):**
  - Wave 58R (`cf57bfd3`, `16:25`) updated `crates/gk-produce-ui/src/training_receipt.rs` to generalize `zero_cost_resource()` beyond `"好調消費0ターン"` (adding `"好印象消費0"` → `"ExamReview"`), and `target/release/libgk_py.so` was rebuilt at `16:51` (`sha256: e3b60eda...`).
  - However, `gk-actions.service` has a systemd runtime drop-in `/run/user/1000/systemd/user/gk-actions.service.d/90-wave15-dev-release.conf` setting `Environment=GK_PY_PROFILE=dev-release`, so when `gk-actions` restarted at `16:57`, it loaded `/home/shedaniel/.t3/projects/gakumas/target/dev-release/libgk_py.so` from `Dec 27 02:01` (pre-Wave 58R).
  - In that stale `dev-release` `.so`, `is_provable_transition()` only gated `"好調消費0ターン"` (allowing `provable_step("ゆめみごこち+", ...)` to return `True`), while `training_receipt::verified()` only accepted `"好調消費1ターン"` → `"好調消費0ターン"` when `quote.zero_tile.is_some()`, returning `false` → `GUARD BLOCKED [blind_confirm]`.
  - Replaying Run #18 `seq=15` (`scene-003.png`) against the stale `dev-release` `.so` reproduced the exact `GUARD BLOCKED [blind_confirm]` error character-for-character; replaying `seq=13`, `seq=15`, and `/tmp/run18_hakusen_w9d_scene.json` + `/tmp/run18_hakusen_w9d_end.jpg` against the rebuilt `target/release/libgk_py.so` passes `training_debit.verify`, `authorize`, `plan`, and `ProduceGuard.check_training == "allow"` with zero code changes to `training_debit.py` or Rust.
  - Compounding the diagnosis, `ProduceEvidence._manifest()` previously hashed only `target/release/libgk_py.so` under `on_disk_sha256["release"]`, masking that the live process had actually loaded `target/dev-release/libgk_py.so`.
- **`server/gk/agent/produce_evidence.py`:**
  - Updated `ProduceEvidence._manifest()` to also hash the actually loaded `gk_py` extension (`on_disk_sha256["loaded_gk_py"]`) and emit `gk_py_loaded` (resolved path) and `gk_py_profile` (`GK_PY_PROFILE` env var) alongside the existing `"release"` digest.
- **Tests:**
  - Added `test_run18_w9_yumemigokochi_live_modal_layout_and_guard` in `server/tests/agent/test_training_debit.py` covering the exact Run #18 W9 `seq=15` + paused-frame modal layout (`-40` above header, blurred HUD `2S0`/`250` + `P`, header sparkle `+`, merged pill `好印象コスト値- 40`, `250 → 210`, `×キャンセル`, `実行する`, `ゆめみごこち+` + `0` tile glyph + `重複不可`, `「メ二ュ>設定」`) plus fail-closed negative cases (conflicting debit `-50`, wrong fee `50`, wrong balance `220`, wrong card, missing `zero_tile` token, jewel danger cue).
  - Extended `server/tests/agent/test_full_evidence.py` to assert `loaded_gk_py`, `gk_py_loaded`, and `gk_py_profile` in `manifest` events.

## 4. Verification Results

- **Read-only Run #18 W9 replay** (zero game taps):
  - `seq=13` (`scene-002.png`), `seq=15` (`scene-003.png`), and `/tmp/run18_hakusen_w9d_scene.json` + `/tmp/run18_hakusen_w9d_end.jpg` all pass `debit.verify` and `ProduceGuard.check_training == "allow"` on `target/release/libgk_py.so` (`e3b60eda...`).
  - `seq=15` against stale `target/dev-release/libgk_py.so` reproduces the exact live `GUARD BLOCKED [blind_confirm]` block.
- **Python tests & checks:**
  - `pytest tests/agent/test_training_debit.py tests/agent/test_training_guard.py tests/agent/test_full_evidence.py -q`: **115 passed, 1 skipped**.
  - `python3 tools/check_policy_tags.py`: `81 policy IDs match the decision policy`.
  - `git diff --check`: clean.
- **Rust modified:** No (pure Python + tests + docs).

## 5. Next Steps

- Rebuild the active `gk-actions` profile (`cargo build --profile dev-release -p gk-py --lib`, or remove/update `/run/user/1000/systemd/user/gk-actions.service.d/90-wave15-dev-release.conf` to use `target/release/libgk_py.so`), restart `gk-actions`, and resume Live Run #18 from W9 `特別指導`.
